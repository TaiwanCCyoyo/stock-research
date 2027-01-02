"""How large a yearly lead over 0050 could a monthly portfolio show in the years we hold? Invented months only.

Two rules found online are sized before either is run: stocks at a revenue record, and "revenue momentum, 40 stocks".
Their published yearly return and daily Sharpe ratio give a volatility; nobody publishes how closely they move with 0050,
so that is a guess and shown three ways. The months are then invented: normal, no memory, the same spread every month.

The lead is the average of (portfolio month minus fund month) times 12. Its range takes each half year as one
independent piece, 95%. These are planning numbers. They say nothing about what either rule earns.

Run: ``uv run python tasks/20270102-revenue-momentum/what_would_show.py``
"""

from __future__ import annotations

import math

import numpy as np

MONTHS, BLOCK = 138, 6  # 23 half years; the study has 139 months, bought 2015-02 to 2026-08
T_95 = 2.074  # Student t, 22 degrees of freedom
WORLDS = 20_000
USEFUL = 5.0  # points a year
ROUND_TRIP = 1 - (1 - 0.001425 - 0.003) / (1 + 0.001425)  # two fees and the tax, as the source charges them
FUND = (20.4, 1.07)  # published: yearly return %, daily Sharpe ratio without a risk-free rate
RULES = {"revenue record, 24 months": (19.03, 0.86), "revenue momentum, 40 stocks": (35.9, 1.45)}
TOGETHER = (0.6, 0.7, 0.8)  # correlation with the fund, a guess
LEADS = (-10, -5, 0, 5, 10, 13, 15)
SEED = 20270102


def volatility(yearly: float, sharpe: float) -> float:
    """Solve sharpe = (ln(1 + yearly) + v*v/2) / v for the smaller v."""
    log = math.log1p(yearly / 100)
    return sharpe - math.sqrt(sharpe * sharpe - 2 * log)


def answers(lead: float, spread: float, claim: float, rng: np.random.Generator) -> tuple[float, float, float, float, float]:
    """For a true lead in points a year: shares of worlds that say yes, no and cannot tell, whose range stays below the
    published lead, and the usual half width."""
    months = rng.normal(lead / 12, spread / math.sqrt(12), (WORLDS, MONTHS // BLOCK, BLOCK))
    pieces = months.mean(axis=2) * 12
    mean = pieces.mean(axis=1)
    half = T_95 * pieces.std(axis=1, ddof=1) / math.sqrt(pieces.shape[1])
    yes = (mean >= USEFUL) & (mean - half > 0)
    no = mean + half < USEFUL
    return float(yes.mean()), float(no.mean()), float((~yes & ~no).mean()), float((mean + half < claim).mean()), float(half.mean())


def main() -> None:
    rng = np.random.default_rng(SEED)
    fund = volatility(*FUND)
    print(f"0050: volatility {fund:.1%}")
    for name, published in RULES.items():
        own = volatility(*published)
        lead = (own * published[1] - fund * FUND[1]) * 100
        print(f"\n{name}: volatility {own:.1%}, published lead as an average month times 12: {lead:+.1f} points")
        for together in TOGETHER:
            spread = math.sqrt(own**2 + fund**2 - 2 * together * own * fund) * 100
            print(f"  correlation {together}: the gap itself swings {spread:.1f} points a year")
            for true in LEADS:
                yes, no, unknown, below, half = answers(true, spread, lead, rng)
                shares = f"yes {yes:4.0%}  no {no:4.0%}  cannot tell {unknown:4.0%}  below the published lead {below:4.0%}"
                print(f"    true lead {true:+3d}: {shares}  range +-{half:.1f}")

    trips = (math.log(1.446) - math.log(1.359)) / -math.log(1 - ROUND_TRIP)
    print(f"\nA round trip costs {ROUND_TRIP:.3%}; 44.6% before and 35.9% after costs means about {trips:.1f} round trips a year")
    for slippage in (0.001, 0.003):
        after = 1.359 * ((1 - slippage) / (1 + slippage)) ** trips - 1
        print(f"  with {slippage:.1%} slippage each way: {after:.1%} a year")


if __name__ == "__main__":
    main()
