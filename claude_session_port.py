#!/usr/bin/env python3
"""
claude_session_port.py — export/import Claude Code sessions (.jsonl) between
different installations, machines, accounts, and app builds.

Reverse-engineered model (see docs/HOW-IT-WORKS.md):
  A session is TWO pieces, and you need both for it to show up seamlessly:

  PIECE 1 - transcript:
    ~/.claude/projects/<ENC(cwd)>/<sessionId>.jsonl
    ENC(cwd) = re.sub(r'[^A-Za-z0-9]', '-', cwd)
    Per-line structural fields: cwd (absolute path) and sessionId
    (== the filename). The sibling folder <sessionId>/ holds cache
    (tool-results/subagents/workflows) and travels along.

  PIECE 2 - desktop app index record (the Electron app is index-driven):
    <app-store>/<accountUuid>/<group>/local_<uuid>.json
    Key fields: sessionId (local_<uuid>, the app id), cliSessionId
    (-> the jsonl id, the mapping), cwd, title, titleSource, model, ...
    <app-store> is auto-detected per platform/build (Win32 / MSIX-Store /
    macOS / Linux).

Usage:
  # 1) On the SOURCE machine: bundle the session (jsonl + sidecar + meta) into a .zip
  python claude_session_port.py export --src <session.jsonl> [--out bundle.zip]

  # 2) On the TARGET machine: retarget the cwd and install both pieces
  python claude_session_port.py import --src <bundle.zip|session.jsonl> [--target-cwd "D:\\Work\\Project"]

  # Cloud sessions (claude.ai/code, or "Cloud" in the desktop app) have no local
  # transcript: export-cloud pulls one down with `claude --teleport` first
  python claude_session_port.py export-cloud <session_...|claude.ai/code URL> --cwd <its project folder>

This is an unofficial tool that manipulates undocumented local files. It is not
affiliated with or endorsed by Anthropic. Back up ~/.claude before using it.
"""
import argparse, calendar, contextlib, errno, getpass, json, os, re, sys, shutil, subprocess, threading, zipfile, zlib, uuid, tempfile, time, glob, html, hashlib, itertools
try:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
except Exception:
    pass

def enc_project(cwd: str) -> str:
    """Encode an absolute cwd into the project folder name Claude Code uses."""
    return re.sub(r'[^A-Za-z0-9]', '-', cwd)

def jesc(s: str) -> str:
    """The string as it would appear escaped INSIDE JSON double-quotes."""
    return json.dumps(s, ensure_ascii=False)[1:-1]

def detect_old_cwd(lines):
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            o = json.loads(ln)
        except Exception:
            continue
        if isinstance(o, dict) and o.get('cwd'):
            return o['cwd']
    return None

def detect_session_id(lines, fallback):
    for ln in lines:
        try:
            o = json.loads(ln)
        except Exception:
            continue
        if isinstance(o, dict) and o.get('sessionId'):
            return o['sessionId']
    return fallback

# --------------------------------------------------------- desktop app store
def candidate_app_store_bases(explicit=None):
    """Candidate 'claude-code-sessions' bases to probe (Win32 + MSIX/Store + other OS)."""
    if explicit:
        return [explicit]
    bases = []
    if sys.platform == 'win32':
        appdata = os.environ.get('APPDATA', '')
        local = os.environ.get('LOCALAPPDATA', '')
        if appdata:
            bases.append(os.path.join(appdata, 'Claude', 'claude-code-sessions'))  # Win32 install
        if local:
            # Packaged (MSIX/Store) build: AppData is virtualized inside the package
            for pkg in glob.glob(os.path.join(local, 'Packages', 'Claude_*',
                                              'LocalCache', 'Roaming', 'Claude',
                                              'claude-code-sessions')):
                bases.append(pkg)
            # Newer installs keep the profile in Claude-Data\<install id>, and
            # %APPDATA%\Claude stays behind without a session store in it
            bases += sorted(glob.glob(os.path.join(local, 'Claude-Data', '*', 'claude-code-sessions')),
                            key=os.path.getmtime, reverse=True)
    elif sys.platform == 'darwin':
        bases.append(os.path.expanduser('~/Library/Application Support/Claude/claude-code-sessions'))
    else:
        bases.append(os.path.expanduser('~/.config/Claude/claude-code-sessions'))
    # On Windows with the Store build, %APPDATA%\Claude is a junction into the
    # package's LocalCache: both bases are the SAME folder, and without this
    # every record is read and counted twice.
    unique, seen = [], set()
    for b in bases:
        key = os.path.normcase(os.path.realpath(b))
        if key not in seen:
            seen.add(key)
            unique.append(b)
    return unique

def find_record_by_cli(cli_id, explicit=None):
    """Find the app record (local_*.json) whose cliSessionId == cli_id, in any base."""
    for base in candidate_app_store_bases(explicit):
        for f in glob.glob(os.path.join(base, '**', 'local_*.json'), recursive=True):
            try:
                o = json.load(open(f, encoding='utf-8'))
            except Exception:
                continue
            if isinstance(o, dict) and o.get('cliSessionId') == cli_id:
                return o, f
    return None, None

def find_record_dir(explicit=None):
    """Search all candidate bases for a folder with a local_*.json (template).
       Returns (base, rec_dir, template_path). If none has a record, returns
       the first existing base as (base, None, None)."""
    fallback = (None, None, None)
    for base in candidate_app_store_bases(explicit):
        recs = glob.glob(os.path.join(base, '**', 'local_*.json'), recursive=True)
        if recs:
            newest = max(recs, key=lambda p: os.path.getmtime(p))
            return base, os.path.dirname(newest), newest
        if fallback[0] is None and os.path.isdir(base):
            fallback = (base, None, None)
    return fallback

def find_account_dir(explicit=None):
    """
    Locate <base>/<accountUuid>[/<groupUuid>] for a target that has never run a
    Code session -- exactly the migration case: the app is freshly installed and
    holds zero local_*.json to clone.

    Signing in is enough to create the account folder (verified on a clean
    install), so that folder is the one thing we cannot invent: the app only
    reads records under the UUID of the account that is signed in.

    Returns (base, rec_dir) or (None, None).
    """
    for base in candidate_app_store_bases(explicit):
        if not os.path.isdir(base):
            continue
        accounts = [d for d in glob.glob(os.path.join(base, '*')) if os.path.isdir(d)]
        if not accounts:
            continue
        acc = max(accounts, key=os.path.getmtime)
        groups = [d for d in glob.glob(os.path.join(acc, '*')) if os.path.isdir(d)]
        rec_dir = max(groups, key=os.path.getmtime) if groups else             os.path.join(acc, str(uuid.uuid4()))
        return base, rec_dir
    return None, None


def app_profile_dir(explicit=None):
    """Claude Desktop's profile folder (the parent of claude-code-sessions).

    This is where the two browser stores the sidebar relies on live: Local
    Storage (width, order, grouping) and IndexedDB (the session index, including
    which ones are pinned)."""
    for base in candidate_app_store_bases(explicit):
        if os.path.isdir(base):
            return os.path.dirname(base)
    bases = candidate_app_store_bases(explicit)
    return os.path.dirname(bases[0]) if bases else None


def local_storage_dir(explicit=None):
    """<profile>/Local Storage/leveldb, or None if it does not exist yet."""
    prof = app_profile_dir(explicit)
    if not prof:
        return None
    d = os.path.join(prof, "Local Storage", "leveldb")
    return d if os.path.isdir(d) else None


def indexeddb_dirs(explicit=None):
    """
    The app's IndexedDB folders, one per origin.

    This is where the session index the interface reads lives, including which
    ones are pinned. The local_*.json files are a mirror: restoring only those
    leaves 33 sessions flagged on disk and the sidebar showing one.
    """
    prof = app_profile_dir(explicit)
    if not prof:
        return []
    root = os.path.join(prof, "IndexedDB")
    if not os.path.isdir(root):
        return []
    return sorted(d for d in glob.glob(os.path.join(root, '*'))
                  if os.path.isdir(d) and d.endswith('.leveldb'))


def store_hint():
    """The app store auto-detection settles on, to show as the default."""
    bases = candidate_app_store_bases()
    return next((b for b in bases if os.path.isdir(b)), bases[0] if bases else '')


