"""Run discipline of the `ma-bull-terrain.v1` study: one generation, and resumable runs that never mix inputs.

Used by the study's one-off runners (`tasks/20261221-ma-bull-terrain/wp1_counts.py`, and WP2's), and by
`lei_bottom_run_v1`, which passes its own `holder`, `reason`, `window` and `source`:

- `pin_generation` / `release_study`: the study reads one `adjusted-daily-v1` generation from WP1's
  probe to the end of WP2. The first run holds it as `HOLDER`; later runs refuse another generation;
  nothing releases it but an explicit `release_study`.
- `run_identity` / `check_resume`: a scratch run stores what its per-stock files depend on
  (generation, cutoff, a clean commit, the universe and the industry mapping); a resume must match.
  This internal identity is for resuming only and is not part of a result receipt.
- `done_codes`: a stock counts as done only when its parquet exists and its last tally line carries
  this run's identity key, so a batch that failed after publishing some parquets is recomputed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from research_core import maintained_adjusted_daily as mad
from research_core.run_receipt import code_identity

HOLDER = "ma-bull-terrain"
IDENTITY_FILE = "identity.json"
HOLD_REASON = "ma-bull-terrain WP1 and WP2 read this one generation; release after WP2 with wp1_counts.py release --study-done"


def _held_by_study(holder: str) -> list[str]:
    return sorted(g for g, records in mad.held_generations().items() if any(r.get("holder") == holder for r in records))


def pin_generation(generation: str, holder: str = HOLDER, reason: str = HOLD_REASON) -> None:
    """Hold `generation` for the study; refuse when the study already holds another one."""
    held = _held_by_study(holder)
    if held and held != [generation]:
        raise SystemExit(f"{holder} already holds generation {held}; the study reads one generation (release it deliberately first)")
    mad.current_generation(generation=generation)
    mad.hold_generation(generation, holder=holder, reason=reason)


def require_held(generation: str, holder: str = HOLDER) -> None:
    """WP2: the study must still hold `generation` (WP1's); a lost hold is a stop, never re-created."""
    held = _held_by_study(holder)
    if held != [generation]:
        raise SystemExit(f"{holder} holds {held}, not {generation}; stop and report (WP2 does not re-create the hold)")
    mad.current_generation(generation=generation)


def release_study(generation: str, *, study_done: bool, holder: str = HOLDER) -> dict[str, Any] | None:
    """Release the hold, only for the generation it holds and only when told the study is done."""
    if not study_done:
        raise SystemExit("release needs --study-done: WP2 has read the generation, or the study is given up")
    held = _held_by_study(holder)
    if held != [generation]:
        raise SystemExit(f"{holder} holds {held}, not {generation}; nothing released")
    return mad.release_generation(holder)


def digest(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def run_identity(definition: str, generation: str, cutoff: str, codes: Sequence[str], industries: Mapping[str, str | None]) -> dict[str, Any]:
    """What a stock's rows depend on; refuses a checkout with uncommitted changes to tracked files."""
    code = code_identity()
    if code["dirty"]:
        raise SystemExit("the checkout has uncommitted changes to tracked files; run from a clean commit")
    return {
        "definition": definition,
        "generation": generation,
        "cutoff": cutoff,
        "commit": code["commit"],
        "universe_sha256": digest(list(codes)),
        "industries_sha256": digest({c: industries.get(c) for c in codes}),
    }


def identity_key(identity: Mapping[str, Any]) -> str:
    return digest(dict(identity))


def check_resume(run_path: Path, identity: Mapping[str, Any]) -> None:
    """Store the identity in a new run; in a resumed one, stop unless it is the same."""
    path = run_path / IDENTITY_FILE
    if not path.exists():
        stocks = run_path / "stocks"
        if stocks.is_dir() and any(stocks.glob("*.parquet")):
            raise SystemExit(f"{run_path.name} has stock files but no identity; start a new run")
        path.write_text(json.dumps(dict(identity), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return
    stored = json.loads(path.read_text(encoding="utf-8"))
    if stored != dict(identity):
        differs = sorted(k for k in set(stored) | set(identity) if stored.get(k) != identity.get(k))
        raise SystemExit(f"cannot resume {run_path.name}: its identity differs in {differs}; start a new run")


def done_codes(directory: Path, sink: Path, key: str, suffixes: Sequence[str] = (".parquet",)) -> set[str]:
    """Codes whose files (`<code><suffix>`) all exist and whose last tally line in `sink` carries `key`."""
    if not sink.exists():
        return set()
    latest: dict[str, str | None] = {}
    for line in sink.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            latest[str(record["code"])] = record.get("identity")
    return {code for code, stamp in latest.items() if stamp == key and all((directory / f"{code}{suffix}").exists() for suffix in suffixes)}


# --- WP2: the exposure comes first, and WP1's files are the inputs ----------------------------------

EXPOSURE_SCOPE = "taiwan-price-strategy"
EXPOSURE_WINDOW = {"start": "2010-01-04", "end": "2026-10-12"}
EXPOSURE_SOURCE = "tasks/20261221-ma-bull-terrain/mission.md"


def require_exposure(registry: Path, entry_id: str, *, window: Mapping[str, str] = EXPOSURE_WINDOW, source: str = EXPOSURE_SOURCE) -> dict[str, Any]:
    """Stop unless `registry` holds the WP2 exposure event (mission V0: recorded before the first outcome is read)."""
    entries = json.loads(registry.read_text(encoding="utf-8"))
    events = entries.get("events", entries) if isinstance(entries, dict) else entries
    for entry in events if isinstance(events, list) else []:
        if isinstance(entry, dict) and entry.get("id") == entry_id:
            wrong = {
                key: entry.get(key)
                for key, want in (
                    ("kind", "exposure"),
                    ("scope", EXPOSURE_SCOPE),
                    ("state", "viewed"),
                    ("window", dict(window)),
                    ("source", source),
                )
                if entry.get(key) != want
            }
            if wrong:
                raise SystemExit(f"exposure {entry_id} in {registry.name} has unexpected fields {wrong}")
            return entry
    raise SystemExit(f"no exposure event {entry_id} in {registry.name}; commit it before WP2 reads any outcome")


def require_sha256(path: Path, expected: str) -> str:
    """The SHA-256 of `path`, which must equal `expected` (WP1's recorded value)."""
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        raise SystemExit(f"{path.name}: SHA-256 {actual} is not WP1's {expected}")
    return actual
