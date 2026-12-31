#!/usr/bin/env python3
"""
Point-and-click GUI for claude-code-export-import.

Pages:
  * Export — pick one, several, or ALL sessions (by title) and save .zip(s).
  * Cloud sessions — the ones the desktop app has shown here are listed; for the
    others, paste a link or choose in Claude Code's own list. They are pulled down
    with its teleport and saved as .zip like any other.
  * Import — choose one or more .zip files you received and click Import.
  * Migrate everything — a whole install, to another machine or OS.

If no sessions show up, you can point the app at Claude's folders manually
(Settings).

Standard library only (Tkinter), plus pyzipper if a zip password is used. Reuses the tested core in claude_session_port.py.
Run:  python gui.py     |     packaged:  double-click the app
"""
import io
import json
import os
import queue
import ntpath
import re
import shutil
import sys
import tempfile
import contextlib
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import autobackup
import backup
import batch
import claude_session_port as core
import cloud_traces
import i18n
import readable
import theme
from i18n import tr


class _Args:
    def __init__(self, **kw):
        self.__dict__.update(kw)


_EXPORT_DEFAULTS = dict(src=None, out=None, app_store=None, dry_run=False)
_IMPORT_DEFAULTS = dict(
    src=None, target_cwd=None, claude_home=None, keep_id=False, keep_paths=False,
    git_branch=None, title_suffix=None, title=None, app_store=None,
    no_app_index=False, index_all=False, bump_version=False, no_sidecar=False, with_history=False,
    dry_run=False, skip_existing=False, keep_free_id=True,
)
_EXPORT_CLOUD_DEFAULTS = dict(session=None, cwd=None, out=None, title=None, claude_bin=None,
                              claude_home=None, app_store=None, keep_teleport_tail=False,
                              interactive=False, new_console=False, dry_run=False)
_EXPORT_ALL_DEFAULTS = dict(out=None, claude_home=None, app_store=None,
                            with_config=False, dry_run=False,
                            cloud=None, cloud_file=None, cloud_folder=None, claude_bin=None)
_IMPORT_ALL_DEFAULTS = dict(
    src=None, path_map=None, claude_home=None, app_store=None, keep_id=False,
    no_app_index=False, index_all=False, faithful=False, with_history=False,
    retention_days=999999, dry_run=False,
)


# what the running job prints, on its way from the worker thread to the log box
_live = queue.Queue()


class _Tee(io.StringIO):
    def write(self, s):
        _live.put(s)
        return super().write(s)


def _run(fn, defaults, **kw):
    """Run a core handler, capturing its output and showing it live in the log.
    Returns (ok, log_text)."""
    args = _Args(**{**defaults, **kw})
    buf = _Tee()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            fn(args)
        return True, buf.getvalue()
    except SystemExit as e:  # core uses sys.exit(msg) for user-facing errors
        if e.code not in (0, None):
            buf.write(f"\n{e.code}\n")
        return False, buf.getvalue()
    except Exception as e:
        buf.write(f"\nERROR: {e}\n")
        return False, buf.getvalue()


def _picked(tv):
    """The selected rows of a list, without the project rows: one of those stands for
    all the rows under it."""
    return list(dict.fromkeys(i for s in tv.selection() for i in (tv.get_children(s) or (s,))))


def _pick_again(tv, rows):
    """Select these rows, where they are still listed, and each project fully selected."""
    rows = {i for i in rows if tv.exists(i)}
    tv.selection_set([g for g in tv.get_children() if rows.issuperset(tv.get_children(g) or (g,))] + list(rows))


def _folded(tv):
    return {g for g in tv.get_children() if tv.get_children(g) and not tv.item(g, "open")}


def _project_folder(cwd):
    """The project a session's folder belongs to: a worktree made by Claude is its project's."""
    return re.split(r"[\\/]\.claude[\\/]worktrees[\\/]", cwd or "")[0]


def _when(ms):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ms / 1000)) if ms else ""


def _fill(tv, items, values, folder_of=lambda r: _project_folder(r["cwd"])):
    """Fill a list with [(iid, text, row)]. Two rows or more of a project go under a row
    of its own, placed where the first of them would be. values(rows) gives the columns,
    for one row or for a project."""
    selected, folded, groups = _picked(tv), _folded(tv), {}
    tv.delete(*tv.get_children())
    for item in items:
        groups.setdefault(os.path.normcase(folder_of(item[2])) or item[0], []).append(item)
    for key, members in groups.items():
        parent = ""
        if len(members) > 1:
            parent, folder = f"project:{key}", folder_of(members[0][2])
            tv.insert("", "end", iid=parent, open=parent not in folded, tags=("project",),
                      text=f"{ntpath.basename(folder) or folder}  ({len(members)})",
                      values=values([r for _, _, r in members]))
        for iid, text, r in members:
            tv.insert(parent, "end", iid=iid, text=text, values=values([r]))
    _pick_again(tv, selected)


