"""Validated, one-stock-at-a-time access to the local WP0 diagnostic outputs."""

import json
from pathlib import Path
from typing import Any, Self, cast

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from numpy.typing import NDArray

from research_core.momentum_only_v1 import CUTOFF, pr17_calendar, pr17_codes
from research_core.pattern_stops_events_v1 import cooled_days
from research_core.run_receipt import changed_results
from research_core.scratch_runs import read_run
from research_core.shared_data import shared_data_root

TASK = "20261105-pattern-stops-high-multiples"
V3 = "astra-wave3-20261218-b"
V5 = "astra-wave5-20261218-a"


def location(name: str) -> Path:
    return shared_data_root() / "scratch" / TASK / name


def verify(folder: Path, definition: str, files: list[str]) -> dict[str, Any]:
    folder = Path(folder).resolve()
    label = read_run(folder)
    if label["state"] != "complete" or label["task"] != TASK:
        raise ValueError("not a complete WP0 run")
    receipt = folder / "run-receipt.json"
    r = json.loads(receipt.read_bytes())
    if r["run_id"] != label["run"] or r["definition"] != definition:
        raise ValueError("run identity mismatch")
    if set(r["results"]) != set(files):
        raise ValueError("unexpected output contract")
    for k, v in r["results"].items():
        if Path(v["path"]).resolve() != folder / k:
            raise ValueError("wrong result location")
    if changed_results(receipt):
        raise ValueError("damaged results")
    return json.loads((folder / "report.json").read_bytes())


def signal(d: pd.DataFrame, *names: str, cool: bool = True) -> NDArray[np.bool_]:
    # An unknown (int8 -1) must never become a member by casting it to bool.
    if not names:
        raise ValueError("give at least one raw flag")
    valid = set(d.attrs["flags"])
    if not set(names) <= valid:
        raise ValueError("expected daily event flags")
    values = d[list(names)].to_numpy()
    if not np.isin(values, [-1, 0, 1]).all():
        raise ValueError("invalid tri-state")
    members = (values == 1).all(axis=1)
    eligible = d["eligible"].to_numpy(dtype=bool)
    return cooled_days(members, eligible) if cool else members & eligible


class Archive:
    """Always verify files once, then read any number of stocks. Blank J outside events is intentional."""

    def __init__(self, main: Path | str | None = None, motion: bool | str | Path = True) -> None:
        self.folder = Path(main or location(V3))
        self.report = verify(self.folder, "astra-wave3-local-20261218", ["measure.json", "report.json", "daily.parquet"])
        self.codes: list[str] = self.report["codes"]
        self.calendar = pr17_calendar()
        if self.codes != pr17_codes() or self.report["as_of"] != CUTOFF:
            raise ValueError("not full PR17")
        self.groups = {code: i for i, code in enumerate(self.codes)}
        self.reader = pq.ParquetFile(self.folder / "daily.parquet")
        if self.reader.num_row_groups != len(self.codes) or self.reader.metadata.num_rows != len(self.codes) * len(self.calendar):
            raise ValueError("bad census")
        self.extra = None
        if motion:
            path = location(V5) if motion is True else Path(motion)
            more = verify(path, "astra-motion-local-20261218", ["events.parquet", "report.json"])
            if more["parent"] != self.folder.name or more["generation"] != self.report["generation"] or more["as_of"] != CUTOFF:
                raise ValueError("mismatched parent")
            self.extra = pd.read_parquet(path / "events.parquet").groupby("Code")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.reader.close()

    def stock(self, code: str) -> pd.DataFrame:
        block = self.reader.read_row_group(self.groups[code]).to_pandas()
        if not block.Code.eq(code).all() or not pd.DatetimeIndex(block.Date).equals(self.calendar):
            raise ValueError("misaligned stock")
        d = block.set_index("Date")
        flags = list(self.report["counts"])
        if self.extra is not None:
            e = cast(pd.DataFrame, self.extra.get_group(code)) if code in self.extra.groups else None
            for side in ("w", "m"):
                values = d[side + "_all"].copy()
                rows = d.index[values == 1]
                legs = None
                if len(rows):
                    if e is None:
                        raise ValueError("missing J rows")
                    legs = e[e.side == side].set_index("Date")
                    if not legs.index.equals(rows):
                        raise ValueError("misaligned J rows")
                    values.loc[rows] = legs.persistent.astype("int8")
                d[side + "_J"] = values
                flags.append(side + "_J")
                for col in ("J1", "J2", "J3"):
                    d[side + "_" + col] = legs[col].reindex(d.index) if legs is not None else np.nan
        d.attrs["flags"] = flags
        return d
