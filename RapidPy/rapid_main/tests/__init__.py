"""rapid_main test package.

tools/test_rapid_main.py keeps tests away from the operator's settings. Do the same
here for tests started without it: a test once left its samples in the real changer list.
"""
import atexit
import os
import shutil
import tempfile

from PySide6 import QtCore

if QtCore.QSettings.__name__ != "IsolatedSettings":
    _folder = tempfile.mkdtemp(prefix="rapidpy-tests-")
    atexit.register(shutil.rmtree, _folder, ignore_errors=True)
    os.environ["RAPID_CONFIG"] = os.path.join(_folder, "config.json")
    os.environ["RAPID_SAFETY_STATE"] = os.path.join(_folder, "hardware_safety.json")
    _Settings = QtCore.QSettings
    _Settings.setPath(_Settings.Format.IniFormat, _Settings.Scope.UserScope, _folder)

    class IsolatedSettings(_Settings):
        def __init__(self, *args, **kwargs):
            if len(args) == 2 and all(isinstance(arg, str) for arg in args):
                args = (_Settings.Format.IniFormat, _Settings.Scope.UserScope, *args)
            super().__init__(*args, **kwargs)

    QtCore.QSettings = IsolatedSettings
