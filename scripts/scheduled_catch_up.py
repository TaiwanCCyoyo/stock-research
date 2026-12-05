"""Run missed nightly scheduled tasks one at a time after logon or resume (Windows).

    uv run python -m scripts.scheduled_catch_up            # run the catch-up
    uv run python -m scripts.scheduled_catch_up --dry-run  # print the plan only

See docs/en/research-derived-data.md (開機後依序補跑).
"""

from __future__ import annotations

import argparse
import logging
import os

from research_core import scheduled_catch_up as catch_up

LOGGER = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="print what would run; start and wait for nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    LOGGER.info("starting scheduled catch-up pid=%d dry_run=%s", os.getpid(), args.dry_run)
    if not catch_up.is_windows():
        LOGGER.warning("not Windows; nothing to do")
        return 0
    if args.dry_run:
        catch_up.plan()
    else:
        catch_up.run_catch_up()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
