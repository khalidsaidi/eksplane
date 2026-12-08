"""Build all Retail Store services, release dev, and promote exact images."""
import base64
import copy
import json
import re
import secrets
import time

import requests

from delivery import Delivery, REGISTRY, SERVICES, SERVICE_PATHS
from lab import GATEWAY
from platform_setup import configure, config_path, operator, parse

PRODUCT = 'cc789f85-1476-452a-8100-9e74502198e0'


def environment(lab, delivery, name, revision, tags):
    template = parse(lab.repo / 'deployment/examples/build-project.tfvars.example')['codebuild_projects']
    projects = {}
    for service in SERVICES:
        for kind in ['image', 'release']:
            if name == 'staging' and kind == 'image':
                continue
            project = copy.deepcopy(template[kind])
            project.update(repository_url='https://github.com/aws-containers/retail-store-sample-app.git',
                           source_version=revision, image='eksplane-runner:local', timeout_in_minutes=30)
            values = {item['name']: item['value'] for item in project['environment_variables']}
            values.update(IMAGE_REPOSITORY=REGISTRY + '/eksplane-lab/' + service, IMAGE_TAG=tags[service])
            if kind == 'image':
                values.update(DOCKERFILE=SERVICE_PATHS[service] + '/Dockerfile', BUILD_CONTEXT=SERVICE_PATHS[service])
                project['artifacts'] = {'type': 'S3', 'location': 'eksplane-lab-artifacts',
                                        'packaging': 'ZIP', 'name': 'image.zip'}
            else:
                values.update(RELEASE_NAME=service, HELM_CHART=SERVICE_PATHS[service] + '/chart',
                              HELM_VALUES_FILE=f'deploy/{name}/{service}.yaml', HELM_TIMEOUT='10m')
            project['environment_variables'] = [{'name': key, 'value': value} for key, value in values.items()]
            projects[service + '-' + kind] = project
    mappings = {}
    secret_keys = {
        'catalog-db': ('RETAIL_CATALOG_PERSISTENCE_USER', 'RETAIL_CATALOG_PERSISTENCE_PASSWORD'),
        'orders-db': ('RETAIL_ORDERS_PERSISTENCE_USERNAME', 'RETAIL_ORDERS_PERSISTENCE_PASSWORD'),
        'orders-rabbitmq': ('RETAIL_ORDERS_MESSAGING_RABBITMQ_USERNAME', 'RETAIL_ORDERS_MESSAGING_RABBITMQ_PASSWORD'),
    }
    if name not in delivery.secrets:
        delivery.secrets[name] = {}
        for secret_name, keys in secret_keys.items():
            data = {keys[0]: 'retail', keys[1]: secrets.token_hex(16)}
            source = f'eksplane-lab/{name}/{secret_name}'
            secret_file = lab.private / f'{name}-{secret_name}.json'
            secret_file.write_text(json.dumps(data))
            secret_file.chmod(0o600)
            lab.run('bash', lab.repo / 'aws/terraform/scripts/secret_creator.sh', source, secret_file)
            delivery.secrets[name][secret_name] = data
    for secret_name, keys in secret_keys.items():
        mappings[secret_name] = {'source_secret_id': f'eksplane-lab/{name}/{secret_name}',
                                 'keys': {key: key for key in keys}}
    configure(lab, 'environments', 'app_deploy', name, codebuild_projects=projects,
              application_secrets=mappings, config_maps={'test-environment': {'ENVIRONMENT': name}})
    operator(lab, 'environment', 'app_deploy', name)


def orders(lab, name):
    query = 'SELECT o.id,COALESCE(SUM(i.total_cost),0) FROM orders o LEFT JOIN order_items i ON i.order_id=o.id GROUP BY o.id ORDER BY o.id;'
    output = lab.kube('-n', name, 'exec', 'orders-postgresql-0', '--', 'sh', '-ec',
                     'PGPASSWORD="$POSTGRES_PASSWORD" psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "$1"', 'sh', query)
    return {line.split('|')[0]: int(line.split('|')[1]) for line in output.strip().splitlines() if '|' in line}


