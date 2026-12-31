"""Closeout tables for the volume-terrain report: P5 result counts and P4 denominators.

Reads only the saved phase-two `full/summary.json`; it does not read prices, does not refit a
model and does not re-run the population. It checks the file's SHA-256 against the value recorded
in `phase2.md` first, then prints Markdown tables for `report.md`:

- P5: the main-sample events of each comparison that are CORE on the event day, by result
  (`main_core_detail_counts`), with shares, and the main events whose CORE could not be decided.
- P4: the continuation, retreat and undecided counts behind each share, by prior touches and by
  test-ratio tertile (undecided = n - continuation - retreat), with the tertile cut points.

Usage::

    uv run python tasks/20261218-volume-terrain/closeout_tables.py --summary <research root>/tasks/20261218-volume-terrain/phase2/full/summary.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

FULL_SUMMARY_SHA256 = (
    "a0e196fc1ffcacd8e54a1d327e79ad326399fcfca6de11671f256ab79a58b1e4"  # pragma: allowlist secret (SHA-256 of a saved result file, recorded in phase2.md)
)
LABELS = {"touch:up": "題 1 觸碰｜往上", "touch:down": "題 1 觸碰｜往下", "cross:up": "題 2 穿越｜往上", "cross:down": "題 2 穿越｜往下"}
TOUCH_DETAILS = (("rejected", "擋回"), ("pressed", "壓入"), ("crossed", "當天就穿越"))
CROSS_DETAILS = (("continuation", "延續"), ("retreat", "縮回"), ("undecided", "未決"), ("unknown", "未知"))
TOUCH_GROUPS = ("0", "1", "2", "3+")
TERTILES = (("low", "低"), ("middle", "中"), ("high", "高"))


def _share(part: int, whole: int) -> str:
    return f"{part:,}（{part / whole:.1%}）" if whole else f"{part:,}（—）"


def p5_table(comparisons: dict[str, Any]) -> str:
    lines = [
        "| 比較 | CORE 主樣本 | 結果分布 | CORE 判斷不了 |",
        "| --- | ---: | --- | ---: |",
    ]
    for key, name in LABELS.items():
        p5 = comparisons[key]["p5"]
        counts: dict[str, int] = p5["main_core_detail_counts"]
        total = sum(counts.values())
        details = TOUCH_DETAILS if key.startswith("touch") else CROSS_DETAILS
        extra = sorted(set(counts) - {d for d, _ in details})
        if extra:
            raise SystemExit(f"{key}: unexpected result labels {extra}")
        cells = "、".join(f"{word} {_share(int(counts.get(d, 0)), total)}" for d, word in details)
        lines.append(f"| {name} | {total:,} | {cells} | {int(p5['main_events_with_undecidable_core_atom']):,} |")
    return "\n".join(lines)


def _group_row(label: str, cell: dict[str, Any]) -> str:
    n, cont, ret = int(cell["n"]), int(cell["continuation"]), int(cell["retreat"])
    undecided = n - cont - ret
    if undecided < 0:
        raise SystemExit(f"{label}: continuation + retreat exceeds n")
    return f"| {label} | {n:,} | {_share(cont, n)} | {_share(ret, n)} | {_share(undecided, n)} |"


def p4_tables(comparisons: dict[str, Any]) -> str:
    blocks: list[str] = []
    for key in ("cross:up", "cross:down"):
        p4 = comparisons[key]["p4"]
        cuts = p4["cut_points"]
        header = ["| 分組 | 事件（分母） | 延續 | 縮回 | 未決 |", "| --- | ---: | ---: | ---: | ---: |"]
        rows = [_group_row(f"先前觸碰 {g} 次", p4["by_touches"][g]) for g in TOUCH_GROUPS]
        rows += [_group_row(f"測試量比{word}", p4["by_test_ratio_tertile"][t]) for t, word in TERTILES]
        cut_text = "—" if cuts is None else f"{cuts[0]:.4g}、{cuts[1]:.4g}"
        blocks.append(
            "\n".join([
                f"**{LABELS[key]}**（坡頂比較的事件 {int(p4['n_finite']):,} 個；測試量比三分位切點 {cut_text}）",
                "",
                *header,
                *rows,
            ])
        )
    return "\n\n".join(blocks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--summary", type=Path, required=True, help="phase2/full/summary.json under the research data root")
    parser.add_argument("--expected-sha256", default=FULL_SUMMARY_SHA256, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    raw = args.summary.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != args.expected_sha256:
        print(f"summary.json SHA-256 {digest} does not match the recorded {args.expected_sha256}", file=sys.stderr)
        return 2
    comparisons = json.loads(raw)["comparisons"]
    print(f"summary.json SHA-256 {digest}\n")
    print("### P5 主樣本各結果數（CORE 子集）\n")
    print(p5_table(comparisons))
    print("\n### P4 彈簧床各組的分母\n")
    print(p4_tables(comparisons))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
