"""Build `web-report/index.html` from `report.md`, so the Dashboard reader sees the whole report.

The Dashboard serves `web-report/` alone (`/reports/<task-id>/`) inside a sandboxed iframe, so the
page must carry the full evidence itself instead of linking to files beside it. This renders all of
`report.md` (30-second review, headline, publication check, P1–P5, 承諾 vs 交付, open questions)
with markdown-it, gives each heading the GitHub-style id that the report's own `#...` links use,
and points links to other repository files at their copy on `main` for standalone readers.

Usage::

    uv run python tasks/20261218-volume-terrain/build_web_report.py          # write web-report/index.html
    uv run python tasks/20261218-volume-terrain/build_web_report.py --check  # fail if it is out of date

Run prettier on the page after writing it (the pre-commit hook does). `--check` compares with all
whitespace removed, so prettier's re-indentation does not count as a difference.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from markdown_it import MarkdownIt

TASK = Path(__file__).resolve().parent
TASK_ID = TASK.name
REPORT = TASK / "report.md"
PAGE = TASK / "web-report" / "index.html"
BLOB = "https://github.com/TaiwanCCyoyo/stock-research/blob/main/tasks/"
TITLE = "分價量地形模型（Extra）：收尾報告"

JSON_LD: dict[str, Any] = {
    "@context": "https://schema.org",
    "@type": "Report",
    "identifier": TASK_ID,
    "name": TITLE,
    "dateCreated": "2026-12-22",
    "citation": "../research-lineage.md",
    "isBasedOn": [
        {
            "@type": "CreativeWork",
            "identifier": "20261105-pattern-stops-high-multiples",
            "name": "pattern-stops-high-multiples",
            "description": "方法來源：分價量定義與選帶方式、1,942 檔母體與 2010-01-04 起日曆；該研究尚無結果，本研究不承接它的待解問題",
            "url": f"{BLOB}20261105-pattern-stops-high-multiples/mission.md",
        },
        {
            "@type": "CreativeWork",
            "identifier": "volume-by-price.v1",
            "name": "volume-by-price.v1（#194）",
            "description": "直接使用的定義：120 日分價量與選帶 bands_at，本研究沒有改它",
            "url": f"{BLOB}{TASK_ID}/cards/volume-by-price.md",
        },
    ],
}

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


def slug(text: str) -> str:
    """GitHub's heading id: lower case, drop punctuation and symbols, spaces become hyphens."""
    kept = "".join(c for c in text.lower() if c in " -_" or unicodedata.category(c)[0] in "LMN")
    return kept.replace(" ", "-")


def _link(target: str) -> str:
    if target.startswith(("#", "https://", "http://", "mailto:")):
        return target
    path, _, fragment = target.partition("#")
    resolved = (TASK / path).resolve()
    relative = resolved.relative_to(TASK.parent).as_posix()
    return f"{BLOB}{relative}" + (f"#{fragment}" if fragment else "")


def render() -> str:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(REPORT.read_text(encoding="utf-8"))
    ids: list[str] = []
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            inline = tokens[i + 1]
            ident = slug(inline.content)
            token.attrSet("id", ident)
            ids.append(ident)
        for child in token.children or []:
            if child.type == "link_open":
                child.attrSet("href", _link(str(child.attrGet("href"))))
    body = md.renderer.render(tokens, md.options, {})
    fragments = set(re.findall(r'href="#([^"]+)"', body))
    missing = sorted(f for f in (unquote(html.unescape(x)) for x in fragments) if f not in ids)
    if missing:
        raise SystemExit(f"report.md links to headings that do not exist: {missing}")
    ld = json.dumps(JSON_LD, ensure_ascii=False, indent=4)
    note = (
        f'<p class="source">本頁由 <a href="{BLOB}{TASK_ID}/build_web_report.py">build_web_report.py</a> 從 '
        f'<a href="{BLOB}{TASK_ID}/report.md">report.md</a> 產生，內容以 report.md 為準；連到其他檔案的連結開啟 GitHub 上 main 的版本。</p>'
    )
    return (
        '<!doctype html>\n<html lang="zh-Hant">\n<head>\n<meta charset="utf-8" />\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1" />\n'
        f"<title>{TITLE}</title>\n"
        f'<script type="application/ld+json">\n{ld}\n</script>\n<style>{STYLE}</style>\n</head>\n<body>\n<main>\n'
        f"{body}{note}\n</main>\n</body>\n</html>\n"
    )


def _squeeze(text: str) -> str:
    """The page's <main> with whitespace and void-element slashes removed (prettier changes only those there)."""
    match = re.search(r"<main>(.*)</main>", text, re.S)
    main = match.group(1) if match else text
    return re.sub(r"\s+", "", main.replace(" />", ">").replace("/>", ">"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail if web-report/index.html is not what report.md renders to")
    args = parser.parse_args(argv)
    page = render()
    if args.check:
        if not PAGE.is_file() or _squeeze(PAGE.read_text(encoding="utf-8")) != _squeeze(page):
            print(f"{PAGE.relative_to(TASK.parent.parent)} is out of date; run build_web_report.py", file=sys.stderr)
            return 1
        return 0
    PAGE.write_text(page, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
