"""
Where the store is found, and what an export leaves behind when it goes wrong:
a Claude-Data install showed no sessions at all, and a full disk left a
truncated .zip that looked like a good one.
"""
import argparse
import contextlib
import errno
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

import batch
import claude_session_port as csp


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, '.claude')
        self.store = os.path.join(self.tmp, 'store')
        self.out = os.path.join(self.tmp, 'out')
        os.makedirs(self.store)
        os.makedirs(self.out)

    def session(self, sid, cwd='/w/p', extra=()):
        d = os.path.join(self.home, 'projects', csp.enc_project(cwd))
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, sid + '.jsonl')
        rows = [{'type': 'user', 'cwd': cwd, 'sessionId': sid, 'message': {'content': 'hello there'}}]
        with open(p, 'w', encoding='utf-8') as fh:
            for o in rows + list(extra):
                fh.write(json.dumps(o) + '\n')
        return p

    def export(self, src, out):
        with contextlib.redirect_stdout(io.StringIO()):
            csp.do_export(argparse.Namespace(src=src, out=out, app_store=self.store, dry_run=False))

    def export_all(self, out):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            batch.do_export_all(argparse.Namespace(
                out=out, claude_home=self.home, app_store=self.store, with_config=False, dry_run=False,
                cloud=None, cloud_file=None, cloud_folder=None, claude_bin=None))
        return buf.getvalue()


def full_disk(after=0):
    """Adding a file to a zip hits a full disk, once `after` files went through."""
    real, calls = csp.add_file, []

    def add_file(*a):
        calls.append(1)
        if len(calls) > after:
            raise OSError(errno.ENOSPC, 'No space left on device')
        return real(*a)
    return mock.patch.object(csp, 'add_file', add_file)


class StoreDetection(Base):
    def test_claude_data_profile_is_found(self):
        store = os.path.join(self.tmp, 'Claude-Data', 'claude_abc', 'claude-code-sessions')
        os.makedirs(store)
        env = {'LOCALAPPDATA': self.tmp, 'APPDATA': os.path.join(self.tmp, 'Roaming')}
        with mock.patch.dict(os.environ, env), mock.patch.object(csp.sys, 'platform', 'win32'):
            self.assertIn(store, csp.candidate_app_store_bases())
            self.assertEqual(csp.store_hint(), store)


class Export(Base):
    def test_metadata_survives_streaming(self):
        src = self.session('s1', extra=[{'type': 'ai-title', 'aiTitle': 'old'},
                                        {'type': 'ai-title', 'aiTitle': 'new'},
                                        {'type': 'custom-title', 'customTitle': 'mine'}])
        out = os.path.join(self.out, 'a.zip')
        self.export(src, out)
        with zipfile.ZipFile(out) as z:
            meta = json.loads(z.read('meta.json').decode('utf-8'))
        self.assertEqual((meta['cwd'], meta['aiTitle'], meta['customTitle'], meta['firstUserMessage']),
                         ('/w/p', 'new', 'mine', 'hello there'))
        self.assertEqual(os.listdir(self.out), ['a.zip'])

    def test_full_disk_leaves_nothing_and_keeps_the_earlier_bundle(self):
        src, out = self.session('s1'), os.path.join(self.out, 'a.zip')
        with open(out, 'w') as fh:
            fh.write('earlier')
        with full_disk(), self.assertRaises(csp.DiskFull):
            self.export(src, out)
        self.assertEqual(os.listdir(self.out), ['a.zip'])
        with open(out) as fh:
            self.assertEqual(fh.read(), 'earlier')

    def test_export_all_stops_at_a_full_disk(self):
        for s in ('s1', 's2', 's3'):
            self.session(s)
        with full_disk(after=1), self.assertRaises(SystemExit) as cm:
            self.export_all(self.out)
        self.assertIn('1 of 3', str(cm.exception.code))
        self.assertEqual(os.listdir(self.out), ['s1.zip'])

    def test_export_all_refuses_claudes_own_folders(self):
        self.session('s1')
        for bad in (self.store, os.path.join(self.store, 'sub'), os.path.join(self.home, 'projects')):
            with self.assertRaises(SystemExit):
                self.export_all(bad)
        self.assertEqual(os.listdir(self.store), [])

    def test_export_all_still_completes(self):
        self.session('s1')
        self.export_all(self.out)
        self.assertTrue(os.path.isfile(os.path.join(self.out, 's1.zip')))
        self.assertTrue(os.path.isfile(os.path.join(self.out, 'manifest.json')))


class GuiExportMany(Base):
    def setUp(self):
        super().setUp()
        try:
            import gui
        except ImportError as e:
            self.skipTest(str(e))
        self.gui = gui

    def many(self, *sids):
        rows = [{'title': 'same', 'cli_id': s, 'jsonl': self.session(s)} for s in sids]
        return self.gui.App._export_many(None, rows, self.out, self.store)

    def test_same_title_never_overwrites_an_earlier_export(self):
        self.assertTrue(self.many('s1')[0])
        self.assertTrue(self.many('s2', 's3')[0])
        self.assertEqual(len(os.listdir(self.out)), 3)

    def test_stops_and_reports_at_a_full_disk(self):
        with full_disk(after=1):
            ok, text = self.many('s1', 's2', 's3')
        self.assertFalse(ok)
        self.assertIn('1 of 3', text)
        self.assertNotIn('[3/3]', text)
        self.assertEqual(len(os.listdir(self.out)), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
