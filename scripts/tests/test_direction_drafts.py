"""Direction-draft contract: docs/en/direction-drafts.md defines what these checks enforce.

The validator lives here because only this test reads drafts today. Move it to
``research_core/`` when a script (for example the open-question roll-up) needs it.
Drafts are read as UTF-8 text through ``pathlib``; nothing here touches market data.
"""

from __future__ import annotations

import html
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "direction_drafts"
TEMPLATE = ROOT / "docs" / "en" / "templates" / "direction-draft.md"
EXAMPLES = ROOT / "docs" / "en" / "examples"

REQUIRED_KEYS = (
    "schema",
    "task_id",
    "stage",
    "owner_purpose",
    "owner_purpose_source",
    "owner_purpose_confirmed",
    "fake_headline_approved",
    "title",
    "outcome_multiples",
    "condition_thresholds",
    "title_outcome_multiples",
    "based_on",
    "carries",
    "closes",
    "open_choices",
)
SECTION_MARKS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫"
PENDING = "待確認"
PROPOSERS = {"擁有者", "Opus", "Claude", "Codex"}
LOG_RESULTS = {"採用", "放棄", "部分採用", "不承接"}
OUTCOME_TERMS = ("大漲", "飆股")
LOG_COLUMNS = ["ID", "日期", "提出者", "分岔", "結果", "理由", "來源", "待解"]
QUESTION_COLUMNS = ["ID", "問題", "提出於", "卡在哪", "關閉路徑", "狀態"]
PROMISE_COLUMNS = ["承諾", "主要／次要", "對應主格"]
DELIVERY_HEADING = "承諾 vs 交付"
DELIVERY_COLUMNS = ["承諾", "實際交付"]
CN_DIGITS = {"一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
NUM = r"(?:\d+(?:\.\d+)?|[一二兩三四五六七八九十])"
MULTIPLE_RE = re.compile(rf"(?P<body>{NUM}(?:\s*[／/、,，–~～-]\s*{NUM})*)\s*倍")
RANGE_SEP_RE = re.compile(rf"{NUM}\s*[–~～-]\s*{NUM}")
SECONDARY_BRACKET_RE = re.compile(r"[（(][^（）()]*次要[^（）()]*[）)]")
CONFIRMATION_KINDS = {"owner_verified", "relayed_by_jean"}
LEGACY_TICK_TASKS = frozenset({"20261105-pattern-stops-high-multiples"})
DIRECTION_PR_RE = re.compile(r"https://github\.com/TaiwanCCyoyo/stock-research/pull/(\d+)")
REVISION_RE = re.compile(r"[0-9a-f]{40}")
URL_RE = re.compile(r"https?://\S+")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
CONVERSATION_RE = re.compile(r"^對話 \d{4}-\d{2}-\d{2}：.+")
PERCENT_RE = re.compile(r"\d+(?:\.\d+)?\s*%")
QUESTION_REFERENCE_FULL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*#Q\d+")
QUESTION_REFERENCE_IN_TEXT_RE = re.compile(r"(?<![A-Za-z0-9_.-])(?P<task_id>[A-Za-z0-9][A-Za-z0-9._-]*)#(?P<question>Q\d+)(?![A-Za-z0-9_])")
CARRIED_STATUS_RE = re.compile(r"carried → [A-Za-z0-9][A-Za-z0-9._-]*")
CLOSED_STATUS_RE = re.compile(r"closed by ([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class Mention:
    value: float
    start: int
    end: int


@dataclass(frozen=True)
class Draft:
    path: Path
    front: dict
    sections: dict[str, str]


def split_front_matter(text: str) -> tuple[dict, str]:
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise ValueError("missing YAML front matter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("unterminated YAML front matter")
    loaded = yaml.safe_load(text[4:end])
    if not isinstance(loaded, dict):
        raise ValueError("front matter is not a mapping")
    return loaded, text[end + 5 :]


def load_draft(path: Path) -> Draft:
    front, body = split_front_matter(path.read_text(encoding="utf-8"))
    sections: dict[str, str] = {}
    current: str | None = None
    for line in body.splitlines():
        heading = re.match(rf"^## ([{SECTION_MARKS}])", line)
        if heading:
            mark = str(heading.group(1) or "")
            current = mark
            sections[mark] = ""
        elif line.startswith("## "):
            current = None
        elif current is not None:
            sections[current] += line + "\n"
    return Draft(path, front, sections)


def tables(section: str) -> list[tuple[list[str], list[dict[str, str]]]]:
    """Markdown tables of a section as (header, rows keyed by header)."""
    found: list[tuple[list[str], list[dict[str, str]]]] = []
    block: list[list[str]] = []

    def flush() -> None:
        if len(block) >= 2:
            header = block[0]
            rows = [dict(zip(header, row, strict=False)) for row in block[2:]]
            found.append((header, rows))
        block.clear()

    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith("|"):
            block.append([cell.strip() for cell in stripped.strip("|").split("|")])
        else:
            flush()
    flush()
    return found


def table_rows(section: str, columns: list[str]) -> list[dict[str, str]] | None:
    for header, rows in tables(section):
        if header[: len(columns)] == columns:
            return rows
    return None


def to_number(token: str) -> float:
    return float(CN_DIGITS[token]) if token in CN_DIGITS else float(token)


def outcome_multiples(text: str, thresholds: list[float]) -> tuple[list[Mention], list[str]]:
    """Outcome multiples promised by ``text`` (condition thresholds removed) and ambiguity errors."""
    skip = {float(value) for value in thresholds}
    mentions: list[Mention] = []
    errors: list[str] = []
    for match in MULTIPLE_RE.finditer(text):
        body = match.group("body")
        if RANGE_SEP_RE.search(body):
            errors.append(f"R1: range '{match.group(0)}' is ambiguous; list each multiple")
        for number in re.findall(NUM, body):
            value = to_number(number)
            if value not in skip:
                mentions.append(Mention(value, match.start(), match.end()))
    for match in re.finditer("翻倍", text):
        mentions.append(Mention(2.0, match.start(), match.end()))
    return mentions, errors


def secondary_spans(text: str) -> list[tuple[int, int]]:
    spans = [match.span() for match in SECONDARY_BRACKET_RE.finditer(text)]
    if re.match(r"^\s*(?:\*\*)?次要", text):
        spans.append((0, len(text)))
    return spans


def check_promised_multiples(label: str, text: str, front: dict) -> tuple[list[str], set[float]]:
    errors: list[str] = []
    thresholds = [float(v) for v in front.get("condition_thresholds") or []]
    primary = {float(v) for v in (front.get("outcome_multiples") or {}).get("primary") or []}
    secondary = {float(v) for v in (front.get("outcome_multiples") or {}).get("secondary") or []}
    mentions, ambiguity = outcome_multiples(text, thresholds)
    errors.extend(f"{label}: {message}" for message in ambiguity)
    spans = secondary_spans(text)
    for mention in mentions:
        if mention.value in primary:
            continue
        marked = any(start <= mention.start and mention.end <= end for start, end in spans)
        if not marked:
            errors.append(f"R3: {label} promises {mention.value:g} 倍, not a primary multiple, outside a 次要 bracket")
        elif mention.value not in secondary:
            errors.append(f"R3: {label} marks {mention.value:g} 倍 次要 but outcome_multiples.secondary does not declare it")
    return errors, {mention.value for mention in mentions}


def headline_lines(section: str) -> list[str]:
    return [line.strip()[1:].strip() for line in section.splitlines() if line.strip().startswith(">")]


def has_url(value: object) -> bool:
    return isinstance(value, str) and URL_RE.search(value) is not None


def draft_path(root: Path, task_id: str) -> Path | None:
    for candidate in (
        root / "tasks" / task_id / "direction-draft.md",
        root / "docs" / "en" / "examples" / f"direction-draft-{task_id}.md",
    ):
        if candidate.is_file():
            return candidate
    return None


def own_questions(draft: Draft) -> list[dict[str, str]]:
    return table_rows(draft.sections.get("⑫", ""), QUESTION_COLUMNS) or []


def split_reference(reference: str) -> tuple[str, str]:
    task_id, _, question = reference.partition("#")
    return task_id, question


def question_status_kind(status: str) -> str | None:
    if status == "open":
        return "open"
    if CARRIED_STATUS_RE.fullmatch(status):
        return "carried"
    if CLOSED_STATUS_RE.fullmatch(status):
        return "closed"
    return None


def question_reference(task_id: str, question_id: str) -> str:
    return question_id if "#" in question_id else f"{task_id}#{question_id}"


def question_references_in_text(text: str) -> set[str]:
    return {f"{match.group('task_id')}#{match.group('question')}" for match in QUESTION_REFERENCE_IN_TEXT_RE.finditer(text)}


def check_structure(draft: Draft) -> list[str]:
    errors = [f"FIELD: front matter lacks '{key}'" for key in REQUIRED_KEYS if key not in draft.front]
    errors.extend(f"SECTION: heading {mark} is missing" for mark in SECTION_MARKS if mark not in draft.sections)
    if draft.front.get("schema") != "direction-draft.v1":
        errors.append("FIELD: schema must be direction-draft.v1")
    if draft.front.get("stage") not in {"discussing", "agreed"}:
        errors.append("FIELD: stage must be discussing or agreed")
    first = draft.sections.get("①", "")
    branches = {row.get("若答案…", "") for _, rows in tables(first) for row in rows}
    for word in ("成立", "不成立", "分不出來"):
        if not any(branch.startswith(word) for branch in branches):
            errors.append(f"PURPOSE: ① lacks a decision row for '{word}'")
    steps = [rows for header, rows in tables(first) if header and header[0] == "步驟"]
    if not (steps and steps[0]) and "0 步" not in first:
        errors.append("PURPOSE: ① needs a 步驟 table with a row, or '0 步' with a reason")
    if "起點 100 元" not in draft.sections.get("④", ""):
        errors.append("LEGEND: ④ must keep the fixed condition-versus-outcome legend (起點 100 元)")
    return errors


def check_log_and_questions(draft: Draft) -> list[str]:
    errors: list[str] = []
    agreed = draft.front.get("stage") == "agreed"
    questions = own_questions(draft)
    question_ids = [row["ID"] for row in questions]
    if not questions and "無" not in draft.sections.get("⑫", ""):
        errors.append("QUESTION: ⑫ needs a question table or '無' with a reason")
    if len(question_ids) != len(set(question_ids)):
        errors.append("QUESTION: duplicate question ID in ⑫")
    for row in questions:
        for column in ("卡在哪", "關閉路徑"):
            if not row.get(column, "").strip():
                errors.append(f"QUESTION: {row['ID']} has an empty {column}")
        status = row.get("狀態", "").strip()
        if question_status_kind(status) is None:
            errors.append(f"QUESTION: {row['ID']} has an invalid status '{status}'")
    log = table_rows(draft.sections.get("⑪", ""), LOG_COLUMNS)
    if not log:
        return [*errors, "LOG: ⑪ needs at least one row"]
    ids = [row["ID"] for row in log]
    if len(ids) != len(set(ids)):
        errors.append("LOG: duplicate row ID in ⑪")
    for row in log:
        name = row["ID"]
        for column in ("分岔", "理由"):
            if not row.get(column, "").strip():
                errors.append(f"LOG-REASON: {name} has an empty {column}")
        if row.get("理由", "").strip() == PENDING:
            errors.append(f"LOG-REASON: {name} reason may not be {PENDING}")
        if row.get("結果") not in LOG_RESULTS:
            errors.append(f"LOG: {name} result must be one of {sorted(LOG_RESULTS)}")
        date, proposer, source = row.get("日期", ""), row.get("提出者", ""), row.get("來源", "")
        ok_source = has_url(source) or CONVERSATION_RE.match(source) or re.match(r"^repo:\s*\S+", source)
        for column, valid in (
            ("日期", DATE_RE.match(date)),
            ("提出者", proposer in PROPOSERS),
            ("來源", ok_source),
        ):
            value = row.get(column, "")
            if value == PENDING:
                if agreed:
                    errors.append(f"LOG-PENDING: {name} {column} is {PENDING} but stage is agreed")
            elif not valid:
                errors.append(f"LOG: {name} has an invalid {column} '{value}'")
        link = row.get("待解", "").strip()
        if link not in {"否", ""} and link not in question_ids:
            errors.append(f"LOG: {name} points to {link}, which ⑫ does not define")
    return errors


def check_promises(draft: Draft) -> list[str]:
    rows = table_rows(draft.sections.get("⑩", ""), PROMISE_COLUMNS)
    if not rows:
        return ["PROMISE: ⑩ needs a 承諾 vs 交付 table"]
    errors: list[str] = []
    if not any(row["主要／次要"].replace("*", "") == "主要" for row in rows):
        errors.append("PROMISE: ⑩ needs at least one 主要 row")
    for row in rows:
        kind = row["主要／次要"].replace("*", "")
        if kind not in {"主要", "次要"}:
            errors.append(f"R4: ⑩ row '{row['承諾']}' must be 主要 or 次要")
        elif kind == "主要" and (not row["對應主格"].strip() or row["對應主格"].startswith("不對應")):
            errors.append(f"R4: ⑩ primary row '{row['承諾']}' has no 對應主格")
    return errors


def check_gate(draft: Draft) -> list[str]:
    errors: list[str] = []
    headlines = headline_lines(draft.sections.get("②", ""))
    if not headlines:
        errors.append("HEADLINE: ② needs headline lines starting with '>'")
    if headlines and not any("▢" in line for line in headlines):
        errors.append("HEADLINE: ② headlines must use ▢ placeholders")
    errors.extend(f"HEADLINE: ② headline shows a real percentage: {line}" for line in headlines if PERCENT_RE.search(line))
    if draft.front.get("stage") != "agreed":
        return errors
    for key in ("owner_purpose_confirmed", "fake_headline_approved"):
        if not has_url(draft.front.get(key)):
            errors.append(f"GATE: stage is agreed but {key} is not a link")
    if PENDING in str(draft.front.get("owner_purpose", "")):
        errors.append("GATE: stage is agreed but owner_purpose is still pending")
    section = draft.sections.get("⑧", "")
    for retired in ("merged_by", "merge_confirmation"):
        if retired in draft.front:
            errors.append(f"GATE: {retired} is retired; the shared GitHub login proves nothing, use owner_confirmation")
    task_id = str(draft.front.get("task_id", ""))
    legacy = "owner_confirmation" not in draft.front and task_id in LEGACY_TICK_TASKS and draft.path.parent.name == task_id
    if legacy:
        # Legacy format: owner ticks recorded with a link per choice (PR #163 only).
        for choice in draft.front.get("open_choices") or []:
            line = next((ln for ln in section.splitlines() if re.search(rf"\b{re.escape(str(choice))}\b", ln) and "- [" in ln), None)
            if line is None or not line.lstrip().startswith("- [x]") or not has_url(line):
                errors.append(f"GATE: stage is agreed but ⑧ choice {choice} is not ticked with a source link")
        return errors
    errors.extend(check_owner_confirmation(draft))
    for choice in draft.front.get("open_choices") or []:
        line = next((ln for ln in section.splitlines() if re.search(rf"\b{re.escape(str(choice))}\b", ln)), None)
        if line is None or "- [ ]" in line or "決定" not in line or PENDING in line:
            errors.append(f"GATE: stage is agreed but ⑧ choice {choice} has no recorded decision")
    return errors


def check_owner_confirmation(draft: Draft) -> list[str]:
    """Format check only: it cannot prove the owner said it; the executing agent checks the private source."""
    record = draft.front.get("owner_confirmation")
    if not isinstance(record, dict):
        return ["GATE: agreed draft needs an owner_confirmation record (kind, pr, revision, statement, source); the shared GitHub login is not evidence"]
    errors: list[str] = []
    if record.get("kind") not in CONFIRMATION_KINDS:
        errors.append(f"GATE: owner_confirmation.kind must be one of {sorted(CONFIRMATION_KINDS)}")
    pr = record.get("pr")
    match = DIRECTION_PR_RE.fullmatch(pr) if isinstance(pr, str) else None
    if match is None:
        errors.append("GATE: owner_confirmation.pr must be a TaiwanCCyoyo/stock-research pull request URL")
    revision = record.get("revision")
    if not (isinstance(revision, str) and REVISION_RE.fullmatch(revision)):
        errors.append("GATE: owner_confirmation.revision must be a 40-character lowercase hex commit")
    for key in ("statement", "source"):
        value = record.get(key)
        if not isinstance(value, str) or not value.strip() or PENDING in value or URL_RE.fullmatch(value.strip()):
            errors.append(f"GATE: owner_confirmation.{key} must be non-blank prose, not pending or a bare link")
    if match is not None:
        for key in ("owner_purpose_confirmed", "fake_headline_approved"):
            numbers = set(DIRECTION_PR_RE.findall(str(draft.front.get(key) or "")))
            if numbers != {match.group(1)}:
                errors.append(f"GATE: {key} must cite the same PR #{match.group(1)} as owner_confirmation.pr")
    return errors


def check_multiples(draft: Draft) -> list[str]:
    errors: list[str] = []
    front = draft.front
    title_errors, found = check_promised_multiples("title", str(front.get("title", "")), front)
    errors.extend(title_errors)
    declared = {float(v) for v in front.get("title_outcome_multiples") or []}
    if found != declared:
        errors.append(f"R2: title promises {sorted(found)} but title_outcome_multiples declares {sorted(declared)}")
    allowed = {float(v) for key in ("primary", "secondary") for v in (front.get("outcome_multiples") or {}).get(key) or []}
    if not declared <= allowed:
        errors.append("R2: title_outcome_multiples is not covered by outcome_multiples")
    for line in headline_lines(draft.sections.get("②", "")):
        errors.extend(check_promised_multiples("headline", line, front)[0])
    texts = [str(front.get("title", ""))]
    study = draft.path.parent / "study.json"
    if draft.path.name == "direction-draft.md" and study.is_file():
        card = json.loads(study.read_text(encoding="utf-8"))
        for key in ("question", "answer"):
            errors.extend(check_promised_multiples(f"study.json {key}", str(card.get(key, "")), front)[0])
            texts.append(str(card.get(key, "")))
    terms = front.get("title_outcome_terms") or {}
    for term in OUTCOME_TERMS:
        if any(term in text for text in texts) and not str(terms.get(term, "")).strip():
            errors.append(f"R1b: '{term}' is used but title_outcome_terms does not define it")
    return errors


def check_predecessors(draft: Draft, root: Path) -> list[str]:
    errors: list[str] = []
    front = draft.front
    for entry in front.get("based_on") or []:
        task_id = (entry or {}).get("task_id", "")
        if not task_id or not (root / "tasks" / task_id).is_dir():
            errors.append(f"PRIOR: based_on task '{task_id}' does not exist")
    carries = {str(r) for r in (front.get("carries") or [])}
    closes = {str(r) for r in (front.get("closes") or [])}
    for reference in sorted(closes - carries):
        errors.append(f"QUESTION-LIFECYCLE: closes reference {reference} must also appear in carries")

    def resolve_reference(reference: str, source: str) -> tuple[str, Draft] | None:
        if QUESTION_REFERENCE_FULL_RE.fullmatch(reference) is None:
            errors.append(f"PRIOR: {source} '{reference}' is not an exact <task-id>#Q<n> reference")
            return None
        task_id, question = split_reference(reference)
        if not (root / "tasks" / task_id).is_dir():
            errors.append(f"PRIOR: {reference} points to a task that does not exist")
            return None
        prior_path = draft_path(root, task_id)
        if prior_path is None:
            errors.append(f"PRIOR: {reference} has no direction draft; copy the question into this draft's ⑫ instead")
            return None
        prior = load_draft(prior_path)
        if question not in {row["ID"] for row in own_questions(prior)}:
            errors.append(f"PRIOR: {reference} is not in the predecessor's ⑫")
            return None
        return task_id, prior

    resolved: dict[str, tuple[str, Draft]] = {}
    inherited_references: set[str] = set()
    for entry in front.get("based_on") or []:
        task_id = (entry or {}).get("task_id", "")
        prior_path = draft_path(root, task_id) if task_id else None
        if prior_path is not None:
            prior = load_draft(prior_path)
            inherited_references.update(str(r) for r in (prior.front.get("carries") or []))
    for reference in sorted(carries | closes | inherited_references):
        result = resolve_reference(reference, "question reference")
        if result is not None:
            resolved[reference] = result

    log_rows = table_rows(draft.sections.get("⑪", ""), LOG_COLUMNS) or []
    declined_rows: dict[str, list[dict[str, str]]] = {}
    for row in log_rows:
        if row.get("結果") == "不承接":
            for reference in question_references_in_text(row.get("分岔", "")):
                declined_rows.setdefault(reference, []).append(row)
    for reference in sorted(set(declined_rows) - set(resolved)):
        result = resolve_reference(reference, "不承接 reference")
        if result is not None:
            resolved[reference] = result

    declined = set(declined_rows)

    for entry in front.get("based_on") or []:
        task_id = (entry or {}).get("task_id", "")
        prior_path = draft_path(root, task_id) if task_id else None
        if prior_path is None:
            continue
        prior = load_draft(prior_path)
        inherited_references = {str(r) for r in (prior.front.get("carries") or [])}
        for row in own_questions(prior):
            status = row.get("狀態", "").strip()
            kind = question_status_kind(status)
            key = question_reference(task_id, row["ID"])
            if kind is None:
                errors.append(f"PRIOR: predecessor question {key} has an invalid status '{status}'")
            if kind == "closed":
                continue
            if key not in carries and key not in declined:
                errors.append(f"ORPHAN: predecessor question {key} is neither carried nor declined with an exact reference in ⑪")

        for reference in sorted(inherited_references):
            if reference in carries:
                continue
            if reference not in declined:
                errors.append(f"ORPHAN: inherited predecessor question {reference} is not carried or declined with an exact reference in ⑪")
    return errors


def visible_text(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".html":
        text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return text


def check_execution_outputs(draft: Draft) -> list[str]:
    """D2: official task outputs require an agreed draft and both approval links."""
    if draft.path.name != "direction-draft.md":
        return []
    if draft.front.get("stage") == "agreed" and has_url(draft.front.get("owner_purpose_confirmed")) and has_url(draft.front.get("fake_headline_approved")):
        return []

    folder = draft.path.parent
    outputs: set[Path] = set()
    for directory in (folder / "results", folder / "runs"):
        if directory.is_dir():
            outputs.update(path for path in directory.rglob("*") if path.is_file())
    for receipt in ("run_receipt.json", "run-receipt.json"):
        outputs.update(path for path in folder.rglob(receipt) if path.is_file())
    for relative in ("report.md", "web-report/index.html"):
        path = folder / relative
        if path.is_file():
            outputs.add(path)
    return [f"D2: official output {path.relative_to(folder).as_posix()} exists before stage is agreed with both approval links" for path in sorted(outputs)]


def report_section(text: str, heading: str) -> str | None:
    """Body of the ``## <heading>`` section of a report, or None when it is absent."""
    lines: list[str] | None = None
    for line in text.replace("\r\n", "\n").splitlines():
        if line.startswith("## "):
            if lines is not None:
                break
            lines = [] if line[3:].strip() == heading else None
        elif lines is not None:
            lines.append(line)
    return None if lines is None else "\n".join(lines)


def check_closeout(draft: Draft) -> list[str]:
    """R5: the frozen draft keeps promises only; ``report.md`` carries the delivery comparison."""
    folder = draft.path.parent
    report = folder / "report.md"
    if draft.path.name != "direction-draft.md" or draft.front.get("stage") != "agreed" or not report.is_file():
        return []
    errors: list[str] = []
    marker = f"擁有者原話目的：{draft.front.get('owner_purpose')}"
    for target in (report, folder / "web-report" / "index.html"):
        if not target.is_file():
            errors.append(f"R5: {target.name} is missing")
        elif marker not in visible_text(target):
            errors.append(f"R5: {target.name} lacks the verbatim owner purpose line")
    if any("實際交付" in header for header, _ in tables(draft.sections.get("⑩", ""))[0:1]):
        errors.append("R5: the frozen draft must not carry 實際交付; write it in report.md")
    section = report_section(report.read_text(encoding="utf-8"), DELIVERY_HEADING)
    delivered = table_rows(section, DELIVERY_COLUMNS) if section is not None else None
    if delivered is None:
        return [*errors, f"R5: report.md lacks a '## {DELIVERY_HEADING}' table with columns {DELIVERY_COLUMNS}"]
    by_promise = {row["承諾"]: row.get("實際交付", "").strip() for row in delivered}
    for row in table_rows(draft.sections.get("⑩", ""), PROMISE_COLUMNS) or []:
        if row["承諾"] not in by_promise:
            errors.append(f"R5: report.md '{DELIVERY_HEADING}' has no row for promise '{row['承諾']}'")
        elif not by_promise[row["承諾"]]:
            errors.append(f"R5: report.md '{DELIVERY_HEADING}' row '{row['承諾']}' has an empty 實際交付")
    return errors


def validate_draft(path: Path, root: Path = ROOT) -> list[str]:
    draft = load_draft(path)
    errors = check_structure(draft)
    if errors and any(error.startswith(("FIELD", "SECTION")) for error in errors):
        return errors
    for check in (check_log_and_questions, check_promises, check_gate, check_multiples, check_execution_outputs, check_closeout):
        errors.extend(check(draft))
    errors.extend(check_predecessors(draft, root))
    return errors


def repo_drafts() -> list[Path]:
    return sorted((ROOT / "tasks").glob("*/direction-draft.md")) + sorted(EXAMPLES.glob("direction-draft-*.md"))


def codes(errors: list[str]) -> set[str]:
    return {error.split(":", 1)[0] for error in errors}


def test_template_has_every_field_and_section() -> None:
    draft = load_draft(TEMPLATE)
    assert [e for e in check_structure(draft) if not e.startswith("PURPOSE")] == []
    assert table_rows(draft.sections["⑩"], PROMISE_COLUMNS) is not None
    assert table_rows(draft.sections["⑪"], LOG_COLUMNS) is not None
    assert table_rows(draft.sections["⑫"], QUESTION_COLUMNS) is not None
    assert draft.front["stage"] == "discussing"


@pytest.mark.parametrize("path", repo_drafts(), ids=lambda p: p.parent.name if p.name == "direction-draft.md" else p.stem)
def test_repository_drafts_satisfy_the_contract(path: Path) -> None:
    assert validate_draft(path) == []
    assert load_draft(path).front["task_id"] in path.as_posix()


def test_documented_examples_exist() -> None:
    assert {p.name for p in EXAMPLES.glob("direction-draft-*.md")} >= {
        "direction-draft-20261021-momentum-only-doubling.md",
        "direction-draft-20261024-strength-weakening-flags.md",
    }


FIXTURE_EXPECTATIONS = {
    "ok-minimal": set(),
    "pr113-title-overpromise": {"R3"},
    "log-missing-reason": {"LOG-REASON"},
    "agreed-without-approval": {"GATE"},
    "fake-headline-has-digits": {"HEADLINE"},
    "orphaned-predecessor-question": {"ORPHAN"},
}


@pytest.mark.parametrize("case", sorted(FIXTURE_EXPECTATIONS))
def test_fixture_outcomes(case: str) -> None:
    root = FIXTURES / case
    assert root.is_dir()
    target = root / "tasks" / f"20261101-{case}" / "direction-draft.md"
    assert target.is_file()
    errors = validate_draft(target, root)
    if FIXTURE_EXPECTATIONS[case]:
        assert FIXTURE_EXPECTATIONS[case] <= codes(errors), errors
    else:
        assert errors == []


@pytest.mark.parametrize(
    "relative",
    [
        "results/summary.json",
        "runs/run-1/summary.json",
        "run_receipt.json",
        "run-receipt.json",
        "preview/run_receipt.json",
        "report.md",
        "web-report/index.html",
    ],
)
def test_unapproved_draft_rejects_official_outputs(tmp_path: Path, relative: str) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "ok-minimal", root)
    folder = root / "tasks" / "20261101-ok-minimal"
    (folder / "preview").mkdir()
    (folder / "preview" / "index.html").write_text("draft preview", encoding="utf-8")
    output = folder / relative
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("synthetic output", encoding="utf-8")

    errors = validate_draft(folder / "direction-draft.md", root)
    assert any(error.startswith("D2:") and relative in error for error in errors), errors


def test_unapproved_draft_allows_preview_and_empty_output_directories(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "ok-minimal", root)
    folder = root / "tasks" / "20261101-ok-minimal"
    (folder / "results").mkdir()
    (folder / "runs").mkdir()
    (folder / "preview").mkdir()
    (folder / "preview" / "index.html").write_text("draft preview", encoding="utf-8")

    assert validate_draft(folder / "direction-draft.md", root) == []


def test_agreed_draft_with_both_approval_links_may_have_execution_outputs(tmp_path: Path) -> None:
    root, draft, _ = agreed_copy(tmp_path)
    folder = draft.parent
    (folder / "results").mkdir()
    (folder / "results" / "summary.json").write_text("{}", encoding="utf-8")
    (folder / "runs").mkdir()
    (folder / "runs" / "summary.json").write_text("{}", encoding="utf-8")
    (folder / "run_receipt.json").write_text("{}", encoding="utf-8")

    assert validate_draft(draft, root) == []


def test_agreed_draft_without_approval_links_cannot_have_outputs(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "agreed-without-approval", root)
    folder = root / "tasks" / "20261101-agreed-without-approval"
    (folder / "results").mkdir()
    (folder / "results" / "summary.json").write_text("{}", encoding="utf-8")

    assert any(error.startswith("D2:") for error in validate_draft(folder / "direction-draft.md", root))


def test_closes_alone_cannot_discharge_an_open_predecessor_question(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "orphaned-predecessor-question", root)
    folder = root / "tasks" / "20261101-orphaned-predecessor-question"
    draft = folder / "direction-draft.md"
    text = draft.read_text(encoding="utf-8").replace("closes: []", "closes: [20261031-ok-prior#Q1]", 1)
    draft.write_text(text, encoding="utf-8")

    errors = validate_draft(draft, root)
    assert any(error.startswith("QUESTION-LIFECYCLE:") and "must also appear in carries" in error for error in errors)
    assert any(error.startswith("ORPHAN:") and "20261031-ok-prior#Q1" in error for error in errors)


def test_planned_close_is_valid_when_the_unresolved_question_is_carried(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "ok-minimal", root)
    folder = root / "tasks" / "20261101-ok-minimal"
    draft = folder / "direction-draft.md"
    text = draft.read_text(encoding="utf-8").replace("closes: []", "closes: [20261031-ok-prior#Q1]", 1)
    draft.write_text(text, encoding="utf-8")

    assert validate_draft(draft, root) == []


def test_noncarry_matches_exact_question_id_not_a_q1_substring_of_q10(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "orphaned-predecessor-question", root)
    prior = root / "tasks" / "20261031-ok-prior" / "direction-draft.md"
    prior_text = prior.read_text(encoding="utf-8")
    q1_row = re.search(r"^\| Q1\s+\|.*\| open \|$", prior_text, flags=re.M)
    assert q1_row is not None
    prior_text = prior_text[: q1_row.end()] + "\n| Q10 | 另一個問題 | L2 | 未評估 | 另立研究 | open |" + prior_text[q1_row.end() :]
    prior.write_text(prior_text, encoding="utf-8")

    draft = root / "tasks" / "20261101-orphaned-predecessor-question" / "direction-draft.md"
    text = draft.read_text(encoding="utf-8")
    marker = "\n## ⑫"
    head, separator, tail = text.partition(marker)
    assert separator
    declined = "\n| L2 | 2026-10-25 | Codex | 不承接 20261031-ok-prior#Q10 | 不承接 | 本稿不處理 Q10 | 對話 2026-10-25：「本次不處理」 | 否 |\n"
    draft.write_text(head.rstrip() + declined + separator + tail, encoding="utf-8")

    errors = validate_draft(draft, root)
    assert any(error.startswith("ORPHAN:") and "20261031-ok-prior#Q1" in error for error in errors), errors
    assert not any(error.startswith("ORPHAN:") and "20261031-ok-prior#Q10" in error for error in errors), errors


def test_invalid_predecessor_question_status_is_reported_and_not_ignored(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "ok-minimal", root)
    prior = root / "tasks" / "20261031-ok-prior" / "direction-draft.md"
    prior_text = prior.read_text(encoding="utf-8")
    prior.write_text(prior_text.replace("| open |", "| opne |", 1), encoding="utf-8")

    draft = root / "tasks" / "20261101-ok-minimal" / "direction-draft.md"
    text = draft.read_text(encoding="utf-8").replace("carries: [20261031-ok-prior#Q1]", "carries: []", 1)
    draft.write_text(text, encoding="utf-8")

    errors = validate_draft(draft, root)
    assert any("predecessor question 20261031-ok-prior#Q1 has an invalid status 'opne'" in error for error in errors)
    assert any(error.startswith("ORPHAN:") and "20261031-ok-prior#Q1" in error for error in errors)


def test_inherited_predecessor_carry_cannot_disappear_in_a_later_draft(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "ok-minimal", root)
    older_id = "20261030-older"
    older_folder = root / "tasks" / older_id
    older_folder.mkdir(parents=True)
    prior = root / "tasks" / "20261031-ok-prior" / "direction-draft.md"
    prior_text = prior.read_text(encoding="utf-8").replace("task_id: 20261031-ok-prior", f"task_id: {older_id}", 1)
    (older_folder / "direction-draft.md").write_text(prior_text, encoding="utf-8")
    parent_text = prior.read_text(encoding="utf-8").replace("carries: []", f"carries: [{older_id}#Q1]", 1)
    prior.write_text(parent_text, encoding="utf-8")

    draft = root / "tasks" / "20261101-ok-minimal" / "direction-draft.md"
    errors = validate_draft(draft, root)
    assert any(error.startswith("ORPHAN:") and f"{older_id}#Q1" in error for error in errors), errors


def test_pr113_title_is_caught_and_its_fix_passes() -> None:
    root = FIXTURES / "pr113-title-overpromise"
    path = root / "tasks" / "20261101-pr113-title-overpromise" / "direction-draft.md"
    assert any(e.startswith("R3") and "10" in e for e in validate_draft(path, root))
    fixed = path.read_text(encoding="utf-8").replace("哪些轉弱訊號讓 2／3／5／10 倍機率下降？", "哪些轉弱訊號讓 2 倍機率下降？（另附 3／5／10 倍，次要）")
    assert fixed != path.read_text(encoding="utf-8")
    copy = path.with_name("fixed.md")
    try:
        copy.write_text(fixed, encoding="utf-8")
        assert validate_draft(copy, root) == []
    finally:
        copy.unlink(missing_ok=True)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("讓 2／3／5／10 倍機率下降", {2.0, 3.0, 5.0, 10.0}),
        ("2、3 倍與 5 倍", {2.0, 3.0, 5.0}),
        ("能解釋多少翻倍與大漲機率", {2.0}),
        ("三倍與十倍", {3.0, 10.0}),
        ("條件門檻 1.6 倍且 2.5 倍，結果目標 2 倍", {2.0}),
        ("沒有倍數", set()),
    ],
)
def test_multiple_extraction(text: str, expected: set[float]) -> None:
    mentions, errors = outcome_multiples(text, [1.6, 2.5])
    assert {m.value for m in mentions} == expected
    assert errors == []


def test_range_is_ambiguous() -> None:
    assert outcome_multiples("2–10 倍", [])[1]


def test_secondary_must_share_the_bracket() -> None:
    front = {"outcome_multiples": {"primary": [2], "secondary": [3, 5]}, "condition_thresholds": []}
    assert check_promised_multiples("t", "讓 2 倍下降（另附 3／5 倍，次要）", front)[0] == []
    assert check_promised_multiples("t", "讓 2 倍下降，另附 3／5 倍，次要", front)[0]
    assert check_promised_multiples("t", "讓 2 倍下降（另附 3／10 倍，次要）", front)[0]
    assert check_promised_multiples("h", "次要（附表）：3／5 倍不構成結論", front)[0] == []


def test_undefined_outcome_term_is_blocked(tmp_path: Path) -> None:
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "ok-minimal", root)
    draft = root / "tasks" / "20261101-ok-minimal" / "direction-draft.md"
    text = draft.read_text(encoding="utf-8")
    flagged = text.replace('title: "強勢條件成立後', 'title: "強勢條件成立後的大漲', 1)
    assert flagged != text
    draft.write_text(flagged, encoding="utf-8")
    assert "R1b" in codes(validate_draft(draft, root))
    defined = flagged.replace("title_outcome_multiples:", "title_outcome_terms: {大漲: 一年內最高收盤達起點 1.5 倍以上}\ntitle_outcome_multiples:", 1)
    draft.write_text(defined, encoding="utf-8")
    assert "R1b" not in codes(validate_draft(draft, root))


