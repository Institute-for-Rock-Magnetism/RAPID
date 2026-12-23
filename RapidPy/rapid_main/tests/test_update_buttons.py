"""Every installed app shows its own version and a working Check for updates button."""
import json
import os
from pathlib import Path
import re
import tempfile
import unittest

from hardware_guard import run_guarded_python

RAPIDPY = Path(__file__).resolve().parents[2]
RETIRED = {"changer_xy_control", "updown_control"}  # kept as libraries; no app is installed
MODULES = [name for name in re.findall(r"path = RapidPy/(\S+)",
                                       (RAPIDPY.parent / ".gitmodules").read_text(encoding="utf-8"))
           if name != "rapidpy_common" and name not in RETIRED]

# Runs the app's real main() and reports once its event loop would start.
_LAUNCH = r'''
import contextlib, importlib, json, os, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PySide6 import QtCore, QtGui, QtWidgets

module, home, picture = sys.argv[1], sys.argv[2], sys.argv[3]
sys.argv[1:] = []
Ini = QtCore.QSettings.Format.IniFormat
QtCore.QSettings.setPath(Ini, QtCore.QSettings.Scope.UserScope, home)
class IsolatedSettings(QtCore.QSettings):
    """QSettings(organization, app) always means the registry; keep it in the test folder."""
    def __init__(self, *args, **kwargs):
        if len(args) >= 2 and all(isinstance(arg, str) for arg in args[:2]):
            args = (Ini, QtCore.QSettings.Scope.UserScope, *args)
        super().__init__(*args, **kwargs)
QtCore.QSettings = IsolatedSettings
from rapidpy_common.labupdate.manifest import Release, fetch_manifest
from rapidpy_common.labupdate import tls
def no_network(*args, **kwargs):
    raise AssertionError("Real network is forbidden")
tls.urlopen = no_network
fetch_manifest.__defaults__ = (no_network,)

def report(*_):
    app = QtWidgets.QApplication.instance()
    for _ in range(20):
        app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 20)
    buttons = [w for w in app.allWidgets() if w.objectName() == "CheckUpdatesButton"]
    button = buttons[0]
    window, updater = button.window(), button.updater
    rect = QtCore.QRect(button.mapTo(window, QtCore.QPoint()), button.size())
    result = dict(count=len(buttons), text=button.text(), name=button.accessibleName(), visible=button.isVisible(),
                  inside=window.rect().contains(rect), feed=updater.config.feed_url, check_only=updater.check_only,
                  app_name=updater.config.app_name, scheduled=updater._timer.isActive(),
                  overlaps=[type(w).__name__ for w in button.parentWidget().findChildren(
                      QtWidgets.QWidget, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly)
                      if w is not button and w.isVisible() and not w.isWindow() and w.geometry().intersects(button.geometry())
                      and not isinstance(w, QtWidgets.QSizeGrip) and not w.testAttribute(
                          QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                      and w.objectName() != "glassBackdrop"])
    if picture:
        window.grab().save(picture)
    release = Release("9.0.0", "Synthetic notes", None, "https://github.com/x/y", "")
    opened = []
    with (patch("rapidpy_common.labupdate.qt.fetch_manifest", lambda *a: release),
          patch.object(QtGui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))):
        button.click()
        clock = QtCore.QElapsedTimer(); clock.start()
        while updater._jobs and clock.elapsed() < 10000:
            app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 20)
        result.update(status=updater.state.status, popover=button.popover.isVisible(),
                      message=button.popover.status.text(), action=button.popover.action.text())
        if picture:
            button.popover.grab().save(picture.replace(".png", "-popover.png"))
        surface = button.popover.grab().toImage().pixelColor(4, 4)
        text = button.popover.status.palette().color(QtGui.QPalette.ColorRole.WindowText)
        result["contrast"] = abs(surface.lightness() - text.lightness())
        button.popover.action.click()
    result["opened"] = opened
    result["isolated"] = Path(updater.prefs.fileName()).is_relative_to(home)
    print("RESULT" + json.dumps(result), flush=True)
    os._exit(0)

QtWidgets.QApplication.exec = report
# COM Port Mapper sweeps the listed ports as it opens. Never show it the station's.
from serial.tools import list_ports
list_ports.comports = lambda *args, **kwargs: []
app_module = importlib.import_module(module + ".app")
if module == "usb234_output_test":
    app_module._mcc_devices = lambda: (None, None, [SimpleNamespace(unique_id="DEMO")])
if module == "com_port_mapper":  # it lists the USB-234 boards as it opens
    app_module.list_usb234 = lambda: []
if module == "vrm_logger":  # it looks for the SQUID as it opens
    app_module.MainWindow._find_squid = lambda window: None
# Both look for their driver as they start; the hardware guard forbids that here.
import ctypes
from rapidpy_common import gaussmeter
def no_driver(*args, **kwargs):
    raise OSError("No driver in tests")
if module == "adwin_comms":
    ctypes.WinDLL = no_driver
gaussmeter.find_usb5100_helper = lambda: None
app_module.main()
'''


def launch(module: str, folder: str, picture: str = "") -> dict:
    home = Path(folder) / module
    home.mkdir()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", RAPIDPY_ROOT=str(RAPIDPY), HOME=str(home),
               USERPROFILE=str(home), LOCALAPPDATA=str(home), APPDATA=str(home),
               PYTHONPATH=os.pathsep.join([str(RAPIDPY / name) for name in (*MODULES, *RETIRED)
                                           if (RAPIDPY / name / name).is_dir()] + [str(RAPIDPY)]))
    done = run_guarded_python(["-c", _LAUNCH, module, str(home), picture], env=env,
                              capture_output=True, text=True, timeout=120)
    lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT")]
    if not lines:
        raise AssertionError(f"{module} did not start:\n{done.stdout[-2000:]}\n{done.stderr[-4000:]}")
    return json.loads(lines[0][6:])


class UpdateButtonTests(unittest.TestCase):
    def test_every_app_has_a_visible_working_button(self):
        self.assertEqual(len(MODULES), 16)
        with tempfile.TemporaryDirectory() as folder:
            for module in MODULES:
                with self.subTest(module=module):
                    package = RAPIDPY / module / module
                    source = (package if package.is_dir() else package.parent) / "__init__.py"
                    version = re.search(r'^__version__ = "([^"]+)"', source.read_text(encoding="utf-8"), re.M)[1]
                    repo = "https://github.com/Institute-for-Rock-Magnetism/rapidpy-" + module.replace("_", "-")
                    result = launch(module, folder)
                    self.assertTrue(result["isolated"])
                    self.assertEqual(result["count"], 1)
                    self.assertEqual((result["text"], result["name"]), (f"v{version}", "Check for updates"))
                    self.assertTrue(result["visible"])
                    self.assertTrue(result["inside"])
                    self.assertEqual(result["overlaps"], [])
                    self.assertEqual(result["feed"], repo + "/releases/latest/download/latest.json")
                    self.assertTrue(result["check_only"])
                    self.assertFalse(result["scheduled"])  # a source checkout checks only when asked
                    self.assertTrue(result["popover"])
                    self.assertGreater(result["contrast"], 120)  # the glass themes once painted it black
                    self.assertEqual(result["status"], "available")
                    self.assertIn("Update available: v9.0.0", result["message"])
                    self.assertEqual(result["action"], "Open download page")
                    self.assertEqual(result["opened"], [repo + "/releases/latest"])


if __name__ == "__main__":
    unittest.main()
