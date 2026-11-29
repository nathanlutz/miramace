#!/usr/bin/env python3
"""
Render a git diff as a GitHub-style HTML page, with a written summary on top.

Every change to this repo gets one of these pages in changes/, so the history
can be read in a browser instead of as a raw diff.

Usage (from the repo root, after `git add`):

    python3 scripts/render_change.py --title "Add the Case model" --slug case-model < summary.md

This writes changes/NNNN-case-model.html for the *staged* changes and refreshes
changes/index.html. Pass --rev A..B to render a commit range instead.

The summary on stdin is a small subset of Markdown: paragraphs, "## " headings,
"- " bullets, **bold** and `code`.
"""

from __future__ import annotations

import argparse
import difflib
import html
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGES_DIR = ROOT / "changes"

# Files whose diffs are noise: shown collapsed, like GitHub's "large diff" notice.
COLLAPSED_NAMES = ("package-lock.json", "uv.lock", "yarn.lock", "pnpm-lock.yaml")
COLLAPSE_OVER_LINES = 600


# ---------------------------------------------------------------------------
# Parsing a unified diff
# ---------------------------------------------------------------------------


@dataclass
class Line:
    kind: str  # "ctx" | "add" | "del" | "hunk" | "note"
    text: str
    old_no: int | None = None
    new_no: int | None = None
    html: str | None = None  # set when intra-line highlighting applies


@dataclass
class FileDiff:
    old_path: str
    new_path: str
    status: str = "modified"  # "modified" | "added" | "deleted" | "renamed"
    binary: bool = False
    lines: list[Line] = field(default_factory=list)

    @property
    def path(self) -> str:
        return self.old_path if self.status == "deleted" else self.new_path

    @property
    def additions(self) -> int:
        return sum(1 for l in self.lines if l.kind == "add")

    @property
    def deletions(self) -> int:
        return sum(1 for l in self.lines if l.kind == "del")


HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$")


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    in_hunk = False
    old_no = new_no = 0

    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            m = re.match(r"diff --git a/(.*) b/(.*)$", raw)
            a, b = (m.group(1), m.group(2)) if m else ("?", "?")
            cur = FileDiff(old_path=a, new_path=b)
            files.append(cur)
            in_hunk = False
            continue
        if cur is None:
            continue

        if not in_hunk:
            if raw.startswith("new file mode"):
                cur.status = "added"
            elif raw.startswith("deleted file mode"):
                cur.status = "deleted"
            elif raw.startswith("rename from "):
                cur.status, cur.old_path = "renamed", raw[len("rename from ") :]
            elif raw.startswith("rename to "):
                cur.new_path = raw[len("rename to ") :]
            elif raw.startswith("Binary files"):
                cur.binary = True

        m = HUNK_RE.match(raw)
        if m:
            in_hunk = True
            old_no, new_no = int(m.group(1)), int(m.group(2))
            cur.lines.append(Line("hunk", raw))
            continue
        if not in_hunk:
            continue

        tag, body = raw[:1], raw[1:]
        if tag == "+":
            cur.lines.append(Line("add", body, new_no=new_no))
            new_no += 1
        elif tag == "-":
            cur.lines.append(Line("del", body, old_no=old_no))
            old_no += 1
        elif tag == "\\":
            cur.lines.append(Line("note", raw))
        else:
            cur.lines.append(Line("ctx", body, old_no=old_no, new_no=new_no))
            old_no += 1
            new_no += 1

    for f in files:
        highlight_changed_words(f.lines)
    return files


# ---------------------------------------------------------------------------
# Intra-line highlighting: a removed line followed by its replacement gets the
# changed words marked, the way GitHub does.
# ---------------------------------------------------------------------------

TOKEN_RE = re.compile(r"\w+|\s+|[^\w\s]")