PR_URL = "https://github.com/TaiwanCCyoyo/stock-research/pull/176"
VALID_CONFIRMATION = {
    "kind": "owner_verified",
    "pr": PR_URL,
    "revision": "a" * 40,
    "statement": "擁有者確認目的與假頭條",
    "source": "Claude Code 對話 2026-12-14",
}


def legacy_copy(tmp_path: Path) -> tuple[Path, Path]:
    """Agreed draft in the old tick format, citing links only (no owner_confirmation)."""
    root = tmp_path / "root"
    shutil.copytree(FIXTURES / "agreed-without-approval", root)
    draft = root / "tasks" / "20261101-agreed-without-approval" / "direction-draft.md"
    text = draft.read_text(encoding="utf-8")
    text = re.sub(r"^owner_purpose_confirmed:.*$", f"owner_purpose_confirmed: {PR_URL}#c1", text, flags=re.M)
    text = re.sub(r"^fake_headline_approved:.*$", f"fake_headline_approved: {PR_URL}#c2", text, flags=re.M)
    draft.write_text(text, encoding="utf-8")
    return root, draft


def agreed_copy(tmp_path: Path, record: dict | None = VALID_CONFIRMATION, decision: bool = True) -> tuple[Path, Path, dict]:
    """Agreed draft in the owner_confirmation format; ``record=None`` omits the block."""
    root, draft = legacy_copy(tmp_path)
    text = draft.read_text(encoding="utf-8")
    if record is not None:
        text = text.replace("open_choices:", f"owner_confirmation: {json.dumps(record, ensure_ascii=False)}\nopen_choices:", 1)
    choice = "- C1 決定：固定觀察點 L20；放棄 L10，因為太短" if decision else "- C1 待確認"
    text = re.sub(r"^- \[x\] C1.*$", choice, text, flags=re.M)
    draft.write_text(text, encoding="utf-8")
    return root, draft, load_draft(draft).front