def shopping(lab, environment_name, base):
    before = orders(lab, environment_name)
    session = requests.Session()
    for path in ['/home', '/catalog', '/catalog/' + PRODUCT]:
        session.get(base + path, timeout=30).raise_for_status()
    session.post(base + '/cart', data={'productId': PRODUCT}, timeout=30).raise_for_status()
    session.get(base + '/cart', timeout=30).raise_for_status()
    session.get(base + '/checkout', timeout=30).raise_for_status()
    session.post(base + '/checkout', data={'firstName': 'Integration', 'lastName': 'Test',
        'email': 'integration@example.invalid', 'address1': '100 Test Street', 'streetAddress': '100 Test Street',
        'city': 'Test City', 'state': 'CA', 'zipCode': '11111'}, timeout=30).raise_for_status()
    session.post(base + '/checkout/delivery', data={'token': 'priority-mail'}, timeout=30).raise_for_status()
    response = session.post(base + '/checkout/payment', data={'cardHolder': 'Integration Test',
        'cardNumber': '1234567890123456', 'expiryDate': '01/35', 'cvc': '123'}, timeout=30)
    response.raise_for_status()
    if '/checkout/confirm' in response.url:
        response = session.post(base + '/checkout/confirm', timeout=30)
        response.raise_for_status()
    after = lab.wait('persisted purchase in ' + environment_name, lambda:
                     (current if len(current := orders(lab, environment_name)) == len(before) + 1 else None))
    new = set(after) - set(before)
    # The database can still be starting on a slow host; the read is repeatable. It uses
    # TCP, as the catalog service does, instead of depending on the image's local socket.
    price = lab.wait('catalog price readback in ' + environment_name, lambda: lab.kube(
        '-n', environment_name, 'exec', 'catalog-mysql-0', '--', 'sh', '-ec',
        'MYSQL_PWD="$MYSQL_PASSWORD" mysql --protocol=TCP -h 127.0.0.1 -u "$MYSQL_USER" "$MYSQL_DATABASE" -N -e "$1"',
        'sh', f"SELECT price FROM products WHERE id='{PRODUCT}';").strip())
    lab.check('purchase matches catalog and persists: ' + environment_name,
              len(new) == 1 and after[next(iter(new))] == int(price), subtotal=after[next(iter(new))])
    return after


def image_ids(lab, environment_name):
    pods = json.loads(lab.kube('-n', environment_name, 'get', 'pods', '-o', 'json'))['items']
    result = {}
    for service in SERVICES:
        matching = [pod for pod in pods if pod['metadata'].get('labels', {}).get('app.kubernetes.io/instance') == service
                    and not pod['metadata'].get('deletionTimestamp')]
        for pod in matching:
            for container in pod.get('status', {}).get('containerStatuses', []):
                if container['name'] == service:
                    result[service] = container['imageID']
    if set(result) != set(SERVICES):
        raise AssertionError('Missing running service image identities')
    return result


def update_project(lab, environment_name, name, revision, image_tag):
    values = parse(config_path(lab, 'environments', 'app_deploy', environment_name))
    project = values['codebuild_projects'][name]
    project['source_version'] = revision
    for item in project['environment_variables']:
        if item['name'] == 'IMAGE_TAG':
            item['value'] = image_tag
    configure(lab, 'environments', 'app_deploy', environment_name, codebuild_projects=values['codebuild_projects'])
    operator(lab, 'environment', 'app_deploy', environment_name)


