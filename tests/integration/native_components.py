"""Install the repository's actual controllers with local AWS transports."""
import json
import re
import os
from pathlib import Path

import requests
import yaml

from lab import ACCOUNT, GATEWAY, REGION, SOURCE, WORK


def fetch(lab, name):
    spec = json.loads((SOURCE / 'tests/integration/sources.json').read_text())[name]
    path = WORK / 'sources' / name
    if path.exists():
        if lab.run('git', '-C', path, 'rev-parse', 'HEAD').strip() != spec['revision']:
            raise RuntimeError(f'Unexpected source revision: {name}')
        return path
    path.mkdir(parents=True)
    lab.run('git', 'init', '-q', path)
    lab.run('git', '-C', path, 'fetch', '--depth=1', spec['url'], spec['revision'])
    lab.run('git', '-C', path, 'checkout', '--detach', 'FETCH_HEAD')
    return path


def go_build(lab, source, package, name):
    toolchain = WORK / 'tools/go/bin/go'
    if not toolchain.exists():
        (WORK / 'tools').mkdir(exist_ok=True)
        lab.run('curl', '-fsSL', 'https://go.dev/dl/go1.27.3.linux-amd64.tar.gz', '-o', WORK / 'tools/go.tar.gz')
        lab.run('tar', '-xzf', WORK / 'tools/go.tar.gz', '-C', WORK / 'tools')
    output = WORK / 'tools' / name
    if not output.exists():
        lab.run(toolchain, 'build', '-p=2', '-o', output, package, cwd=source,
                env=dict(lab.env, CGO_ENABLED='0', GOMAXPROCS='2'), timeout=2400)
    return output


def metadata(lab):
    source = fetch(lab, 'metadata')
    binary = go_build(lab, source, './cmd/ec2-metadata-mock', 'ec2-metadata-mock')
    nodes = json.loads(lab.kube('get', 'nodes', '-o', 'json'))['items']
    for node in nodes:
        name = node['metadata']['name']
        ip = next(a['address'] for a in node['status']['addresses'] if a['type'] == 'InternalIP')
        instance_id = next(identity for identity, node_name in lab.node_instances.items() if node_name == name)
        document = {'accountId': ACCOUNT, 'architecture': 'x86_64', 'instanceId': instance_id,
                    'instanceType': 'm5.large', 'region': REGION, 'availabilityZone': REGION + 'a', 'privateIp': ip}
        config = {'imdsv2': True, 'metadata': {'values': {
            'instance-id': instance_id, 'instance-type': 'm5.large',
            'placement-availability-zone': REGION + 'a', 'placement-region': REGION}},
            'dynamic': {'values': {'instance-identity-document': document}}}
        config_file = lab.private / f'{name}-imds.json'
        config_file.write_text(json.dumps(config))
        lab.run('docker', 'exec', name, 'pkill', '-f',
                '^/usr/local/bin/ec2-metadata-mock --config-file /etc/eksplane-imds.json', check=False)
        lab.run('docker', 'cp', binary, f'{name}:/usr/local/bin/ec2-metadata-mock')
        lab.run('docker', 'cp', config_file, f'{name}:/etc/eksplane-imds.json')
        lab.run('docker', 'exec', '-d', name, '/usr/local/bin/ec2-metadata-mock',
                '--config-file', '/etc/eksplane-imds.json', '--hostname', '0.0.0.0', '--port', '1338')
        lab.wait('IMDSv2 endpoint for ' + name, lambda: requests.get(f'http://{ip}:1338/latest/meta-data/instance-id', timeout=2).status_code == 401)
        token = requests.put(f'http://{ip}:1338/latest/api/token', headers={'X-aws-ec2-metadata-token-ttl-seconds': '60'}, timeout=5).text
        observed = requests.get(f'http://{ip}:1338/latest/meta-data/instance-id', headers={'X-aws-ec2-metadata-token': token}, timeout=5).text
        lab.check('native metadata mock returns the expected identity using IMDSv2: ' + name, observed == instance_id)
        lab.check('Kubernetes node uses the same mapped EC2 identity: ' + name,
                  node['spec'].get('providerID') == f'aws:///{REGION}a/{instance_id}')


