"""Exercise real CSI drivers; only the cloud storage transport is local."""
import json
import os
from pathlib import Path
import re
import threading
import time


def pod(name, namespace, node, claim, redis=False):
    container = {'name': 'probe', 'image': 'redis:8.12.1' if redis else 'busybox:1.38.0',
                 'command': ['redis-server', '--appendonly', 'yes', '--dir', '/data'] if redis else ['sleep', '86400'],
                 'volumeMounts': [{'name': 'data', 'mountPath': '/data'}]}
    return {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': name, 'namespace': namespace},
            'spec': {'nodeName': node, 'containers': [container],
                     'volumes': [{'name': 'data', 'persistentVolumeClaim': {'claimName': claim}}]}}


def ready(lab, namespace, name):
    lab.kube('-n', namespace, 'wait', '--for=condition=Ready', 'pod/' + name, '--timeout=240s')


def execute(lab, namespace, name, *command):
    return lab.kube('-n', namespace, 'exec', name, '--', *command).strip()


def claim(name, namespace, storage_class, modes):
    return {'apiVersion': 'v1', 'kind': 'PersistentVolumeClaim', 'metadata': {'name': name, 'namespace': namespace},
            'spec': {'storageClassName': storage_class, 'accessModes': modes,
                     'resources': {'requests': {'storage': '1Gi'}}}}


def bound(lab, namespace, name):
    def current():
        item = json.loads(lab.kube('-n', namespace, 'get', 'pvc', name, '-o', 'json'))
        return item if item.get('status', {}).get('phase') == 'Bound' else None
    return lab.wait('bound claim ' + name, current)


def shared(lab, namespace, workers):
    filesystem = lab.storage['efs_id']
    lab.run('docker', 'exec', 'eksplane-nfs', 'mkdir', '-p', '/export/native-efs')
    pv = {'apiVersion': 'v1', 'kind': 'PersistentVolume', 'metadata': {'name': 'eksplane-native-efs'},
          'spec': {'capacity': {'storage': '1Gi'}, 'accessModes': ['ReadWriteMany'], 'storageClassName': '',
                   'persistentVolumeReclaimPolicy': 'Retain',
                   'claimRef': {'name': 'shared', 'namespace': namespace},
                   'csi': {'driver': 'efs.csi.aws.com', 'volumeHandle': filesystem + ':/shared/native-efs',
                           'volumeAttributes': {'encryptInTransit': 'false', 'mounttargetip': lab.nfs_ip}}}}
    pvc = claim('shared', namespace, '', ['ReadWriteMany'])
    pvc['spec']['volumeName'] = 'eksplane-native-efs'
    lab.apply(pv, pvc, pod('shared-a', namespace, workers[0], 'shared'), pod('shared-b', namespace, workers[1], 'shared'))
    ready(lab, namespace, 'shared-a')
    ready(lab, namespace, 'shared-b')
    # Flush this file, not every filesystem on the shared host kernel.
    execute(lab, namespace, 'shared-a', 'sh', '-ec', 'dd if=/dev/urandom of=/data/payload bs=1048576 count=1 conv=fsync')
    first = execute(lab, namespace, 'shared-a', 'sha256sum', '/data/payload').split()[0]
    second = execute(lab, namespace, 'shared-b', 'sha256sum', '/data/payload').split()[0]
    lab.check('native EFS driver shares actual bytes across workers', first == second, sha256=first)
    execute(lab, namespace, 'shared-b', 'sh', '-ec', 'echo second-node | dd of=/data/payload oflag=append conv=notrunc,fsync')
    expected = execute(lab, namespace, 'shared-b', 'sha256sum', '/data/payload').split()[0]
    lab.check('both EFS clients can write', expected != first and
              execute(lab, namespace, 'shared-a', 'sha256sum', '/data/payload').split()[0] == expected)
    lab.kube('-n', namespace, 'delete', 'pod', 'shared-a', '--wait=true')
    source = lab.nfs_ip + ':/shared/native-efs'
    lab.wait('native EFS unmount after removing its last pod on the first worker', lambda:
             lab.run('docker', 'exec', workers[0], 'findmnt', '-rn', '-S', source, check=False).returncode == 1)
    lab.apply(pod('shared-a', namespace, workers[0], 'shared'))
    ready(lab, namespace, 'shared-a')
    lab.check('native EFS remount preserves bytes',
              execute(lab, namespace, 'shared-a', 'sha256sum', '/data/payload').split()[0] == expected)
    before_orders = None
    if hasattr(lab, 'delivery'):
        from application_cases import orders
        before_orders = {name: orders(lab, name) for name in ['dev', 'staging']}
    outcome = {}
    def synchronous_write():
        try:
            execute(lab, namespace, 'shared-a', 'sh', '-ec', 'echo recovered | dd of=/data/outage-marker conv=fsync')
            outcome['completed'] = True
        except Exception as error:
            outcome['error'] = str(error)
    lab.run('docker', 'pause', 'eksplane-nfs')
    writer = threading.Thread(target=synchronous_write)
    writer.start()
    try:
        time.sleep(8)
        blocked = writer.is_alive()
    finally:
        lab.run('docker', 'unpause', 'eksplane-nfs')
    writer.join(timeout=120)
    lab.check('synchronous storage write waits for the server and recovers', blocked and
              outcome.get('completed') is True and execute(lab, namespace, 'shared-a', 'cat', '/data/outage-marker') == 'recovered')
    if before_orders is not None:
        lab.check('shared-storage interruption preserves both environments orders',
                  before_orders == {name: orders(lab, name) for name in ['dev', 'staging']})
    lab.apply({'apiVersion': 'storage.k8s.io/v1', 'kind': 'StorageClass',
               'metadata': {'name': 'eksplane-native-efs-ap'}, 'provisioner': 'efs.csi.aws.com',
               'parameters': {'provisioningMode': 'efs-ap', 'fileSystemId': filesystem, 'directoryPerms': '700'},
               'reclaimPolicy': 'Retain', 'volumeBindingMode': 'Immediate'},
              claim('access-point', namespace, 'eksplane-native-efs-ap', ['ReadWriteMany']))
    pvc = bound(lab, namespace, 'access-point')
    ap_pv = json.loads(lab.kube('get', 'pv', pvc['spec']['volumeName'], '-o', 'json'))
    handle = ap_pv['spec']['csi']['volumeHandle']
    access_point = handle.split('::')[-1]
    readback = lab.client('efs').describe_access_points(AccessPointId=access_point)['AccessPoints'][0]
    tags = {tag['Key']: tag['Value'] for tag in readback.get('Tags', [])}
    lab.check('native EFS controller provisions the configured access point',
              handle.startswith(filesystem + '::') and
              readback['RootDirectory']['CreationInfo']['Permissions'] == '700' and
              bool(readback.get('PosixUser')) and tags.get('efs.csi.aws.com/cluster') == 'true', access_point=access_point)


