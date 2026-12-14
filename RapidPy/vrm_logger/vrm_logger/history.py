"""Read VRM session history without importing the GUI or acquisition code."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path, PureWindowsPath
from statistics import mean, pstdev
from typing import BinaryIO, Iterator, Literal

from rapidpy_common.paths import absolute_io_path

from .session_manifest import VRM_SESSION_SCHEMA, vrm_manifest_path


_MANIFEST_SUFFIX = ".vrm.json"
_AXES: tuple[Literal["x", "y", "z"], ...] = ("x", "y", "z")
_NUMERIC_COLUMNS = ("time_s",) + tuple(
    f"{axis}_{quantity}"
    for quantity in ("volts", "baseline_v", "display")
    for axis in _AXES
)
_CSV_COLUMNS = {*_NUMERIC_COLUMNS, "datetime_local", "display_unit"}
_FILE_ERRORS = (OSError, ValueError, OverflowError, csv.Error)
_PARTIAL_ROW_NOTE = "Last partial row ignored"


class _PartialCsvRow(ValueError):
    """An invalid final physical line without a line terminator."""


@dataclass(frozen=True, slots=True)
class VrmSessionSummary:
    csv_path: Path | None
    manifest_path: Path | None
    status: str
    reason: str = ""
    session_id: str = ""
    session_start_utc: datetime | None = None
    session_end_utc: datetime | None = None
    row_count: int | None = None
    manifest: dict | None = None
    csv_offset: int = 0
    csv_prefix_sha256: str = ""
    modified_utc: datetime | None = None

    @property
    def path(self) -> Path:
        """CSV path when available, otherwise the orphaned manifest path."""
        path = self.csv_path or self.manifest_path
        if path is None:
            raise ValueError("Session has no file path")
        return path

    @property
    def outcome(self) -> str:
        return self.manifest["outcome"] if self.manifest else self.status


@dataclass(slots=True)
class VrmSessionData:
    summary: VrmSessionSummary
    rows: list[dict[str, float | str]]
    checksum_status: str


@dataclass(frozen=True)
class AxisStats:
    """Raw-voltage statistics for one axis. Sample statistics are None with zero rows."""

    axis: Literal["x", "y", "z"]
    baseline_v: float | None
    mean_v: float | None = None
    std_v: float | None = None
    drift_v_per_h: float | None = None
    change_from_baseline_v: float | None = None
    first_v: float | None = None
    last_v: float | None = None
    min_v: float | None = None
    max_v: float | None = None


@dataclass(frozen=True)
class SessionReport:
    session_id: str | None
    csv_path: Path | None
    manifest_path: Path | None
    status: str
    outcome: str
    reason: str
    start_utc: datetime | None
    end_utc: datetime | None
    duration_s: float
    sample_count: int
    mean_interval_s: float | None
    interval_s: float | None
    spacing_mode: str | None
    display_unit: str | None
    axes: tuple[AxisStats, ...]
    provenance_kind: str | None
    provenance_statement: str | None
    port: str | None
    calibration: dict
    checksum_status: str
    write_mode: str | None
    error: str | None
    notes: tuple[str, ...]


def _utc_time(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Manifest timestamp must be a string")
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise ValueError("Manifest timestamp must include a UTC offset")
    return when.astimezone(timezone.utc)


def _read_manifest(path: Path) -> VrmSessionSummary:
    manifest = json.loads(absolute_io_path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(manifest, dict) or manifest.get("schema") != VRM_SESSION_SCHEMA:
        raise ValueError("Unsupported VRM manifest schema")
    session_id = manifest.get("session_id")
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", session_id):
        raise ValueError("Invalid manifest session_id")
    start = _utc_time(manifest.get("session_start_utc"))
    end = _utc_time(manifest.get("session_end_utc"))
    count = manifest.get("row_count")
    if type(count) is not int or count < 0 or end < start:
        raise ValueError("Invalid manifest session window or row_count")
    outcome = manifest.get("outcome")
    if not isinstance(outcome, str) or not outcome:
        raise ValueError("Missing manifest outcome")
    if manifest.get("write_mode") not in ("new", "append", "overwrite"):
        raise ValueError("Invalid manifest write_mode")
    for key in ("device", "provenance", "calibration"):
        if not isinstance(manifest.get(key, {}), dict):
            raise ValueError(f"Invalid manifest {key}")
    baseline = manifest.get("baseline_volts")
    if baseline is not None and (
        not isinstance(baseline, list) or len(baseline) != 3
        or any(type(value) not in (int, float) or not math.isfinite(value) for value in baseline)
    ):
        raise ValueError("Invalid manifest baseline_volts")
    size, digest = manifest.get("output_size_bytes", 0), manifest.get("output_sha256", "")
    if type(size) is not int or size < 0 or not isinstance(digest, str) or (
        digest and (size == 0 or not re.fullmatch(r"[0-9a-fA-F]{64}", digest))
    ):
        raise ValueError("Invalid manifest output size or checksum")
    return VrmSessionSummary(
        None, path, outcome, session_id=session_id, session_start_utc=start,
        session_end_utc=end, row_count=count, manifest=manifest,
    )


def _csv_rows(
    path: Path, byte_limit: int | None = None, *, byte_start: int = 0,
) -> Iterator[dict[str, float | str]]:
    line_count = 0
    terminated = True

    def lines(handle: BinaryIO) -> Iterator[str]:
        nonlocal line_count, terminated
        offset = handle.tell()
        remaining = None if byte_limit is None else byte_limit - offset
        encoding = "utf-8-sig" if offset == 0 else "utf-8"
        while remaining is None or remaining > 0:
            line = handle.readline(-1 if remaining is None else remaining)
            if not line:
                break
            line_count += 1
            terminated = line.endswith((b"\n", b"\r"))
            if remaining is not None:
                remaining -= len(line)
            yield line.decode(encoding)
            encoding = "utf-8"

    with absolute_io_path(path).open("rb") as handle:
        reader = csv.reader(lines(handle), strict=True)
        fields = next(reader, [])
        if len(set(fields)) != len(fields) or not _CSV_COLUMNS.issubset(fields):
            raise ValueError("Missing or invalid VRM CSV header")
        if byte_start:
            if byte_start < handle.tell():
                raise ValueError("CSV session boundary is inside the header")
            handle.seek(byte_start)
            reader = csv.reader(lines(handle), strict=True)

        while True:
            previous_line_count = line_count
            row_offset = handle.tell() if byte_start else None
            try:
                values = next(reader)
                if not values:
                    continue
                if len(values) != len(fields):
                    raise ValueError("Incorrect number of columns")
                row = dict(zip(fields, values))
                datetime.fromisoformat(row["datetime_local"])
                for key in _NUMERIC_COLUMNS:
                    # A missing channel is a plot gap, not a missing sample time.
                    value = float(row[key].strip() or "nan")
                    if math.isinf(value) or (key == "time_s" and math.isnan(value)):
                        raise ValueError(f"Non-finite {key}")
                    row[key] = value
                if row["time_s"] < 0:
                    raise ValueError("Negative elapsed time")
            except StopIteration:
                return
            except (ValueError, csv.Error) as exc:
                location = f"byte {row_offset}" if byte_start else f"line {line_count}"
                message = f"Invalid CSV row at {location}: {exc}"
                if not terminated and line_count == previous_line_count + 1:
                    raise _PartialCsvRow(message) from exc
                raise ValueError(message) from exc
            yield row


def _csv_stems(path: Path, session_id: str) -> list[str]:
    stem = path.name[:-len(_MANIFEST_SUFFIX)]
    candidates = [stem]
    if session_id and stem.endswith(f".{session_id}"):
        candidates.insert(0, stem[:-(len(session_id) + 1)])
    if not session_id:
        # A broken JSON file can still be paired by its conventional name.
        while "." in stem:
            stem = stem.rsplit(".", 1)[0]
            candidates.append(stem)
    return candidates


def _matching_csv(path: Path, session_id: str, csv_paths: dict[tuple[Path, str], Path]) -> Path | None:
    return next((csv_paths[path.parent, stem] for stem in _csv_stems(path, session_id)
                 if (path.parent, stem) in csv_paths), None)


def session_from_manifest(manifest_path: Path) -> VrmSessionSummary:
    """Resolve one sidecar and its sibling CSV without reading the CSV contents."""
    path = Path(manifest_path)
    try:
        if not path.name.endswith(_MANIFEST_SUFFIX):
            raise ValueError("Expected a .vrm.json manifest")
        record = _read_manifest(path)
        names = [f"{stem}.csv" for stem in _csv_stems(path, record.session_id)]
        output = (record.manifest or {}).get("output_csv")
        if isinstance(output, str):
            # The recorded filename may have a nonstandard extension. Pair it
            # only when the name agrees with this sidecar and use a sibling path.
            name = PureWindowsPath(output).name
            if name and path.name in (vrm_manifest_path(name, record.session_id).name, vrm_manifest_path(name).name):
                names.insert(0, name)
        for name in dict.fromkeys(names):
            csv_path = path.with_name(name)
            if absolute_io_path(csv_path).is_file():
                return replace(record, csv_path=csv_path)
        return replace(record, status="unreadable", reason="Paired CSV is missing")
    except _FILE_ERRORS + (RecursionError,) as exc:
        return VrmSessionSummary(None, path, "unreadable", str(exc))


def _sort_date(record: VrmSessionSummary) -> datetime:
    if record.session_start_utc is not None:
        return record.session_start_utc
    if record.modified_utc is not None:
        return record.modified_utc
    try:
        path = record.manifest_path or record.path
        return datetime.fromtimestamp(absolute_io_path(path).stat().st_mtime, timezone.utc)
    except (OSError, ValueError, OverflowError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _scan_open_csv(path: Path, offset: int = 0, prefix_sha256: str = "") -> VrmSessionSummary:
    count = 0
    start = None
    end = None
    reason = ""
    status = "open/interrupted"
    try:
        for row in _csv_rows(path, byte_start=offset):
            if count == 0:
                first = row
            last = row
            count += 1
    except _PartialCsvRow:
        reason = _PARTIAL_ROW_NOTE
    except _FILE_ERRORS as exc:
        status, reason, count = "unreadable", str(exc), None
    if count:
        try:
            start = datetime.fromisoformat(first["datetime_local"]).astimezone(timezone.utc)
            end = datetime.fromisoformat(last["datetime_local"]).astimezone(timezone.utc)
        except (OSError, ValueError, OverflowError):
            pass  # Sorting falls back to the file mtime.
    return VrmSessionSummary(
        path, None, status, reason, session_start_utc=start, session_end_utc=end, row_count=count,
        csv_offset=offset, csv_prefix_sha256=prefix_sha256,
    )


def scan_sessions(root: Path, *, include_simulated: bool = False) -> list[VrmSessionSummary]:
    """List sessions newest first, using mtime for files without a known start."""
    root = Path(root)
    if not include_simulated and any(part.casefold() == "simulated" for part in root.resolve().parts):
        return []
    csv_paths = {}
    manifests = []
    for directory, subdirs, names in os.walk(root):
        if not include_simulated:
            subdirs[:] = [name for name in subdirs if name.casefold() != "simulated"]
        for name in names:
            path = Path(directory) / name
            if name.lower().endswith(".csv"):
                csv_paths[path.parent, path.stem] = path
            elif name.endswith(_MANIFEST_SUFFIX):
                manifests.append(path)

    records = []
    paired: dict[Path, list[VrmSessionSummary]] = {}
    for path in manifests:
        try:
            record = _read_manifest(path)
        except _FILE_ERRORS + (RecursionError,) as exc:
            record = VrmSessionSummary(None, path, "unreadable", str(exc))
        csv_path = _matching_csv(path, record.session_id, csv_paths)
        hidden = not include_simulated and (record.manifest or {}).get("provenance", {}).get("simulated")
        if csv_path is not None:
            matches = paired.setdefault(csv_path, [])
            if not hidden:
                matches.append(replace(record, csv_path=csv_path))
        elif not hidden:
            reason = record.reason or "Paired CSV is missing"
            records.append(replace(record, status="unreadable", reason=reason))

    for path in csv_paths.values():
        if path not in paired:
            records.append(_scan_open_csv(path))
        elif paired[path]:
            records.extend(_scan_manifested_csv(path, paired[path]))
    # Keep fallback timestamps with the scan so neither view needs to stat files.
    records = [r if r.session_start_utc else replace(r, modified_utc=_sort_date(r)) for r in records]
    return sorted(records, key=_session_order, reverse=True)


def _session_order(record: VrmSessionSummary) -> tuple[datetime, bool, str]:
    return _sort_date(record), record.status == "open/interrupted", str(record.path)


def scan_folders(roots: tuple[Path, ...], *, include_simulated: bool) -> list[VrmSessionSummary]:
    """Merge recursive scans, preserving distinct sessions appended to the same CSV."""
    folders = set()
    for root in roots:
        try:
            if root.is_dir():
                folders.add(root.resolve())
        except (OSError, RuntimeError, ValueError):
            continue
    records = {}
    for folder in sorted(folders):
        if folders.intersection(folder.parents):
            continue
        try:
            for record in scan_sessions(folder, include_simulated=include_simulated):
                records[record.manifest_path or record.path, record.csv_offset] = record
        except OSError:
            continue  # A disconnected drive should not hide other folders.
    return sorted(records.values(), key=_session_order, reverse=True)


def _scan_manifested_csv(path: Path, records: list[VrmSessionSummary]) -> list[VrmSessionSummary]:
    csv_issue = ""
    try:
        for _ in _csv_rows(path):
            pass
    except _FILE_ERRORS as exc:
        csv_issue = str(exc)

    results = []
    boundary = None
    for record in sorted(records, key=lambda item: (item.manifest or {}).get("output_size_bytes", 0), reverse=True):
        reason = record.reason or csv_issue
        manifest = record.manifest
        if manifest is not None and (boundary is None or csv_issue):
            try:
                checksum = _checksum_status(path, manifest)
            except _FILE_ERRORS:
                checksum = "unavailable"
            if checksum.startswith("verified"):
                size = manifest["output_size_bytes"]
                if boundary is None:
                    boundary = (size, manifest["output_sha256"].lower(), checksum)
                if csv_issue and checksum == "verified (appended since session)":
                    # Later corruption leaves an authenticated older snapshot
                    # readable if every row within that snapshot is valid.
                    try:
                        for _ in _csv_rows(path, size):
                            pass
                        reason = ""
                    except _FILE_ERRORS:
                        pass
        results.append(replace(record, status="unreadable" if reason else record.status, reason=reason))

    if boundary is not None:
        offset, digest, checksum = boundary
        if checksum == "verified (appended since session)":
            tail = _scan_open_csv(path, offset, digest)
            if tail.row_count or tail.status == "unreadable":
                results.append(tail)
    return results


def _hash_prefix(path: Path, size: int, copy_to: BinaryIO | None = None) -> str:
    digest = hashlib.sha256()
    with absolute_io_path(path).open("rb") as handle:
        while size:
            chunk = handle.read(min(size, 1024 * 1024))
            if not chunk:
                raise ValueError("CSV is shorter than the manifest's recorded size")
            digest.update(chunk)
            if copy_to is not None:
                copy_to.write(chunk)
            size -= len(chunk)
    return digest.hexdigest()


def _checksum_status(path: Path, manifest: dict) -> str:
    expected = manifest.get("output_sha256", "").lower()
    if not expected:
        return "unavailable"
    size = manifest["output_size_bytes"]
    actual_size = absolute_io_path(path).stat().st_size
    if actual_size < size or _hash_prefix(path, size) != expected:
        return "mismatch"
    return "verified (appended since session)" if actual_size > size else "verified"


def _matches_window(row: dict, start: datetime, duration: float) -> bool:
    elapsed = row["time_s"]
    if elapsed > duration + 0.001:
        return False
    recorded = datetime.fromisoformat(row["datetime_local"])
    epoch = start.timestamp() + elapsed
    expected = datetime.fromtimestamp(epoch, tz=recorded.tzinfo)
    # Logger CSV timestamps are truncated to milliseconds; time_s is rounded.
    return abs((recorded - expected).total_seconds()) <= 0.001001


def load_session(summary: VrmSessionSummary) -> VrmSessionData:
    """Read the selected session, raising ValueError when its rows are unavailable."""
    path = summary.csv_path
    if summary.status == "unreadable" or path is None:
        raise ValueError(summary.reason or "Session CSV is unavailable")
    if summary.manifest is None:
        offset = summary.csv_offset
        rows = []
        reason = ""
        try:
            if offset:
                if _hash_prefix(path, offset) != summary.csv_prefix_sha256:
                    raise ValueError("CSV changed since the open append was scanned")
                # Keep a history selection tied to the rows observed at scan time.
                rows.extend(islice(_csv_rows(path, byte_start=offset), summary.row_count))
                reason = summary.reason
            else:
                rows.extend(_csv_rows(path))
        except _PartialCsvRow:
            reason = _PARTIAL_ROW_NOTE
        return VrmSessionData(replace(summary, reason=reason, row_count=len(rows)), rows, "unavailable")

    checksum = _checksum_status(path, summary.manifest)
    verified = checksum.startswith("verified")
    byte_limit = summary.manifest["output_size_bytes"] if verified else None
    rows = list(_csv_rows(path, byte_limit))
    count = summary.row_count
    start, end = summary.session_start_utc, summary.session_end_utc
    if count is None or start is None or end is None:
        raise ValueError("Missing manifest session window or row count")
    duration = (end - start).total_seconds()
    if count == 0:
        selected = []
    elif verified and len(rows) >= count:
        # The authenticated byte boundary identifies the last rows even if read in
        # a different time zone or during a repeated local hour at a DST change.
        selected = rows[-count:]
        if any(row["time_s"] > duration + 0.001 for row in selected):
            raise ValueError("Authenticated rows exceed the manifest session window")
    else:
        selected = [row for row in rows if _matches_window(row, start, duration)]
    if len(selected) != count:
        raise ValueError(f"Expected {count} session rows, found {len(selected)} in {path}")
    return VrmSessionData(summary, selected, checksum)


def session_report(data: VrmSessionData) -> SessionReport:
    """Compute a structured report from loaded session rows and manifest metadata."""
    record, rows = data.summary, data.rows
    manifest = record.manifest or {}
    times = [float(row["time_s"]) for row in rows]
    span = times[-1] - times[0] if times else 0.0
    start, end = record.session_start_utc, record.session_end_utc
    duration = (end - start).total_seconds() if start is not None and end is not None else span
    baseline = manifest.get("baseline_volts")
    if baseline is None and rows:
        baseline = [rows[0][f"{axis}_baseline_v"] for axis in _AXES]

    axes = []
    for index, axis in enumerate(_AXES):
        baseline_v = float(baseline[index]) if baseline is not None else None
        if baseline_v is not None and not math.isfinite(baseline_v):
            baseline_v = None
        # Fit each channel against only the timestamps where it has a reading.
        values, axis_times = [], []
        column = f"{axis}_volts"
        for t, row in zip(times, rows):
            value = float(row[column])
            if math.isfinite(value):
                values.append(value)
                axis_times.append(t)
        if not values:
            axes.append(AxisStats(axis, baseline_v))
            continue
        center = mean(axis_times)
        offsets = [time - center for time in axis_times]
        variance = sum(offset * offset for offset in offsets)
        average = mean(values)
        drift = None
        if variance:
            slope = sum(offset * (value - average) for offset, value in zip(offsets, values)) / variance
            drift = slope * 3600
        axes.append(AxisStats(
            axis=axis, baseline_v=baseline_v, mean_v=average, std_v=pstdev(values),
            drift_v_per_h=drift,
            change_from_baseline_v=values[-1] - baseline_v if baseline_v is not None else None,
            first_v=values[0], last_v=values[-1], min_v=min(values), max_v=max(values),
        ))

    provenance = manifest.get("provenance", {})
    display_unit = manifest.get("display_unit") or (rows[0].get("display_unit") if rows else None)
    return SessionReport(
        session_id=record.session_id or None,
        csv_path=record.csv_path,
        manifest_path=record.manifest_path,
        status=record.status,
        outcome=record.outcome,
        reason=record.reason,
        start_utc=start,
        end_utc=end,
        duration_s=duration,
        sample_count=len(rows),
        mean_interval_s=span / (len(times) - 1) if len(times) > 1 else None,
        interval_s=manifest.get("interval_s"),
        spacing_mode=manifest.get("spacing_mode"),
        display_unit=str(display_unit) if display_unit is not None else None,
        axes=tuple(axes),
        provenance_kind=provenance.get("kind") or None,
        provenance_statement=provenance.get("statement") or None,
        port=manifest.get("device", {}).get("port") or None,
        calibration=dict(manifest.get("calibration", {})),
        checksum_status=data.checksum_status,
        write_mode=manifest.get("write_mode"),
        error=manifest.get("error") or None,
        notes=(record.reason,) if record.reason else (),
    )


def summarize(data: VrmSessionData) -> str:
    """Describe the session and its raw-voltage statistics in plain text."""
    report = session_report(data)
    interval = f"{report.mean_interval_s:.6g} s" if report.mean_interval_s is not None else "unavailable"
    lines = [
        f"Duration: {report.duration_s:.6g} s",
        f"Sample count: {report.sample_count}",
        f"Mean interval: {interval}",
    ]
    baseline = ", ".join(
        f"{stats.axis.upper()} {stats.baseline_v:.6g} V"
        for stats in report.axes if stats.baseline_v is not None
    )
    lines.append(f"Baseline: {baseline or 'unavailable'}")

    for stats in report.axes:
        if stats.mean_v is None:
            continue
        drift = stats.drift_v_per_h
        change = stats.change_from_baseline_v
        drift_text = f"{drift:+.6g} V/h" if drift is not None else "unavailable"
        change_text = f"{change:+.6g} V" if change is not None else "unavailable"
        lines.append(
            f"{stats.axis.upper()}: mean {stats.mean_v:.6g} V, std (noise) {stats.std_v:.6g} V, "
            f"drift {drift_text}, total change from baseline {change_text}"
        )

    calibration = ", ".join(f"{key}={value}" for key, value in sorted(report.calibration.items()))
    path = report.csv_path or report.manifest_path
    if path is None:
        raise ValueError("Session has no file path")
    lines.extend((
        f"Outcome: {report.outcome}",
        f"Provenance: {report.provenance_kind or 'unavailable'}",
        f"Port: {report.port or 'unavailable'}",
        f"Calibration: {calibration or 'unavailable'}",
        f"Checksum: {report.checksum_status}",
        f"File: {path}",
    ))
    if report.provenance_statement:
        lines.append(str(report.provenance_statement))
    if report.error:
        lines.append(f"Session error: {report.error}")
    lines.extend(report.notes)
    return "\n".join(lines)
