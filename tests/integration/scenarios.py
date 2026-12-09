"""Required suite membership: selecting all cannot silently omit a subsystem."""
import importlib
import json
from pathlib import Path
import re

from lab import SOURCE
from platform_setup import blocks, parse


def configuration_plans(lab, roots):
    inventory = []
    network = {'vpc_id': 'vpc-12345678', 'vpc_cidr': '10.0.0.0/16',
               'private_subnet_ids': ['subnet-12345678', 'subnet-87654321'],
               'private_subnet_cidrs': ['10.0.1.0/24', '10.0.2.0/24'],
               'public_subnet_ids': ['subnet-11223344', 'subnet-44332211'],
               'public_subnet_cidrs': ['10.0.3.0/24', '10.0.4.0/24'],
               'bastion_sg_id': 'sg-12345678'}
    fixtures = {
        'network': network,
        'eks': {'eks_cluster_id': 'fixture-cluster', 'eks_cluster_endpoint': 'https://example.invalid',
                'eks_cluster_certificate_authority': 'dGVzdA==', 'aws_region': 'us-west-2',
                'eks_oidc_provider_arn': 'arn:aws:iam::111122223333:oidc-provider/example.invalid',
                'eks_cluster_identity_oidc_issuer': 'https://example.invalid'},
        'security': {'eks_cluster_role_arn': 'arn:aws:iam::111122223333:role/cluster',
                     'eks_node_group_role_arn': 'arn:aws:iam::111122223333:role/node',
                     'codebuild_service_role_arn': 'arn:aws:iam::111122223333:role/build',
                     'eks_nodes_sg_id': 'sg-12345678', 'eks_cluster_security_group_id': 'sg-87654321'},
        'cluster_storage': {'efs_id': 'fs-12345678', 'storage_class_name': 'efs-sc'},
    }
    for root in roots:
        if not root.is_dir():
            continue
        existing = root / 'tests/contracts.tftest.hcl'
        if existing.exists():
            prefix = re.split(r'(?m)^run\s+"', existing.read_text(), maxsplit=1)[0]
        else:
            provider_types = set()
            for path in root.glob('*.tf'):
                for block in parse(path).get('terraform', []):
                    required = block.get('required_providers', [])
                    if isinstance(required, dict):
                        required = [required]
                    for entry in required:
                        provider_types.update(entry)
            configurations = {(kind, body.get('alias')) for kind, body in blocks(root, 'provider')}
            configurations.update((kind, None) for kind in provider_types)
            prefix = ''
            for kind, alias in sorted(configurations, key=lambda value: (value[0], value[1] or '')):
                prefix += f'mock_provider "{kind}" {{\n'
                if alias:
                    prefix += 'alias = ' + json.dumps(alias) + '\n'
                if kind == 'aws':
                    prefix += 'mock_data "aws_caller_identity" { defaults = { account_id = "111122223333" } }\n'
                    prefix += 'mock_data "aws_secretsmanager_secret_version" { defaults = { secret_string = "ssh-rsa AAAA" } }\n'
                    policy = json.dumps({'Version': '2012-10-17', 'Statement': [
                        {'Effect': 'Allow', 'Action': 'sts:AssumeRole', 'Principal': {'Service': 'ec2.amazonaws.com'}}]})
                    prefix += 'mock_data "aws_iam_policy_document" { defaults = { json = ' + json.dumps(policy) + ' } }\n'
                prefix += '}\n'
            for kind, data in blocks(root, 'data'):
                if kind == 'terraform_remote_state':
                    for name in data:
                        if name not in fixtures:
                            raise RuntimeError('Add an explicit remote-state fixture for ' + name)
                        prefix += f'override_data {{\n target = data.terraform_remote_state.{name}\n values = {{ outputs = ' + json.dumps(fixtures[name]) + ' }\n}\n'
        # Some existing test files declare global overrides after their first
        # run block. Ensure every remote-state reader has a fixture here too.
        covered = set(re.findall(r'\btarget\s*=\s*data\.terraform_remote_state\.([A-Za-z0-9_]+)', prefix))
        for kind, data in blocks(root, 'data'):
            if kind == 'terraform_remote_state':
                for name in data:
                    if name not in covered:
                        if name not in fixtures:
                            raise RuntimeError('Add an explicit remote-state fixture for ' + name)
                        prefix += f'override_data {{\n target = data.terraform_remote_state.{name}\n values = {{ outputs = ' + json.dumps(fixtures[name]) + ' }\n}\n'
        tests = root / 'tests'
        tests.mkdir(exist_ok=True)
        generated = tests / 'configuration_examples.tftest.hcl'
        runs = []
        for index, example in enumerate(sorted(root.glob('config/**/*.tfvars.example'))):
            values = parse(example)
            if values.get('eks_version') == 'REPLACE_WITH_SUPPORTED_EKS_VERSION':
                values['eks_version'] = '1.37'
            body = '\n'.join(key + ' = ' + json.dumps(value) for key, value in values.items())
            runs.append(f'run "example_{index}" {{\n command = plan\n variables {{\n{body}\n }}\n}}\n')
            inventory.append(str(example.relative_to(lab.repo)))
        generated.write_text(prefix + '\n'.join(runs))
        try:
            lab.run('terraform', f'-chdir={root}', 'test', '-filter=tests/configuration_examples.tftest.hcl', timeout=1800)
        finally:
            generated.unlink()
    (lab.logs / 'configuration-plan-inventory.json').write_text(json.dumps(inventory, indent=2))
    lab.check('every supplied environment/region example plans with explicit mock dependencies', bool(inventory), examples=len(inventory))