def default_claude_home(explicit=None):
    return os.path.abspath(os.path.expanduser(
        explicit or os.path.join(os.path.expanduser('~'), '.claude')))

def list_sessions(claude_home=None, app_store=None, include_archived=False):
    """Enumerate local sessions for a friendly picker: join app records with their
       jsonl transcript. Returns a list of dicts sorted by lastFocusedAt (desc):
       {title, cwd, cli_id, jsonl, last, archived, size}."""
    home = default_claude_home(claude_home)
    out, seen = [], set()
    for base in candidate_app_store_bases(app_store):
        for f in glob.glob(os.path.join(base, '**', 'local_*.json'), recursive=True):
            try:
                o = json.load(open(f, encoding='utf-8'))
            except Exception:
                continue
            cli = o.get('cliSessionId')
            cwd = o.get('cwd')
            if not cli or cli in seen:
                continue
            if o.get('isArchived') and not include_archived:
                continue
            jsonl = None
            if cwd:
                cand = os.path.join(home, 'projects', enc_project(cwd), cli + '.jsonl')
                if os.path.isfile(cand):
                    jsonl = cand
            if not jsonl:  # fallback: find the jsonl by id under any project folder
                hits = glob.glob(os.path.join(home, 'projects', '*', cli + '.jsonl'))
                if hits:
                    jsonl = hits[0]
            if not jsonl:
                continue
            seen.add(cli)
            out.append({'title': o.get('title') or '(untitled)', 'cwd': cwd,
                        'cli_id': cli, 'jsonl': jsonl,
                        'last': o.get('lastFocusedAt') or 0,
                        'archived': bool(o.get('isArchived')),
                        'size': session_size(jsonl)})
    out.sort(key=lambda r: r['last'], reverse=True)
    return out

# shape of a record with nothing inherited -- used when the destination has no
# local_*.json to clone (fresh install). Mirrors the fields the app always writes.
BLANK_RECORD = {
    'alwaysAllowedReasons': [],
    'bridgeSessionIds': [],
    'enabledMcpTools': {},
    'permissionMode': 'default',
    'sessionPermissionUpdates': [],
    'spawnSeed': {},
}


def write_app_index(base, template_path, cli_id, cwd, title, title_source, dry,
                    rec_dir=None, archived=False):
    """Create local_<uuid>.json (the record the app uses to list/title the session).

    Clones an existing record when there is one; on a fresh install there is
    none, so it falls back to BLANK_RECORD and writes into the signed-in
    account folder (rec_dir)."""
    if template_path:
        rec_dir = os.path.dirname(template_path)
        o = json.load(open(template_path, encoding='utf-8'))
    else:
        if not rec_dir:
            raise ValueError('write_app_index needs template_path or rec_dir')
        o = dict(BLANK_RECORD)
    new_local = 'local_' + str(uuid.uuid4())
    now = int(time.time() * 1000)
    o['sessionId'] = new_local
    o['cliSessionId'] = cli_id
    o['cwd'] = cwd
    o['originCwd'] = cwd
    o['title'] = title
    o['titleSource'] = title_source
    o['createdAt'] = now
    o['lastFocusedAt'] = now
    o['lastActivityAt'] = now
    o['isArchived'] = archived
    o['bridgeSessionIds'] = []
    # drop fields that should not be inherited from the template
    for k in ('worktreeName', 'worktreePath', 'prNumber', 'prUrl', 'prRepository',
              'prState', 'prs', 'sourceBranch', 'branch', 'scheduledTaskId',
              'planPath', 'chromeTabGroupId'):
        o.pop(k, None)
    dest = os.path.join(rec_dir, new_local + '.json')
    if not dry:
        os.makedirs(rec_dir, exist_ok=True)
    if dry:
        print(f" [app-index] would create {os.path.relpath(dest, base)}  (title={title!r}, source={title_source})")
        return dest
    with open(dest, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(o, fh, ensure_ascii=False, indent=2)
    return dest

# ---------------------------------------------------------------------- export
class Abort(SystemExit):
    """Ends the whole job, unlike the SystemExit of one session that fails."""


class DiskFull(Abort):
    """No room left at the destination: nothing written after this one can work."""


class Cancelled(Abort):
    """The user asked to stop."""


class BadPassword(Abort):
    """Missing or wrong password, or no module to use it with."""


class Job:
    """Progress, cancellation and zip password of the job under way. The GUI reads
    and sets it from another thread; on the command line only the password matters."""

    def __init__(self):
        self.cancel = threading.Event()
        self.password = None
        self.start(0)

    def start(self, total, items=False):
        """total: bytes to go through, or with `items` a number of things to do."""
        self.done, self.total, self.items = 0, total, items

    def check(self):
        if self.cancel.is_set():
            raise Cancelled("[info] cancelled; what was already finished is kept")

    def advance(self, n):
        if not self.items:
            self.done += n
        self.check()

    def step(self):
        """One more thing done, when counting things."""
        self.done += 1
        self.check()


job = Job()
CHUNK = 1 << 20


# ------------------------------------------------------- zips, plain or protected
def _pyzipper():
    try:
        import pyzipper
    except ImportError:
        raise BadPassword("[error] password-protected zips need the pyzipper module:\n"
                          "        python -m pip install pyzipper") from None
    return pyzipper


def zip_is_encrypted(path):
    with zipfile.ZipFile(path) as z:
        return any(i.flag_bits & 1 for i in z.infolist())


@contextlib.contextmanager
def open_zip(path):
    """A zip for reading, with job.password if it is protected (AES-256)."""
    if not zip_is_encrypted(path):
        with zipfile.ZipFile(path) as z:
            yield z
        return
    pz = _pyzipper()
    if not job.password:
        raise BadPassword(f"[error] {os.path.basename(path)} is protected: a password is needed")
    with pz.AESZipFile(path) as z:
        z.setpassword(job.password.encode('utf-8'))
        try:   # opening an entry is what checks the password
            z.open(z.infolist()[0]).close()
        except RuntimeError as e:
            raise BadPassword(f"[error] wrong password for {os.path.basename(path)}") from e
        yield z


@contextlib.contextmanager
def atomic_zip(out):
    """A zip to write, protected when job.password is set. It is written under another
    name, read back, and renamed once complete: an export that dies half way never
    leaves a .zip that looks good, nor ruins an earlier one."""
    part = os.path.join(os.path.dirname(os.path.abspath(out)), uuid.uuid4().hex[:12] + '.part')
    try:
        with disk_full_guard(os.path.dirname(os.path.abspath(out))):
            if job.password:
                pz = _pyzipper()
                z = pz.AESZipFile(part, 'w', compression=zipfile.ZIP_DEFLATED, encryption=pz.WZ_AES)
                z.setpassword(job.password.encode('utf-8'))
            else:
                z = zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED)
            with z:
                yield z
            verify_zip(part, os.path.basename(out))
            os.replace(part, out)
    finally:
        if os.path.exists(part):
            os.remove(part)


def verify_zip(path, name=None):
    """Read every entry back, which checks its CRC (or its HMAC if protected)."""
    try:
        with open_zip(path) as z:
            for info in z.infolist():
                with z.open(info) as fh:
                    while fh.read(CHUNK):
                        job.check()
    except (zipfile.BadZipFile, zlib.error, EOFError, ValueError) as e:
        sys.exit(f"[error] {name or path} did not read back correctly: {e}")


def add_file(z, full, arcname):
    """ZipFile.write in chunks, so that progress shows and a cancel takes effect."""
    info = getattr(z, 'zipinfo_cls', zipfile.ZipInfo).from_file(full, arcname, strict_timestamps=False)
    info.compress_type = zipfile.ZIP_DEFLATED
    with open(full, 'rb') as src, z.open(info, 'w') as dst:
        while True:
            chunk = src.read(CHUNK)
            if not chunk:
                break
            dst.write(chunk)
            job.advance(len(chunk))


def session_files(jsonl):
    """[(path, name in the bundle)]: the transcript and its sidecar folder."""
    base = os.path.dirname(jsonl)
    out = [(jsonl, os.path.basename(jsonl))]
    for root, _, files in os.walk(os.path.splitext(jsonl)[0]):
        for fn in files:
            full = os.path.join(root, fn)
            out.append((full, os.path.relpath(full, base).replace(os.sep, '/')))
    return out


