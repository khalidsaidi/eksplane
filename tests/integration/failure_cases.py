"""Exercise delivery failure boundaries while keeping both releases serving."""
import json

import requests
import yaml

from application_cases import forward, image_ids, orders


def run(lab):
    delivery = lab.delivery
    for name in ['dev', 'staging']:
        lab.bases[name] = forward(lab, name)
        lab.check('application serves before delivery faults: ' + name,
                  requests.get(lab.bases[name] + '/home', timeout=15).status_code == 200)
    baseline = {name: {'images': image_ids(lab, name), 'orders': orders(lab, name)} for name in ['dev', 'staging']}
    # A small caller Dockerfile exercises transport faults without recompiling
    # the whole application for each fault. All five application Dockerfiles
    # have already been built by the application scenario.
    (delivery.source / 'transport-probe.Dockerfile').write_text('FROM busybox:1.37.0\nRUN echo eksplane-delivery-probe >/probe\n')
    lab.run('git', '-C', delivery.source, 'add', 'transport-probe.Dockerfile')
    if lab.run('git', '-C', delivery.source, 'diff', '--cached', '--quiet', check=False).returncode:
        lab.run('git', '-C', delivery.source, 'commit', '-m', 'Add a delivery-failure probe input')
    revision = lab.run('git', '-C', delivery.source, 'rev-parse', 'HEAD').strip()
    registry_config = lab.private / 'registry-readonly.yaml'
    registry_config.write_text(yaml.safe_dump({'version': 0.1, 'http': {'addr': ':5000'},
        'storage': {'filesystem': {'rootdirectory': '/var/lib/registry'}, 'maintenance': {'readonly': {'enabled': True}}}}))
    lab.run('docker', 'run', '-d', '--name', 'registry-readonly', '--network', 'eksplane-lab',
             # Registry 3 reads its configuration here; registry 2 read /etc/docker/registry/config.yml.
             '--mount', f'type=bind,source={registry_config},target=/etc/distribution/config.yml,readonly',
             '--mount', 'type=volume,source=eksplane-registry,target=/var/lib/registry', 'registry:3.1.3')
    registry_ip = lab.run('docker', 'inspect', '--format', '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}', 'registry-readonly').strip()
    lab.wait('read-only registry is reachable before injecting push failure', lambda:
             requests.get(f'http://{registry_ip}:5000/v2/', timeout=5).status_code == 200)
    for fault in ['source', 'build', 'registry', 'upload', 'download', 'deploy']:
        overrides = {'IMAGE_TAG': 'failure-' + fault, 'DOCKERFILE': 'transport-probe.Dockerfile', 'BUILD_CONTEXT': '.'}
        project = 'dev-ui-image'
        source = revision
        if fault == 'source':
            source = '0' * 40
        if fault == 'build':
            overrides['DOCKERFILE'] = 'failure.Dockerfile'
        if fault == 'registry':
            overrides['EKSPLANE_TEST_REGISTRY_ENDPOINT'] = 'registry-readonly:5000'
        if fault == 'deploy':
            project = 'dev-ui-release'
            overrides = {'IMAGE_TAG': 'does-not-exist', 'HELM_TIMEOUT': '45s', 'HELM_ATOMIC': 'true'}
        result = delivery.execute(project, source_version=source, overrides=overrides, expected_failure=True, fault=fault)
        phases = result.get('phases', {})
        expected_boundary = {
            'source': not phases and 'git exited' in result.get('error', ''),
            'build': phases.get('PRE_BUILD') == 'SUCCEEDED' and phases.get('BUILD') == 'FAILED',
            'registry': phases.get('BUILD') == 'SUCCEEDED' and phases.get('POST_BUILD') == 'FAILED',
            'upload': phases.get('UPLOAD_ARTIFACTS') == 'SUCCEEDED' and result.get('error_code') == 'NoSuchBucket',
            'download': phases.get('UPLOAD_ARTIFACTS') == 'SUCCEEDED' and result.get('error_code') == 'NoSuchKey',
            'deploy': phases.get('PRE_BUILD') == 'SUCCEEDED' and phases.get('BUILD') == 'FAILED',
        }[fault]
        lab.check('fault is rejected at its intended delivery boundary: ' + fault, expected_boundary)
        if fault == 'deploy':
            lab.bases['dev'] = forward(lab, 'dev')
        if fault != 'deploy':
            response = requests.get(f'http://127.0.0.1:5001/v2/eksplane-lab/ui/manifests/failure-{fault}', timeout=15)
            expected_status = 200 if fault in ['upload', 'download'] else 404
            lab.check('image publication stops at the expected failure boundary: ' + fault, response.status_code == expected_status)
        for name in ['dev', 'staging']:
            response = requests.get(lab.bases[name] + '/home', timeout=15)
            lab.check('delivery fault preserves serving image and data: ' + fault + '/' + name,
                      response.status_code == 200 and image_ids(lab, name) == baseline[name]['images'] and orders(lab, name) == baseline[name]['orders'])
        for queue in getattr(lab, 'event_queues', {}).values():
            pending = lab.client('sqs').receive_message(QueueUrl=queue, MaxNumberOfMessages=1, WaitTimeSeconds=1)
            lab.check('failed delivery emits no release-ready request: ' + fault, not pending.get('Messages'))
