"""COM ports the standalone apps already use on this PC.

A VB6 INI keeps the port numbers of the PC it came from. XYZ Control and VRM Logger
save the ports that work here, so an import can offer those instead.
"""
import json
from pathlib import Path

XYZ_PATH = Path.home() / ".rapidpy_xyz_control.json"
VRM_PATH = Path.home() / ".rapidpy_vrm_config.json"
AXES = (("changer_x", "x", "X"), ("changer_y", "y", "Y"), ("updown", "z", "Lift"), ("turning", "turn", "Turning"))


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _port(value):
    return value.strip().upper() if isinstance(value, str) else ""


def bench_port_changes(config, *, xyz_path=None, vrm_path=None):
    """List ``(key, label, configured, bench)`` where the standalone apps use another port."""
    changes = []
    xyz = _read(xyz_path or XYZ_PATH)
    ports = xyz.get("ports") if isinstance(xyz.get("ports"), dict) else {}
    bench = {key: _port(ports.get(name)) for key, name, _ in AXES}
    # Motor ports are one set. A partial or repeated set is not a working station.
    if config.motor_station.use_xy_table is True and all(bench.values()) and len(set(bench.values())) == len(bench):
        for key, _, label in AXES:
            current = _port(config.motor_station.ports.get(key))
            if current != bench[key]:
                changes.append((key, label, current, bench[key]))
    squid = _port(_read(vrm_path or VRM_PATH).get("port"))
    if squid and squid not in bench.values() and squid != _port(config.squid.port):
        changes.append(("squid", "SQUID", _port(config.squid.port), squid))
    return changes


def apply_bench_ports(config, changes):
    for key, _, _, port in changes:
        if key == "squid":
            config.squid.port = port
            continue
        config.motor_station.ports[key] = port
        if key == "changer_x":
            config.changer.port = port


def clear_missing_folders(config):
    """Drop ADwin and backup folders that exist only on the INI's old PC. Returns notes.

    An empty ADwin folder makes RAPID use the one installed here."""
    from rapidpy_common.adwin_af import default_sineout_process_file

    notes = []
    af = config.af_demag
    if af.bin_folder and not Path(af.bin_folder).is_dir():
        notes.append("The INI's ADwin folder isn't on this PC, so RAPID uses the one installed here.")
        af.bin_folder = ""
        af.process_file = default_sineout_process_file() or af.process_file
    backup = config.general.backup_dir
    if backup and not (Path(backup).is_absolute() and Path(backup).is_dir()):
        notes.append(f"The backup folder {backup} isn't on this PC. Choose one in General if you want backups.")
        config.general.backup_dir = ""
    return notes
