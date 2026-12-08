"""Configuration-only environment lifecycle through the existing operators."""
import copy
import json
import secrets

import yaml

from platform_setup import blocks, configure, config_path, local_overrides, operator, parse, ENVIRONMENTS


def pod_ids(lab, namespace):
    pods = json.loads(lab.kube('-n', namespace, 'get', 'pods', '-o', 'json'))['items']
    return sorted(pod['metadata']['uid'] for pod in pods if not pod['metadata'].get('deletionTimestamp'))


def deploy(lab, namespace, values, fail=False):
    path = lab.private / 'lifecycle.values.yaml'
    path.write_text(yaml.safe_dump(values))
    spec = yaml.safe_load((lab.repo / 'deployment/buildspecs/deploy-helm.yml').read_text())
    commands = [command for phase in ['pre_build', 'build'] for command in spec['phases'][phase]['commands']]
    env = dict(lab.env, EKS_CLUSTER_NAME=lab.eks['eks_cluster_id'], CLUSTER_REGION='us-west-2',
               NAMESPACE=namespace, RELEASE_NAME='fixture', HELM_CHART=str(lab.repo / 'deployment/charts/workload'),
               HELM_VALUES_FILE=str(path), IMAGE_REPOSITORY='busybox', IMAGE_TAG='1.37.0',
               HELM_ATOMIC='true', HELM_TIMEOUT='90s')
    result = lab.run('bash', '-euc', '\n'.join(commands), env=env, check=not fail)
    if fail:
        lab.check('failed migration fails the original release recipe', result.returncode != 0)


