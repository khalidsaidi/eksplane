"""Every cluster add-on must render at its pinned chart version for the EKS version the examples use.

The charts come from their public Helm repositories; nothing here contacts AWS or a cluster.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
ADDONS = ROOT / 'aws/terraform/clusters/eks_addons'
HELM = os.environ.get('HELM_BIN') or shutil.which('helm')
ROLE = 'arn:aws:iam::111122223333:role/fixture'
# API groups that current Kubernetes no longer serves.
REMOVED = {'extensions/v1beta1', 'policy/v1beta1', 'batch/v1beta1', 'apiextensions.k8s.io/v1beta1',
           'admissionregistration.k8s.io/v1beta1', 'rbac.authorization.k8s.io/v1beta1',
           'autoscaling/v2beta1', 'autoscaling/v2beta2', 'storage.k8s.io/v1beta1',
           'apiregistration.k8s.io/v1beta1', 'discovery.k8s.io/v1beta1',
           'flowcontrol.apiserver.k8s.io/v1beta3'}


def eks_version():
    text = (ROOT / 'aws/terraform/clusters/eks/tests/contracts.tftest.hcl').read_text()
    return re.search(r'eks_version\s*=\s*"([0-9.]+)"', text).group(1)


def releases():
    found = {}
    for path in sorted(ADDONS.glob('*.tf')):
        for name, body in re.findall(r'resource "helm_release" "(\w+)" \{\n(.*?)\n\}\n', path.read_text(), re.S):
            field = lambda key: re.search(rf'^\s*{key}\s*=\s*"([^"]+)"', body, re.M).group(1)
            sets = []
            for key, value in re.findall(r'\{ name = "((?:[^"\\]|\\.)*)", value = (.+?) \},', body):
                literal = re.fullmatch(r'"(.*)"', value)
                sets.append((key.replace('\\\\', '\\'), literal.group(1) if literal else
                             ROLE if value.endswith('.arn') else 'fixture'))
            found[name] = {'repository': field('repository'), 'chart': field('chart'), 'version': field('version'),
                           'sets': sets}
    return found


@unittest.skipUnless(HELM, 'Helm is required for chart rendering')
class AddonCharts(unittest.TestCase):
    def render(self, release):
        command = [HELM, 'template', release['chart'], release['chart'], '--repo', release['repository'],
                   '--version', release['version'], '-n', 'kube-system', '--kube-version', eks_version() + '.0']
        for key, value in release['sets']:
            command += ['--set', f'{key}={value}']
        result = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [doc for doc in yaml.safe_load_all(result.stdout) if doc]

    def test_every_addon_is_found(self):
        self.assertEqual(sorted(r['chart'] for r in releases().values()),
                         ['aws-ebs-csi-driver', 'aws-efs-csi-driver', 'aws-for-fluent-bit',
                          'aws-load-balancer-controller', 'metrics-server'])
        for release in releases().values():
            self.assertRegex(release['version'], r'^\d+\.\d+\.\d+$', 'add-on charts are pinned to one version')

    def test_pinned_charts_render_for_the_example_eks_version(self):
        for name, release in releases().items():
            with self.subTest(addon=name):
                docs = self.render(release)
                kinds = {doc['kind'] for doc in docs}
                self.assertTrue(kinds & {'Deployment', 'DaemonSet'}, 'the add-on runs a workload')
                served = {doc['apiVersion'] for doc in docs}
                self.assertFalse(served & REMOVED, 'the chart uses only APIs the cluster serves')

    def test_terraform_settings_reach_the_rendered_objects(self):
        for name, release in releases().items():
            wanted = {key.split('.')[0]: value for key, value in release['sets'] if key.endswith('serviceAccount.name')}
            roles = [key for key, value in release['sets'] if value == ROLE]
            if not roles:
                continue
            with self.subTest(addon=name):
                accounts = {doc['metadata']['name']: doc for doc in self.render(release) if doc['kind'] == 'ServiceAccount'}
                annotated = [a for a in accounts.values()
                             if (a['metadata'].get('annotations') or {}).get('eks.amazonaws.com/role-arn') == ROLE]
                self.assertEqual(len(annotated), 1, 'exactly one service account assumes the add-on role')
                for account in wanted.values():
                    self.assertIn(account, accounts)

    def test_load_balancer_policy_is_the_same_in_both_account_types(self):
        prod, nonprod = (ADDONS / f'policies/{kind}/load_balancer_controller_policy.json' for kind in ('prod', 'non-prod'))
        self.assertEqual(prod.read_text(), nonprod.read_text())
        version = releases()['aws_load_balancer_controller']['version']
        self.assertIn(f'**{version}**', (ADDONS / 'policies/README.md').read_text(),
                      'the policy note names the chart version it was taken for')


if __name__ == '__main__':
    unittest.main()
