"""Real authentication/webhook/JWT execution with explicit local STS backends."""
import base64
import http.server
import json
import os
from pathlib import Path
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import boto3
from botocore.exceptions import ClientError
import requests
import yaml

from lab import GATEWAY, REGION, SOURCE, WORK
from native_components import fetch, go_build
from platform_setup import config_path, operator, parse


def certificate(lab, name, domains):
    cert, key = lab.private / (name + '.pem'), lab.private / (name + '.key')
    san = ','.join('IP:' + value if value.replace('.', '').isdigit() else 'DNS:' + value for value in domains)
    lab.run('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2',
            '-subj', '/CN=Eksplane local integration', '-addext', 'subjectAltName=' + san,
            '-keyout', key, '-out', cert)
    key.chmod(0o600)
    return cert, key


def restart_api(lab, settings):
    node = 'eksplane-lab-control-plane'
    previous = lab.run('docker', 'exec', node, 'crictl', 'ps', '--name', 'kube-apiserver', '-q').strip()
    manifest = yaml.safe_load(lab.run('docker', 'exec', node, 'cat', '/etc/kubernetes/manifests/kube-apiserver.yaml'))
    command = manifest['spec']['containers'][0]['command']
    for flag, values in settings.items():
        command[:] = [item for item in command if not item.startswith('--' + flag + '=')]
        command.extend('--' + flag + '=' + value for value in values)
    path = lab.private / 'apiserver.yaml'
    path.write_text(yaml.safe_dump(manifest))
    lab.run('docker', 'cp', path, node + ':/etc/kubernetes/eksplane-apiserver.tmp')
    lab.run('docker', 'exec', node, 'mv', '/etc/kubernetes/eksplane-apiserver.tmp', '/etc/kubernetes/manifests/kube-apiserver.yaml')
    lab.wait('new API server container', lambda:
             (current if (current := lab.run('docker', 'exec', node, 'crictl', 'ps', '--name', 'kube-apiserver', '-q').strip())
              and current != previous else None), timeout=240)
    lab.wait('Kubernetes API after authentication configuration', lambda:
             lab.kube('--request-timeout=5s', 'get', '--raw=/readyz', check=False).returncode == 0, timeout=240)


