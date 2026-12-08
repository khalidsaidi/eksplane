"""Materialize caller configuration and explicit local transport overrides."""
import json
from pathlib import Path
import re

import hcl2
from hcl2.utils import SerializationOptions
import yaml
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization

from lab import ACCOUNT, GATEWAY, REGION

CLUSTERS = ['network', 'security', 'eks', 'storage', 'eks_addons']
ENVIRONMENTS = ['app_deploy', 'aws_deploy', 'eventbridge', 'storage']
OPTIONS = SerializationOptions(with_comments=False, strip_string_quotes=True)


def parse(path):
    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k != '__is_block__'}
        if isinstance(value, list):
            return [clean(v) for v in value]
        return value
    return clean(hcl2.loads(path.read_text(), serialization_options=OPTIONS))


def blocks(root, kind):
    for path in sorted(root.glob('*.tf')):
        if 'override' not in path.name:
            for block in parse(path).get(kind, []):
                for name, value in block.items():
                    yield name, value


def backend(lab, key):
    return {'bucket': 'eksplane-lab-state', 'key': key, 'region': REGION,
            'dynamodb_table': 'eksplane-lab-locks',
            'endpoints': {'s3': 'https://127.0.0.1:9297', 'dynamodb': 'https://127.0.0.1:9297'},
            'skip_credentials_validation': True, 'skip_metadata_api_check': True,
            'skip_requesting_account_id': True, 'use_path_style': True}


def config_path(lab, scope, component, environment=None):
    directory = lab.repo / 'aws/terraform' / scope / component / 'config/non-prod'
    if environment:
        directory /= environment
    directory /= REGION
    directory.mkdir(parents=True, exist_ok=True)
    stem = '-'.join(filter(None, ['non-prod', environment, REGION]))
    return directory / f'{stem}.tfvars'


def configure(lab, scope, component, environment=None, **updates):
    path = config_path(lab, scope, component, environment)
    if path.exists():
        values = parse(path)
    else:
        example = path.with_suffix('.tfvars.example')
        if not example.exists():
            example = config_path(lab, scope, component, 'dev').with_suffix('.tfvars.example')
        values = parse(example)
    values.update(project_name='eksplane-lab', state_bucket='eksplane-lab-state',
                  state_region=REGION, state_key_prefix=f'{REGION}/',
                  aws_region=REGION, cluster_environment='non-prod')
    if environment:
        values['environment'] = environment
    values.update(updates)
    # These materialized files are deliberately inside the disposable copy.
    path.write_text('\n'.join(f'{key} = {json.dumps(value)}' for key, value in values.items()) + '\n')
    state_key = (f'{REGION}/clusters/non-prod/{component}/terraform.tfstate' if scope == 'clusters'
                 else f'{REGION}/environments/{component}/non-prod/{environment}/terraform.tfstate')
    path.with_name(path.stem + '-backend.hcl').write_text(
        '\n'.join(f'{key} = {json.dumps(value)}' for key, value in backend(lab, state_key).items()) + '\n')
    return path


def local_overrides(lab, scope, component):
    root = lab.repo / 'aws/terraform' / scope / component
    endpoints = {name: f'http://{GATEWAY}:9298' for name in [
        'acm', 'autoscaling', 'cloudwatch', 'cloudwatchlogs', 'codebuild', 'ec2', 'ecr',
        'efs', 'eks', 'elasticache', 'elbv2', 'iam', 'route53', 's3', 'secretsmanager',
        'ssm', 'sts', 'dynamodb', 'cloudwatchevents', 'schemas']}
    providers = {}
    credential = {'api_version': 'client.authentication.k8s.io/v1beta1',
                  'command': 'cat', 'args': [str(lab.private / 'kubernetes-credential.json')]}
    for kind, body in blocks(root, 'provider'):
        if kind == 'aws':
            value = {'skip_credentials_validation': True, 'skip_metadata_api_check': True,
                     'skip_requesting_account_id': True, 's3_use_path_style': True,
                     'endpoints': [endpoints], 'max_retries': 2}
            if 'alias' in body:
                value['alias'] = body['alias']
            providers.setdefault('aws', []).append(value)
        elif kind == 'helm':
            providers[kind] = {'kubernetes': {'host': lab.kube_host,
                               'cluster_ca_certificate': '${base64decode(' + json.dumps(lab.kube_ca) + ')}',
                               'exec': credential}}
        elif kind in ['kubernetes', 'kubectl']:
            providers[kind] = {'exec': [credential]}
    data = {}
    for kind, bodies in blocks(root, 'data'):
        if kind == 'terraform_remote_state':
            for name, body in bodies.items():
                state_config = dict(body['config'])
                state_config.update(endpoints={'s3': 'https://127.0.0.1:9297'},
                                    skip_credentials_validation=True, skip_metadata_api_check=True,
                                    skip_requesting_account_id=True, use_path_style=True)
                data.setdefault(kind, {})[name] = {'config': state_config}
    override = {'provider': providers, 'data': data}
    if component == 'network' and scope == 'clusters':
        override['resource'] = {
            'aws_instance': {'bastion': {'availability_zone': '${var.availability_zones[0]}'}},
            'aws_ec2_client_vpn_authorization_rule': {'allow_vpc': {'count': 0}},
            'aws_ec2_client_vpn_network_association': {'assoc': {'count': 0}}}
    if component == 'eks' and scope == 'clusters':
        data['tls_certificate'] = {'eks_oidc': {'url': 'https://127.0.0.1:9297', 'verify_chain': False}}
        override['output'] = {'eks_cluster_endpoint': {'value': lab.kube_host},
                              'eks_cluster_certificate_authority': {'value': lab.kube_ca}}
    if component == 'storage' and scope == 'clusters':
        override['resource'] = {'kubernetes_storage_class': {'efs_sc': {
            'storage_provisioner': 'nfs.csi.k8s.io',
            'parameters': {'server': lab.nfs_ip, 'share': '/shared', 'mountPermissions': '0777'},
            'mount_options': ['nfsvers=4.1']}}}
    if not override.get('data'):
        override.pop('data', None)
    (root / 'lab_override.tf.json').write_text(json.dumps(override, indent=2) + '\n')
    return override


