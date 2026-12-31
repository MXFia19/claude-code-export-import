"""Finding cloud sessions in what the desktop app stored, and downloading them with
versions of Claude Code that insist on a checkout."""
import json
import os
import unittest
from unittest import mock

import claude_session_port as csp
import cloud_traces as ct
from test_import_safety import Base

A, B, C = ('session_01' + c * 22 for c in 'ABC')


def varint(n):
    out = b''
    while n > 127:
        out += bytes([n & 127 | 128])
        n >>= 7
    return out + bytes([n])


def log_file(payload):
    """One record, split over 32 KB blocks the way LevelDB does."""
    out, first = b'', True
    while True:
        room = 32768 - len(out) % 32768 - 7
        piece, payload = payload[:room], payload[room:]
        kind = (1 if not payload else 2) if first else (4 if not payload else 3)
        out += b'\0' * 4 + len(piece).to_bytes(2, 'little') + bytes([kind]) + piece
        first = False
        if not payload:
            return out


def table_file(value):
    """A table with one compressed data block."""
    def block(key, val):
        return varint(0) + varint(len(key)) + varint(len(val)) + key + val + b'\0' * 4 + (1).to_bytes(4, 'little')
    raw = block(b'k', value)
    packed = varint(len(raw)) + b''.join(bytes([59 << 2]) + raw[i:i + 60] if len(raw[i:i + 60]) == 60 else
                                         bytes([(len(raw[i:i + 60]) - 1) << 2]) + raw[i:i + 60]
                                         for i in range(0, len(raw), 60))
    out = packed + b'\x01' + b'\0' * 4
    index = block(b'k', varint(0) + varint(len(packed)))
    handle = varint(0) + varint(0) + varint(len(out)) + varint(len(index))
    return out + index + b'\0' * 5 + handle.ljust(40, b'\0') + b'\0' * 8


class Snappy(unittest.TestCase):
    def test_literals_and_overlapping_copies(self):
        self.assertEqual(ct.unsnappy(b'\x0a' + b'\x04ab' + b'\x11\x02'), b'ab' * 5)     # copy longer than its offset

    def test_damaged_data_is_an_error_not_a_hang(self):
        for bad in (b'\x0a\x11\x02', b'\x05\x04ab'):
            with self.assertRaises((ValueError, IndexError)):
                ct.unsnappy(bad)


class Traces(Base):
    def setUp(self):
        super().setUp()
        profile = os.path.join(self.tmp, 'profile')
        self.base = os.path.join(profile, 'claude-code-sessions')
        self.ls = os.path.join(profile, 'Local Storage', 'leveldb')
        self.idb = os.path.join(profile, 'IndexedDB', 'https_claude.ai_0.indexeddb.leveldb')
        for d in (self.base, self.ls, self.idb):
            os.makedirs(d)

    def put(self, folder, name, data):
        with open(os.path.join(folder, name), 'wb') as fh:
            fh.write(data)

    def test_log_and_table_and_object(self):
        read = json.dumps({A: {'uuid': 'u', 'at': 1797435826741}, B: {'uuid': 'u', 'at': 1797435826999}},
                          separators=(',', ':'))
        self.put(self.ls, '1.log', log_file(b'x' * 32700 + b'\x01' + read.encode()))    # crosses a block
        recent = '{"key":"code:%s","kind":"code","href":"/x","title":"L\u2019été"}' % A
        self.put(self.ls, '2.ldb', table_file(b'\x00' + recent.encode('utf-16-le')))
        self.put(self.ls, '3.ldb', table_file(('"repo":"me/proj","session_id":"%s"' % B).encode()))
        title = 'Chercher les bugs é'.encode('latin1')
        self.put(self.idb, '4.log', log_file(b'o"\x02id"\x20' + C.encode() + b'"\x05title"' + varint(len(title)) + title))
        self.assertEqual(ct.find_cloud_sessions(self.base), [
            {'id': B, 'title': None, 'repo': 'me/proj', 'last': 1797435826999},
            {'id': A, 'title': 'L\u2019été', 'repo': None, 'last': 1797435826741},
            {'id': C, 'title': 'Chercher les bugs é', 'repo': None, 'last': 0}])

    def test_local_sessions_mirrored_by_remote_control_are_left_out(self):
        self.put(self.ls, '1.log', log_file((A + ' ' + B).encode()))
        self.put(self.base, 'local_x.json', json.dumps({'bridgeSessionIds': ['cse_' + A[8:]]}).encode())
        self.assertEqual([r['id'] for r in ct.find_cloud_sessions(self.base)], [B])

    def test_damaged_files_and_no_profile(self):
        for name in ('1.ldb', '2.log'):
            self.put(self.ls, name, os.urandom(5000))
        self.assertEqual(ct.find_cloud_sessions(self.base), [])
        self.assertEqual(ct.find_cloud_sessions(os.path.join(self.tmp, 'none', 'x')), [])


