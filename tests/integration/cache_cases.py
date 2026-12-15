"""Optional cache: real local TLS/RESP traffic and operator retention behavior."""
import json
from contextlib import contextmanager
from pathlib import Path

from platform_setup import configure, local_overrides, operator


class RedisError(Exception):
    pass


@contextmanager
def cache_client(lab, subnet_id, security_group_id):
    # Replication-group role endpoints are served inside the emulated VPC.
    # Give the TLS client an interface admitted by the platform's cache rules.
    name = 'eksplane-cache-client'
    template = {'Resources': {
        'Role': {'Type': 'AWS::IAM::Role', 'Properties': {
            'AssumeRolePolicyDocument': {'Version': '2012-10-17', 'Statement': [{
                'Effect': 'Allow', 'Principal': {'Service': 'lambda.amazonaws.com'}, 'Action': 'sts:AssumeRole'}]},
            'Policies': [{'PolicyName': 'vpc-access', 'PolicyDocument': {'Version': '2012-10-17',
                'Statement': [{'Effect': 'Allow', 'Resource': '*', 'Action': [
                    'ec2:CreateNetworkInterface', 'ec2:DescribeNetworkInterfaces', 'ec2:DeleteNetworkInterface',
                    'logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents']}]}}]}},
        'Client': {'Type': 'AWS::Lambda::Function', 'Properties': {
            'FunctionName': name, 'Runtime': 'python3.12', 'Handler': 'index.handler',
            'Role': {'Fn::GetAtt': ['Role', 'Arn']}, 'Timeout': 45, 'MemorySize': 1024,
            'VpcConfig': {'SubnetIds': [subnet_id], 'SecurityGroupIds': [security_group_id]},
            'Code': {'ZipFile': Path(__file__).with_name('fixtures').joinpath('cache_client.py').read_text()}}}}}
    stacks = lab.client('cloudformation')
    stack = stacks.create_stack(StackName=name, TemplateBody=json.dumps(template),
                                Capabilities=['CAPABILITY_IAM'])['StackId']
    functions = lab.client('lambda')
    waiter = {'Delay': 2, 'MaxAttempts': 120}
    try:
        stacks.get_waiter('stack_create_complete').wait(StackName=stack, WaiterConfig=waiter)
        functions.get_waiter('function_active_v2').wait(FunctionName=name, WaiterConfig=waiter)

        def redis(endpoint, *command):
            reply = functions.invoke(FunctionName=name, Payload=json.dumps({
                'endpoint': endpoint, 'command': command}).encode())
            result = json.load(reply['Payload'])
            if reply.get('FunctionError'):
                raise RuntimeError(f'VPC cache client failed: {result}')
            if 'error' in result:
                raise RedisError(result['error'])
            return result['value']

        yield redis
    finally:
        stacks.delete_stack(StackName=stack)
        stacks.get_waiter('stack_delete_complete').wait(StackName=stack, WaiterConfig=waiter)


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
    node = client.describe_cache_clusters(CacheClusterId=members[0]['CacheClusterId'])['CacheClusters'][0]
    subnet_group = client.describe_cache_subnet_groups(
        CacheSubnetGroupName=node['CacheSubnetGroupName'])['CacheSubnetGroups'][0]
    with cache_client(lab, subnet_group['Subnets'][0]['SubnetIdentifier'], node['SecurityGroups'][0]['SecurityGroupId']) as redis:
        lab.check('TLS cache primary accepts a write', redis(primary, 'SET', 'eksplane-marker', 'retained') == 'OK')
        lab.wait('replica readback over TLS', lambda: redis(replica, 'GET', 'eksplane-marker') == 'retained')
        try:
            redis(replica, 'SET', 'forbidden', 'write')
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
                  redis(after['NodeGroups'][0]['PrimaryEndpoint'], 'GET', 'eksplane-marker') == 'retained')
    rejected = operator(lab, 'environment', 'aws_deploy', environment, destroy=True, check=False)
    lab.check('retention preflight blocks cache teardown', rejected.returncode != 0 and
              'prevent_destroy' in rejected.stdout + rejected.stderr and group()['Status'] == 'available')
    lab.check('retained cache parameters remain unchanged',
              all(lab.client('ssm').get_parameter(Name=name)['Parameter']['Value'] == value for name, value in parameters.items()))
