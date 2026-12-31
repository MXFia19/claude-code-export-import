"""
Cloud sessions this computer has seen.

A cloud session lives in the account, and Claude Code has no command that lists
them for another program. But the desktop app remembers the ones it showed: their
ids, often a title or a repository, sit in its Local Storage and IndexedDB. This
reads those files, and nothing else: no credentials, no network. So a session
never opened in the app on this computer is not found, and the format can change
with any update of the app.

Both stores are LevelDB: .log files hold the latest writes, .ldb files the older
ones in Snappy-compressed blocks. The little needed to read them is below.
"""
import email
import glob
import json
import os
import re
from html.parser import HTMLParser

import claude_session_port as core


# ----------------------------------------------------------------- LevelDB
def _varint(b, i):
    n = shift = 0
    while True:
        c = b[i]
        i += 1
        n |= (c & 0x7F) << shift
        if c < 0x80:
            return n, i
        shift += 7


def unsnappy(b):
    size, i = _varint(b, 0)
    out = bytearray()
    while i < len(b):
        tag = b[i]
        i += 1
        kind = tag & 3
        if kind == 0:                                  # literal
            n = tag >> 2
            if n >= 60:
                extra = n - 59
                n = int.from_bytes(b[i:i + extra], 'little')
                i += extra
            out += b[i:i + n + 1]
            i += n + 1
            continue
        if kind == 1:
            n, back = (tag >> 2 & 7) + 4, (tag >> 5) << 8 | b[i]
            i += 1
        else:
            width = 2 if kind == 2 else 4
            n, back = (tag >> 2) + 1, int.from_bytes(b[i:i + width], 'little')
            i += width
        if not 0 < back <= len(out):
            raise ValueError('bad snappy copy')
        for _ in range(n):                             # may overlap itself
            out.append(out[-back])
    if len(out) != size:
        raise ValueError('bad snappy length')
    return bytes(out)


def _block(b, offset, size):
    data = b[offset:offset + size]
    return unsnappy(data) if b[offset + size] == 1 else data


def _entries(block):
    """(key, value) pairs of a table block; keys share prefixes with the previous one."""
    end = len(block) - 4 - 4 * int.from_bytes(block[-4:], 'little')
    i, key = 0, b''
    while i < end:
        shared, i = _varint(block, i)
        fresh, i = _varint(block, i)
        n, i = _varint(block, i)
        key = key[:shared] + block[i:i + fresh]
        i += fresh
        yield key, block[i:i + n]
        i += n


def table_values(b):
    """Every value of an .ldb file; an unreadable block is skipped."""
    if len(b) < 48:
        return
    try:
        _, i = _varint(b, len(b) - 48)                 # the footer: metaindex, then index
        _, i = _varint(b, i)
        offset, i = _varint(b, i)
        size, i = _varint(b, i)
        index = list(_entries(_block(b, offset, size)))
    except (IndexError, ValueError):
        return
    for _, handle in index:
        try:
            offset, i = _varint(handle, 0)
            size, _ = _varint(handle, i)
            for _, value in _entries(_block(b, offset, size)):
                yield value
        except (IndexError, ValueError):
            continue


def log_records(b):
    """The write batches of a .log file, joined across its 32 KB blocks."""
    parts = []
    for start in range(0, len(b), 32768):
        block, i = b[start:start + 32768], 0
        while i + 7 <= len(block):
            n, kind = int.from_bytes(block[i + 4:i + 6], 'little'), block[i + 6]
            if kind == 0:
                break
            data = block[i + 7:i + 7 + n]
            i += 7 + n
            if kind in (1, 2):
                parts = []
            parts.append(data)
            if kind in (1, 4):
                yield b''.join(parts)
                parts = []


# ------------------------------------------------------------------ sessions
_ID = r'session_01[A-Za-z0-9]{22}(?![A-Za-z0-9])'
_REPO = r'[\w.-]+/[\w.-]+'
_ANY = re.compile(_ID)
_READ = re.compile(r'"(%s)":\{"uuid":"[^"]*","at":(\d{13})\}' % _ID)
_REPO_OF = re.compile(r'"repo":"(%s)","session_id":"(%s)"' % (_REPO, _ID))
_SEED = re.compile(r'\["(%s)","(%s)"' % (_ID, _REPO))
_RECENT = re.compile(r'"code:(%s)","kind":"code","href":"[^"]*","title":("(?:[^"\\]|\\.)*")' % _ID)
# IndexedDB holds serialised objects, not JSON: a string is '"' or 'c' (UTF-16),
# its length in bytes, and the text
_OBJECT = re.compile((r'"\x02id"\x20(%s)"\x05title\x00?(["c])' % _ID).encode('latin1'))


