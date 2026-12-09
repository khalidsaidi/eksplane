"""Keep the installed platform running so a person or an agent can step into it.

`bash tests/integration/run.sh practice` installs the platform and the sample shop,
then calls serve(). While it runs:

- the shops answer on the host (dev and staging), and one more port is free for an
  application the visitor releases;
- `bash tests/integration/run.sh shell` opens a shell inside with the AWS CLI, kubectl,
  Helm and the deploy scripts pointed at the practice installation;
- `eksplane-lab`, inside that shell, starts builds and releases through the same
  CodeBuild agent the checks use, and onboards an application of the visitor's own.

Credentials: everything here is generated for this run and works only against the
emulator inside this container. The environment file lives on the container's
in-memory /run, readable by root only, and is never written to the results folder.
"""
import copy
import json
import os
import shlex
import subprocess
import time
from pathlib import Path

from platform_setup import configure, operator, parse

HOME = Path('/run/eksplane')
REQUESTS = HOME / 'requests'
ENVIRONMENT = HOME / 'env.sh'
STOP = HOME / 'stop'
APPS = Path('/apps')
# container port -> what it carries; run.sh publishes these on the host's loopback
SHOPS = {'dev': 28080, 'staging': 28081}
VISITOR_PORT = 28090


def serve(lab):
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    REQUESTS.mkdir(mode=0o700, exist_ok=True)
    # Applications mounted from the host belong to another user; git refuses them otherwise.
    lab.env.update(GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='safe.directory', GIT_CONFIG_VALUE_0='*')
    keep = [key for key in lab.env if key.startswith(('AWS_', 'GIT_CONFIG_')) or key in ('KUBECONFIG', 'PATH')]
    ENVIRONMENT.write_text(''.join(f'export {key}={shlex.quote(lab.env[key])}\n' for key in sorted(keep))
                           + f'cd {shlex.quote(str(lab.repo))}\n'
                           + "PS1='eksplane-practice:\\w\\$ '\n")
    ENVIRONMENT.chmod(0o600)
    tool = Path('/usr/local/bin/eksplane-lab')
    tool.write_text('#!/bin/sh\nexec python /source/tests/integration/practice_cli.py "$@"\n')
    tool.chmod(0o755)

    forwards = {}

    def forward(key, namespace, target, port, remote):
        process = forwards.get(key)
        if process is None or process.poll() is not None:
            forwards[key] = lab.start(f'port-forward-practice-{key}', 'kubectl', '--kubeconfig', lab.env['KUBECONFIG'],
                                      '-n', namespace, 'port-forward', '--address', '0.0.0.0', target, f'{port}:{remote}')

    state = {'ready': True, 'shops': {name: port for name, port in SHOPS.items()}, 'visitor': None}
    (HOME / 'state.json').write_text(json.dumps(state))
    print('\nThe practice environment is ready.\n'
          '  Shops:    dev and staging answer on this machine at the addresses run.sh printed.\n'
          '  Step in:  bash tests/integration/run.sh shell\n'
          '  Stop:     bash tests/integration/run.sh stop\n', flush=True)
    visitor = None
    while not STOP.exists():
        for name, port in SHOPS.items():
            forward(name, name, 'service/ui', port, 80)
        if visitor:
            forward('visitor', *visitor)
        for request in sorted(REQUESTS.glob('*.json')):
            answer = request.with_suffix('.result')
            if answer.exists():
                continue
            try:
                wanted = json.loads(request.read_text())
                progress = request.with_suffix('.progress')
                result = ACTIONS[wanted['action']](lab, wanted, lambda line: _append(progress, line))
                if wanted['action'] == 'open':
                    old = forwards.pop('visitor', None)
                    if old and old.poll() is None:
                        old.terminate()
                    visitor = (wanted['namespace'], wanted['target'], VISITOR_PORT, int(wanted.get('port', 80)))
            except Exception as error:  # the visitor sees the reason; the environment stays up
                result = {'status': 'failed', 'error': f'{type(error).__name__}: {error}'[:600]}
            answer.write_text(json.dumps(result))
        time.sleep(2)
    print('Stopping the practice environment.', flush=True)


def _append(path, line):
    with path.open('a') as out:
        out.write(line + '\n')


def _summary(record):
    return {key: record.get(key) for key in ('status', 'project', 'recipe', 'phases', 'manifest_digest', 'error')}


