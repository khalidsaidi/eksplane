"""An application the platform has never seen goes from a folder to a served page.

This is the path a team follows for its own application: a Dockerfile in a Git
repository, two CodeBuild projects in the environment's configuration, an image
build, then a release with the platform's workload chart. It uses the same code
as `eksplane-lab onboard` in the practice environment, so that command cannot
quietly stop working.
"""
import shutil
import time

import requests

import practice
from lab import SOURCE


def run(lab):
    app = practice.APPS / 'hello'
    if not app.exists():
        practice.APPS.mkdir(exist_ok=True)
        shutil.copytree(SOURCE / 'tests/integration/fixtures/hello-app', app)
        lab.run('git', 'init', '-q', app)
        lab.run('git', '-C', app, 'add', '.')
        lab.run('git', '-C', app, '-c', 'user.name=Eksplane fixture', '-c', 'user.email=fixture@example.invalid',
                'commit', '-q', '-m', 'A small application of our own')
    before = lab.kube('-n', 'dev', 'get', 'deployment', 'ui', '-o', 'jsonpath={.status.observedGeneration}')
    steps = []
    result = practice.onboard(lab, {'name': 'hello', 'port': 8080}, steps.append)
    lab.check('a new application builds and releases through the configured projects',
              result.get('status') == 'passed' and result.get('step') == 'release', steps=steps,
              phases=result.get('phases'), error=result.get('error'))
    lab.check('its projects are part of the environment configuration',
              set(result['projects_added']) == {'hello-image', 'hello-release'})
    image = lab.kube('-n', 'dev', 'get', 'pods', '-l', 'app.kubernetes.io/instance=hello',
                     '-o', 'jsonpath={.items[0].spec.containers[0].image}')
    lab.check('the running pod uses exactly the image that was built', image == result['image'], image=image)
    process = lab.start('port-forward-onboarding', 'kubectl', '--kubeconfig', lab.env['KUBECONFIG'], '-n', 'dev',
                        'port-forward', 'service/hello', '18090:80')
    try:
        page = lab.wait('the new application answers', lambda: requests.get('http://127.0.0.1:18090/', timeout=3))
        lab.check('the new application serves its own page', page.status_code == 200 and 'my own application' in page.text)
    finally:
        process.terminate()
    after = lab.kube('-n', 'dev', 'get', 'deployment', 'ui', '-o', 'jsonpath={.status.observedGeneration}')
    lab.check('onboarding it leaves the running shop untouched', before == after)
