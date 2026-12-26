"""Calibration of the registered comparison on invented events: how often does a useless condition look useful?

The acceptable error rates were committed in `calibration.md` before this ran. The invented histories and the counting
over them are `research_core/lp_support_calibration_v1.py`; here are only the worlds, the seeds and the output file. One
history has about 1,900 stocks and 23,000 decided events in the scored years. One that stops on the way stays in the
1,000 and is reported as stopped; rates that only make sense for an estimated gap also say over how many.

Usage:
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/calibrate.py --scenario all --workers 4 --out <file.json>
    PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/calibrate.py --rounds-check --workers 4 --out <file.json>
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from research_core import lp_support_model_v1 as model
from research_core.lp_support_calibration_v1 import one_history, rounds_check, summarize

HISTORIES = 1_000
FEW_ROUNDS = 1_000  # enough for a quick look, not for the final run: see `--rounds-check` in `calibration.md`
SEED = 9_000_000  # the final run's own numbers; trials used seeds under 400,000, the first final run 7,000,000 to 7,801,998
CHECK_SEED, CHECK_HISTORIES, CHECK_SCENARIOS = 11_000_000, 60, ("3", "6")  # 1,000 against the study's 10,000 rounds
SCENARIOS: dict[str, dict[str, float | bool]] = {
    "1 useless, tied to past returns": {},
    "2 useless, stocks move together": {"shock": 0.6},
    "3 useless, right in some years and wrong in others": {"shock": 0.3, "tilt": 0.35},
    "3b the same, stronger": {"shock": 0.3, "tilt": 0.6},
    "4 useless, nearly every event in the same cells": {"ties": True},
    "5 as 3, near the smallest allowed sample": {"shock": 0.3, "tilt": 0.35, "keep": 0.28},
    "6 truly 3 points better": {"shock": 0.3, "tilt": 0.35, "effect": 0.175},
    "6b truly 5 points better": {"shock": 0.3, "tilt": 0.35, "effect": 0.28},
    "4b useless, most scores exactly equal": {"ties": True, "still": 0.7},  # last, so that no other scenario's seeds moved
}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", choices=("all", *(name.split()[0] for name in SCENARIOS)), nargs="+", default=["all"])
    parser.add_argument("--histories", type=int, default=HISTORIES)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--rounds", type=int, default=model.ROUNDS, help="resampling rounds inside one history; the study's own number by default")
    parser.add_argument("--rounds-check", action="store_true", help="only the check of 1,000 against 10,000 rounds")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    found: dict[str, Any] = json.loads(args.out.read_text(encoding="utf-8")) if args.out.is_file() else {}

    def keep(name: str, value: dict[str, Any]) -> None:
        found[name] = value
        args.out.write_text(json.dumps(found, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
        print(name, json.dumps(value, ensure_ascii=False), file=sys.stderr, flush=True)

    with ProcessPoolExecutor(args.workers) as pool:

        def run(seed: int, world: dict[str, float | bool], histories: int, rounds: int) -> list[dict[str, Any]]:
            return list(pool.map(one_history, [(seed + 2 * i, world, rounds) for i in range(histories)], chunksize=4))

        for number, (name, world) in enumerate(SCENARIOS.items()):
            short, seed = name.split()[0], args.seed + number * 100_000
            if args.rounds_check and short in CHECK_SCENARIOS:
                seed = CHECK_SEED + number * 100_000
                few, many = (run(seed, world, CHECK_HISTORIES, rounds) for rounds in (FEW_ROUNDS, model.ROUNDS))
                keep(f"rounds: {name}", {"world": world, "first_seed": seed, "rounds": [FEW_ROUNDS, model.ROUNDS], **rounds_check(few, many)})
            elif not args.rounds_check and ("all" in args.scenario or short in args.scenario):
                keep(name, {"world": world, "first_seed": seed, "rounds": args.rounds, **summarize(run(seed, world, args.histories, args.rounds))})


if __name__ == "__main__":
    main()
