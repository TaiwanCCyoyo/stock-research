"""Render a task's `report.md` into its `web-report/index.html` for the Dashboard reader.

The Dashboard serves `web-report/` alone inside a sandboxed iframe, so the page carries the whole
report. `report.md` is rendered with markdown-it, each heading gets the GitHub-style id that the
report's own `#...` links use, links to other repository files point at their copy on `main`, and
`--check` compares the stored page with a fresh render ignoring whitespace (prettier re-indents).

Each task keeps a thin `build_web_report.py` that supplies its title and JSON-LD and calls `main`.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from markdown_it import MarkdownIt

logger = logging.getLogger(__name__)

REPO_BLOB = "https://github.com/TaiwanCCyoyo/stock-research/blob/main/"
BLOB = f"{REPO_BLOB}tasks/"

STYLE = """
body { font-family: system-ui, -apple-system, "Noto Sans TC", sans-serif; line-height: 1.6; max-width: 960px;
  margin: 0 auto; padding: 1rem 1.25rem 3rem; color: #1f2328; background: #fff; }
h1 { font-size: 1.6rem; } h2 { font-size: 1.25rem; border-bottom: 1px solid #d0d7de; padding-bottom: .25rem; margin-top: 2rem; } h3 { font-size: 1.05rem; }
table { border-collapse: collapse; display: block; overflow-x: auto; font-size: .9rem; }
th, td { border: 1px solid #d0d7de; padding: .3rem .5rem; } th { background: #f6f8fa; }
blockquote { margin: 0; padding: .5rem 1rem; border-left: 4px solid #0969da; background: #f6f8fa; }
code { font-size: .85em; background: #f6f8fa; padding: 0 .2rem; } pre { overflow-x: auto; background: #f6f8fa; padding: .5rem; }
.source { font-size: .85rem; color: #59636e; }
@media (prefers-color-scheme: dark) { body { color: #e6edf3; background: #0d1117; }
  th, blockquote, code, pre { background: #161b22; } th, td { border-color: #30363d; } .source { color: #9198a1; } }
"""


@dataclass(frozen=True)
class ReportPage:
    """One task's closeout page: where it lives, its title and its JSON-LD."""

    task_dir: Path
    title: str
    json_ld: dict[str, Any]

    @property
    def task_id(self) -> str:
        return self.task_dir.name

    @property
    def report(self) -> Path:
        return self.task_dir / "report.md"

    @property
    def page(self) -> Path:
        return self.task_dir / "web-report" / "index.html"


def slug(text: str) -> str:
    """GitHub's heading id: lower case, drop punctuation and symbols, spaces become hyphens."""
    kept = "".join(c for c in text.lower() if c in " -_" or unicodedata.category(c)[0] in "LMN")
    return kept.replace(" ", "-")


def rewrite_link(task_dir: Path, target: str) -> str:
    """Point a relative link at its copy on `main`; fragments, absolute URLs and mailto stay as written.

    ``task_dir`` is ``<repository>/tasks/<task-id>``, so a link may reach any repository file (for example
    ``../../docs/en/x.md``) but not leave the repository.
    """
    if target.startswith(("#", "https://", "http://", "mailto:")):
        return target
    path, _, fragment = target.partition("#")
    resolved = (task_dir / path).resolve()
    relative = resolved.relative_to(task_dir.resolve().parents[1]).as_posix()
    return f"{REPO_BLOB}{relative}" + (f"#{fragment}" if fragment else "")


def render(page: ReportPage) -> str:
    task_dir = page.task_dir.resolve()
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(page.report.read_text(encoding="utf-8"))
    ids: list[str] = []
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            inline = tokens[i + 1]
            ident = slug(inline.content)
            token.attrSet("id", ident)
            ids.append(ident)
        for child in token.children or []:
            if child.type == "link_open":
                child.attrSet("href", rewrite_link(task_dir, str(child.attrGet("href"))))
    body = md.renderer.render(tokens, md.options, {})
    fragments = set(re.findall(r'href="#([^"]+)"', body))
    missing = sorted(f for f in (unquote(html.unescape(x)) for x in fragments) if f not in ids)
    if missing:
        raise SystemExit(f"report.md links to headings that do not exist: {missing}")
    ld = json.dumps(page.json_ld, ensure_ascii=False, indent=4)
    task_id = task_dir.name
    note = (
        f'<p class="source">本頁由 <a href="{BLOB}{task_id}/build_web_report.py">build_web_report.py</a> 從 '
        f'<a href="{BLOB}{task_id}/report.md">report.md</a> 產生，內容以 report.md 為準；連到其他檔案的連結開啟 GitHub 上 main 的版本。</p>'
    )
    logger.info("rendered %s: %d headings", task_id, len(ids))
    return (
        '<!doctype html>\n<html lang="zh-Hant">\n<head>\n<meta charset="utf-8" />\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1" />\n'
        f"<title>{page.title}</title>\n"
        f'<script type="application/ld+json">\n{ld}\n</script>\n<style>{STYLE}</style>\n</head>\n<body>\n<main>\n'
        f"{body}{note}\n</main>\n</body>\n</html>\n"
    )


def squeeze(text: str) -> str:
    """The page's <main> with whitespace and void-element slashes removed (prettier changes only those there)."""
    match = re.search(r"<main>(.*)</main>", text, re.S)
    main = match.group(1) if match else text
    return re.sub(r"\s+", "", main.replace(" />", ">").replace("/>", ">"))


def is_current(page: ReportPage) -> bool:
    """True when the stored page equals a fresh render, ignoring whitespace."""
    if not page.page.is_file():
        return False
    return squeeze(page.page.read_text(encoding="utf-8")) == squeeze(render(page))


def main(page: ReportPage, argv: list[str] | None = None, *, description: str | None = None) -> int:
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail if web-report/index.html is not what report.md renders to")
    args = parser.parse_args(argv)
    if args.check:
        if not is_current(page):
            shown = page.page.relative_to(page.task_dir.parent.parent) if page.page.is_absolute() else page.page
            print(f"{shown} is out of date; run build_web_report.py", file=sys.stderr)  # noqa: T201 - CLI output
            return 1
        return 0
    text = render(page)
    page.page.parent.mkdir(parents=True, exist_ok=True)
    page.page.write_text(text, encoding="utf-8")
    logger.info("wrote %s", page.page)
    return 0
