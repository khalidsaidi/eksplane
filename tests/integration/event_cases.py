"""Configured event transformations drive the actual local build/release path."""
import json
import secrets
from botocore.exceptions import ClientError

from application_cases import image_ids, update_project
from platform_setup import configure, operator


def run(lab):
    events, sqs, logs = lab.client('events'), lab.client('sqs'), lab.client('logs')
    bus = 'eksplane-test-dev-events'
    log_group = '/eksplane/integration/events'
    try:
        logs.create_log_group(logGroupName=log_group)
    except ClientError as error:
        if error.response['Error']['Code'] != 'ResourceAlreadyExistsException':
            raise
    projects = lab.client('codebuild').batch_get_projects(names=['dev-catalog-image', 'dev-catalog-release', 'staging-catalog-release'])['projects']
    arns = {project['name']: project['arn'] for project in projects}
    rules = {}
    for key, detail_type, project in [('source', 'SourceReady', 'dev-catalog-image'), ('release', 'ImagePublished', 'dev-catalog-release')]:
        rules[key] = {'event_bus_name': bus, 'codebuild_project_arn': arns[project],
                      'event_pattern': json.dumps({'source': ['eksplane.integration'], 'detail-type': [detail_type],
                                                   'detail': {'environment': ['dev'], 'service': ['catalog']}}),
                      'input_transformer': {'input_paths': {'revision': '$.detail.revision', 'tag': '$.detail.image_tag'},
                        'input_template': '{"sourceVersion":<revision>,"environmentVariablesOverride":[{"name":"IMAGE_TAG","value":<tag>,"type":"PLAINTEXT"}]}'}}
    configure(lab, 'environments', 'eventbridge', 'dev', event_buses=[bus], rules=rules,
              log_targets={'audit': {'event_bus_name': bus, 'event_pattern': json.dumps({'source': ['eksplane.integration']}),
                                    'log_group_arn': 'arn:aws:logs:us-west-2:000000000000:log-group:' + log_group}},
              schema_discovery={'events': {'source_arn': 'arn:aws:events:us-west-2:000000000000:event-bus/' + bus}})
    operator(lab, 'environment', 'eventbridge', 'dev')
    staging_bus = 'eksplane-test-staging-events'
    approval = dict(rules['release'], event_bus_name=staging_bus, codebuild_project_arn=arns['staging-catalog-release'],
                    event_pattern=json.dumps({'source': ['eksplane.integration'], 'detail-type': ['ReleaseApproved'],
                                              'detail': {'environment': ['staging'], 'service': ['catalog']}}))
    configure(lab, 'environments', 'eventbridge', 'staging', event_buses=[staging_bus], rules={'approval': approval})
    operator(lab, 'environment', 'eventbridge', 'staging')
    queues = {}
    for key, environment, target_bus in [('source', 'dev', bus), ('release', 'dev', bus), ('approval', 'staging', staging_bus)]:
        rule_name = 'eksplane-lab-' + environment + '-build-' + key
        target = next(target for target in events.list_targets_by_rule(Rule=rule_name, EventBusName=target_bus)['Targets'] if target['Id'] == 'build')
        queue_name = 'eksplane-' + key + '-request'
        try:
            queue = sqs.get_queue_url(QueueName=queue_name)['QueueUrl']
        except ClientError as error:
            if error.response['Error']['Code'] not in ['AWS.SimpleQueueService.NonExistentQueue', 'QueueDoesNotExist']:
                raise
            queue = sqs.create_queue(QueueName=queue_name)['QueueUrl']
        sqs.purge_queue(QueueUrl=queue)
        queue_arn = sqs.get_queue_attributes(QueueUrl=queue, AttributeNames=['QueueArn'])['Attributes']['QueueArn']
        rule_arn = events.describe_rule(Name=rule_name, EventBusName=target_bus)['Arn']
        policy = {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Principal': {'Service': 'events.amazonaws.com'},
                   'Action': 'sqs:SendMessage', 'Resource': queue_arn, 'Condition': {'ArnEquals': {'aws:SourceArn': rule_arn}}}]}
        sqs.set_queue_attributes(QueueUrl=queue, Attributes={'Policy': json.dumps(policy)})
        copied = {'Id': 'local-executor', 'Arn': queue_arn, 'InputTransformer': target['InputTransformer']}
        response = events.put_targets(Rule=rule_name, EventBusName=target_bus, Targets=[copied])
        lab.check('attach a local executor to the original transformation: ' + key, response['FailedEntryCount'] == 0)
        queues[key] = queue
    revision = lab.run('git', '-C', lab.delivery.source, 'rev-parse', 'HEAD').strip()
    def publish(kind, environment, tag, marker, target_bus=bus):
        response = events.put_events(Entries=[{'Source': 'eksplane.integration', 'DetailType': kind, 'EventBusName': target_bus,
            'Detail': json.dumps({'environment': environment, 'service': 'catalog', 'revision': revision, 'image_tag': tag, 'test_id': marker})}])
        lab.check('EventBridge accepts ' + kind, response['FailedEntryCount'] == 0)
    def receive(key, expected_tag):
        response = lab.wait('transformed ' + key + ' request', lambda:
            sqs.receive_message(QueueUrl=queues[key], MaxNumberOfMessages=1, WaitTimeSeconds=1,
                                VisibilityTimeout=1800).get('Messages'))[0]
        request = json.loads(response['Body'])
        overrides = {value['name']: value['value'] for value in request['environmentVariablesOverride']}
        lab.check('actual event transformation preserves source and image coordinates: ' + key,
                  request['sourceVersion'] == revision and overrides == {'IMAGE_TAG': expected_tag})
        return response, request, overrides
    publish('SourceReady', 'dev', 'event-release', secrets.token_hex(8))
    source_message, request, overrides = receive('source', 'event-release')
    image = lab.delivery.execute('dev-catalog-image', source_version=request['sourceVersion'], overrides=overrides)
    sqs.delete_message(QueueUrl=queues['source'], ReceiptHandle=source_message['ReceiptHandle'])
    exact = 'event-release@' + image['manifest_digest']
    publish('ImagePublished', 'dev', exact, secrets.token_hex(8))
    release_message, request, overrides = receive('release', exact)
    lab.delivery.execute('dev-catalog-release', source_version=request['sourceVersion'], overrides=overrides)
    sqs.delete_message(QueueUrl=queues['release'], ReceiptHandle=release_message['ReceiptHandle'])
    lab.check('configured event path releases the built image', image_ids(lab, 'dev')['catalog'].endswith(image['manifest_digest']))
    marker = 'wrong-environment-' + secrets.token_hex(8)
    publish('SourceReady', 'staging', 'must-not-build', marker)
    lab.wait('wrong-environment event reaches audit logging', lambda:
             logs.filter_log_events(logGroupName=log_group, filterPattern='"' + marker + '"')['events'])
    for key, queue in queues.items():
        response = sqs.receive_message(QueueUrl=queue, MaxNumberOfMessages=1, WaitTimeSeconds=3)
        lab.check('wrong environment starts no ' + key + ' job', not response.get('Messages'))
    discovered = lab.client('schemas').list_discoverers()['Discoverers']
    lab.check('schema discovery is configured for the selected bus',
              any(item['SourceArn'].endswith('/' + bus) for item in discovered))
    update_project(lab, 'staging', 'catalog-release', revision, exact)
    publish('ReleaseApproved', 'staging', exact, secrets.token_hex(8), target_bus=staging_bus)
    approval_message, request, overrides = receive('approval', exact)
    lab.delivery.execute('staging-catalog-release', source_version=request['sourceVersion'], overrides=overrides)
    sqs.delete_message(QueueUrl=queues['approval'], ReceiptHandle=approval_message['ReceiptHandle'])
    lab.check('event-built image can be promoted without another build',
              image_ids(lab, 'staging')['catalog'].endswith(image['manifest_digest']))
    lab.event_queues = queues
