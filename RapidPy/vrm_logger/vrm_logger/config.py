from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

from rapidpy_common.paths import absolute_io_path, station_data_directory

from .models import CalibrationFactors


CONFIG_FILE = Path.home() / ".rapidpy_vrm_config.json"
HISTORY_DIR_LIMIT = 20



def default_data_dir() -> Path:
    """Visible per-user folder for VRM CSVs (``Documents\\RapidPy VRM``)."""
    documents = ""
    try:
        from PySide6 import QtCore
        documents = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.DocumentsLocation)
    except Exception:
        pass
    return Path(documents or Path.home() / "Documents") / "RapidPy VRM"


def _install_roots() -> list[Path]:
    roots = []
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        roots.append(Path(local) / "Programs" / "RapidPy")
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).parent)
    return roots


def is_install_folder(folder: Path | str) -> bool:
    """True for the RapidPy program folders, which a reinstall replaces."""
    path = Path(folder).absolute()
    candidates = {path}
    try:
        candidates.add(path.resolve())
    except (OSError, RuntimeError):
        pass
    for root in _install_roots():
        forms = {root.absolute()}
        try:
            forms.add(root.resolve())
        except (OSError, RuntimeError):
            pass
        for form in forms:
            for candidate in candidates:
                if candidate == form or form in candidate.parents:
                    return True
    return False


def data_folder(folder: Path | str | None) -> Path:
    """The folder to suggest for a CSV: never empty, relative, or inside the install."""
    text = str(folder or "").strip()
    if not text or text == "." or is_install_folder(text):
        return default_data_dir()
    return Path(text).absolute()

@dataclass(slots=True)
class AppConfig:
    port: str = ""
    interval_s: float = 1.0
    spacing_mode: str = "Linear"
    output_file: str = ""  # Older versions stored a complete path.
    output_dir: str = ""
    display_unit: str = "Moment"
    calibration_x: float = -3.410
    calibration_y: float = -3.470
    calibration_z: float = -2.516
    range_fact: float = 1e-5
    ini_path: str = ""
    window_geometry: str = ""
    archive_dir: str = ""
    read_delay_s: float = 1.0
    history_dirs: list[str] = field(default_factory=list)

    def remember_history_dir(self, folder: Path) -> None:
        # Only resolve the just-written folder. Older volumes may be offline.
        folder = folder.resolve()
        recent = dict.fromkeys([folder, *map(Path, self.history_dirs)])
        self.history_dirs = [str(path) for path in recent][:HISTORY_DIR_LIMIT]

    @property
    def factors(self) -> CalibrationFactors:
        return CalibrationFactors(
            x=self.calibration_x,
            y=self.calibration_y,
            z=self.calibration_z,
        )


def default_csv_path(folder: Path, day: date) -> Path:
    stem = f"VRM_{day.isoformat()}"
    path = folder / f"{stem}.csv"
    suffix = 2
    while absolute_io_path(path).exists():
        path = folder / f"{stem}_{suffix}.csv"
        suffix += 1
    return path


def port_key(port: str) -> str:
    name = port.strip().removeprefix("\\\\.\\")
    match = re.fullmatch(r"COM0*([1-9]\d*)", name, re.IGNORECASE)
    return f"COM{match[1]}" if match else name


def station_ports() -> tuple[str, set[str]]:
    """Read actual assignments without importing RAPID or filling in device defaults."""
    path = Path(os.environ.get("RAPID_CONFIG") or Path.home() / ".rapid" / "config.json")
    try:
        station = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return "", set()
    if not isinstance(station, dict):
        raise ValueError("Expected a RAPID station settings object")
    squid = station.get("squid", {}).get("port") or ""
    reserved = set()
    for role, device in station.items():
        if role == "squid" or not isinstance(device, dict):
            continue
        # Includes motor_station.ports and the Hirst profile's integer serial_port.
        for value in (device.get("port"), device.get("serial_port"), *device.get("ports", {}).values()):
            if type(value) is int:
                value = f"COM{value}"
            if value:
                reserved.add(port_key(value))
    return port_key(squid), reserved


def load_config() -> AppConfig:
    if not CONFIG_FILE.exists():
        return AppConfig()

    try:
        payload = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AppConfig()

    defaults = AppConfig()
    merged = asdict(defaults)
    for key in merged:
        if key in payload:
            merged[key] = payload[key]

    folders = merged["history_dirs"]
    merged["history_dirs"] = [
        path for path in folders if isinstance(path, str) and path.strip()
    ][:HISTORY_DIR_LIMIT] if isinstance(folders, list) else []
    return AppConfig(**merged)


def save_config(config: AppConfig) -> None:
    try:
        CONFIG_FILE.write_text(
            json.dumps(asdict(config), indent=2, sort_keys=True),
            encoding="utf-8",
        )
    except OSError:
        # Config persistence failure should not stop the run.
        return


# ---------------------------------------------------------------------------
# INI calibration helpers
# ---------------------------------------------------------------------------

def _auto_find_ini() -> Path | None:
    """Search for Paleomag_v3.INI relative to this package."""
    # Look in VB6/ sibling of the repo root (4 levels up from this file:
    # vrm_logger/vrm_logger/config.py → vrm_logger → RapidPy → repo root)
    here = Path(__file__).resolve()
    bundle = getattr(sys, "_MEIPASS", None)
    roots = ([Path(bundle)] if bundle else []) + list(here.parents[2:6])
    for root in roots:
        candidate = root / "VB6" / "Paleomag_v3.INI"
        if candidate.exists():
            return candidate
    return None


def stable_calibration_path(path: Path) -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    if not bundle or not path.resolve().is_relative_to(Path(bundle).resolve()):
        return path
    destination = station_data_directory("vrm", "calibration") / path.name
    data = path.read_bytes()
    if destination.is_file() and destination.read_bytes() == data:
        return destination
    temporary = None
    try:
        with NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination


def read_calibration_from_ini(
    ini_path: Path,
) -> tuple[float, float, float, float] | None:
    """Return ``(xcal, ycal, zcal, range_fact)`` from *ini_path*, or ``None``."""
    try:
        text = ini_path.read_text(encoding="latin-1")
    except OSError:
        return None

    in_section = False
    vals: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.lower() == "[magnetometercalibration]":
            in_section = True
            continue
        if in_section:
            if stripped.startswith("["):
                break
            if "=" in stripped:
                k, _, v = stripped.partition("=")
                vals[k.strip().lower()] = v.strip()

    try:
        xcal = float(vals.get("xcal", "-3.410"))
        ycal = float(vals.get("ycal", "-3.470"))
        zcal = float(vals.get("zcal", "-2.516"))
        rfact = float(vals.get("rangefact", "0.00001"))
        return xcal, ycal, zcal, rfact
    except ValueError:
        return None