class SavedPage(Traces):
    PAGE = ('<a href="https://claude.ai/code/%s?x=1"><svg></svg><span>Un  titre &amp; plus</span><span>Cloud</span></a>'
            '<a href="/code/%s"><p>On a PC</p><p>Remote Control \u00b7 Hors ligne</p></a>'
            '<a href="/code/project/chan_1">Project</a><p>outside</p>' % (A, B))

    def test_html_and_mhtml(self):
        import quopri
        want = {A: 'Un titre & plus', B: ''}
        self.put(self.tmp, 'p.html', self.PAGE.encode())
        self.assertEqual(ct.read_saved_page(os.path.join(self.tmp, 'p.html')), want)
        self.put(self.tmp, 'p.mhtml', b'MIME-Version: 1.0\nContent-Type: multipart/related; boundary="b"\n\n--b\n'
                 b'Content-Type: text/html\nContent-Transfer-Encoding: quoted-printable\n\n'
                 + quopri.encodestring(self.PAGE.encode()) + b'\n--b--\n')
        self.assertEqual(ct.read_saved_page(os.path.join(self.tmp, 'p.mhtml')), want)

    def test_merged_with_the_traces(self):
        self.put(self.ls, '1.log', log_file((B + ' ' + C).encode()))
        rows = ct.find_cloud_sessions(self.base, {A: 'New one', B: '', C: 'Its title'})
        self.assertEqual({r['id']: r['title'] for r in rows}, {A: 'New one', C: 'Its title'})
        self.put(self.base, 'local_x.json', json.dumps({'bridgeSessionIds': [A]}).encode())
        self.assertEqual([r['id'] for r in ct.find_cloud_sessions(self.base, {A: 'Pinned, unmarked'})], [B, C])


class Checkout(Base):
    def run_with(self, *answers):
        calls = []

        def run(cmd, **kw):
            calls.append((cmd, kw))
            return answers[len(calls) - 1]
        with mock.patch.object(csp, '_run', run), mock.patch('builtins.print'):
            return csp._teleport_unattended(A, self.tmp, 'claude', {'X': '1'}), calls

    def test_clones_the_repository_it_asks_for(self):
        result, calls = self.run_with((1, 'Run claude --teleport x from a checkout of me/my.proj.'), (0, ''), (0, 'ok'))
        self.assertEqual(result, (0, 'ok'))
        self.assertIn('https://github.com/me/my.proj.git', calls[1][0])
        self.assertEqual(calls[1][1]['env']['GIT_TERMINAL_PROMPT'], '0')
        self.assertEqual({c[1]['cwd'] for c in calls}, {self.tmp}, 'only ever the scratch folder')
        self.assertEqual(calls[2][0][1:3], ['--setting-sources', 'user'], "the clone's hooks must not run")

    def test_other_failures_are_reported_as_they_are(self):
        result, calls = self.run_with((1, 'no such session'))
        self.assertEqual((result, len(calls)), ((1, 'no such session'), 1))
        result, calls = self.run_with((1, 'from a checkout of me/p.'), (128, 'not found'))
        self.assertEqual((result[0], len(calls)), (128, 2))
        self.assertIn('not found', result[1])

    def test_cli_one_folder_deeper(self):
        exe = 'claude.exe' if os.name == 'nt' else 'claude'
        for v in ('2.1.9/aaa', '2.1.10/bbb'):
            os.makedirs(os.path.join(self.tmp, 'claude-code', v))
            open(os.path.join(self.tmp, 'claude-code', v, exe), 'w').close()
        with mock.patch.object(csp.shutil, 'which', return_value=None):
            self.assertIn('2.1.10', csp.find_claude_cli(self.store))


def user(content, **kw):
    return json.dumps({'type': 'user', 'message': {'role': 'user', 'content': content}, **kw})