def highlight_changed_words(lines: list[Line]) -> None:
    i = 0
    while i < len(lines):
        if lines[i].kind != "del":
            i += 1
            continue
        dels_start = i
        while i < len(lines) and lines[i].kind == "del":
            i += 1
        adds_start = i
        while i < len(lines) and lines[i].kind == "add":
            i += 1
        dels, adds = lines[dels_start:adds_start], lines[adds_start:i]
        for old, new in zip(dels, adds):
            mark_pair(old, new)


def mark_pair(old: Line, new: Line) -> None:
    a, b = TOKEN_RE.findall(old.text), TOKEN_RE.findall(new.text)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if matcher.ratio() < 0.4:
        return  # too different; highlighting every word is just noise
    old_html, new_html = [], []
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        a_part = html.escape("".join(a[i1:i2]))
        b_part = html.escape("".join(b[j1:j2]))
        if op == "equal":
            old_html.append(a_part)
            new_html.append(b_part)
        else:
            if a_part:
                old_html.append(f'<span class="x">{a_part}</span>')
            if b_part:
                new_html.append(f'<span class="x">{b_part}</span>')
    old.html, new.html = "".join(old_html), "".join(new_html)


# ---------------------------------------------------------------------------
# The summary: a tiny Markdown subset
# ---------------------------------------------------------------------------


def inline_md(text: str) -> str:
    out = html.escape(text)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    return out


def render_summary(md: str) -> str:
    parts = []
    for block in re.split(r"\n\s*\n", md.strip()):
        rows = [r.rstrip() for r in block.splitlines() if r.strip()]
        if not rows:
            continue
        if rows[0].startswith("## "):
            parts.append(f"<h2>{inline_md(rows[0][3:])}</h2>")
            rows = rows[1:]
            if not rows:
                continue
        if all(r.lstrip().startswith("- ") for r in rows):
            items = "".join(f"<li>{inline_md(r.lstrip()[2:])}</li>" for r in rows)
            parts.append(f"<ul>{items}</ul>")
        else:
            parts.append(f"<p>{inline_md(' '.join(r.strip() for r in rows))}</p>")
    return "\n".join(parts)


def first_sentence(md: str) -> str:
    for block in re.split(r"\n\s*\n", md.strip()):
        if not block.startswith("## ") and not block.lstrip().startswith("- "):
            text = re.sub(r"[`*]", "", " ".join(block.split()))
            return text if len(text) < 220 else text[:217] + "…"
    return ""


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

STATUS_LABEL = {"added": "Added", "deleted": "Deleted", "renamed": "Renamed", "modified": ""}


def diffstat_blocks(adds: int, dels: int) -> str:
    total = adds + dels
    green = round(5 * adds / total) if total else 0
    red = 5 - green if total else 0
    blocks = ["g"] * green + ["r"] * red + ["n"] * (5 - green - red)
    return '<span class="blocks">' + "".join(f'<i class="{b}"></i>' for b in blocks) + "</span>"