def forward(lab, environment_name):
    port = {'dev': 18080, 'staging': 18081}[environment_name]
    if not hasattr(lab, 'forwards'):
        lab.forwards = {process.args[process.args.index('-n') + 1]: process for process, _ in lab.processes
                        if 'port-forward' in process.args and '-n' in process.args}
    previous = lab.forwards.get(environment_name)
    if previous is not None and previous.poll() is None:
        previous.terminate()
        previous.wait(timeout=10)
    lab.kube('-n', environment_name, 'rollout', 'status', 'deployment/ui', '--timeout=180s')
    def ready_pod():
        items = json.loads(lab.kube('-n', environment_name, 'get', 'pods', '-l',
                                   'app.kubernetes.io/instance=ui', '-o', 'json'))['items']
        return next((pod for pod in items if not pod['metadata'].get('deletionTimestamp') and
                     any(condition['type'] == 'Ready' and condition['status'] == 'True'
                         for condition in pod.get('status', {}).get('conditions', []))), None)
    pod = lab.wait('ready UI pod for local access: ' + environment_name, ready_pod)
    target_port = next(port['containerPort'] for container in pod['spec']['containers'] if container['name'] == 'ui'
                       for port in container['ports'] if port['name'] == 'http')
    process = lab.start('port-forward-' + environment_name + '-' + str(len(lab.processes)),
                        'kubectl', '--kubeconfig', lab.env['KUBECONFIG'], '-n', environment_name,
                        'port-forward', 'pod/' + pod['metadata']['name'], f'{port}:{target_port}', '--address=127.0.0.1')
    lab.forwards[environment_name] = process
    base = f'http://127.0.0.1:{port}'
    lab.wait('UI response: ' + environment_name, lambda:
             process.poll() is None and requests.get(base + '/home', timeout=3).status_code == 200)
    return base


def verify_runtime(lab, delivery, environment_name):
    def snapshot():
        pods = json.loads(lab.kube('-n', environment_name, 'get', 'pods', '-o', 'json'))['items']
        ready = [pod for pod in pods if any(c['type'] == 'Ready' and c['status'] == 'True' for c in pod.get('status', {}).get('conditions', []))]
        claims = json.loads(lab.kube('-n', environment_name, 'get', 'pvc', '-o', 'json'))['items']
        return (ready, claims) if len(ready) == 11 and len(claims) == 3 and all(c['status']['phase'] == 'Bound' for c in claims) else None
    ready, claims = lab.wait('all retail workloads and claims ready: ' + environment_name, snapshot)
    lab.check('retail workloads and claims ready: ' + environment_name,
              len(ready) == 11 and len(claims) == 3 and all(c['status']['phase'] == 'Bound' for c in claims),
              ready_pods=len(ready), claims=len(claims))
    for name, expected in delivery.secrets[environment_name].items():
        value = json.loads(lab.kube('-n', environment_name, 'get', 'secret', name, '-o', 'json'))
        actual = {key: base64.b64decode(value).decode() for key, value in value['data'].items()}
        lab.check('Terraform secret mirror matches source: ' + environment_name + '/' + name, actual == expected)


def run(lab):
    delivery = Delivery(lab)
    lab.delivery = delivery
    delivery.setup()
    revision = delivery.fixture_commit()
    tags = {service: 'release-1' for service in SERVICES}
    repositories = ['eksplane-lab/' + service for service in SERVICES]
    lab.run('bash', lab.repo / 'aws/terraform/scripts/create_ecr.sh', *repositories)
    lab.run('bash', lab.repo / 'aws/terraform/scripts/create_ecr.sh', *repositories)
    lab.check('ECR helper supports creation and existing repositories',
              len(lab.client('ecr').describe_repositories(repositoryNames=repositories)['repositories']) == len(SERVICES))
    environment(lab, delivery, 'dev', revision, tags)
    root = lab.repo / 'aws/terraform/environments/app_deploy'
    managed = json.loads(lab.run('terraform', f'-chdir={root}', 'output', '-json', 'codebuild_project_arns'))
    names = sorted({arn.rsplit('/', 1)[-1] for arn in managed.values()})
    selection = names.index('dev-ui-image') + 1
    start_count = len(lab.started_projects)
    lab.run('bash', lab.repo / 'aws/terraform/deploy_environment.sh', '--cluster-env', 'non-prod',
            '--region', 'us-west-2', '--environments', 'dev', '--start-codebuilds', input=f'{selection}\ny\n',
            env=dict(lab.env, AWS_ENDPOINT_URL=f'http://{GATEWAY}:9298'))
    lab.check('manual build selector submits only the selected state-owned project',
              lab.started_projects[start_count:] == ['dev-ui-image'])
    digests = build_initial(lab, delivery)
    finish(lab, delivery, revision, digests)