def write_report(folder: Path, front: dict, delivery: str | None, *, web: bool = True) -> None:
    purpose = front["owner_purpose"]
    body = f"報告\n\n擁有者原話目的：{purpose}\n"
    if delivery is not None:
        body += f"\n## {DELIVERY_HEADING}\n\n{delivery}\n"
    (folder / "report.md").write_text(body, encoding="utf-8")
    if web:
        (folder / "web-report").mkdir(exist_ok=True)
        (folder / "web-report" / "index.html").write_text(f"<p>擁有者原話目的：{html.escape(purpose)}</p>", encoding="utf-8")


def delivery_table(draft: Path, *, drop: int | None = None, blank: int | None = None) -> str:
    promises = [row["承諾"] for row in table_rows(load_draft(draft).sections["⑩"], PROMISE_COLUMNS) or []]
    lines = ["| 承諾 | 實際交付 |", "| --- | --- |"]
    for index, promise in enumerate(promises):
        if index != drop:
            lines.append(f"| {promise} | {'' if index == blank else '已交付'} |")
    return "\n".join(lines)


def test_closeout_requires_verbatim_purpose(tmp_path: Path) -> None:
    root, draft, front = agreed_copy(tmp_path)
    folder = draft.parent
    (folder / "report.md").write_text("報告\n", encoding="utf-8")
    assert "R5" in codes(validate_draft(draft, root))
    write_report(folder, front, delivery_table(draft))
    assert validate_draft(draft, root) == []


