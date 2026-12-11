"""Execute Terraform-created CodeBuild projects using AWS's local agent."""
import hashlib
import io
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import subprocess
import threading
import time
import uuid
import zipfile

import requests
import yaml

from lab import ACCOUNT, GATEWAY, REGION, SOURCE, WORK
from native_components import fetch

SERVICES = ['catalog', 'carts', 'checkout', 'orders', 'ui']
SERVICE_PATHS = {'catalog': 'src/catalog', 'carts': 'src/cart', 'checkout': 'src/checkout',
                 'orders': 'src/orders', 'ui': 'src/ui'}
REGISTRY = f'{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com'


class Delivery:
    def __init__(self, lab):
        self.lab = lab
        self.agent = fetch(lab, 'codebuild') / 'local_builds/codebuild_build.sh'
        self.source = fetch(lab, 'retail')
        self.runs = []
        self.secrets = {}
        self.stop = threading.Event()

    def setup(self):
        lab = self.lab
        lab.run('docker', 'run', '-d', '--name', 'registry', '--network', 'eksplane-lab',
                '-p', '127.0.0.1:5001:5000', '--mount', 'type=volume,source=eksplane-registry,target=/var/lib/registry',
                'registry:3.1.4')
        lab.run('docker', 'run', '-d', '--privileged', '--name', 'eksplane-builder', '--network', 'eksplane-lab',
                '-e', 'DOCKER_TLS_CERTDIR=', '--mount', 'type=volume,source=eksplane-builder,target=/var/lib/docker',
                'docker:29.10.1-dind', '--insecure-registry=registry:5000', '--insecure-registry=registry-readonly:5000')
        lab.wait('separate empty application builder', lambda:
                 lab.run('docker', 'exec', 'eksplane-builder', 'docker', 'info', check=False).returncode == 0)
        images = lab.run('docker', 'exec', 'eksplane-builder', 'docker', 'image', 'ls', '-q').strip()
        lab.check('application build daemon starts without cached images', not images)
        lab.run('docker', 'build', '-t', 'eksplane-runner:local', SOURCE / 'tests/integration/runner')
        nodes = json.loads(lab.kube('get', 'nodes', '-o', 'json'))['items']
        hosts = f'server = "https://{REGISTRY}"\n[host."http://registry:5000"]\n  capabilities = ["pull", "resolve"]\n'
        hosts_path = lab.private / 'registry-hosts.toml'
        hosts_path.write_text(hosts)
        for node in nodes:
            name = node['metadata']['name']
            directory = '/etc/containerd/certs.d/' + REGISTRY
            lab.run('docker', 'exec', name, 'mkdir', '-p', directory)
            lab.run('docker', 'cp', hosts_path, f'{name}:{directory}/hosts.toml')
        threading.Thread(target=self.connect_agent_network, daemon=True).start()

    def connect_agent_network(self):
        # AWS's launcher creates these fixed container names. All live inside
        # the lab daemon, and builds run serially; no host containers are touched.
        while not self.stop.wait(.25):
            for name in ['agent-resources-agent-1', 'agent-resources-build-1']:
                result = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True)
                if result.returncode == 0:
                    networks = json.loads(result.stdout)[0]['NetworkSettings']['Networks']
                    if 'eksplane-lab' not in networks:
                        subprocess.run(['docker', 'network', 'connect', 'eksplane-lab', name], capture_output=True)

    def fixture_commit(self):
        lab = self.lab
        for service, directory in SERVICE_PATHS.items():
            for relative in ['Dockerfile', 'chart/Chart.yaml']:
                if not (self.source / directory / relative).is_file():
                    raise RuntimeError(f'The pinned application is missing {service}: {directory}/{relative}')
        for environment in ['dev', 'staging']:
            directory = self.source / 'deploy' / environment
            directory.mkdir(parents=True, exist_ok=True)
            for service in SERVICES:
                values = yaml.safe_load((SOURCE / f'tests/integration/fixtures/{service}.yaml').read_text())
                if service == 'ui':
                    values['ingress']['hosts'] = [f'{environment}.eksplane.test']
                    values['ingress']['annotations'].update({
                        'alb.ingress.kubernetes.io/security-groups': lab.frontend_sg,
                        'alb.ingress.kubernetes.io/manage-backend-security-group-rules': 'false'})
                (directory / (service + '.yaml')).write_text(yaml.safe_dump(values))
        (self.source / 'image.json').write_text('application-owned file\n')
        (self.source / 'failure.Dockerfile').write_text('FROM busybox:1.37.0\nRUN exit 17\n')
        lab.run('git', '-C', self.source, 'config', 'user.name', 'Eksplane integration fixture')
        lab.run('git', '-C', self.source, 'config', 'user.email', 'integration@example.invalid')
        lab.run('git', '-C', self.source, 'add', 'deploy', 'image.json', 'failure.Dockerfile')
        lab.run('git', '-C', self.source, 'commit', '-m', 'Configure isolated retail integration environments')
        return lab.run('git', '-C', self.source, 'rev-parse', 'HEAD').strip()

    def run_agent(self, command, run_id, timeout):
        # AWS's launcher uses docker -it. Supply its own PTY so this also works
        # from a noninteractive fresh clone or CI job, without requiring host stdin.
        master, slave = pty.openpty()
        process = subprocess.Popen([str(value) for value in command], cwd=self.lab.repo, env=self.lab.env,
                                   stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
        os.close(slave)
        output = bytearray()
        deadline = time.monotonic() + timeout
        try:
            with (self.lab.logs / (run_id + '-agent.log')).open('wb') as log:
                os.fchmod(log.fileno(), 0o600)
                while True:
                    if time.monotonic() > deadline:
                        os.killpg(process.pid, signal.SIGTERM)
                        raise TimeoutError('CodeBuild local agent exceeded the project timeout')
                    if select.select([master], [], [], 1)[0]:
                        try:
                            chunk = os.read(master, 65536)
                        except OSError:
                            break
                        if not chunk:
                            break
                        output.extend(chunk)
                        log.write(chunk)
                        log.flush()
                    elif process.poll() is not None:
                        break
            return subprocess.CompletedProcess(command, process.wait(timeout=15), output.decode(errors='replace'), '')
        finally:
            os.close(master)
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()

    def execute(self, project_name, source_version=None, overrides=None, expected_failure=False, fault=None):
        lab = self.lab
        run_id = project_name + '-' + uuid.uuid4().hex[:10]
        folder = WORK / 'runs' / run_id
        source = folder / 'source'
        folder.mkdir(parents=True, mode=0o700)
        record = {'id': run_id, 'project': project_name, 'status': 'running', 'fault': fault,
                  'agent_log': run_id + '-agent.log'}
        self.runs.append(record)
        exported = folder / 'artifacts'
        exported.mkdir()
        try:
            project = lab.client('codebuild').batch_get_projects(names=[project_name])['projects'][0]
            revision = source_version or project['sourceVersion']
            if not re.fullmatch(r'[0-9a-f]{40}', revision):
                raise ValueError('Expected a full pinned source revision')
            # The practice environment builds applications mounted under /apps; every
            # other project uses the pinned sample application.
            location = project['source'].get('location') or ''
            origin = Path(location) if location.startswith('/apps/') else self.source
            lab.run('git', 'clone', '--quiet', '--no-local', '--no-checkout', origin, source)
            lab.run('git', '-C', source, 'checkout', '--quiet', '--detach', revision)
            spec = project['source']['buildspec']
            recipe = next((name for name in ['build-image', 'deploy-helm']
                           if spec == (lab.repo / f'deployment/buildspecs/{name}.yml').read_text()), None)
            if recipe is None:
                raise ValueError('The configured project must contain an unchanged platform recipe')
            (source / 'buildspec.yml').write_text(spec)
            settings = {v['name']: v['value'] for v in project['environment']['environmentVariables']}
            settings.update(overrides or {})
            # Practice only: an application without its own chart or values gets the
            # platform's workload chart and a minimal values file in this build's copy.
            chart = settings.pop('EKSPLANE_LAB_SUPPLY_CHART', None)
            values = settings.pop('EKSPLANE_LAB_SUPPLY_VALUES', None)
            settings.update(BASH_ENV='/opt/eksplane-test-transport.bash',
                            AWS_ACCESS_KEY_ID=lab.env['AWS_ACCESS_KEY_ID'],
                            AWS_SECRET_ACCESS_KEY=lab.env['AWS_SECRET_ACCESS_KEY'],
                            AWS_REGION=REGION, AWS_DEFAULT_REGION=REGION,
                            AWS_ENDPOINT_URL=f'http://{GATEWAY}:9298', AWS_EC2_METADATA_DISABLED='true',
                            DOCKER_BUILDKIT='1')
            if chart:
                shutil.copytree(lab.repo / 'deployment/charts/workload', source / chart)
            if values:
                target = source / settings['HELM_VALUES_FILE']
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(yaml.safe_dump(json.loads(values)))
            if recipe == 'deploy-helm':
                (source / '.eksplane-kubeconfig').write_text(yaml.safe_dump(lab.kubeconfig))
            envfile = folder / 'build.env'
            envfile.write_text(''.join(f'{key}={value}\n' for key, value in settings.items()))
            envfile.chmod(0o600)
            command = ['bash', self.agent, '-l', 'public.ecr.aws/codebuild/local-builds@sha256:ccb19bdd7af94e4dc761e4c58c267e9455c28ec68d938086b4dc1cf8fe6b0940',
                       '-i', project['environment']['image'], '-a', exported,
                       '-s', source, '-e', envfile]
            if project['environment'].get('privilegedMode'):
                command.append('-d')
            # An image build downloads from public package mirrors, which fail now and then. A build
            # that is meant to pass gets two more tries; one that still fails, fails the run. Builds
            # with an injected fault, or expected to fail, run once.
            attempts = 1 if expected_failure or fault or recipe != 'build-image' else 3
            for attempt in range(1, attempts + 1):
                result = self.run_agent(command, run_id, project['timeoutInMinutes'] * 60)
                phases = dict(re.findall(r'Phase complete: (\w+) State: (\w+)', result.stdout + result.stderr))
                if phases.get('BUILD') != 'FAILED' or attempt == attempts:
                    break
                lab.run('docker', 'rm', '-f', 'agent-resources-agent-1', 'agent-resources-build-1', check=False)
                for leftover in exported.iterdir():
                    shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink()
            record['attempts'] = attempt
            record.update(recipe=recipe, source_revision=revision, phases=phases,
                          buildspec_sha256=hashlib.sha256(spec.encode()).hexdigest())
            if result.returncode or any(phases.get(p) != 'SUCCEEDED' for p in ['PRE_BUILD', 'BUILD', 'POST_BUILD']):
                raise RuntimeError('Official CodeBuild local agent reported a failed build; see ' + run_id + '-agent.log')
            if recipe == 'build-image':
                if phases.get('UPLOAD_ARTIFACTS') != 'SUCCEEDED':
                    raise RuntimeError('Local agent did not export artifacts')
                artifact = (exported / 'artifacts.zip').read_bytes()
                bucket = project['artifacts']['location']
                key = f'{run_id}/image.zip'
                lab.client('s3').put_object(Bucket='eksplane-missing-bucket' if fault == 'upload' else bucket,
                                            Key=key, Body=artifact)
                downloaded = lab.client('s3').get_object(Bucket=bucket, Key=key + '.absent' if fault == 'download' else key)['Body'].read()
                if artifact != downloaded:
                    raise AssertionError('Artifact changed during its S3 round trip')
                with zipfile.ZipFile(io.BytesIO(downloaded)) as archive:
                    if archive.namelist() != ['image.json']:
                        raise AssertionError('Unexpected artifact files')
                    receipt = json.loads(archive.read('image.json'))
                if receipt['image'] != settings['IMAGE_REPOSITORY'] + ':' + settings['IMAGE_TAG']:
                    raise AssertionError('Receipt does not identify the requested image')
                record['artifact'] = {'sha256': hashlib.sha256(artifact).hexdigest(), 'receipt': receipt}
                record['manifest_digest'] = self.digest(settings['IMAGE_REPOSITORY'].split('/', 1)[1], settings['IMAGE_TAG'])
            # The sample application carries a file a build must not rewrite; other applications have no such file.
            if origin == self.source and (source / 'image.json').read_text() != 'application-owned file\n':
                raise AssertionError('Build changed the application-owned image.json')
            record['status'] = 'passed'
        except Exception as error:
            record.update(status='failed', error=str(error), error_type=type(error).__name__)
            if isinstance(getattr(error, 'response', None), dict):
                record['error_code'] = error.response.get('Error', {}).get('Code')
            if not expected_failure:
                raise
        finally:
            (folder / 'build.env').unlink(missing_ok=True)
            (source / '.eksplane-kubeconfig').unlink(missing_ok=True)
            lab.run('docker', 'rm', '-f', 'agent-resources-agent-1', 'agent-resources-build-1', check=False)
            (lab.logs / 'delivery-results.json').write_text(json.dumps(self.runs, indent=2) + '\n')
        if expected_failure:
            lab.check('delivery rejects injected ' + str(fault or 'build') + ' failure', record['status'] == 'failed')
        return record

    def manifest(self, repository, tag):
        # Docker 29 pushes an image index; earlier releases push a single manifest.
        # A registry answers 404 for a tag whose media type the request does not accept.
        return requests.get(f'http://127.0.0.1:5001/v2/{repository}/manifests/{tag}', headers={'Accept': ', '.join([
            'application/vnd.oci.image.index.v1+json', 'application/vnd.docker.distribution.manifest.list.v2+json',
            'application/vnd.oci.image.manifest.v1+json', 'application/vnd.docker.distribution.manifest.v2+json'])}, timeout=15)

    def digest(self, repository, tag):
        response = self.manifest(repository, tag)
        response.raise_for_status()
        digest = response.headers['Docker-Content-Digest']
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            raise AssertionError('Registry returned an invalid digest')
        return digest