def operator(lab, name, component=None, environment=None, destroy=False, check=True):
    args = ['bash', lab.repo / f'aws/terraform/deploy_{name}.sh', '--cluster-env', 'non-prod',
            '--region', REGION, '--execute', '--auto-approve']
    if component:
        args += ['--component', component]
    if environment:
        args += ['--environments', environment]
    if destroy:
        args.append('--destroy')
    return lab.run(*args, check=check, timeout=2400)


def outputs(lab, component):
    root = lab.repo / 'aws/terraform/clusters' / component
    return {k: v['value'] for k, v in json.loads(lab.run('terraform', f'-chdir={root}', 'output', '-json')).items()}


def prerequisites(lab):
    lab.client('s3').create_bucket(Bucket='eksplane-lab-state', CreateBucketConfiguration={'LocationConstraint': REGION})
    lab.client('s3').create_bucket(Bucket='eksplane-lab-artifacts', CreateBucketConfiguration={'LocationConstraint': REGION})
    lab.client('dynamodb').create_table(TableName='eksplane-lab-locks',
        AttributeDefinitions=[{'AttributeName': 'LockID', 'AttributeType': 'S'}],
        KeySchema=[{'AttributeName': 'LockID', 'KeyType': 'HASH'}], BillingMode='PAY_PER_REQUEST')
    # Table creation is asynchronous; Terraform's first state lock must not race it.
    lab.client('dynamodb').get_waiter('table_exists').wait(TableName='eksplane-lab-locks',
                                                           WaiterConfig={'Delay': 1, 'MaxAttempts': 120})
    zone = lab.client('route53').create_hosted_zone(Name='eksplane.test', CallerReference='eksplane-lab')
    lab.zone = zone['HostedZone']['Id'].split('/')[-1]
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    lab.client('ec2').import_key_pair(KeyName='eksplane-lab-bastion', PublicKeyMaterial=public)
    lab.client('secretsmanager').create_secret(Name='non-prod-eks-ssh-public-key', SecretString=public.decode())
    lab.ami = lab.client('ec2').register_image(Name='eksplane-lab-bastion', Architecture='x86_64',
                                              RootDeviceName='/dev/sda1', VirtualizationType='hvm')['ImageId']


def storage_transport(lab):
    context = lab.repo / 'tests/integration/nfs'
    lab.run('docker', 'build', '-t', 'eksplane-lab/nfs:local', context)
    lab.run('docker', 'run', '-d', '--name', 'eksplane-nfs', '--network', 'eksplane-lab',
             '--privileged', '--mount', 'type=volume,source=eksplane-lab-nfs,target=/export', 'eksplane-lab/nfs:local')
    lab.nfs_ip = lab.run('docker', 'inspect', '--format',
                         '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}', 'eksplane-nfs').strip()
    lab.run('helm', 'upgrade', '--install', 'nfs-csi', 'csi-driver-nfs', '--namespace', 'kube-system',
             '--repo', 'https://raw.githubusercontent.com/kubernetes-csi/csi-driver-nfs/master/charts',
             '--version', 'v4.11.0', '--wait', '--timeout', '5m')