def test_closeout_passes_only_with_frozen_draft_and_complete_report_section(tmp_path: Path) -> None:
    root, draft, front = agreed_copy(tmp_path)
    frozen = draft.read_text(encoding="utf-8")
    write_report(draft.parent, front, delivery_table(draft))
    assert validate_draft(draft, root) == []
    assert draft.read_text(encoding="utf-8") == frozen
    assert "實際交付" not in frozen


def test_closeout_fails_without_delivery_section_or_rows(tmp_path: Path) -> None:
    root, draft, front = agreed_copy(tmp_path)
    folder = draft.parent
    write_report(folder, front, None)
    assert any("lacks" in e for e in validate_draft(draft, root))
    write_report(folder, front, delivery_table(draft, drop=0))
    assert any("has no row for promise" in e for e in validate_draft(draft, root))
    write_report(folder, front, delivery_table(draft, blank=0))
    assert any("empty 實際交付" in e for e in validate_draft(draft, root))
    (folder / "web-report" / "index.html").unlink()
    write_report(folder, front, delivery_table(draft), web=False)
    assert any("index.html is missing" in e for e in validate_draft(draft, root))


def test_closeout_rejects_delivery_column_inside_frozen_draft(tmp_path: Path) -> None:
    root, draft, front = agreed_copy(tmp_path)
    write_report(draft.parent, front, delivery_table(draft))
    text = draft.read_text(encoding="utf-8")
    head, mark, tail = text.partition("## ⑩")
    edited = head + mark + re.sub(r"對應主格\s*\|", "對應主格 | 實際交付 |", tail, count=1)
    assert edited != text
    draft.write_text(edited, encoding="utf-8")
    assert any("frozen draft" in e for e in validate_draft(draft, root))


