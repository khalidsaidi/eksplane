"""Upgrade an existing installation in place: the previous release, then this checkout.

The `upgrade` suite installs the platform and the sample shop from the previous
release's code, takes an order, then replaces the code with this checkout and
applies it the way an operator would: the steps in docs/upgrading.md, a plan for
every component reviewed for destroyed or replaced resources, then the deploy
scripts. The shop and its orders must come through.

The previous release is the newest tag, or EKSPLANE_UPGRADE_FROM.
"""
import json
import os
import shutil
import subprocess
import sys

import requests

from lab import SOURCE
from platform_setup import CLUSTERS, ENVIRONMENTS, config_path, local_overrides, operator

GIT = ['git', '-c', 'safe.directory=/source', '-C', str(SOURCE)]
PLATFORM = ['aws', 'deployment']
# What docs/upgrading.md tells an operator to do before applying, keyed by the first release that needs it.
STEPS = {
    (0, 4, 0): [('Apply the load balancer controller resource definitions',
                 ['kubectl', 'apply', '-k', 'github.com/aws/eks-charts/stable/aws-load-balancer-controller/crds?ref=master'])],
}


def _version(tag):
    return tuple(int(part) for part in tag.lstrip('v').split('.'))


def _tracked(ref):
    names = subprocess.check_output(GIT + ['ls-tree', '-r', '--name-only', '-z', ref, '--', *PLATFORM]).decode().split('\0')
    return {name for name in names if name}


def previous(lab):
    """Replace the platform code in the workspace with the previous release's."""
    tag = os.environ.get('EKSPLANE_UPGRADE_FROM') or subprocess.run(
        GIT + ['describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*'], capture_output=True, text=True).stdout.strip()
    if not tag:
        raise RuntimeError('No release tag found. Fetch tags (git fetch --tags) or set EKSPLANE_UPGRADE_FROM.')
    for folder in PLATFORM:
        shutil.rmtree(lab.repo / folder)
    archive = subprocess.Popen(GIT + ['archive', tag, '--', *PLATFORM], stdout=subprocess.PIPE)
    subprocess.run(['tar', '-x', '-C', str(lab.repo)], stdin=archive.stdout, check=True)
    if archive.wait():
        raise RuntimeError(f'Could not read release {tag} from the repository')
    lab.upgrade_from = tag
    changed = subprocess.run(GIT + ['diff', '--quiet', tag, '--', *PLATFORM]).returncode != 0
    lab.check('the previous release is the starting point', (lab.repo / 'aws/terraform/deploy_cluster.sh').is_file(),
              release=tag, platform_differs_from_this_checkout=changed)


def _plan(lab, scope, component, environment=None):
    """A reviewed plan for one component, made the way the deploy scripts initialise it."""
    sys.path.insert(0, str(SOURCE / 'mcp-server/src'))
    from eksplane_mcp import core

    root = lab.repo / 'aws/terraform' / scope / component
    variables = config_path(lab, scope, component, environment)
    backend = variables.with_name(variables.stem + '-backend.hcl')
    lab.run('terraform', f'-chdir={root}', 'init', '-input=false', '-reconfigure', f'-backend-config={backend}', timeout=1800)
    lab.run('terraform', f'-chdir={root}', 'plan', '-input=false', f'-var-file={variables}', '-out=upgrade.tfplan', timeout=1800)
    shown = lab.run('terraform', f'-chdir={root}', 'show', '-json', 'upgrade.tfplan')
    (root / 'upgrade.tfplan').unlink()
    return core.review_plan(shown)


def run(lab):
    from application_cases import forward, orders, shopping

    tag = lab.upgrade_from
    before = {name: orders(lab, name) for name in ['dev', 'staging']}
    lab.check('the previous release serves the shop and holds orders',
              all(before.values()) and all(requests.get(lab.bases[name] + '/home', timeout=15).status_code == 200
                                          for name in before), release=tag)
    volumes = lab.kube('get', 'pv', '-o', 'jsonpath={.items[*].metadata.uid}').split()

    # The code an operator checks out: this release's platform over the old one's, generated configuration kept.
    old, new = _tracked(tag), _tracked('HEAD')
    for name in old - new:
        (lab.repo / name).unlink(missing_ok=True)
    for name in new:
        source = SOURCE / name
        if source.is_file():
            target = lab.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

    for first_release, steps in sorted(STEPS.items()):
        if _version(tag) < first_release:
            for label, command in steps:
                lab.run(*command)
                lab.check('documented upgrade step: ' + label, True, from_release=tag)

    from native_components import configure_addons
    targets = [('clusters', component, None) for component in CLUSTERS]
    targets += [('environments', component, name) for name in ['dev', 'staging'] for component in ENVIRONMENTS]
    for scope, component, _ in targets:
        local_overrides(lab, scope, component)
    configure_addons(lab)
    for scope, component, environment in targets:
        label = '/'.join(filter(None, [scope, component, environment]))
        review = _plan(lab, scope, component, environment)
        lab.check('the upgrade plan destroys or replaces nothing: ' + label, not review['risky'] and not review['errored'],
                  verdict=review['verdict'], counts=review['counts'], risky=[item['address'] for item in review['risky']])
        if scope == 'clusters':
            operator(lab, 'network' if component == 'network' else 'cluster', None if component == 'network' else component)
        else:
            operator(lab, 'environment', component, environment)

    for name in ['dev', 'staging']:
        for kind, workload in (('deployment', 'ui'), ('statefulset', 'orders-postgresql'), ('statefulset', 'catalog-mysql')):
            lab.kube('-n', name, 'rollout', 'status', f'{kind}/{workload}', '--timeout=300s')
        lab.bases[name] = forward(lab, name)
        after = orders(lab, name)
        lab.check('orders placed before the upgrade are still there: ' + name,
                  all(after.get(order) == total for order, total in before[name].items()), before=len(before[name]), after=len(after))
        shopping(lab, name, lab.bases[name])
    lab.check('storage volumes are the same ones as before the upgrade',
              set(volumes) <= set(lab.kube('get', 'pv', '-o', 'jsonpath={.items[*].metadata.uid}').split()))

    pinned = {}
    for path in sorted((lab.repo / 'aws/terraform/clusters/eks_addons').glob('*.tf')):
        import re
        for block in re.split(r'(?m)^resource "helm_release"', path.read_text())[1:]:
            chart, version = re.search(r'(?m)^\s*chart\s*=\s*"([^"]+)"', block), re.search(r'(?m)^\s*version\s*=\s*"([^"]+)"', block)
            if chart and version:
                pinned[chart[1]] = version[1]
    running = {item['chart'].rsplit('-', 1)[0]: item['chart'].rsplit('-', 1)[1]
               for item in json.loads(lab.run('helm', 'list', '-A', '-o', 'json'))}
    lab.check('add-ons run the versions this release pins',
              all(running.get(chart) == version for chart, version in pinned.items()),
              pinned=pinned, running={chart: running.get(chart) for chart in pinned})