def build_initial(lab, delivery, services=SERVICES):
    digests = {}
    for service in services:
        result = delivery.execute('dev-' + service + '-image')
        digests[service] = result['manifest_digest']
        delivery.execute('dev-' + service + '-release', overrides={'IMAGE_TAG': 'release-1@' + digests[service]})
    return digests


def finish(lab, delivery, revision, digests):
    verify_runtime(lab, delivery, 'dev')
    promoted = {service: 'release-1@' + digest for service, digest in digests.items()}
    environment(lab, delivery, 'staging', revision, promoted)
    for service in SERVICES:
        delivery.execute('staging-' + service + '-release')
    verify_runtime(lab, delivery, 'staging')
    lab.bases = {}
    for environment_name in ['dev', 'staging']:
        lab.bases[environment_name] = forward(lab, environment_name)
    lab.orders_before = {name: shopping(lab, name, base) for name, base in lab.bases.items()}
    lab.check('environment purchases are separate', not set(lab.orders_before['dev']) & set(lab.orders_before['staging']))
    lab.check('environment credentials are separate', delivery.secrets['dev'] != delivery.secrets['staging'])
    for name in ['dev', 'staging']:
        observed = image_ids(lab, name)
        lab.check('running images match built manifests: ' + name,
                  all(observed[service].endswith(digests[service]) for service in SERVICES))
    # Change actual application source, then build once and promote its digest.
    home = delivery.source / 'src/ui/src/main/resources/templates/home.html'
    original = home.read_text()
    if '<body>' not in original:
        raise AssertionError('The pinned UI template no longer matches the fixture contract')
    home.write_text(original.replace('<body>', '<body><p id="eksplane-release">Eksplane release 2</p>', 1))
    lab.run('git', '-C', delivery.source, 'add', str(home))
    lab.run('git', '-C', delivery.source, 'commit', '-m', 'Exercise a real UI source update')
    revision2 = lab.run('git', '-C', delivery.source, 'rev-parse', 'HEAD').strip()
    baseline_staging = image_ids(lab, 'staging')
    update_project(lab, 'dev', 'ui-image', revision2, 'release-2')
    update = delivery.execute('dev-ui-image')
    exact = 'release-2@' + update['manifest_digest']
    update_project(lab, 'dev', 'ui-release', revision2, exact)
    delivery.execute('dev-ui-release')
    verify_update_and_promote(lab, delivery, revision2, exact, update, baseline_staging)