def issuer_and_sts(lab):
    issuer = lab.eks['eks_cluster_identity_oidc_issuer']
    issuer_host = urllib.parse.urlparse(issuer).hostname
    sts_host = 'sts.' + REGION + '.amazonaws.com'
    cert, key = certificate(lab, 'identity-gateway', [issuer_host, sts_host, GATEWAY])
    with Path('/etc/hosts').open('a') as stream:
        stream.write(f'\n127.0.0.1 {issuer_host} {sts_host}\n')
    lab.issuer = issuer
    lab.identity_ca = cert
    lab.jwks = json.loads(lab.kube('get', '--raw=/openid/v1/jwks'))
    prefix = urllib.parse.urlparse(issuer).path
    upstream_tls = ssl.create_default_context(cafile=str(lab.ca))

    class IdentityGateway(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            host = self.headers.get('Host', '').split(':')[0]
            if host == issuer_host:
                if self.path == prefix + '/.well-known/openid-configuration':
                    value = {'issuer': issuer, 'jwks_uri': issuer + '/keys', 'response_types_supported': ['id_token'],
                             'subject_types_supported': ['public'], 'id_token_signing_alg_values_supported': ['RS256']}
                elif self.path in [prefix + '/keys', prefix + '/.well-known/jwks.json']:
                    value = lab.jwks
                else:
                    return self.send_error(404)
                payload, status, content_type = json.dumps(value).encode(), 200, 'application/json'
            elif host == sts_host:
                request = urllib.request.Request('https://127.0.0.1:9297' + self.path,
                    headers={k: v for k, v in self.headers.items() if k.lower() != 'connection'})
                try:
                    response = urllib.request.urlopen(request, context=upstream_tls, timeout=15)
                except urllib.error.HTTPError as error:
                    response = error
                payload, status = response.read(), response.status
                content_type = response.headers.get('Content-Type', 'text/xml')
                # Emulator releases that already answer in JSON need no conversion.
                if status == 200 and 'application/json' in self.headers.get('Accept', '') and payload.lstrip().startswith(b'<'):
                    root = ET.fromstring(payload)
                    result = root.find('{*}GetCallerIdentityResult')
                    if result is None:
                        return self.send_error(502)
                    identity = {item.tag.split('}')[-1]: item.text for item in result}
                    payload = json.dumps({'GetCallerIdentityResponse': {'GetCallerIdentityResult': identity}}).encode()
                    content_type = 'application/json'
            else:
                return self.send_error(404)
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass  # Signed URLs and tokens must not appear in HTTP access logs.

    server = http.server.ThreadingHTTPServer(('0.0.0.0', 443), IdentityGateway)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    lab.identity_gateway = server


def signed_authentication(lab):
    binary = go_build(lab, fetch(lab, 'authenticator'), './cmd/aws-iam-authenticator', 'aws-iam-authenticator')
    directory = lab.private / 'authenticator'
    directory.mkdir()
    configuration = {'clusterID': lab.eks['eks_cluster_id'],
                     'server': {'hostname': GATEWAY, 'address': GATEWAY, 'port': 21365, 'backendMode': ['EKSConfigMap']}}
    config = directory / 'config.yaml'
    config.write_text(yaml.safe_dump(configuration))
    webhook_config = directory / 'webhook.yaml'
    lab.start('iam-authenticator', binary, 'server', '-c', config, '--state-dir', directory,
              '--kubeconfig', lab.env['KUBECONFIG'], '--generate-kubeconfig', webhook_config, '--region', REGION,
              env=dict(lab.env, SSL_CERT_FILE=str(lab.identity_ca)))
    lab.wait('authenticator webhook configuration', lambda: webhook_config.exists())
    lab.run('docker', 'cp', webhook_config, 'eksplane-lab-control-plane:/etc/kubernetes/pki/eksplane-authenticator.yaml')
    restart_api(lab, {'authentication-token-webhook-config-file': ['/etc/kubernetes/pki/eksplane-authenticator.yaml'],
                      'authentication-token-webhook-cache-ttl': ['0s']})
    trust = json.dumps({'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Principal': {'AWS': '*'}, 'Action': 'sts:AssumeRole'}]})
    roles = {}
    for name in ['eksplane-test-operator', 'eksplane-test-unmapped']:
        roles[name] = lab.client('iam').create_role(RoleName=name, AssumeRolePolicyDocument=trust)['Role']['Arn']
    configmap = json.loads(lab.kube('-n', 'kube-system', 'get', 'configmap', 'aws-auth', '-o', 'json'))
    original = yaml.safe_load(configmap['data'].get('mapRoles', '[]')) or []
    mapping = {'rolearn': roles['eksplane-test-operator'], 'username': 'eksplane-test-operator', 'groups': ['eksplane-test-readers']}
    def set_mapping(items):
        lab.kube('-n', 'kube-system', 'patch', 'configmap', 'aws-auth', '--type=merge',
                 '-p', json.dumps({'data': {'mapRoles': yaml.safe_dump(items)}}))
    set_mapping(original + [mapping])
    lab.apply({'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role', 'metadata': {'name': 'test-pod-reader', 'namespace': 'dev'},
               'rules': [{'apiGroups': [''], 'resources': ['pods'], 'verbs': ['get', 'list']}]},
              {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'RoleBinding', 'metadata': {'name': 'test-pod-reader', 'namespace': 'dev'},
               'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': 'test-pod-reader'},
               'subjects': [{'kind': 'Group', 'name': 'eksplane-test-readers', 'apiGroup': 'rbac.authorization.k8s.io'}]})

    def request(role, namespace, cluster=None, tamper=False):
        credentials = lab.client('sts').assume_role(RoleArn=role, RoleSessionName='eksplane-test')['Credentials']
        env = dict(lab.env, AWS_ACCESS_KEY_ID=credentials['AccessKeyId'], AWS_SECRET_ACCESS_KEY=credentials['SecretAccessKey'],
                   AWS_SESSION_TOKEN=credentials['SessionToken'], AWS_ENDPOINT_URL_STS=f'https://sts.{REGION}.amazonaws.com',
                   AWS_CA_BUNDLE=str(lab.identity_ca))
        result = subprocess.run(['/usr/local/bin/aws', 'eks', 'get-token', '--cluster-name', cluster or lab.eks['eks_cluster_id'],
                                 '--region', REGION], env=env, text=True, capture_output=True, check=True)
        token = json.loads(result.stdout)['status']['token']
        if tamper:
            encoded = token.removeprefix('k8s-aws-v1.')
            url = base64.urlsafe_b64decode(encoded + '===').decode()
            parsed = urllib.parse.urlsplit(url)
            query = urllib.parse.parse_qsl(parsed.query)
            query = [(key, (('0' if value[0] != '0' else '1') + value[1:]) if key.lower() == 'x-amz-signature' else value)
                     for key, value in query]
            changed = urllib.parse.urlunsplit(parsed._replace(query=urllib.parse.urlencode(query)))
            token = 'k8s-aws-v1.' + base64.urlsafe_b64encode(changed.encode()).decode().rstrip('=')
        target = lab.private / 'signed-token-kubeconfig'
        target.write_text(yaml.safe_dump({'apiVersion': 'v1', 'kind': 'Config', 'current-context': 'test',
            'clusters': [{'name': 'test', 'cluster': {'server': lab.kube_host, 'certificate-authority-data': lab.kube_ca}}],
            'contexts': [{'name': 'test', 'context': {'cluster': 'test', 'user': 'test'}}],
            'users': [{'name': 'test', 'user': {'token': token}}]}))
        target.chmod(0o600)
        return lab.run('kubectl', '--kubeconfig', target, '--request-timeout=15s', '-n', namespace, 'get', 'pods', check=False)

    lab.wait('mapped signed-token access', lambda: request(roles['eksplane-test-operator'], 'dev').returncode == 0)
    forbidden = request(roles['eksplane-test-operator'], 'staging')
    lab.check('signed identity can read dev and is denied staging', 'Forbidden' in forbidden.stderr)
    for name, cluster in [('eksplane-test-unmapped', None), ('eksplane-test-operator', 'wrong-cluster')]:
        rejected = request(roles[name], 'dev', cluster)
        lab.check('unmapped identity or wrong-cluster token rejected: ' + name,
                  rejected.returncode != 0 and any(s in rejected.stderr for s in ['Unauthorized', 'logged in']))
    rejected = request(roles['eksplane-test-operator'], 'dev', tamper=True)
    lab.check('tampered AWS signature is rejected by the authentication path',
              rejected.returncode != 0 and any(s in rejected.stderr for s in ['Unauthorized', 'logged in']))
    set_mapping(original)
    lab.wait('mapping removal revokes signed-token access', lambda:
             'Unauthorized' in request(roles['eksplane-test-operator'], 'dev').stderr)
    set_mapping(original + [mapping])
    lab.wait('restored mapping restores access', lambda: request(roles['eksplane-test-operator'], 'dev').returncode == 0)
    operator(lab, 'cluster', 'eks_addons')
    retained = json.loads(lab.kube('-n', 'kube-system', 'get', 'configmap', 'aws-auth', '-o', 'json'))
    lab.check('original add-on operator preserves caller access mapping',
              mapping in (yaml.safe_load(retained['data']['mapRoles']) or []))


