"""
A backup folder that is kept up to date: which sessions it holds as they are now,
and taking the ones it holds off this computer.

The folder is the one `batch.py export-all` writes; writing it is left to that.
"""
import glob
import hashlib
import itertools
import json
import os
import re
import shutil
import time

import batch
import claude_session_port as core
import readable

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


def _said_in(path):
    """A digest of each thing said in a transcript; forks keep the ids of what they copy."""
    said = set()
    with open(path, 'rb') as fh:
        for raw in fh:
            core.job.advance(len(raw))
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            if isinstance(o, dict) and o.get('type') in ('user', 'assistant') and o.get('uuid'):
                text = json.dumps((o.get('message') or {}).get('content'), sort_keys=True)
                said.add(hashlib.blake2b((o['uuid'] + text).encode('utf-8', 'replace'), digest_size=12).digest())
    return said


def contained(rows):
    """{id: id of a session of this computer that holds all of its conversation}. Of two
    that hold the same, the older one is the copy."""
    said = {r['id']: _said_in(r['jsonl']) for r in rows if r['jsonl']}
    order = sorted((r for r in rows if said.get(r['id'])), key=lambda r: (len(said[r['id']]), r['last'] or 0), reverse=True)
    found = {}
    for i, r in enumerate(order):        # the longest first, so a copy never points to another copy
        for whole in order[:i]:
            if whole['id'] not in found and said[r['id']] <= said[whole['id']]:
                found[r['id']] = whole['id']
                break
    return found


def search(rows, text):
    """The ids of the sessions in which this was said, whatever the case. Reads the
    transcript of this computer, or the bundle when that is all there is."""
    text = ' '.join(text.lower().split())
    # the longest part JSON always writes as it is; the closer look checks the rest
    part = max(re.findall('[a-z0-9]+', text), key=len, default='').encode()
    hits = set()
    for r in rows:
        with core.open_source(r['jsonl'] or r['zip']) as source, source.open(source.name) as lines:
            for raw in lines:
                core.job.advance(len(raw))
                if part not in raw.lower():
                    continue
                try:
                    if text in ' '.join(readable.plain(json.loads(raw.decode('utf-8', 'replace'))).lower().split()):
                        hits.add(r['id'])
                        break
                except ValueError:
                    pass
    return hits