def _fit(tv):
    """Share the width of a list between its stretching columns, whatever it was when
    the window was resized; Tk leaves the last columns outside otherwise."""
    def fit(e):
        cols = ["#0"] + list(tv["columns"])
        free = [c for c in cols if tv.column(c, "stretch")]
        left = e.width - sum(tv.column(c, "width") for c in cols if c not in free)
        had = sum(tv.column(c, "width") for c in free)
        for c in free:
            tv.column(c, width=max(tv.column(c, "minwidth"), left * tv.column(c, "width") // had))
    tv.bind("<Configure>", fit)


def _place(rows):
    """The folder column: a session's own folder, or the project's."""
    return _short((rows[0]["cwd"] or "") if len(rows) == 1 else _project_folder(rows[0]["cwd"]), 42)


def _safe_name(title, fallback):
    s = "".join(c if c.isalnum() or c in "-_ " else "_" for c in (title or "")).strip()
    return (s[:48] or fallback)


def _size(n):
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


def _short(path, limit):
    """A path cut on the left: its end is the part that tells folders apart."""
    home = os.path.expanduser("~")
    if path.lower().startswith(home.lower() + os.sep):
        path = "~" + path[len(home):]
    return path if len(path) <= limit else "…" + path[1 - limit:]


def _load_prefs():
    try:
        with open(PREFS, encoding="utf-8") as fh:
            p = json.load(fh)
        return p if isinstance(p, dict) else {}
    except (OSError, ValueError):
        return {}


# language and theme, when chosen by hand
PREFS = os.path.join(os.path.expanduser("~"), ".claude-code-export-import.json")


class App(ttk.Frame):
    def __init__(self, master, prefs=None):
        super().__init__(master)
        self.pack(fill="both", expand=True)
        self.rows = []          # list_sessions() result, indexed by Treeview iid
        self.bundles = {}        # {path: bundle_info()} of the .zip files to import
        self.backup_rows = []    # backup.sessions() result
        self._backup_look = 0    # tells the latest look at the backup folder from older ones
        self._found = None       # (what was searched, ids) of the last search in the conversations
        self._copies = {}        # backup.contained() result
        self._reading = None     # temporary folder of the pages opened to read
        self._more_lists = []    # [(Treeview, {column: heading})] made by _list
        self.dirs = dict((prefs or {}).get("dirs") or {})    # last folder used, by kind of dialog
        self.map_entries = []    # [(source_path, Entry)] of the path map editor
        self._busy, self._then = False, None
        self.cloud_rows = None   # find_cloud_sessions() result, once looked for
        # [project, name] found by _find_names, by id; "" for a Remote Control session
        self.cloud_names = dict((prefs or {}).get("cloud_names") or {})
        self.cloud_page = dict((prefs or {}).get("cloud_page") or {})    # read_saved_page() results and titles seen
        self._english = {}       # widget -> its text as written in this file
        self._prefs = prefs      # None: do not save (tests, embedding)
        self.px = theme.scale(master)
        self.theme_var = tk.StringVar(value=(prefs or {}).get("theme", "auto"))
        self.lang_var = tk.StringVar(value=i18n.lang)
        self.protect_var = tk.BooleanVar(value=False)

        # the status bar goes in from the bottom and the menu from the left, so a
        # small window shortens the page and never hides Cancel
        self._build_bottom()
        self._build_side()
        self.content = ttk.Frame(self, padding=self._p(28, 22, 28, 10))
        self.content.pack(side="left", fill="both", expand=True)
        self.tab_export, self.tab_cloud, self.tab_import, self.tab_backup, self.tab_migrate, self.tab_settings = (
            ttk.Frame(self.content) for _ in range(6))
        self.pages = {"export": self.tab_export, "cloud": self.tab_cloud, "import": self.tab_import, "backup": self.tab_backup,
                      "migrate": self.tab_migrate, "settings": self.tab_settings}
        self._build_export(self.tab_export)
        self._build_cloud(self.tab_cloud)
        self._build_import(self.tab_import)
        self._build_backup(self.tab_backup)
        self._build_migrate(self.tab_migrate)
        self._build_settings(self.tab_settings)

        self.apply_theme()
        self.translate()
        # land on "Migrate everything": moving a whole machine is the common case;
        # the single-session pages stay one click away.
        self.show("migrate")
        self._refresh_sessions()

    # ---------------------------------------------------------------- pieces
    def _p(self, *v):
        """Pixels, scaled to the display."""
        return tuple(int(x * self.px) for x in v) if len(v) > 1 else int(v[0] * self.px)

    def _head(self, t, title, about):
        ttk.Label(t, text=title, style="Title.TLabel").pack(anchor="w")
        self._note(t, about, style="Muted.TLabel", pady=self._p(4, 18))

    def _note(self, parent, text, style="Small.TLabel", pady=0, padx=0):
        """Text that wraps to the width it is given."""
        lb = ttk.Label(parent, text=text, style=style, justify="left")
        lb.pack(fill="x", pady=pady, padx=padx)
        lb.bind("<Configure>", lambda e: lb.configure(wraplength=max(200, e.width)))
        return lb

    def _field(self, parent, label, var, browse=None, note=None, readonly=False):
        """A label over its entry, with an optional Browse button and a note under it."""
        box = ttk.Frame(parent)
        box.pack(fill="x", pady=(0, self._p(14)))
        ttk.Label(box, text=label, style="Strong.TLabel").pack(anchor="w", pady=(0, self._p(4)))
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=var, state="readonly" if readonly else "normal").pack(
            side="left", fill="x", expand=True)
        if browse:
            ttk.Button(row, text="Browse…", command=browse).pack(side="left", padx=(self._p(8), 0))
        return self._note(box, note, pady=(self._p(4), 0)) if note is not None else None

    def _list(self, parent, columns, height, empty):
        """A list with its scrollbar: {column: (heading, width)}, the first being "#0"."""
        box = ttk.Frame(parent)
        box.pack(fill="both", expand=True)
        tv = ttk.Treeview(box, columns=tuple(columns)[1:], show="tree headings", height=height, selectmode="extended")
        for col, (_, width) in columns.items():
            anchor = "e" if col == "size" else "w"
            tv.heading(col, anchor=anchor)
            tv.column(col, width=self._p(width), minwidth=self._p(60), anchor=anchor, stretch=col in ("#0", "folder"))
        sb = ttk.Scrollbar(box, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        tv.empty = ttk.Label(tv, text=empty, style="Empty.TLabel")
        _fit(tv)
        self._more_lists.append((tv, {c: h for c, (h, _) in columns.items()}))
        return tv

    @staticmethod
    def _show_empty(tv):
        if tv.get_children():
            tv.empty.place_forget()
        else:
            tv.empty.place(relx=0.5, rely=0.6, anchor="center")

    def _ask(self, dialog, kind, **kw):
        """A file dialog that opens where the last one of its kind ended."""
        if os.path.isdir(self.dirs.get(kind) or ""):
            kw["initialdir"] = self.dirs[kind]
        got = getattr(filedialog, dialog)(**kw)
        if got:
            first = got if isinstance(got, str) else got[0]
            self.dirs[kind] = os.path.normpath(first if dialog == "askdirectory" else os.path.dirname(first))
            self._save_prefs(dirs=self.dirs)
        return got

    def _export_bar(self, parent, text, command):
        """The protect option and the page's main button."""
        bar = ttk.Frame(parent)
        bar.pack(side="bottom", fill="x", pady=self._p(12, 4))
        button = ttk.Button(bar, text=text, command=command, style="Accent.TButton")
        button.pack(side="right")
        ttk.Checkbutton(bar, text="Protect with a password", variable=self.protect_var).pack(
            side="right", padx=self._p(0, 16))
        return button

    def _build_side(self):
        side = ttk.Frame(self, style="Side.TFrame", padding=self._p(0, 18, 0, 12))
        side.pack(side="left", fill="y")
        ttk.Label(side, text="Claude Code sessions", style="Brand.TLabel").pack(
            anchor="w", padx=self._p(14, 24), pady=self._p(0, 14))
        self.page_var = tk.StringVar()
        for name, text in (("export", "Export sessions"), ("import", "Import sessions"),
                           ("backup", "Backup"),
                           ("migrate", "Migrate everything"), ("cloud", "Cloud sessions")):
            self._nav(side, name, text).pack(fill="x")
        self._nav(side, "settings", "Settings").pack(side="bottom", fill="x")

    def _nav(self, side, name, text):
        return ttk.Radiobutton(side, text=text, value=name, variable=self.page_var, style="Nav.TRadiobutton",
                               command=lambda: self.show(name))

    def show(self, name):
        self.page_var.set(name)
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        if name == "cloud":
            self._detect_cloud()
        elif name == "backup":
            self._load_backup()

    def _build_bottom(self):
        box = ttk.Frame(self, style="Side.TFrame")
        box.pack(side="bottom", fill="x")
        row = ttk.Frame(box, style="Side.TFrame", padding=self._p(14, 8))
        row.pack(fill="x")
        self.btn_log = ttk.Button(row, text="Show log", command=self._toggle_log)
        self.btn_log.pack(side="left")
        self.btn_cancel = ttk.Button(row, text="Cancel", command=self._cancel, state="disabled")
        self.btn_cancel.pack(side="right")
        self.progress_var = tk.StringVar()
        ttk.Label(row, textvariable=self.progress_var, width=20, anchor="e", style="Brand.TLabel").pack(
            side="right", padx=self._p(10))
        self.progress = ttk.Progressbar(row, maximum=1000)
        self.progress.pack(side="left", fill="x", expand=True, padx=self._p(14, 0))
        self.log_box = ttk.Frame(box, style="Side.TFrame", padding=self._p(14, 0, 14, 12))
        self.log = tk.Text(self.log_box, height=9, wrap="word", state="disabled")
        sb = ttk.Scrollbar(self.log_box, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

    def _toggle_log(self, show=None):
        shown = bool(self.log_box.winfo_manager())
        show = not shown if show is None else show
        if show and not shown:
            self.log_box.pack(fill="x")
        elif shown and not show:
            self.log_box.pack_forget()
        self._english[self.btn_log] = "Hide log" if show else "Show log"
        self.btn_log.configure(text=tr(self._english[self.btn_log]))

    # ----------------------------------------------------------------- theme
    def apply_theme(self):
        choice, root = self.theme_var.get(), self.winfo_toplevel()
        dark = theme.system_is_dark() if choice == "auto" else choice == "dark"
        colors = theme.apply(root, dark)
        theme.paint(self, colors, root._fonts)
        for tv in [self.tv, self.cloud_tv] + [tv for tv, _ in self._more_lists]:
            tv.tag_configure("project", font=root._fonts["strong"])
        theme.dark_title_bar(root, dark)

    def _pick_theme(self):
        self.apply_theme()
        self._save_prefs(theme=self.theme_var.get())

    def _save_prefs(self, **kw):
        if self._prefs is None:
            return
        self._prefs.update(kw)
        try:
            with open(PREFS, "w", encoding="utf-8") as fh:
                json.dump(self._prefs, fh)
        except OSError as e:
            self._append_log(f"[warn] {PREFS}: {e}\n")

    # -------------------------------------------------------------- language
    def translate(self):
        """Put every fixed label in the current language."""
        def walk(w):
            for c in w.winfo_children():
                walk(c)
                options = c.keys()
                if "text" not in options or ("textvariable" in options and str(c.cget("textvariable"))):
                    continue
                text = str(c.cget("text"))
                if text:
                    c.configure(text=tr(self._english.setdefault(c, text)))
        walk(self)
        self.hint_home.configure(text=tr("Default: {path}").format(path=core.default_claude_home()))
        self.hint_store.configure(text=tr("Default: {path}").format(path=core.store_hint()))
        self._show_headings()
        self.winfo_toplevel().title(tr("Claude Code — Export / Import sessions"))

    def _switch_language(self):
        i18n.lang = self.lang_var.get()
        self.translate()
        self._show_rows()
        self._show_cloud_rows()
        self._show_backup(self.backup_rows)
        self._show_bundles()
        self._save_prefs(lang=i18n.lang)

    # -------------------------------------------------------------- settings
    def _build_settings(self, t):
        self._head(t, "Settings", "How the window looks, and where Claude keeps its data.")
        for label, var, command, choices in (
                ("Theme", self.theme_var, self._pick_theme,
                 (("Same as the system", "auto"), ("Light", "light"), ("Dark", "dark"))),
                ("Language", self.lang_var, self._switch_language, (("Français", "fr"), ("English", "en")))):
            ttk.Label(t, text=label, style="Strong.TLabel").pack(anchor="w", pady=(0, self._p(4)))
            row = ttk.Frame(t)
            row.pack(anchor="w", pady=(0, self._p(16)))
            for text, value in choices:
                ttk.Radiobutton(row, text=text, value=value, variable=var, command=command).pack(
                    side="left", padx=(0, self._p(20)))

        ttk.Label(t, text="Claude's folders", style="Strong.TLabel").pack(anchor="w", pady=self._p(8, 2))
        self._note(t, "Leave them empty unless sessions are missing: they are found automatically. "
                      "They apply to exports and imports.", pady=(0, self._p(12)))
        self.home_var = tk.StringVar()
        self.store_var = tk.StringVar()
        self.hint_home = self._field(t, "Claude home (your .claude folder):", self.home_var,
                                     self._browse_home, note="")
        self.hint_store = self._field(t, "Claude app store (claude-code-sessions):", self.store_var,
                                      self._browse_store, note="")
        ttk.Button(t, text="Refresh the list", command=self._refresh_sessions).pack(anchor="w")

    # ----------------------------------------------------------------- export
    def _build_export(self, t):
        self._head(t, "Export sessions", "Choose the sessions to move or share. Each one becomes its own .zip.")
        self.btn_export = self._export_bar(t, "Export selected…", self._do_export)
        self.btn_page = ttk.Button(self.btn_export.master, text="Save as a web page…", command=self._do_page)
        self.btn_page.pack(side="left")

        find = ttk.Frame(t)
        find.pack(fill="x", pady=(0, self._p(10)))
        ttk.Label(find, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._show_rows())
        self.search = ttk.Entry(find, textvariable=self.search_var)
        self.search.pack(side="left", fill="x", expand=True, padx=self._p(8, 16))
        self.archived_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(find, text="Show archived", variable=self.archived_var,
                        command=self._show_rows).pack(side="left")

        bar = ttk.Frame(t)
        bar.pack(side="bottom", fill="x", pady=(self._p(10), 0))
        ttk.Button(bar, text="Select all", command=self._select_all).pack(side="left")
        ttk.Button(bar, text="Clear", command=lambda: self.tv.selection_remove(self.tv.selection())).pack(
            side="left", padx=self._p(8))
        ttk.Button(bar, text="Refresh", command=self._refresh_sessions).pack(side="left")
        self.count_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.count_var, style="Muted.TLabel").pack(side="right")

        self.columns = {"#0": "Session", "folder": "Project folder", "last": "Last used", "size": "Size"}
        self.sort_by, self.sort_desc = "last", True
        box = ttk.Frame(t)
        box.pack(fill="both", expand=True)
        tv = self.tv = ttk.Treeview(box, columns=tuple(self.columns)[1:], show="tree headings", height=8,
                                    selectmode="extended")
        for col, width, anchor in (("#0", 270, "w"), ("folder", 260, "w"),
                                   ("last", 130, "w"), ("size", 80, "e")):
            tv.heading(col, command=lambda c=col: self._sort(c), anchor=anchor)
            tv.column(col, width=self._p(width), minwidth=self._p(60), anchor=anchor,
                      stretch=col in ("#0", "folder"))
        sb = ttk.Scrollbar(box, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        tv.bind("<Double-1>", lambda e: tv.identify_row(e.y)
                and not tv.get_children(tv.identify_row(e.y)) and self._do_export())
        tv.bind("<<TreeviewSelect>>", lambda e: self._update_count())
        _fit(tv)
        for key in ("<Control-a>", "<Command-a>") if sys.platform == "darwin" else ("<Control-a>",):
            tv.bind(key, lambda e: self._select_all() or "break")
        self.empty = ttk.Label(tv, text="No session matches.", style="Empty.TLabel")


    def _home_or_none(self):
        return self.home_var.get().strip() or None

    def _store_or_none(self):
        return self.store_var.get().strip() or None

    def _browse_home(self):
        p = filedialog.askdirectory(title=tr("Select your .claude folder"))
        if p:
            self.home_var.set(os.path.normpath(p))

    def _browse_store(self):
        p = filedialog.askdirectory(title=tr("Select the claude-code-sessions folder"))
        if p:
            self.store_var.set(os.path.normpath(p))

    def _select_all(self):
        self.tv.selection_set(self.tv.get_children())
        self._update_count()

    def _update_count(self):
        sel = _picked(self.tv)
        if sel:
            size = sum(self.rows[int(i)]["size"] for i in sel)
            self.count_var.set(tr("{n} selected ({size})").format(n=len(sel), size=_size(size)))
        else:
            self.count_var.set(tr("{n} session(s)").format(
                n=sum(len(self.tv.get_children(i)) or 1 for i in self.tv.get_children())))

    def _refresh_sessions(self):
        home = self._home_or_none()
        store = self._store_or_none()
        try:
            self.rows = core.list_sessions(home, store, include_archived=True)
        except Exception as e:
            self.rows = []
            self._append_log(tr("Could not list sessions: {e}\n").format(e=e))
        self.tv.selection_set(())    # the ids below are positions in the old list
        self._show_rows()
        if not self.rows:
            self._append_log(tr("No sessions found. If Claude is installed somewhere unusual, "
                                "point to its folders in Settings and refresh the list.\n"))

    def _sort(self, col):
        # dates and sizes start from the largest, names from A
        self.sort_desc = not self.sort_desc if col == self.sort_by else col in ("last", "size")
        self.sort_by = col
        self._show_headings()
        self._show_rows()

    def _show_headings(self):
        for col, text in self.cloud_columns.items():
            self.cloud_tv.heading(col, text=tr(text))
        for tv, columns in self._more_lists:
            for col, text in columns.items():
                arrow = "" if tv is not self.backup_tv or col != self.backup_sort[0] else \
                    " ↓" if self.backup_sort[1] else " ↑"
                tv.heading(col, text=tr(text) + arrow)
        for col, text in self.columns.items():
            arrow = (" ↓" if self.sort_desc else " ↑") if col == self.sort_by else ""
            self.tv.heading(col, text=tr(text) + arrow)

    def _show_rows(self):
        """Fill the list from self.rows, searched and sorted. A row that is filtered
        out is also unselected: nothing hidden gets exported. Two sessions or more of
        a project go under a row of its own, placed where the first of them would be."""
        words = self.search_var.get().lower().split()
        key = {"#0": lambda r: r["title"].lower(), "folder": lambda r: (r["cwd"] or "").lower(),
               "last": lambda r: r["last"], "size": lambda r: r["size"]}[self.sort_by]
        items = []
        for i in sorted(range(len(self.rows)), key=lambda i: key(self.rows[i]), reverse=self.sort_desc):
            r = self.rows[i]
            if r["archived"] and not self.archived_var.get():
                continue
            if not all(w in f"{r['title']} {r['cwd'] or ''}".lower() for w in words):
                continue
            items.append((str(i), (tr("(untitled)") if r["title"] == "(untitled)" else r["title"]) + (tr(" (archived)") if r["archived"] else ""), r))
        _fill(self.tv, items, lambda rows: (_place(rows), _when(max(r["last"] or 0 for r in rows)),
                                            _size(sum(r["size"] for r in rows))))
        self._english[self.empty] = "No session matches." if self.rows else \
            "No session found. Settings lets you point to Claude's folders."
        self.empty.configure(text=tr(self._english[self.empty]))
        if self.tv.get_children():
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        self._update_count()

    def _destination_ok(self, folder, jsonls):
        """Refuse Claude's own folders; ask before an export that may not fit."""
        inside = core.claude_folder_holding(folder, self._home_or_none(), self._store_or_none())
        if inside:
            messagebox.showwarning(tr("Choose another folder"),
                                   tr("This folder belongs to Claude's own data:\n{path}\n\n"
                                      "Save the export somewhere else.").format(path=inside))
            return False
        need, free = sum(core.session_size(p) for p in jsonls if os.path.isfile(p)), core.free_space(folder)
        if free is None or need <= free:
            return True
        return messagebox.askyesno(
            tr("It may not fit"),
            tr("The sessions take {need} before compression, and this drive has {free} free.\n\n"
               "A folder on another drive is safer. Continue anyway?").format(need=_size(need), free=_size(free)))

    def _do_export(self):
        if self._busy:
            return
        sel = _picked(self.tv)
        if not sel:
            messagebox.showinfo(tr("Pick a session"), tr("Select one or more sessions first (or Select all)."))
            return
        rows = [self.rows[int(i)] for i in sel]
        store = self._store_or_none()
        if len(rows) == 1:
            r = rows[0]
            out = self._ask(
                "asksaveasfilename", "save", title=tr("Save session bundle"), defaultextension=".zip",
                initialfile=f"claude-session-{_safe_name(r['title'], r['cli_id'][:8])}.zip",
                filetypes=[(tr("Zip bundle"), "*.zip")])
            if not out or not self._destination_ok(os.path.dirname(out), [r["jsonl"]]):
                return
            self._busy_run(
                lambda: _run(core.do_export, _EXPORT_DEFAULTS, src=r["jsonl"], out=out, app_store=store),
                "Exported", tr("Saved:\n{path}\n\nUse the Import tab on the other machine.").format(path=out),
                size=r["size"], protect=True)
        else:
            d = self._ask("askdirectory", "save", title=tr("Folder to save the .zip files"))
            if not d or not self._destination_ok(d, [r["jsonl"] for r in rows]):
                return
            self._busy_run(
                lambda: self._export_many(rows, d, store),
                "Exported", tr("{n} session(s) are now in:\n{path}").format(n=len(rows), path=d),
                size=sum(r["size"] for r in rows), protect=True)

    def _do_page(self):
        self._save_pages([(r["jsonl"], r["title"], r["cli_id"], r["last"], ntpath.basename(_project_folder(r["cwd"])))
                          for r in (self.rows[int(i)] for i in _picked(self.tv))])

    def _do_backup_page(self):
        """From this computer when the session is there: it is the latest version."""
        self._save_pages([self._page_row(r) for r in self._picked_backup()])

    @staticmethod
    def _page_row(r):
        return (r["jsonl"] or r["zip"], r["title"], r["id"], r["last"],
                tr("Cloud sessions") if r.get("cloud") else ntpath.basename(_project_folder(r["cwd"])))

    def _read(self):
        """Open one conversation in the browser, from a temporary page."""
        rows = [self._page_row(r) for r in self._picked_backup()]
        if self._busy:
            return
        if len(rows) != 1:
            messagebox.showinfo(tr("Pick a session"), tr("Select a session in the list first."))
            return
        if not self._reading:
            self._reading = tempfile.mkdtemp(prefix="cse-read-")
        path = os.path.join(self._reading, rows[0][2] + ".html")
        self._write_pages([(rows[0], path)], lambda: webbrowser.open("file:///" + path.replace(os.sep, "/")) and "")

    def _save_pages(self, rows):
        """Conversations [(transcript or .zip, title, id, last used, project)] as web pages,
        to read without Claude. Several go to a folder, with a page that lists them."""
        if self._busy:
            return
        if not rows:
            messagebox.showinfo(tr("Pick a session"), tr("Select one or more sessions first (or Select all)."))
            return
        if len(rows) == 1:
            out = self._ask("asksaveasfilename", "save", title=tr("Save as a web page"), defaultextension=".html",
                            initialfile=_safe_name(rows[0][1], rows[0][2][:8]) + ".html",
                            filetypes=[(tr("Web page"), "*.html")])
            folder, todo = os.path.dirname(out or ""), [(rows[0], out)]
        else:
            folder, todo, used = self._ask("askdirectory", "save", title=tr("Folder to save the web pages")), [], set()
            for r in rows if folder else ():
                base = _safe_name(r[1], r[2][:8])
                name, n = base, 2
                while name.lower() in used or os.path.exists(os.path.join(folder, name + ".html")) and \
                        (readable.about(os.path.join(folder, name + ".html")) or {}).get("session") != r[2]:
                    name, n = f"{base}-{n}", n + 1
                used.add(name.lower())
                todo.append((r, os.path.join(folder, name + ".html")))
        if not folder or not self._destination_ok(folder, []):
            return
        index = []
        self._write_pages(todo, lambda: tr("The conversation can now be read in any browser:\n{path}").format(
            path=index[0] if index else todo[0][1]), index if len(todo) > 1 else None)

    def _write_pages(self, todo, told, index=None):
        """todo: [(row of _save_pages, path)]. index: gets the path of the list of pages."""
        rows = [r for r, _ in todo]
        go, password = self._unlock([r[0] for r in rows if r[0].lower().endswith(".zip")])
        if not go:
            return

        def write(_args):
            for (src, title, sid, last, project), path in todo:
                print(f"{title or sid}  ->  {path}")
                readable.write_page(src, path, title, tr("You"), i18n.lang, last,
                                    tr("Summary of the earlier conversation"), sid, project)
            if index is not None:
                index.append(readable.write_index(os.path.dirname(path), tr("Claude Code conversations"), i18n.lang))
        self._busy_run(lambda: _run(write, {}), "Saved", told,
                       size=sum(core.bundle_size(r[0]) if r[0].lower().endswith(".zip") else os.path.getsize(r[0])
                                for r in rows), password=password)

    def _export_many(self, rows, folder, store):
        def export_each(_args):
            done, failed = 0, []
            for i, r in enumerate(rows, 1):
                print(f"[{i}/{len(rows)}] {r['title']}")
                base = f"claude-session-{_safe_name(r['title'], r['cli_id'][:8])}"
                out = os.path.join(folder, base + ".zip")
                n = 2
                # two sessions can share a title, in this batch or an earlier one
                while os.path.exists(out) and not core.bundle_is_current(out, r["jsonl"], store):
                    out = os.path.join(folder, f"{base}-{n}.zip"); n += 1
                if os.path.exists(out):
                    print("[skip] already exported and unchanged")
                    core.job.advance(r["size"])
                    done += 1
                    continue
                try:
                    core.do_export(_Args(**{**_EXPORT_DEFAULTS, "src": r["jsonl"], "out": out,
                                            "app_store": store}))
                    done += 1
                except core.Abort as e:   # the rest would fail the same way
                    sys.exit(f"{e}\n        {done} of {len(rows)} sessions were saved; "
                             "export the same selection to the same folder to continue.")
                except (Exception, SystemExit) as e:
                    print(f"[error] {r['title']}: {e}")
                    failed.append(r["title"])
            if failed:
                sys.exit(f"[error] {len(failed)} of {len(rows)} sessions were not saved: " + ", ".join(failed))
        return _run(export_each, {})

    # ------------------------------------------------------------------ cloud
    def _build_cloud(self, t):
        self._head(t, "Cloud sessions",
                   "Export sessions that ran in the cloud (claude.ai/code, or Cloud in the app). "
                   "Claude Code pulls them down, so it has to be signed in: claude auth login.")
        self.btn_cloud = self._export_bar(t, "Export cloud session…", self._do_export_cloud)
        self.cloud_id_var, self.cloud_dir_var = tk.StringVar(), tk.StringVar(value=(self._prefs or {}).get("cloud_dir", ""))

        low = ttk.Frame(t)
        low.pack(side="bottom", fill="x", pady=(self._p(14), 0))
        self._field(low, "Or paste a link, or open a saved claude.ai/code page:", self.cloud_id_var,
                    self._pick_cloud_page)
        self.cloud_id_var.trace_add("write", lambda *_: self.cloud_id_var.get().strip()
                                    and self.cloud_tv.selection_set(()))
        self._field(low, "Project folder for them:", self.cloud_dir_var, self._pick_cloud_dir,
                    note="Where the sessions will belong, e.g. your clone of their repository. Nothing in it "
                         "is changed.")

        bar = ttk.Frame(t)
        bar.pack(side="bottom", fill="x", pady=(self._p(10), 0))
        ttk.Button(bar, text="Find the names", command=self._find_names).pack(side="left")
        ttk.Button(bar, text="View in the browser", command=self._open_cloud).pack(side="left", padx=self._p(8))
        self.btn_pick = ttk.Button(bar, text="Choose in Claude Code…", command=self._do_pick_cloud)
        if sys.platform == "win32":      # elsewhere: export-cloud --interactive, in a terminal
            self.btn_pick.pack(side="left")
        self.cloud_count_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.cloud_count_var, style="Muted.TLabel").pack(side="right")

        self._note(t, "Seen in the Claude app on this computer. For the others: open claude.ai/code in your browser, "
                      "scroll the list to its end, save the page (Ctrl+S) and open that file below.", pady=(0, self._p(8)))
        self.cloud_columns = {"#0": "Session", "repo": "Repository", "last": "Last opened"}
        box = ttk.Frame(t)
        box.pack(fill="both", expand=True)
        tv = self.cloud_tv = ttk.Treeview(box, columns=tuple(self.cloud_columns)[1:], show="tree headings", height=3,
                                          selectmode="extended")
        for col, width in (("#0", 380), ("repo", 220), ("last", 130)):
            tv.heading(col, anchor="w")
            tv.column(col, width=self._p(width), minwidth=self._p(60), anchor="w", stretch=col != "last")
        sb = ttk.Scrollbar(box, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        tv.bind("<<TreeviewSelect>>", lambda e: self._cloud_selected())
        _fit(tv)
        tv.bind("<Double-1>", lambda e: tv.identify_row(e.y)
                and not tv.get_children(tv.identify_row(e.y)) and self._open_cloud())
        self.cloud_empty = ttk.Label(tv, text="No cloud session seen on this computer.", style="Empty.TLabel")

    def _detect_cloud(self):
        try:
            self.cloud_rows = cloud_traces.find_cloud_sessions(self._store_or_none(), self.cloud_page)
        except Exception as e:       # an undocumented format: never let it stop the window
            self.cloud_rows = []
            self._append_log(tr("Could not look for cloud sessions: {e}\n").format(e=e))
        # the desktop app clears its cache now and then: remember what it showed
        new = {r["id"]: r["title"] for r in self.cloud_rows if r["title"] and r["id"] not in self.cloud_page}
        if new:
            self.cloud_page.update(new)
            self._save_prefs(cloud_page=self.cloud_page)
        self._show_cloud_rows()

    def _pick_cloud_page(self):
        paths = self._ask(
            "askopenfilenames", "page", title=tr("Saved claude.ai/code page"),
            filetypes=[(tr("Web page"), "*.html *.htm *.mhtml *.mht"), (tr("All files"), "*.*")])
        if paths:
            self._add_cloud_pages(paths)

    def _add_cloud_pages(self, paths):
        page = {}
        for path in paths:
            try:
                page.update(cloud_traces.read_saved_page(path))
            except (OSError, ValueError) as e:
                self._append_log(f"[error] {path}: {e}\n")
        if not page:
            messagebox.showwarning(tr("Saved claude.ai/code page"), tr(
                "No session found in it. Save the page once the list of sessions is showing."))
            return
        before = {r["id"] for r in self.cloud_rows or []}
        self.cloud_page.update(page)
        self._save_prefs(cloud_page=self.cloud_page)
        self._detect_cloud()
        new = sum(r["id"] not in before for r in self.cloud_rows)
        messagebox.showinfo(tr("Saved claude.ai/code page"), tr(
            "{n} session(s) read, {new} new in the list. Those running on a computer (Remote Control) "
            "are left out.").format(n=len(page), new=new))

    def _cloud_name(self, r):
        return r["title"] or " – ".join(filter(None, self.cloud_names.get(r["id"]) or [])) or None

    def _cloud_title(self, r):
        # the last characters of the id tell the untitled ones apart
        untitled = tr("(Remote Control: not in the cloud)") if self.cloud_names.get(r["id"]) == "" else tr("(untitled)")
        name = self._cloud_name(r)
        if name and self.cloud_names.get(r["id"]) == "":
            name += tr("  (Remote Control: not in the cloud)")
        return name or untitled + "  …" + r["id"][-5:]

    def _find_names(self):
        """The app does not keep every title. Download the untitled sessions, name them
        after their first request, and remember that."""
        if self._busy:
            return
        self._detect_cloud()
        ids = [r["id"] for r in self.cloud_rows if not r["title"] and r["id"] not in self.cloud_names]
        if not ids:
            messagebox.showinfo(tr("Find the names"), tr("There is no other name to look for."))
            return
        if messagebox.askokcancel(tr("Find the names"), tr(
                "The app did not keep the title of {n} session(s). Claude Code will download each of them (a few "
                "seconds each), and they will be named after their first request.").format(n=len(ids))):
            home, store = self._home_or_none(), self._store_or_none()
            self._busy_run(lambda: self._name_sessions(ids, home, store), "Find the names",
                           tr("The names are in the list."))

    def _name_sessions(self, ids, home, store):
        def look(sid, cli):
            if core.job.cancel.is_set():
                return sid, None, ""
            try:
                return sid, core.export_cloud(sid, home or os.path.expanduser("~"), None, cli, claude_home=home,
                                              app_store=store, name_only=True), ""
            except (Exception, SystemExit) as e:
                return sid, "" if "Remote Control session" in str(e) else None, str(e)

        def name_each(_args):
            cli, failed = core.cloud_cli(None, store), 0
            core.job.start(len(ids), items=True)
            with ThreadPoolExecutor(3) as pool:
                for sid, name, why in pool.map(lambda s: look(s, cli), ids):
                    core.job.done += 1
                    if name is None:
                        failed += 1
                        print(why)
                    else:
                        self.after(0, self._named, sid, name)
            core.job.check()
            if failed:
                sys.exit(f"[error] no name found for {failed} of {len(ids)} sessions.")
        return _run(name_each, {})

    def _named(self, sid, name):
        self.cloud_names[sid] = name
        self._save_prefs(cloud_names=self.cloud_names)
        self._show_cloud_rows()

    def _cloud_project(self, r):
        """The project a session belongs to: the one that started it, else its repository."""
        known = self.cloud_names.get(r["id"])
        return known and known[0] or (r["repo"] or "").split("/")[-1] or None

    def _show_cloud_rows(self):
        """Latest first; the sessions of a project go under a row of its own as soon as
        there are two. A project and a repository of the same name are one."""
        tv = self.cloud_tv
        selected, folded = _picked(tv), _folded(tv)
        tv.delete(*tv.get_children())
        groups = {}
        for r in self.cloud_rows or []:
            groups.setdefault((self._cloud_project(r) or r["id"]).lower(), []).append(r)
        for key, rows in groups.items():          # in the order of their latest session
            parent = ""
            if len(rows) > 1:
                parent = "project:" + key
                tv.insert("", "end", iid=parent, open=parent not in folded, tags=("project",), values=(
                    "", _when(rows[0]["last"])), text=f"{self._cloud_project(rows[0])}  ({len(rows)})")
            for r in rows:
                known = self.cloud_names.get(r["id"])
                name = self._cloud_title(r)
                if parent and known and not r["title"]:      # its project is written above
                    name = known[1] or tr("(untitled)") + "  …" + r["id"][-5:]
                tv.insert(parent, "end", iid=r["id"], text=name, values=(r["repo"] or "", _when(r["last"])))
        _pick_again(tv, selected)
        if self.cloud_rows:
            self.cloud_empty.place_forget()
        else:
            self.cloud_empty.place(relx=0.5, rely=0.6, anchor="center")
        self._cloud_selected()

    def _cloud_selected(self):
        n = len(_picked(self.cloud_tv))
        if n and self.cloud_id_var.get():
            self.cloud_id_var.set("")
        self.cloud_count_var.set(tr("{n} selected").format(n=n) if n else
                                 tr("{n} session(s)").format(n=len(self.cloud_rows or [])))

    def _open_cloud(self):
        sel = _picked(self.cloud_tv)
        if not sel:
            messagebox.showinfo(tr("Pick a session"), tr("Select a session in the list first."))
            return
        webbrowser.open("https://claude.ai/code/" + sel[0])

    def _add_detected(self):
        if self.cloud_rows is None:
            self._detect_cloud()
        have = self.mig_cloud_text.get("1.0", "end")
        lines = [f"# {' '.join(self._cloud_title(r).split())}\nhttps://claude.ai/code/{r['id']}\n"
                 for r in self.cloud_rows if r["id"] not in have and self.cloud_names.get(r["id"]) != ""]
        if lines and have.strip() and not have.endswith("\n\n"):
            self.mig_cloud_text.insert("end", "\n")
        self.mig_cloud_text.insert("end", "".join(lines))

    def _pick_cloud_dir(self):
        p = self._ask("askdirectory", "project", title=tr("Project folder for the cloud session"))
        if p:
            self.cloud_dir_var.set(os.path.normpath(p))

    def _cloud_folder(self):
        folder = self.cloud_dir_var.get().strip()
        if not folder:
            messagebox.showinfo(tr("Project folder"), tr("Choose the project folder the sessions should belong to."))
        else:
            self._save_prefs(cloud_dir=folder)
        return folder

    def _do_export_cloud(self):
        if self._busy:
            return
        ids = _picked(self.cloud_tv)
        if not ids:
            ids = [i for i in [core.parse_cloud_id(self.cloud_id_var.get())] if i]
        if not ids:
            messagebox.showinfo(tr("Pick a session"), tr("Select sessions in the list, or paste a claude.ai/code link."))
            return
        folder = self._cloud_folder()
        if not folder:
            return
        titles = {r["id"]: self._cloud_name(r) for r in self.cloud_rows or []}
        if len(ids) == 1:
            title = titles.get(ids[0])
            self._save_cloud(folder, title, session=ids[0])
            return
        d = self._ask("askdirectory", "save", title=tr("Folder to save the .zip files"))
        if not d or not self._destination_ok(d, []):
            return
        elsewhere = []

        def told():
            """Sessions that were never in the cloud are no failure, but have to be named."""
            n = len(ids) - len(elsewhere)
            parts = [tr("{n} session(s) are now in:\n{path}").format(n=n, path=d)] if n else []
            if elsewhere:
                parts.append(tr("Not in the cloud, because they ran on a computer (Remote Control):\n{names}\n\n"
                                "Export them from that computer, on the \"Export sessions\" page.").format(
                                    names="\n".join("• " + e for e in elsewhere)))
            return "\n\n".join(parts)
        self._busy_run(lambda: self._export_cloud_many([(i, titles.get(i)) for i in ids], folder, d, elsewhere),
                       "Exported", told, protect=True)

    def _save_cloud(self, folder, title, **kw):
        """Ask where to save one cloud session, then export it."""
        out = self._ask(
                "asksaveasfilename", "save", title=tr("Save the session as"), defaultextension=".zip",
            initialfile=_safe_name(title, kw.get("session") or "claude-cloud-session") + ".zip",
            filetypes=[(tr("Zip bundle"), "*.zip")])
        if not out or not self._destination_ok(os.path.dirname(out), []):
            return
        self._busy_run(
            lambda: _run(core.do_export_cloud, _EXPORT_CLOUD_DEFAULTS, cwd=folder, title=title, out=out,
                         claude_home=self._home_or_none(), app_store=self._store_or_none(), **kw),
            "Exported",
            tr("Saved {name}.\n\nImport it on the other machine like any other session.").format(
                name=os.path.basename(out)), protect=True)

    def _do_pick_cloud(self):
        """Claude Code's own list, in a terminal of its own: it signs in and shows the
        account's sessions, and this program never handles the credentials."""
        if self._busy:
            return
        folder = self._cloud_folder()
        if not folder:
            return
        problem = core.checkout_problem(folder) if os.path.isdir(folder) else "none"
        if problem:
            messagebox.showwarning(tr("Choose in Claude Code"), (
                tr("This folder is not a git repository:\n{path}\n\nChoose the folder that holds the code of the "
                   "session you want. The sessions already in the list do not need this: select them and use "
                   "\"Export cloud session…\".") if problem == "none" else
                tr("This folder has changes that are not committed:\n{path}\n\nCommit or stash them first: Claude "
                   "Code may switch branch.")).format(path=folder))
            return
        if messagebox.askokcancel(
                tr("Choose in Claude Code"),
                tr("A terminal opens with Claude Code's own list.\n\n"
                   "1. Choose the session there.\n"
                   "2. When it says \"Session resumed\", type /exit.\n\n"
                   "The project folder has to be a checkout of the session's repository, with no uncommitted "
                   "change. It may switch branch meanwhile, and is switched back afterwards.")):
            self._save_cloud(folder, None, interactive=True, new_console=True)

    def _export_cloud_many(self, sessions, folder, dest, elsewhere=None):
        """elsewhere: gets the names of the Remote Control sessions, which ran on a computer
        and have nothing in the cloud. They are remembered, and not tried again."""
        home, store = self._home_or_none(), self._store_or_none()

        def export_each(_args):
            cli, saved = core.cloud_cli(None, store), core.cloud_bundles(dest)
            core.job.start(len(sessions), items=True)
            done, failed, on_pc = 0, [], [] if elsewhere is None else elsewhere
            for i, (sid, title) in enumerate(sessions, 1):
                core.job.done = i - 1
                core.job.check()
                print(f"[{i}/{len(sessions)}] {title or sid}")
                if self.cloud_names.get(sid) == "":
                    print("[skip] Remote Control session: nothing in the cloud")
                    on_pc.append(title or sid)
                    continue
                base = f"claude-session-{_safe_name(title, sid)}"
                out, n = saved.get(sid) or os.path.join(dest, base + ".zip"), 2
                while sid not in saved and os.path.exists(out):
                    out = os.path.join(dest, f"{base}-{n}.zip"); n += 1
                try:
                    core.export_cloud(sid, folder, out, cli, title=title, claude_home=home, app_store=store)
                    done += 1
                except core.Abort as e:
                    sys.exit(f"{e}\n        {done} of {len(sessions)} sessions were saved.")
                except (Exception, SystemExit) as e:   # one that cannot come down must not stop the rest
                    if "Remote Control session" in str(e):
                        print("[skip] Remote Control session: nothing in the cloud")
                        on_pc.append(title or sid)
                        self.after(0, self._named, sid, "")
                        continue
                    print(e)
                    failed.append(title or sid)
            if on_pc:
                print("Not in the cloud, they ran on a computer (Remote Control): " + ", ".join(on_pc))
            if failed:
                sys.exit(f"[error] {done} of {len(sessions)} sessions were saved. Not these: " + ", ".join(failed))
        return _run(export_each, {})

    # ----------------------------------------------------------------- import
    def _build_import(self, t):
        self._head(t, "Import sessions", "Add sessions you exported or received as .zip files.")
        bar = ttk.Frame(t)
        bar.pack(side="bottom", fill="x", pady=self._p(12, 4))
        self.btn_import = ttk.Button(bar, text="Import", command=self._do_import, style="Accent.TButton")
        self.btn_import.pack(side="right")
        self.skip_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Skip the sessions already on this computer", variable=self.skip_var).pack(
            side="right", padx=self._p(0, 16))

        low = ttk.Frame(t)
        low.pack(side="bottom", fill="x", pady=(self._p(14), 0))
        self.cwd_var = tk.StringVar()
        self._field(low, "Project folder (optional):", self.cwd_var, self._pick_folder,
                    note="Leave the folder empty to keep each session's original path.")

        row = ttk.Frame(t)
        row.pack(side="bottom", fill="x", pady=(self._p(10), 0))
        ttk.Button(row, text="Add .zip files…", command=self._pick_zips).pack(side="left")
        ttk.Button(row, text="Remove from the list", command=self._drop_bundles).pack(side="left", padx=self._p(8))
        self.bundle_count_var = tk.StringVar()
        ttk.Label(row, textvariable=self.bundle_count_var, style="Muted.TLabel").pack(side="right")
        self.bundle_tv = self._list(t, {"#0": ("Session", 330), "folder": ("Project folder", 260),
                                        "last": ("Date", 130), "size": ("Size", 80)}, 4,
                                    "Add the .zip files to see what they hold.")
        self._show_bundles()

    # ----------------------------------------------------------------- backup
    def _build_backup(self, t):
        self._head(t, "Backup", "Keep a copy of your sessions on another drive. Only what changed is written again.")
        self.btn_backup = self._export_bar(t, "Update the backup", self._do_backup)
        self.btn_backup_page = ttk.Button(self.btn_backup.master, text="Save as a web page…", command=self._do_backup_page)
        self.btn_backup_page.pack(side="left")
        self.backup_var = tk.StringVar(value=(self._prefs or {}).get("backup_dir", ""))
        self._field(t, "Backup folder:", self.backup_var, self._pick_backup)
        if autobackup.available():
            row = ttk.Frame(t)
            row.pack(fill="x", pady=(0, self._p(10)))
            ttk.Label(row, text="Automatic:").pack(side="left", padx=self._p(0, 10))
            self.auto_var = tk.StringVar(value=((self._prefs or {}).get("auto_backup") or {}).get("every", "never"))
            for text, value in (("Never", "never"), ("Every day", "daily"), ("Every week", "weekly")):
                ttk.Radiobutton(row, text=text, value=value, variable=self.auto_var, command=self._set_auto).pack(
                    side="left", padx=self._p(0, 12))
            self.auto_said = tk.StringVar()
            ttk.Label(row, textvariable=self.auto_said, style="Muted.TLabel").pack(side="right")

        find = ttk.Frame(t)
        find.pack(fill="x", pady=(0, self._p(10)))
        ttk.Label(find, text="Search:").pack(side="left")
        self.find_var = tk.StringVar()
        self.find_var.trace_add("write", lambda *_: self._show_backup(self.backup_rows))
        entry = ttk.Entry(find, textvariable=self.find_var)
        entry.pack(side="left", fill="x", expand=True, padx=self._p(8, 8))
        entry.bind("<Return>", lambda e: self._search_text())
        self.btn_find = ttk.Button(find, text="In the conversations", command=self._search_text)
        self.btn_find.pack(side="left", padx=self._p(0, 8))
        self.btn_read = ttk.Button(find, text="Read", command=self._read, width=-6)
        self.btn_read.pack(side="left", padx=self._p(0, 8))
        ttk.Button(find, text="↻", command=self._load_backup, width=3).pack(side="left")

        bar = ttk.Frame(t)
        bar.pack(side="bottom", fill="x", pady=(self._p(10), 0))
        self.btn_free = ttk.Button(bar, text="Free up space…", command=self._do_free)
        self.btn_free.pack(side="left")
        self.btn_copies = ttk.Button(bar, text="Find the copies…", command=self._find_copies)
        self.btn_copies.pack(side="left", padx=self._p(8))
        ttk.Button(bar, text="Bring back…", command=self._bring_back).pack(side="left")
        self.backup_count_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.backup_count_var, style="Muted.TLabel").pack(side="right")
        self.backup_tv = self._list(t, {"#0": ("Session", 330), "state": ("Backup", 190),
                                        "last": ("Last used", 130), "size": ("Size", 80)}, 4, "No session found.")
        self.backup_sort = ("last", True)
        for col in ("#0", "state", "last", "size"):
            self.backup_tv.heading(col, command=lambda c=col: self._sort_backup(c))
        self.backup_tv.bind("<Double-1>", lambda e: self.backup_tv.identify_region(e.x, e.y) != "heading"
                            and len(self.backup_tv.selection()) == 1
                            and not self.backup_tv.get_children(self.backup_tv.selection()[0]) and self._read())
        self.backup_tv.bind("<<TreeviewSelect>>", lambda e: self._count_backup())

    def _sort_backup(self, col):
        by, down = self.backup_sort
        self.backup_sort = (col, not down if col == by else col in ("last", "size"))
        self._show_headings()
        self._show_backup(self.backup_rows)

    def _search_text(self):
        """Look for the words of the search box in what was said."""
        text = self.find_var.get().strip()
        if self._busy or not text:
            return
        rows = list(self.backup_rows)
        go, password = self._unlock([r["zip"] for r in rows if not r["jsonl"]])
        if not go:
            return
        ids = set()

        def told():
            if self.find_var.get().strip() == text:
                self._found = (text, ids)
                self._show_backup(self.backup_rows)
            return "" if ids else tr("Nobody said that in these sessions.")
        self._busy_run(lambda: _run(lambda _args: ids.update(backup.search(rows, text)), {}), "Search", told,
                       size=self._to_read(rows), password=password)

    @staticmethod
    def _to_read(rows):
        return sum(os.path.getsize(r["jsonl"]) if r["jsonl"] else r["size"] for r in rows)

    def _find_copies(self):
        """Sessions that another one holds entirely, such as the start of a fork. Only
        selects them: whether to free their space is up to the person."""
        if self._busy:
            return
        rows = [r for r in self.backup_rows if r["jsonl"]]
        found = {}

        def told():
            self._copies = found
            self.find_var.set("")
            self._show_backup(self.backup_rows)
            if not found:
                return tr("No session is entirely contained in another.")
            _pick_again(self.backup_tv, found)
            by_id = {r["id"]: r for r in rows}
            copies = sorted((by_id[i] for i in found), key=lambda r: r["size"], reverse=True)
            return tr("{n} session(s), {size}, are entirely contained in another one. They are now selected:\n\n{names}"
                      "\n\nNothing was deleted. \"Free up space…\" removes them from this computer if you want; "
                      "their backup stays.").format(
                n=len(found), size=_size(sum(r["size"] for r in copies)), names="\n".join(
                    f"• {(r['title'] or r['id'])[:40]} ({_size(r['size'])})  →  "
                    f"{(by_id[found[r['id']]]['title'] or found[r['id']])[:40]}" for r in copies[:12])
                + ("\n…" if len(copies) > 12 else ""))
        self._busy_run(lambda: _run(lambda _args: found.update(backup.contained(rows)), {}), "Find the copies", told,
                       size=self._to_read(rows))

    def _set_auto(self):
        every, before = self.auto_var.get(), ((self._prefs or {}).get("auto_backup") or {}).get("every", "never")
        folder = every == "never" or self._backup_folder()
        try:
            if folder and every != "never" and os.path.isdir(folder) and autobackup.is_protected(folder):
                raise SystemExit("[error] " + tr("This backup has a password, and nobody would be there to type it. "
                                                 "Use another folder for the automatic backup."))
            if folder:
                autobackup.schedule(every)
                self._save_prefs(auto_backup={"every": every, "program": autobackup.program()})
                self._show_auto()
                if every != "never":
                    messagebox.showinfo(tr("Automatic backup"), tr(
                        "Set. Every day at 19:00, or every Sunday, or as soon as the computer is on after that. "
                        "If the drive is not connected, it waits for the next time.\n\n"
                        "Keep this program where it is:\n{path}").format(path=(
                            sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))))
                return
        except SystemExit as e:
            messagebox.showerror(tr("Automatic backup"), str(e).replace("[error] ", ""))
        self.auto_var.set(before)

    def _show_auto(self):
        last = autobackup.last_run()
        if autobackup.available():
            self.auto_said.set("" if self.auto_var.get() == "never" or not last else _when(last.get("at")) + " : " + {
                "ok": tr("done"), "away": tr("folder not found"), "protected": tr("password needed")}.get(
                    last.get("status"), tr("failed")))

    def _check_auto(self):
        """(aside) The schedule as Windows has it; a program that has moved is found again."""
        auto = (self._prefs or {}).get("auto_backup") or {}
        if autobackup.available() and auto.get("every", "never") != "never":
            if not autobackup.scheduled():
                return "never"
            if not os.path.isfile((auto.get("program") or [""])[0]):
                autobackup.schedule(auto["every"])
                return auto["every"]
        return None

    def _pick_backup(self):
        d = self._ask("askdirectory", "backup", title=tr("Backup folder"))
        if d:
            self.backup_var.set(os.path.normpath(d))
            self._save_prefs(backup_dir=self.backup_var.get())
            self._load_backup()

    def _load_backup(self):
        """Compare the folder with this computer, aside: it can take a few seconds."""
        self._backup_look += 1
        look, args = self._backup_look, (self.backup_var.get().strip(), self._home_or_none(), self._store_or_none())
        self.backup_count_var.set(tr("Looking…"))

        def work():
            try:
                rows, error = backup.sessions(*args), None
            except (Exception, SystemExit) as e:
                rows, error = [], str(e)
            try:
                auto = self._check_auto()
            except (Exception, SystemExit) as e:
                auto, error = None, error or str(e)
            try:
                self.after(0, done, rows, error, auto)
            except (RuntimeError, tk.TclError):
                pass                     # the window closed meanwhile

        def done(rows, error, auto=None):
            if auto:
                self.auto_var.set(auto)
                self._save_prefs(auto_backup={"every": auto, "program": autobackup.program()})
            self._show_auto()
            if look == self._backup_look:
                if error:
                    self._append_log(f"[error] {error}\n")
                self._show_backup(rows)
        threading.Thread(target=work, daemon=True).start()

    def _show_backup(self, rows):
        """The list, searched and sorted. Hidden rows are not selected."""
        self.backup_rows = rows
        text = self.find_var.get().strip()
        if self._found and self._found[0] == text:
            shown = [r for r in rows if r["id"] in self._found[1]]
        else:
            shown = [r for r in rows if all(w in f"{r['title']} {r['cwd'] or ''}".lower() for w in text.lower().split())]
        col, down = self.backup_sort
        shown.sort(key={"#0": lambda r: (r["title"] or "").lower(), "state": lambda r: r["state"],
                        "last": lambda r: r["last"] or 0, "size": lambda r: r["size"]}[col], reverse=down)
        names = {"new": tr("Not saved yet"), "changed": tr("Changed since"), "saved": tr("Up to date"),
                 "only": tr("Only in the backup")}

        def values(group):
            states = [r["state"] for r in group]
            text = names[states[0]] if len(set(states)) == 1 else \
                tr("{n} of {total} up to date").format(n=states.count("saved"), total=len(states))
            return text, _when(max(r["last"] or 0 for r in group)), _size(sum(r["size"] for r in group))
        _fill(self.backup_tv, [(r["id"], (r["title"] or tr("(untitled)") + "  …" + r["id"][-5:])
                                + (tr("  (copy)") if r["id"] in self._copies else ""), r) for r in shown], values,
              # the folder of a cloud session is the one picked when it was downloaded
              lambda r: tr("Cloud sessions") if r.get("cloud") else _project_folder(r["cwd"]))
        self._show_empty(self.backup_tv)
        self._count_backup()

    def _picked_backup(self):
        ids = set(_picked(self.backup_tv))
        return [r for r in self.backup_rows if r["id"] in ids]

    def _count_backup(self):
        rows = self._picked_backup()
        if rows:
            self.backup_count_var.set(tr("{n} selected ({size})").format(
                n=len(rows), size=_size(sum(r["size"] for r in rows))))
        else:
            late = sum(r["state"] in ("new", "changed") for r in self.backup_rows)
            self.backup_count_var.set(tr("{n} session(s) to save").format(n=late) if late else tr("Everything is saved")
                                      if self.backup_rows else "")

    def _backup_folder(self):
        folder = self.backup_var.get().strip()
        if not folder:
            messagebox.showinfo(tr("Backup folder"), tr("Choose the backup folder first, on another drive for example."))
        else:
            self._save_prefs(backup_dir=folder)
        return folder

    def _do_backup(self):
        folder = not self._busy and self._backup_folder()
        if not folder or not self._destination_ok(
                folder, [r["jsonl"] for r in self.backup_rows if r["state"] in ("new", "changed")]):
            return
        self._busy_run(
            lambda: _run(batch.do_export_all, _EXPORT_ALL_DEFAULTS, out=folder, claude_home=self._home_or_none(),
                         app_store=self._store_or_none()),
            "Saved", tr("The backup is up to date:\n{path}").format(path=folder), protect=True, then=self._load_backup)

    def _claude_closed(self, must):
        """Claude writes its files while it runs. must: go on only once it is closed."""
        while core.claude_is_running():
            if not must:
                return messagebox.askyesno(tr("Claude is open"), tr(
                    "Quit it first (menu → Quit), or the sessions may not show up.\n\nContinue anyway?"))
            if not messagebox.askretrycancel(tr("Claude is open"), tr(
                    "Quit Claude first (menu → Quit), the terminal ones too, then try again.")):
                return False
        return True

    def _do_free(self):
        """Take sessions off this computer, once the backup is known to hold them."""
        if self._busy:
            return
        rows = [r for r in self._picked_backup() if r["state"] == "saved"]
        if not rows:
            messagebox.showinfo(tr("Free up space"), tr(
                "Select sessions that are \"Up to date\" in the backup. The others have to be saved first."))
            return
        if not self._claude_closed(must=True):
            return
        go, password = self._unlock([r["zip"] for r in rows])
        if not go or not messagebox.askyesno(tr("Free up space"), tr(
                "Delete {n} session(s) from this computer, {size}?\n\n{names}\n\n"
                "Each one is first compared with its copy in the backup. After that the backup is the ONLY copy: "
                "keep that folder. \"Bring back\" puts them here again.").format(
                    n=len(rows), size=_size(sum(r["size"] for r in rows)),
                    names="\n".join("• " + (r["title"] or r["id"]) for r in rows[:8]) + ("\n…" if len(rows) > 8 else "")),
                icon="warning", default="no"):
            return
        home, store = self._home_or_none(), self._store_or_none()

        def free(_args):
            failed = 0
            for r in rows:
                core.job.check()
                try:
                    backup.remove(r, home, store)
                    print(f"[ok] {r['title'] or r['id']}")
                except core.Abort:
                    raise
                except (SystemExit, OSError) as e:
                    print(e)
                    failed += 1
            if failed:
                sys.exit(f"[error] {failed} of {len(rows)} sessions were left on this computer.")
        self._busy_run(lambda: _run(free, {}), "Free up space",
                       tr("{n} session(s) are now only in the backup:\n{path}").format(
                           n=len(rows), path=self.backup_var.get()),
                       size=sum(r["size"] for r in rows), password=password,
                       then=lambda: (self._load_backup(), self._refresh_sessions()))

    def _bring_back(self):
        paths = [r["zip"] for r in self._picked_backup() if r["state"] == "only"]
        if not paths:
            messagebox.showinfo(tr("Bring back"), tr("Select sessions that are \"Only in the backup\"."))
            return
        self._add_bundles(paths)
        self.show("import")

    # ---------------------------------------------------------------- migrate
    def _build_migrate(self, t):
        self._head(t, "Migrate everything",
                   "Move all your sessions to another computer. Memories and CLAUDE.md travel too.")
        steps = ttk.Frame(t, style="Side.TFrame")
        steps.pack(anchor="w", pady=(0, self._p(18)))
        self.step_var = tk.IntVar(value=1)
        for n, text in ((1, "1. On the old computer: export"), (2, "2. On the new computer: restore")):
            ttk.Radiobutton(steps, text=text, value=n, variable=self.step_var, style="Step.TRadiobutton",
                            command=self._show_step).pack(side="left")
        self.steps = {1: ttk.Frame(t), 2: ttk.Frame(t)}
        self._build_step1(self.steps[1])
        self._build_step2(self.steps[2])
        self._show_step()

    def _show_step(self):
        for n, frame in self.steps.items():
            if n == self.step_var.get():
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()

    def _option(self, parent, text, var, note):
        ttk.Checkbutton(parent, text=text, variable=var).pack(anchor="w")
        self._note(parent, note, padx=(self._p(24), 0), pady=self._p(0, 12))

    def _build_step1(self, s1):
        self.btn_export_all = self._export_bar(s1, "Export everything", self._do_export_all)
        self.mig_out_var = tk.StringVar()
        self._field(s1, "Save to folder:", self.mig_out_var, self._pick_mig_out,
                    note="An external drive, for example. If an export was interrupted, choose the same folder "
                         "to continue it.")
        self.mig_with_config = tk.BooleanVar(value=False)
        self._option(s1, "Also take my settings and MCP servers", self.mig_with_config,
                     "Otherwise the new machine starts with every integration to set up "
                     "again. These files can hold passwords and API tokens — the log "
                     "names each one that does.")

        self.mig_cloud_on = tk.BooleanVar(value=False)
        ttk.Checkbutton(s1, text="Also bring cloud sessions", variable=self.mig_cloud_on,
                        command=self._show_mig_cloud).pack(anchor="w")
        self.mig_cloud_box = ttk.Frame(s1)
        self._note(self.mig_cloud_box,
                   "They live in your account, not on this disk: on a new machine with the same "
                   "account they are already there. List them when changing accounts, or to keep "
                   "them as local sessions. Needs Claude Code signed in (claude auth login).")
        self._note(self.mig_cloud_box, "One claude.ai/code link per line; add  | <folder>  to give one its "
                                       "own project folder:", style="TLabel", pady=self._p(8, 4))
        self.mig_cloud_text = tk.Text(self.mig_cloud_box, height=3, wrap="none")
        self.mig_cloud_text.pack(fill="x", pady=(0, self._p(8)))
        ttk.Button(self.mig_cloud_box, text="Add the detected sessions", command=self._add_detected).pack(
            anchor="w", pady=(0, self._p(10)))
        self.mig_cloud_dir_var = tk.StringVar()
        self._field(self.mig_cloud_box, "Their project folder:", self.mig_cloud_dir_var, self._pick_mig_cloud_dir)

    def _show_mig_cloud(self):
        if self.mig_cloud_on.get():
            self.mig_cloud_box.pack(fill="x", padx=(self._p(24), 0), pady=(self._p(4), 0))
        else:
            self.mig_cloud_box.pack_forget()

    def _build_step2(self, s2):
        bar = ttk.Frame(s2)
        bar.pack(side="bottom", fill="x", pady=self._p(12, 4))
        self.btn_import_all = ttk.Button(bar, text="Restore everything", style="Accent.TButton",
                                         command=lambda: self._do_import_all(False))
        self.btn_import_all.pack(side="right")
        self.btn_preview = ttk.Button(bar, text="Preview (no changes)", command=lambda: self._do_import_all(True))
        self.btn_preview.pack(side="right", padx=self._p(8))
        ttk.Button(bar, text="Suggest destinations", command=self._suggest_dests).pack(side="left")

        self.mig_src_var = tk.StringVar()
        self._field(s2, "Bundle folder:", self.mig_src_var, self._pick_mig_src)
        # The options go BEFORE the list: the list stretches with the window and
        # would push off screen exactly the option that decides whether the
        # sidebar arrives intact.
        self.mig_faithful = tk.BooleanVar(value=True)
        self._option(s2, "Reproduce my sidebar (pinned sessions, order, grouping)", self.mig_faithful,
                     "Keeps the original session ids, without which every pin points at "
                     "nothing. Quit the Claude app before restoring.")
        self.mig_index_all = tk.BooleanVar(value=False)
        self._option(s2, "Also list sessions that never showed in the old sidebar", self.mig_index_all,
                     "Off by default, so the new machine shows what the old one showed. "
                     "Turning this on surfaces sessions started from the terminal, "
                     "abandoned branches included.")
        ttk.Label(s2, text="Where each folder lives on THIS machine (leave blank to skip that project):",
                  style="Strong.TLabel").pack(anchor="w", pady=self._p(2, 6))

        # a scrollable list of "old path -> [entry]" rows
        wrap = ttk.Frame(s2)
        wrap.pack(fill="both", expand=True)
        self.map_canvas = tk.Canvas(wrap, height=self._p(110), highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.map_canvas.yview)
        self.map_frame = ttk.Frame(self.map_canvas)
        self.map_frame.bind("<Configure>", lambda e: self.map_canvas.configure(
            scrollregion=self.map_canvas.bbox("all")))
        inner = self.map_canvas.create_window((0, 0), window=self.map_frame, anchor="nw")
        self.map_canvas.bind("<Configure>", lambda e: self.map_canvas.itemconfigure(inner, width=e.width))
        self.map_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.map_canvas.pack(side="left", fill="both", expand=True)
        self.map_hint = ttk.Label(self.map_frame, text="Pick the bundle folder above to load the paths.",
                                  style="Muted.TLabel")
        self.map_hint.pack(anchor="w")

    def _wheel_on(self, w):
        """Scroll the list of folders from anywhere over its rows."""
        def scroll(units):
            if self.map_frame.winfo_height() > self.map_canvas.winfo_height():
                self.map_canvas.yview_scroll(units, "units")
        w.bind("<MouseWheel>", lambda e: scroll(-1 if e.delta > 0 else 1))
        w.bind("<Button-4>", lambda e: scroll(-1))
        w.bind("<Button-5>", lambda e: scroll(1))

    def _pick_mig_cloud_dir(self):
        p = self._ask("askdirectory", "project", title=tr("Project folder for the cloud sessions"))
        if p:
            self.mig_cloud_dir_var.set(os.path.normpath(p))

    def _pick_mig_out(self):
        d = self._ask("askdirectory", "bundle", title=tr("Folder to save the migration bundle"))
        if d:
            self.mig_out_var.set(d)

    def _pick_mig_src(self):
        d = self._ask("askdirectory", "bundle", title=tr("Folder containing the migration bundle"))
        if not d:
            return
        self.mig_src_var.set(d)
        self._load_path_map(d)

    def _load_path_map(self, folder):
        """Read the template written by export-all and build one row per path."""
        for w in self.map_frame.winfo_children():
            w.destroy()
        self.map_entries = []

        tmpl = os.path.join(folder, 'path-map.template.json')
        if not os.path.isfile(tmpl):
            ttk.Label(self.map_frame,
                      text=tr("No path-map.template.json here — is this a folder made by "
                              "\"Export everything\"?"),
                      style="Muted.TLabel").pack(anchor="w")
            return
        try:
            with open(tmpl, encoding='utf-8') as fh:
                paths = sorted(json.load(fh).keys())
        except Exception as e:
            ttk.Label(self.map_frame, text=tr("Could not read the template: {e}").format(e=e),
                      style="Muted.TLabel").pack(anchor="w")
            return

        for p in paths:
            row = ttk.Frame(self.map_frame)
            row.pack(fill="x", pady=1)
            name = ttk.Label(row, text=_short(p, 48), width=46, anchor="w")
            name.pack(side="left")
            ttk.Label(row, text="→").pack(side="left", padx=4)
            e = ttk.Entry(row)
            e.pack(side="left", fill="x", expand=True)
            for w in (row, name, e):
                self._wheel_on(w)
            self.map_entries.append((p, e))
        self._append_log(tr("Loaded {n} source paths from the bundle.\n").format(n=len(paths)))

    def _suggest_dests(self):
        """
        Prefill destinations by translating each source path to this machine's
        home. A guess, not a decision -- every field stays editable, and the
        preview shows exactly what would happen.
        """
        if not self.map_entries:
            messagebox.showinfo(tr("Nothing to suggest"),
                                tr("Pick the bundle folder first."))
            return
        home = os.path.expanduser("~")
        for src, entry in self.map_entries:
            if entry.get().strip():
                continue
            leaf = re.split(r"[\\/]", src.rstrip("\\/"))[-1] or "project"
            dest = os.path.join(home, leaf)
            if os.name != "nt":
                dest = dest.replace("\\", "/")
            entry.delete(0, "end")
            entry.insert(0, dest)

    def _collect_map(self):
        m = {}
        for src, entry in self.map_entries:
            v = entry.get().strip()
            if v:
                m[src] = v
        return m

    def _do_export_all(self):
        if self._busy:
            return
        out = self.mig_out_var.get().strip()
        if not out:
            messagebox.showwarning(tr("Pick a folder"), tr("Choose where to save the bundle."))
            return

        cloud = self.mig_cloud_text.get("1.0", "end").strip() if self.mig_cloud_on.get() else ""
        cloud_dir = self.mig_cloud_dir_var.get().strip() or None
        if cloud and not cloud_dir and any(core.parse_cloud_id(ln) and "|" not in ln
                                           for ln in cloud.splitlines()):
            messagebox.showwarning(tr("Project folder"),
                                   tr("Choose the project folder for the cloud sessions "
                                      "(or add  | <folder>  to each line)."))
            return

        home = core.default_claude_home(self._home_or_none())
        if not self._destination_ok(out, [p for _, p, _ in batch.iter_sessions(home)]
                                    if os.path.isdir(os.path.join(home, "projects")) else []):
            return

        def work():
            return _run(batch.do_export_all, _EXPORT_ALL_DEFAULTS,
                        out=out, claude_home=self._home_or_none(),
                        app_store=self._store_or_none(),
                        with_config=self.mig_with_config.get(),
                        cloud=[cloud] if cloud else [], cloud_folder=cloud_dir)

        self._busy_run(work, "Exported",
                       tr("Everything bundled.\n\nCopy this folder to the new machine, "
                          "then use step 2 there."), protect=True)

    def _do_import_all(self, preview):
        if self._busy:
            return
        src = self.mig_src_var.get().strip()
        if not src:
            messagebox.showwarning(tr("Pick a folder"), tr("Choose the bundle folder."))
            return
        mapping = self._collect_map()
        if not mapping:
            messagebox.showwarning(
                tr("No destinations"),
                tr("Fill in at least one destination.\n\n"
                   "Tip: \"Suggest destinations\" fills them from your home folder."))
            return
        go, password = (True, None) if preview else self._unlock(
            [os.path.join(src, f) for f in sorted(os.listdir(src)) if f.endswith(".zip")]
            if os.path.isdir(src) else [])
        if not go or not preview and not self._claude_closed(must=False):
            return
        if not preview and not messagebox.askyesno(
                tr("Restore everything?"),
                tr("This adds {n} project path(s) to this machine's Claude.\n\n"
                   "Existing sessions are never deleted or modified.\n\n").format(n=len(mapping))
                # in faithful mode the destination's sidebar is replaced by
                # the source's, and both stores are only read at startup
                + (tr("Quit the Claude app before continuing. Your current sidebar "
                      "will be replaced by the one from the bundle (a copy of it is "
                      "kept next to it, as .before-import).")
                   if self.mig_faithful.get() else
                   tr("Close the Claude app first — it rewrites its index when it quits."))):
            return

        # the core reads the map from a file; write the edited one next to the bundle
        map_path = os.path.join(src, 'path-map.json')
        try:
            with open(map_path, 'w', encoding='utf-8') as fh:
                json.dump(mapping, fh, ensure_ascii=False, indent=2)
        except Exception as e:
            messagebox.showerror(tr("Could not save the map"), str(e))
            return

        def work():
            return _run(batch.do_import_all, _IMPORT_ALL_DEFAULTS,
                        src=src, path_map=map_path,
                        claude_home=self._home_or_none(),
                        app_store=self._store_or_none(),
                        faithful=self.mig_faithful.get(),
                        index_all=self.mig_index_all.get(),
                        dry_run=preview)

        self._busy_run(work,
                       "Preview" if preview else "Restored",
                       tr("Nothing was written — this is what would happen.")
                       if preview else
                       tr("Done.\n\nQuit and reopen Claude to see the sessions."), password=password)

    def _pick_zips(self):
        ps = self._ask("askopenfilenames", "zips", title=tr("Choose session .zip file(s)"),
                       filetypes=[(tr("Zip bundle"), "*.zip"), (tr("All files"), "*.*")])
        if ps:
            self._add_bundles(ps)

    def _add_bundles(self, paths):
        """List the sessions of these .zip files, and name those that hold none."""
        others = []
        for p in map(os.path.normpath, paths):
            info = core.bundle_info(p)
            if info:
                self.bundles[p] = info
            else:
                others.append(os.path.basename(p))
        self._show_bundles()
        if others:
            messagebox.showwarning(tr("Import sessions"), tr("No session in: {names}").format(names=", ".join(others)))

    def _drop_bundles(self):
        for p in _picked(self.bundle_tv):
            self.bundles.pop(p, None)
        self._show_bundles()

    def _show_bundles(self):
        rows = sorted(self.bundles.items(), key=lambda kv: kv[1]["last"], reverse=True)
        _fill(self.bundle_tv, [(p, i["title"] or os.path.basename(p) + (tr(" (protected)") if i["encrypted"] else ""), i)
                               for p, i in rows],
              lambda group: (_place(group), _when(max(r["last"] for r in group)), _size(sum(r["size"] for r in group))))
        self._show_empty(self.bundle_tv)
        self.bundle_count_var.set(tr("{n} session(s)").format(n=len(rows)) if rows else "")

    def _pick_folder(self):
        p = self._ask("askdirectory", "project", title=tr("Project folder on this PC"))
        if p:
            self.cwd_var.set(os.path.normpath(p))

    def _do_import(self):
        if self._busy:
            return
        paths = [p for p in self.bundles if os.path.isfile(p)]
        if not paths:
            messagebox.showinfo(tr("Choose a .zip"), tr("Pick one or more session .zip files to import first."))
            return
        if not self._claude_closed(must=False):
            return
        go, password = self._unlock(paths)
        if not go:
            return
        cwd, skip, result = self.cwd_var.get().strip() or None, self.skip_var.get(), {"new": 0, "here": 0}
        self._busy_run(
            lambda: self._import_many(paths, cwd, skip, result),
            "Imported",
            lambda: (tr("{n} session(s) were already on this computer, and skipped.").format(n=result["here"])
                     if result["here"] else "")
            + (("\n\n" if result["here"] else "")
               + tr("Done — {n} session(s) imported.\n\n"
                    "Now QUIT the Claude app (menu → Quit) and reopen it.\n"
                    "They will be in the projects' Recents.").format(n=result["new"]) if result["new"] else ""),
            size=sum(core.bundle_size(p) for p in paths), password=password, then=self._refresh_sessions)

    def _import_many(self, paths, cwd, skip=False, result=None):
        home, store = self._home_or_none(), self._store_or_none()

        def import_each(_args):
            done, failed = 0, []
            for i, p in enumerate(paths, 1):
                name = os.path.basename(p)
                print(f"[{i}/{len(paths)}] {name}")
                try:
                    new = core.do_import(_Args(**{**_IMPORT_DEFAULTS, "src": p, "target_cwd": cwd, "skip_existing": skip,
                                                  "claude_home": home, "app_store": store}))
                    if result is not None:
                        result["here" if new is False else "new"] += 1
                    done += 1
                except core.Abort as e:
                    sys.exit(f"{e}\n        {done} of {len(paths)} sessions were imported; "
                             f"start again from {name}")
                except (Exception, SystemExit) as e:
                    print(f"[error] {name}: {e}")
                    failed.append(name)
            if failed:
                sys.exit(f"[error] {len(failed)} of {len(paths)} were not imported: " + ", ".join(failed))
        return _run(import_each, {})

    # ------------------------------------------------------------------- util
    def _new_password(self):
        """A password for the zips about to be written, typed twice; None if given up."""
        try:
            core._pyzipper()
        except core.BadPassword:
            self._no_pyzipper()
            return None
        password = simpledialog.askstring(tr("Password"), tr("Password for the zips:"), show="•", parent=self)
        if not password:
            return None
        again = simpledialog.askstring(tr("Password"), tr("Type the password again. Without it, nobody can "
                                                          "open these zips, not even you."), show="•", parent=self)
        if again is None:
            return None
        if again != password:
            messagebox.showwarning(tr("Password"), tr("The two passwords differ."))
            return None
        return password

    def _no_pyzipper(self):
        messagebox.showwarning(tr("Password"), tr("Protected zips need one more module. Install it, then try "
                                                  "again:\n\n{cmd}").format(cmd="python -m pip install pyzipper"))

    def _unlock(self, paths):
        """(go on?, password) for zips about to be read. Asks only if one is protected,
        and until the password fits."""
        locked = []
        for p in paths:
            try:
                if core.zip_is_encrypted(p):
                    locked.append(p)
            except (OSError, core.zipfile.BadZipFile):
                pass        # the import reports it, by name
        if not locked:
            return True, None
        try:
            core._pyzipper()
        except core.BadPassword:
            self._no_pyzipper()
            return False, None
        ask = tr("These zips are protected. Password:")
        while True:
            password = simpledialog.askstring(tr("Password"), ask, show="•", parent=self)
            if not password:
                return False, None
            core.job.password = password
            try:
                for p in locked:
                    with core.open_zip(p):
                        pass
                return True, password
            except core.BadPassword:
                ask = tr("Wrong password. Try again:")
            finally:
                core.job.password = None

    def _busy_run(self, work, ok_title, ok_msg, size=0, protect=False, password=None, then=None):
        """Run work in a thread. size: bytes to go through, for the progress bar (the
        core sets it itself for whole installs). protect: this writes zips,
        so ask for a password if the option is on. password: to read them. ok_msg can
        be a function, called once done. then: called last, whatever the outcome."""
        if protect and self.protect_var.get():
            password = self._new_password()
            if not password:
                return
        core.job.password = password
        core.job.cancel.clear()
        core.job.start(size)
        self._set_busy(True)
        self._then = then
        self._append_log(tr("\n{line}\nWorking…\n").format(line="-" * 60))
        self._poll_live()

        def runner():
            ok, text = work()
            self.after(0, lambda: self._done(ok, text, ok_title, ok_msg))

        threading.Thread(target=runner, daemon=True).start()

    def _drain_live(self):
        chunks = []
        while True:
            try:
                chunks.append(_live.get_nowait())
            except queue.Empty:
                break
        if chunks:
            self._append_log("".join(chunks))

    def _poll_live(self):
        self._drain_live()
        done, total = core.job.done, core.job.total
        # with nothing to measure, the bar only shows that something is going on
        mode = "determinate" if total and done or not self._busy else "indeterminate"
        if str(self.progress["mode"]) != mode:
            self.progress.configure(mode=mode, value=0)
        if mode == "indeterminate":
            self.progress.step(60)
        else:
            self.progress["value"] = min(1000, 1000 * done // total) if total else 0
        if total and not core.job.cancel.is_set():
            self.progress_var.set(f"{done} / {total}" if core.job.items else f"{_size(min(done, total))} / {_size(total)}")
        if self._busy:
            self.after(200, self._poll_live)

    def _done(self, ok, text, ok_title, ok_msg):
        self._drain_live()   # text is already in the log: it arrived through _live
        self._set_busy(False)
        self.progress.configure(mode="determinate", value=0)
        self.progress_var.set("")
        if ok:
            said = ok_msg() if callable(ok_msg) else ok_msg
            if said:
                messagebox.showinfo(tr(ok_title), said)
        elif core.job.cancel.is_set():
            messagebox.showinfo(tr("Cancelled"), tr("Stopped. What was already finished is kept."))
        else:
            self._toggle_log(True)
            # the reason, not only "see the log"
            at = max(text.rfind("[error]"), text.rfind("ERROR:"))
            reason = re.sub(r"\s*\n\s*", "\n", text[at:]).split(" ", 1)[-1].strip()[:500] if at >= 0 else ""
            messagebox.showerror(tr("Something went wrong"),
                                 tr("It didn't complete. The log has the details.") + "\n\n" + reason)
        if self._then:
            self._then()

    def _cancel(self):
        core.job.cancel.set()
        self.btn_cancel.configure(state="disabled")
        self.progress_var.set(tr("Cancelling…"))

    def close(self):
        if not self._busy or messagebox.askyesno(
                tr("A job is still running"),
                tr("Quit anyway? The file being written is lost; the finished ones are kept.")):
            if self._reading:
                shutil.rmtree(self._reading, ignore_errors=True)
            self.winfo_toplevel().destroy()

    def _set_busy(self, busy):
        self._busy = busy
        state = "disabled" if busy else "normal"
        for b in (self.btn_export, self.btn_page, self.btn_cloud, self.btn_import, self.btn_backup, self.btn_backup_page,
                  self.btn_read, self.btn_find, self.btn_copies, self.btn_free, self.btn_export_all, self.btn_preview, self.btn_import_all):
            b.configure(state=state)
        self.btn_cancel.configure(state="normal" if busy else "disabled")

    def _append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")


def main():
    if "--backup" in sys.argv[1:]:       # started by the Task Scheduler (see autobackup.py)
        after = sys.argv[sys.argv.index("--backup") + 1:]
        sys.exit(autobackup.run(after[0] if after else _load_prefs().get("backup_dir")))
    theme.sharp_text()
    prefs = _load_prefs()
    if prefs.get("lang") in ("fr", "en") and not os.environ.get("CCEI_LANG"):
        i18n.lang = prefs["lang"]
    root = tk.Tk()
    root.withdraw()          # until it is themed and sized: no flash of the default look
    app = App(root, prefs)
    root.protocol("WM_DELETE_WINDOW", app.close)
    root.bind("<Control-f>", lambda e: (app.show("export"), app.search.focus_set()))
    px = app.px
    w = min(int(1040 * px), root.winfo_screenwidth() - 40)
    h = min(int(740 * px), root.winfo_screenheight() - 90)
    root.geometry("%dx%d" % (w, h))
    root.minsize(min(w, int(820 * px)), min(h, int(560 * px)))
    root.deiconify()
    app.apply_theme()        # the title bar only takes its colour once shown
    root.mainloop()


if __name__ == "__main__":
    main()