def projected_exchange(lab):
    # Capture a genuinely signed token with the previous issuer for the unknown
    # issuer rejection, rather than conflating that case with a broken signature.
    old_token = lab.kube('-n', 'logs', 'create', 'token', 'fluent-bit', '--audience=sts.amazonaws.com').strip()
    old_issuer = json.loads(base64.urlsafe_b64decode(old_token.split('.')[1] + '==='))['iss']
    restart_api(lab, {'service-account-issuer': [lab.issuer, old_issuer], 'api-audiences': [lab.issuer + ',' + old_issuer]})
    webhook = go_build(lab, fetch(lab, 'identity-webhook'), '.', 'pod-identity-webhook')
    cert, key = certificate(lab, 'pod-webhook', [GATEWAY])
    lab.start('pod-identity-webhook', webhook, '--in-cluster=false', '--kubeconfig', lab.env['KUBECONFIG'],
              '--port=8443', '--tls-cert', cert, '--tls-key', key,
              '--aws-default-region', REGION, '--sts-regional-endpoint=true')
    lab.wait('Pod Identity Webhook', lambda: requests.get(f'https://{GATEWAY}:8443/healthz', verify=str(cert), timeout=3).status_code == 200)
    lab.apply({'apiVersion': 'admissionregistration.k8s.io/v1', 'kind': 'MutatingWebhookConfiguration',
        'metadata': {'name': 'eksplane-test-pod-identity'}, 'webhooks': [{
            'name': 'identity.eksplane.test', 'admissionReviewVersions': ['v1', 'v1beta1'],
            'sideEffects': 'None', 'failurePolicy': 'Fail',
            'objectSelector': {'matchLabels': {'eksplane.test/identity': 'true'}},
            'clientConfig': {'url': f'https://{GATEWAY}:8443/mutate', 'caBundle': base64.b64encode(cert.read_bytes()).decode()},
            'rules': [{'operations': ['CREATE'], 'apiGroups': [''], 'apiVersions': ['v1'], 'resources': ['pods']}]}]})
    source = fetch(lab, 'localemu')
    lab.run('git', '-C', source, 'apply', SOURCE / 'tests/integration/patches/localemu-sts.patch')
    venv = lab.private / 'localemu-venv'
    # LocalEmu runs on the Python the lab image pins for it, not the image's own.
    lab.run('uv', 'venv', '--python', os.environ['LOCALEMU_PYTHON'], venv)
    lab.run('uv', 'pip', 'install', '--python', venv / 'bin/python', '-e', source, timeout=2400)
    env = dict(lab.env, GATEWAY_LISTEN='0.0.0.0:4566', IAM_ENFORCEMENT='1',
               ROOT_ACCESS_KEYS=lab.env['AWS_ACCESS_KEY_ID'], SERVICES='iam,sts,logs,events',
               REQUESTS_CA_BUNDLE=str(lab.identity_ca), SSL_CERT_FILE=str(lab.identity_ca),
               LOCALEMU_VOLUME_DIR=str(lab.private / 'localemu-data'))
    lab.start('localemu', venv / 'bin/python', '-m', 'localemu.runtime.main', env=env)
    def backend(name):
        return lab.session.client(name, region_name=REGION, endpoint_url='http://127.0.0.1:4566')
    lab.wait('LocalEmu IAM enforcement backend', lambda: backend('sts').get_caller_identity(), timeout=300)
    source_provider = lab.client('iam').get_open_id_connect_provider(OpenIDConnectProviderArn=lab.eks['eks_oidc_provider_arn'])
    created = backend('iam').create_open_id_connect_provider(Url=lab.issuer,
        ClientIDList=source_provider['ClientIDList'], ThumbprintList=source_provider['ThumbprintList'])
    lab.check('credential backend uses the generated issuer/provider identity',
              created['OpenIDConnectProviderArn'] == lab.eks['eks_oidc_provider_arn'])
    sa = json.loads(lab.kube('-n', 'logs', 'get', 'serviceaccount', 'fluent-bit', '-o', 'json'))
    arn = sa['metadata']['annotations']['eks.amazonaws.com/role-arn']
    role_name = arn.rsplit('/', 1)[-1]
    role = lab.client('iam').get_role(RoleName=role_name)['Role']
    trust = role['AssumeRolePolicyDocument']
    backend('iam').create_role(RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust))
    attachments = lab.client('iam').list_attached_role_policies(RoleName=role_name)['AttachedPolicies']
    for index, attachment in enumerate(attachments):
        policy = lab.client('iam').get_policy(PolicyArn=attachment['PolicyArn'])['Policy']
        document = lab.client('iam').get_policy_version(PolicyArn=attachment['PolicyArn'], VersionId=policy['DefaultVersionId'])['PolicyVersion']['Document']
        backend('iam').put_role_policy(RoleName=role_name, PolicyName='generated-' + str(index), PolicyDocument=json.dumps(document))
    lab.apply({'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': 'identity-probe', 'namespace': 'logs',
               'labels': {'eksplane.test/identity': 'true'}},
        'spec': {'serviceAccountName': 'fluent-bit', 'containers': [{
            'name': 'probe', 'image': 'public.ecr.aws/aws-cli/aws-cli:2.44.11', 'command': ['sh', '-c', 'sleep 86400'],
            'env': [{'name': 'AWS_ENDPOINT_URL', 'value': f'http://{GATEWAY}:4566'},
                    {'name': 'AWS_REGION', 'value': REGION}, {'name': 'AWS_EC2_METADATA_DISABLED', 'value': 'true'},
                    {'name': 'AWS_SHARED_CREDENTIALS_FILE', 'value': '/dev/null'}, {'name': 'AWS_CONFIG_FILE', 'value': '/dev/null'}]}]}})
    lab.kube('-n', 'logs', 'wait', '--for=condition=Ready', 'pod/identity-probe', '--timeout=240s')
    pod = json.loads(lab.kube('-n', 'logs', 'get', 'pod', 'identity-probe', '-o', 'json'))
    injected = {item['name']: item.get('value') for item in pod['spec']['containers'][0]['env']}
    lab.check('actual webhook injects projected-token identity without static keys',
              injected.get('AWS_ROLE_ARN') == arn and 'AWS_WEB_IDENTITY_TOKEN_FILE' in injected and
              'AWS_ACCESS_KEY_ID' not in injected and 'AWS_SECRET_ACCESS_KEY' not in injected)
    verify_projected_credentials(lab, backend, arn, old_token, injected)


