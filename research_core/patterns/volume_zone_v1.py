"""VA row of the pattern-stops study: the close is above the heaviest volume-by-price band.

`daily_zones` gives, per session, the heaviest band of the shared `volume-by-price.v1` profile
(`research_core/volume_by_price_v1.py`, defined in `tasks/20261218-volume-terrain/cards/volume-by-price.md`)
and `above_zone`: 1 when the close is above the band's high edge, 0 when it is inside or below the
band, -1 when it cannot be judged (too little history, a missing row or share factor in the
window, or a missing close). The use is registered in
`tasks/20261105-pattern-stops-high-multiples/cards/volume-by-price.md`; the shared module itself
holds no entry, stop or confirmation rule, so this one lives with the study's other entry rows.

Pure function over one stock, known at that day's close when the rows passed in were (see the
module note of `volume_by_price_v1`). No reader, no eligibility, no cooldown and no later price.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research_core import volume_by_price_v1 as vbp

DEFINITION_ID = "volume-zone.v1"


def daily_zones(prepared: pd.DataFrame, share_factor: pd.Series) -> pd.DataFrame:
    """Per row: the heaviest band (`zone_low`, `zone_high`) and `above_zone` (1, 0 or -1)."""
    bars = vbp.StockBars.from_prepared(prepared, share_factor)
    n = len(bars.close)
    bottom, top = np.full(n, np.nan), np.full(n, np.nan)
    above = np.full(n, -1, dtype=np.int8)
    for day in range(vbp.WINDOW, n):
        profile = bars.profile(day)
        if profile is None:
            continue
        bottom[day], top[day] = profile.heaviest()
        if np.isfinite(bars.close[day]):
            above[day] = int(bars.close[day] > top[day] * (1 + vbp.EPS))
    return pd.DataFrame({"zone_low": bottom, "zone_high": top, "above_zone": above}, index=prepared.index)
