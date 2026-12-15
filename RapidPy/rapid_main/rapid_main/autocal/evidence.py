"""Durable, replayable evidence for AF sweeps."""
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime
from enum import Enum
from hashlib import sha256
import json
import os
from pathlib import Path
from types import UnionType
from typing import get_args, get_origin, get_type_hints
from uuid import UUID, uuid4

from rapid_main.calibration_registry import CalibrationRegistryError
from rapidpy_common.hardware_safety import HardwareSafetyStore
from rapidpy_common.paths import absolute_io_path

from .af import canonical_json, digest, finite
from .model import AttemptStatus, MountConfirmation, RepeatAttempt, RunPlan, RunReport


MANIFEST_SCHEMA = "rapidpy.autocal.manifest.v1"
EVENT_SCHEMA = "rapidpy.autocal.event.v1"
REPORT_SCHEMA = "rapidpy.autocal.report.v1"
CURVE_SCHEMA = "rapidpy.calibration.af_curve.v1"
VERIFY_SCHEMA = "rapidpy.verification.af_curve.v1"
INTENT_SCHEMA = "rapidpy.autocal.apply.v1"
EVENT_KINDS = {
    "session_started", "meter_prepared", "attempt_started", "attempt_finished",
    "range_changed", "point_committed", "session_finished", "recovery_verified",
}


def _reject_constant(value):
    raise ValueError(f"Nonfinite JSON value: {value}")


def parse_json(data):
    return json.loads(data, parse_constant=_reject_constant)


def read_object(path):
    try:
        payload = parse_json(absolute_io_path(path).read_bytes())
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object.")
        return payload
    except (UnicodeError, ValueError) as exc:
        raise CalibrationRegistryError(f"Invalid JSON in {path.name}: {exc}") from exc


def file_digest(path):
    return sha256(absolute_io_path(path).read_bytes()).hexdigest()


def sync_write(path, data, *, mode):
    # The long temporary names can pass Windows' 260-character limit.
    with absolute_io_path(path).open(mode) as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def write_object(path, payload, *, exclusive=False):
    data = canonical_json(payload) + b"\n"
    if exclusive:
        sync_write(path, data, mode="xb")
        return
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        sync_write(temporary, data, mode="xb")
        os.replace(absolute_io_path(temporary), absolute_io_path(path))
    finally:
        absolute_io_path(temporary).unlink(missing_ok=True)


class CoilCooling:
    """Retain the end of the last firing across runs under the station lease."""

    def __init__(self, root, coil):
        self.path = root / f"{coil.value.lower()}.json"

    def mark(self, field_off_utc):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Null means a ramp may have fired but its field-off time is unknown.
        write_object(self.path, {"last_fire_completed_utc": field_off_utc})

    def remaining(self, now, maximum, *, resume):
        try:
            state = read_object(self.path)
        except FileNotFoundError:
            return maximum if resume else 0.
        try:
            stamp = state["last_fire_completed_utc"]
            if stamp is None:
                return maximum
            elapsed = (datetime.fromisoformat(now) - datetime.fromisoformat(stamp)).total_seconds()
        except (KeyError, TypeError, ValueError) as exc:
            raise CalibrationRegistryError("Invalid AF coil cooling timestamp.") from exc
        return max(0., maximum - elapsed) if elapsed >= 0 else maximum


