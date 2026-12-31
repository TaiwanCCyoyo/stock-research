from __future__ import annotations

import pytest

from research_core.research_overview import read_overview
from research_core.study_cards import REPO_ROOT
from scripts import list_studies


def test_whole_list_has_every_study_once(capsys: pytest.CaptureFixture[str]) -> None:
    assert list_studies.main([]) == 0
    printed = capsys.readouterr().out
    overview = read_overview(REPO_ROOT / "tasks")
    assert printed.startswith(overview["headline"])
    assert [printed.count(f"- {study['id']}｜{study['result']}｜") for study in overview["studies"]] == [1] * len(overview["studies"])


def test_a_method_or_a_study_is_printed_with_its_limits(capsys: pytest.CaptureFixture[str]) -> None:
    study = next(study for study in read_overview(REPO_ROOT / "tasks")["studies"] if study["vs_0050"] is None)
    for wanted in (study["method"], study["id"]):
        assert list_studies.main([wanted]) == 0
        printed = capsys.readouterr().out
        assert study["answer"] in printed
        assert "和 0050 比：報告裡沒有算" in printed
        assert all(f"- 不能這樣解讀：{line}" in printed for line in study["not_this"])


def test_an_unknown_name_is_an_error() -> None:
    with pytest.raises(SystemExit):
        list_studies.main(["no-such-method"])
