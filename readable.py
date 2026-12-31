"""
A conversation as a web page: what was said, to read again or to share without Claude.

The page is one file with no script and nothing to load: the images of the messages are
in it. Tools show as one line each; their results, the model's reasoning and the notes of the harness are left out.
"""
import calendar
import glob
import html
import json
import os
import re
import time
import uuid
from urllib.parse import quote

import claude_session_port as core

GENERATOR = "claude-code-export-import"
IMAGES = 40_000_000      # characters of images a page takes, so that it still opens
STYLE = """
:root{color-scheme:light dark}
body{font:16px/1.55 system-ui,sans-serif;max-width:46rem;margin:2.5rem auto;padding:0 1rem;
 color:#1f2328;background:#fff}
h1{font-size:1.5rem;margin:0}header p,.t{color:#6b7280;font-size:.85rem}
section{margin:1.6rem 0;overflow-wrap:anywhere}h2{font-size:.85rem;margin:0 0 .3rem}
time{color:#6b7280;font-weight:400;margin-left:.5rem}img{max-width:100%;border-radius:6px}
li{margin:.35rem 0}li time{font-size:.85rem}
.u{background:#eef4f5;border-radius:8px;padding:.8rem 1rem}
p{white-space:pre-wrap;margin:.5rem 0}.t{margin:.2rem 0}
pre{background:#f3f4f6;border-radius:6px;padding:.7rem;overflow-x:auto;font-size:.85rem}
code{font-family:ui-monospace,Consolas,monospace;font-size:.88em}
@media(prefers-color-scheme:dark){body{color:#e6e8ea;background:#1c1f24}.u{background:#26313a}
 pre{background:#15181c}header p,.t,time{color:#9aa3ad}a{color:#6cc5d0}}
"""


def _markup(text):
    """Code blocks, `code` and **bold**; the rest stays as typed. Everything is escaped."""
    out = []
    for i, part in enumerate(re.split(r'^```[^\n]*\n(.*?)^```[ \t]*$', text, flags=re.S | re.M)):
        if i % 2:
            out.append(f'<pre><code>{html.escape(part)}</code></pre>')
        elif part.strip():
            t = html.escape(part.strip())
            t = re.sub(r'`([^`\n]+)`', r'<code>\1</code>', t)
            out.append('<p>%s</p>' % re.sub(r'\*\*([^*\n]+)\*\*', r'<strong>\1</strong>', t))
    return ''.join(out)


def _image(b, room):
    """An image block, inside the page while there is room: [characters left]."""
    src = b.get('source') if isinstance(b.get('source'), dict) else {}
    kind, data = src.get('media_type'), src.get('data')
    if kind in ('image/png', 'image/jpeg', 'image/gif', 'image/webp') and isinstance(data, str) \
            and len(data) <= room[0] and re.fullmatch(r'[A-Za-z0-9+/=]+', data):
        room[0] -= len(data)
        return f'<p><img alt="" src="data:{kind};base64,{data}"></p>'
    return '<p class="t">[image]</p>'


def _said(o, room):
    """[html] of one transcript entry."""
    content = (o.get('message') or {}).get('content')
    blocks = [{'type': 'text', 'text': content}] if isinstance(content, str) else content or []
    out = []
    for b in blocks:
        kind = b.get('type') if isinstance(b, dict) else None
        if kind == 'text':
            text = core._WRAPPING.sub('', b.get('text') or '').strip()
            if '<wake' in text:
                text = '\n\n'.join(html.unescape(t) for t in core._asked_in_wake(text))
            if text and not text.startswith(('<task-notification', '<agent-message', '[Image: source:', '<local-command',
                                             '<command-', 'Caveat: ')):
                out.append(_markup(text))
        elif kind == 'image':
            out.append(_image(b, room))
        elif kind == 'document':
            out.append('<p class="t">[document]</p>')
        elif kind == 'tool_use':
            inp = b.get('input') if isinstance(b.get('input'), dict) else {}
            what = next((str(inp[k]) for k in ('description', 'file_path', 'path', 'pattern', 'query', 'url', 'command')
                         if inp.get(k)), '')
            what = ' '.join(what.split())
            out.append('<p class="t">⚙ %s</p>' % html.escape(
                (b.get('name') or 'tool') + (' – ' + what[:140] if what else '')))
    return out


def _entry(o, room):
    """The entry as (who, [html]), or None when nobody said anything in it."""
    if not isinstance(o, dict) or o.get('isSidechain') or o.get('isCompactSummary'):
        return None
    who, notice = o.get('type'), o.get('isMeta')
    if who == 'attachment':              # typed while Claude was working
        a = o.get('attachment') or {}
        if a.get('type') != 'queued_command' or a.get('commandMode') != 'prompt':
            return None
        who, notice, o = 'user', a.get('isMeta'), {'message': {'content': a.get('prompt')}}
    if who not in ('user', 'assistant'):
        return None
    # in a cloud project, requests come inside notices of the harness
    if notice and '<wake' not in str((o.get('message') or {}).get('content')):
        return None
    said = _said(o, room)
    return (who, said) if said else None


def plain(o):
    """What was said in the entry, as text; '' if nothing was."""
    entry = _entry(o, [0])
    return html.unescape(re.sub(r'<[^>]+>', ' ', ' '.join(entry[1]))) if entry else ''