class Names(unittest.TestCase):
    def test_plain_session(self):
        self.assertEqual(csp.cloud_session_name([
            user('<session-context nonce="1">Be nice to everyone here</session-context>'),
            user('This session is being continued from a previous conversation that ran out'),
            user('a note for the model only', isMeta=True), user('ok'),
            user([{'type': 'image'}, {'type': 'text', 'text': 'Fix the\nlogin page please'}]),
            user('Something else entirely, later on')]), 'Fix the login page please')

    def test_project_session(self):
        wake = ('<wake reason="mention"><project id="c" name="My &amp; app"><message trigger="true" from="human">%s'
                '</message><message from="system">options: a / b</message></project>'
                '<system-note>act on it</system-note></wake>')
        self.assertEqual(csp.cloud_session_name([user(wake % 'yes'), user(wake % 'Review the site&#39;s links', isMeta=True)]),
                         "My & app – Review the site's links")
        self.assertEqual(csp.cloud_session_name([user(wake % 'yes')]), 'My & app – yes')

    def test_messages_of_the_harness_are_not_names(self):
        def wake(*messages):
            return user('<wake>' + ''.join('<message trigger="true" %s>%s</message>' % m for m in messages) + '</wake>')
        intro = ('from="system" trust="principal" role="initiator"', 'You are a Thread Session created by someone')
        self.assertIsNone(csp.cloud_session_name([wake(intro, ('from="agent"', 'All nine bugs are fixed now'))]))
        self.assertEqual(csp.cloud_session_name([wake(intro), wake(('from="agent" role="initiator"', 'Look at the site and relays'))]),
                         'Look at the site and relays')
        self.assertEqual(csp.cloud_session_name([wake(('from="human"', 'Pressed the button "All of the five" on card')),
                                                 wake(('from="system"', 'thread title: Test the safety of tokens'))]),
                         'Test the safety of tokens')

    def test_long_or_missing(self):
        self.assertLessEqual(len(csp.cloud_session_name([user('word ' * 60)])), 71)
        self.assertIsNone(csp.cloud_session_name(['not json "user"', user(None), '[1, "user"]']))