def configure_addons(lab):
    existing = lab.kube('-n', 'kube-system', 'get', 'configmap', 'aws-auth', '--ignore-not-found', '-o', 'json').strip()
    if not existing:
        # Managed EKS creates this bootstrap mapping; Kind does not. Derive it
        # from the actual security/EKS outputs before the original add-on root
        # reads and extends it.
        roles = [{'rolearn': lab.eks['eks_node_role_arn'], 'username': 'system:node:{{EC2PrivateDNSName}}',
                  'groups': ['system:bootstrappers', 'system:nodes']}]
        lab.apply({'apiVersion': 'v1', 'kind': 'ConfigMap',
                   'metadata': {'name': 'aws-auth', 'namespace': 'kube-system'},
                   'data': {'mapRoles': yaml.safe_dump(roles)}})
    metadata(lab)
    credentials = [{'name': name, 'valueFrom': {'secretKeyRef': {'name': 'eksplane-emulator', 'key': name}}}
                   for name in ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY']]
    lab.apply({'apiVersion': 'v1', 'kind': 'Secret', 'metadata': {'name': 'eksplane-emulator', 'namespace': 'kube-system'},
               'stringData': {k: lab.env[k] for k in ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY']}})
    endpoint_env = credentials + [{'name': 'AWS_REGION', 'value': REGION},
                                  {'name': 'AWS_EC2_ENDPOINT', 'value': f'http://{GATEWAY}:9298'},
                                  {'name': 'AWS_ENDPOINT_URL', 'value': f'http://{GATEWAY}:9298'},
                                  {'name': 'AWS_EFS_ENDPOINT', 'value': f'http://{GATEWAY}:9298'}]
    imds_env = [{'name': 'NODE_IP', 'valueFrom': {'fieldRef': {'fieldPath': 'status.hostIP'}}},
                {'name': 'AWS_EC2_METADATA_SERVICE_ENDPOINT', 'value': 'http://$(NODE_IP):1338'}]
    path = lab.repo / 'aws/terraform/clusters/eks_addons/lab_override.tf.json'
    overrides = json.loads(path.read_text())
    # The original chart versions, service accounts and role annotations stay in
    # the product configuration. These values replace only execution transports.
    # An upgrade rehearsal installs an older release first. Before chart 3, the load balancer
    # controller's chart rendered envFrom inside env, and the controller used AWS SDK v1 service names.
    controller_tf = (lab.repo / 'aws/terraform/clusters/eks_addons/load_balancer_controller.tf').read_text()
    old_controller = int(re.search(r'(?m)^\s*version\s*=\s*"(\d+)\.', controller_tf)[1]) < 3
    values = {
        'aws_ebs_csi_driver': {'controller': {'env': endpoint_env},
                              'node': {'env': imds_env + endpoint_env, 'metadataSources': 'imds'}},
        'aws_efs_csi_driver': {'controller': {'env': endpoint_env}, 'node': {'env': endpoint_env}},
        'aws_load_balancer_controller': {
            # SDK v2 matches exact service IDs, including spaces and case.
            'awsApiEndpoints': ','.join(f'{service}=http://{GATEWAY}:9298' for service in ['EC2', 'Elastic Load Balancing v2', 'ACM', 'STS']),
            'env': {'AWS_ENDPOINT_URL': f'http://{GATEWAY}:9298', 'AWS_EC2_METADATA_DISABLED': 'true'},
            'enableBackendSecurityGroup': False, 'enableShield': False, 'enableWaf': False,
            'enableWafv2': False, 'envFrom': [{'secretRef': {'name': 'eksplane-emulator'}}]},
        'metrics_server': {'args': ['--kubelet-insecure-tls']},
    }
    if old_controller:
        controller = values['aws_load_balancer_controller']
        del controller['envFrom']
        controller['env'].update({key: lab.env[key] for key in ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY']})
        controller['awsApiEndpoints'] += ',' + ','.join(
            f'{service}=http://{GATEWAY}:9298' for service in ['ec2', 'elasticloadbalancing', 'acm', 'sts', 'wafv2', 'waf-regional', 'shield', 'tagging'])
    releases = {name: {'values': [yaml.safe_dump(value)]} for name, value in values.items()}
    fluent = '''${yamlencode(merge(yamldecode(local.fluentbit_values), {
 cloudWatchLogs = merge(yamldecode(local.fluentbit_values).cloudWatchLogs, {
  endpoint = "GATEWAY", extraOutputs = "port 9297\\ntls.verify Off"
 }),
 env = concat(yamldecode(local.fluentbit_values).env, [
  {name="AWS_ACCESS_KEY_ID",valueFrom={secretKeyRef={name=kubernetes_secret_v1.lab_cloudwatch.metadata[0].name,key="AWS_ACCESS_KEY_ID"}}},
  {name="AWS_SECRET_ACCESS_KEY",valueFrom={secretKeyRef={name=kubernetes_secret_v1.lab_cloudwatch.metadata[0].name,key="AWS_SECRET_ACCESS_KEY"}}},
  {name="AWS_REGION",value="us-west-2"}
 ])
}))}'''.replace('GATEWAY', GATEWAY)
    releases['fluentbit'] = {'values': [fluent]}
    # The namespace is created by Terraform, so its local-only credential Secret
    # has the same explicit dependency. Secret bytes remain inside disposable state.
    extra_resources = {'resource': {'kubernetes_secret_v1': {'lab_cloudwatch': {
        'metadata': [{'name': 'eksplane-emulator', 'namespace': '${kubernetes_namespace_v1.logging.metadata[0].name}'}],
        'data': {key: lab.env[key] for key in ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY']}}}}}
    (path.parent / 'lab_resources.tf.json').write_text(json.dumps(extra_resources, indent=2))
    overrides.setdefault('resource', {})['helm_release'] = releases
    path.write_text(json.dumps(overrides, indent=2))
