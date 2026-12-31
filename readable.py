"""
A conversation as a web page: what was said, to read again or to share without Claude.

The page is one file with no script and nothing to load. Tools show as one line each;
their results, the model's reasoning and the notes of the harness are left out.
"""
import html
import json
import os
import re
import time
import uuid

import claude_session_port as core

STYLE = """
:root{color-scheme:light dark}
body{font:16px/1.55 system-ui,sans-serif;max-width:46rem;margin:2.5rem auto;padding:0 1rem;
 color:#1f2328;background:#fff}
h1{font-size:1.5rem;margin:0}header p,.t{color:#6b7280;font-size:.85rem}
section{margin:1.6rem 0;overflow-wrap:anywhere}h2{font-size:.85rem;margin:0 0 .3rem}
.u{background:#eef4f5;border-radius:8px;padding:.8rem 1rem}
p{white-space:pre-wrap;margin:.5rem 0}.t{margin:.2rem 0}
pre{background:#f3f4f6;border-radius:6px;padding:.7rem;overflow-x:auto;font-size:.85rem}
code{font-family:ui-monospace,Consolas,monospace;font-size:.88em}
@media(prefers-color-scheme:dark){body{color:#e6e8ea;background:#1c1f24}.u{background:#26313a}
 pre{background:#15181c}header p,.t{color:#9aa3ad}}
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


def _said(o):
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
            if text and not text.startswith(('<task-notification', '<agent-message', '[Image: source:', '<local-command', '<command-', 'Caveat: ')):
                out.append(_markup(text))
        elif kind == 'image':
            out.append('<p class="t">[image]</p>')
        elif kind == 'tool_use':
            inp = b.get('input') if isinstance(b.get('input'), dict) else {}
            what = next((str(inp[k]) for k in ('description', 'file_path', 'path', 'pattern', 'query', 'url', 'command')
                         if inp.get(k)), '')
            what = ' '.join(what.split())
            out.append('<p class="t">⚙ %s</p>' % html.escape(
                (b.get('name') or 'tool') + (' – ' + what[:140] if what else '')))
    return out


def _entry(o):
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
    said = _said(o)
    return (who, said) if said else None


def _summary(o):
    """The text a compacted conversation goes on from."""
    text = core._text(o) if isinstance(o, dict) and o.get('type') == 'user' else ''
    return text if o and (o.get('isCompactSummary') or text.startswith(core.CONTINUED)) else ''


def write_page(src, out, title, you='You', lang='en', last=None,
               earlier='Summary of the earlier conversation'):
    """Write the page of a transcript, or of a bundle; returns how many messages it holds.
    last: when it was last used, in ms. Goes line by line: some transcripts are close to
    a gigabyte."""
    part = os.path.join(os.path.dirname(os.path.abspath(out)), uuid.uuid4().hex[:12] + '.part')
    speaker, asked, n, title = None, False, 0, html.escape(title or 'Claude Code')
    try:
        with core.disk_full_guard(os.path.dirname(os.path.abspath(out))), \
                core.open_source(src) as source, source.open(source.name) as lines, \
                open(part, 'w', encoding='utf-8') as fh:
            fh.write(f'<!DOCTYPE html>\n<html lang="{lang}"><meta charset="utf-8">'
                     '<meta name="viewport" content="width=device-width">'
                     '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
                     f'<title>{title}</title><style>{STYLE}</style>\n<header><h1>{title}</h1>'
                     f'<p>{time.strftime("%Y-%m-%d", time.localtime(last / 1000 if last else os.path.getmtime(src)))}</p></header>\n')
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
                entry = _entry(o)
                if not entry:
                    continue
                who, said = entry
                asked = asked or who == 'user'
                if who != speaker:
                    fh.write('</section>\n' if speaker else '')
                    speaker = who
                    fh.write('<section class="u"><h2>%s</h2>' % html.escape(you) if speaker == 'user'
                             else '<section><h2>Claude</h2>')
                    n += 1
                fh.write(''.join(said))
            fh.write('</section>\n' if speaker else '')
            fh.write('</html>\n')
        os.replace(part, out)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return n