def frontend_transport(lab):
    # Kind has no AWS VPC-CNI ENIs. Use the controller's documented
    # caller-managed security-group mode and configure both sides explicitly.
    client = lab.client('ec2')
    groups = client.describe_security_groups(Filters=[{'Name': 'group-name', 'Values': ['eksplane-lab-ingress']},
                                                       {'Name': 'vpc-id', 'Values': [lab.network['vpc_id']]}])['SecurityGroups']
    lab.frontend_sg = (groups[0]['GroupId'] if groups else client.create_security_group(
        GroupName='eksplane-lab-ingress', Description='Local ingress transport fixture', VpcId=lab.network['vpc_id'])['GroupId'])
    rules = [(lab.frontend_sg, {'IpProtocol': 'tcp', 'FromPort': 80, 'ToPort': 80,
                              'IpRanges': [{'CidrIp': '0.0.0.0/0'}]}),
             (lab.security['eks_nodes_sg_id'], {'IpProtocol': 'tcp', 'FromPort': 8080, 'ToPort': 8080,
                                               'UserIdGroupPairs': [{'GroupId': lab.frontend_sg}]})]
    for group, rule in rules:
        try:
            client.authorize_security_group_ingress(GroupId=group, IpPermissions=[rule])
        except ClientError as error:
            if error.response['Error']['Code'] != 'InvalidPermission.Duplicate':
                raise


def install(lab):
    from gateway import start_gateway
    start_gateway(lab)
    prerequisites(lab)
    tools = lab.private / 'bin'
    tools.mkdir()
    (tools / 'aws').write_text('#!/bin/bash\nset -e\n'
        'if [[ "$1 $2" == "eks update-kubeconfig" ]]; then test -s "$KUBECONFIG"; exit; fi\n'
        'exec /usr/local/bin/aws "$@"\n')
    (tools / 'aws').chmod(0o755)
    lab.env['PATH'] = str(tools) + ':' + lab.env['PATH']
    for component in CLUSTERS:
        updates = {}
        if component == 'network':
            updates = dict(bastion_ami_id=lab.ami, bastion_instance_type='m5.large',
                           bastion_key_name='eksplane-lab-bastion', bastion_ssh_cidrs=[],
                           domain_name='vpn.eksplane.test', route53_zone_id=lab.zone)
        if component == 'eks':
            updates = dict(eks_version='1.37', node_group_desired_capacity=2,
                           node_group_min_capacity=2, node_group_max_capacity=3)
        if component == 'eks_addons':
            updates = {'fluentbit_persistence': {'size': '1Gi', 'storage_class_name': 'efs-sc'}}
        configure(lab, 'clusters', component, **updates)
        if component in ['network', 'security']:
            local_overrides(lab, 'clusters', component)
    operator(lab, 'network')
    operator(lab, 'cluster', 'security')
    lab.network = outputs(lab, 'network')
    lab.security = outputs(lab, 'security')
    frontend_transport(lab)
    # Kind stands in for the managed compute. Assign each node's emulated EC2
    # identity at creation; do not mutate immutable provider IDs after startup.
    lab.node_instances = {}
    for name in ['eksplane-lab-control-plane', 'eksplane-lab-worker', 'eksplane-lab-worker2']:
        instance = lab.client('ec2').run_instances(ImageId=lab.ami, InstanceType='m5.large',
                    MinCount=1, MaxCount=1, SubnetId=lab.network['private_subnet_ids'][0])['Instances'][0]
        lab.node_instances[instance['InstanceId']] = name
    lab.kubernetes()
    storage_transport(lab)
    for component in ['eks', 'storage', 'eks_addons']:
        local_overrides(lab, 'clusters', component)
    operator(lab, 'cluster', 'eks')
    operator(lab, 'cluster', 'storage')
    lab.eks = outputs(lab, 'eks')
    lab.storage = outputs(lab, 'storage')
    from native_components import configure_addons
    configure_addons(lab)
    operator(lab, 'cluster', 'eks_addons')
    for environment in ['dev', 'staging']:
        for component in ENVIRONMENTS:
            values = {'aws_account_id': ACCOUNT, 'region_deploy_artifact': REGION} if component == 'app_deploy' else {}
            configure(lab, 'environments', component, environment, **values)
            local_overrides(lab, 'environments', component)
        operator(lab, 'environment', environment=environment)
    keys = [item['Key'] for item in lab.client('s3').list_objects_v2(Bucket='eksplane-lab-state').get('Contents', [])]
    lab.check('five cluster states and four states per environment', len(keys) == 13, state_keys=keys)
    mounts = lab.client('efs').describe_mount_targets(FileSystemId=lab.storage['efs_id'])['MountTargets']
    lab.check('both configured EFS mount targets exist', len(mounts) == 2)