def render_file(index: int, f: FileDiff) -> str:
    name = html.escape(f.path)
    if f.status == "renamed":
        name = f"{html.escape(f.old_path)} → {html.escape(f.new_path)}"
    badge = STATUS_LABEL[f.status]
    badge_html = f'<span class="badge {f.status}">{badge}</span>' if badge else ""
    collapsed = f.path.endswith(COLLAPSED_NAMES) or len(f.lines) > COLLAPSE_OVER_LINES

    if f.binary:
        body = '<div class="notice">Binary file not shown.</div>'
    elif not f.lines:
        body = '<div class="notice">No content changes.</div>'
    else:
        rows = []
        for l in f.lines:
            if l.kind == "hunk":
                rows.append(
                    f'<tr class="hunk"><td class="num" colspan="2"></td>'
                    f'<td class="code">{html.escape(l.text)}</td></tr>'
                )
            elif l.kind == "note":
                rows.append(
                    f'<tr class="note"><td class="num" colspan="2"></td>'
                    f'<td class="code">{html.escape(l.text)}</td></tr>'
                )
            else:
                sign = {"add": "+", "del": "-", "ctx": " "}[l.kind]
                old = "" if l.old_no is None else l.old_no
                new = "" if l.new_no is None else l.new_no
                code = l.html if l.html is not None else html.escape(l.text)
                rows.append(
                    f'<tr class="{l.kind}"><td class="num" data-n="{old}"></td>'
                    f'<td class="num" data-n="{new}"></td>'
                    f'<td class="code"><span class="sign">{sign}</span>{code}</td></tr>'
                )
        body = f'<div class="scroll"><table class="diff">{"".join(rows)}</table></div>'
        if collapsed:
            body = (
                '<div class="notice large">Large or generated diff, hidden by default. '
                '<button type="button" class="link" data-reveal>Load diff</button></div>'
                f'<div class="hidden-diff" hidden>{body}</div>'
            )

    return f"""
<section class="file" id="file-{index}" data-path="{html.escape(f.path)}">
  <header class="file-head">
    <button type="button" class="chev" aria-label="Toggle file" aria-expanded="true">
      <svg viewBox="0 0 16 16" width="16" height="16"><path d="M12.78 5.22a.75.75 0 0 1 0 1.06l-4.25 4.25a.75.75 0 0 1-1.06 0L3.22 6.28a.75.75 0 0 1 1.06-1.06L8 8.94l3.72-3.72a.75.75 0 0 1 1.06 0Z"/></svg>
    </button>
    <span class="stat"><span class="a">+{f.additions}</span> <span class="d">−{f.deletions}</span> {diffstat_blocks(f.additions, f.deletions)}</span>
    <span class="path">{name}</span>
    {badge_html}
    <label class="viewed"><input type="checkbox" data-viewed> Viewed</label>
  </header>
  <div class="file-body">{body}</div>
</section>"""


def render_page(number: int, title: str, summary_md: str, files: list[FileDiff], source: str) -> str:
    adds = sum(f.additions for f in files)
    dels = sum(f.deletions for f in files)
    toc = "".join(
        f'<li><a href="#file-{i}"><span class="dot {f.status}"></span>'
        f'<span class="path">{html.escape(f.path)}</span></a>'
        f'<span class="stat"><span class="a">+{f.additions}</span> <span class="d">−{f.deletions}</span> '
        f"{diffstat_blocks(f.additions, f.deletions)}</span></li>"
        for i, f in enumerate(files)
    )
    file_sections = "".join(render_file(i, f) for i, f in enumerate(files))
    today = date.today().isoformat()
    plural = "file" if len(files) == 1 else "files"

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{number:04d} · {html.escape(title)}</title>
<meta name="change-number" content="{number}">
<meta name="change-title" content="{html.escape(title)}">
<meta name="change-date" content="{today}">
<meta name="change-stats" content="{len(files)} {plural} · +{adds} −{dels}">
<meta name="change-summary" content="{html.escape(first_sentence(summary_md))}">
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  <nav class="crumbs"><a href="index.html">All changes</a> <span>/</span> {number:04d}</nav>
  <header class="page-head">
    <div class="eyebrow">Change {number:04d} · {today} · {html.escape(source)}</div>
    <h1>{html.escape(title)}</h1>
    <div class="summary">{render_summary(summary_md)}</div>
  </header>

  <section class="toc">
    <div class="toc-head">
      <strong>{len(files)} {plural} changed</strong>
      <span class="stat"><span class="a">+{adds}</span> <span class="d">−{dels}</span></span>
      <span class="spacer"></span>
      <button type="button" class="btn" data-all="open">Expand all</button>
      <button type="button" class="btn" data-all="close">Collapse all</button>
    </div>
    <ul>{toc}</ul>
  </section>

  {file_sections}
