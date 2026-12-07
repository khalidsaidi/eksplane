"""The integration cleanup command may remove only its own labeled resources."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'tests/integration/run.sh'
NAME = 'eksplane-test-19700101000000-7'


class CleanupOwnership(unittest.TestCase):
    def invoke(self, container_label, volume_label, name=NAME):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            state = folder / 'state.json'
            state.write_text(json.dumps({'container': True, 'volume': True,
                                        'container_label': container_label, 'volume_label': volume_label,
                                        'removed': []}))
            executable = folder / 'docker'
            executable.write_text(f'#!{sys.executable}\n' + '''import json,os,sys
from pathlib import Path
p=Path(os.environ['DOCKER_TEST_STATE']); d=json.loads(p.read_text()); a=sys.argv[1:]
if a[:2]==['container','inspect']: sys.exit(0 if d['container'] else 1)
if a[:2]==['volume','inspect']:
 if not d['volume']: sys.exit(1)
 if '--format' in a: print(d['volume_label'])
elif a and a[0]=='inspect': print(d['container_label'])
elif a[:2]==['rm','-f']: d['container']=False; d['removed'].append(a)
elif a[:2]==['volume','rm']: d['volume']=False; d['removed'].append(a)
else: sys.exit('Unexpected Docker operation: '+repr(a))
p.write_text(json.dumps(d))
''')
            executable.chmod(0o755)
            result = subprocess.run(['bash', str(RUN), 'clean', name], text=True, capture_output=True,
                env=dict(os.environ, PATH=str(folder) + os.pathsep + os.environ['PATH'], DOCKER_TEST_STATE=str(state)))
            return result.returncode, json.loads(state.read_text())

    def test_unrelated_name_is_rejected_before_docker(self):
        status, state = self.invoke('true', 'true', 'unrelated-project')
        self.assertNotEqual(status, 0)
        self.assertEqual(state['removed'], [])

    def test_unlabeled_container_is_retained(self):
        status, state = self.invoke('<no value>', 'true')
        self.assertNotEqual(status, 0)
        self.assertTrue(state['container'])
        self.assertTrue(state['volume'])

    def test_unlabeled_volume_is_retained(self):
        status, state = self.invoke('true', '<no value>')
        self.assertNotEqual(status, 0)
        self.assertFalse(state['container'])
        self.assertTrue(state['volume'])

    def test_owned_resources_are_removed_by_exact_name(self):
        status, state = self.invoke('true', 'true')
        self.assertEqual(status, 0)
        self.assertEqual(state['removed'], [['rm', '-f', NAME], ['volume', 'rm', NAME + '-docker']])
