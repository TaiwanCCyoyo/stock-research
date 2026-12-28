"""A new study is found by CI through what its tests import, and leans on the shared kit instead of on another study."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import ci_scope

# What a study may use from research_core besides its own folder.
SHARED = {"kit", "study_steps_v1", "run_receipt", "live_producer"}


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def _borrowed(root: Path) -> list[str]:
    """Each import by which a study reaches past the shared code."""
    found = []
    for file in sorted((root / "research_core/studies").glob("*/**/*.py")):
        path = file.relative_to(root).as_posix()
        own = path.split("/")[2]
        package = path.rpartition("/")[0].replace("/", ".")
        for name in sorted(ci_scope.imported_names(file.read_text(encoding="utf-8"), package)):
            parts = name.split(".")
            if parts[0] != "research_core" or len(parts) == 1 or parts[1] in SHARED or parts[1:3] == ["studies", own]:
                continue
            if parts != ["research_core", "studies"]:
                found.append(f"{path}: {name}")
    return found


@pytest.fixture
def two_studies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _write(
        tmp_path,
        {
            "research_core/__init__.py": "",
            "research_core/kit/__init__.py": "",
            "research_core/kit/market.py": "DAYS = 1\n",
            "research_core/studies/__init__.py": "",
            "research_core/studies/alpha/__init__.py": "",
            "research_core/studies/alpha/rule.py": 'from research_core.kit import market\n\nTASK = "20990101-alpha"\nDAYS = market.DAYS\n',
            "research_core/studies/alpha/report.py": "from .rule import DAYS\n\nTEXT = str(DAYS)\n",
            "research_core/studies/beta/__init__.py": "",
            "research_core/studies/beta/rule.py": "from research_core.kit.market import DAYS\n\nTWICE = DAYS * 2\n",
            "scripts/tests/test_alpha.py": "from research_core.studies.alpha.report import TEXT\n\n\ndef test_text() -> None:\n    assert TEXT\n",
            "scripts/tests/test_beta.py": "from research_core.studies.beta import rule\n\n\ndef test_twice() -> None:\n    assert rule.TWICE\n",
            "tasks/20990101-alpha/mission.md": "# alpha\n",
        },
    )
    manifest = ci_scope.load_manifest()
    manifest["test_roots"] = ["scripts/tests"]
    manifest["reviewed_tests"] = []
    manifest["domains"] = {name: {**manifest["domains"][name], "tests": [], "consumers": []} for name in ("studies", "study_kit", "task_records")}
    monkeypatch.setattr(ci_scope, "load_manifest", lambda: manifest)
    return tmp_path


@pytest.mark.parametrize(
    ("changed", "tests"),
    [
        ("research_core/studies/alpha/rule.py", ["test_alpha"]),
        ("research_core/studies/beta/rule.py", ["test_beta"]),
        ("research_core/kit/market.py", ["test_alpha", "test_beta"]),
        ("tasks/20990101-alpha/mission.md", ["test_alpha"]),
    ],
)
def test_unlisted_study_runs_exactly_the_tests_that_use_the_change(two_studies: Path, changed: str, tests: list[str]) -> None:
    plan = ci_scope.make_plan([("M", changed)], root=two_studies)
    assert not plan["full"]
    assert plan["python_tests"] == [f"scripts/tests/{name}.py" for name in tests]


def test_study_code_without_any_test_runs_everything(two_studies: Path) -> None:
    (two_studies / "scripts/tests/test_beta.py").unlink()
    changes = [("A", "research_core/studies/beta/rule.py"), ("M", "research_core/studies/alpha/rule.py")]
    assert ci_scope.make_plan(changes, root=two_studies)["full"]


def test_price_reader_change_runs_the_kit_that_reads_through_it() -> None:
    plan = ci_scope.make_plan([("M", "research_core/maintained_adjusted_daily.py")])
    assert not plan["full"]
    assert {"scripts/tests/test_kit_market.py", "scripts/tests/test_kit_trades.py"} <= set(plan["python_tests"])


def test_study_change_also_runs_the_check_against_borrowing() -> None:
    assert ci_scope.load_manifest()["domains"]["studies"]["tests"] == ["scripts/tests/test_study_folders.py"]


def test_importing_test_that_needs_the_built_pages_gets_them(two_studies: Path) -> None:
    changes = [("M", "research_core/studies/beta/rule.py")]
    assert not ci_scope.make_plan(changes, root=two_studies)["frontend"]
    manifest = ci_scope.load_manifest()
    manifest["domains"]["pages"] = {"paths": [], "tests": ["scripts/tests/test_beta.py"], "frontend": True}
    plan = ci_scope.make_plan(changes, root=two_studies)
    assert plan["frontend"] and not plan["full"]
    assert plan["python_tests"] == ["scripts/tests/test_beta.py"]


def test_borrowing_from_another_study_is_named(two_studies: Path) -> None:
    assert _borrowed(two_studies) == []
    _write(
        two_studies,
        {
            "research_core/studies/alpha/extra.py": "from research_core.studies.beta.rule import TWICE\n"
            "from research_core import lei_bottom_v1, study_steps_v1\n"
        },
    )
    assert {line.partition(": ")[2] for line in _borrowed(two_studies)} == {
        "research_core.lei_bottom_v1",
        "research_core.studies.beta.rule",
        "research_core.studies.beta.rule.TWICE",
    }


def test_studies_here_use_only_the_shared_code() -> None:
    assert _borrowed(ci_scope.ROOT) == [], "move what two studies need to research_core/kit"