</div>
<script>{JS}</script>
</body>
</html>
"""


def render_index() -> None:
    entries = []
    for path in sorted(CHANGES_DIR.glob("[0-9]*.html"), reverse=True):
        text = path.read_text()

        def meta(name: str) -> str:
            m = re.search(rf'<meta name="{name}" content="([^"]*)">', text)
            return m.group(1) if m else ""

        entries.append(
            f'<li><a href="{path.name}"><span class="num">{int(meta("change-number") or 0):04d}</span>'
            f'<span class="t">{meta("change-title")}</span>'
            f'<span class="s">{meta("change-summary")}</span></a>'
            f'<span class="meta">{meta("change-date")} · {meta("change-stats")}</span></li>'
        )
    items = "".join(entries) or '<li class="empty">No changes yet.</li>'
    (CHANGES_DIR / "index.html").write_text(
        f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Change log</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  <header class="page-head">
    <div class="eyebrow">DME Coordinator</div>
    <h1>Change log</h1>
    <div class="summary"><p>Every change to the repo, newest first. Each page has a summary and the full diff.</p></div>
  </header>
  <ul class="index">{items}</ul>
</div>
</body>
</html>
"""
    )


# ---------------------------------------------------------------------------
# Styles and behaviour (inlined so each page is a single self-contained file)
# ---------------------------------------------------------------------------

