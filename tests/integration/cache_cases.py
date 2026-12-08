"""Optional cache: real local TLS/RESP traffic and operator retention behavior."""
import json
import socket
import ssl

from platform_setup import configure, local_overrides, operator


class RedisError(Exception):
    pass


def redis(lab, endpoint, *args):
    host = endpoint['Address']
    # Current emulator releases name TLS caches under .localhost, which is loopback
    # by definition but is not resolved by every libc; the name still verifies TLS.
    local_name = host.endswith('.localhost')
    address = '127.0.0.1' if host == '0.0.0.0' or local_name else host
    tls = ssl.create_default_context(cafile=str(lab.ca))
    with socket.create_connection((address, endpoint['Port']), timeout=10) as raw:
        with tls.wrap_socket(raw, server_hostname=host if local_name else address) as connection:
            encoded = [str(value).encode() for value in args]
            connection.sendall(b'*' + str(len(encoded)).encode() + b'\r\n' + b''.join(
                b'$' + str(len(value)).encode() + b'\r\n' + value + b'\r\n' for value in encoded))
            stream = connection.makefile('rb')
            line = stream.readline().rstrip(b'\r\n')
            if line.startswith(b'-'):
                raise RedisError(line[1:].decode())
            if line.startswith(b'$'):
                length = int(line[1:])
                return None if length < 0 else stream.read(length).decode()
            if line.startswith(b':'):
                return int(line[1:])
            if line.startswith(b'+'):
                return line[1:].decode()
            raise AssertionError('Unexpected RESP response')


def run(lab):
    environment = 'cache-test'
    identifier = 'eksplane-cache-test'
    configure(lab, 'environments', 'aws_deploy', environment, region_deploy_cluster='us-west-2', redis_clusters={
        'sessions': {'description': 'Isolated cache protocol and retention test', 'replication_group_id': identifier,
                     'node_type': 'cache.t3.micro', 'engine': 'redis', 'engine_version': '7.1',
                     'number_cache_clusters': 2, 'parameter_group_name': 'default.redis7',
                     'automatic_failover_enabled': True, 'transit_encryption_enabled': True,
                     'at_rest_encryption_enabled': True, 'port': 6380}})
    local_overrides(lab, 'environments', 'aws_deploy')
    operator(lab, 'environment', 'aws_deploy', environment)
    client = lab.client('elasticache')
    def group():
        return client.describe_replication_groups(ReplicationGroupId=identifier)['ReplicationGroups'][0]
    current = group()
    members = current['NodeGroups'][0]['NodeGroupMembers']
    primary = current['NodeGroups'][0]['PrimaryEndpoint']
    replica = next(member['ReadEndpoint'] for member in members if member['CurrentRole'] == 'replica')
    lab.check('cache has two members and requested encryption metadata',
              len(members) == 2 and current['TransitEncryptionEnabled'] and current['AtRestEncryptionEnabled'],
              primary=primary, replica=replica)
    lab.check('TLS cache primary accepts a write', redis(lab, primary, 'SET', 'eksplane-marker', 'retained') == 'OK')
    lab.wait('replica readback over TLS', lambda: redis(lab, replica, 'GET', 'eksplane-marker') == 'retained')
    try:
        redis(lab, replica, 'SET', 'forbidden', 'write')
    except RedisError as error:
        lab.check('replica rejects writes', 'READONLY' in str(error))
    else:
        lab.check('replica rejects writes', False)
    root = lab.repo / 'aws/terraform/environments/aws_deploy'
    output = json.loads(lab.run('terraform', f'-chdir={root}', 'output', '-json'))['cache_endpoints']['value']['sessions']
    parameters = {}
    for kind in ['primary', 'reader']:
        name = f'/eksplane-lab/{environment}/redis/sessions/{kind}'
        parameters[name] = lab.client('ssm').get_parameter(Name=name)['Parameter']['Value']
        lab.check('SSM cache endpoint agrees with Terraform: ' + kind, parameters[name] == output[kind])
    old_primary = next(member['CacheClusterId'] for member in members if member['CurrentRole'] == 'primary')
    client.test_failover(ReplicationGroupId=identifier, NodeGroupId='0001')
    def changed():
        value = group()
        current_primary = next(member['CacheClusterId'] for member in value['NodeGroups'][0]['NodeGroupMembers'] if member['CurrentRole'] == 'primary')
        return value if current_primary != old_primary else None
    after = lab.wait('emulator cache failover', changed)
    lab.check('cache value survives emulated failover',
              redis(lab, after['NodeGroups'][0]['PrimaryEndpoint'], 'GET', 'eksplane-marker') == 'retained')
    rejected = operator(lab, 'environment', 'aws_deploy', environment, destroy=True, check=False)
    lab.check('retention preflight blocks cache teardown', rejected.returncode != 0 and
              'prevent_destroy' in rejected.stdout + rejected.stderr and group()['Status'] == 'available')
    lab.check('retained cache parameters remain unchanged',
              all(lab.client('ssm').get_parameter(Name=name)['Parameter']['Value'] == value for name, value in parameters.items()))
