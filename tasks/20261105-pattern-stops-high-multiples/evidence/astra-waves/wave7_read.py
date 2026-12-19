"""Read-only WP0 day states. No signal or orders. Date is the close when known."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from wave7_daily import DEFINITION, FIELDS, KEYS, RUN, counts
from wave_reader import V3, Archive, location, verify

from research_core.momentum_only_v1 import CUTOFF, pr17_calendar, pr17_codes


class Seventh:
    def __init__(self, folder: str | Path | None = None):
        self.folder = Path(folder or location(RUN))
        self.summary = verify(self.folder, DEFINITION, ["daily.parquet", "report.json"])
        self.codes = pr17_codes()
        self.calendar = pr17_calendar()
        self.index = {v: k for k, v in enumerate(self.codes)}
        if self.summary["parent"] != V3 or self.summary["as_of"] != CUTOFF or self.summary["definition"] != DEFINITION:
            raise ValueError("wrong source")
        self.reader = pq.ParquetFile(self.folder / "daily.parquet")
        if self.reader.num_row_groups != len(self.codes):
            raise ValueError("incomplete archive")

    def __enter__(self):
        return self

    def __exit__(self, *args: object):
        self.reader.close()

    def stock(self, code: str, until: str = CUTOFF):
        cut = pd.Timestamp(until)
        if cut is pd.NaT or cut > self.calendar[-1] or cut.tz is not None:
            raise ValueError("invalid cutoff")
        d = self.reader.read_row_group(self.index[code]).to_pandas()
        if not d.Code.eq(code).all() or not pd.DatetimeIndex(d.Date).equals(self.calendar):
            raise ValueError("misaligned archive")
        return d.set_index("Date").loc[:cut]

    def context(self, archive: Archive, code: str, until: str = CUTOFF):
        """Optional existing area and position evidence. No relabeling."""
        if archive.folder.name != self.summary["parent"] or archive.report["generation"] != self.summary["generation"]:
            raise ValueError("incompatible price archive")
        d = self.stock(code, until)
        old = archive.stock(code).loc[: pd.Timestamp(until)]
        if not old.index.equals(d.index) or not old.atr.equals(d.atr) or not old.eligible.equals(d.eligible):
            raise ValueError("misaligned price context")
        return d.join(old[["pos60", "pos250", "flat", "held_flat", "higher", "break_flat", "failed_range", "small"]], validate="one_to_one")

    def audit(self):
        total = np.zeros(len(KEYS), np.int64)
        rows = 0
        for code in self.codes:
            d = self.stock(code)
            total += counts(d)
            rows += len(d)
            v = d[list(FIELDS)].to_numpy(float, na_value=np.nan)
            ok = d.trend.notna().to_numpy()
            ready = (d.quality & d.atr.gt(0)).rolling(64).sum().eq(64).to_numpy()
            if not np.array_equal(ready, ok) or not np.isfinite(v[ok]).all() or not np.isnan(v[~ok]).all():
                raise ValueError("availability " + code)
            x = {k: y[ok] for k, y in zip(FIELDS, v.T, strict=True)}
            t, q = x["trend"], x["short"]
            if not np.isin([t, q, x["background"]], [-1, 0, 1]).all():
                raise ValueError("direction")
            stage = np.where(t == 0, q, t * np.where(q == t, 2, np.where(q == 0, 3, 4)))
            np.testing.assert_equal(x["stage"], stage)
            route = np.where((q != 0) | (x["shock"] == 1), 2, (t != 0).astype(int))
            np.testing.assert_equal(route, x["route"])
            np.testing.assert_equal(x["line"], np.choose(route, [x["level"], x["linear"], x["quick"]]))
            if np.any((x["gain"] < 0.25) | (x["gain"] > 0.9) | (x["position"] < 0) | (x["position"] > 1)):
                raise ValueError("bounds")
        result = dict(zip(KEYS, map(int, total)))
        if rows != self.summary["daily_rows"] or result != self.summary["counts"]:
            raise ValueError("count disagreement")
        return dict(rows=rows, counts=result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="4506")
    parser.add_argument("--until", default=CUTOFF)
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    with Seventh() as s:
        if args.audit:
            print(json.dumps(s.audit()))
        else:
            print(
                s
                .stock(args.code, args.until)[["eligible", "background", "trend", "short", "stage", "age", "position", "shock", "gain", "drift", "estimate"]]
                .tail(5)
                .round(4)
                .to_string()
            )