def verify_projected_credentials(lab, backend, arn, old_token, injected):
    role_name = arn.rsplit('/', 1)[-1]
    token = lab.kube('-n', 'logs', 'exec', 'identity-probe', '--', 'cat', injected['AWS_WEB_IDENTITY_TOKEN_FILE']).strip()
    jwt_source = fetch(lab, 'jwt-verify')
    lab.run('npm', 'ci', cwd=jwt_source)
    lab.run('npm', 'run', 'dist', cwd=jwt_source)
    token_file = lab.private / 'projected-token'
    token_file.write_text(token)
    token_file.chmod(0o600)
    verify = lab.private / 'verify-token.cjs'
    verify.write_text('const fs=require("fs"); const {JwtVerifier}=require(process.argv[2]);\n'
        'JwtVerifier.create({issuer:process.argv[3],jwksUri:process.argv[3]+"/keys",audience:"sts.amazonaws.com"}).verify(fs.readFileSync(process.argv[4],"utf8"))'
        '.then(p=>{if(p.sub!=="system:serviceaccount:logs:fluent-bit")process.exit(2); console.log("signature and claims verified")})'
        '.catch(e=>{console.error(e.constructor.name+": "+e.message);process.exit(1)});\n')
    lab.run('node', verify, jwt_source, lab.issuer, token_file, env=dict(lab.env, NODE_EXTRA_CA_CERTS=str(lab.identity_ca)))
    lab.check('AWS JWT verifier validates the actual projected token', True)
    identity = json.loads(lab.kube('-n', 'logs', 'exec', 'identity-probe', '--', 'aws', 'sts', 'get-caller-identity'))
    lab.check('SDK web-identity provider obtains the configured role', '/'+role_name+'/' in identity['Arn'])
    def aws(*args, check=True):
        return lab.kube('-n', 'logs', 'exec', 'identity-probe', '--', 'aws', *args, check=check)
    group = '/aws/eks/' + lab.eks['eks_cluster_id'] + '/containers'
    stream = 'pod-identity-probe'
    aws('logs', 'create-log-group', '--log-group-name', group)
    aws('logs', 'create-log-stream', '--log-group-name', group, '--log-stream-name', stream)
    aws('logs', 'put-log-events', '--log-group-name', group, '--log-stream-name', stream,
        '--log-events', json.dumps([{'timestamp': int(time.time() * 1000), 'message': 'projected token write'}]))
    events = backend('logs').get_log_events(logGroupName=group, logStreamName=stream)['events']
    denied = aws('logs', 'delete-log-group', '--log-group-name', group, check=False)
    lab.check('assumed role permits writes and denies deletion',
              any(event['message'] == 'projected token write' for event in events) and
              denied.returncode != 0 and 'AccessDenied' in denied.stderr and
              bool(backend('logs').describe_log_groups(logGroupNamePrefix=group)['logGroups']))
    verify_negative_tokens(lab, backend, arn, old_token, token, jwt_source, verify, token_file)


