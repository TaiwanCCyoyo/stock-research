"""Partitioned table storage for adjusted-daily-v1 generations (layout `partitioned-v1`).

A single-file generation rewrites every table in full each day, although on an ordinary day
only the newest session's rows are new: a build one session later leaves every earlier row
byte-for-byte the same, and an ex-date restates only that symbol's history in the adjusted
basis and its technical tables (measured on synthetic data 2026-12-17). This layout stores
each table as parts, one per bucket of symbols (the first `BUCKET_CHARS` characters of
`Code`) and, for tables with a `Date`, per calendar year. A part whose bytes equal the
previous generation's part of the same name is hard-linked from it instead of written, so a
day's writes are roughly the current year's parts plus the buckets an ex-date touched.

Each part is a Parquet file written exactly as the single-file build writes its table (one
row group per symbol), so the rows a reader gets are the same; `manifest.json` lists every
part with its rows, bytes and SHA-256, and `status.json` records the manifest's SHA-256
where a single-file table records the file's. Generation files are never modified in place,
which is what makes sharing one file between generations safe; prune only removes a link.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from research_core.artifact_store import file_digest, write_json

LOGGER = logging.getLogger(__name__)
LAYOUT = "partitioned-v1"
MANIFEST_SCHEMA = "adjusted-daily-parts.v1"
MANIFEST = "manifest.json"
BUCKET_CHARS = 2
BUCKET_RULE = f"first {BUCKET_CHARS} characters of Code"
PERIOD_RULE = "calendar year of Date"
_SAFE_LABEL = re.compile(r"[0-9A-Za-z]+")


def bucket_of(code: str) -> str:
    return str(code)[:BUCKET_CHARS]


def part_file(bucket: str, year: int | None) -> str:
    label = bucket if _SAFE_LABEL.fullmatch(bucket) else "x" + bucket.encode("utf-8").hex()
    return f"b{label}" + ("" if year is None else f"-y{year}") + ".parquet"


def is_manifest(metadata: dict[str, Any]) -> bool:
    return str(metadata.get("file", "")).endswith("/" + MANIFEST)


class PartWriter:
    """Stream one table's per-symbol Arrow tables, in `Code` order, into bucket/year parts.

    Accepts the same `write_table` calls the single-file `ParquetWriter` gets. Parts are built
    in memory one bucket at a time; when a bucket ends each part is hashed and either
    hard-linked from `previous_dir` (same name, bytes and SHA-256, and the previous file still
    hashes to that) or written. `close()` writes the manifest and returns its metadata.
    """

    def __init__(
        self,
        directory: Path,
        table: str,
        schema: pa.Schema,
        *,
        by_year: bool,
        previous: dict[str, dict[str, Any]] | None = None,
        previous_dir: Path | None = None,
    ) -> None:
        self.directory, self.table, self.schema, self.by_year = directory, table, schema, by_year
        self.previous = previous or {}
        self.previous_dir = previous_dir
        directory.mkdir()
        self.parts: list[dict[str, Any]] = []
        self._bucket: str | None = None
        self._open: dict[int | None, tuple[pa.BufferOutputStream, pq.ParquetWriter, int]] = {}
        self._closed: dict[str, Any] | None = None

    def write_table(self, table: pa.Table) -> None:
        if table.num_rows == 0:
            return
        buckets = {bucket_of(code) for code in set(table.column("Code").to_pylist())}
        if len(buckets) != 1:
            raise ValueError(f"{self.table}: one write must hold one bucket, got {sorted(buckets)}")
        bucket = buckets.pop()
        if bucket != self._bucket:
            if self._bucket is not None and bucket < self._bucket:
                raise ValueError(f"{self.table}: bucket {bucket!r} after {self._bucket!r}; symbols must arrive in Code order")
            self._flush()
            self._bucket = bucket
        if not self.by_year:
            self._write(None, table)
            return
        years = table.column("Date").to_numpy().astype("datetime64[Y]").astype("int64") + 1970
        if (years[1:] < years[:-1]).any():
            raise ValueError(f"{self.table}: rows of one symbol must be in Date order")
        start = 0
        for stop in [*(index + 1 for index in range(len(years) - 1) if years[index + 1] != years[index]), len(years)]:
            self._write(int(years[start]), table.slice(start, stop - start))
            start = stop

    def _write(self, year: int | None, table: pa.Table) -> None:
        if year not in self._open:
            sink = pa.BufferOutputStream()
            self._open[year] = (sink, pq.ParquetWriter(sink, self.schema, compression="zstd"), 0)
        sink, writer, rows = self._open[year]
        writer.write_table(table)
        self._open[year] = (sink, writer, rows + table.num_rows)

    def _flush(self) -> None:
        bucket = self._bucket
        for year in sorted(self._open, key=lambda value: -1 if value is None else value):
            sink, writer, rows = self._open[year]
            writer.close()
            data = sink.getvalue().to_pybytes()
            name = part_file(cast_bucket(bucket), year)
            entry = {"file": name, "bucket": bucket, "year": year, "rows": rows, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            entry["reused"] = self._link_previous(name, entry)
            if not entry["reused"]:
                with (self.directory / name).open("xb") as handle:
                    handle.write(data)
            self.parts.append(entry)
        self._open = {}

    def _link_previous(self, name: str, entry: dict[str, Any]) -> bool:
        before = self.previous.get(name)
        if self.previous_dir is None or before is None or before.get("sha256") != entry["sha256"] or before.get("bytes") != entry["bytes"]:
            return False
        source = self.previous_dir / name
        try:
            if source.stat().st_size != entry["bytes"] or file_digest(source) != entry["sha256"]:
                LOGGER.warning("%s: previous part %s no longer matches its manifest; writing it again", self.table, source)
                return False
            os.link(source, self.directory / name)
        except OSError as error:
            LOGGER.warning("%s: could not link %s (%s); writing it again", self.table, source, error)
            return False
        return True

    def close(self) -> dict[str, Any]:
        if self._closed is not None:
            return self._closed
        self._flush()
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "layout": LAYOUT,
            "table": self.table,
            "bucket": BUCKET_RULE,
            "period": PERIOD_RULE if self.by_year else None,
            "parts": [{key: part[key] for key in ("file", "bucket", "year", "rows", "bytes", "sha256")} for part in self.parts],
            # A table with no rows has no parts; its readers still get the stored column types.
            "arrow_schema": base64.b64encode(self.schema.serialize().to_pybytes()).decode("ascii"),
        }
        path = self.directory / MANIFEST
        write_json(path, manifest)
        self._closed = {
            "file": f"{self.directory.name}/{MANIFEST}",
            "bytes": path.stat().st_size,
            "sha256": file_digest(path),
            "layout": LAYOUT,
            "parts": len(self.parts),
            "reused_parts": sum(part["reused"] for part in self.parts),
            "written_bytes": sum(part["bytes"] for part in self.parts if not part["reused"]),
            "reused_bytes": sum(part["bytes"] for part in self.parts if part["reused"]),
        }
        return self._closed

    def reused_files(self) -> list[str]:
        return [f"{self.directory.name}/{part['file']}" for part in self.parts if part["reused"]]


def manifest_schema(manifest: dict[str, Any]) -> pa.Schema:
    """The Arrow schema the parts were written with, recorded in the manifest."""
    return pa.ipc.read_schema(pa.py_buffer(base64.b64decode(manifest["arrow_schema"])))


def cast_bucket(bucket: str | None) -> str:
    if bucket is None:
        raise ValueError("no bucket open")
    return bucket


def select_parts(manifest: dict[str, Any], *, codes: list[str] | None = None, until_year: int | None = None) -> list[dict[str, Any]]:
    """The parts a read needs, in bucket then year order."""
    wanted = None if codes is None else {bucket_of(code) for code in codes}
    chosen = [
        part
        for part in manifest["parts"]
        if (wanted is None or part["bucket"] in wanted) and (until_year is None or part["year"] is None or part["year"] <= until_year)
    ]
    return sorted(chosen, key=lambda part: (part["bucket"], -1 if part["year"] is None else part["year"]))