def verify_update_and_promote(lab, delivery, revision2, exact, update, baseline_staging):
    # kubectl port-forward selects one pod; a rollout replaces that pod. Renew
    # this local access transport before checking the new application version.
    lab.bases['dev'] = forward(lab, 'dev')
    lab.check('source update is visible in dev', 'Eksplane release 2' in requests.get(lab.bases['dev'] + '/home', timeout=15).text)
    lab.check('dev release leaves staging images unchanged', image_ids(lab, 'staging') == baseline_staging)
    shopping(lab, 'dev', lab.bases['dev'])
    count_before_promotion = sum(run.get('recipe') == 'build-image' and run['status'] == 'passed' for run in delivery.runs)
    update_project(lab, 'staging', 'ui-release', revision2, exact)
    delivery.execute('staging-ui-release')
    lab.bases['staging'] = forward(lab, 'staging')
    count_after_promotion = sum(run.get('recipe') == 'build-image' and run['status'] == 'passed' for run in delivery.runs)
    lab.check('promotion reuses the exact dev image without rebuilding', count_before_promotion == count_after_promotion and
              image_ids(lab, 'dev')['ui'].endswith(update['manifest_digest']) and
              image_ids(lab, 'staging')['ui'].endswith(update['manifest_digest']))
    shopping(lab, 'staging', lab.bases['staging'])
    for name in ['dev', 'staging']:
        after = orders(lab, name)
        lab.check('prior purchases survive update and promotion: ' + name,
                  all(after.get(key) == value for key, value in lab.orders_before[name].items()))
        lab.kube('-n', name, 'delete', 'pod', 'catalog-mysql-0', 'orders-postgresql-0', '--wait=true')
        for service in ['catalog-mysql', 'orders-postgresql']:
            lab.kube('-n', name, 'rollout', 'status', 'statefulset/' + service, '--timeout=240s')
        lab.wait('database readback after pod replacement: ' + name, lambda: orders(lab, name) == after)
        lab.check('database pod replacement retains purchases: ' + name, orders(lab, name) == after)
    before_failure = {name: image_ids(lab, name) for name in ['dev', 'staging']}
    failure = delivery.execute('dev-ui-image', overrides={'IMAGE_TAG': 'failed-build',
                               'DOCKERFILE': 'failure.Dockerfile', 'BUILD_CONTEXT': '.'}, expected_failure=True)
    response = requests.get('http://127.0.0.1:5001/v2/eksplane-lab/ui/manifests/failed-build', timeout=10)
    lab.check('failed build publishes no image', response.status_code == 404)
    lab.check('failed build leaves both releases unchanged',
              before_failure == {name: image_ids(lab, name) for name in ['dev', 'staging']})
    verify_logs(lab)


def verify_logs(lab):
    group = '/aws/eks/' + lab.eks['eks_cluster_id'] + '/containers'
    expected = []
    for name in ['dev', 'staging']:
        pods = json.loads(lab.kube('-n', name, 'get', 'pods', '-o', 'json'))['items']
        for pod in pods:
            if pod['metadata'].get('deletionTimestamp'):
                continue
            for container in pod.get('status', {}).get('containerStatuses', []):
                if container['name'] in SERVICES:
                    identifier = container['containerID'].split('://', 1)[-1]
                    expected.append(pod['metadata']['name'] + '_' + name + '_' + container['name'] + '-' + identifier)
    def collected():
        pages = lab.client('logs').get_paginator('describe_log_streams').paginate(logGroupName=group)
        streams = [stream['logStreamName'] for page in pages for stream in page['logStreams']]
        return len(expected) >= 10 and all(any(identity in stream for stream in streams) for identity in expected)
    lab.wait('CloudWatch streams from every application service in both environments', collected)
    lab.check('Fluent Bit collects both application environments', True)
    marker = 'eksplane-observation-' + secrets.token_hex(12)
    since = int(time.time() * 1000) - 5000
    lab.kube('-n', 'logs', 'delete', 'pod/log-observation', '--ignore-not-found', '--wait=true')
    lab.apply({'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': 'log-observation', 'namespace': 'logs'},
        'spec': {'containers': [{'name': 'probe', 'image': 'busybox:1.37.0',
                  'command': ['sh', '-ec', 'echo ' + marker + '; sleep 86400'],
                  'volumeMounts': [{'name': 'archive', 'mountPath': '/archive', 'readOnly': True}]}],
                 'volumes': [{'name': 'archive', 'persistentVolumeClaim': {'claimName': 'fluent-bit-archive'}}]}})
    lab.kube('-n', 'logs', 'wait', '--for=condition=Ready', 'pod/log-observation', '--timeout=180s')
    def observed_log():
        pages = lab.client('logs').get_paginator('filter_log_events').paginate(
            logGroupName=group, filterPattern='"' + marker + '"', startTime=since)
        return [event for page in pages for event in page['events']]
    lab.wait('unique container marker reaches CloudWatch', lambda: observed_log())
    lab.wait('the same container marker reaches the shared archive', lambda:
             lab.kube('-n', 'logs', 'exec', 'log-observation', '--', 'grep', '-R', '-l', marker, '/archive', check=False).returncode == 0)
    lab.check('one real container record reaches CloudWatch and persistent archive', len(observed_log()) == 1)
