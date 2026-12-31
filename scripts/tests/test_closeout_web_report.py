"""Tests for the shared closeout web-report builder, on synthetic task folders only."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import pytest

from research_core import closeout_web_report as cwr

REPORT = """# 標題 One, (two)

見 [甲](notes/a.md#sec) 與 [乙](../other-task/b.md) 與 [文件](../../docs/en/c.md) 與 [外](https://example.com/x) 與 [內](#第二節-details)。

## 第二節 Details!

| a | b |
|---|---|
| 1 | 2 |
"""


def make_page(tmp_path: Path, report: str = REPORT) -> cwr.ReportPage:
    task = tmp_path / "tasks" / "20260101-demo"
    task.mkdir(parents=True)
    (task / "report.md").write_text(report, encoding="utf-8")
    return cwr.ReportPage(task_dir=task, title="示範", json_ld={"@type": "Report", "name": "示範"})


def test_slug_handles_cjk_and_punctuation() -> None:
    assert cwr.slug("標題 One, (two)") == "標題-one-two"
    assert cwr.slug("第二節 Details!") == "第二節-details"
    assert cwr.slug("a_b-c") == "a_b-c"


def test_render_ids_links_and_metadata(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    out = cwr.render(page)
    assert 'id="標題-one-two"' in out
    assert 'id="第二節-details"' in out
    blob = cwr.BLOB
    assert f'href="{blob}20260101-demo/notes/a.md#sec"' in out
    assert f'href="{blob}other-task/b.md"' in out
    assert f'href="{cwr.REPO_BLOB}docs/en/c.md"' in out  # a repository file outside tasks/
    assert 'href="https://example.com/x"' in out
    assert f'href="#{quote("第二節-details")}"' in out
    assert f'href="{blob}20260101-demo/build_web_report.py"' in out
    assert "<title>示範</title>" in out
    assert '"@type": "Report"' in out


def test_link_to_missing_heading_exits(tmp_path: Path) -> None:
    page = make_page(tmp_path, "# A\n\n[x](#nope)\n")
    with pytest.raises(SystemExit, match="nope"):
        cwr.render(page)


def test_check_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    page = make_page(tmp_path)
    assert cwr.main(page, ["--check"]) == 1  # no page yet
    assert "out of date" in capsys.readouterr().err
    assert cwr.main(page, []) == 0
    assert page.page.is_file()
    assert cwr.main(page, ["--check"]) == 0
    page.report.write_text(REPORT + "\nmore text\n", encoding="utf-8")
    assert cwr.main(page, ["--check"]) == 1


def test_prettier_style_differences_do_not_count(tmp_path: Path) -> None:
    page = make_page(tmp_path)
    cwr.main(page, [])
    text = page.page.read_text(encoding="utf-8")
    reformatted = text.replace("\n", "\n    ").replace('<meta charset="utf-8" />', '<meta charset="utf-8">')
    reformatted = reformatted.replace("<hr />", "<hr>")
    page.page.write_text(reformatted, encoding="utf-8")
    assert cwr.is_current(page)
