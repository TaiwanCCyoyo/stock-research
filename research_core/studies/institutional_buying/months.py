"""May a stock missing from a daily report count as zero that day? Checked against the exchange's own monthly report.

For each version of the daily report one month is fixed beforehand: the second whole calendar month of that version. A
stock quoted in that market all month but missing from at least one daily report is compared: shares bought and shares
sold, of foreign investors, trusts and dealers, summed over the days it is there, must all equal the monthly report. At
least 99% of these stocks must, or a missing row of that version stays unknown. Equal net amounts alone prove nothing.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from sqlite3 import Connection
from typing import Any, cast

import numpy as np
import pandas as pd

from research_core.studies.institutional_buying.flows import MARKETS, VERSIONS, Flows, Reports
from research_core.study_steps_v1 import StudyStop

ENOUGH = 0.99
LISTED = 50  # differing stocks written out
WHO, SIDES = ("foreign", "trust", "dealer"), ("buy", "sell")
GROSS = tuple(f"{who}_{side}" for who in WHO for side in SIDES)
SPLIT_FOREIGN = ("twse-19-c", "tpex-24-current")  # foreign investors without their dealers stand apart; the older ones have one foreign group
ONE_DEALER = ("twse-12-a",)  # dealers bought and sold as one; later their own account and their hedges stand apart
TWSE_URL = "https://www.twse.com.tw/rwd/zh/fund/TWT47U?date={day:%Y%m%d}&selectType=ALLBUT0999&response=json"
TPEX_URL = "https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Monthly&sect=EW&date={day:%Y/%m/%d}&id=&response=json"
TPEX_CURRENT = ("代號", "名稱", *("買進股數", "賣出股數", "買賣超股數") * 7, "三大法人買賣超股數合計")  # seven groups with the same three names
TPEX_GROUPS = {"foreign": (2,), "trust": (11,), "dealer": (14, 17)}  # where each group's three columns start


def chosen(reports: Reports) -> dict[str, pd.Timestamp | None]:
    """Version -> first day of its second whole calendar month; None when it has no two."""
    month = reports.days.to_period("M")
    found: dict[str, pd.Timestamp | None] = {}
    for name in MARKETS:
        for k, version in enumerate(VERSIONS[name]):
            months = [one for one in month.unique() if (reports.version[name][month == one] == k).all()]
            found[version] = months[1].to_timestamp() if len(months) > 1 else None
    return found


def downloads(reports: Reports) -> list[dict[str, str]]:
    """The monthly reports to save by hand, one request each, and the names `compare` looks for."""
    market = _market_of()
    return [
        {"url": (TWSE_URL if market[version] == "TWSE" else TPEX_URL).format(day=day), "save_as": file_name(version, day)}
        for version, day in chosen(reports).items()
        if day is not None
    ]


def file_name(version: str, month: pd.Timestamp) -> str:
    return f"{version}_{month:%Y-%m}.json"


def compare(version: str, month: pd.Timestamp | None, folder: Path, institutional: Connection, flows: Flows, reports: Reports, root: Path) -> dict[str, Any]:
    """Does a missing row of this version mean zero? `passed`, and everything that says why or why not. `root`: where the raw daily files are."""
    if month is None:
        return {"passed": False, "because": "no second whole month"}
    path, name = folder / file_name(version, month), _market_of()[version]
    if not path.is_file():
        raise StudyStop(f"{path} is missing: save that monthly report first; if the exchange does not give it, say so with --unavailable {version}")
    monthly = read_month(json.loads(path.read_text(encoding="utf-8-sig")), path.name)
    if monthly is None:
        return {"month": f"{month:%Y-%m}", "passed": False, "because": "only net amounts"}
    inside = np.flatnonzero(reports.days.to_period("M") == month.to_period("M"))
    here = flows.listed[:, inside] == MARKETS.index(name) + 1
    always = (flows.quoted[:, inside] == MARKETS.index(name) + 1).all(axis=1)
    codes = pd.Index(flows.codes)
    daily = _daily(institutional, version, name, [str(reports.days[k])[:10] for k in inside]).reindex(codes, fill_value=0)
    beside = monthly.reindex(codes, fill_value=0)
    same = (daily == beside).all(axis=1).to_numpy()
    nowhere = ~here.any(axis=1) & ~codes.isin(monthly.index)
    asked = always & ~here.all(axis=1) & ~nowhere
    full = always & here.all(axis=1)
    share = float(same[asked].mean()) if asked.any() else None

    def beside_each_other(code: str) -> dict[str, Any]:
        return {"code": code, "daily": _plain(daily.loc[code]), "monthly": _plain(beside.loc[code])}

    def example(row: int) -> dict[str, Any]:
        code = flows.codes[row]
        gone = [int(k) for k in inside[~here[row]]]
        return {**beside_each_other(code), **_missing_day(code, name, gone, institutional, flows, reports, root)}

    return {
        "month": f"{month:%Y-%m}", "passed": share is not None and share >= ENOUGH, "because": None if asked.any() else "no stock to compare",
        "stocks": int(asked.sum()), "same": int((asked & same).sum()), "share": share, "in_neither_report": int((always & nowhere).sum()),
        "listed_every_day": {"stocks": int(full.sum()), "same": int((full & same).sum())},
        "different": [beside_each_other(code) for code in codes[asked & ~same][:LISTED]],
        "examples": [example(int(row)) for row in np.flatnonzero(asked & here.any(axis=1))[:3]],
    }  # fmt: skip


def total_is(institutional: Connection, reports: Reports) -> dict[str, Any]:
    """What the official total of three adds up, on the first and last whole day of each version: with the foreign dealers, or without."""
    found: dict[str, Any] = {}
    for name in MARKETS:
        for k, version in enumerate(VERSIONS[name]):
            days = reports.days[reports.version[name] == k]
            for day in sorted({str(one)[:10] for one in days[[0, -1]]}) if len(days) else ():
                rows = pd.read_sql_query("SELECT * FROM institutional_daily WHERE market = ? AND date = ?", institutional, params=[name, day])
                rest = rows["trust_net"] + rows["dealer_total_net"]
                share = {
                    column: float((rows[column] + rest).eq(rows["three_institutions_net"]).mean())
                    for column in ("foreign_total_net", "foreign_excl_dealer_net")
                    if bool(rows[column].notna().any())
                }
                found.setdefault(version, {})[day] = {"rows": len(rows), "adds_up_with": share}
    return found


# --- the two reports --------------------------------------------------------------------------------------------------


def read_month(payload: Mapping[str, Any], label: str) -> pd.DataFrame | None:
    """Stock -> the six gross amounts; None when the report has net amounts only. Columns that are not understood stop the study."""
    table = next((one for one in (payload, *(payload.get("tables") or [])) if one.get("fields") and one.get("data")), None)
    if table is None:
        raise StudyStop(f"{label} has no rows (stat: {payload.get('stat')!r}); save it again before anything is decided")
    fields = tuple(str(name).replace("<br>", "").replace(" ", "").strip() for name in table["fields"])
    places = _places(fields)
    if places is None:
        return None
    if missing := [name for name in GROSS if not places.get(name)]:
        raise StudyStop(f"{label}: cannot tell which columns hold {missing}; its columns are {list(fields)}")
    code = next(k for k, name in enumerate(fields) if "代號" in name)
    amounts = {name: [sum(_number(row[k]) for k in places[name]) for row in table["data"]] for name in GROSS}
    found = pd.DataFrame(amounts, index=pd.Index([str(row[code]).strip() for row in table["data"]]))
    if found.index.duplicated().any():
        raise StudyStop(f"{label} lists a stock twice")
    return found


def _places(fields: Sequence[str]) -> dict[str, list[int]] | None:
    """Which columns add up to each gross amount, by the names every version of the daily report uses too."""
    if tuple(fields) == TPEX_CURRENT:
        return {f"{who}_{side}": [start + k for start in starts] for who, starts in TPEX_GROUPS.items() for k, side in enumerate(SIDES)}
    gross: dict[str, dict[str, list[int]]] = {}
    net = False
    for k, name in enumerate(fields):
        whole = name.replace("（", "(").replace("）", ")").replace("(不含外資自營商)", "")
        plain = whole.replace("(自行買賣)", "").replace("(避險)", "")
        if "買賣超" in plain or "淨買" in plain or "淨賣" in plain:
            net = True
            continue
        side = "buy" if "買" in plain else "sell" if "賣" in plain else None
        who = None if "外資自營商" in plain else "foreign" if "外" in plain else "trust" if "投信" in plain else "dealer" if "自營" in plain else None
        if side and who:
            part = "one" if plain == whole else "split"
            gross.setdefault(f"{who}_{side}", {}).setdefault(part, []).append(k)
    if not gross and net:
        return None
    return {name: parts.get("split") or parts["one"] for name, parts in gross.items()}


def _daily(institutional: Connection, version: str, name: str, days: Sequence[str]) -> pd.DataFrame:
    """Stock -> the same six amounts summed over the days it is in the daily reports."""
    foreign = "foreign_excl_dealer" if version in SPLIT_FOREIGN else "foreign_total"
    dealer = ("dealer_total",) if version in ONE_DEALER else ("dealer_self", "dealer_hedge")
    parts = {"foreign": (foreign,), "trust": ("trust",), "dealer": dealer}
    wanted = {f"{who}_{side}": [f"{part}_{side}" for part in parts[who]] for who in WHO for side in SIDES}
    listed = ", ".join(column for columns in wanted.values() for column in columns)
    rows = pd.read_sql_query(
        f"SELECT code, {listed} FROM institutional_daily WHERE market = ? AND date BETWEEN ? AND ?",  # noqa: S608
        institutional,
        params=[name, days[0], days[-1]],
    )
    if rows.drop(columns="code").isna().to_numpy().any():
        raise StudyStop(f"{version}: the daily reports of {days[0][:7]} have an empty amount")
    sums = pd.DataFrame({gross: rows[columns].sum(axis=1) for gross, columns in wanted.items()})
    return cast(pd.DataFrame, sums.groupby(rows["code"].astype(str)).sum())


def _missing_day(code: str, name: str, gone: Sequence[int], institutional: Connection, flows: Flows, reports: Reports, root: Path) -> dict[str, Any]:
    """The days a stock is missing, what the exchange quoted then, and whether the raw file of the first one really lacks it."""
    found = institutional.execute(
        "SELECT raw_path FROM institutional_fetch_log WHERE market = ? AND date = ?", (name, str(reports.days[gone[0]])[:10])
    ).fetchone()
    raw, traded = root / str(found[0]), flows.volume[flows.codes.index(code)]
    return {
        "missing_days": [str(reports.days[k])[:10] for k in gone],
        "shares_traded_then": [None if np.isnan(traded[k]) else int(traded[k]) for k in gone],
        "in_the_raw_file_of_the_first_one": _in_raw(raw, code) if raw.is_file() else None,
    }


def _in_raw(path: Path, code: str) -> bool:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return any(str(row[0]).strip() == code for one in (payload, *(payload.get("tables") or [])) for row in one.get("data") or [])


def _market_of() -> dict[str, str]:
    return {version: name for name, versions in VERSIONS.items() for version in versions}


def _number(value: object) -> float:
    """A plain share count, zero only where a zero is written. Blank, negative or anything else is NaN: it equals no daily sum, so that stock differs."""
    text = str(value).replace(",", "").strip()
    return float(text) if text.isascii() and text.isdigit() else math.nan


def _plain(row: pd.Series) -> dict[str, int | None]:
    return {str(name): None if pd.isna(value) else int(value) for name, value in row.items()}