def gate_errors(tmp_path: Path, **kwargs: object) -> list[str]:
    root, draft, _ = agreed_copy(tmp_path, **kwargs)  # type: ignore[arg-type]
    return [e for e in validate_draft(draft, root) if e.startswith("GATE")]


def test_owner_confirmation_passes_for_both_kinds(tmp_path: Path) -> None:
    for kind in sorted(CONFIRMATION_KINDS):
        assert gate_errors(tmp_path / kind, record={**VALID_CONFIRMATION, "kind": kind}) == []


def test_owner_verified_accepts_a_self_merge_description_as_source(tmp_path: Path) -> None:
    source = "擁有者 2026-12-14 在手機上自己按合併並在對話中提到；合併的 revision 即他看過的那版"
    assert gate_errors(tmp_path, record={**VALID_CONFIRMATION, "kind": "owner_verified", "source": source}) == []


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "owner_verified"},  # shared login / merge record alone: no statement or source
        {"kind": "relayed_by_jean", "pr": PR_URL, "revision": "a" * 40},
        {**VALID_CONFIRMATION, "kind": "TaiwanCCyoyo"},
        {**VALID_CONFIRMATION, "revision": "abc123"},
        {**VALID_CONFIRMATION, "revision": "A" * 40},
        {**VALID_CONFIRMATION, "pr": "https://example.com/pull/176"},
        {**VALID_CONFIRMATION, "pr": "https://github.com/someone/else/pull/176"},
        {**VALID_CONFIRMATION, "pr": PR_URL + "#issuecomment-1"},
        {**VALID_CONFIRMATION, "statement": "  "},
        {**VALID_CONFIRMATION, "source": "https://github.com/TaiwanCCyoyo/stock-research/pull/176#issuecomment-9"},
        {**VALID_CONFIRMATION, "source": "待確認"},
    ],
)
def test_owner_confirmation_rejects_unverifiable_records(tmp_path: Path, bad: dict) -> None:
    assert gate_errors(tmp_path, record=bad)


