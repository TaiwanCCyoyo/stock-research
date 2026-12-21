"""Causal read of the completed local archive. Earliest usable price statistic is after the initial 20 sessions."""

import numpy as np
import pandas as pd
from wave3_stock import valid_runs
from wave6_scales import Bools, Floats, reverse_range
from wave_reader import Archive

Job = tuple[str, Bools, Bools, Floats, Floats, Floats, Floats]
ScaleRow = tuple[str, Floats, Bools, Floats]

COLUMNS = ["Date", "Code", "quality", "eligible", "ema20", "sma20", "residual", "atr"]
H = 16


def unpack(a: Archive, code: str) -> Job:
    df = a.reader.read_row_group(a.groups[code], columns=COLUMNS).to_pandas()
    if not df.Code.eq(code).all() or not a.calendar.equals(pd.DatetimeIndex(df.Date)):
        raise ValueError("symbol/date drift")
    return (code, df.quality.to_numpy(), df.eligible.to_numpy(), df.atr.to_numpy(), df.ema20.to_numpy(), df.sma20.to_numpy(), df.residual.to_numpy())


def restore(job: Job):
    code, valid, eligible, atr, e, s, r = job
    c = np.full(len(valid), np.nan)
    runs = []
    for i, j in valid_runs(valid):
        if j - i < 20:
            continue
        first = r[i + 1 : i + 20]
        v = np.r_[-first[0], first[0], 2 * np.cumsum(first[1:]) + first[1:]]
        c[i : i + 20] = v + s[i + 19] - v.mean()
        c[i + 20 : j] = (21 * e[i + 20 : j] - 19 * e[i + 19 : j - 1]) / 2
        runs.append((i, j))
    if np.any(c <= 0) or np.isinf(c).any():
        raise ValueError("invalid prices " + code)
    return c, runs


def scale_rows(job: Job) -> ScaleRow:
    code, quality, eligible, atr = job[:4]
    c, runs = restore(job)
    y = np.full(len(c), np.nan)
    for i, j in runs:
        if j - i < 30:
            continue
        rev = reverse_range(c[i:j], H)
        base = atr[i : j - H]
        np.divide(rev[H:], base, out=y[i + H : j], where=base > 0)
    # Initial 20 prices are never consumed before the 30th row, including after a gap.
    if np.any(np.isinf(y)):
        raise ValueError("nonfinite ratio")
    return code, y, eligible, atr


def prefix_subset(job: Job, n: int) -> Job:
    return job[0], job[1][:n], job[2][:n], job[3][:n], job[4][:n], job[5][:n], job[6][:n]


def probe_compare(archive: Archive, codes: list[str]):
    from wave3_history import load
    from wave6_scales import measure

    jobs, record = load(codes, archive.report["generation"])
    high = contrast = 0.0
    included = 0
    n_prefix = 0
    for code, p, _ in jobs:
        data = unpack(archive, code)
        close, runs = restore(data)
        actual = p.Close.to_numpy(float)
        valid = np.isfinite(close)
        included += int(valid.sum())
        np.testing.assert_allclose(close[valid], actual[valid], rtol=1e-10, atol=1e-10)
        high = max(high, float(np.max(np.abs(close[valid] / actual[valid] - 1))))
        y = scale_rows(data)[1]
        for i, j in runs:
            if j - i < 30:
                continue
            direct, _ = measure(actual[i:j], data[3][i:j], H)
            np.testing.assert_allclose(y[i:j], direct, rtol=1e-8, atol=1e-8, equal_nan=True)
            if np.isfinite(direct).any():
                contrast = max(contrast, float(np.nanmax(abs(y[i:j] - direct))))
            for end in (20, 29, 30, 159, 400, j - i - 1):
                if end >= j - i:
                    continue
                cut = i + end
                short = scale_rows(prefix_subset(data, cut))[1]
                np.testing.assert_allclose(short, y[:cut], rtol=0, atol=0, equal_nan=True)
                n_prefix += 1
    return dict(bars=included, max_relative_error=high, max_Y_error=contrast, prefixes=n_prefix), record
