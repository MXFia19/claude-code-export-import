"""The window itself: list, language, folders set by hand, cancel (needs a display)."""
import ast
import os
import sys
import string
import unittest
from unittest import mock

import i18n
from test_import_safety import Base

HERE = os.path.dirname(os.path.abspath(__file__))


class Translations(unittest.TestCase):
    def test_placeholders_match(self):
        def fields(s):
            return sorted(f for _, f, _, _ in string.Formatter().parse(s) if f)
        for en, fr in i18n.FR.items():
            self.assertEqual(fields(en), fields(fr), en)

    def test_every_message_has_a_translation(self):
        with open(os.path.join(HERE, 'gui.py'), encoding='utf-8') as fh:
            tree = ast.parse(fh.read())
        used = [n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call)
                and getattr(n.func, 'id', '') == 'tr' and isinstance(n.args[0], ast.Constant)]
        self.assertGreater(len(used), 40)
        self.assertEqual([t for t in used if t not in i18n.FR], [])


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
        self.addCleanup(setattr, i18n, 'lang', i18n.lang)
        i18n.lang = 'en'
        rows = [dict(title=t, cwd=c, cli_id=t, jsonl=t, last=last, archived=a, size=size)
                for t, c, last, a, size in (('Alpha', '/w/one', 3000, False, 5), ('beta', '/w/two', 9000, False, 90),
                                            ('Gamma', '/w/two', 5000, True, 40))]
        with mock.patch.object(gui.core, 'list_sessions', return_value=rows):
            self.app = gui.App(self.root)

    def titles(self):
        tv = self.app.tv
        return [tv.item(i, 'text') for g in tv.get_children() for i in (tv.get_children(g) or (g,))]

    def test_list_sorts_searches_and_hides_archived(self):
        a = self.app
        self.assertEqual(self.titles(), ['beta', 'Alpha'])
        a._sort('#0')
        self.assertEqual(self.titles(), ['Alpha', 'beta'])
        a._select_all()
        a.search_var.set('TWO')
        self.assertEqual(self.titles(), ['beta'])
        self.assertEqual([a.rows[int(i)]['title'] for i in self.gui._picked(a.tv)], ['beta'], 'hidden = not selected')
        a.archived_var.set(True)
        a._show_rows()
        self.assertEqual(self.titles(), ['beta', 'Gamma (archived)'])

    def test_sessions_of_a_project_are_grouped(self):
        a, tv = self.app, self.app.tv
        a.rows[1]['cwd'] = '/w/two/.claude/worktrees/quick-fox'
        a.archived_var.set(True)
        a._show_rows()
        group, alone = tv.get_children()
        self.assertEqual((tv.item(group, 'text'), tv.item(alone, 'text')), ('two  (2)', 'Alpha'))
        tv.selection_set(group)
        self.assertEqual(self.gui._picked(tv), ['1', '2'])
        a._update_count()
        self.assertIn('2 selected', a.count_var.get())
        a.search_var.set('beta')             # one left: no group, and only that one stays selected
        self.assertEqual((tv.get_children(), self.gui._picked(tv)), (('1',), ['1']))
        a.search_var.set('')
        self.assertEqual(self.gui._picked(tv), ['1'], 'the other one does not come back selected')
        a._select_all()
        self.assertEqual(sorted(self.gui._picked(tv)), ['0', '1', '2'])

    def test_switching_language_covers_every_label_and_comes_back(self):
        a = self.app
        before = {w: str(w.cget('text')) for w in a._english}
        self.assertGreater(len(before), 50)
        self.assertEqual([t for t in a._english.values() if t.strip() and t not in i18n.FR], [])
        a.lang_var.set('fr')
        a._switch_language()
        self.assertEqual(a.btn_export_all['text'], 'Tout exporter')
        self.assertEqual(a.btn_import['text'], 'Importer')
        a.lang_var.set('en')
        a._switch_language()
        self.assertEqual({w: str(w.cget('text')) for w in before}, before)

    def test_both_themes_and_every_page(self):
        a = self.app
        for choice in ('dark', 'light'):
            a.theme_var.set(choice)
            a._pick_theme()
            for name, page in a.pages.items():
                a.show(name)
                self.root.update_idletasks()
                self.assertEqual([p for p in a.pages.values() if p.winfo_manager()], [page])
        self.assertEqual(str(a.log['background']), self.gui.theme.LIGHT['field'])

    def test_choices_are_saved_only_by_the_real_program(self):
        prefs = os.path.join(self.tmp, 'prefs.json')
        with mock.patch.object(self.gui, 'PREFS', prefs):
            self.app._save_prefs(theme='dark')
            self.assertFalse(os.path.exists(prefs))
            self.app._prefs = {}
            self.app._save_prefs(theme='dark')
            self.assertEqual(self.gui._load_prefs(), {'theme': 'dark'})
            with open(prefs, 'w') as fh:
                fh.write('[broken')
            self.assertEqual(self.gui._load_prefs(), {})

    def test_an_error_shows_its_reason(self):
        with mock.patch.object(self.gui, 'messagebox') as mb:
            self.app._done(False, 'line\n[error] the disk is full: D:\n        Free some space\n', 'x', 'x')
        self.assertIn('the disk is full: D:\nFree some space', mb.showerror.call_args[0][1])
        self.assertTrue(self.app.log_box.winfo_manager(), 'and opens the log')

    def test_plain_zips_ask_for_no_password_and_protected_ones_until_it_fits(self):
        a, z = self.app, self.export(self.session())
        with mock.patch.object(self.gui.simpledialog, 'askstring', side_effect=AssertionError('asked')):
            self.assertEqual(a._unlock([z]), (True, None))
        try:
            import pyzipper  # noqa: F401
        except ImportError:
            return
        self.gui.core.job.password = 'right'
        z = self.export(self.session('s2'), 'b.zip')
        self.gui.core.job.password = None
        with mock.patch.object(self.gui.simpledialog, 'askstring', side_effect=['wrong', 'right']):
            self.assertEqual(a._unlock([z]), (True, 'right'))
        with mock.patch.object(self.gui.simpledialog, 'askstring', return_value=None):
            self.assertEqual(a._unlock([z]), (False, None))

    def test_import_goes_to_the_folders_set_by_hand(self):
        z = self.export(self.session())
        self.app.home_var.set(self.dest)
        self.app.store_var.set(self.store)
        ok, text = self.app._import_many([z], '/new/q')     # this session has no app record: used to crash
        self.assertTrue(ok, text)
        self.assertEqual(len([f for f in self.tree(self.dest) if f.endswith('.jsonl')]), 1)

    @unittest.skipIf(sys.platform == 'darwin', 'mainloop never returns on the macOS runners')
    def test_cancel_and_password_reach_the_core(self):
        a, seen = self.app, []

        def work():
            seen.append(self.gui.core.job.password)
            a.after(0, a._cancel)
            self.gui.core.job.cancel.wait(10)
            return self.gui._run(lambda _: self.gui.core.job.check(), {})
        a.protect_var.set(True)
        a._new_password = lambda: 'pw'
        with mock.patch.object(self.gui, 'messagebox') as mb:
            mb.showinfo.side_effect = lambda *x: self.root.quit()
            a.after(10, lambda: a._busy_run(work, 'Exported', 'x', protect=True))
            a.after(15000, self.root.quit)
            self.root.mainloop()
        self.assertEqual(seen, ['pw'])
        self.assertEqual(mb.showinfo.call_args[0][0], 'Cancelled')
        self.assertFalse(a._busy)
        self.assertEqual(str(a.btn_cancel['state']), 'disabled')


if __name__ == '__main__':
    unittest.main(verbosity=2)