def decode(record_type, value):
    """Decode only the explicitly declared types of an immutable evidence record."""
    container = get_origin(record_type)
    if container is UnionType:
        for variant in get_args(record_type):
            try:
                return decode(variant, value)
            except (KeyError, TypeError, ValueError):
                continue
        raise ValueError(f"Value does not match {record_type}.")
    if container is tuple:
        if not isinstance(value, list):
            raise TypeError("Expected a JSON array.")
        args = get_args(record_type)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(decode(args[0], item) for item in value)
        return tuple(decode(kind, item) for kind, item in zip(args, value, strict=True))
    if record_type is Path and isinstance(value, str):
        return Path(value)
    if isinstance(record_type, type) and issubclass(record_type, Enum):
        return record_type(value)
    if is_dataclass(record_type):
        hints = get_type_hints(record_type)
        if not isinstance(value, dict) or set(hints) != set(value):
            raise ValueError(f"Invalid fields for {record_type.__name__}.")
        return record_type(**{name: decode(kind, value[name]) for name, kind in hints.items()})
    if (record_type is float and finite(value)) or (record_type is not float and type(value) is record_type):
        return value
    raise ValueError(f"Expected {record_type}.")


def decoded(record_type, payload):
    try:
        return decode(record_type, payload)
    except (KeyError, TypeError, ValueError) as exc:
        raise CalibrationRegistryError(f"Invalid {record_type.__name__} evidence: {exc}") from exc