def verify_negative_tokens(lab, backend, arn, old_token, token, jwt_source, verify, token_file):
    lab.apply({'apiVersion': 'v1', 'kind': 'ServiceAccount', 'metadata': {'name': 'wrong-subject', 'namespace': 'logs'}})
    wrong_subject = lab.kube('-n', 'logs', 'create', 'token', 'wrong-subject', '--audience=sts.amazonaws.com').strip()
    wrong_audience = lab.kube('-n', 'logs', 'create', 'token', 'fluent-bit', '--audience=wrong-audience').strip()
    pieces = token.split('.')
    pieces[2] = ('A' if pieces[2][0] != 'A' else 'B') + pieces[2][1:]
    cases = [('wrong-subject', wrong_subject, arn), ('wrong-audience', wrong_audience, arn),
             ('tampered-signature', '.'.join(pieces), arn), ('unknown-issuer', old_token, arn),
             ('missing-role', token, arn + '-missing')]
    for name, candidate, target in cases:
        expected_jwt_error = {'wrong-audience': 'JwtInvalidAudienceError', 'tampered-signature': 'JwtInvalidSignatureError',
                              'unknown-issuer': 'JwtInvalidIssuerError'}.get(name)
        if expected_jwt_error:
            token_file.write_text(candidate)
            rejected = lab.run('node', verify, jwt_source, lab.issuer, token_file,
                               env=dict(lab.env, NODE_EXTRA_CA_CERTS=str(lab.identity_ca)), check=False)
            lab.check('AWS JWT verifier rejects ' + name, rejected.returncode != 0 and expected_jwt_error in rejected.stderr)
        try:
            backend('sts').assume_role_with_web_identity(RoleArn=target, RoleSessionName='negative-case', WebIdentityToken=candidate)
        except ClientError as error:
            lab.check('STS rejects ' + name, error.response['Error']['Code'] in ['AccessDenied', 'InvalidIdentityToken'])
        else:
            lab.check('STS rejects ' + name, False)
    token_file.unlink()
    policy_checks(lab)