def test_confirmation_must_cite_the_same_pr_as_the_approval_links(tmp_path: Path) -> None:
    other = {**VALID_CONFIRMATION, "pr": PR_URL.replace("/176", "/177")}
    assert any("same PR" in e for e in gate_errors(tmp_path / "a", record=other))
    root, draft, _ = agreed_copy(tmp_path / "b")
    text = draft.read_text(encoding="utf-8").replace("fake_headline_approved: " + PR_URL, "fake_headline_approved: " + PR_URL.replace("/176", "/9"), 1)
    draft.write_text(text, encoding="utf-8")
    assert any("fake_headline_approved" in e and "same PR" in e for e in validate_draft(draft, root))


def test_new_agreed_draft_cannot_omit_confirmation_to_use_the_legacy_format(tmp_path: Path) -> None:
    errors = gate_errors(tmp_path, record=None)
    assert any("owner_confirmation" in e for e in errors)
    root, draft = legacy_copy(tmp_path / "legacy")
    assert any("owner_confirmation" in e for e in validate_draft(draft, root))


def test_retired_merge_fields_are_rejected(tmp_path: Path) -> None:
    root, draft, _ = agreed_copy(tmp_path)
    text = draft.read_text(encoding="utf-8").replace("open_choices:", "merged_by: Jean\nopen_choices:", 1)
    draft.write_text(text, encoding="utf-8")
    assert any("merged_by is retired" in e for e in validate_draft(draft, root))