def block_transport(lab):
    lab.block_devices = {}
    lab.block_events = []
    lock = threading.Lock()

    def attachment(action, fields):
        with lock:
            volume_id = fields['VolumeId']
            if not re.fullmatch(r'vol-[a-zA-Z0-9]+', volume_id):
                raise ValueError('Unexpected local volume identifier')
            if action == 'AttachVolume':
                node = lab.node_instances[fields['InstanceId']]
                device = fields['Device']
                if not re.fullmatch(r'/dev/xvd[a-z]+', device):
                    raise ValueError('Unexpected block-device path')
                if volume_id not in lab.block_devices:
                    backing = lab.private / (volume_id + '.img')
                    size = lab.client('ec2').describe_volumes(VolumeIds=[volume_id])['Volumes'][0]['Size']
                    with backing.open('wb') as stream:
                        stream.truncate(size * 1024**3)
                    loop = lab.run('losetup', '--find', '--show', backing).strip()
                    lab.block_devices[volume_id] = {'loop': loop, 'backing': str(backing)}
                entry = lab.block_devices[volume_id]
                previous = entry.get('node')
                if previous:
                    mounted = lab.run('docker', 'exec', previous, 'findmnt', '-rn', '-S', entry['device'], check=False)
                    if mounted.returncode == 0:
                        raise RuntimeError('Refusing to expose a block device still mounted on another node')
                info = os.stat(entry['loop'])
                # mknod only exposes a loop device created by this lab. The CSI
                # driver, not this adapter, performs filesystem formatting/mounts.
                lab.run('docker', 'exec', node, 'rm', '-f', device)
                lab.run('docker', 'exec', node, 'mknod', '-m', '660', device, 'b',
                        str(os.major(info.st_rdev)), str(os.minor(info.st_rdev)))
                entry.update(node=node, device=device)
                lab.block_events.append({'action': action, 'volume_id': volume_id, 'node': node})
            elif volume_id in lab.block_devices:
                entry = lab.block_devices[volume_id]
                mounted = lab.run('docker', 'exec', entry['node'], 'findmnt', '-rn', '-S', entry['device'], check=False)
                if mounted.returncode == 0:
                    raise RuntimeError('Native driver has not unmounted the volume before detach')
                lab.run('docker', 'exec', entry['node'], 'rm', '-f', entry['device'])
                lab.block_events.append({'action': action, 'volume_id': volume_id, 'unmounted': True})
            (lab.private / 'block-devices.json').write_text(json.dumps(lab.block_devices))
            (lab.logs / 'block-attachment-events.json').write_text(json.dumps(lab.block_events, indent=2))
    lab.block_attachment = attachment