def policy_checks(lab):
    """Evaluate generated custom policies with an independent IAM interpreter."""
    source = lab.client('iam')
    documents, cases = {}, []
    def read_role(name):
        role = source.get_role(RoleName=name)['Role']
        documents[role['Arn']] = []
        for index, attached in enumerate(source.list_attached_role_policies(RoleName=name)['AttachedPolicies']):
            policy = source.get_policy(PolicyArn=attached['PolicyArn'])['Policy']
            document = source.get_policy_version(PolicyArn=attached['PolicyArn'], VersionId=policy['DefaultVersionId'])['PolicyVersion']['Document']
            documents[role['Arn']].append(document)
        for policy_name in source.list_role_policies(RoleName=name)['PolicyNames']:
            documents[role['Arn']].append(source.get_role_policy(RoleName=name, PolicyName=policy_name)['PolicyDocument'])
        return role['Arn']
    def check(role, action, resource, allowed, context=None):
        cases.append({'role': role, 'action': action, 'resource': resource, 'allowed': allowed,
                      'context': context or {}, 'policies': documents[role]})
    logging = read_role('non-prod-us-west-2-fluent-bit-role')
    group = 'arn:aws:logs:us-west-2:000000000000:log-group:/aws/eks/' + lab.eks['eks_cluster_id'] + '/containers'
    check(logging, 'logs:PutLogEvents', group + ':log-stream:pod-test', True)
    check(logging, 'logs:CreateLogGroup', group, True)
    check(logging, 'logs:DeleteLogGroup', group, False)
    check(logging, 'secretsmanager:GetSecretValue', 'arn:aws:secretsmanager:us-west-2:000000000000:secret:unrelated-abcdef', False)
    service_account = json.loads(lab.kube('-n', 'kube-system', 'get', 'serviceaccount', 'aws-load-balancer-controller', '-o', 'json'))
    name = service_account['metadata']['annotations']['eks.amazonaws.com/role-arn'].rsplit('/', 1)[-1]
    load_balancer = read_role(name)
    resource = 'arn:aws:elasticloadbalancing:us-west-2:000000000000:loadbalancer/app/eksplane-test/1234567890123456'
    check(load_balancer, 'elasticloadbalancing:DescribeLoadBalancers', '*', True)
    check(load_balancer, 'elasticloadbalancing:CreateLoadBalancer', resource, True,
          {'aws:RequestTag/elbv2.k8s.aws/cluster': lab.eks['eks_cluster_id']})
    check(load_balancer, 'elasticloadbalancing:CreateLoadBalancer', resource, False)
    check(load_balancer, 'elasticloadbalancing:DeleteLoadBalancer', resource, True,
          {'aws:ResourceTag/elbv2.k8s.aws/cluster': lab.eks['eks_cluster_id']})
    check(load_balancer, 'elasticloadbalancing:DeleteLoadBalancer', resource, False)
    check(load_balancer, 'iam:CreateUser', 'arn:aws:iam::000000000000:user/unrelated', False)
    if hasattr(lab, 'event_queues'):
        names = lab.client('codebuild').list_projects()['projects']
        candidates = [project['arn'] for project in lab.client('codebuild').batch_get_projects(names=names)['projects']]
        candidates.append('arn:aws:codebuild:us-west-2:000000000000:project/unconfigured-project')
        for environment in ['dev', 'staging']:
            configuration = parse(config_path(lab, 'environments', 'eventbridge', environment))
            permitted = {rule['codebuild_project_arn'] for rule in configuration['rules'].values()}
            role = read_role('eksplane-lab-' + environment + '-us-west-2-events')
            for project in candidates:
                check(role, 'codebuild:StartBuild', project, project in permitted)
            for project in permitted:
                check(role, 'codebuild:DeleteProject', project, False)
    import shutil
    directory = lab.private / 'policy-engine'
    shutil.copytree(SOURCE / 'tests/integration/policy', directory)
    lab.run('npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund', cwd=directory)
    result = json.loads(lab.run('node', directory / 'evaluate.cjs', input=json.dumps(cases), cwd=directory))
    for item in result:
        lab.check('generated policy decision: ' + item['role'].rsplit('/', 1)[-1] + '/' + item['action'] + '/' + item['resource'],
                  (item['actual'] == 'Allowed') == item['allowed'],
                  expected='Allowed' if item['allowed'] else 'Denied', actual=item['actual'])


def run(lab):
    issuer_and_sts(lab)
    signed_authentication(lab)
    projected_exchange(lab)