def run(lab):
    environment = 'lifecycle-test'
    before = {name: pod_ids(lab, name) for name in ['dev', 'staging']}
    secret_name = 'eksplane-lab/lifecycle/credentials'
    first_secret, second_secret = secrets.token_hex(16), secrets.token_hex(16)
    lab.client('secretsmanager').create_secret(Name=secret_name, SecretString=json.dumps({'password': first_secret}))
    project = parse(lab.repo / 'deployment/examples/build-project.tfvars.example')['codebuild_projects']['image']
    project.update(repository_url='https://github.com/aws-containers/retail-store-sample-app.git',
                   source_version=lab.run('git', '-C', lab.delivery.source, 'rev-parse', 'HEAD').strip(),
                   image='eksplane-runner:local')
    project['environment_variables'] = []
    for component in ENVIRONMENTS:
        updates = {}
        if component == 'app_deploy':
            updates = {'aws_account_id': '000000000000', 'region_deploy_artifact': 'us-west-2',
                       'codebuild_projects': {'probe': project},
                       'config_maps': {'runtime': {'APP_MODE': 'first'}},
                       'application_secrets': {'fixture-credentials': {'source_secret_id': secret_name,
                                                                      'keys': {'PASSWORD': 'password'}}}}
        if component == 'eventbridge':
            updates = {'event_buses': ['eksplane-lifecycle-test']}
        if component == 'storage':
            updates = {'volumes': {'data': {'size': '1Gi', 'volume_handle': lab.storage['efs_id'] + ':/shared/lifecycle',
                                           'access_modes': ['ReadWriteMany']}}}
        configure(lab, 'environments', component, environment, **updates)
        local_overrides(lab, 'environments', component)
    storage = lab.repo / 'aws/terraform/environments/storage'
    # Derive the entire spec from the product, rather than restating capacity,
    # reservation or retention rules in the fixture and potentially masking a bug.
    resource = next(value['application'] for kind, value in blocks(storage, 'resource')
                    if kind == 'kubernetes_persistent_volume' and 'application' in value)
    spec = copy.deepcopy(resource['spec'])
    csi = spec[0]['persistent_volume_source'][0]['csi'][0]
    attributes = csi.get('volume_attributes', {})
    if not isinstance(attributes, dict):
        raise RuntimeError('Review the local EFS transport for the changed volume-attribute expression')
    csi['volume_attributes'] = dict(attributes, encryptInTransit='false', mounttargetip=lab.nfs_ip)
    (storage / 'lab_efs_override.tf.json').write_text(json.dumps({
        'resource': {'kubernetes_persistent_volume': {'application': {'spec': spec}}}}, indent=2))
    lab.run('docker', 'exec', 'eksplane-nfs', 'mkdir', '-p', '/export/lifecycle')
    operator(lab, 'environment', environment=environment)
    namespace_uid = json.loads(lab.kube('get', 'namespace', environment, '-o', 'json'))['metadata']['uid']
    claim_uid = json.loads(lab.kube('-n', environment, 'get', 'pvc/data', '-o', 'json'))['metadata']['uid']
    values = {'kind': 'StatefulSet', 'command': ['sh', '-ec'],
              'args': ['test -f /data/marker || echo retained > /data/marker; exec sleep 86400'],
              'envFrom': [{'configMapRef': {'name': 'runtime'}}, {'secretRef': {'name': 'fixture-credentials'}}],
              'volumes': [{'name': 'data', 'persistentVolumeClaim': {'claimName': 'data'}},
                          {'name': 'config', 'configMap': {'name': 'runtime'}}],
              'volumeMounts': [{'name': 'data', 'mountPath': '/data'}, {'name': 'config', 'mountPath': '/config'}]}
    deploy(lab, environment, values)
    def execute(*args):
        return lab.kube('-n', environment, 'exec', 'fixture-0', '--', *args).strip()
    lab.check('workload consumes caller configuration and secret',
              execute('printenv', 'APP_MODE') == 'first' and execute('printenv', 'PASSWORD') == first_secret)
    lab.check('stateful workload has stable peer DNS', bool(execute('nslookup', 'fixture-0.fixture-peers.' + environment + '.svc.cluster.local')))
    lab.client('secretsmanager').put_secret_value(SecretId=secret_name, SecretString=json.dumps({'password': second_secret}))
    configure(lab, 'environments', 'app_deploy', environment, config_maps={'runtime': {'APP_MODE': 'second'}})
    operator(lab, 'environment', 'app_deploy', environment)
    lab.wait('projected configuration refresh', lambda: execute('cat', '/config/APP_MODE') == 'second', timeout=180)
    lab.check('existing process environment stays unchanged until rollout', execute('printenv', 'APP_MODE') == 'first')
    values['podAnnotations'] = {'configuration-revision': 'second'}
    deploy(lab, environment, values)
    lab.check('explicit release loads rotated values and retains data', execute('printenv', 'APP_MODE') == 'second' and
              execute('printenv', 'PASSWORD') == second_secret and execute('cat', '/data/marker') == 'retained')
    failed = dict(values, migration={'enabled': True, 'image': 'busybox:1.38.0', 'command': ['sh', '-ec'],
                                     'args': ['echo migration-side-effect >/data/migration; exit 17'],
                                     'volumes': [{'name': 'data', 'persistentVolumeClaim': {'claimName': 'data'}}],
                                     'volumeMounts': [{'name': 'data', 'mountPath': '/data'}]})
    deploy(lab, environment, failed, fail=True)
    status = json.loads(lab.run('helm', 'status', 'fixture', '-n', environment, '-o', 'json'))
    lab.check('atomic release preserves running state without undoing application data writes',
              status['info']['status'] == 'deployed' and execute('cat', '/data/migration') == 'migration-side-effect' and
              execute('cat', '/data/marker') == 'retained')
    deploy(lab, environment, values)
    previous_pod = json.loads(lab.kube('-n', environment, 'get', 'pod/fixture-0', '-o', 'json'))['metadata']['uid']
    lab.kube('-n', environment, 'delete', 'pod/fixture-0', '--wait=true')
    lab.kube('-n', environment, 'rollout', 'status', 'statefulset/fixture', '--timeout=180s')
    current_pod = json.loads(lab.kube('-n', environment, 'get', 'pod/fixture-0', '-o', 'json'))['metadata']['uid']
    lab.check('stateful pod replacement retains data', current_pod != previous_pod and execute('cat', '/data/marker') == 'retained')
    # Make a later component invalid and verify preflight prevents earlier deletion.
    storage_inputs = config_path(lab, 'environments', 'storage', environment)
    valid_inputs = storage_inputs.read_text()
    storage_inputs.write_text(valid_inputs + '\nvolumes = {\n')
    try:
        rejected = operator(lab, 'environment', environment=environment, destroy=True, check=False)
        lab.check('later-component validation blocks teardown before namespace deletion',
                  rejected.returncode != 0 and execute('cat', '/data/marker') == 'retained')
    finally:
        storage_inputs.write_text(valid_inputs)
    operator(lab, 'environment', environment=environment, destroy=True)
    lab.check('teardown removes namespace and static PV',
              not lab.kube('get', 'namespace', environment, '--ignore-not-found', '-o', 'name').strip() and
              not lab.kube('get', 'pv', environment + '.data', '--ignore-not-found', '-o', 'name').strip())
    for component in ENVIRONMENTS:
        key = f'us-west-2/environments/{component}/non-prod/{environment}/terraform.tfstate'
        state = json.loads(lab.client('s3').get_object(Bucket='eksplane-lab-state', Key=key)['Body'].read())
        lab.check('teardown leaves no managed resources in ' + component,
                  not [resource for resource in state.get('resources', []) if resource.get('mode') == 'managed'])
    projects = lab.client('codebuild').batch_get_projects(names=[environment + '-probe'])
    lab.check('CodeBuild project removal is confirmed by API readback', not projects['projects'])
    lab.check('environment event bus is removed',
              not any(bus['Name'] == 'eksplane-lifecycle-test' for bus in lab.client('events').list_event_buses()['EventBuses']))
    operator(lab, 'environment', environment=environment)
    deploy(lab, environment, values)
    new_namespace = json.loads(lab.kube('get', 'namespace', environment, '-o', 'json'))['metadata']['uid']
    new_claim = json.loads(lab.kube('-n', environment, 'get', 'pvc/data', '-o', 'json'))['metadata']['uid']
    lab.check('recreated environment reuses retained storage with new resource identities',
              new_namespace != namespace_uid and new_claim != claim_uid and execute('cat', '/data/marker') == 'retained')
    lab.check('dev and staging pod identities are unaffected by neighboring environment lifecycle',
              before == {name: pod_ids(lab, name) for name in ['dev', 'staging']})
