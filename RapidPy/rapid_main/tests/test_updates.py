"""Offline tests for the shared RAPID and VRM updater integration."""

from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtTest, QtWidgets

import rapid_main
import rapidpy_common
from labupdate_signing import public_key, sign
from rapid_main.device_ownership import DeviceOwnershipManager
from rapid_main.update_gate import busy_reason as rapid_busy_reason, track_external_process
from rapidpy_common import updates
from rapidpy_common.labupdate import install, manifest, tls
from rapidpy_common.labupdate.config import platform_key
from rapidpy_common.labupdate.state import button_view
from rapidpy_common.updates import InstrumentUpdater, add_update_button, update_config
from vrm_logger.updates import busy_reason as vrm_busy_reason

RAPIDPY = Path(__file__).resolve().parents[2]
ARCHIVE_URL = "https://github.com/Institute-for-Rock-Magnetism/RAPID/releases/download/v9.0.0/test.zip"


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        # The functions capture tls.urlopen in their default arguments at import.
        self.network = Mock(side_effect=AssertionError("Real network is forbidden"))
        self.enterContext(patch.object(tls, "urlopen", self.network))
        self.enterContext(patch.object(manifest.fetch_manifest, "__defaults__", (self.network,)))
        self.enterContext(patch.object(install.download_archive, "__defaults__", (self.network,)))
        self.real_runner = self.enterContext(patch.object(
            install, "detached_runner", side_effect=AssertionError("Real helpers are forbidden"),
        ))
        self.enterContext(patch.object(install.prepare_install, "__defaults__", (self.real_runner,)))
        self.addCleanup(self.network.assert_not_called)
        self.addCleanup(self.real_runner.assert_not_called)

        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = QtCore.QSettings(str(self.tmp / "updates.ini"), QtCore.QSettings.Format.IniFormat)
        self.root = self.tmp / "RapidPyMain"
        self.root.mkdir()
        (self.root / "RapidPyMain.exe").write_bytes(b"old exe")
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(self.dispose_window)
        self.check_gate = Mock(return_value=None)
        self.confirm = Mock(return_value=True)
        self.notify = Mock()
        self.commands = []

    def dispose_window(self):
        self.window.close()
        self.window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    def updater(self, *, with_root=True, **kwargs):
        config = replace(update_config(), pubkey=public_key())
        options = {
            "settings": self.settings, "busy_reason": self.check_gate, "confirm": self.confirm,
            "notify": self.notify, "runner": self.commands.append, "show_progress": False,
            "opener": self.network,
        }
        if with_root:
            options["root"] = self.root
        updater = InstrumentUpdater(config, rapidpy_common.__version__, self.window, **(options | kwargs))
        self.addCleanup(updater.shutdown)
        return updater

    def signed_feed(self, *, tampered=False):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("RapidPyMain/RapidPyMain.exe", b"new exe")
        data = archive.getvalue()
        feed = json.dumps({
            "version": "9.0.0", "notes": "Synthetic release notes",
            "platforms": {platform_key(): {"url": ARCHIVE_URL, "signature": sign(data)}},
        }).encode()
        payloads = {update_config().feed_url: feed, ARCHIVE_URL: data + (b"tampered" if tampered else b"")}

        def open_fake(request, *, timeout):
            payload = payloads[request.full_url]
            response = io.BytesIO(payload)
            response.headers = {"Content-Length": str(len(payload))}
            return response

        return open_fake

    def wait_for_workers(self, updater):
        for _ in range(500):
            QtTest.QTest.qWait(10)
            if not updater._jobs:
                return
        self.fail(f"Updater worker timed out with state {updater.state!r}")

    def download(self, updater):
        updater.check(manual=True)
        self.wait_for_workers(updater)
        self.assertEqual(updater.state.status, "available")
        updater.download()
        self.wait_for_workers(updater)

    def ready_updater(self, **kwargs):
        updater = self.updater(opener=self.signed_feed(), **kwargs)
        self.download(updater)
        self.assertEqual(updater.state.status, "ready")
        return updater

    def test_vendored_hashes(self):
        folder = RAPIDPY / "rapidpy_common" / "labupdate"
        lines = (folder / "VENDORED").read_text(encoding="utf-8").splitlines()
        self.assertIn("duserzym/UPbRPy GUI/labupdate at 13b1ff2", lines[0])
        self.assertIn("c4eccc9", lines[2])
        hashes = dict(line.split("  ", 1)[::-1] for line in lines[3:])
        self.assertEqual(len(hashes), 12)
        self.assertEqual(set(hashes), {p.name for p in folder.iterdir() if p.suffix in {".py", ".md"}})
        for name, expected in hashes.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), expected)

    def test_version_and_feeds(self):
        project = tomllib.loads((RAPIDPY / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(rapidpy_common.__version__, project["project"]["version"])
        self.assertEqual(rapid_main.__version__, rapidpy_common.__version__)
        main, vrm = update_config(), update_config("vrm_logger", "RapidPy VRM Decay Logger")
        self.assertEqual((main.app_name, vrm.app_name), ("RAPID", "RapidPy VRM Decay Logger"))
        self.assertEqual(main.repo, "Institute-for-Rock-Magnetism/RAPID")
        self.assertEqual(vrm.repo, "Institute-for-Rock-Magnetism/rapidpy-vrm-logger")
        self.assertEqual(main.pubkey, vrm.pubkey)
        self.assertNotEqual(main.settings_app, vrm.settings_app)

    def test_busy_gate_blocks_install(self):
        updater = self.ready_updater()
        self.check_gate.return_value = "Measurement is running"
        state = updater.state
        updater.install()
        self.notify.assert_called_once_with("Measurement is running")
        self.confirm.assert_not_called()
        self.assertEqual(self.commands, [])
        self.assertIs(updater.state, state)

    def test_declined_confirmation_blocks_install(self):
        updater = self.ready_updater()
        self.confirm.return_value = False
        state = updater.state
        updater.install()
        self.confirm.assert_called_once_with("9.0.0")
        self.notify.assert_not_called()
        self.assertEqual(self.commands, [])
        self.assertIs(updater.state, state)

    def test_confirmed_install_stages_helper_and_blocks_input_until_quit(self):
        updater = self.ready_updater(show_progress=True)
        self.window.show()
        with patch.object(QtCore.QCoreApplication, "quit") as quit_app:
            updater.install()
            dialog = self.window.findChild(QtWidgets.QProgressDialog)
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.windowModality(), QtCore.Qt.WindowModality.ApplicationModal)
            self.assertIsNone(dialog.findChild(QtWidgets.QPushButton))
            QtTest.QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
            self.assertTrue(dialog.isVisible())
            self.assertFalse(dialog.close())
            updater.install()
            self.wait_for_workers(updater)
            quit_app.assert_called_once_with()
            self.assertFalse(dialog.isVisible())
        self.confirm.assert_called_once_with("9.0.0")
        self.assertEqual(len(self.commands), 1)
        helper = Path(self.commands[0][-1])
        self.assertEqual(helper.name, "install.cmd")
        self.assertTrue(helper.is_file())
        self.assertEqual((helper.parent / "RapidPyMain/RapidPyMain.exe").read_bytes(), b"new exe")
        self.assertEqual((self.root / "RapidPyMain.exe").read_bytes(), b"old exe")

    def test_install_failure_hides_progress(self):
        runner = Mock(side_effect=OSError("helper could not start"))
        updater = self.ready_updater(show_progress=True, runner=runner)
        self.window.show()
        updater.install()
        dialog = self.window.findChild(QtWidgets.QProgressDialog)
        self.assertTrue(dialog.isVisible())
        self.wait_for_workers(updater)
        self.assertEqual(updater.state.status, "error")
        self.assertFalse(dialog.isVisible())

    def test_gate_becomes_busy_during_confirmation(self):
        updater = self.ready_updater()
        self.check_gate.side_effect = [None, "A helper started"]
        updater.install()
        self.confirm.assert_called_once_with("9.0.0")
        self.notify.assert_called_once_with("A helper started")
        self.assertEqual(self.commands, [])
        self.assertEqual(updater.state.status, "ready")

    def test_onefile_and_check_only_clear_even_an_injected_root(self):
        frozen_sys = SimpleNamespace(
            frozen=True, executable=str(self.root / "RapidPyMain.exe"), platform=sys.platform,
        )
        with (
            patch.object(updates, "sys", frozen_sys),
            patch.object(install, "install_root", return_value=self.root),
        ):
            self.assertIsNone(self.updater().root)
            frozen_sys._MEIPASS = str(self.tmp / "_MEI123")
            self.assertIsNone(self.updater().root)
            for runtime in (self.root / "_internal", self.root / "custom_contents", self.root):
                with self.subTest(runtime=runtime):
                    frozen_sys._MEIPASS = str(runtime)
                    self.assertIsNone(self.updater(allow_install=False).root)
                    self.assertEqual(self.updater(with_root=False).root, self.root)

    def test_station_version_cannot_be_replaced_by_portable_updater(self):
        release = self.tmp / "versions" / "test-build"
        release.mkdir(parents=True)
        (release / "build_manifest.json").write_text("{}")
        frozen_sys = SimpleNamespace(frozen=True, executable=str(release / "RapidPyMain.exe"),
                                     _MEIPASS=str(release / "_internal"), platform="win32")
        with patch.object(updates, "sys", frozen_sys):
            self.assertIsNone(self.updater().root)

    def test_auto_download_defaults_off_and_preserves_existing_choice(self):
        self.assertFalse(self.settings.contains("updates/auto_download"))
        self.assertFalse(self.updater().auto_download)
        self.assertTrue(self.settings.contains("updates/auto_download"))
        self.settings.setValue("updates/auto_download", True)
        self.assertTrue(self.updater().auto_download)

    def test_tampered_archive_is_rejected(self):
        updater = self.updater(opener=self.signed_feed(tampered=True))
        self.download(updater)
        self.assertEqual((updater.state.status, updater.state.kind), ("error", "signature"))
        self.assertIsNone(updater.state.path)
        self.assertEqual(self.commands, [])

    def test_offline_check_reports_error_without_a_dialog(self):
        opener = Mock(side_effect=URLError("offline"))
        updater = self.updater(opener=opener, show_progress=True)
        updater.check(manual=True)
        self.wait_for_workers(updater)
        self.assertEqual((updater.state.status, updater.state.kind), ("error", "offline"))
        self.assertEqual(self.window.findChildren(QtWidgets.QDialog), [])
        self.notify.assert_not_called()
        self.assertEqual(self.commands, [])

    def test_source_checkout_checks_manually_and_links_to_release(self):
        updater = self.updater(with_root=False, opener=self.signed_feed())
        updater.start()
        self.assertFalse(updater._initial_timer.isActive())
        self.assertFalse(updater._timer.isActive())
        self.assertIsNone(updater.root)
        updater.check(manual=True)
        self.wait_for_workers(updater)
        self.assertEqual(updater.state.info.version, "9.0.0")
        self.assertEqual(button_view(updater.state, updater.version).action, "page")

    def check_only(self, version, *, opener=None):
        """As built today: no signing key, so the app can check but never install."""
        config = update_config("xyz_control", "RapidPy XYZ Control")
        self.assertEqual(config.pubkey, "")
        feed = json.dumps({"version": "4.2.0", "notes": "New notes",
                           "platforms": {platform_key(): {"url": ARCHIVE_URL, "signature": ""}}}).encode()

        def open_feed(request, *, timeout):
            self.assertEqual(request.full_url, config.feed_url)
            response = io.BytesIO(feed)
            response.headers = {"Content-Length": str(len(feed))}
            return response

        updater = InstrumentUpdater(config, version, self.window, settings=self.settings, runner=self.commands.append,
                                    busy_reason=self.check_gate, opener=opener or open_feed, show_progress=False)
        self.addCleanup(updater.shutdown)
        return updater

    def test_unsigned_build_reports_the_real_result(self):
        for version, status, text in (("4.2.0", "none", "Up to date (v4.2.0)"),
                                      ("4.1.1", "available", "Update available: v4.2.0\nCurrent version: v4.1.1")):
            with self.subTest(version=version):
                updater = self.check_only(version)
                updater.check(manual=True)
                self.wait_for_workers(updater)
                view = button_view(updater.state, version, updater.auto_download)
                self.assertEqual((updater.state.status, view.text), (status, text))
                self.assertEqual(view.badge, status == "available")

    def test_check_only_opens_the_release_page_and_never_downloads(self):
        self.settings.setValue("updates/auto_download", True)
        updater = self.check_only("4.1.1")
        button = updates.VersionButton(updater, self.window)
        updater.check(manual=True)
        self.wait_for_workers(updater)
        self.assertEqual(updater.state.status, "available")  # an old auto-download choice changes nothing
        self.assertEqual(button.popover.action.text(), "Open download page")
        self.assertTrue(button.popover.auto.isHidden())
        with patch.object(updates.QtGui.QDesktopServices, "openUrl") as open_url:
            button.popover.action.click()
        self.assertEqual(open_url.call_args[0][0].toString(), updater.config.download_page)
        self.assertEqual((updater._jobs, self.commands), ([], []))

    def test_notes_of_the_found_release_show_once_after_it_is_installed(self):
        first = self.check_only("4.1.1")
        first.start()
        first.check(manual=True)
        self.wait_for_workers(first)
        shown = []
        for _ in range(2):
            updater = self.check_only("4.2.0")
            updater.whatsNew.connect(lambda version, notes: shown.append((version, notes)))
            updater.start()
            QtTest.QTest.qWait(20)
        self.assertEqual(shown, [("4.2.0", "New notes")])

    def test_installed_copy_checks_by_itself_and_a_source_checkout_does_not(self):
        updater = self.check_only("4.1.1")
        updater.start()
        self.assertFalse(updater._timer.isActive() or updater._initial_timer.isActive())
        release = self.tmp / "versions" / "build"
        release.mkdir(parents=True)
        (release / "build_manifest.json").write_text("{}")
        with patch.object(updates, "sys", SimpleNamespace(
                frozen=True, executable=str(release / "RapidPyXYZ.exe"), platform="win32",
                _MEIPASS=str(release / "_internal"))):
            updater = self.check_only("4.1.1")
            updater.start()
            self.assertTrue(updater._timer.isActive() and updater._initial_timer.isActive())

    def test_module_has_its_own_version_and_feed(self):
        import xyz_control
        config = update_config("xyz_control", "RapidPy XYZ Control")
        self.assertEqual(config.feed_url, "https://github.com/Institute-for-Rock-Magnetism/rapidpy-xyz-control"
                                          "/releases/latest/download/latest.json")
        self.assertEqual(config.settings_app, "RapidPy-xyz_control")
        with patch.object(QtCore, "QSettings", return_value=self.settings):
            updater = add_update_button(self.window, config, busy_reason=self.check_gate,
                                        version=xyz_control.__version__)
        self.addCleanup(updater.shutdown)
        self.assertEqual(updater.version, xyz_control.__version__)
        self.assertIsNone(updater.root)  # check only

    def test_button_is_added_to_status_bar(self):
        with patch.object(QtCore, "QSettings", return_value=self.settings):
            updater = add_update_button(self.window, update_config("vrm_logger", "VRM"), busy_reason=self.check_gate)
        self.addCleanup(updater.shutdown)
        button = self.window.statusBar().findChild(QtWidgets.QToolButton, "CheckUpdatesButton")
        self.assertIsNotNone(button)
        self.assertIs(button.updater, updater)
        self.assertIsNone(updater.root)

    def test_rapid_busy_conditions(self):
        owner = DeviceOwnershipManager()
        window = SimpleNamespace(_ownership=owner)
        self.assertIsNone(rapid_busy_reason(window))
        lease = owner.acquire("any_device", "test")
        self.assertIn("devices", rapid_busy_reason(window))
        lease.release()
        expected = {
            "_has_active_automation": (lambda: True, "automation"),
            "_measurement": (SimpleNamespace(is_active=lambda: True), "measurement"),
            "_owned_dialog_leases": ({"dialog": object()}, "hardware dialog"),
            "_external_process_leases": ({1: (SimpleNamespace(poll=lambda: None), [], None)}, "helper tools"),
            "_data_viewer_proc": (SimpleNamespace(poll=lambda: None), "helper tools"),
            "_instrument_panel": (SimpleNamespace(baseline_status=lambda: {"state": "recording"}), "baseline"),
            "_sequence": (SimpleNamespace(has_unsaved_changes=lambda: True), "unsaved sequence"),
        }
        for name, (value, message) in expected.items():
            with self.subTest(name=name):
                self.assertIn(message, rapid_busy_reason(SimpleNamespace(**{name: value})))
        backups = SimpleNamespace(_active=object(), _pending=[])
        window._measurement = SimpleNamespace(_backups=backups)
        self.assertIn("backups", rapid_busy_reason(window))
        backups._active = None
        backups._pending.append(object())
        self.assertIn("backups", rapid_busy_reason(window))
        backups._pending.clear()
        child = SimpleNamespace(poll=Mock(return_value=None))
        track_external_process(window, child)
        self.assertIn("helper tools", rapid_busy_reason(window))
        child.poll.return_value = 0
        self.assertIsNone(rapid_busy_reason(window))

    def test_vrm_busy_conditions(self):
        window = SimpleNamespace(_worker=None)
        self.assertIsNone(vrm_busy_reason(window))
        window._worker = object()
        self.assertEqual(vrm_busy_reason(window), "VRM logging or baseline is running")
        window._worker = None
        window._archive_thread = SimpleNamespace(is_alive=Mock(return_value=True))
        self.assertEqual(vrm_busy_reason(window), "VRM archiving is running")
        window._archive_thread.is_alive.return_value = False
        self.assertIsNone(vrm_busy_reason(window))
