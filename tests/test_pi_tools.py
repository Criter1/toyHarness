"""Behavioral contracts for the vendored pi tools, executed only in temporary directories."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / 'vendor/pi-tools/bridge.mjs'
NODE = shutil.which('node')
READY = NODE and (BRIDGE.parent / 'node_modules/typebox').exists()

@unittest.skipUnless(READY, 'Run npm ci --ignore-scripts in vendor/pi-tools; Node is required')
class PiToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cwd = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.env = dict(os.environ, LOOLA_ARTIFACT_DIR=str(self.cwd / 'artifacts'))

    def call(self, name, args, **options):
        request = dict(action='invoke', name=name, args=args, cwd=str(self.cwd), **options)
        completed = subprocess.run([NODE, str(BRIDGE)], input=json.dumps(request),
                                   text=True, capture_output=True, env=self.env, timeout=15, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertLessEqual(len(completed.stdout.encode()), options.get('max_output_bytes', 16384))
        result = json.loads(completed.stdout)
        self.assertLessEqual(sum(len(item.get('text', '').split('\n')) for item in result.get('content', [])), options.get('max_output_lines', 400))
        return result

    def test_catalog_is_committed_and_stable(self):
        actual = subprocess.check_output([NODE, str(BRIDGE)], input=b'{"action":"catalog"}')
        self.assertEqual(json.loads(actual), json.loads((BRIDGE.parent / 'catalog.json').read_text()))
        self.assertEqual({t['name'] for t in json.loads(actual)['tools']}, {'read','edit','write','bash','grep','find','ls'})

    def test_edit_requires_unique_nonoverlapping_original_matches(self):
        target = self.cwd / 'sample.txt'
        original = 'alpha beta gamma\nalpha beta gamma\nunique text here\n'
        target.write_text(original)
        for edits in [[{'oldText':'alpha','newText':'x'}],
                      [{'oldText':'unique text','newText':'x'}, {'oldText':'text here','newText':'y'}]]:
            result = self.call('edit', {'path':'sample.txt','edits':edits})
            self.assertTrue(result['isError'])
            self.assertEqual(target.read_text(), original)
        result = self.call('edit', {'path':'sample.txt','edits':[{'oldText':'unique text','newText':'changed'}]})
        self.assertFalse(result['isError'])
        self.assertEqual(target.read_text(), original.replace('unique text','changed'))

    def test_read_pagination_and_truncated_full_source(self):
        content = ''.join(f'line {i}\n' for i in range(1,1001))
        (self.cwd/'data.txt').write_text(content)
        result = self.call('read', {'path':'data.txt','offset':501,'limit':2})
        self.assertIn('line 501\nline 502',result['content'][0]['text'])
        result = self.call('read', {'path':'data.txt'})
        full = next(a for a in result['artifacts'] if a['kind']=='full_source')
        self.assertEqual(Path(full['path']).read_text(),content)

    def test_bash_full_artifact_and_unicode_serialized_budget(self):
        result = self.call('bash', {'command':"printf '界\\n%.0s' {1..2000}"}, max_output_bytes=2048,max_output_lines=20)
        self.assertFalse(result['isError'])
        full = next(a for a in result['artifacts'] if a['kind']=='full_output')
        self.assertEqual(Path(full['path']).read_text(),'界\n'*2000)

    def test_large_edit_diff_is_saved_without_changing_edit(self):
        original=''.join(f'old {i}\n' for i in range(1000))
        updated=original.replace('old','new')
        (self.cwd/'large').write_text(original)
        result=self.call('edit', {'path':'large','edits':[{'oldText':original,'newText':updated}]}, max_output_bytes=2048)
        self.assertFalse(result['isError'])
        self.assertEqual((self.cwd/'large').read_text(),updated)
        self.assertTrue(any(a['kind']=='full_result' for a in result['artifacts']))

    def test_structured_exit_timeout_and_invalid_arguments(self):
        self.assertEqual(self.call('bash',{'command':'exit 7'})['error']['code'],'tool_exit_error')
        self.assertEqual(self.call('bash',{'command':'sleep 5'}, timeout_seconds=0.05)['error']['code'],'tool_timeout')
        self.assertEqual(self.call('read',{'path':17})['error']['code'],'invalid_arguments')
        self.assertEqual(self.call('bogus',{})['error']['code'],'unknown_tool')

    def test_timeout_retains_full_output_artifact(self):
        result=self.call('bash', {'command':"printf 'before timeout\\n%.0s' {1..2000}; sleep 3"}, timeout_seconds=0.3)
        self.assertEqual(result['error']['code'],'tool_timeout')
        full=next(a for a in result['artifacts'] if a['kind']=='full_output')
        self.assertEqual(len(Path(full['path']).read_text().splitlines()),2000)

    def test_images_are_explicitly_unsupported(self):
        (self.cwd/'image.png').write_bytes(bytes([137,80,78,71,13,10,26,10])+bytes(40))
        self.assertEqual(self.call('read',{'path':'image.png'})['error']['code'],'unsupported_input')

    @unittest.skipUnless(shutil.which('rg'), 'rg unavailable')
    def test_grep_artifact_preserves_long_lines(self):
        text='needle '+('z'*1500)+'\n'
        (self.cwd/'match.txt').write_text(text)
        result=self.call('grep',{'pattern':'needle','glob':'*.txt'})
        self.assertFalse(result['isError'],result)
        full=next(a for a in result['artifacts'] if a['kind']=='requested_output')
        self.assertIn(text,Path(full['path']).read_text())

    @unittest.skipUnless(shutil.which('fd'), 'fd unavailable locally; Linux runtime smoke covers find')
    def test_find_and_ls(self):
        (self.cwd/'a.txt').write_text('a')
        self.assertIn('a.txt',self.call('find',{'pattern':'*.txt'})['content'][0]['text'])
        self.assertIn('a.txt',self.call('ls',{})['content'][0]['text'])