def contracts(lab):
    lab.run('pip', 'install', '-e', str(lab.repo / 'mcp-server') + '[http]')
    lab.run('python', '-m', 'unittest', 'discover', '-s', 'tests', '-v')
    lab.run('python', '-m', 'unittest', 'discover', '-s', 'mcp-server/tests', '-v')
    lab.run('python', '-m', 'unittest', 'discover', '-s', 'report/tests', '-t', '.', '-v')
    for script in sorted((lab.repo / 'aws').rglob('*.sh')) + sorted((lab.repo / 'deployment').rglob('*.sh')):
        lab.run('bash', '-n', script)
    lab.run('bash', 'aws/terraform/validate_terraform.sh', '--no-tfvars-check', timeout=2400)
    roots = sorted((lab.repo / 'aws/terraform/clusters').iterdir()) + sorted((lab.repo / 'aws/terraform/environments').iterdir())
    for root in roots:
        if (root / 'tests').is_dir():
            lab.run('terraform', f'-chdir={root}', 'init', '-backend=false', '-input=false')
            lab.run('terraform', f'-chdir={root}', 'test', timeout=1800)
    configuration_plans(lab, roots)
    lab.check('existing configuration, Terraform, shell, chart, plugin and report checks', True)


def call(module):
    def run(lab):
        importlib.import_module(module).run(lab)
    return run


SCENARIOS = {
    'contracts': contracts,
    'bootstrap': lambda lab: lab.bootstrap(),
    'platform': lambda lab: importlib.import_module('platform_setup').install(lab),
    'application': call('application_cases'),
    'tools': call('tool_cases'),
    'events': call('event_cases'),
    'failures': call('failure_cases'),
    'storage': call('storage_cases'),
    'identity': call('identity_cases'),
    'traffic': call('traffic_cases'),
    'cache': call('cache_cases'),
    'lifecycle': call('lifecycle_cases'),
    'onboarding': call('onboarding_cases'),
    'previous': lambda lab: importlib.import_module('upgrade_cases').previous(lab),
    'upgrade': call('upgrade_cases'),
}
ALL = ['contracts', 'bootstrap', 'platform', 'application', 'tools', 'events', 'failures', 'storage', 'identity', 'traffic', 'cache', 'lifecycle', 'onboarding']
REQUIRED = {'all': ALL, 'contracts': ['contracts'], 'platform': ['bootstrap', 'platform']}
# The practice environment: the platform and the sample shop, left running to step into.
REQUIRED['practice'] = ['bootstrap', 'platform', 'application']
# An in-place upgrade: the previous release installed with the shop, then this checkout applied over it.
REQUIRED['upgrade'] = ['previous', 'bootstrap', 'platform', 'application', 'upgrade']
for name in ['application', 'tools', 'events', 'failures', 'storage', 'identity', 'traffic', 'cache', 'lifecycle', 'onboarding']:
    REQUIRED[name] = ['bootstrap', 'platform']
    if name in ['tools', 'events', 'failures', 'traffic', 'lifecycle', 'onboarding']:
        REQUIRED[name].append('application')
    REQUIRED[name].append(name)
