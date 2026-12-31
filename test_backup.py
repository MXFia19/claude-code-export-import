"""The backup folder, taking sessions off the computer, imports that do not double a
session, cloud exports that do not either, and conversations as web pages."""
import argparse
import contextlib
import io
import json
import os
import re
import time
import unittest
import zipfile
from unittest import mock

import autobackup
import backup
import batch
import claude_session_port as csp
import readable
from test_cloud_traces import Window
from test_import_safety import Base

SID = '11111111-2222-3333-4444-555555555555'


def line(kind, content, uid, **kw):
    return json.dumps({'type': kind, 'uuid': uid, 'cwd': '/w/proj', 'timestamp': '2026-03-04T10:00:00.000Z', 'message': {'role': kind, 'content': content}, **kw})


class Case(Base):
    def setUp(self):
        super().setUp()
        self.home2, self.base2 = os.path.join(self.tmp, 'h'), os.path.join(self.tmp, 's', 'claude-code-sessions')
        self.folder = os.path.join(self.tmp, 'backup')
        self.record = os.path.join(self.base2, 'acc', 'grp', 'local_1.json')
        os.makedirs(os.path.dirname(self.record))
        os.makedirs(self.folder)
        self.jsonl = self.session(SID, 'first request here')
        with open(self.record, 'w', encoding='utf-8') as fh:
            json.dump({'cliSessionId': SID, 'cwd': '/w/proj', 'title': 'My title', 'lastFocusedAt': 5}, fh)
        patch = mock.patch.object(csp, 'candidate_app_store_bases', lambda explicit=None: [self.base2])
        patch.start()
        self.addCleanup(patch.stop)

    def session(self, sid, *said, age=3600):
        d = os.path.join(self.home2, 'projects', csp.enc_project('/w/proj'))
        os.makedirs(os.path.join(d, sid, 'subagents'), exist_ok=True)
        path = os.path.join(d, sid + '.jsonl')
        for f, text in ((path, '\n'.join(line('user', t, '%s-%d' % (sid, i)) for i, t in enumerate(said)) + '\n'),
                        (os.path.join(d, sid, 'subagents', 'a.txt'), 'side')):
            with open(f, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
            os.utime(f, (time.time() - age,) * 2)
        return path

    def say(self, fn, *a, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.result = fn(*a, **kw)
        return out.getvalue()

    def save(self):
        return self.say(batch.do_export_all, argparse.Namespace(
            out=self.folder, claude_home=self.home2, app_store=None, with_config=False, dry_run=False, cloud=None,
            cloud_file=None, cloud_folder=None, claude_bin=None))

    def states(self):
        return {r['id']: r['state'] for r in backup.sessions(self.folder, self.home2)}

    def bring_in(self, path, **kw):
        ns = dict(src=path, target_cwd=None, claude_home=self.home2, keep_id=False, keep_paths=False, git_branch=None,
                  title_suffix=None, title=None, app_store=None, no_app_index=True, index_all=False, bump_version=False,
                  no_sidecar=False, with_history=False, dry_run=False)
        return self.say(csp.do_import, argparse.Namespace(**{**ns, **kw}))

    def transcripts(self):
        d = os.path.dirname(self.jsonl)
        return sorted(f for f in os.listdir(d) if f.endswith('.jsonl'))


class Backup(Case):
    def test_states_follow_the_session(self):
        self.assertEqual(self.states(), {SID: 'new'})
        self.save()
        self.assertEqual(self.states(), {SID: 'saved'})
        self.assertIn('unchanged', self.save())
        with open(self.jsonl, 'a', encoding='utf-8') as fh:
            fh.write(line('user', 'more', 'x') + '\n')
        self.assertEqual(self.states(), {SID: 'changed'})

    def test_removed_then_still_listed_and_brought_back_as_itself(self):
        with open(self.jsonl, 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(line('user', 'from a subfolder', 'sub', sessionId='another').replace('/w/proj', '/w/proj/sub') + '\n')
        os.utime(self.jsonl, (time.time() - 3600,) * 2)
        with open(self.jsonl, 'rb') as fh:
            before = fh.read()
        self.save()
        row = backup.sessions(self.folder, self.home2)[0]
        backup.remove(row, self.home2)
        self.assertFalse(os.path.exists(self.jsonl) or os.path.exists(self.jsonl[:-6]) or os.path.exists(self.record))
        self.assertEqual(self.states(), {SID: 'only'})
        other = '99999999-2222-3333-4444-555555555555'
        self.session(other, 'something else entirely')
        self.assertIn('[keep]', self.save())
        with open(os.path.join(self.folder, 'manifest.json'), encoding='utf-8') as fh:
            manifest = {e['sessionId']: e for e in json.load(fh)}
        self.assertEqual(set(manifest), {SID, other}, 'the only copy must stay restorable')
        self.assertTrue(manifest[SID]['noRecord'], 'a faithful restore has to make it a record')
        self.bring_in(row['zip'], keep_free_id=True, skip_existing=True)
        with open(self.jsonl, 'rb') as fh:
            self.assertEqual(fh.read(), before, 'same id, same content')
        self.assertTrue(os.path.isfile(os.path.join(self.jsonl[:-6], 'subagents', 'a.txt')))

    def test_nothing_is_deleted_when_in_doubt(self):
        self.save()
        row = backup.sessions(self.folder, self.home2)[0]

        def refused(why):
            with self.assertRaises(SystemExit) as e:
                backup.remove(row, self.home2)
            self.assertIn(why, str(e.exception))
            self.assertTrue(os.path.exists(self.jsonl) and os.path.exists(self.record))
            self.assertTrue(os.path.exists(os.path.join(self.jsonl[:-6], 'subagents', 'a.txt')))
        stamp = os.stat(self.jsonl)
        with open(self.jsonl, 'r+b') as fh:           # same size, same date, one byte apart
            data = fh.read()
            fh.seek(0)
            fh.write(data.replace(b'first', b'FIRST'))
        os.utime(self.jsonl, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertTrue(csp.same_files(row['zip'], self.jsonl))
        refused('does not match')
        with open(self.jsonl, 'wb') as fh:
            fh.write(data)
        refused('used a moment ago')
        os.utime(self.jsonl, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with open(row['zip'], 'r+b') as fh:
            fh.truncate(60)
        refused('does not match')
        row['jsonl'] = os.path.join(self.tmp, 'elsewhere.jsonl')
        with self.assertRaises(SystemExit):
            backup.remove(row, self.home2)


class Twice(Case):
    def test_import_is_skipped_when_everything_is_here(self):
        z = os.path.join(self.tmp, 'a.zip')
        self.say(csp.do_export, argparse.Namespace(src=self.jsonl, out=z, app_store=None, dry_run=False))
        os.remove(self.jsonl)
        self.bring_in(z, skip_existing=True)
        self.assertTrue(self.result)
        first = self.transcripts()
        self.assertNotEqual(first, [SID + '.jsonl'], 'a new id: only the messages tell it is the same')
        with open(os.path.join(os.path.dirname(self.jsonl), first[0]), 'a', encoding='utf-8') as fh:
            fh.write(line('user', 'continued here', 'y') + '\n')
        self.assertIn('already on this computer', self.bring_in(z, skip_existing=True))
        self.assertIs(self.result, False)
        self.assertEqual(self.transcripts(), first)
        self.bring_in(z)
        self.assertEqual(len(self.transcripts()), 2, 'still possible when asked')

    def test_a_longer_version_is_not_a_copy(self):
        z, later = os.path.join(self.tmp, 'a.zip'), self.session(SID, 'first request here', 'and another')
        self.say(csp.do_export, argparse.Namespace(src=later, out=z, app_store=None, dry_run=False))
        self.session(SID, 'first request here')
        self.bring_in(z, skip_existing=True, keep_free_id=True)
        self.assertEqual(len(self.transcripts()), 2, 'the older one is neither kept alone nor written over')

    def test_restore_never_writes_over_a_session(self):
        self.save()
        with open(self.jsonl, 'a', encoding='utf-8') as fh:
            fh.write(line('user', 'newer', 'z') + '\n')
        pmap = os.path.join(self.tmp, 'map.json')
        with open(pmap, 'w') as fh:
            json.dump({'/w/proj': '/w/proj'}, fh)
        said = self.say(batch.do_import_all, argparse.Namespace(
            src=self.folder, path_map=pmap, claude_home=self.home2, app_store=None, keep_id=True, no_app_index=True,
            index_all=False, faithful=False, with_history=False, retention_days=9, dry_run=False))
        self.assertIn('already on this computer', said)
        with open(self.jsonl, encoding='utf-8') as fh:
            self.assertIn('newer', fh.read())

    def test_cloud_export_only_when_something_was_said(self):
        cid, out = 'session_01' + 'A' * 22, os.path.join(self.tmp, 'c.zip')
        said = [line('user', 'a cloud request to do', 'u1'), line('assistant', 'done', 'u2')]

        def pull(tail):
            def teleport(cloud_id, run_dir, claude, env):
                d = os.path.join(self.home2, 'projects', csp.enc_project(run_dir))
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, 'new-%s.jsonl' % tail), 'w') as fh:
                    fh.write('\n'.join(said + [line('user', 'a passing note', 'n' + tail, isMeta=True),
                                               json.dumps({'type': 'assistant', 'uuid': 's' + tail, 'message': {
                                                   'model': '<synthetic>', 'content': 'No response requested.'}}),
                                               line('user', csp.TELEPORT_MARKER + '.', tail),
                                               '{"type": "session-owner"}']) + '\n')
                return 0, ''
            with mock.patch.object(csp, '_teleport_unattended', teleport):
                return self.say(csp.export_cloud, cid, '/w/proj', out, ('claude', {}, {}), claude_home=self.home2)
        pull('t1')
        self.assertEqual(csp.cloud_bundles(self.tmp), {cid: out})
        info = csp.bundle_info(out)
        self.assertTrue(info['cloud'])
        self.assertEqual(time.gmtime(info['last'] / 1000)[:3], (2026, 3, 4), 'when it was said, not downloaded')
        with csp.open_source(out) as src:
            self.assertNotIn('No response requested', ''.join(src.lines()))
        self.assertIn('unchanged', pull('t2'))
        said.append(line('user', 'one more thing', 'u3'))
        self.assertNotIn('unchanged', pull('t3'))


class Info(Case):
    def test_a_summary_is_not_a_title(self):
        said = [line('user', 'This session is being continued from a previous conversation...', '1'),
                line('user', 'notes', '2', isCompactSummary=True), line('user', 'my question', '3')]
        self.assertEqual(csp.first_user_message(said), 'my question')

    def test_bundle_info(self):
        z = os.path.join(self.tmp, 'a.zip')
        self.say(csp.do_export, argparse.Namespace(src=self.jsonl, out=z, app_store=None, dry_run=False))
        info = csp.bundle_info(z)
        self.assertEqual((info['id'], info['title'], info['cwd'], info['encrypted']), (SID, 'My title', '/w/proj', False))
        self.assertLess(abs(info['last'] - os.path.getmtime(self.jsonl) * 1000), 3000)
        with zipfile.ZipFile(z, 'w') as fh:
            fh.writestr('config/settings.json', '{}')
        self.assertIsNone(csp.bundle_info(z))
        self.assertIsNone(csp.bundle_info(self.jsonl))


class Look(Case):
    def rows(self, **sessions):
        return [{'id': i, 'jsonl': self.session(i, *said), 'zip': '', 'last': n, 'title': i}
                for n, (i, said) in enumerate(sessions.items())]

    def fork(self, jsonl, *more):
        """A fork: other session id, same messages, then its own."""
        with open(jsonl, encoding='utf-8') as fh:
            text = fh.read().replace('"cwd"', '"forkedFrom": "x", "cwd"')
        path = os.path.join(os.path.dirname(jsonl), 'fork.jsonl')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text + ''.join(line('user', m, 'f%d' % i) + '\n' for i, m in enumerate(more)))
        return {'id': 'fork', 'jsonl': path, 'zip': '', 'last': 99, 'title': 'fork'}

    def test_only_whole_copies_are_found(self):
        a, b = self.rows(a=['one', 'two'], b=['one', 'two'])
        self.assertEqual(backup.contained([a, b]), {}, 'the same words in two sessions are no copy')
        self.assertEqual(backup.contained([a, b, self.fork(a['jsonl'], 'three')]), {'a': 'fork'})
        fork = self.fork(a['jsonl'])
        self.assertEqual(backup.contained([a, fork]), {'a': 'fork'}, 'of two equal ones, the older')
        with open(a['jsonl'], 'a', encoding='utf-8') as fh:
            fh.write(line('assistant', 'only here', 'own') + '\n')
        self.assertEqual(backup.contained([a, self.fork(b['jsonl'], 'x')]), {})

    def test_search_in_what_was_said(self):
        rows = self.rows(a=['\u00c9t\u00e9 "chaud"  ici'], b=['other'])
        with open(rows[1]['jsonl'], 'a', encoding='utf-8') as fh:
            fh.write(line('user', [{'type': 'tool_result', 'content': 'chaud'}], 'r') + '\n')
        z = os.path.join(self.tmp, 'only.zip')
        self.say(csp.do_export, argparse.Namespace(src=rows[0]['jsonl'], out=z, app_store=None, dry_run=False))
        rows.append({'id': 'only', 'jsonl': None, 'zip': z})
        for text in ('\u00e9T\u00c9 "CHAUD" ici', 'chaud'):
            self.assertEqual(backup.search(rows, text), {'a', 'only'}, text)
        self.assertEqual(backup.search(rows, 'chaud ailleurs'), set())


class Auto(Case):
    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.tmp, 'state.json')
        for p in (mock.patch.object(autobackup, 'STATE', self.state),
                  mock.patch.object(csp, 'default_claude_home', lambda explicit=None: self.home2)):
            p.start()
            self.addCleanup(p.stop)

    def test_run_updates_the_folder(self):
        self.assertEqual(autobackup.run(self.folder), 0)
        self.assertEqual(autobackup.last_run()['status'], 'ok')
        self.assertEqual(self.states(), {SID: 'saved'})

    def test_an_absent_drive_creates_nothing(self):
        away = os.path.join(self.tmp, 'unplugged')
        self.assertEqual(autobackup.run(away), 0)
        self.assertEqual(autobackup.last_run()['status'], 'away')
        self.assertFalse(os.path.exists(away))
        autobackup.run(None)
        self.assertEqual(autobackup.last_run()['status'], 'away')

    def test_a_protected_backup_is_never_rewritten_in_clear(self):
        z = os.path.join(self.folder, 'x.zip')
        with open(z, 'w') as fh:
            fh.write('as it was')
        with mock.patch.object(csp, 'zip_is_encrypted', return_value=True):
            self.assertEqual(autobackup.run(self.folder), 1)
        self.assertEqual(autobackup.last_run()['status'], 'protected')
        self.assertEqual(os.listdir(self.folder), ['x.zip'])

    def test_failures_are_told(self):
        with mock.patch.object(batch, 'do_export_all', side_effect=SystemExit('[error] the disk is full')):
            self.assertEqual(autobackup.run(self.folder), 1)
        self.assertEqual((autobackup.last_run()['status'], autobackup.last_run()['detail']), ('failed', '[error] the disk is full'))

    def test_task_is_valid_xml(self):
        import xml.etree.ElementTree as ET
        for every in autobackup.SCHEDULES:
            text = autobackup.task_xml(every, 'C:\\A & B\\x.exe', '"<g>" --backup')
            root = ET.fromstring(text.split('?>', 1)[1])
            self.assertEqual([e.text for e in root.iter() if e.tag.endswith('Command')], ['C:\\A & B\\x.exe'])


class Page(Case):
    def test_page_holds_the_conversation_and_runs_nothing(self):
        with open(self.jsonl, 'w', encoding='utf-8') as fh:
            fh.write('\n'.join([
                line('user', '<script>alert(1)</script> & **bold**', '1'), line('user', 'a hidden note', '2', isMeta=True),
                line('assistant', [{'type': 'thinking', 'thinking': 'secret thought'},
                                   {'type': 'text', 'text': 'Look:\n```py\nx < 1\n```\nand `y`'},
                                   {'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'rm "x"'}}], '3'),
                line('user', [{'type': 'tool_result', 'content': 'raw output'}], '4'),
                line('assistant', [{'type': 'text', 'text': 'Done.'}], '5'), 'not json']))
        out = os.path.join(self.tmp, 'p.html')
        self.assertEqual(readable.write_page(self.jsonl, out, 'T <1>', 'Me', 'en'), 2)
        with open(out, encoding='utf-8') as fh:
            page = fh.read()
        self.assertNotRegex(page, re.compile('<script', re.I))
        for want in ('&lt;script&gt;', '<strong>bold</strong>', 'x &lt; 1', '<code>y</code>', 'Bash – rm &quot;x&quot;',
                     'T &lt;1&gt;', 'Done.', "default-src 'none'"):
            self.assertIn(want, page)
        z, again = os.path.join(self.tmp, 'a.zip'), os.path.join(self.tmp, 'q.html')
        self.say(csp.do_export, argparse.Namespace(src=self.jsonl, out=z, app_store=None, dry_run=False))
        readable.write_page(z, again, 'T <1>', 'Me', 'en', os.path.getmtime(self.jsonl) * 1000)
        with open(again, encoding='utf-8') as fh:
            self.assertEqual(fh.read(), page, 'the same from a bundle')
        for leaves in ('secret thought', 'raw output', 'hidden note'):
            self.assertNotIn(leaves, page)


    def test_images_and_dates(self):
        def image(kind, data):
            return {'type': 'image', 'source': {'type': 'base64', 'media_type': kind, 'data': data}}
        with open(self.jsonl, 'w', encoding='utf-8') as fh:
            fh.write(line('user', [image('image/png', 'QUJD'), image('image/svg+xml', 'QUJD'),
                                   image('image/png', '"><script>')], '1'))
        out = os.path.join(self.tmp, 'p.html')
        readable.write_page(self.jsonl, out, 'T')
        with open(out, encoding='utf-8') as fh:
            page = fh.read()
        self.assertEqual(page.count('<img '), 1, 'only safe kinds, only base64')
        self.assertIn('src="data:image/png;base64,QUJD"', page)
        self.assertNotIn('<script', page)
        self.assertRegex(page, r'<time>2026-03-0[345] \d\d:00</time>')

    def test_index_lists_the_pages_made_here(self):
        d = os.path.join(self.tmp, 'pages')
        os.makedirs(d)
        for i, (name, title, project) in enumerate((('a #1', 'A & <b>', 'P'), ('b', 'Later', 'P'), ('c', 'C', 'Q'))):
            readable.write_page(self.jsonl, os.path.join(d, name + '.html'), title, last=1e12 + i * 1e8, sid=name, project=project)
        with open(os.path.join(d, 'theirs.html'), 'w') as fh:
            fh.write('<title>Not ours</title>')
        for _ in range(2):
            self.assertEqual(readable.write_index(d, 'All'), os.path.join(d, 'index.html'))
        with open(os.path.join(d, 'index.html'), encoding='utf-8') as fh:
            page = fh.read()
        self.assertEqual(page.count('<li>'), 3)
        self.assertNotIn('Not ours', page)
        self.assertIn('<a href="a%20%231.html">A &amp; &lt;b&gt;</a>', page)
        self.assertLess(page.index('Later'), page.index('A &amp;'))
        with open(os.path.join(d, 'index.html'), 'w') as fh:
            fh.write('their own index')
        self.assertEqual(readable.write_index(d, 'All'), os.path.join(d, 'claude-sessions.html'))

    def test_what_the_person_said_is_all_there(self):
        wake = ('<wake reason="x"><message trigger="true" from="human">from a &lt;project&gt;</message>'
                '<message from="human">older history</message></wake>')
        queued = [json.dumps({'type': 'attachment', 'uuid': m, 'attachment': {
            'type': 'queued_command', 'commandMode': m, 'prompt': p}})
            for m, p in (('prompt', 'typed meanwhile'), ('task-notification', '<task-notification>job'))]
        summary = csp.CONTINUED + ' that ran out of context.'
        with open(self.jsonl, 'w', encoding='utf-8') as fh:
            fh.write('\n'.join([line('assistant', 'kept from before', '9'), line('user', summary + ' First part', '0'), line('user', wake, '1', isMeta=True)] + queued
                               + [line('assistant', 'ok', '2'), line('user', summary + ' Second part', '3')]))
        out = os.path.join(self.tmp, 'p.html')
        readable.write_page(self.jsonl, out, 'T')
        with open(out, encoding='utf-8') as fh:
            page = fh.read()
        for want in ('from a &lt;project&gt;', 'typed meanwhile', '<details>', 'First part'):
            self.assertIn(want, page)
        for leaves in ('older history', 'job', 'Second part'):
            self.assertNotIn(leaves, page)


class Pages(Window):
    def rows(self):
        return [{'id': i, 'title': i, 'cwd': '/w/p', 'jsonl': None if s == 'only' else i, 'zip': i + '.zip', 'last': 1, 'size': 10, 'state': s}
                for i, s in (('a', 'saved'), ('b', 'changed'), ('c', 'only'))]

    def test_only_saved_sessions_can_be_removed_and_only_with_claude_closed(self):
        a = self.app
        with mock.patch.object(self.gui.i18n, 'lang', 'en'):
            a._show_backup(self.rows())
        self.assertEqual(a.backup_tv.item('project:' + os.path.normcase('/w/p'), 'values')[0], '1 of 3 up to date')
        a.backup_tv.selection_set(['a', 'b', 'c'])
        with mock.patch.object(self.gui, 'messagebox') as box, mock.patch.object(a, '_busy_run') as run, \
                mock.patch.object(csp, 'claude_is_running', return_value=True) as running, \
                mock.patch.object(a, '_unlock', return_value=(True, None)):
            box.askretrycancel.return_value = False
            a._do_free()
            run.assert_not_called()
            running.return_value, box.askyesno.return_value = False, False
            a._do_free()
            run.assert_not_called()
            box.askyesno.return_value = True
            a._do_free()
            run.assert_called_once()
            with mock.patch.object(backup, 'remove') as remove:
                self.assertTrue(run.call_args[0][0]()[0])
            self.assertEqual([c[0][0]['id'] for c in remove.call_args_list], ['a'])

    def test_pages_from_the_backup(self):
        a = self.app
        a._show_backup(self.rows())
        a.backup_tv.selection_set(['b', 'c'])
        with mock.patch.object(a, '_save_pages') as save:
            a._do_backup_page()
        self.assertEqual([r[0] for r in save.call_args[0][0]], ['b', 'c.zip'], 'the .zip only when it is all there is')

    def listed(self):
        tv = self.app.backup_tv
        return [i for g in tv.get_children() for i in (tv.get_children(g) or (g,))]

    def test_backup_list_searches_and_sorts(self):
        a, rows = self.app, self.rows()
        rows[1]['size'] = 99
        a._show_backup(rows)
        a._sort_backup('size')
        self.assertEqual(self.listed()[0], 'b')
        a._sort_backup('#0')
        self.assertEqual(self.listed(), ['a', 'b', 'c'])
        a.find_var.set('B')
        self.assertEqual(self.listed(), ['b'])
        with mock.patch.object(a, '_busy_run') as run, mock.patch.object(backup, 'search', return_value={'a', 'c'}), \
                mock.patch.object(a, '_unlock', return_value=(True, None)), mock.patch.object(a, '_to_read', return_value=1):
            a._search_text()
            run.call_args[0][0]()
            self.assertEqual(run.call_args[0][2](), '')
        self.assertEqual(self.listed(), ['a', 'c'])
        a.find_var.set('')
        self.assertEqual(self.listed(), ['a', 'b', 'c'])

    def test_copies_are_selected_not_deleted(self):
        a = self.app
        a._show_backup(self.rows())
        with mock.patch.object(a, '_busy_run') as run, mock.patch.object(backup, 'contained', return_value={'a': 'b'}), \
                mock.patch.object(a, '_to_read', return_value=1), mock.patch.object(backup, 'remove') as remove, \
                mock.patch.object(self.gui.i18n, 'lang', 'en'):
            a._find_copies()
            run.call_args[0][0]()
            self.assertIn('Nothing was deleted', run.call_args[0][2]())
        remove.assert_not_called()
        self.assertEqual(a.backup_tv.selection(), ('a',))
        self.assertIn('(copy)', a.backup_tv.item('a', 'text'))

    @unittest.skipUnless(autobackup.available(), 'Windows only')
    def test_automatic_backup_is_only_kept_when_windows_took_it(self):
        a = self.app
        a.backup_var.set(self.tmp)
        with mock.patch.object(self.gui, 'messagebox') as box, mock.patch.object(autobackup, 'schedule') as schedule:
            a.auto_var.set('weekly')
            a._set_auto()
            schedule.assert_called_once_with('weekly')
            box.showinfo.assert_called_once()
            schedule.side_effect = SystemExit('[error] refused')
            a.auto_var.set('daily')
            a._prefs = {'auto_backup': {'every': 'weekly'}}
            with mock.patch.object(a, '_save_prefs'):
                a._set_auto()
            self.assertEqual(a.auto_var.get(), 'weekly')
            box.showerror.assert_called_once()

    def test_cloud_sessions_have_their_own_group(self):
        a = self.app
        a._show_backup([{**r, 'cloud': r['state'] == 'only'} for r in self.rows() + [{**self.rows()[2], 'id': 'd'}]])
        self.assertEqual(len(a.backup_tv.get_children()), 2)

    def test_import_list(self):
        a, z = self.app, os.path.join(self.tmp, 'x.zip')
        with zipfile.ZipFile(z, 'w') as fh:
            fh.writestr('s1.jsonl', '{}')
            fh.writestr('meta.json', '{"title": "Shown", "cwd": "/w/p"}')
        with mock.patch.object(self.gui, 'messagebox') as box:
            a._add_bundles([z, __file__])
            self.assertIn('test_backup.py', box.showwarning.call_args[0][1])
        self.assertEqual([a.bundle_tv.item(i, 'text') for i in a.bundle_tv.get_children()], ['Shown'])
        a.bundle_tv.selection_set(a.bundle_tv.get_children())
        a._drop_bundles()
        self.assertEqual(a.bundles, {})

    def test_dialogs_reopen_where_they_were(self):
        a = self.app
        with mock.patch.object(self.gui.filedialog, 'askdirectory', return_value=self.tmp) as ask:
            a._ask('askdirectory', 'save')
            a._ask('askdirectory', 'save')
            self.assertEqual(ask.call_args[1]['initialdir'], os.path.normpath(self.tmp))


# the inherited tests run in their own file
for name in [n for n in dir(Window) if n.startswith('test_')]:
    setattr(Pages, name, None)
del Window

if __name__ == '__main__':
    unittest.main(verbosity=2)
