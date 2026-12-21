"""Where calibration runs are kept in the data folder.

Every run gets its own folder, sorted by kind and month, the way AF firings are kept
by month in the AF history::

    <data folder>/calibration/<kind>/<YYYY-MM>/<kind with dashes>-<YYYYMMDD-HHMMSS>/

Practice runs in No-Comm go under ``<data folder>/SIMULATED`` with the same layout.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

#: Kinds of calibration run and the name each run folder starts with.
KINDS = {'tray_survey': 'tray-survey', 'xy_alignment': 'xy-alignment', 'squid_height': 'squid-height'}

#: Where 4.1.3 and earlier saved tray surveys, still read for the history.
LEGACY_FOLDERS = {'tray_survey': 'tray_surveys'}

README = """# Calibration runs

RAPID saves every calibration run here, one folder per run:

    calibration/<kind>/<YYYY-MM>/<kind>-<YYYYMMDD-HHMMSS>/

- `tray_survey`: Diagnostics → Tray Survey. `survey.json` holds the settings and the
  summary, `cups.csv` one row per cup, `touches.csv` every touch, and
  `lift_trace.csv` the lift's readings during each descent.
- `xy_alignment`: Diagnostics → XY Tray Alignment. `session.json` says who changed
  which cups, `positions_before.csv` and `positions_after.csv` hold every cup's X and Y,
  and `changes.csv` lists each edit.
- `squid_height`: Diagnostics → SQUID Height Survey. `survey.json` holds the plan, the
  readings and the fitted peak, `readings.csv` every reading as it was taken, and
  `profile.csv` the chip's signal by height.

Times in folder names are the station's local time. Files are never changed after a run.
"""


def calibration_root(data_root: Path | str) -> Path:
    return Path(data_root).expanduser() / 'calibration'


def new_run_folder(data_root: Path | str, kind: str, started: datetime) -> Path:
    """Create and return an empty folder for a run that started at ``started``."""
    prefix = KINDS[kind]
    local = started.astimezone() if started.tzinfo else started
    month = calibration_root(data_root) / kind / local.strftime('%Y-%m')
    name = f'{prefix}-{local.strftime("%Y%m%d-%H%M%S")}'
    month.mkdir(parents=True, exist_ok=True)
    readme = calibration_root(data_root) / 'README.md'
    if not readme.exists():
        readme.write_text(README, encoding='utf-8')
    for number in range(1, 100):
        folder = month / (name if number == 1 else f'{name}-{number}')
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder
    raise FileExistsError(f'Too many {kind} runs started at {name}.')


def run_folders(data_root: Path | str, kind: str) -> list[Path]:
    """Every saved run of ``kind``, newest first, including the pre-4.1.4 folder."""
    prefix = KINDS[kind]
    root = Path(data_root).expanduser()
    found = [path for path in (calibration_root(root) / kind).glob(f'*/{prefix}-*') if path.is_dir()]
    legacy = LEGACY_FOLDERS.get(kind)
    if legacy:
        found += [path for path in (root / legacy).glob(f'{prefix}-*') if path.is_dir()]
    return sorted(found, key=lambda path: path.name, reverse=True)