def _views(value):
    """The text of a stored value: Local Storage writes it as Latin-1 or UTF-16."""
    yield value.decode('latin1')
    if b's\0e\0s\0s\0i\0o\0n\0' in value:
        for skip in (0, 1):
            yield value[skip:].decode('utf-16-le', errors='replace')


def _values(path):
    with open(path, 'rb') as fh:
        b = fh.read()
    if path.endswith('.ldb'):
        return table_values(b)
    return log_records(b) if path.endswith('.log') else [b]


def _files(app_store):
    folders = [core.local_storage_dir(app_store)] + core.indexeddb_dirs(app_store)
    for d in filter(None, folders):
        for ext in ('*.ldb', '*.log'):
            yield from glob.glob(os.path.join(d, ext))
        if d.endswith('.leveldb'):          # large IndexedDB values sit beside it, as files
            for root, _, names in os.walk(d[:-len('.leveldb')] + '.blob'):
                yield from (os.path.join(root, n) for n in names)


def _remote_control_ids(app_store):
    """Local sessions mirrored to the web by Remote Control: theirs look the same,
    but the conversation is on this computer already."""
    ids = set()
    for base in core.candidate_app_store_bases(app_store):
        for f in glob.glob(os.path.join(base, '**', 'local_*.json'), recursive=True):
            try:
                with open(f, encoding='utf-8') as fh:
                    bridged = json.load(fh).get('bridgeSessionIds') or []
            except (OSError, ValueError, AttributeError):
                continue
            ids.update(str(i).split('_', 1)[-1] for i in bridged)
    return ids


class _Links(HTMLParser):
    """The session links of a page, with the texts inside each."""

    def __init__(self):
        super().__init__()
        self.links, self._open = [], None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            m = re.search('/code/(%s)' % _ID, dict(attrs).get('href') or '')
            self._open = (m.group(1), []) if m else None
            if m:
                self.links.append(self._open)

    def handle_endtag(self, tag):
        if tag == 'a':
            self._open = None

    def handle_data(self, data):
        if self._open and data.strip():
            self._open[1].append(' '.join(data.split()))


def read_saved_page(path):
    """{id: title} from a claude.ai/code page the user saved in a browser (.html or
    .mhtml); the title is "" for a session the page marks as Remote Control, which
    is not in the cloud. Only the links and what is written in them are looked at."""
    with open(path, 'rb') as fh:
        b = fh.read()
    pages = [b]
    if path.lower().endswith(('.mht', '.mhtml')):
        pages = [p.get_payload(decode=True) for p in email.message_from_bytes(b).walk()
                 if p.get_content_type() == 'text/html']
    found = {}
    for page in pages:
        parser = _Links()
        parser.feed(page.decode('utf-8', 'replace'))
        for sid, texts in parser.links:
            if texts:
                found[sid] = '' if any(t.startswith('Remote Control') for t in texts[1:]) else texts[0]
    return found


def find_cloud_sessions(app_store=None, saved=None):
    """[{id, title, repo, last}], latest first. saved: what read_saved_page() gave, whose
    titles are the ones on claude.ai. title and repo may be None, last
    (when it was last read in the app, in ms) may be 0."""
    found = {}

    def at(sid):
        return found.setdefault(sid, {'id': sid, 'title': None, 'repo': None, 'last': 0})
    for path in _files(app_store):
        try:
            if os.path.getsize(path) > 64 << 20:
                continue
            for value in _values(path):
                for text in _views(value):
                    for sid in _ANY.findall(text):
                        at(sid)
                    for sid, when in _READ.findall(text):
                        at(sid)['last'] = max(at(sid)['last'], int(when))
                    for repo, sid in _REPO_OF.findall(text):
                        at(sid)['repo'] = repo
                    for sid, repo in _SEED.findall(text):
                        at(sid)['repo'] = repo
                    for sid, title in _RECENT.findall(text):
                        try:
                            at(sid)['title'] = json.loads(title) or at(sid)['title']
                        except ValueError:
                            pass
                for m in _OBJECT.finditer(value):
                    try:
                        n, i = _varint(value, m.end())
                    except IndexError:
                        continue
                    title = value[i:i + n].decode('latin1' if m.group(2) == b'"' else 'utf-16-le', 'replace')
                    row = at(m.group(1).decode())
                    row['title'] = row['title'] or title or None
        except OSError:                     # the app holds some files while it runs
            continue
    for sid, title in (saved or {}).items():
        if title:
            at(sid)['title'] = title
        else:
            found.pop(sid, None)
    mirrored = _remote_control_ids(app_store)
    rows = [r for r in found.values() if r['id'].split('_', 1)[1] not in mirrored]
    return sorted(rows, key=lambda r: r['last'], reverse=True)
