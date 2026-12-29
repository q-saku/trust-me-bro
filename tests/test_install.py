import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import install as i


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.oc = self.home/i.OC
        self.oc.parent.mkdir(parents=True)
        self.oc.write_text('{\n  "agents": { "build": {"mode":"primary"} },\n'
                           '  "providers": {"api": {"key":"KEEP_ME"}}, "default_agent": "build"\n}\n')
        agents = self.home/'.pi/agent/AGENTS.md'
        agents.parent.mkdir(parents=True)
        agents.write_text('owner')
        self.original = self.snapshot()

    def snapshot(self):
        return {str(p.relative_to(self.home)):p.read_bytes() for p in self.home.rglob('*') if p.is_file()}

    def cli(self, *args):
        return subprocess.run([sys.executable,'-IB',str(ROOT/'install.py'),*args],
                              env={'HOME':str(self.home),'PATH':os.defpath},
                              text=True, capture_output=True, check=True).stdout

    def change(self, client, cfg):
        i.apply(i.plan(self.home,client,cfg))

    def test_preview_install_update_remove(self):
        for client in ('pi','opencode'):
            args = (client,'local/vendor/model')
            before = self.snapshot()
            self.assertIn('Preview',self.cli(*args))
            self.assertEqual(self.snapshot(),before)
            self.assertNotIn('KEEP_ME',self.cli(*args,'--apply'))
            self.assertIn('No changes',self.cli(*args,'--apply'))
            self.cli(client,'other/m2','--han','--no-map','--apply')
            base, entry, _ = i.paths(self.home,client)
            self.assertEqual((base/'LICENSE').read_bytes(), (ROOT/'LICENSE').read_bytes())
            profile = json.loads((base/'profile.json').read_bytes())
            self.assertEqual(profile,i.settings(client,'other','m2',True,False))
            self.assertNotIn('KEEP_ME', (base/'manifest.json').read_text())
            self.assertTrue(entry.exists())
        c = json.loads(self.oc.read_bytes())
        self.assertEqual(c['default_agent'],'build')
        self.assertEqual(c['agents']['precise']['model'],'other/m2')
        self.cli('opencode','--remove','--apply')
        self.assertEqual(self.oc.read_bytes(),self.original[i.OC])
        self.assertIn('No changes',self.cli('opencode','--remove','--apply'))
        self.cli('pi','--remove','--apply')
        self.assertEqual(self.original,self.snapshot())

    def test_license_upgrade_respects_unmanaged_file(self):
        cfg = i.settings('pi','demo','model')
        base, _, _ = i.paths(self.home,'pi')
        doc, index = base/'LICENSE', base/'manifest.json'
        for conflict in (False, True):
            self.change('pi',cfg)
            meta = json.loads(index.read_bytes())
            del meta['files'][str(doc.relative_to(self.home))]
            index.write_bytes(i.encode(meta))
            if conflict:
                doc.write_text('another notice')
                with self.assertRaisesRegex(ValueError,'already exists'):
                    self.change('pi',cfg)
            else:
                doc.unlink()
                self.change('pi',cfg)
                self.assertEqual(doc.read_bytes(),(ROOT/'LICENSE').read_bytes())
            self.change('pi',None)
            if conflict:
                self.assertEqual(doc.read_text(),'another notice')
            else:
                self.assertFalse(doc.exists())

    def test_config_created_then_modified(self):
        self.oc.unlink()
        cfg = i.settings('opencode','local','test')
        self.change('opencode',cfg)
        self.change('opencode',None)
        self.assertFalse(self.oc.exists())
        self.change('opencode',cfg)
        data = json.loads(self.oc.read_bytes())
        data['agents']['other'] = {'mode':'primary'}
        data['extra'] = 1
        self.oc.write_text(json.dumps(data,sort_keys=True,indent=2))
        self.change('opencode',None)
        self.assertEqual(json.loads(self.oc.read_bytes()),{'agents':{'other':{'mode':'primary'}}, 'extra':1})

    def test_conflicts(self):
        for body in ('{"agents":{"precise":{}}}', '{"agents":1}', '{"x":0,"x":1}',
                     '{"agent":{}}', '// comments\n{}'):
            self.oc.write_text(body)
            before = self.snapshot()
            with self.assertRaises(ValueError):
                self.change('opencode',i.settings('opencode','p','model'))
            self.assertEqual(self.snapshot(),before)

    def test_reject_modified(self):
        config = i.settings('opencode','local','m')
        self.change('opencode',config)
        data = json.loads(self.oc.read_bytes())
        data['agents']['precise']['description']='my custom text'
        self.oc.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.change('opencode',None)
        self.change('pi',i.settings('pi','test','m'))
        _, entry, _ = i.paths(self.home,'pi')
        entry.write_text('modified')
        with self.assertRaises(ValueError):
            self.change('pi',None)
        self.assertEqual(entry.read_text(),'modified')

    def test_symlinks_and_legacy(self):
        folder = self.home/'.pi/agent/extensions'
        folder.symlink_to(self.home)
        cfg = i.settings('pi','demo','model')
        with self.assertRaises(ValueError):
            i.plan(self.home,'pi',cfg)
        folder.unlink()
        folder.mkdir()
        (folder/'qwen-guard.js').touch()
        with self.assertRaises(ValueError):
            i.plan(self.home,'pi',cfg)

    def test_rollback_after_config_change(self):
        original = i.replace
        changes = i.plan(self.home,'opencode',i.settings('opencode','demo','model'))
        def fail(path,data,mode):
            if path.name == 'manifest.json':
                raise OSError('injected')
            original(path,data,mode)
        with patch.object(i,'replace',fail), self.assertRaises(OSError):
            i.apply(changes)
        self.assertEqual(self.original,self.snapshot())

    def test_concurrent_update(self):
        changes = i.plan(self.home,'opencode',i.settings('opencode','demo','model'))
        self.oc.write_text('{"other":true}')
        before = self.snapshot()
        with self.assertRaises(ValueError):
            i.apply(changes)
        self.assertEqual(before,self.snapshot())

    def test_invalid_selection(self):
        for value in ('../name', '', 'a#b', 'a\nb', 'a/../b', 'foo {file:x}'):
            with self.assertRaises(ValueError):
                i.settings('pi','test',value)

    def test_only_explicit_apply_writes(self):
        for args in [('pi','demo/model','--a'), ('opencode','--remove','--han','--apply')]:
            with self.assertRaises(subprocess.CalledProcessError):
                self.cli(*args)
            self.assertEqual(self.original, self.snapshot())