_UNREADABLE = (OSError, KeyError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error, BadPassword)


def same_files(path, jsonl):
    """Does this bundle list the session's files as they are on disk now, by size and
    date? Needs no password."""
    try:
        with zipfile.ZipFile(path) as z:
            have = {i.filename: (i.file_size, i.date_time) for i in z.infolist() if not i.is_dir()}
        have.pop('meta.json')
        now = {}
        for full, name in session_files(jsonl):
            info = zipfile.ZipInfo.from_file(full, name, strict_timestamps=False)
            # a zip keeps times to the even second
            now[name] = (info.file_size, info.date_time[:5] + (info.date_time[5] // 2 * 2,))
    except _UNREADABLE:
        return False
    return have == now


def same_content(path, jsonl):
    """Does this bundle hold the session's files byte for byte? Reads everything."""
    try:
        with open_zip(path) as z:
            names = {i.filename for i in z.infolist() if not i.is_dir()} - {'meta.json'}
            files = session_files(jsonl)
            if names != {name for _, name in files}:
                return False
            for full, name in files:
                with open(full, 'rb') as a, z.open(name) as b:
                    while True:
                        chunk = a.read(CHUNK)
                        if chunk != b.read(len(chunk) or 1):
                            return False
                        if not chunk:
                            break
                        job.advance(len(chunk))
    except BadPassword:
        raise
    except _UNREADABLE:
        return False
    return True


def read_meta(path):
    """The meta.json of a bundle, or {} if it has none or needs a password not given."""
    try:
        with open_zip(path) as z:
            meta = json.loads(z.read('meta.json').decode('utf-8'))
            return meta if isinstance(meta, dict) else {}
    except _UNREADABLE:
        return {}


def bundle_info(path):
    """What a .zip holds, without unpacking it: {id, title, cwd, size, last (ms),
    encrypted}, or None if it is not a session. A protected one hides its title."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
        main = next(i for i in infos if i.filename.endswith('.jsonl') and '/' not in i.filename)
        encrypted = bool(main.flag_bits & 1)
        last = int(time.mktime(main.date_time + (0, 0, -1)) * 1000)
    except (StopIteration, OverflowError) + _UNREADABLE:
        return None
    meta = read_meta(path)
    return {'id': os.path.splitext(main.filename)[0], 'cloud': bool(meta.get('cloudSessionId')), 'cwd': meta.get('cwd'),
            'encrypted': encrypted, 'last': last,
            'title': meta.get('customTitle') or meta.get('title') or meta.get('aiTitle') or meta.get('firstUserMessage'),
            'size': sum(i.file_size for i in infos)}


def bundle_is_current(path, jsonl, app_store=None):
    """Does this bundle already hold the session exactly as it is on disk now?
    Lets an interrupted export pick up where it stopped."""
    try:
        if zip_is_encrypted(path) != bool(job.password) or not same_files(path, jsonl):
            return False
    except _UNREADABLE:
        return False
    meta = read_meta(path)
    if not meta:
        return False
    rec, _ = find_record_by_cli(os.path.splitext(os.path.basename(jsonl))[0], app_store)
    # a cloud or never listed session has no record to compare the name with
    return not rec or (meta.get('title') == rec.get('title')
                       and bool(meta.get('isArchived')) == bool(rec.get('isArchived')))


def claude_is_running():
    """Is Claude (the desktop app or the CLI) open? False when there is no telling."""
    if os.name == 'nt':
        return 'claude.exe' in _run(['tasklist', '/FO', 'CSV', '/NH', '/FI', 'IMAGENAME eq claude.exe'])[1].lower()
    return any(_run(['pgrep', '-x', name])[0] == 0 for name in ('Claude', 'claude', 'claude-desktop'))


def ask_password(confirm):
    """--password: from CCEI_PASSWORD, else typed. Never taken as an argument, where
    the shell history and the process list would keep it."""
    pw = os.environ.get('CCEI_PASSWORD') or getpass.getpass('Zip password: ')
    if confirm and not os.environ.get('CCEI_PASSWORD') and getpass.getpass('Again: ') != pw:
        sys.exit("[error] the two passwords differ")
    if not pw:
        sys.exit("[error] empty password")
    return pw


@contextlib.contextmanager
def disk_full_guard(dest):
    try:
        yield
    except OSError as e:
        # 112 = ERROR_DISK_FULL, for the calls Windows does not map to ENOSPC
        if e.errno == errno.ENOSPC or getattr(e, 'winerror', None) == 112:
            raise DiskFull(f"[error] the disk is full: {dest}\n"
                           "        Free some space, or export to a folder on another drive.") from e
        raise


def session_size(jsonl):
    """Bytes of the transcript and its sidecar. A listing already gives the sizes on
    Windows; asking file by file took seconds for a few thousand of them."""
    total, folders = os.path.getsize(jsonl), [os.path.splitext(jsonl)[0]]
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:
                for e in entries:
                    if e.is_dir(follow_symlinks=False):
                        folders.append(e.path)
                    else:
                        total += e.stat().st_size
        except OSError:
            pass
    return total


def free_space(folder):
    """Free bytes on the drive of a folder that may not exist yet, or None."""
    p = os.path.abspath(folder)
    while not os.path.isdir(p) and os.path.dirname(p) != p:
        p = os.path.dirname(p)
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def claude_folder_holding(path, claude_home=None, app_store=None):
    """The folder of Claude's own data that path sits in, or None. Bundles do not
    belong there: they mix with live data and fill the drive Claude runs on."""
    def norm(p):
        return os.path.normcase(os.path.realpath(p))
    target = norm(path)
    for d in [os.path.join(default_claude_home(claude_home), 'projects')] + candidate_app_store_bases(app_store):
        if target == norm(d) or target.startswith(norm(d) + os.sep):
            return d
    return None


# how the summary Claude Code opens a compacted conversation with begins
CONTINUED = "This session is being continued from a previous conversation"


def first_user_message(lines, limit=60):
    """The first thing the user actually said -- the last resort for a title,
    before falling back to the folder name (which produces several sessions all
    called ClaudeNode)."""
    for ln in lines:
        try:
            o = json.loads(ln)
        except Exception:
            continue
        if o.get("type") != "user" or o.get("isMeta") or o.get("isCompactSummary"):
            continue
        c = (o.get("message") or {}).get("content")
        if isinstance(c, list):
            c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
        # the summary Claude Code opens a compacted conversation with is not theirs either
        if isinstance(c, str) and c.strip() and not c.lstrip().startswith(("<", CONTINUED)):
            t = " ".join(c.split())
            return t[:limit].rstrip() + ("..." if len(t) > limit else "")
    return None


def do_export(args):
    src = os.path.abspath(args.src)
    if not os.path.isfile(src):
        sys.exit(f"[error] not found: {src}")
    sess_id = os.path.splitext(os.path.basename(src))[0]
    sidecar = os.path.join(os.path.dirname(src), sess_id)
    out = args.out or os.path.join(os.path.dirname(src), f"claude-session-{sess_id}.zip")

    # capture metadata from the app record (display title, cwd, model) -> rides in the bundle
    meta = {"cliSessionId": sess_id,
            "cwd": None,
            "title": None, "titleSource": None,
            "model": None, "effort": None,
            # did the source show this session in the interface? With no app
            # record it exists on disk and appears nowhere. Recreating a record
            # for every one of them fills the destination with sessions the user
            # never saw -- abandoned resume branches above all.
            "hadAppRecord": False, "isArchived": False}

    # titles stored in the transcript itself, in the priority the app uses:
    # the name the user gave beats the automatically generated one
    custom_title = ai_title = first_message = None
    # line by line: transcripts reach hundreds of MB, and holding one whole in
    # memory takes several times that
    with open(src, encoding='utf-8') as fh:
        for ln in fh:
            o = _jline(ln)
            if o is None:
                continue
            if meta["cwd"] is None and o.get("cwd"):
                meta["cwd"] = o["cwd"]
            if first_message is None and o.get("type") == "user":
                first_message = first_user_message([ln])
            if o.get("type") == "custom-title" and o.get("customTitle"):
                custom_title = o["customTitle"]
            elif o.get("type") == "ai-title" and o.get("aiTitle"):
                ai_title = o["aiTitle"]
    meta["customTitle"] = custom_title
    meta["aiTitle"] = ai_title
    meta["firstUserMessage"] = first_message

    rec, _ = find_record_by_cli(sess_id, args.app_store)
    if rec:
        meta.update({"title": rec.get("title"), "titleSource": rec.get("titleSource"),
                     "cwd": rec.get("cwd") or meta["cwd"],
                     "model": rec.get("model"), "effort": rec.get("effort"),
                     "hadAppRecord": True,
                     "isArchived": bool(rec.get("isArchived"))})
    else:
        meta["title"] = custom_title or ai_title

    # export-cloud: the session came from the cloud list, where the user saw it --
    # so it has to show up after import too -- and its name lives only there
    if getattr(args, "from_cloud", False):
        meta["cloudSessionId"] = args.cloud_session_id
        meta["cloudState"] = getattr(args, "cloud_state", None)
        meta["hadAppRecord"] = True
    if getattr(args, "title", None):
        meta["title"] = meta["customTitle"] = args.title
        meta["titleSource"] = "user"

    if args.dry_run:
        print(f"[dry] zip -> {out}\n  + {os.path.basename(src)}  + meta.json (title={meta['title']!r})")
        if os.path.isdir(sidecar):
            print(f"  + {sess_id}/ (sidecar)")
        return
    with atomic_zip(out) as z:
        for full, name in session_files(src):
            add_file(z, full, name)
        z.writestr('meta.json', json.dumps(meta, ensure_ascii=False, indent=2))
    print(f"[ok] bundle: {out}   (title={meta['title']!r})")
    print("     copy this zip to the other machine and run 'import' — title/cwd travel with it.")

# -------------------------------------------------------------- cloud sessions
# A cloud session (claude.ai/code, or "Cloud" in the desktop app) runs on
# Anthropic's servers, so there is no local transcript to export. Claude Code's
# own `claude --teleport <id>` pulls one down and writes the whole conversation
# to a local transcript, which exports like any other. The teleport needs the
# CLI signed in to the claude.ai account that owns the session. Run in print
# mode it checks no repository and switches no branch, so it runs in an empty
# scratch folder and the session is then given the project folder it belongs to.
TELEPORT_MARKER = "This session is being continued from another machine"
CLOUD_ID_RE = re.compile(r'\b(?:session|cse)_[A-Za-z0-9]+')

# what the teleport and the /exit that ends it append after the conversation
_TAIL_TYPES = {'system', 'attachment', 'permission-mode', 'file-history-snapshot',
               'last-prompt', 'atis-latch', 'cost-state', 'session-owner', 'api-request-route', 'tools-used'}
_LOCAL_COMMAND = ('<local-command-caveat>', '<command-name>', '<command-message>',
                  '<local-command-stdout>', '<local-command-stderr>')


def parse_cloud_id(text):
    """session_... (or cse_...) from a bare id or a claude.ai/code URL."""
    m = CLOUD_ID_RE.search(text or '')
    return m.group(0) if m else None


def teleport_env(environ=None):
    """The environment for the teleport, and whether it had to be cleaned.

    Run from inside a Claude Code session (an agent using this tool, a terminal
    in the desktop app), the child inherits that session's markers --
    CLAUDE_CODE_CHILD_SESSION alone turns transcript saving off, which leaves
    nothing to export. Outside one, the environment goes through untouched."""
    env = dict(os.environ if environ is None else environ)
    if not any(k in env for k in ('CLAUDECODE', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_ENTRYPOINT')):
        return env, False
    for k in list(env):
        if k.startswith('CLAUDE_CODE_') or k in ('CLAUDECODE', 'CLAUDE_PID', 'CLAUDE_EFFORT',
                                                  'CLAUDE_AGENT_SDK_VERSION', 'ANTHROPIC_BASE_URL'):
            del env[k]
    return env, True


def _run(cmd, cwd=None, env=None, merge_stderr=False, timeout=None):
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
                           text=True, encoding='utf-8', errors='replace', timeout=timeout,
                           # the windowed program has no console: each command would flash one
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except OSError as e:
        return 127, str(e)
    except subprocess.TimeoutExpired:
        return 124, f"no answer after {timeout} s"
    return r.returncode, (r.stdout or '').strip()


def find_claude_cli(app_store=None):
    """The Claude Code CLI: `claude` on PATH, else the one the desktop app ships
    next to its claude-code-sessions folder (claude-code/<version>/claude, or one folder
    deeper: claude-code/<version>/<build>/claude), so a
    desktop-only user does not have to install anything. Newest version wins."""
    on_path = shutil.which('claude')
    if on_path:
        return on_path
    exe = 'claude.exe' if os.name == 'nt' else 'claude'

    def version(p):
        v = os.path.relpath(p, root_of[p]).split(os.sep)[0]
        return tuple(int(x) if x.isdigit() else 0 for x in re.split(r'[.\-]', v)), os.path.getmtime(p)
    found, root_of = [], {}
    for base in candidate_app_store_bases(app_store):
        root = os.path.join(os.path.dirname(base), 'claude-code')
        for p in glob.glob(os.path.join(root, '*', exe)) + glob.glob(os.path.join(root, '*', '*', exe)):
            if os.path.isfile(p):
                found.append(p)
                root_of[p] = root
    return max(found, key=version) if found else None


def _jline(ln):
    try:
        o = json.loads(ln)
    except Exception:
        return None
    return o if isinstance(o, dict) else None


def _text(o):
    c = (o.get('message') or {}).get('content')
    if isinstance(c, list):
        c = ''.join(x.get('text', '') for x in c if isinstance(x, dict))
    return c if isinstance(c, str) else ''


def teleport_split(lines):
    """Where the teleport starts in a transcript.

    Returns (marker_index, history, tail_is_noise): history counts the user and
    assistant entries before the marker, i.e. the conversation that came down
    from the cloud; tail_is_noise says nothing but the teleport's own notices
    and the closing /exit follow it."""
    idx = None
    for i, ln in enumerate(lines):
        o = _jline(ln)
        if o and o.get('type') == 'user' and _text(o).startswith(TELEPORT_MARKER):
            idx = i
    if idx is None:
        return None, 0, False
    history = sum(1 for ln in lines[:idx] if (_jline(ln) or {}).get('type') in ('user', 'assistant'))
    for ln in lines[idx + 1:]:
        o = _jline(ln)
        if o is None or o.get('type') in _TAIL_TYPES:
            continue
        if o.get('type') == 'user' and _text(o).lstrip().startswith(_LOCAL_COMMAND):
            continue
        return idx, history, False
    return idx, history, True


def find_teleported_transcript(folders, before):
    """The transcript the teleport just wrote: new in one of the project folders
    and carrying the marker. Newest first, in case of retries."""
    new = [f for d in folders for f in glob.glob(os.path.join(d, '*.jsonl')) if f not in before]
    for f in sorted(new, key=os.path.getmtime, reverse=True):
        with open(f, encoding='utf-8', errors='replace') as fh:
            if any(TELEPORT_MARKER in ln for ln in fh):
                return f
    return None


def cloud_cli(claude_bin=None, app_store=None):
    """(claude, env, status) ready to teleport, or exit saying what is missing."""
    claude = claude_bin or find_claude_cli(app_store)
    if not claude:
        sys.exit("[error] Claude Code CLI not found (not on PATH, and no copy shipped with the desktop app);\n"
                 "        install it, or pass --claude-bin")
    env, cleaned = teleport_env()
    if cleaned:
        print("[info] running inside a Claude Code session: its environment markers are kept away from the teleport")
    rc, out = _run([claude, 'auth', 'status'], env=env)
    status = _jline(out) or {}
    if not status.get('loggedIn') or status.get('authMethod') != 'claude.ai':
        sys.exit("[error] the CLI has to be signed in with the claude.ai account that owns the session:\n"
                 f"        run `\"{claude}\" auth login` in a terminal (an API key is not enough for --teleport)")
    return claude, env, status


def _swap_path(line, old_paths, new):
    """Replace a folder path inside a transcript line (paths sit JSON-escaped there).

    Longest first: a scratch folder and its resolved path can contain one another
    (/var/x inside /private/var/x), and replacing the shorter one first would
    leave the longer one half rewritten."""
    for old in sorted({p for p in old_paths if p and p != new}, key=len, reverse=True):
        line = line.replace(jesc(old), jesc(new))
    return line


def checkout_problem(repo):
    """Why --interactive cannot run in this folder: 'none' (not a git checkout),
    'dirty' (uncommitted changes), or None when it can."""
    if _run(['git', 'rev-parse', '--show-toplevel'], cwd=repo)[0] != 0:
        return 'none'
    return 'dirty' if _run(['git', 'status', '--porcelain'], cwd=repo)[1] else None


def _teleport_in_checkout(cloud_id, repo, claude, env, new_console=False):
    """--interactive: the teleport in the user's terminal, inside a clean checkout
    of the session's repository, which is put back on its branch afterwards."""
    problem = checkout_problem(repo)
    if problem == 'none':
        sys.exit(f"[error] {repo} is not a git checkout; --interactive needs a checkout of the session's repository")
    if problem == 'dirty':
        sys.exit(f"[error] {repo} has uncommitted changes; commit or stash them first (the teleport switches branches)")
    _, branch = _run(['git', 'branch', '--show-current'], cwd=repo)
    _, head = _run(['git', 'rev-parse', 'HEAD'], cwd=repo)
    print(f"[..] opening {cloud_id or 'the list of cloud sessions'} with `claude --teleport`.")
    print("     When it says 'Session resumed', type /exit to come back here.")
    # a window has no terminal to lend, so on Windows the CLI gets one of its own
    own = {'creationflags': subprocess.CREATE_NEW_CONSOLE} if sys.platform == 'win32' and new_console else {}
    subprocess.call([claude, '--teleport'] + ([cloud_id] if cloud_id else []), cwd=repo, env=env, **own)
    _, now = _run(['git', 'branch', '--show-current'], cwd=repo)
    _, now_head = _run(['git', 'rev-parse', 'HEAD'], cwd=repo)
    if now != branch or (not branch and now_head != head):
        target = branch or head
        if not _run(['git', 'status', '--porcelain'], cwd=repo)[1] and \
                _run(['git', 'checkout', '-q', target], cwd=repo)[0] == 0:
            print(f"[ok] checkout back on {branch or head[:12]} (the teleport had moved it to {now or now_head[:12]})")
        else:
            print(f"[warn] the checkout stayed on {now or now_head[:12]}; switch back with: git checkout {target}")


# what surrounds the person's words in a cloud transcript
_WRAPPING = re.compile(r'<(session-context|system-reminder|system-note|tools-used-before-summary|'
                       r'local-command-\w+|command-\w+)\b[^>]*>.*?</\1>', re.S)
_PROJECT_NAME = re.compile(r'<project\b[^>]*\bname="([^"]+)"|^Project: "([^"\n]+)"', re.M)
_WAKE_MESSAGE = re.compile(r'<message\b([^>]*)>(.*?)</message>', re.S)


def _asked_in_wake(text):
    """What a person (or the session that opened a thread) asked in a <wake>. The rest
    of it is history, progress reports and instructions of the harness."""
    for attrs, body in _WAKE_MESSAGE.findall(text):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', attrs))
        if attrs.get('trigger') != 'true' or body.startswith('Pressed the button'):
            continue
        label, _, rest = body.partition(': ')
        if attrs.get('from') == 'human' or attrs.get('from') == 'agent' and attrs.get('role') == 'initiator':
            yield body
        elif attrs.get('from') == 'system' and label in ('question', 'thread title'):
            yield rest


def cloud_session_name(lines):
    """'Project – request', either alone, or None."""
    return ' – '.join(filter(None, cloud_session_parts(lines))) or None


def cloud_session_parts(lines):
    """(project, name) of a cloud session, the name from what it was first asked;
    each can be None.

    The title shown in the app is not in the transcript. A session started by a
    project gets its messages wrapped in a <wake>, with the project's name.
    Very short messages ("yes") are only used when there is nothing better."""
    project, asked = None, []
    for ln in lines:
        if '"user"' not in ln:
            continue
        try:
            o = json.loads(ln)
            content = o['message']['content'] if o.get('type') == 'user' else None
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        parts = [content] if isinstance(content, str) else [
            b.get('text') or '' for b in content or [] if isinstance(b, dict) and b.get('type') == 'text']
        for text in parts:
            m = None if project else _PROJECT_NAME.search(text)
            if m:
                project = html.unescape(m.group(1) or m.group(2))
            text = _WRAPPING.sub(' ', text)
            if '<wake' in text:
                found = list(_asked_in_wake(text))
            elif o.get('isMeta') or text.lstrip().startswith(('<', 'This session is being continued', '[Request inter')):
                found = []
            else:
                found = [text]
            for t in found:
                t = ' '.join(html.unescape(t).split())
                if t:
                    asked.append(t)
        if any(len(t.split()) > 3 for t in asked):
            break
    best = next((t for t in asked if len(t.split()) > 3), asked[0] if asked else '')
    if len(best) > 70:
        best = best[:70].rsplit(' ', 1)[0] + '…'
    return project, best or None


NEEDS_CHECKOUT = re.compile(r'from a checkout of ([\w.-]+/[\w.-]+?)[.\s]*$', re.M)


def _teleport_unattended(cloud_id, run_dir, claude, env):
    """(exit code, output) of the teleport in print mode, which needs no terminal: the
    transcript is written, and the prompt goes to /exit, which print mode does not
    run -- so no model turn.

    Newer versions of Claude Code (seen with 2.1.358) refuse to run outside a
    checkout of the session's repository, and name it: then a shallow clone in the
    scratch folder serves, and the user's own checkout is still left alone."""
    cmd = [claude, '-p', '/exit', '--teleport', cloud_id]
    rc, said = _run(cmd, cwd=run_dir, env=env, merge_stderr=True, timeout=600)
    m = NEEDS_CHECKOUT.search(said) if rc else None
    if not m:
        return rc, said
    repo = m.group(1)
    print(f"[..] it needs a checkout of {repo}: cloning one into the scratch folder ...")
    rc, why = _run(['git', 'clone', '-q', '--depth', '1', f'https://github.com/{repo}.git', '.'], cwd=run_dir,
                   env={**env, 'GIT_TERMINAL_PROMPT': '0'}, merge_stderr=True, timeout=600)
    if rc:
        return rc, f"{said}\nand cloning {repo} did not work:\n{why}"
    # print mode asks nobody whether to trust the folder, so keep the settings
    # that came with the clone (hooks above all) from being applied
    return _run(cmd[:1] + ['--setting-sources', 'user'] + cmd[1:], cwd=run_dir, env=env, merge_stderr=True, timeout=600)


def _remove_scratch(path):
    """rmtree that also takes git's read-only files, which Windows refuses to delete."""
    def writable(func, p, _):
        try:
            os.chmod(p, 0o700)
            func(p)
        except OSError:
            pass
    for _ in range(10):                 # a process that just ended may hold it a moment longer
        shutil.rmtree(path, onerror=writable)
        if not os.path.exists(path):
            break
        time.sleep(0.3)


def _synthetic(o):
    """An answer Claude Code wrote itself, such as the "No response requested." it adds
    when a teleport finds the last turn unanswered."""
    return (o.get('message') or {}).get('model') == '<synthetic>'


def cloud_state(lines):
    """A mark of the conversation as it came down: the same one means nothing was said
    since. The rest of a teleported transcript differs each time."""
    said = [o.get('uuid') for o in map(_jline, lines)
            if o and o.get('type') in ('user', 'assistant') and not o.get('isMeta') and not _synthetic(o)]
    return hashlib.sha256(' '.join(map(str, said)).encode()).hexdigest()


def cloud_bundles(folder):
    """{cloud session id: its .zip} for the cloud sessions already saved in a folder."""
    found = {}
    for path in sorted(glob.glob(os.path.join(glob.escape(folder), '*.zip'))):
        cid = read_meta(path).get('cloudSessionId')
        if cid:
            found.setdefault(cid, path)
    return found


def export_cloud(cloud_id, cwd, out, cli, title=None, claude_home=None, app_store=None,
                 interactive=False, keep_tail=False, new_console=False, name_only=False):
    """Pull a cloud session down and bundle it as a session of `cwd`.

    Unattended (the default) the teleport runs in print mode inside an empty
    scratch folder, so nothing of the user's is touched; the scratch folder's path
    is then swapped for cwd, and what the CLI kept about it is removed. With
    `interactive` it runs in cwd itself, and the local copy stays there to be
    resumed; without a cloud_id the CLI then offers its own list to choose from.
    Without a title, the session is named after what it was first asked. With
    `name_only` nothing is bundled, and (project, name) is returned.
    Returns (local session id, messages that came down)."""
    claude, env, status = cli
    projects = status.get('projectsDirectory') or os.path.join(default_claude_home(claude_home), 'projects')
    run_dir = cwd if interactive else tempfile.mkdtemp(prefix='cse-teleport-')
    runs = sorted({run_dir, os.path.realpath(run_dir)})
    folders = sorted({os.path.join(projects, enc_project(p)) for p in runs})
    existed = {d for d in folders if os.path.isdir(d)}
    before = {f for d in folders for f in glob.glob(os.path.join(d, '*.jsonl'))}
    work = tempfile.mkdtemp(prefix='cse-cloud-')
    try:
        if interactive:
            _teleport_in_checkout(cloud_id, cwd, claude, env, new_console)
        else:
            print(f"[..] pulling {cloud_id} down with `claude --teleport` ...")
            rc, said = _teleport_unattended(cloud_id, run_dir, claude, env)
            said = '\n'.join(ln for ln in said.splitlines() if "/exit isn't available" not in ln).strip()
            if rc != 0:
                sys.exit(f"[error] the teleport of {cloud_id} failed"
                         + (f":\n{said}" if said else f" (exit code {rc})")
                         + ("\n        Claude Code leaves that decision to you: do it in your own checkout of the "
                            "repository,\n        then export the session from there with --interactive."
                            if "wasn't checked out" in said else
                            "" if "Remote Control" in said else
                            "\n        Is the CLI signed in to the account that owns the session?"))
            if said:
                print("     " + said.replace('\n', '\n     '))

        src = find_teleported_transcript(folders, before)
        if not src:
            sys.exit(f"[error] the teleport of {cloud_id or 'a cloud session'} wrote no transcript"
                     + (" -- let it finish loading ('Session resumed') before /exit." if interactive else "."))
        with open(src, encoding='utf-8') as fh:
            lines = fh.readlines()
        idx, history, tail_is_noise = teleport_split(lines)
        if not history:
            sys.exit(f"[error] the teleported copy of {cloud_id or 'the session'} holds no conversation.\n"
                     "        This can happen when the session did not run in Anthropic's cloud -- for example on a\n"
                     "        computer serving Remote Control. Export it on the computer it ran on instead.")
        if tail_is_noise and not keep_tail:
            # the bundle holds the cloud conversation, not the teleport's notices
            # and the /exit that closed it
            lines = lines[:idx]
            if lines and _synthetic(_jline(lines[-1]) or {}):
                lines.pop()
        if name_only:
            return cloud_session_parts(lines)
        title, state = title or cloud_session_name(lines), cloud_state(lines)
        have = read_meta(out) if os.path.isfile(out) else {}
        if (cloud_id and have.get('cloudSessionId') == cloud_id and have.get('cloudState') == state
                and have.get('title') == title and have.get('cwd') == cwd
                and zip_is_encrypted(out) == bool(job.password)):
            print("[skip] already exported and unchanged")
            return have['cliSessionId'], history
        if not interactive:
            lines = [_swap_path(ln, runs, cwd) for ln in lines]
        sess_id = os.path.splitext(os.path.basename(src))[0]
        export_src = os.path.join(work, sess_id + '.jsonl')
        with open(export_src, 'w', encoding='utf-8', newline='\n') as fh:
            fh.writelines(lines)
        said_at = [s for s in ((_jline(ln) or {}).get('timestamp') for ln in lines) if isinstance(s, str)]
        try:        # the date of the conversation, not of the download
            at = calendar.timegm(time.strptime(max(said_at)[:19], '%Y-%m-%dT%H:%M:%S'))
            os.utime(export_src, (at, at))
        except ValueError:
            pass
        sidecar = os.path.join(os.path.dirname(src), sess_id)
        if os.path.isdir(sidecar):
            shutil.copytree(sidecar, os.path.join(work, sess_id))
        print(f"[ok] teleported: {history} message(s) from the cloud, as a session of {cwd}")
        if interactive:
            print(f"     (the local copy stays; continue it here with: claude --resume {sess_id})")
        do_export(argparse.Namespace(src=export_src, out=out, app_store=app_store, dry_run=False,
                                     title=title, cloud_session_id=cloud_id, cloud_state=state,
                                     from_cloud=True))
        return sess_id, history
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if not interactive:
            _remove_scratch(run_dir)
            for d in folders:
                if d not in existed:
                    shutil.rmtree(d, ignore_errors=True)


def do_export_cloud(args):
    cloud_id = parse_cloud_id(args.session)
    if not cloud_id and (args.session or not args.interactive):
        sys.exit("[error] pass the cloud session id (session_...) or its claude.ai/code URL "
                 "(or only --interactive, to choose from Claude Code's own list)")
    cwd = os.path.abspath(os.path.expanduser(args.cwd or os.getcwd()))
    cli = cloud_cli(args.claude_bin, args.app_store)
    if args.dry_run:
        print(f"[dry] would run `{cli[0]} --teleport {cloud_id or ''}` in "
              + (cwd if args.interactive else "an empty scratch folder")
              + f", and bundle it as a session of {cwd}")
        return
    out = os.path.abspath(args.out or f"claude-session-{cloud_id or 'cloud'}.zip")
    export_cloud(cloud_id, cwd, out, cli, title=args.title, claude_home=args.claude_home,
                 app_store=args.app_store, interactive=args.interactive, keep_tail=args.keep_teleport_tail,
                 new_console=getattr(args, 'new_console', False))

# ---------------------------------------------------------------------- import
class Source:
    """What to import: a bundle .zip, or a raw .jsonl with its sidecar beside it.

    Read as a stream. Unpacking a bundle to the temp folder first needed the room
    twice, and holding a transcript in memory takes several times its size."""

    def __init__(self, src, z=None):
        self.zip, self.meta = z, {}
        if z is None:
            self.files = {name: full for full, name in session_files(os.path.abspath(src))}
            self.name = os.path.basename(src)
            self.size = session_size(os.path.abspath(src))
        else:
            infos = {i.filename: i for i in z.infolist() if not i.is_dir()}
            jsonls = [n for n in infos if n.endswith('.jsonl') and '/' not in n]
            if not jsonls:
                sys.exit("[error] zip contains no .jsonl")
            self.name = jsonls[0]
            if 'meta.json' in infos:
                try:
                    self.meta = json.loads(z.read('meta.json').decode('utf-8'))
                except ValueError:
                    pass
            prefix = os.path.splitext(self.name)[0] + '/'
            self.files = {n: i for n, i in infos.items() if n == self.name or n.startswith(prefix)}
            self.size = sum(i.file_size for i in self.files.values())
        self.sid = os.path.splitext(self.name)[0]
        self.sidecar = [n for n in self.files if n != self.name]

    def open(self, name):
        return self.zip.open(self.files[name]) if self.zip else open(self.files[name], 'rb')

    def lines(self, progress=False):
        with self.open(self.name) as fh:
            for raw in fh:
                if progress:
                    job.advance(len(raw))
                yield raw.decode('utf-8')


@contextlib.contextmanager
def open_source(src):
    if src.lower().endswith('.zip'):
        with open_zip(src) as z:
            yield Source(src, z)
    elif os.path.isfile(src):
        yield Source(src)
    else:
        sys.exit(f"[error] not found: {src}")


def bundle_size(path):
    """Bytes a bundle takes once imported (0 if it cannot be read)."""
    try:
        with zipfile.ZipFile(path) as z:
            return sum(i.file_size for i in z.infolist())
    except (OSError, zipfile.BadZipFile):
        return 0


def require_space(folder, need):
    """Refuse before writing anything, instead of stopping half way."""
    free = free_space(folder)
    if free is not None and need > free:
        raise DiskFull(f"[error] not enough room in {folder}: {need / 1e9:.2f} GB needed, "
                       f"{free / 1e9:.2f} GB free. Nothing was written.")

def local_version(home):
    """Read the 'version' field from any existing local session (for --bump-version)."""
    proj = os.path.join(home, 'projects')
    if not os.path.isdir(proj):
        return None
    for d in os.listdir(proj):
        dd = os.path.join(proj, d)
        if not os.path.isdir(dd):
            continue
        for f in os.listdir(dd):
            if f.endswith('.jsonl'):
                try:
                    with open(os.path.join(dd, f), encoding='utf-8') as fh:
                        for ln in fh:
                            o = json.loads(ln)
                            if isinstance(o, dict) and o.get('version'):
                                return o['version']
                except Exception:
                    pass
    return None

def _first_uuid(lines):
    return next((o['uuid'] for o in map(_jline, itertools.islice(lines, 200)) if o and o.get('uuid')), None)


def find_copy(source, home):
    """A transcript of this computer that already holds everything the bundle does, or
    None. An import gets a new id, so the id does not tell; the messages keep theirs."""
    first = _first_uuid(source.lines())
    if not first:
        return None
    candidates = []
    for path in glob.glob(os.path.join(glob.escape(home), 'projects', '*', '*.jsonl')):
        try:
            with open(path, encoding='utf-8', errors='replace') as fh:
                if _first_uuid(fh) == first:
                    candidates.append(path)
        except OSError:
            pass
    if not candidates:
        return None
    last = first
    for ln in source.lines():
        if '"uuid"' in ln:
            last = (_jline(ln) or {}).get('uuid') or last
    for path in candidates:
        with open(path, encoding='utf-8', errors='replace') as fh:
            if any(last in ln and (_jline(ln) or {}).get('uuid') == last for ln in fh):
                return path
    return None


def do_import(args):
    """Returns False when the session was skipped because it is already here."""
    home = os.path.abspath(os.path.expanduser(args.claude_home or os.path.join(os.path.expanduser('~'), '.claude')))

    with open_source(args.src) as source:
        meta = source.meta
        old_cwd = detect_old_cwd(source.lines())
        # target cwd: --target-cwd, else the cwd that came in the bundle (meta), else the jsonl's
        target_cwd = args.target_cwd or meta.get('cwd') or old_cwd
        if not target_cwd:
            sys.exit("[error] no --target-cwd and no cwd in the bundle — pass --target-cwd")
        if not args.target_cwd:
            print(f"[info] --target-cwd not given; using source cwd: {target_cwd}")

        # the file name, not the sessionId inside: a fork's first lines still carry
        # the id of the session it came from, and going by those lands every fork
        # of a session on one file, each overwriting the last
        old_sid = source.sid
        if getattr(args, 'skip_existing', False):
            copy = find_copy(source, home)
            if copy:
                print(f"[skip] already on this computer: {copy}")
                job.advance(source.size)
                return False
        # keep_free_id: the same id again, unless a session here has it. What was
        # taken off this computer comes back as itself, pins included
        keep = args.keep_id or (getattr(args, 'keep_free_id', False) and not glob.glob(
            os.path.join(glob.escape(home), 'projects', '*', old_sid + '.jsonl')))
        new_sid = old_sid if keep else str(uuid.uuid4())

        bump = local_version(home) if args.bump_version else None

        # deep path-rewrite map (rewrite the old cwd inside string content)
        rewrites = []
        if not args.keep_paths and old_cwd and old_cwd != target_cwd:
            rewrites.append((jesc(old_cwd), jesc(target_cwd)))                       # backslash form
            rewrites.append((jesc(old_cwd.replace('\\', '/')), jesc(target_cwd)))    # forward-slash form

        prompts = []  # for history.jsonl
        # the same session in the same place: as it was, to the letter. Below, every
        # folder it went through would become the project's
        as_is = (keep and getattr(args, 'keep_free_id', False) and target_cwd == meta.get('cwd')
                 and not (bump or args.title_suffix or args.with_history or args.git_branch is not None))

        def converted():
            for ln in source.lines(progress=True):
                raw = ln.rstrip('\r\n')
                if as_is:
                    yield raw
                    continue
                if not raw.strip():
                    continue
                try:
                    o = json.loads(raw)
                except Exception:
                    yield raw  # pass through untouched if not JSON
                    continue
                if isinstance(o, dict):
                    if 'cwd' in o:
                        o['cwd'] = target_cwd
                    if 'sessionId' in o:
                        o['sessionId'] = new_sid
                    if bump and 'version' in o:
                        o['version'] = bump
                    if args.git_branch is not None and 'gitBranch' in o:
                        o['gitBranch'] = args.git_branch
                    if args.title_suffix and o.get('type') == 'ai-title' and o.get('aiTitle'):
                        o['aiTitle'] = o['aiTitle'] + args.title_suffix
                    # collect user prompts for history.jsonl
                    if args.with_history and o.get('type') == 'user':
                        msg = o.get('message') or {}
                        c = msg.get('content') if isinstance(msg, dict) else None
                        if isinstance(c, str) and c.strip():
                            prompts.append(c)
                        elif isinstance(c, list):
                            for p in c:
                                if isinstance(p, dict) and p.get('type') == 'text' and p.get('text'):
                                    prompts.append(p['text'])
                s = json.dumps(o, ensure_ascii=False, separators=(',', ':'))
                for a, b in rewrites:
                    s = s.replace(a, b)
                yield s

        dest_dir = os.path.join(home, 'projects', enc_project(target_cwd))
        dest_jsonl = os.path.join(dest_dir, f"{new_sid}.jsonl")
        sidecar = [] if args.no_sidecar else source.sidecar

        print("======== import plan ========")
        print(f" source jsonl : {source.name}")
        print(f" old cwd      : {old_cwd}")
        print(f" new cwd      : {target_cwd}")
        print(f" sessionId    : {old_sid}" + ("  (kept)" if keep else f"  ->  {new_sid}  (new)"))
        print(f" dest folder  : {dest_dir}")
        print(f" dest file    : {dest_jsonl}")
        print(f" size         : {source.size / 1e6:.1f} MB")
        if bump:
            print(f" version      : -> {bump}")
        if rewrites:
            print(f" rewrite      : {old_cwd}  ->  {target_cwd}  (in content)")
        if sidecar:
            print(f" sidecar      : {source.sid}/  ->  {new_sid}/")
        print("=============================")

        if args.dry_run:
            print("[dry-run] nothing written.")
            return

        require_space(home, source.size)
        if os.path.exists(dest_jsonl) and args.keep_id:
            print(f"[warn] {dest_jsonl} already exists — overwriting (drop --keep-id to mint a new id).")

        # both pieces are staged on the same drive and moved in complete, so a full
        # disk or a cancel leaves the destination as it was (and the stage's short
        # path does not add to Windows' 260 character limit)
        dest_sidecar = os.path.join(dest_dir, new_sid)
        stage = os.path.join(home, '.import-' + uuid.uuid4().hex[:8])
        part_jsonl, part_sidecar = os.path.join(stage, 't'), os.path.join(stage, 's')
        try:
            with disk_full_guard(dest_dir):
                os.makedirs(part_sidecar)
                n_lines = 0
                with open(part_jsonl, 'w', encoding='utf-8', newline='\n') as fh:
                    for s in converted():
                        fh.write(s + '\n')
                        n_lines += 1
                for name in sidecar:
                    full = os.path.abspath(os.path.join(part_sidecar, *name.split('/')[1:]))
                    if not full.startswith(os.path.abspath(part_sidecar) + os.sep):
                        sys.exit(f"[error] unsafe path in the bundle: {name}")
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    with source.open(name) as src_fh, open(full, 'wb') as fh:
                        while True:
                            chunk = src_fh.read(CHUNK)
                            if not chunk:
                                break
                            fh.write(chunk)
                            job.advance(len(chunk))
                os.makedirs(dest_dir, exist_ok=True)
                if sidecar:
                    if os.path.isdir(dest_sidecar):
                        shutil.rmtree(dest_sidecar)
                    os.replace(part_sidecar, dest_sidecar)
                os.replace(part_jsonl, dest_jsonl)
        finally:
            shutil.rmtree(stage, ignore_errors=True)

        if args.with_history and prompts:
            hist = os.path.join(home, 'history.jsonl')
            base_ts = 1700000000000
            with open(hist, 'a', encoding='utf-8', newline='\n') as fh:
                for i, p in enumerate(prompts):
                    rec = {"display": p, "pastedContents": {}, "timestamp": base_ts + i,
                           "project": target_cwd, "sessionId": new_sid}
                    fh.write(json.dumps(rec, ensure_ascii=False) + '\n')

        # ---- PIECE 2: the desktop app index record (gives the session a title + listing) ----
        if not args.no_app_index:
            # mirror the source's visibility: a session with no record there did
            # not appear in the interface, and creating one here would invent a
            # session the user never saw. --index-all forces the opposite.
            visible = meta.get("hadAppRecord", True) or args.index_all
            if not visible:
                print("[skip] app record: no record at the source, "
                      "stays on disk only (--index-all lists it anyway)")
            else:
                base, rec_dir, template = find_record_dir(args.app_store)
                if not template:
                    # fresh install: there is nothing to clone. Signing in has
                    # already created the account folder, which is the one thing
                    # we cannot invent -- build the record from scratch in it.
                    base, rec_dir = find_account_dir(args.app_store)
                if not rec_dir:
                    print("[warn] no signed-in account found. Bases searched:")
                    for b in candidate_app_store_bases(args.app_store):
                        print("        " + b)
                    print("       open the app and sign in (that creates the")
                    print("       account folder), then re-run import.")
                else:
                    # the name the user gave beats the generated one; only then
                    # the first message; the folder name is the last resort,
                    # because it produces several sessions called ClaudeNode.
                    title = (args.title or meta.get("customTitle")
                             or meta.get("title") or meta.get("aiTitle")
                             or meta.get("firstUserMessage")
                             or first_user_message(source.lines())
                             or os.path.basename(target_cwd.rstrip(chr(92) + "/")))
                    if args.title or meta.get("customTitle"):
                        src_choice = "user"
                    else:
                        src_choice = meta.get("titleSource") or "auto"
                    rec = write_app_index(base, template, new_sid, target_cwd,
                                          title, src_choice, args.dry_run,
                                          rec_dir=rec_dir,
                                          archived=bool(meta.get("isArchived")))
                    print(f"[ok] app record : {rec}")

        print(f"[ok] installed  : {dest_jsonl}  ({n_lines} lines)")
        print("     >>> Relaunch Claude (Quit + reopen) — the session shows up in the project's Recents.")
        return True

def do_list_cloud(args):
    import cloud_traces
    saved = {}
    for page in args.page:
        saved.update(cloud_traces.read_saved_page(page))
    rows = cloud_traces.find_cloud_sessions(args.app_store, saved)
    print(f"{len(rows)} cloud session(s) seen in the desktop app on this computer"
          + (" or in the saved pages:\n" if saved else " (any never opened here is missing):\n"))
    for r in rows:
        when = time.strftime('%Y-%m-%d', time.localtime(r['last'] / 1000)) if r['last'] else '-'
        print(f"{when:10}  {r['title'] or '(untitled)'}  {r['repo'] or ''}\n            https://claude.ai/code/{r['id']}")


def do_list(args):
    rows = list_sessions(args.claude_home, args.app_store, include_archived=args.all)
    if not rows:
        print("No sessions found.")
        return
    print(f"{len(rows)} session(s):\n")
    for i, r in enumerate(rows, 1):
        print(f"{i:3}. {r['title']}")
        print(f"     {r['cwd']}")
        print(f"     {r['jsonl']}")

def main():
    ap = argparse.ArgumentParser(
        description="Port Claude Code .jsonl sessions between installs, machines, accounts and builds.")
    sub = ap.add_subparsers(dest='cmd', required=True)

    pl = sub.add_parser('list', help='list local sessions (title + transcript path)')
    pl.add_argument('--claude-home', help='.claude root (default ~/.claude)')
    pl.add_argument('--app-store', default=None, help='claude-code-sessions folder (default: auto)')
    pl.add_argument('--all', action='store_true', help='include archived sessions')
    pl.set_defaults(func=do_list)

    pk = sub.add_parser('list-cloud', help='list the cloud sessions the desktop app has shown on this computer')
    pk.add_argument('--app-store', default=None, help='claude-code-sessions folder (default: auto)')
    pk.add_argument('--page', action='append', default=[], metavar='FILE',
                    help='also read a claude.ai/code page saved in a browser (repeatable)')
    pk.set_defaults(func=do_list_cloud)

    pe = sub.add_parser('export', help='bundle session + sidecar + meta(title/cwd) into a zip')
    pe.add_argument('--src', required=True, help='path to the source .jsonl')
    pe.add_argument('--out', help='output zip path')
    pe.add_argument('--app-store', default=None, help='source claude-code-sessions folder (default: auto)')
    pe.add_argument('--dry-run', action='store_true')
    pe.set_defaults(func=do_export)

    pc = sub.add_parser('export-cloud',
                        help='pull a cloud session down with `claude --teleport`, then export it like a local one')
    pc.add_argument('session', nargs='?', default=None,
                    help='cloud session id (session_...) or its claude.ai/code URL; with --interactive it can '
                         "be left out, to choose from Claude Code's own list")
    pc.add_argument('--cwd', default=None,
                    help='project folder the session belongs to (default: current folder); nothing in it '
                         'is touched, except with --interactive, where it must be a clean checkout of '
                         "the session's repository")
    pc.add_argument('--out', help='output zip path (default: ./claude-session-<cloud id>.zip)')
    pc.add_argument('--title', default=None,
                    help='sidebar title after import (the cloud name is not in the transcript)')
    pc.add_argument('--claude-bin', default=None, help='Claude Code CLI to run (default: `claude` on PATH)')
    pc.add_argument('--claude-home', help='.claude root, if the CLI does not report it (default ~/.claude)')
    pc.add_argument('--app-store', default=None, help='claude-code-sessions folder (default: auto)')
    pc.add_argument('--keep-teleport-tail', action='store_true',
                    help="keep the teleport's notices and the closing /exit in the bundle")
    pc.add_argument('--interactive', action='store_true',
                    help='open the teleport in the terminal and /exit it yourself (default: runs unattended)')
    pc.add_argument('--dry-run', action='store_true', help='check everything, run nothing')
    pc.set_defaults(func=do_export_cloud)

    pi = sub.add_parser('import', help='retarget the cwd and install (jsonl + app record)')
    pi.add_argument('--src', required=True, help='.zip (from export) or a raw .jsonl')
    pi.add_argument('--target-cwd', default=None, help='project path on the target (default: cwd from the bundle)')
    pi.add_argument('--claude-home', help='target .claude root (default ~/.claude)')
    pi.add_argument('--skip-existing', action='store_true',
                    help='do nothing if this computer already holds the whole conversation')
    pi.add_argument('--keep-id', action='store_true', help='keep the original sessionId (default: mint a new one)')
    pi.add_argument('--keep-paths', action='store_true', help='do not rewrite the old cwd inside content')
    pi.add_argument('--git-branch', default=None, help='override gitBranch')
    pi.add_argument('--title-suffix', default=None, help="suffix the jsonl's internal ai-title")
    pi.add_argument('--title', default=None, help='sidebar title (app record, titleSource=user)')
    pi.add_argument('--app-store', default=None, help='claude-code-sessions folder (default: auto per OS)')
    pi.add_argument('--no-app-index', action='store_true', help='do not create the app record (jsonl only)')
    pi.add_argument('--index-all', action='store_true',
                     help='also create a record for sessions that did not show up in the source interface')
    pi.add_argument('--bump-version', action='store_true', help='set version to that of a local session')
    pi.add_argument('--no-sidecar', action='store_true', help='do not copy the sidecar folder')
    pi.add_argument('--with-history', action='store_true', help='register prompts in history.jsonl')
    pi.add_argument('--dry-run', action='store_true')
    pi.set_defaults(func=do_import)

    for p in (pe, pc, pi):
        p.add_argument('--password', action='store_true',
                       help='protect the zip / open a protected one (asked for, or from CCEI_PASSWORD; '
                            'needs: pip install pyzipper)')
    args = ap.parse_args()
    if getattr(args, 'password', False):
        job.password = ask_password(confirm=args.cmd != 'import')
    args.func(args)

if __name__ == '__main__':
    main()
