"""Cross-installer and rollback tests in disposable homes, with only Node on PATH."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = '.config/opencode/opencode.json'
BEFORE = (b'{\r\n "providers": {"local":{"key":"KEEP_PRIVATE","custom":[true,'
          b'{"value":12345678901234567890123,"note":"}, \\"agents\\": {}"}]}},\r\n'
          b' "agents": {"build": {"mode": "primary"}}, "default_agent": "build"\r\n}\r\n')


class ShellInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.bin = self.work/'tools'
        self.bin.mkdir()
        (self.bin/'node').symlink_to(shutil.which('node'))
        self.home = self.work/'test home'
        self.home.mkdir()
        self.config = self.home/CONFIG
        self.config.parent.mkdir(parents=True)
        self.config.write_bytes(BEFORE)
        self.config.chmod(0o640)

    def files(self):
        return {str(p.relative_to(self.home)):p.read_bytes()
                for p in self.home.rglob('*') if p.is_file() and not p.is_symlink()}

    def cli(self, *args, python=False, fail=False, **extra):
        cmd = ([sys.executable,'-IB',str(ROOT/'install.py')] if python
               else ['/bin/sh',str(ROOT/'install.sh')])
        proc = subprocess.run([*cmd,*args], cwd=self.work, text=True, capture_output=True,
                              env=dict(HOME=str(self.home),PATH=str(self.bin),**extra))
        self.assertNotIn('KEEP_PRIVATE',proc.stdout+proc.stderr)
        self.assertEqual(proc.returncode == 0, not fail, proc.stderr)
        return proc.stderr if fail else proc.stdout

    def test_preview_and_round_trip(self):
        original = self.files()
        listing = set(self.home.rglob('*'))
        for client in ('pi','opencode'):
            self.assertIn('Preview',self.cli(client,'local/org/model','--verbose'))
        self.assertEqual(set(self.home.rglob('*')), listing)
        self.assertEqual(self.files(), original)
        for client in ('pi','opencode'):
            args = (client,'local/org/model','--apply','--han')
            self.cli(*args)
            installed = self.files()
            self.assertEqual(self.config.stat().st_mode & 0o777, 0o640)
            self.assertIn('No changes',self.cli(*args,python=True))
            self.assertIn('No changes',self.cli(*args))
            self.assertEqual(self.files(),installed)
            self.cli(client,'other/m2','--no-map','--apply',python=True)
            self.assertIn('No changes',self.cli(client,'other/m2','--no-map','--apply'))
            self.cli(client,'--remove','--apply',python=True)
            self.assertEqual(self.files(),original)
            self.cli(*args,python=True)
            self.assertEqual(self.files(),installed)
            self.cli(client,'other/new:v2','--no-map','--apply')
            self.assertIn('No changes',self.cli(client,'other/new:v2','--no-map','--apply',python=True))
            self.cli(client,'--remove','--apply')
            self.assertEqual(self.files(),original)

    def test_upgrade_preserves_requested_and_installs_ledger(self):
        for client in ('pi', 'opencode'):
            args = (client, 'local/demo', '--requested-command', '--apply')
            self.cli(*args)
            base = self.home/'.config/precise-agent'/client
            index = base/'manifest.json'
            meta = json.loads(index.read_bytes())
            for key in list(meta['files']):
                if key.endswith('/ledger.mjs'):
                    (self.home/key).unlink()
                    del meta['files'][key]
            index.write_text(json.dumps(meta))
            py = client == 'pi'
            self.cli(*args, python=py)
            self.assertTrue((base/'src/core/ledger.mjs').is_file())
            self.assertTrue((base/'src'/client/'ledger.mjs').is_file())
            self.assertIn('No changes', self.cli(*args, python=not py))
            self.cli(client, '--remove', '--apply')

    def test_requested_upgrade_from_pre_module_manifest(self):
        for client in ('pi','opencode'):
            args = (client, 'local/demo', '--apply')
            self.cli(*args)
            base = self.home/'.config/precise-agent'/client
            index = base/'manifest.json'
            meta = json.loads(index.read_bytes())
            modules = [k for k in meta['files'] if k.endswith(('/requested.mjs', '/ledger.mjs'))]
            self.assertEqual(len(modules), 4)
            for k in modules:
                (self.home/k).unlink()
                del meta['files'][k]
            index.write_text(json.dumps(meta))
            py = client == 'pi'
            self.cli(*args, '--requested-command', python=py)
            self.assertTrue(json.loads((base/'profile.json').read_bytes())['requested'])
            self.assertIn('No changes', self.cli(*args, '--requested-command', python=not py))
            self.cli(client, '--remove', '--apply')
            self.assertFalse(any((self.home/k).exists() for k in modules))

    def test_created_and_existing_config(self):
        self.config.unlink()
        self.cli('opencode','local/m','--apply')
        self.cli('opencode','--remove','--apply')
        self.assertFalse(self.config.exists())
        self.config.write_bytes(b' { "a" : 42 } ')
        self.cli('opencode','local/m','--apply')
        self.cli('opencode','--remove','--apply')
        self.assertEqual(self.config.read_bytes(),b' { "a" : 42 } ')

    def test_invalid_args_and_ambiguous_configs(self):
        for args in [('pi','local/x','--a'), ('pi','local/../x','--apply'),
                     ('pi','local/x','--apply','--remove'),('pi','--han','--remove','--apply')]:
            self.cli(*args,fail=True)
        for content in [b'{"agents":{"precise":{}}}',b'{"agents":null}',b'{"agent":{}}',
                        br'{"x":[{"key":1,"\u006bey":2}]}',b'{"key":"KEEP_PRIVATE",}',b'\xff']:
            self.config.write_bytes(content)
            self.cli('opencode','local/m','--apply',fail=True)
            self.assertEqual(self.files(),{CONFIG:content})
        self.assertFalse((self.home/'.config/precise-agent').exists())

    def test_conflicts_and_local_edits(self):
        self.config.with_suffix('.jsonc').touch()
        self.cli('opencode','local/m','--apply',fail=True)
        self.config.with_suffix('.jsonc').unlink()
        self.cli('opencode','local/m','--apply')
        doc = json.loads(self.config.read_bytes())
        doc['agents']['precise']['description']='my edit'
        self.config.write_text(json.dumps(doc))
        before = self.files()
        self.cli('opencode','--remove','--apply',fail=True)
        self.assertEqual(self.files(),before)
        folder = self.home/'.pi/agent/extensions'
        folder.parent.mkdir(parents=True)
        folder.symlink_to(self.work)
        self.cli('pi','local/m','--apply',fail=True)
        folder.unlink()
        folder.mkdir()
        old = folder/'qwen-guard.js'
        old.touch()
        self.cli('pi','local/m','--apply',fail=True)
        old.unlink()
        self.cli('pi','local/m','--apply')
        (folder/'precise-agent.js').write_text('my local edit')
        before = self.files()
        self.cli('pi','--remove','--apply',fail=True)
        self.assertEqual(self.files(),before)

    def test_rollback_after_config_write(self):
        # Fail at the last rename, after merging agents.precise.
        inject = self.work/'disk-error.cjs'
        inject.write_text("""
const fs = require('node:fs');
const rename = fs.renameSync;
fs.renameSync = (src, dst) => {
  if (dst.endsWith('/manifest.json')) throw Error('simulated disk error');
  return rename(src, dst);
};
""")
        before = set(self.home.rglob('*'))
        error = self.cli('opencode','local/m','--apply',fail=True,NODE_OPTIONS='--require=./disk-error.cjs')
        self.assertIn('simulated disk error',error)
        self.assertEqual(self.files(),{CONFIG:BEFORE})
        self.assertEqual(set(self.home.rglob('*')),before)
        self.assertEqual(self.config.stat().st_mode & 0o777,0o640)