def _execute(lab, project, **options):
    """Run a project and return its record whether it passed or failed."""
    try:
        return lab.delivery.execute(project, **options)
    except Exception as error:
        record = lab.delivery.runs[-1] if lab.delivery.runs and lab.delivery.runs[-1]['project'] == project else {}
        return dict(record, project=project, status='failed', error=record.get('error') or str(error))


def build(lab, wanted, say):
    """Run one configured CodeBuild project, as `--start-codebuilds` does on AWS."""
    say('running ' + wanted['project'])
    return _summary(_execute(lab, wanted['project'], source_version=wanted.get('source_version'),
                             overrides=wanted.get('overrides') or None))


def open_(lab, wanted, say):
    lab.kube('-n', wanted['namespace'], 'get', wanted['target'])
    return {'status': 'passed', 'container_port': VISITOR_PORT}


def onboard(lab, wanted, say):
    """Take an application from /apps/NAME through the same steps as the getting-started guide."""
    name, environment = wanted['name'], wanted.get('environment', 'dev')
    source = APPS / name
    if not (source / '.git').exists():
        raise ValueError(f'{source} is not a Git repository; start the practice environment with the application folder')
    dockerfile, context = wanted.get('dockerfile', 'Dockerfile'), wanted.get('context', '.')
    if not (source / dockerfile).is_file():
        raise ValueError(f'{name} has no {dockerfile}')
    revision = lab.run('git', '-C', source, 'rev-parse', 'HEAD').strip()
    repository = f'eksplane-lab/{name}'
    say(f'creating the image repository {repository}')
    lab.run('bash', lab.repo / 'aws/terraform/scripts/create_ecr.sh', repository)

    from delivery import REGISTRY
    template = parse(lab.repo / 'deployment/examples/build-project.tfvars.example')['codebuild_projects']
    path = configure(lab, 'environments', 'app_deploy', environment)
    projects = parse(path).get('codebuild_projects', {})
    tag = f'{name}-{revision[:12]}'
    chart = wanted.get('chart') or 'charts/workload'
    added = {}
    for kind in ('image', 'release'):
        project = copy.deepcopy(template[kind])
        project.update(repository_url=str(source), source_version=revision, image='eksplane-runner:local',
                       timeout_in_minutes=30)
        values = {item['name']: item['value'] for item in project['environment_variables']}
        values.update(IMAGE_REPOSITORY=f'{REGISTRY}/{repository}', IMAGE_TAG=tag)
        if kind == 'image':
            values.update(DOCKERFILE=dockerfile, BUILD_CONTEXT=context)
            project['artifacts'] = {'type': 'S3', 'location': 'eksplane-lab-artifacts', 'packaging': 'ZIP', 'name': 'image.zip'}
        else:
            values.update(RELEASE_NAME=name, HELM_CHART=chart, HELM_TIMEOUT='5m',
                          HELM_VALUES_FILE=wanted.get('values') or 'deploy.values.yaml')
        project['environment_variables'] = [{'name': key, 'value': value} for key, value in values.items()]
        projects[f'{name}-{kind}'] = added[f'{name}-{kind}'] = project
    say(f'adding the build and release projects to {environment} and applying app_deploy')
    configure(lab, 'environments', 'app_deploy', environment, codebuild_projects=projects)
    operator(lab, 'environment', 'app_deploy', environment)

    say('building the image')
    image = _execute(lab, f'{environment}-{name}-image')
    if image['status'] != 'passed':
        return dict(_summary(image), step='image')
    say('releasing it')
    overrides = {'IMAGE_TAG': f'{tag}@{image["manifest_digest"]}'}
    if not (source / chart).exists():
        overrides['EKSPLANE_LAB_SUPPLY_CHART'] = chart
    if not (source / (wanted.get('values') or 'deploy.values.yaml')).exists():
        overrides['EKSPLANE_LAB_SUPPLY_VALUES'] = json.dumps({'containerPort': int(wanted.get('port', 8080))})
    release = _execute(lab, f'{environment}-{name}-release', overrides=overrides)
    result = dict(_summary(release), step='release', image=f'{REGISTRY}/{repository}:{tag}@{image["manifest_digest"]}',
                  supplied=[key for key in overrides if key.startswith('EKSPLANE_LAB_SUPPLY')],
                  projects_added=added, config_file=str(path.relative_to(lab.repo)))
    return result


ACTIONS = {'build': build, 'open': open_, 'onboard': onboard}
