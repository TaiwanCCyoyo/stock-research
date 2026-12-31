"""Print what past studies answered: every study on one line, or one method or study in full.

uv run python -m scripts.list_studies
uv run python -m scripts.list_studies ma
uv run python -m scripts.list_studies 20261221-ma-bull-terrain
"""

from __future__ import annotations

import argparse
import io
import sys
from collections.abc import Iterator
from typing import Any

from research_core.research_overview import read_overview
from research_core.study_cards import REPO_ROOT


def one_line_each(overview: dict[str, Any]) -> Iterator[str]:
    yield overview["headline"]
    for method in overview["methods"]:
        yield f"\n## {method['id']}｜{method['name']}：{method['summary']}"
        for study in overview["studies"]:
            if study["method"] == method["id"]:
                yield f"- {study['id']}｜{study['result']}｜{study['question']}{study['answer']}"


def in_full(overview: dict[str, Any], wanted: str) -> Iterator[str]:
    """Studies of one method, or the one study with this id."""
    for study in overview["studies"]:
        if wanted not in (study["method"], study["id"]):
            continue
        yield f"\n## {study['id']}｜{study['result']}\n{study['question']}{study['answer']}"
        yield f"和 0050 比：{study['vs_0050'] or '報告裡沒有算'}"
        yield from (f"- 還看到：{line}" for line in study.get("seen") or ())
        yield from (f"- 不能這樣解讀：{line}" for line in study["not_this"])
        if after := study.get("after"):
            yield f"- 後來：{after['text']}" + (f"（{after['study']}）" if after.get("study") else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("wanted", nargs="?", help="a method id or a study id; leave out for the whole list")
    wanted = parser.parse_args(argv).wanted
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    overview = read_overview(REPO_ROOT / "tasks")
    lines = list(in_full(overview, wanted) if wanted else one_line_each(overview))
    if not lines:
        parser.error(f"no method or study is called {wanted}")
    sys.stdout.write("\n".join(lines).strip() + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
