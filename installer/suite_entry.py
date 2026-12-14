"""Dispatch by the original Windows executable name, including Main Console."""
from importlib import import_module
import json
from multiprocessing import freeze_support
import os
from pathlib import Path
import sys


def entry_point():
    apps = json.loads(sys._rapidpy_version_handle.read().decode("utf-8-sig"))
    stem = Path(sys.executable).stem.casefold()
    module, = [key for key, app in apps.items()
               if not app.get("Retired") and stem in (app["Exe"].casefold(), app.get("Console", "").casefold())]
    if module == "rapid_main":
        from rapid_main.__main__ import console_main
        return console_main
    return import_module(f"{module}.app").main


def self_check():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    try:
        import hardware_guard
        guard = hardware_guard.install()
        entry = entry_point()
        if entry.__module__ == "rapid_main.__main__":
            import_module("rapid_main.app")
        from PySide6.QtCore import QCoreApplication
        if not callable(entry) or guard.attempts or QCoreApplication.instance() is not None:
            raise RuntimeError("Invalid entry point or unexpected startup side effects")
        result = f"{entry.__module__}:{entry.__name__}"
        status = 0
    except Exception:
        import traceback
        result = traceback.format_exc()
        status = 1
    if sys.stdout:
        print(result)
    # Windowed bootloaders have no stdout. The verification script supplies
    # a temporary file so it can check the actual imported function too.
    if output := os.getenv("RAPIDPY_SELF_CHECK_REPORT"):
        Path(output).write_text(result, encoding="utf-8")
    return status


if __name__ == "__main__":
    freeze_support()
    if "--self-check" in sys.argv:
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(prefix="rapidpy-check-") as profile:
            for variable in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "RAPID_STATION_DATA_DIR"):
                os.environ[variable] = profile
            raise SystemExit(self_check())
    raise SystemExit(entry_point()())