CSS = """
:root {
  --bg: #ffffff; --fg: #1f2328; --muted: #59636e; --border: #d1d9e0; --subtle: #f6f8fa;
  --accent: #0969da;
  --add-bg: #dafbe1; --add-num: #ccffd8; --add-x: #abf2bc; --add-fg: #1a7f37;
  --del-bg: #ffebe9; --del-num: #ffd7d5; --del-x: #ff818266; --del-fg: #d1242f;
  --hunk-bg: #ddf4ff; --hunk-fg: #59636e; --code: #eff1f3;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #0d1117; --fg: #e6edf3; --muted: #9198a1; --border: #3d444d; --subtle: #151b23;
    --accent: #4493f8;
    --add-bg: #2ea04326; --add-num: #3fb9504d; --add-x: #2ea04366; --add-fg: #3fb950;
    --del-bg: #f8514926; --del-num: #f851494d; --del-x: #f8514966; --del-fg: #f85149;
    --hunk-bg: #388bfd1a; --hunk-fg: #9198a1; --code: #262c36;
  }
}
:root[data-theme="dark"] {
  --bg: #0d1117; --fg: #e6edf3; --muted: #9198a1; --border: #3d444d; --subtle: #151b23;
  --accent: #4493f8;
  --add-bg: #2ea04326; --add-num: #3fb9504d; --add-x: #2ea04366; --add-fg: #3fb950;
  --del-bg: #f8514926; --del-num: #f851494d; --del-x: #f8514966; --del-fg: #f85149;
  --hunk-bg: #388bfd1a; --hunk-fg: #9198a1; --code: #262c36;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code, .code, .path { font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace; }
.wrap { max-width: 1280px; margin: 0 auto; padding: 24px 16px 64px; }
.crumbs { font-size: 13px; color: var(--muted); margin-bottom: 16px; }
.crumbs span { margin: 0 4px; }

.page-head { border: 1px solid var(--border); border-radius: 6px; padding: 20px 24px; margin-bottom: 16px; }
.eyebrow { font-size: 12px; color: var(--muted); }
h1 { font-size: 24px; font-weight: 600; margin: 4px 0 12px; letter-spacing: -0.01em; }
.summary { max-width: 860px; }
.summary h2 { font-size: 15px; font-weight: 600; margin: 18px 0 6px; padding-bottom: 4px; border-bottom: 1px solid var(--border); }
.summary p { margin: 0 0 10px; }
.summary ul { margin: 0 0 10px; padding-left: 22px; }
.summary li { margin: 3px 0; }
.summary code { font-size: 85%; background: var(--code); padding: 0.15em 0.4em; border-radius: 6px; }

.toc { border: 1px solid var(--border); border-radius: 6px; margin-bottom: 16px; overflow: hidden; }
.toc-head { display: flex; align-items: center; gap: 12px; padding: 10px 16px; background: var(--subtle); border-bottom: 1px solid var(--border); flex-wrap: wrap; }
.toc ul { list-style: none; margin: 0; padding: 6px 0; }
.toc li { display: flex; align-items: center; gap: 12px; padding: 4px 16px; }
.toc li a { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; color: var(--fg); }
.toc li a .path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; }
.spacer { flex: 1; }
.btn { font: inherit; font-size: 12px; padding: 3px 10px; border-radius: 6px; border: 1px solid var(--border); background: var(--bg); color: var(--fg); cursor: pointer; }
.btn:hover { background: var(--subtle); }
.dot { width: 8px; height: 8px; border-radius: 50%; flex: none; background: #bf8700; }
.dot.added { background: var(--add-fg); } .dot.deleted { background: var(--del-fg); } .dot.renamed { background: var(--accent); }

.stat { font-size: 12px; font-weight: 600; white-space: nowrap; display: inline-flex; align-items: center; gap: 4px; }
.stat .a { color: var(--add-fg); } .stat .d { color: var(--del-fg); }
.blocks { display: inline-flex; gap: 1px; margin-left: 2px; }
.blocks i { width: 8px; height: 8px; border-radius: 1px; background: var(--border); }
.blocks i.g { background: var(--add-fg); } .blocks i.r { background: var(--del-fg); }

.file { border: 1px solid var(--border); border-radius: 6px; margin-bottom: 16px; }
.file-head { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 10px;
  padding: 8px 12px; background: var(--subtle); border-bottom: 1px solid var(--border); border-radius: 6px 6px 0 0; cursor: pointer; }
.file.closed .file-head { border-bottom: none; border-radius: 6px; }
.file.closed .file-body { display: none; }
.file .path { font-size: 12px; font-weight: 600; overflow-wrap: anywhere; min-width: 0; }
.chev { background: none; border: 0; padding: 2px; color: var(--muted); cursor: pointer; display: grid; place-items: center; border-radius: 4px; }
.chev svg { fill: currentColor; transition: transform .12s; }
.file.closed .chev svg { transform: rotate(-90deg); }
.badge { font-size: 11px; font-weight: 500; padding: 0 7px; border-radius: 999px; border: 1px solid var(--border); color: var(--muted); }
.badge.added { color: var(--add-fg); border-color: currentColor; }
.badge.deleted { color: var(--del-fg); border-color: currentColor; }
.viewed { margin-left: auto; font-size: 12px; color: var(--muted); display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid var(--border); border-radius: 6px; padding: 2px 8px; background: var(--bg); cursor: pointer; white-space: nowrap; }

.scroll { overflow-x: auto; }
table.diff { border-collapse: collapse; width: 100%; font-size: 12px; line-height: 20px; }
.diff td { padding: 0; vertical-align: top; }
.diff .num { width: 1%; min-width: 50px; padding: 0 10px; text-align: right; color: var(--muted); user-select: none; }
.diff .num::before { content: attr(data-n); }
.diff .code { padding: 0 16px 0 0; white-space: pre; }
.diff .sign { display: inline-block; width: 22px; text-align: center; user-select: none; color: var(--muted); }
.diff tr.add .code { background: var(--add-bg); } .diff tr.add .num { background: var(--add-num); }
.diff tr.del .code { background: var(--del-bg); } .diff tr.del .num { background: var(--del-num); }
.diff tr.add .sign { color: var(--add-fg); } .diff tr.del .sign { color: var(--del-fg); }
.diff tr.add .x { background: var(--add-x); border-radius: 2px; }
.diff tr.del .x { background: var(--del-x); border-radius: 2px; }
.diff tr.hunk td { background: var(--hunk-bg); color: var(--hunk-fg); }
.diff tr.hunk .code { padding: 4px 16px 4px 10px; }
.diff tr.note .code { color: var(--muted); font-style: italic; padding-left: 10px; }
.notice { padding: 14px 16px; color: var(--muted); font-size: 13px; text-align: center; }
.link { font: inherit; background: none; border: 0; color: var(--accent); cursor: pointer; padding: 0; }
.link:hover { text-decoration: underline; }

ul.index { list-style: none; margin: 0; padding: 0; border: 1px solid var(--border); border-radius: 6px; }
ul.index li { padding: 14px 16px; border-top: 1px solid var(--border); }
ul.index li:first-child { border-top: 0; }
ul.index a { display: grid; grid-template-columns: auto 1fr; column-gap: 12px; color: var(--fg); }
ul.index a:hover .t { color: var(--accent); }
ul.index .num { font-family: ui-monospace, monospace; color: var(--muted); grid-row: span 2; padding-top: 1px; }
ul.index .t { font-weight: 600; font-size: 15px; }
ul.index .s { color: var(--muted); font-size: 13px; }
ul.index .meta { display: block; margin-left: 48px; margin-top: 4px; font-size: 12px; color: var(--muted); }
ul.index .empty { color: var(--muted); }

@media (max-width: 640px) {
  .page-head { padding: 16px; }
  h1 { font-size: 20px; }
  .file-head { flex-wrap: wrap; }
  .file-head .stat { order: 3; }
  .diff .num { min-width: 36px; padding: 0 6px; }
  ul.index .meta { margin-left: 0; }
}
"""

