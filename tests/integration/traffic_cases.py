"""Drive HTTP through native controller outputs, DNS and a real browser."""
import csv
import io
import json
from pathlib import Path
import re
import shlex
import socket
import struct
import threading
import time

from playwright.sync_api import sync_playwright
import requests

from application_cases import orders, PRODUCT
from lab import GATEWAY, SOURCE, WORK


def routes():
    path = WORK / 'traffic/routes.json'
    return json.loads(path.read_text()) if path.exists() else []


def status(host, path='/home'):
    return requests.get('http://127.0.0.1' + path, headers={'Host': host}, timeout=5).status_code


def dns_query(name):
    labels = b''.join(bytes([len(label)]) + label.encode() for label in name.split('.')) + b'\0'
    packet = struct.pack('!HHHHHH', 12345, 0x0100, 1, 0, 0, 0) + labels + struct.pack('!HH', 1, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.settimeout(5)
        client.sendto(packet, ('127.0.0.1', 53))
        response = client.recv(4096)
    _, flags, _, answers, _, _ = struct.unpack('!HHHHHH', response[:12])
    return flags, answers


def dns(lab):
    directory = WORK / 'dns'
    directory.mkdir()
    environment = dict(lab.env, AWS_ENDPOINT_URL=f'http://{GATEWAY}:9298')
    client = lab.session.client('elbv2', endpoint_url=f'http://{GATEWAY}:9298')
    load_balancers = client.describe_load_balancers()['LoadBalancers']
    names = [item['LoadBalancerArn'] for item in load_balancers]
    for route in routes():
        inventory = directory / (route['host'] + '.json')
        inventory.write_text(json.dumps({'eksplane.test': [route['host']]}))
        selection = names.index(route['load_balancer_arn']) + 1
        output = lab.run('python', lab.repo / 'aws/terraform/scripts/update_route53.py',
                         '--records', inventory, '--hosted-zone-id', lab.zone,
                         input=f'1\n{selection}\n', env=environment)
        generated = [line for line in output.splitlines() if line.startswith('aws route53 ')]
        lab.check('DNS helper generates the selected alias: ' + route['host'], len(generated) == 1)
        lab.run(*shlex.split(generated[0]), env=environment)
    records = lab.client('route53').list_resource_record_sets(HostedZoneId=lab.zone)['ResourceRecordSets']
    aliases = {item['Name'].rstrip('.'): item['AliasTarget']['DNSName'].rstrip('.') for item in records if 'AliasTarget' in item}
    for route in routes():
        lab.check('Route 53 alias readback matches the native ALB: ' + route['host'],
                  aliases.get(route['host'], '').removeprefix('dualstack.') == route['hostname'])
    zone = ['$ORIGIN eksplane.test.', '$TTL 30',
            '@ IN SOA ns.eksplane.test. hostmaster.eksplane.test. (1 30 30 300 30)',
            '@ IN NS ns.eksplane.test.', 'ns IN A 127.0.0.1']
    for name in sorted(aliases):
        if not re.fullmatch(r'[a-z0-9.-]+\.eksplane\.test', name):
            raise ValueError('Unexpected DNS name')
        zone.append(name + '. IN A 127.0.0.1')
    (directory / 'eksplane.test.zone').write_text('\n'.join(zone) + '\n')
    upstream = [line.split()[1] for line in Path('/etc/resolv.conf').read_text().splitlines()
                if line.startswith('nameserver ') and line.split()[1] != '127.0.0.1']
    if not upstream:
        raise RuntimeError('No upstream DNS resolver for the isolated lab')
    (directory / 'Corefile').write_text('eksplane.test:53 {\n bind 127.0.0.1\n file /config/eksplane.test.zone\n}\n'
                                       '.:53 {\n bind 127.0.0.1\n forward . ' + ' '.join(upstream) + '\n}\n')
    lab.run('docker', 'run', '-d', '--name', 'eksplane-dns', '--network=host',
            '--mount', f'type=bind,source={directory},target=/config,readonly',
            'coredns/coredns:1.15.0', '-conf', '/config/Corefile')
    lab.wait('authoritative local DNS', lambda: dns_query('dev.eksplane.test')[1] == 1)
    flags, answers = dns_query('dev.eksplane.test')
    bad_flags, _ = dns_query('missing.eksplane.test')
    lab.check('DNS answers are authoritative and unknown names return NXDOMAIN',
              bool(flags & 0x0400) and answers == 1 and bad_flags & 0xF == 3)
    # This is the lab container's resolver file, not the caller's host resolver.
    Path('/etc/resolv.conf').write_text('nameserver 127.0.0.1\n')


def browser_purchase(lab, name):
    before = orders(lab, name)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page()
        page.goto(f'http://{name}.eksplane.test/catalog/{PRODUCT}')
        page.locator('#add-to-cart').click()
        page.locator('#checkout').click()
        values = {'firstName': 'Integration', 'lastName': 'Browser', 'address1': '100 Test Street',
                  'city': 'Test City', 'zipCode': '11111', 'email': 'browser@example.invalid'}
        for field, value in values.items():
            page.locator('#' + field).fill(value)
        state = page.locator('#state')
        if state.evaluate('(element) => element.tagName') == 'SELECT':
            state.select_option('CA')
        else:
            state.fill('CA')
        page.locator('#checkout-submit').click()
        page.locator('input[value="priority-mail"]').check(force=True)
        page.locator('#checkout-submit').click()
        for field, value in {'cardHolder': 'Integration Browser', 'cardNumber': '1234567890123456',
                             'expiryDate': '01/35', 'cvc': '123'}.items():
            page.locator('#' + field).fill(value)
        page.locator('#checkout-submit').click()
        if '/checkout/confirm' in page.url:
            page.locator('#checkoutForm button[type="submit"]').click()
        page.locator('#order-total').wait_for()
        subtotal = page.locator('#order-subtotal').inner_text()
        page.screenshot(path=str(lab.logs / ('browser-' + name + '.png')), full_page=True)
        browser.close()
    after = orders(lab, name)
    new = set(after) - set(before)
    numeric = float(re.sub(r'[^0-9.]', '', subtotal))
    lab.check('real browser purchase through DNS and native ALB rules: ' + name,
              len(new) == 1 and after[next(iter(new))] == numeric)


def run(lab):
    directory = WORK / 'traffic'
    directory.mkdir()
    (directory / 'haproxy.cfg').write_text('defaults\n  mode http\n  timeout connect 1s\n'
        '  timeout client 30s\n  timeout server 30s\nfrontend boot\n  bind :80\n  http-request return status 503\n')
    nodes = json.loads(lab.kube('get', 'nodes', '-o', 'json'))['items']
    for node in nodes:
        ip = next(item['address'] for item in node['status']['addresses'] if item['type'] == 'InternalIP')
        lab.run('ip', 'route', 'replace', node['spec']['podCIDR'], 'via', ip)
    # Identity changes the API server manifest twice. The API can serve requests
    # while the load balancer controller's admission webhook is still restarting.
    # Both replicas can receive Ingress admission calls through the webhook Service.
    lab.kube('-n', 'kube-system', 'rollout', 'status',
             'deployment/aws-load-balancer-controller', '--timeout=300s')
    for name in ['dev', 'staging']:
        for service in ['ui', 'catalog']:
            lab.kube('-n', name, 'scale', 'deployment/' + service, '--replicas=2')
            lab.kube('-n', name, 'rollout', 'status', 'deployment/' + service, '--timeout=180s')
        lab.apply({'apiVersion': 'networking.k8s.io/v1', 'kind': 'Ingress',
            'metadata': {'name': 'catalog', 'namespace': name, 'annotations': {
                'alb.ingress.kubernetes.io/scheme': 'internet-facing',
                'alb.ingress.kubernetes.io/target-type': 'ip',
                'alb.ingress.kubernetes.io/security-groups': lab.frontend_sg,
                'alb.ingress.kubernetes.io/manage-backend-security-group-rules': 'false',
                'alb.ingress.kubernetes.io/healthcheck-path': '/health'}},
            'spec': {'ingressClassName': 'alb', 'rules': [{'host': f'api.{name}.eksplane.test', 'http': {'paths': [
                {'path': '/catalog', 'pathType': 'Prefix', 'backend': {'service': {'name': 'catalog', 'port': {'number': 80}}}}]}}]}})
    lab.run('docker', 'run', '-d', '--name', 'eksplane-lab-proxy', '--network=host', '--user=0:0',
             '--mount', f'type=bind,source={directory},target=/config', 'haproxy:3.5.0', 'haproxy', '-W', '-db', '-f', '/config/haproxy.cfg')
    lab.start('traffic-adapter', 'python', SOURCE / 'tests/integration/traffic_adapter.py', env=dict(lab.env,
        EKSPLANE_LAB_WORK=str(WORK), EKSPLANE_ELB_ENDPOINT=f'http://{GATEWAY}:9298', EKSPLANE_CLUSTER_NAME=lab.eks['eks_cluster_id']))
    verify(lab)


def verify(lab):
    directory = WORK / 'traffic'
    lab.wait('four native routes and eight registered pod targets', lambda:
             len(routes()) == 4 and sum(len(route['targets']) for route in routes()) == 8)
    ingresses = json.loads(lab.kube('get', 'ingress', '-A', '-o', 'json'))['items']
    lab.check('native controller populates all four ingress addresses',
              len(ingresses) == 4 and all(i.get('status', {}).get('loadBalancer', {}).get('ingress') for i in ingresses))
    lab.wait('healthy dev and staging routing', lambda:
             status('dev.eksplane.test') == status('staging.eksplane.test') == 200)
    lab.check('unknown hosts and path-prefix boundaries are rejected',
              status('wrong.eksplane.test') == 404 and status('api.dev.eksplane.test', '/catalogue') == 404)
    lab.check('catalog routes reach both environments',
              status('api.dev.eksplane.test', '/catalog/products') == 200 and
              status('api.staging.eksplane.test', '/catalog/products') == 200)
    dns(lab)
    browser_purchase(lab, 'dev')
    lab.kube('-n', 'dev', 'annotate', 'ingress/ui', 'alb.ingress.kubernetes.io/healthcheck-path=/does-not-exist', '--overwrite')
    def target_health(path, expected_status):
        current = routes()
        index = next((i for i, route in enumerate(current) if route['namespace'] == 'dev' and route['ingress'] == 'ui'), None)
        if index is None or current[index]['health_path'] != path:
            return False
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(str(directory / 'admin.sock'))
            client.sendall(b'show stat\n')
            client.shutdown(socket.SHUT_WR)
            data = b''
            while chunk := client.recv(65536):
                data += chunk
        rows = list(csv.DictReader(io.StringIO(data.decode().removeprefix('# '))))
        primary = [row for row in rows if row['pxname'] == f'route_{index}' and row['svname'].startswith('pod_')]
        return len(primary) == 2 and all(row['status'].startswith(expected_status) for row in primary)
    lab.wait('all registered dev UI targets fail their real health checks',
             lambda: target_health('/does-not-exist', 'DOWN'), timeout=120)
    lab.check('native-rule traffic adapter preserves fail-open behavior', all(status('dev.eksplane.test') == 200 for _ in range(20)))
    lab.kube('-n', 'dev', 'scale', 'deployment/ui', '--replicas=0')
    lab.wait('native controller removes all registered dev UI targets', lambda:
             any(route['namespace'] == 'dev' and route['ingress'] == 'ui' and not route['targets'] for route in routes()))
    lab.check('empty target group returns 503 without affecting staging', status('dev.eksplane.test') == 503 and status('staging.eksplane.test') == 200)
    lab.kube('-n', 'dev', 'annotate', 'ingress/ui', 'alb.ingress.kubernetes.io/healthcheck-path=/actuator/health/readiness', '--overwrite')
    lab.kube('-n', 'dev', 'scale', 'deployment/ui', '--replicas=2')
    lab.kube('-n', 'dev', 'rollout', 'status', 'deployment/ui', '--timeout=180s')
    lab.wait('both restored native targets are healthy before the rollout', lambda:
             target_health('/actuator/health/readiness', 'UP') and status('dev.eksplane.test') == 200)
    samples, stop = [], threading.Event()
    def monitor():
        while not stop.wait(.1):
            for host in ['dev.eksplane.test', 'staging.eksplane.test']:
                try:
                    samples.append({'host': host, 'status': status(host)})
                except requests.RequestException:
                    samples.append({'host': host, 'status': 'connection-error'})
    worker = threading.Thread(target=monitor)
    worker.start()
    try:
        lab.kube('-n', 'dev', 'rollout', 'restart', 'deployment/ui')
        lab.kube('-n', 'dev', 'rollout', 'status', 'deployment/ui', '--timeout=180s')
        lab.wait('enough live rollout request samples', lambda: len(samples) >= 100, timeout=60)
    finally:
        stop.set()
        worker.join()
    (lab.logs / 'rollout-requests.json').write_text(json.dumps(samples, indent=2))
    failures = [item for item in samples if item['status'] != 200]
    # Caller charts own startup/draining behavior, and the local data plane polls
    # registrations. Record transient dev responses without claiming zero downtime.
    lab.check('dev rollout preserves staging availability',
              any(item['host'] == 'staging.eksplane.test' for item in samples) and
              all(item['host'] != 'staging.eksplane.test' for item in failures),
              requests=len(samples), transient_errors=failures)
    lab.wait('both native targets recover after the rollout', lambda:
             target_health('/actuator/health/readiness', 'UP') and status('dev.eksplane.test') == 200)
    recovered = [{'host': host, 'status': status(host)} for _ in range(50)
                 for host in ['dev.eksplane.test', 'staging.eksplane.test']]
    (lab.logs / 'post-rollout-requests.json').write_text(json.dumps(recovered, indent=2))
    lab.check('both environments serve successfully after rollout convergence',
              all(item['status'] == 200 for item in recovered), requests=len(recovered))
    browser_purchase(lab, 'dev')
    browser_purchase(lab, 'staging')
