"""
A backup folder that is kept up to date: which sessions it holds as they are now,
and taking the ones it holds off this computer.

The folder is the one `batch.py export-all` writes; writing it is left to that.
"""
import glob
import itertools
import json
import os
import shutil
import time

import batch
import claude_session_port as core

IN_USE = 600     # seconds since the last write under which a session is left alone


def sessions(folder, claude_home=None, app_store=None):
    """The sessions of this computer and of the backup, latest first: [{id, title, cwd,
    jsonl, zip, last, size, state}]. state: new (not in the backup), changed (since),
    saved, or only (no longer on this computer)."""
    home = core.default_claude_home(claude_home)
    listed = {r['cli_id']: r for r in core.list_sessions(home, app_store, include_archived=True)}
    rows = {}
    for _, path, cwd in (batch.iter_sessions(home) if os.path.isdir(os.path.join(home, 'projects')) else ()):
        if cwd is None:
            continue                     # export-all leaves these out too
        sid = os.path.splitext(os.path.basename(path))[0]
        known, bundle = listed.get(sid) or {}, os.path.join(folder, sid + '.zip') if folder else ''
        title = known.get('title')
        if title in (None, '', '(untitled)'):
            with open(path, encoding='utf-8', errors='replace') as fh:
                title = core.first_user_message(itertools.islice(fh, 5000))
        rows[sid] = {'id': sid, 'title': title, 'cwd': known.get('cwd') or cwd, 'jsonl': path, 'zip': bundle,
                     'last': known.get('last') or int(os.path.getmtime(path) * 1000), 'size': core.session_size(path),
                     'state': 'new' if not os.path.isfile(bundle) else
                     'saved' if core.same_files(bundle, path) else 'changed'}
    for bundle in glob.glob(os.path.join(glob.escape(folder), '*.zip')) if folder else ():
        info = core.bundle_info(bundle)
        if info and info['id'] not in rows:
            rows[info['id']] = {**info, 'jsonl': None, 'zip': bundle, 'state': 'only'}
    return sorted(rows.values(), key=lambda r: r['last'], reverse=True)


def remove(row, claude_home=None, app_store=None):
    """Delete a session from this computer, after comparing it byte for byte with its
    bundle. Raises SystemExit, with nothing deleted, when anything is not as it should."""
    jsonl, name = row['jsonl'], row['title'] or row['id']
    projects = os.path.realpath(os.path.join(core.default_claude_home(claude_home), 'projects'))
    if not jsonl or os.path.dirname(os.path.dirname(os.path.realpath(jsonl))) != projects:
        raise SystemExit(f"[error] {name}: not a session of this computer")
    if time.time() - os.path.getmtime(jsonl) < IN_USE:
        raise SystemExit(f"[error] {name}: used a moment ago, left alone")
    if not core.same_content(row['zip'], jsonl) or not core.same_files(row['zip'], jsonl):
        raise SystemExit(f"[error] {name}: the backup does not match it, left alone")
    records = []
    for base in core.candidate_app_store_bases(app_store):
        for f in glob.glob(os.path.join(glob.escape(base), '**', 'local_*.json'), recursive=True):
            try:
                with open(f, encoding='utf-8') as fh:
                    if json.load(fh).get('cliSessionId') == row['id']:
                        records.append(f)
            except (OSError, ValueError, AttributeError):
                pass
    os.remove(jsonl)                     # first: if it is locked, nothing else goes
    side = os.path.splitext(jsonl)[0]
    shutil.rmtree(side, ignore_errors=True)
    if os.path.isdir(side):
        print(f"[warn] part of {side} could not be deleted")
    for f in records:                    # or it stays in the sidebar, empty
        os.remove(f)