JS = """
const key = (p) => 'viewed:' + location.pathname + ':' + p;
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { v ? localStorage.setItem(k, '1') : localStorage.removeItem(k); } catch {} },
};
function setOpen(file, open) {
  file.classList.toggle('closed', !open);
  file.querySelector('.chev').setAttribute('aria-expanded', String(open));
}
document.querySelectorAll('.file').forEach((file) => {
  const box = file.querySelector('[data-viewed]');
  if (store.get(key(file.dataset.path))) { box.checked = true; setOpen(file, false); }
  file.querySelector('.file-head').addEventListener('click', (e) => {
    if (e.target.closest('.viewed')) return;
    setOpen(file, file.classList.contains('closed'));
  });
  box.addEventListener('change', () => {
    store.set(key(file.dataset.path), box.checked);
    setOpen(file, !box.checked);
  });
  const reveal = file.querySelector('[data-reveal]');
  if (reveal) reveal.addEventListener('click', () => {
    file.querySelector('.hidden-diff').hidden = false;
    reveal.closest('.notice').remove();
  });
});
document.querySelectorAll('[data-all]').forEach((btn) => btn.addEventListener('click', () => {
  document.querySelectorAll('.file').forEach((f) => setOpen(f, btn.dataset.all === 'open'));
}));
"""


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def next_number() -> int:
    numbers = [int(p.name[:4]) for p in CHANGES_DIR.glob("[0-9][0-9][0-9][0-9]-*.html")]
    return max(numbers, default=0) + 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--title", required=True)
    parser.add_argument("--slug", required=True, help="short-kebab-name for the file")
    parser.add_argument("--rev", help="commit range like A..B (default: staged changes)")
    args = parser.parse_args()

    import sys

    summary_md = sys.stdin.read()
    # The change pages themselves are never part of the diff they describe.
    pathspec = ["--", ".", ":(exclude)changes"]
    if args.rev:
        diff = git("diff", "-M", "--no-color", "-U4", args.rev, *pathspec)
        source = args.rev
    else:
        diff = git("diff", "--cached", "-M", "--no-color", "-U4", *pathspec)
        head = git("rev-parse", "--short", "HEAD").strip() if git("rev-list", "-n1", "--all").strip() else "root"
        source = f"on top of {head}"

    files = parse_diff(diff)
    if not files:
        raise SystemExit("Nothing to render: no staged changes (did you `git add`?).")

    CHANGES_DIR.mkdir(exist_ok=True)
    number = next_number()
    out = CHANGES_DIR / f"{number:04d}-{args.slug}.html"
    out.write_text(render_page(number, args.title, summary_md, files, source))
    render_index()
    print(out.relative_to(ROOT))


if __name__ == "__main__":
    main()