def safe_run_id(run_id):
    try:
        if str(UUID(run_id)) != run_id:
            raise ValueError(run_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise CalibrationRegistryError("Invalid AF run identity.") from exc
    return run_id


class Journal:
    def __init__(self, root, run_id):
        self.run_id = safe_run_id(run_id)
        self.folder = root / run_id
        self.manifest_path = self.folder / "manifest.json"
        self.path = self.folder / "evidence.jsonl"
        self.report_path = self.folder / "report.json"
        self.artifact_path = self.folder / "artifact.json"
        self.rows = []
        self.write_failed = False

    @contextmanager
    def lock(self):
        with HardwareSafetyStore(self.folder / "writer").file_lease():
            yield

    def create(self, plan, profile, effective, confirmation, utc):
        mount = asdict(confirmation)
        del mount["challenge_id"]
        write_object(self.manifest_path, {
            "schema": MANIFEST_SCHEMA, "run_id": self.run_id, "created_utc": utc, "plan": asdict(plan),
            "station_profile": profile, "effective_config": effective, "thresholds": asdict(plan.limits),
            "mount_confirmation": mount,
        }, exclusive=True)
        sync_write(self.path, b"", mode="xb")

    def manifest(self):
        payload = read_object(self.manifest_path)
        try:
            if payload["schema"] != MANIFEST_SCHEMA or payload["run_id"] != self.run_id:
                raise ValueError("Manifest identity mismatch.")
            plan = payload["plan"].copy()
            saved_hash = plan.pop("plan_sha256")
            if (digest(plan) != saved_hash or digest(payload["effective_config"]) != plan["config_sha256"]
                    or digest(payload["station_profile"]) != plan["station_sha256"]
                    or payload["thresholds"] != plan["limits"] or plan["version"] != 1):
                raise ValueError("Manifest checksum mismatch.")
            if plan["active"] is not None:
                active = plan["active"].copy()
                if digest_without(active, "sha256") != active["sha256"]:
                    raise ValueError("Applied curve checksum mismatch.")
            mount = payload["mount_confirmation"]
            decoded(MountConfirmation, {**mount, "challenge_id": ""})
            if "challenge_id" in mount or mount["plan_sha256"] != saved_hash or mount["operator"] != plan["operator"]:
                raise ValueError("Mount confirmation mismatch.")
            return payload, decoded(RunPlan, payload["plan"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CalibrationRegistryError(f"Invalid AF manifest: {exc}") from exc

    def load(self, *, repair_tail=False):
        self.rows = []
        data = self.path.read_bytes()
        prefix, separator, tail = data.rpartition(b"\n")
        if not separator and data:
            tail = data
        if tail and repair_tail:
            sync_write(self.folder / f"torn-{uuid4().hex}.jsonl", tail, mode="xb")
            with self.path.open("r+b") as handle:
                handle.truncate(len(prefix) + len(separator))
                handle.flush()
                os.fsync(handle.fileno())
        seen = set()
        current = None
        for line in prefix.split(b"\n") if prefix else ():
            try:
                row = parse_json(line)
                if (not isinstance(row, dict) or row.get("schema") != EVENT_SCHEMA
                        or type(row.get("seq")) is not int or row["seq"] != len(self.rows) + 1
                        or row.get("kind") not in EVENT_KINDS or not isinstance(row.get("payload"), dict)
                        or not isinstance(row.get("utc"), str) or not isinstance(row.get("session_id"), str)):
                    raise ValueError("Invalid journal event or sequence.")
                kind, session = row["kind"], row["session_id"]
                if kind == "session_started":
                    if session in seen:
                        raise ValueError("Duplicate session.")
                    current = session
                    seen.add(session)
                elif kind != "recovery_verified" and session != current:
                    raise ValueError("Journal event outside its session.")
                if kind == "session_finished":
                    current = None
            except (UnicodeError, TypeError, ValueError) as exc:
                raise CalibrationRegistryError(f"Invalid AF journal at row {len(self.rows) + 1}: {exc}") from exc
            self.rows.append(row)
        return tuple(self.rows)

    def append(self, kind, payload, session, utc):
        row = dict(schema=EVENT_SCHEMA, seq=len(self.rows) + 1, utc=utc,
                   session_id=session, kind=kind, payload=payload)
        try:
            data = canonical_json(row)
            sync_write(self.path, data + b"\n", mode="ab")
        except (OSError, ValueError, TypeError):
            self.write_failed = True
            raise
        self.rows.append(parse_json(data))

    def attempts(self):
        started, finished, ordinals = {}, {}, {}
        for row in self.rows:
            kind, payload = row["kind"], row["payload"]
            if kind not in {"attempt_started", "attempt_finished"}:
                continue
            try:
                key = payload["point_index"], payload["attempt_index"]
                if any(type(i) is not int or i < 1 for i in key):
                    raise ValueError("Invalid attempt indices.")
                if kind == "attempt_started":
                    if key in started or key[1] != ordinals.get(key[0], 0) + 1:
                        raise ValueError("Attempt ordinals are out of order.")
                    started[key] = (row["session_id"], payload["repeat_index"], row["utc"])
                    ordinals[key[0]] = key[1]
                else:
                    attempt = decoded(RepeatAttempt, payload["attempt"])
                    if (key in finished or started.get(key) !=
                            (row["session_id"], attempt.repeat_index, attempt.started_utc)
                            or key != (attempt.point_index, attempt.attempt_index)):
                        raise ValueError("Attempt completion does not match its start.")
                    finished[key] = attempt
            except (KeyError, TypeError, ValueError) as exc:
                raise CalibrationRegistryError(f"Invalid attempt journal: {exc}") from exc
        return tuple(finished.get(key) or RepeatAttempt(
            key[0], repeat, key[1], stamp, stamp, None, None, None, None, None, None, 0., False,
            AttemptStatus.INTERRUPTED, "No durable completion for this attempt.")
            for key, (_, repeat, stamp) in started.items())

    def write_report(self, report):
        payload = asdict(report)
        payload["evidence_path"] = self.path.name
        payload["artifact_path"] = self.artifact_path.name if report.artifact_path is not None else None
        write_object(self.report_path, {"schema": REPORT_SCHEMA, "report": payload})

    def read_report(self):
        payload = read_object(self.report_path)
        if payload.get("schema") != REPORT_SCHEMA:
            raise CalibrationRegistryError("Invalid AF report schema.")
        report = decoded(RunReport, payload.get("report"))
        if (report.run_id != self.run_id or report.evidence_path != Path(self.path.name)
                or report.artifact_path not in {None, Path(self.artifact_path.name)}):
            raise CalibrationRegistryError("Invalid AF report identity or paths.")
        from dataclasses import replace
        return replace(report, evidence_path=self.path,
                       artifact_path=self.artifact_path if report.artifact_path is not None else None)


def digest_without(payload, key):
    return digest({name: value for name, value in payload.items() if name != key})
