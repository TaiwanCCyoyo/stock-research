"""Synthetic tests for the 8-cell grade; every path is hand-built, no market data."""

import numpy as np
import pytest

from research_core import pattern_stops_grades_v1 as gr

N = 800
CELL = {name: position + 1 for position, name in enumerate(gr.CELLS)}


def path(**moves: float) -> np.ndarray:
    """Anchor 10.0 at index 0 and 10.0 everywhere unless overridden by `i<index>=price`."""
    close = np.full(N, 10.0)
    for key, value in moves.items():
        close[int(key[1:])] = value
    return close


def grade(close: np.ndarray, jump: np.ndarray | None = None) -> gr.Graded:
    return gr.grade_stock(close, np.zeros(len(close), dtype=bool) if jump is None else jump)


def cell(close: np.ndarray, jump: np.ndarray | None = None) -> str | None:
    code = int(grade(close, jump).cell[0])
    return None if code == 0 else gr.CELLS[code - 1]


def test_cell_order_matches_the_mission_table() -> None:
    assert gr.CELLS[:6] == ("y1_5x", "y2_5x", "y1_3x", "y2_3x", "y1_2x", "y2_2x")
    assert gr.CUMULATIVE == {"R2": 6, "R3": 4, "R5": 2}


@pytest.mark.parametrize(
    ("moves", "expected"),
    [
        ({"i200": 50.0}, "y1_5x"),
        ({"i252": 50.0}, "y1_5x"),
        ({"i253": 50.0}, "y2_5x"),
        ({"i500": 50.0}, "y2_5x"),
        ({"i100": 30.0}, "y1_3x"),
        ({"i252": 30.0}, "y1_3x"),
        ({"i253": 30.0}, "y2_3x"),
        ({"i100": 20.0}, "y1_2x"),
        ({"i252": 20.0}, "y1_2x"),
        ({"i253": 20.0}, "y2_2x"),
        ({"i504": 20.0}, "y2_2x"),
    ],
)
def test_exact_multiples_count_and_year_boundary_is_day_252(moves: dict[str, float], expected: str) -> None:
    assert cell(path(**moves)) == expected


def test_highest_multiple_reached_decides_the_cell_and_uses_that_multiples_own_day() -> None:
    # 2x in year one, 5x only in year two: the cell is 2-year 5x
    assert cell(path(i100=20.0, i400=50.0)) == "y2_5x"
    # 3x in year one, 5x in year one
    assert cell(path(i50=30.0, i200=50.0)) == "y1_5x"
    # 2x, then fall back, 3x later in year two
    assert cell(path(i10=20.0, i300=30.0)) == "y2_3x"
    # 5x on the same day as 2x and 3x (a jump): ties share one day
    graded = grade(path(i50=50.0))
    assert gr.CELLS[int(graded.cell[0]) - 1] == "y1_5x" and graded.day_2[0] == graded.day_3[0] == graded.day_5[0] == 50


def test_below_2x_close_equal_to_anchor_counts_as_closed_higher() -> None:
    assert cell(path()) == "below2_close_ge_anchor"
    assert cell(path(i504=10.0, i300=19.99)) == "below2_close_ge_anchor"
    assert cell(path(i504=10.5)) == "below2_close_ge_anchor"
    assert cell(path(i504=9.99)) == "below2_close_lt_anchor"
    # the peak does not matter when it stayed below 2x
    assert cell(path(i100=19.99, i504=9.0)) == "below2_close_lt_anchor"


def test_only_the_path_after_t0_decides_and_day_numbers_are_recorded() -> None:
    graded = grade(path(i100=30.0, i300=50.0))
    assert (graded.day_2[0], graded.day_3[0], graded.day_5[0]) == (100, 100, 300)
    assert gr.CELLS[int(graded.cell[0]) - 1] == "y2_5x"
    assert graded.cell[1] != 0  # t0 = 1 also has a full path: 10.0 -> 30.0 is 3x


def test_missing_price_before_any_hit_is_unknown_not_a_miss() -> None:
    close = path(i200=np.nan)
    assert cell(close) is None
    graded = grade(close)
    assert not graded.censored[0] and graded.cell[0] == 0


def test_missing_price_after_the_decisive_hit_keeps_the_grade_but_not_when_it_hides_a_higher_one() -> None:
    assert cell(path(i100=50.0, i200=np.nan)) == "y1_5x"  # 5x already seen; nothing higher is graded
    assert cell(path(i100=20.0, i200=np.nan)) is None  # 2x seen but the gap could hide 3x or 5x
    assert cell(path(i100=30.0, i200=np.nan)) is None  # 3x seen, 5x could hide in the gap


def test_missing_terminal_close_makes_a_below_2x_path_unknown() -> None:
    assert cell(path(i504=np.nan)) is None