def block(lab, namespace, workers):
    block_transport(lab)
    lab.apply({'apiVersion': 'storage.k8s.io/v1', 'kind': 'StorageClass',
               'metadata': {'name': 'eksplane-native-ebs'}, 'provisioner': 'ebs.csi.aws.com',
               'parameters': {'type': 'gp3', 'csi.storage.k8s.io/fstype': 'ext4'},
               'volumeBindingMode': 'Immediate', 'reclaimPolicy': 'Retain',
               'allowedTopologies': [{'matchLabelExpressions': [
                   {'key': 'topology.ebs.csi.aws.com/zone', 'values': ['us-west-2a']}]}]},
              claim('block', namespace, 'eksplane-native-ebs', ['ReadWriteOnce']))
    pvc = bound(lab, namespace, 'block')
    volume = json.loads(lab.kube('get', 'pv', pvc['spec']['volumeName'], '-o', 'json'))['spec']['csi']['volumeHandle']
    lab.apply(pod('block-probe', namespace, workers[0], 'block', redis=True))
    ready(lab, namespace, 'block-probe')
    lab.wait('Redis ready', lambda: execute(lab, namespace, 'block-probe', 'redis-cli', 'ping') == 'PONG')
    execute(lab, namespace, 'block-probe', 'redis-cli', 'set', 'eksplane-marker', 'persisted')
    execute(lab, namespace, 'block-probe', 'sh', '-ec', 'dd if=/dev/urandom of=/data/payload bs=1048576 count=1 conv=fsync')
    expected = execute(lab, namespace, 'block-probe', 'sha256sum', '/data/payload').split()[0]
    loop = lab.block_devices[volume]['loop']
    filesystem = lab.run('blkid', '-s', 'UUID', '-o', 'value', loop).strip()
    lab.kube('-n', namespace, 'delete', 'pod', 'block-probe', '--wait=true')
    lab.wait('native EBS detach', lambda: any(e['action'] == 'DetachVolume' and e['volume_id'] == volume for e in lab.block_events))
    lab.apply(pod('block-probe', namespace, workers[1], 'block', redis=True))
    ready(lab, namespace, 'block-probe')
    lab.wait('moved Redis ready', lambda: execute(lab, namespace, 'block-probe', 'redis-cli', 'ping') == 'PONG')
    lab.check('native EBS cross-node movement preserves volume, filesystem and data',
        execute(lab, namespace, 'block-probe', 'sha256sum', '/data/payload').split()[0] == expected and
        execute(lab, namespace, 'block-probe', 'redis-cli', 'get', 'eksplane-marker') == 'persisted' and
        lab.run('blkid', '-s', 'UUID', '-o', 'value', loop).strip() == filesystem and
        lab.block_devices[volume]['node'] == workers[1], volume_id=volume, filesystem_uuid=filesystem, sha256=expected)
    lab.apply(claim('unsupported-shared-block', namespace, 'eksplane-native-ebs', ['ReadWriteMany']))
    def rejection():
        events = json.loads(lab.kube('-n', namespace, 'get', 'events', '-o', 'json'))['items']
        return any(event.get('involvedObject', {}).get('name') == 'unsupported-shared-block' and
                   re.search(r'not supported|unsupported|invalid.*capabilit', event.get('message', ''), re.I)
                   for event in events)
    lab.wait('native EBS rejection of unsupported shared access', rejection)
    lab.check('native EBS rejects unsupported shared access', True)


def run(lab):
    namespace = 'eksplane-storage-tests'
    lab.apply({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': namespace}})
    workers = sorted(name for name in lab.node_instances.values() if not name.endswith('control-plane'))
    shared(lab, namespace, workers)
    block(lab, namespace, workers)
