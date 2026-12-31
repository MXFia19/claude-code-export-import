"""
An import that dies half way must leave the destination as it was, and the job
controls (cancel, resume, read-back) must not cost anyone a session.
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
        self.addCleanup(self.reset)
        self.reset()
        self.src, self.dest = os.path.join(self.tmp, 'src'), os.path.join(self.tmp, 'dest')
        self.store, self.out = os.path.join(self.tmp, 'store'), os.path.join(self.tmp, 'out')
        for d in (self.store, self.out, self.dest):
            os.makedirs(d)

    def reset(self):
        csp.job.cancel.clear()
        csp.job.password = None

    def session(self, sid='s1', n=3, cwd='/w/p'):
        d = os.path.join(self.src, 'projects', csp.enc_project(cwd))
        os.makedirs(os.path.join(d, sid, 'subagents'), exist_ok=True)
        with open(os.path.join(d, sid, 'subagents', 'a.bin'), 'wb') as fh:
            fh.write(b'\x00\xff\r\n' * 10)
        p = os.path.join(d, sid + '.jsonl')
        with open(p, 'w', encoding='utf-8', newline='\n') as fh:
            for i in range(n):
                fh.write(json.dumps({'type': 'user', 'cwd': cwd, 'sessionId': sid,
                                     'message': {'content': 'é\u2028 %d in /w/p/x' % i}}, ensure_ascii=False) + '\n')
        return p

    def quiet(self, fn, **kw):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            fn(argparse.Namespace(**kw))
        return buf.getvalue()

    def export(self, src, name='a.zip'):
        out = os.path.join(self.out, name)
        self.quiet(csp.do_export, src=src, out=out, app_store=self.store, dry_run=False)
        return out

    def imp(self, src, **kw):
        a = dict(src=src, target_cwd='/new/q', claude_home=self.dest, keep_id=True, keep_paths=False,
                 git_branch=None, title_suffix=None, title=None, app_store=self.store, no_app_index=True,
                 index_all=False, bump_version=False, no_sidecar=False, with_history=False, dry_run=False)
        return self.quiet(csp.do_import, **{**a, **kw})

    def export_all(self):
        return self.quiet(batch.do_export_all, out=self.out, claude_home=self.src, app_store=self.store,
                          with_config=False, dry_run=False, cloud=None, cloud_file=None, cloud_folder=None,
                          claude_bin=None)

    def tree(self, root):
        return sorted(os.path.relpath(os.path.join(r, f), root).replace(os.sep, '/')
                      for r, _, fs in os.walk(root) for f in fs)


class Import(Base):
    def check_imported(self):
        self.assertEqual(self.tree(self.dest), ['projects/-new-q/s1.jsonl', 'projects/-new-q/s1/subagents/a.bin'])
        self.assertEqual(os.listdir(self.dest), ['projects'], 'the staging folder has to go')
        with open(os.path.join(self.dest, 'projects', '-new-q', 's1.jsonl'), encoding='utf-8', newline='\n') as fh:
            rows = [json.loads(ln) for ln in fh]
        self.assertEqual([r['message']['content'] for r in rows], ['é\u2028 %d in /new/q/x' % i for i in range(3)])
        self.assertEqual({r['cwd'] for r in rows}, {'/new/q'})
        with open(os.path.join(self.dest, 'projects', '-new-q', 's1', 'subagents', 'a.bin'), 'rb') as fh:
            self.assertEqual(fh.read(), b'\x00\xff\r\n' * 10)

    def test_from_a_bundle(self):
        self.imp(self.export(self.session()))
        self.check_imported()

    def test_from_a_raw_transcript(self):
        self.imp(self.session())
        self.check_imported()

    def test_forks_keep_their_own_id(self):
        a, b = self.session('s1'), self.session('s2')
        with open(a, encoding='utf-8') as fh:
            inherited = fh.read()               # s2 is a fork: its lines say s1
        with open(b, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(inherited)
        self.imp(self.export(a, 'a.zip'))
        self.imp(self.export(b, 'b.zip'))
        d = os.path.join(self.dest, 'projects', '-new-q')
        self.assertEqual(sorted(f for f in os.listdir(d) if f.endswith('.jsonl')), ['s1.jsonl', 's2.jsonl'])
        with open(os.path.join(d, 's2.jsonl'), encoding='utf-8') as fh:
            self.assertEqual(json.loads(fh.readline())['sessionId'], 's2')

    def test_nothing_is_unpacked_to_the_temp_folder(self):
        z = self.export(self.session())
        with mock.patch.object(tempfile, 'mkdtemp', side_effect=AssertionError('temp folder used')):
            self.imp(z)

    def test_no_room_is_refused_before_writing(self):
        z = self.export(self.session())
        with mock.patch.object(csp, 'free_space', return_value=10), self.assertRaises(csp.DiskFull):
            self.imp(z)
        self.assertEqual(os.listdir(self.dest), [])

    def test_failure_half_way_keeps_what_was_there(self):
        z = self.export(self.session())
        self.imp(z)
        real, calls = csp.job.advance, []

        def advance(n):
            calls.append(n)
            if len(calls) == 4:      # the transcript is written, the sidecar is not
                raise OSError(errno.ENOSPC, 'No space left on device')
            real(n)
        with mock.patch.object(csp.job, 'advance', advance), self.assertRaises(csp.DiskFull):
            self.imp(z)
        self.check_imported()

    def test_cancel_leaves_nothing(self):
        z = self.export(self.session())
        csp.job.cancel.set()
        with self.assertRaises(csp.Cancelled):
            self.imp(z)
        self.assertEqual(os.listdir(self.dest), [])

    def test_a_path_out_of_the_session_is_refused(self):
        z = os.path.join(self.out, 'evil.zip')
        with zipfile.ZipFile(z, 'w') as f:
            f.writestr('s1.jsonl', json.dumps({'cwd': '/w/p', 'sessionId': 's1'}) + '\n')
            f.writestr('s1/../../../evil.txt', 'x')
        with self.assertRaises(SystemExit):
            self.imp(z)
        self.assertEqual(self.tree(self.dest), [])

    def test_import_all_checks_the_room_for_everything_first(self):
        self.session('s1')
        self.session('s2')
        self.export_all()
        pmap = os.path.join(self.tmp, 'map.json')
        with open(pmap, 'w') as fh:
            json.dump({'/w/p': '/new/q'}, fh)
        kw = dict(src=self.out, path_map=pmap, claude_home=self.dest, app_store=self.store, keep_id=True,
                  no_app_index=True, index_all=False, faithful=False, with_history=False,
                  retention_days=999999, dry_run=False)
        with mock.patch.object(csp, 'free_space', return_value=10), self.assertRaises(csp.DiskFull):
            self.quiet(batch.do_import_all, **kw)
        self.assertEqual(os.listdir(self.dest), [])
        self.assertIn('imported 2, failed/skipped 0', self.quiet(batch.do_import_all, **kw))


class Export(Base):
    def test_resume_skips_only_what_is_unchanged(self):
        self.session('s1')
        changed = self.session('s2')
        self.assertNotIn('[skip]', self.export_all())
        self.assertEqual(self.export_all().count('[skip]'), 2)
        with open(changed, 'a') as fh:
            fh.write('{}\n')
        self.assertEqual(self.export_all().count('[skip]'), 1)
        with open(os.path.join(self.out, 'manifest.json')) as fh:
            self.assertEqual(len(json.load(fh)), 2, 'skipped sessions still belong in the manifest')

    def test_a_truncated_bundle_is_not_taken_for_a_good_one(self):
        p = self.session()
        z = self.export(p)
        self.assertTrue(csp.bundle_is_current(z, p, self.store))
        with open(z, 'r+b') as fh:
            fh.truncate(os.path.getsize(z) // 2)
        self.assertFalse(csp.bundle_is_current(z, p, self.store))

    def test_a_bundle_that_does_not_read_back_is_not_kept(self):
        p = self.session()
        real = csp.verify_zip

        def damaged(path, name=None):
            with open(path, 'r+b') as fh:
                fh.seek(60)
                fh.write(b'\xaa' * 20)
            real(path, name)
        with mock.patch.object(csp, 'verify_zip', damaged), self.assertRaises(SystemExit):
            self.export(p)
        self.assertEqual(os.listdir(self.out), [])

    def test_cancel_stops_the_whole_export(self):
        self.session('s1')
        self.session('s2')
        csp.job.cancel.set()
        with self.assertRaises(SystemExit) as cm:
            self.export_all()
        self.assertIn('0 of 2', str(cm.exception.code))
        self.assertEqual(os.listdir(self.out), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