def test_confirmed_draft_still_needs_decisions_and_links(tmp_path: Path) -> None:
    assert any("no recorded decision" in e for e in gate_errors(tmp_path / "a", decision=False))
    root, draft, _ = agreed_copy(tmp_path / "b")
    text = re.sub(r"^owner_purpose_confirmed:.*$", "owner_purpose_confirmed: null", draft.read_text(encoding="utf-8"), flags=re.M)
    draft.write_text(text, encoding="utf-8")
    assert any("owner_purpose_confirmed" in e for e in validate_draft(draft, root))


def test_legacy_tick_format_is_allowed_only_for_the_allowlisted_task(tmp_path: Path) -> None:
    root, draft = legacy_copy(tmp_path)
    legacy_id = sorted(LEGACY_TICK_TASKS)[0]
    moved = root / "tasks" / legacy_id
    shutil.move(str(draft.parent), str(moved))
    target = moved / "direction-draft.md"
    target.write_text(target.read_text(encoding="utf-8").replace("task_id: 20261101-agreed-without-approval", f"task_id: {legacy_id}", 1), encoding="utf-8")
    assert "- [x] C1" in target.read_text(encoding="utf-8")
    assert validate_draft(target, root) == []
    # same legacy shape under a different folder/task id is refused
    other_root, other = legacy_copy(tmp_path / "other")
    assert any("owner_confirmation" in e for e in validate_draft(other, other_root))


def test_fixture_drafts_are_text_files_without_python_modules() -> None:
    assert not list(FIXTURES.rglob("*.py"))
