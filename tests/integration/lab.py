"""Isolated integration lab. Invoked by run.sh inside its own Docker container."""
from __future__ import annotations

import base64
import configparser
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
import uuid

import boto3
from botocore.config import Config
import yaml

SOURCE = Path('/source')
WORK = Path('/work')
RESULTS = Path('/results')
REGION = 'us-west-2'
ACCOUNT = '000000000000'
def gateway_address():
    saved = WORK / 'private/network.json'
    if saved.is_file():
        return str(ipaddress.ip_address(json.loads(saved.read_text())['gateway']))
    routes = json.loads(subprocess.check_output(['ip', '-j', '-4', 'route'], text=True))
    networks = [ipaddress.ip_network(route['dst'], strict=False) for route in routes if route.get('dst') not in [None, 'default']]
    for candidate in ['172.29.0.0/16', '10.201.0.0/16', '10.202.0.0/16']:
        network = ipaddress.ip_network(candidate)
        if not any(network.overlaps(existing) for existing in networks):
            return str(network.network_address + 1)
    raise RuntimeError('No nonoverlapping subnet is available for the isolated lab')


GATEWAY = gateway_address()


class Lab:
    def __init__(self):
        self.repo = WORK / 'repository'
        self.logs = RESULTS / 'logs'
        self.logs.mkdir(parents=True, exist_ok=True)
        self.private = WORK / 'private'
        self.private.mkdir(mode=0o700, exist_ok=True)
        self.env = dict(os.environ)
        for key in list(self.env):
            if key.startswith(('AWS_', 'KUBE', 'TF_VAR_', 'TF_CLI_ARGS')):
                del self.env[key]
        self.env.update(AWS_EC2_METADATA_DISABLED='true', AWS_REGION=REGION,
                        AWS_DEFAULT_REGION=REGION, EMULATOR_TELEMETRY='off',
                        KUBECONFIG=str(self.private / 'kubeconfig'),
                        TF_IN_AUTOMATION='true', TF_INPUT='false',
                        TF_REGISTRY_CLIENT_TIMEOUT='120')
        self.processes = []
        self.assertions = []
        self.stages = []
        self.sequence = 0
        self.log_prefix = uuid.uuid4().hex[:8]
        self.suite = sys.argv[1] if len(sys.argv) > 1 else 'bootstrap'

    @classmethod
    def attach(cls):
        """Attach a diagnostic command to this container's already bootstrapped lab."""
        lab = cls()
        emulator = Path('/root/.aws/emulator/9297')
        config = configparser.ConfigParser()
        config.read(emulator / 'emulator_credentials')
        values = config[config.sections()[0]]
        lab.ca = emulator / 'ca.pem'
        lab.env.update(AWS_ACCESS_KEY_ID=values['aws_access_key_id'],
                       AWS_SECRET_ACCESS_KEY=values['aws_secret_access_key'],
                       AWS_ENDPOINT_URL='https://127.0.0.1:9297', AWS_CA_BUNDLE=str(lab.ca),
                       AWS_CONFIG_FILE=str(lab.private / 'empty-config'),
                       AWS_SHARED_CREDENTIALS_FILE=str(lab.private / 'empty-credentials'))
        lab.session = boto3.Session(aws_access_key_id=values['aws_access_key_id'],
                                    aws_secret_access_key=values['aws_secret_access_key'], region_name=REGION)
        external = yaml.safe_load(Path(lab.env['KUBECONFIG']).read_text())
        lab.kube_host = external['clusters'][0]['cluster']['server']
        lab.kube_ca = external['clusters'][0]['cluster']['certificate-authority-data']
        lab.kubeconfig = yaml.safe_load(lab.run('kind', 'get', 'kubeconfig', '--name', 'eksplane-lab', '--internal'))
        tools = lab.private / 'bin'
        if tools.is_dir():
            lab.env['PATH'] = str(tools) + ':' + lab.env['PATH']
        return lab

    def run(self, *args, input=None, env=None, cwd=None, check=True, timeout=1800):
        self.sequence += 1
        log = self.logs / f'{self.log_prefix}-{self.sequence:04d}-{Path(str(args[0])).name}.log'
        process = subprocess.run([str(a) for a in args], cwd=cwd or self.repo,
                                 input=input, text=True, capture_output=True,
                                 env=env or self.env, timeout=timeout)
        log.write_text(process.stdout + process.stderr)
        log.chmod(0o600)
        if check and process.returncode:
            raise RuntimeError(f'{Path(str(args[0])).name} exited {process.returncode}; see {log.name}')
        return process.stdout if check else process

    def start(self, name, *args, env=None):
        output = (self.logs / f'{name}.log').open('w')
        process = subprocess.Popen([str(a) for a in args], cwd=self.repo,
                                   stdout=output, stderr=subprocess.STDOUT, env=env or self.env)
        self.processes.append((process, output))
        return process

    def wait(self, description, predicate, timeout=300):
        end = time.monotonic() + timeout
        error = None
        while time.monotonic() < end:
            try:
                result = predicate()
                if result:
                    return result
            except Exception as exc:
                error = type(exc).__name__
            time.sleep(2)
        raise TimeoutError(f'{description} did not become ready ({error or "condition false"})')

    def check(self, name, condition, **observed):
        result = {'name': name, 'passed': bool(condition), 'observed': observed,
                  'stage': self.stages[-1]['name'] if self.stages else None}
        self.assertions.append(result)
        self.save()
        if not condition:
            raise AssertionError(name)

    def save(self):
        (RESULTS / 'result.json').write_text(json.dumps({
            'suite': self.suite, 'stages': self.stages, 'assertions': self.assertions,
            'complete': False, 'paid_aws_resources': False,
        }, indent=2) + '\n')

    def client(self, name):
        return self.session.client(name, region_name=REGION,
                                   endpoint_url='https://127.0.0.1:9297',
                                   verify=str(self.ca), config=Config(retries={'max_attempts': 2}))

    def kube(self, *args, **kwargs):
        return self.run('kubectl', '--kubeconfig', self.env['KUBECONFIG'], *args, **kwargs)

    def apply(self, *objects):
        return self.kube('apply', '-f', '-', input=yaml.safe_dump_all(objects))

    def snapshot(self):
        self.repo.mkdir()
        tracked = subprocess.check_output(['git', '-c', 'safe.directory=/source', '-C', str(SOURCE),
                                           'ls-files', '-z']).decode().split('\0')
        paths = {Path(name) for name in tracked if name}
        # Include edits to the test runner during development, while excluding
        # all ignored caller tfvars, backends, credentials and runtime artifacts.
        added = subprocess.check_output(['git', '-c', 'safe.directory=/source', '-C', str(SOURCE),
                                          'ls-files', '--others', '--exclude-standard', '-z', '--', 'tests/integration/']).decode().split('\0')
        for name in added:
            path = Path(name)
            if name and (path.suffix in ['.py', '.sh', '.js', '.cjs', '.mjs', '.json', '.md', '.txt', '.yaml', '.yml', '.bash', '.conf', '.patch'] or path.name == 'Dockerfile'):
                paths.add(path)
        for path in sorted(paths):
            source = SOURCE / path
            if source.is_symlink():
                raise RuntimeError('The integration snapshot does not follow symlinks: ' + str(path))
            if source.is_file():
                destination = self.repo / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
        hashes = {}
        for folder in ['aws', 'deployment']:
            for path in sorted((self.repo / folder).rglob('*')):
                if path.is_file():
                    hashes[str(path.relative_to(self.repo))] = hashlib.sha256(path.read_bytes()).hexdigest()
        harness = {str(path.relative_to(self.repo)): hashlib.sha256(path.read_bytes()).hexdigest()
                   for path in sorted((self.repo / 'tests/integration').rglob('*')) if path.is_file()}
        revision = subprocess.check_output(['git', '-c', 'safe.directory=/source', '-C', str(SOURCE), 'rev-parse', 'HEAD'], text=True).strip()
        (RESULTS / 'source.json').write_text(json.dumps({'checkout_commit': revision, 'platform_sha256': hashes,
                                                       'test_harness_sha256': harness}, indent=2) + '\n')
        self.initial_hashes = hashes

    def bootstrap(self):
        (self.private / 'network.json').write_text(json.dumps({'gateway': GATEWAY}))
        # Delegate only this container's private cgroup subtree before starting
        # the nested daemon. Otherwise runc can create threaded cgroups which
        # cannot host Kind's systemd nodes on cgroup-v2 hosts (including WSL).
        cgroup = Path('/sys/fs/cgroup')
        if (cgroup / 'cgroup.controllers').exists():
            if Path('/proc/1/cgroup').read_text().strip() != '0::/':
                raise RuntimeError('The lab requires its own private cgroup namespace')
            init = cgroup / 'lab-init'
            init.mkdir(exist_ok=True)
            for pid in (cgroup / 'cgroup.procs').read_text().split():
                try:
                    (init / 'cgroup.procs').write_text(pid)
                except ProcessLookupError:
                    pass
            (cgroup / 'cgroup.subtree_control').write_text(
                ' '.join('+' + name for name in (cgroup / 'cgroup.controllers').read_text().split()))
        self.start('dockerd', 'dockerd', '--host=unix:///var/run/docker.sock',
                   '--storage-driver=overlay2', '--insecure-registry=registry:5000',
                   '--insecure-registry=127.0.0.1:5001')
        self.wait('isolated Docker daemon', lambda: self.run('docker', 'info', check=False).returncode == 0)
        self.run('docker', 'network', 'create', '--subnet=' + str(ipaddress.ip_network(GATEWAY + '/16', strict=False)), 'eksplane-lab')
        self.start('aws-emulator', 'aws-emulator', '-p', '9297',
                   env=dict(self.env, EMULATOR_BIND_ADDRESS='0.0.0.0'))
        emulator = Path('/root/.aws/emulator/9297')
        self.wait('AWS Emulator credentials', lambda: (emulator / 'emulator_credentials').is_file())
        config = configparser.ConfigParser()
        config.read(emulator / 'emulator_credentials')
        values = config[config.sections()[0]]
        self.env.update(AWS_ACCESS_KEY_ID=values['aws_access_key_id'],
                        AWS_SECRET_ACCESS_KEY=values['aws_secret_access_key'],
                        AWS_ENDPOINT_URL='https://127.0.0.1:9297',
                        AWS_CA_BUNDLE=str(emulator / 'ca.pem'),
                        AWS_CONFIG_FILE=str(self.private / 'empty-config'),
                        AWS_SHARED_CREDENTIALS_FILE=str(self.private / 'empty-credentials'))
        for filename in ['empty-config', 'empty-credentials']:
            (self.private / filename).touch(mode=0o600)
        self.ca = emulator / 'ca.pem'
        self.session = boto3.Session(aws_access_key_id=values['aws_access_key_id'],
                                     aws_secret_access_key=values['aws_secret_access_key'], region_name=REGION)
        self.wait('AWS Emulator API', lambda: self.client('sts').get_caller_identity())
        self.check('cold AWS inventory is empty',
                   not self.client('s3').list_buckets()['Buckets'] and
                   not self.client('eks').list_clusters()['clusters'] and
                   not self.client('codebuild').list_projects()['projects'])

    def kubernetes(self):
        nodes = []
        for instance_id, name in self.node_instances.items():
            control_plane = name.endswith('control-plane')
            patch = {'kind': 'InitConfiguration' if control_plane else 'JoinConfiguration',
                     'nodeRegistration': {'kubeletExtraArgs': {
                         'provider-id': f'aws:///{REGION}a/{instance_id}',
                         'node-labels': f'topology.kubernetes.io/region={REGION},topology.kubernetes.io/zone={REGION}a,node.kubernetes.io/instance-type=m5.large'}}}
            nodes.append({'role': 'control-plane' if control_plane else 'worker',
                          'kubeadmConfigPatches': [yaml.safe_dump(patch)]})
        kind = {'kind': 'Cluster', 'apiVersion': 'kind.x-k8s.io/v1alpha4',
                'nodes': nodes,
                'containerdConfigPatches': ['[plugins."io.containerd.grpc.v1.cri".registry]\n  config_path = "/etc/containerd/certs.d"']}
        (self.private / 'kind.yaml').write_text(yaml.safe_dump(kind))
        self.run('kind', 'create', 'cluster', '--name', 'eksplane-lab', '--config', self.private / 'kind.yaml',
                 '--image', 'kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5', '--kubeconfig', self.env['KUBECONFIG'], '--wait', '180s', '--retain',
                 env=dict(self.env, KIND_EXPERIMENTAL_DOCKER_NETWORK='eksplane-lab'))
        self.kube('wait', '--for=condition=Ready', 'nodes', '--all', '--timeout=180s')
        self.kube('-n', 'kube-system', 'rollout', 'status', 'deployment/coredns', '--timeout=180s')
        for name in self.node_instances.values():
            # Kind needs privileged containers, but the CSI tests must not see
            # pre-existing host disks. Remove their device nodes from each
            # container's private /dev; the block adapter exposes only owned loops.
            self.run('docker', 'exec', name, 'find', '/dev', '-xdev', '-type', 'b', '-delete')
        self.kubeconfig = yaml.safe_load(self.run('kind', 'get', 'kubeconfig', '--name', 'eksplane-lab', '--internal'))
        cluster = self.kubeconfig['clusters'][0]['cluster']
        user = self.kubeconfig['users'][0]['user']
        # Terraform runs outside the inner Docker network and uses Kind's published endpoint.
        external = yaml.safe_load(Path(self.env['KUBECONFIG']).read_text())
        self.kube_host = external['clusters'][0]['cluster']['server']
        self.kube_ca = cluster['certificate-authority-data']
        credential = {'kind': 'ExecCredential', 'apiVersion': 'client.authentication.k8s.io/v1beta1',
                      'status': {'clientCertificateData': base64.b64decode(user['client-certificate-data']).decode(),
                                 'clientKeyData': base64.b64decode(user['client-key-data']).decode()}}
        credential_file = self.private / 'kubernetes-credential.json'
        credential_file.write_text(json.dumps(credential))
        credential_file.chmod(0o600)
        self.check('cold Kubernetes has no application environments',
                   not {'dev', 'staging'} & {n['metadata']['name'] for n in json.loads(self.kube('get', 'ns', '-o', 'json'))['items']})

    def cluster_state(self):
        # Best effort: leave the workload state of a failed stage in the private logs.
        if not Path(self.env.get('KUBECONFIG', '')).is_file():
            return

        def capture(name, *command):
            try:
                process = subprocess.run([str(item) for item in command], text=True, capture_output=True,
                                         env=self.env, timeout=60)
            except Exception:
                return ''
            target = self.logs / f'failure-{name}.log'
            target.write_text(process.stdout + process.stderr)
            target.chmod(0o600)
            return process.stdout

        kubectl = ['kubectl', '--request-timeout=30s']
        capture('nodes', *kubectl, 'get', 'nodes', '-o', 'wide')
        capture('pods', *kubectl, 'get', 'pods', '-A', '-o', 'wide')
        capture('events', *kubectl, 'get', 'events', '-A', '--sort-by=.lastTimestamp')
        capture('nfs-server', 'docker', 'logs', '--tail', '60', 'eksplane-nfs')
        try:
            pods = json.loads(subprocess.run([*kubectl, 'get', 'pods', '-A', '-o', 'json'], text=True,
                                             capture_output=True, env=self.env, timeout=60).stdout)['items']
        except Exception:
            return
        for pod in pods:
            namespace, name = pod['metadata']['namespace'], pod['metadata']['name']
            for container in pod.get('status', {}).get('containerStatuses', []):
                if container.get('restartCount', 0) or not container.get('ready'):
                    for label, previous in (('previous', ['--previous']), ('current', [])):
                        capture(f'{namespace}-{name}-{container["name"]}-{label}', *kubectl, '-n', namespace,
                                'logs', name, '-c', container['name'], '--tail=60', *previous)

    def stage(self, name, fn):
        print(f'\n== {name} ==', flush=True)
        record = {'name': name, 'status': 'running', 'started': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
        self.stages.append(record)
        self.save()
        begun = time.monotonic()
        try:
            fn(self)
        except Exception as error:
            record.update(status='failed', error=str(error), seconds=round(time.monotonic() - begun))
            self.save()
            self.cluster_state()
            raise
        record.update(status='passed', seconds=round(time.monotonic() - begun))
        self.save()


def main():
    # This module cannot accidentally operate the caller's host Docker daemon.
    if not Path('/.dockerenv').exists() or not SOURCE.is_dir() or not RESULTS.is_dir():
        raise SystemExit('Use bash tests/integration/run.sh; do not run lab.py on the host.')
    from scenarios import SCENARIOS, REQUIRED
    suite = sys.argv[1]
    if suite not in REQUIRED:
        raise SystemExit('Unknown integration suite')
    lab = Lab()
    try:
        lab.snapshot()
        for name in REQUIRED[suite]:
            lab.stage(name, SCENARIOS[name])
        summary = json.loads((RESULTS / 'result.json').read_text())
        if suite in ('all', 'upgrade'):
            # Every check must be described in plain words, and every described behaviour exercised.
            import proven
            summary['proven'] = [{key: row[key] for key in ('area', 'proves', 'ran', 'passed')}
                                 for row in proven.verify_complete(lab.assertions, suite)]
        summary['complete'] = True
        (RESULTS / 'result.json').write_text(json.dumps(summary, indent=2) + '\n')
        print('All selected scenarios passed. Results: ' + str(RESULTS / 'result.json'))
        if suite == 'practice':
            import practice
            practice.serve(lab)
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
    finally:
        if hasattr(lab, 'delivery'):
            lab.delivery.stop.set()
        # End only the owned nodes while NFS and API adapters are still alive.
        # Avoid systemd poweroff: its host-wide sync can wait on unrelated mounts
        # because nested containers still share the host kernel.
        if Path('/var/run/docker.sock').exists():
            nodes = subprocess.run(['docker', 'ps', '-q', '--filter',
                                    'label=io.x-k8s.kind.cluster=eksplane-lab'],
                                   capture_output=True, text=True, timeout=30)
            if nodes.returncode == 0 and nodes.stdout.strip():
                subprocess.run(['docker', 'kill', '--signal=KILL', *nodes.stdout.split()],
                               check=True, timeout=180)
        if hasattr(lab, 'gateway'):
            lab.gateway.shutdown()
        for process, output in reversed(lab.processes):
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            output.close()
        for device in getattr(lab, 'block_devices', {}).values():
            result = subprocess.run(['losetup', '--list', '--json', device['loop']], capture_output=True, text=True)
            if result.returncode == 0:
                loop = json.loads(result.stdout)['loopdevices'][0]
                if loop['back-file'] == device['backing'] and Path(device['backing']).parent == lab.private:
                    subprocess.run(['losetup', '-d', device['loop']], check=True)
        if 'LAB_UID' in os.environ and 'LAB_GID' in os.environ:
            for directory, _, files in os.walk(RESULTS):
                for name in files:
                    os.chown(Path(directory) / name, int(os.environ['LAB_UID']), int(os.environ['LAB_GID']), follow_symlinks=False)
                os.chown(directory, int(os.environ['LAB_UID']), int(os.environ['LAB_GID']))


if __name__ == '__main__':
    main()