def _head(title, lang, **meta):
    tags = ''.join(f'<meta name="claude-{k}" content="{html.escape(str(v or ""))}">' for k, v in meta.items())
    return (f'<!DOCTYPE html>\n<html lang="{lang}"><meta charset="utf-8"><meta name="generator" content="{GENERATOR}">'
            f'{tags}<title>{html.escape(title)}</title><meta name="viewport" content="width=device-width">'
            '<meta http-equiv="Content-Security-Policy" '
            'content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">'
            f'<style>{STYLE}</style>\n')


def about(path):
    """{title, session, project, last, ...} of a page made here, else None."""
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            top = fh.read(4096)
    except OSError:
        return None
    if f'<meta name="generator" content="{GENERATOR}">' not in top:
        return None
    got = {k: html.unescape(v) for k, v in re.findall(r'<meta name="claude-(\w+)" content="([^"]*)">', top)}
    title = re.search(r'<title>(.*?)</title>', top, re.S)
    return {**got, 'title': html.unescape(title.group(1)) if title else ''}


def write_index(folder, heading, lang='en'):
    """List the pages of a folder, by project, latest first; returns the page's path.
    An index.html that comes from elsewhere is left alone."""
    groups = {}
    for path in glob.glob(os.path.join(glob.escape(folder), '*.html')):
        page = about(path)
        if page and page.get('session'):
            page['last'] = int(page['last']) if page.get('last', '').isdigit() else 0
            groups.setdefault(page.get('project') or '', []).append((page['last'], os.path.basename(path), page))
    out = os.path.join(folder, 'index.html')
    if os.path.exists(out) and not (about(out) or {}).get('index'):
        out = os.path.join(folder, 'claude-sessions.html')
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write(_head(heading, lang, index='1') + f'<header><h1>{html.escape(heading)}</h1></header>\n')
        for project, pages in sorted(groups.items(), key=lambda g: max(p[0] for p in g[1]), reverse=True):
            fh.write((f'<section><h2>{html.escape(project)}</h2>' if project else '<section>') + '<ul>')
            for last, name, page in sorted(pages, key=lambda p: p[0], reverse=True):
                fh.write(f'<li><a href="{html.escape(quote(name))}">{html.escape(page["title"])}</a>'
                         f'<time>{_day(last)}</time></li>')
            fh.write('</ul></section>\n')
        fh.write('</html>\n')
    return out


def _day(ms):
    return time.strftime('%Y-%m-%d', time.localtime(ms / 1000)) if ms else ''


def _minute(stamp):
    """The local time of a transcript's timestamp (UTC), or ''."""
    try:
        at = calendar.timegm(time.strptime(str(stamp)[:19], '%Y-%m-%dT%H:%M:%S'))
        return time.strftime('%Y-%m-%d %H:%M', time.localtime(at))
    except (ValueError, OverflowError, OSError):
        return ''


def _summary(o):
    """The text a compacted conversation goes on from."""
    text = core._text(o) if isinstance(o, dict) and o.get('type') == 'user' else ''
    return text if o and (o.get('isCompactSummary') or text.startswith(core.CONTINUED)) else ''


def write_page(src, out, title, you='You', lang='en', last=None,
               earlier='Summary of the earlier conversation', sid='', project=''):
    """Write the page of a transcript, or of a bundle; returns how many messages it holds.
    last: when it was last used, in ms. Goes line by line: some transcripts are close to
    a gigabyte."""
    part = os.path.join(os.path.dirname(os.path.abspath(out)), uuid.uuid4().hex[:12] + '.part')
    speaker, asked, n, title, room = None, False, 0, title or 'Claude Code', [IMAGES]
    last = last or os.path.getmtime(src) * 1000
    try:
        with core.disk_full_guard(os.path.dirname(os.path.abspath(out))), \
                core.open_source(src) as source, source.open(source.name) as lines, \
                open(part, 'w', encoding='utf-8') as fh:
            fh.write(_head(title, lang, session=sid, project=project, last=int(last))
                     + f'<header><h1>{html.escape(title)}</h1><p>{_day(last)}</p></header>\n')
            for raw in lines:
                core.job.advance(len(raw))
                try:
                    o = json.loads(raw.decode('utf-8', 'replace'))
                except ValueError:
                    continue
                summary = _summary(o)
                if summary:
                    if not asked:        # what it sums up is not in the file (a cloud session)
                        fh.write('</section>\n' if speaker else '')
                        speaker = None
                        fh.write(f'<details><summary>{html.escape(earlier)}</summary>{_markup(summary)}</details>\n')
                    continue
                entry = _entry(o, room)
                if not entry:
                    continue
                who, said = entry
                asked = asked or who == 'user'
                if who != speaker:
                    fh.write('</section>\n' if speaker else '')
                    speaker = who
                    fh.write('<section%s><h2>%s<time>%s</time></h2>' % (
                        *((' class="u"', html.escape(you)) if speaker == 'user' else ('', 'Claude')),
                        _minute(o.get('timestamp'))))
                    n += 1
                fh.write(''.join(said))
            fh.write('</section>\n' if speaker else '')
            fh.write('</html>\n')
        os.replace(part, out)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return n