class Window(Base):
    def setUp(self):
        super().setUp()
        try:
            import tkinter as tk
            self.root = tk.Tk()
        except Exception as e:                                   # noqa: BLE001
            self.skipTest('no display (%s)' % e)
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        import gui
        self.gui = gui
        self.app = gui.App(self.root)
        rows = [{'id': i, 'title': t, 'repo': None, 'last': 0} for i, t in ((A, 'One'), (B, None))]
        with mock.patch.object(gui.cloud_traces, 'find_cloud_sessions', return_value=rows):
            self.app.show('cloud')

    def test_list_and_link_exclude_each_other(self):
        a = self.app
        a.cloud_tv.selection_set([A, B])
        a.cloud_id_var.set(C)
        self.assertEqual(a.cloud_tv.selection(), ())
        a.cloud_tv.selection_set([A])
        a._cloud_selected()
        self.assertEqual(a.cloud_id_var.get(), '')

    def test_one_failure_does_not_stop_the_others(self):
        def export(sid, folder, out, cli, **kw):
            if sid == A:
                raise SystemExit('[error] nothing in the cloud')
            open(out, 'w').close()
        with mock.patch.object(csp, 'cloud_cli', return_value=()), mock.patch.object(csp, 'export_cloud', export):
            ok, text = self.app._export_cloud_many([(A, 'One'), (B, None)], '/p', self.out)
        self.assertFalse(ok)
        self.assertIn('1 of 2 sessions were saved. Not these: One', text)
        self.assertEqual(os.listdir(self.out), ['claude-session-%s.zip' % B])

    def test_a_remote_control_session_is_no_failure_and_is_remembered(self):
        tried, elsewhere = [], []

        def export(sid, folder, out, cli, **kw):
            tried.append(sid)
            if sid == A:
                raise SystemExit("Can't teleport this Remote Control session because ...")
            open(out, 'w').close()
        with mock.patch.object(csp, 'cloud_cli', return_value=()), mock.patch.object(csp, 'export_cloud', export), \
                mock.patch.object(self.app, 'after', lambda ms, fn, *a: fn(*a)):
            for _ in range(2):
                ok, text = self.app._export_cloud_many([(A, 'One'), (B, None)], '/p', self.out, elsewhere)
                self.assertTrue(ok, text)
        self.assertEqual(tried, [A, B, B], 'known by now, so not tried again')
        self.assertEqual(elsewhere, ['One', 'One'])
        self.assertIn('Remote Control', self.app.cloud_tv.item(A, 'text'))

    def test_the_picker_checks_the_folder_first(self):
        self.app.cloud_dir_var.set(self.tmp)
        with mock.patch.object(self.gui, 'messagebox') as box, mock.patch.object(self.app, '_save_cloud') as save:
            for problem in ('none', 'dirty'):
                with mock.patch.object(csp, 'checkout_problem', return_value=problem):
                    self.app._do_pick_cloud()
            self.assertEqual(box.showwarning.call_count, 2)
            box.askokcancel.assert_not_called()
            save.assert_not_called()
            with mock.patch.object(csp, 'checkout_problem', return_value=None):
                self.app._do_pick_cloud()
            save.assert_called_once()

    def test_names_are_found_shown_and_used(self):
        def export(sid, *a, **kw):
            if sid == A:
                raise SystemExit("Can't teleport this Remote Control session because ...")
            return 'Proj', 'Found name'
        self.app.cloud_rows[0]['title'] = None
        self.app._busy = True
        with mock.patch.object(csp, 'cloud_cli', return_value=()), mock.patch.object(csp, 'export_cloud', export), \
                mock.patch.object(self.app, 'after', lambda ms, fn, *a: fn(*a)):
            self.assertTrue(self.app._name_sessions([A, B], None, None)[0])
        self.app._busy = False
        self.assertEqual(self.app.cloud_names, {A: '', B: ('Proj', 'Found name')})
        self.assertEqual(self.app.cloud_tv.item(B, 'text'), 'Proj – Found name')
        self.app._add_detected()
        text = self.app.mig_cloud_text.get('1.0', 'end')
        self.assertIn('Found name', text)
        self.assertNotIn(A, text, 'a Remote Control session has nothing to download')

    def test_a_session_stays_once_the_app_forgets_it(self):
        self.assertEqual(self.app.cloud_page, {A: 'One'})
        with mock.patch.object(self.app, '_store_or_none', return_value=os.path.join(self.tmp, 'none', 'x')):
            self.app._detect_cloud()
        self.assertEqual([r['title'] for r in self.app.cloud_rows], ['One'])

    def test_sessions_of_a_project_are_grouped(self):
        a, tv = self.app, self.app.cloud_tv
        a.cloud_rows = [{'id': i, 'title': t, 'repo': r, 'last': 0}
                        for i, t, r in ((A, None, None), (B, 'Alone', 'me/other'), (C, 'From its repo', 'me/PROJ'))]
        a.cloud_names = {A: ['Proj', 'Found name']}
        a._show_cloud_rows()
        self.assertEqual(tv.get_children(), ('project:proj', B))
        self.assertEqual([tv.item(i, 'text') for i in tv.get_children('project:proj')], ['Found name', 'From its repo'])
        tv.selection_set('project:proj', C)
        self.assertEqual(self.gui._picked(tv), [A, C], 'a project stands for its sessions, each once')
        tv.item('project:proj', open=False)
        a._show_cloud_rows()
        self.assertFalse(tv.item('project:proj', 'open'), 'stays folded')

    def test_open_a_saved_page(self):
        page = os.path.join(self.tmp, 'p.html')
        with open(page, 'w', encoding='utf-8') as fh:
            fh.write(SavedPage.PAGE)
        with mock.patch.object(self.gui, 'messagebox') as box, mock.patch.object(self.app, '_detect_cloud'):
            self.app._add_cloud_pages([page])
            self.assertEqual(self.app.cloud_page, {A: 'Un titre & plus', B: ''})
            box.showwarning.assert_not_called()
            with open(page, 'w') as fh:
                fh.write('<p>nothing</p>')
            self.app._add_cloud_pages([page])
            box.showwarning.assert_called_once()

    def test_detected_sessions_go_to_the_migration_once(self):
        import batch
        self.app._add_detected()
        self.app._add_detected()
        specs = batch.parse_cloud_specs([self.app.mig_cloud_text.get('1.0', 'end')], self.tmp)
        self.assertEqual([s[0] for s in specs], [A, B])


if __name__ == '__main__':
    unittest.main(verbosity=2)
