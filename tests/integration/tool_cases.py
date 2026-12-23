"""Exercise the artifact helper and published-artifact image input."""
import hashlib
import json


def run(lab):
    client = lab.client('codeartifact')
    domain, source, destination = 'eksplane-lab', 'source', 'destination'
    client.create_domain(domain=domain)
    for repository in [source, destination]:
        client.create_repository(domain=domain, repository=repository)
    payload = b'eksplane-artifact\n'
    common = {'domain': domain, 'repository': source, 'format': 'generic',
              'namespace': 'integration', 'package': 'payload'}
    for version in ['1.0.0', '1.1.0']:
        client.publish_package_version(**common, packageVersion=version, assetContent=payload,
                                        assetName='payload.txt', assetSHA256=hashlib.sha256(payload).hexdigest())
    env = dict(lab.env, ARTIFACT_REGION='us-west-2', ARTIFACT_DOMAIN=domain, ARTIFACT_REPOSITORY=source,
               ARTIFACT_FORMAT='generic', ARTIFACT_NAMESPACE='integration', APP_PACKAGE='payload')
    helper = lab.repo / 'deployment/tools/artifacts.sh'
    listed = json.loads(lab.run('bash', helper, 'versions', env=env))
    lab.check('artifact helper lists the published version', any(item['version'] == '1.0.0' for item in listed['versions']))
    output = lab.private / 'artifact-download.txt'
    lab.run('bash', helper, 'get', '1.0.0', 'payload.txt', output, env=env)
    lab.check('artifact helper retrieves exact bytes', output.read_bytes() == payload)
    lab.run('bash', helper, 'copy', destination, '1.0.0', env=env)
    mixed = lab.run('bash', helper, 'copy', destination, '1.1.0', 'missing-version', env=env, check=False)
    response = json.loads(mixed.stdout)
    failed = response['failedVersions']
    versions = client.list_package_versions(**dict(common, repository=destination))['versions']
    lab.check('mixed artifact batch skips the entire copy when a version is missing',
              mixed.returncode != 0 and not response['successfulVersions'] and
              failed['1.1.0']['errorCode'] == 'SKIPPED' and
              failed['missing-version']['errorCode'] == 'NOT_FOUND' and
              {v['version'] for v in versions} == {'1.0.0'})
    # Copy the valid version separately so deleting 1.0.0 must preserve it.
    lab.run('bash', helper, 'copy', destination, '1.1.0', env=env)
    copied = client.get_package_version_asset(**dict(common, repository=destination),
                                              packageVersion='1.0.0', asset='payload.txt')['asset'].read()
    lab.check('artifact copy preserves bytes', copied == payload)
    dockerfile = lab.delivery.source / 'artifact-probe.Dockerfile'
    dockerfile.write_text('FROM busybox:1.37.0\nCOPY artifact-input/payload.txt /payload.txt\n'
                          'RUN test "$(cat /payload.txt)" = "eksplane-artifact"\n')
    lab.run('git', '-C', lab.delivery.source, 'add', 'artifact-probe.Dockerfile')
    lab.run('git', '-C', lab.delivery.source, 'commit', '-m', 'Add a published-artifact build probe')
    revision = lab.run('git', '-C', lab.delivery.source, 'rev-parse', 'HEAD').strip()
    result = lab.delivery.execute('dev-ui-image', source_version=revision, overrides={
        'DOCKERFILE': 'artifact-probe.Dockerfile', 'BUILD_CONTEXT': '.', 'IMAGE_TAG': 'artifact-probe',
        'ARTIFACT_DOMAIN': domain, 'ARTIFACT_REPOSITORY': source, 'ARTIFACT_FORMAT': 'generic',
        'ARTIFACT_NAMESPACE': 'integration', 'APP_PACKAGE': 'payload', 'ARTIFACT_VERSION': '1.0.0',
        'ARTIFACT_ASSET': 'payload.txt', 'ARTIFACT_OUTPUT': 'artifact-input/payload.txt'})
    lab.check('original image recipe packages a retrieved CodeArtifact asset', result['status'] == 'passed')
    destination_env = dict(env, ARTIFACT_REPOSITORY=destination)
    lab.run('bash', helper, 'status', 'Archived', '1.0.0', env=destination_env)
    versions = client.list_package_versions(**dict(common, repository=destination), status='Archived')['versions']
    lab.check('artifact status change is applied', any(item['version'] == '1.0.0' and item['status'] == 'Archived' for item in versions))
    lab.run('bash', helper, 'delete', '1.0.0', env=destination_env)
    lab.check('artifact deletion removes only the selected copy',
              {item['version'] for item in client.list_package_versions(**dict(common, repository=destination))['versions']} == {'1.1.0'} and
              any(item['version'] == '1.0.0' for item in client.list_package_versions(**common)['versions']))