def test_incomplete_calendar_is_censored_even_when_a_hit_was_seen() -> None:
    close = np.full(400, 10.0)
    close[100] = 60.0
    graded = grade(close)
    assert graded.cell[0] == 0 and graded.censored[0]
    assert graded.censored.all()


def test_unexplained_jump_in_the_result_window_makes_the_event_unknown() -> None:
    jump = np.zeros(N, dtype=bool)
    jump[300] = True
    assert cell(path(i100=50.0), jump) is None
    jump = np.zeros(N, dtype=bool)
    jump[505] = True  # outside t0 + 504
    assert cell(path(i100=50.0), jump) == "y1_5x"
    jump = np.zeros(N, dtype=bool)
    jump[0] = True  # the detection window [t0, t0] holds the jump
    assert cell(path(i100=50.0), jump) is None


def test_matches_a_brute_force_reference_on_random_paths() -> None:
    rng = np.random.default_rng(20261105)
    for _ in range(40):
        close = 10.0 * np.exp(np.cumsum(rng.normal(0.002, 0.04, size=700)))
        close[rng.random(700) < 0.01] = np.nan
        graded = gr.grade_stock(close, np.zeros(700, dtype=bool))
        for t in range(0, 190, 7):
            expected = brute_force(close, t)
            code = int(graded.cell[t])
            assert (None if code == 0 else gr.CELLS[code - 1]) == expected, (t, expected, code)


def brute_force(close: np.ndarray, t: int) -> str | None:
    """Independent restatement of M2 for one anchor on a 700-long path (504 + t must fit)."""
    if t + 504 >= len(close) or not np.isfinite(close[t]):
        return None
    window = close[t + 1 : t + 505]
    anchor = close[t]
    first_missing = next((i + 1 for i, value in enumerate(window) if not np.isfinite(value)), None)
    days = {}
    for k in (2.0, 3.0, 5.0):
        days[k] = next((i + 1 for i, value in enumerate(window) if np.isfinite(value) and value >= k * anchor), None)
    known = {k: d is not None and (first_missing is None or d < first_missing) for k, d in days.items()}
    if not known[5.0] and first_missing is not None:
        return None  # a gap could hide a higher multiple, so only a seen 5x or a complete path grades
    for k, year in ((5.0, 1), (3.0, 3), (2.0, 5)):
        day = days[k]
        if known[k] and day is not None:
            return gr.CELLS[year - 1 if day <= 252 else year]
    return "below2_close_ge_anchor" if window[-1] >= anchor else "below2_close_lt_anchor"


def test_event_counts_by_t0_year_and_cumulative_rates() -> None:
    close = np.full(N, 10.0)
    close[100] = 30.0  # t0 = 0 .. 99: 3x in year one
    graded = gr.grade_stock(close, np.zeros(N, dtype=bool))
    years = np.array([2010] * 200 + [2011] * 600) - 2010
    events = np.zeros(N, dtype=bool)
    events[[0, 5, 250, 700]] = True  # 700 is censored (only 99 sessions follow)
    counts = gr.event_counts(graded, events, years.astype(np.intp), 2)
    row = dict(zip(gr.METRICS, counts[0], strict=True))
    assert row["event_n"] == 2 and row["known_n"] == 2 and row["y1_3x"] == 2
    row_later = dict(zip(gr.METRICS, counts[1], strict=True))
    assert row_later["event_n"] == 2 and row_later["censored_n"] == 1
    assert row_later["unknown_n"] == 1 and row_later["full_unknown_n"] == 0
    assert row_later["known_n"] == 1  # t0 = 250 sees 10.0 flat after the spike: below 2x, closed equal
    assert row_later["below2_close_ge_anchor"] == 1
    cumulative = gr.cumulative_counts(counts)
    assert cumulative[0].tolist() == [2, 2, 2, 0]  # known, R2, R3, R5
    assert cumulative[1].tolist() == [1, 0, 0, 0]


def test_event_counts_known_equals_sum_of_cells_and_no_events_gives_zeros() -> None:
    rng = np.random.default_rng(1)
    close = 10.0 * np.exp(np.cumsum(rng.normal(0.001, 0.05, size=N)))
    graded = gr.grade_stock(close, np.zeros(N, dtype=bool))
    events = rng.random(N) < 0.3
    counts = gr.event_counts(graded, events, np.zeros(N, dtype=np.intp), 1)[0]
    row = dict(zip(gr.METRICS, counts, strict=True))
    assert row["known_n"] == sum(row[name] for name in gr.CELLS)
    assert row["event_n"] == row["known_n"] + row["unknown_n"]
    assert row["unknown_n"] == row["censored_n"] + row["full_unknown_n"]
    assert not gr.event_counts(graded, np.zeros(N, dtype=bool), np.zeros(N, dtype=np.intp), 1).any()


def test_grade_rejects_mismatched_inputs() -> None:
    with pytest.raises(ValueError):
        gr.grade_stock(np.ones(10), np.zeros(9, dtype=bool))
