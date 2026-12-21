"""Opus access. Daily scale at t is known after close t; use decisions only on confirmed_at."""

import argparse
import json
from pathlib import Path
from typing import cast

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from wave6_daily import DEFINITION, RUN
from wave6_memory import MODEL, RESULT
from wave_reader import location, verify

from research_core.momentum_only_v1 import CUTOFF, pr17_calendar, pr17_codes


class Sixth:
    def __init__(self, daily: str | Path | None = None, profiles: str | Path | None = None):
        self.folder = Path(daily or location(RUN))
        self.summary = verify(self.folder, DEFINITION, ["daily.parquet", "turns.parquet", "report.json"])
        peer = Path(profiles or location(RESULT))
        self.calibration = verify(peer, MODEL, ["profiles.parquet", "report.json"])
        if self.summary["generation"] != self.calibration["generation"] or {self.calibration["as_of"], self.summary["as_of"]} != {CUTOFF}:
            raise ValueError("inconsistent generations or cutoff")
        self.calendar = pr17_calendar()
        self.codes = pr17_codes()
        self.index = {v: k for k, v in enumerate(self.codes)}
        self.daily = pq.ParquetFile(self.folder / "daily.parquet")
        self.events = pq.ParquetFile(self.folder / "turns.parquet")
        self.profiles = pd.read_parquet(peer / "profiles.parquet")
        self.groups = self.profiles.groupby("Code", sort=False)
        if self.daily.num_row_groups != len(self.index):
            raise ValueError("incomplete archive")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.daily.close()
        self.events.close()

    def stock(self, code: str, until: str = CUTOFF) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        cut = pd.Timestamp(until)
        if cut > self.calendar[-1] or cut.tz is not None:
            raise ValueError("invalid cutoff")
        j = self.index[code]
        d = self.daily.read_row_group(j).to_pandas()
        if not d.Code.eq(code).all() or not pd.DatetimeIndex(d.Date).equals(self.calendar):
            raise ValueError("daily identity")
        e = (
            self.events.read_row_group(j).to_pandas()
            if self.events.num_row_groups == len(self.codes)
            else pd.read_parquet(self.folder / "turns.parquet", filters=[("Code", "=", code)])
        )
        if not e.Code.eq(code).all() or not (e.extreme < e.confirmed_at).all():
            raise ValueError("invalid event stream")
        p = self.groups.get_group(code) if code in self.groups.groups else self.profiles.iloc[:0]
        p = p.drop(columns=["misplaced"])
        return d.set_index("Date").loc[:cut], cast(pd.DataFrame, e[e.confirmed_at <= cut].copy()), cast(pd.DataFrame, p[p.origin <= cut].copy())

    def audit(self):
        n = ne = npf = known = 0
        methods = {"adaptive": 0, "smooth9": 0, "raw2": 0}
        for code in self.codes:
            d, e, p = self.stock(code)
            n += len(d)
            ne += len(e)
            npf += len(p)
            if not d.raw_turn.isin([-2, -1, 0, 1]).all() or not d.half_width.isin([-1, 1, 2, 4, 8, 16]).all():
                raise ValueError(code)
            both = d.dropna(subset=["small", "main", "large"])
            if not (both.small.le(both.main) & both.main.le(both.large)).all():
                raise ValueError("band order")
            eligible = d.eligible & (d.half_width > 0) & d.q64.notna() & (d.q4 > 0)
            known += int(eligible.sum())
            if len(e):
                ext = self.calendar.get_indexer(e.extreme)
                t = self.calendar.get_indexer(e.confirmed_at)
                if np.any(t < 0) or np.any(ext < 0) or np.any(ext + e.half_width.to_numpy() > t):
                    raise ValueError("too early " + code)
                for k, v in e.method[eligible.to_numpy()[t]].value_counts().items():
                    methods[k] += int(v)
            if len(p):
                np.testing.assert_allclose(p.own.to_numpy(), d.loc[p.origin, "q16"].to_numpy(), atol=1e-10, rtol=1e-10)
                np.testing.assert_allclose(p.combined.to_numpy(), (p.peers * p.bias).to_numpy())
        if n != self.summary["daily_rows"] or ne != self.summary["turn_rows"] or methods != self.summary["eligible_counts"] or npf != len(self.profiles):
            raise ValueError("incomplete data")
        return dict(rows=n, raw_turns_all_methods=ne, scale_grid=npf, eligible_width_days=known, methods=methods)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="4506")
    parser.add_argument("--until", default=CUTOFF)
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    with Sixth() as a:
        if args.audit:
            print(json.dumps(a.audit()))
        else:
            d, e, p = a.stock(args.code, args.until)
            print(d[["atr", "q16", "main", "half_width", "typical_days"]].tail(4).round(3))
            print(e[e.method == "adaptive"].tail(4).to_string(index=False))
            print(p[["origin", "atr", "own", "peers", "combined"]].tail(3).round(3).to_string(index=False))
