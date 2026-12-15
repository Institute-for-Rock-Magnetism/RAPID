"""Run the RAPID regression suites with isolated settings and hardware blocked by default.

Each module keeps its tests in RapidPy/<module>/tests; integration tests stay in
RapidPy/rapid_main/tests. Without --suite every suite with a matching file runs,
each in its own process. Module suites run without rapid_main on the path, so a
module that starts to depend on RAPID Main again fails here.
"""
from pathlib import Path
import argparse
from fnmatch import fnmatchcase
import os
import re
import subprocess
import sys
import tempfile
import unittest
import hardware_guard
if sys.platform == 'win32':
    # A native crash in a test must print a traceback, never open a Windows
    # "python.exe - Application Error" dialog on the unattended station PC.
    import ctypes, faulthandler
    faulthandler.enable()
    ctypes.windll.kernel32.SetErrorMode(0x8003)  # FAILCRITICALERRORS | NOGPFAULTERRORBOX | NOOPENFILEERRORBOX
from traceback_watchdog import StackWatchdog

ROOT = Path(__file__).resolve().parents[1]
for module in ("rapid_main", "updown_control", "vrm_logger", "af_tuner", "af_clip_test", "adwin_comms",
               "webcam_viewer", "data_viewer", "xyz_control"):
    sys.path.insert(0, str(ROOT / "RapidPy" / module))
sys.path.insert(0, str(ROOT / "RapidPy"))
from rapidpy_common import gui_gc  # noqa: E402  (needs the RapidPy path above)


class DiagnosticResult(unittest.TextTestResult):
    """Retain failure details even if a later native teardown aborts Python."""

    def __init__(self, stream, descriptions, verbosity, *, guard, immediate):
        super().__init__(stream, descriptions, verbosity)
        self.guard = guard
        self.immediate = immediate

    def startTest(self, test):
        if self.guard is not None:
            self.guard.active_test = test.id()
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        if self.guard is not None:
            self.guard.active_test = None
        # Free this test's cyclic Qt garbage here, on the GUI thread, never in
        # a later test's worker thread (see rapidpy_common.gui_gc).
        gui_gc.collect_due()

    def addError(self, test, err):
        super().addError(test, err)
        if self.immediate:
            self._report_immediately('ERROR', test, self.errors[-1][1])

    def addFailure(self, test, err):
        super().addFailure(test, err)
        if self.immediate:
            self._report_immediately('FAIL', test, self.failures[-1][1])

    def _report_immediately(self, kind, test, detail):
        self.stream.write(f'\nImmediate {kind}: {test.id()}\n{detail}\n')
        self.stream.flush()


class RegressionLoader(unittest.TestLoader):
    def __init__(self, excluded_patterns: list[str]) -> None:
        super().__init__()
        self.excluded_patterns = excluded_patterns

    def _match_path(self, path, full_path, pattern):
        return super()._match_path(path, full_path, pattern) and not is_pytest_file(Path(full_path))

    def loadTestsFromModule(self, module, *args, **kwargs):
        source = getattr(module, "__file__", None)
        if source and any(fnmatchcase(Path(source).name, pattern) for pattern in self.excluded_patterns):
            return self.suiteClass()
        return super().loadTestsFromModule(module, *args, **kwargs)


def available_suites() -> list[str]:
    """RAPID Main first, then every module that ships tests."""
    names = sorted(path.parent.name for path in (ROOT / "RapidPy").glob("*/tests"))
    return sorted(names, key=lambda name: name != "rapid_main")


def suite_files(suite: str, args) -> tuple[list[Path], list[Path]]:
    """Return the matching (unittest, pytest) files of one suite."""
    runnable, pytest_only = [], []
    for path in sorted((ROOT / "RapidPy" / suite / "tests").glob("*.py")):
        if fnmatchcase(path.name, args.pattern) and not any(fnmatchcase(path.name, p) for p in args.exclude_pattern):
            (pytest_only if is_pytest_file(path) else runnable).append(path)
    return runnable, pytest_only


def is_pytest_file(path: Path) -> bool:
    """Some older module tests are pytest functions, which unittest cannot run."""
    return re.search(r"^(?:import pytest|from pytest|def test_)", path.read_text(encoding="utf-8"), re.MULTILINE) is not None


def run_all(args) -> int:
    """Run each matching suite in its own process and report every result."""
    results, pytest_only = {}, []
    for suite in available_suites():
        runnable, other = suite_files(suite, args)
        pytest_only += other
        if not runnable:
            continue
        print(f"\n=== {suite} ({len(runnable)} files)", file=sys.stderr, flush=True)
        results[suite] = subprocess.run([sys.executable, "-u", str(Path(__file__).resolve()),
                                         *sys.argv[1:], "--suite", suite]).returncode
    if not results:
        print(f"No tests matched {args.pattern!r} in any suite.", file=sys.stderr)
        return 2
    print("\n=== Summary", file=sys.stderr)
    for suite, code in results.items():
        print(f"  {'ok  ' if code == 0 else 'FAIL'} {suite}" + (f" (exit {code})" if code else ""), file=sys.stderr)
    for path in pytest_only:
        print(f"  not run (needs pytest): {path.relative_to(ROOT)}", file=sys.stderr)
    return 1 if any(results.values()) else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--suite', choices=('all', *available_suites()), default='all',
                        help='Test suite to run (default: all, one process per suite)')
    parser.add_argument('--pattern', default='test*.py', help='Unittest discovery filename pattern')
    parser.add_argument('--exclude-pattern', action='append', default=[],
                        help='Exclude test files matching this filename pattern (repeatable)')
    parser.add_argument('--verbose', action='store_true', help='Print each test name for diagnosing stalled runs')
    parser.add_argument('--stall-trace', action='store_true', help='Dump thread stacks after a minute without suite completion')
    parser.add_argument('--allow-hardware', action='store_true', help='Permit real hardware access during tests')
    args = parser.parse_args()
    if args.suite == 'all':
        return run_all(args)
    watchdog = StackWatchdog() if args.stall_trace else None
    if watchdog is not None:
        watchdog.start()
    try:
        return run_suite(args)
    finally:
        if args.stall_trace:
            print('Test teardown: cancelling traceback watchdog', flush=True)
            watchdog.stop()
            print('Test teardown: traceback watchdog stopped', flush=True)


def run_suite(args) -> int:
    if args.suite != "rapid_main":
        main_path = str(ROOT / "RapidPy" / "rapid_main")
        sys.path[:] = [entry for entry in sys.path if entry != main_path]
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if args.allow_hardware:
        print("\n*** WARNING: HARDWARE GUARD DISABLED. TESTS CAN OPERATE REAL DEVICES. ***\n",
              file=sys.stderr, flush=True)
        guard = None
    else:
        guard = hardware_guard.install()
    from PySide6 import QtCore
    # Like the installed apps, never let a worker thread run the collector.
    gui_gc.disable_automatic_collection()
    with tempfile.TemporaryDirectory(prefix="rapidpy-tests-") as directory:
        os.environ["RAPID_CONFIG"] = str(Path(directory) / "config.json")
        os.environ["RAPID_SAFETY_STATE"] = str(Path(directory) / "hardware_safety.json")
        os.environ["RAPID_AF_HISTORY_DIR"] = str(Path(directory) / "af_history")
        os.environ["RAPID_STATION_DATA_DIR"] = str(Path(directory) / "station_data")
        QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
        QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, directory)
        original_settings = QtCore.QSettings
        class IsolatedSettings(original_settings):
            def __init__(self, *args, **kwargs):
                if len(args) == 2 and all(isinstance(arg, str) for arg in args):
                    super().__init__(original_settings.IniFormat, original_settings.UserScope, *args, **kwargs)
                else:
                    super().__init__(*args, **kwargs)
        QtCore.QSettings = IsolatedSettings
        test_root = ROOT / "RapidPy" / args.suite / "tests"
        status = 2
        try:
            suite = RegressionLoader(args.exclude_pattern).discover(str(test_root), pattern=args.pattern)
            if suite.countTestCases():
                result = unittest.TextTestRunner(
                    verbosity=2 if args.verbose else 1,
                    resultclass=lambda *params: DiagnosticResult(*params, guard=guard, immediate=args.stall_trace),
                ).run(suite)
                status = 0 if result.wasSuccessful() else 1
            else:
                print(f"No tests matched {args.pattern!r} in the {args.suite} suite.", file=sys.stderr)
        finally:
            try:
                shutdown_qt(QtCore, args.stall_trace)
            finally:
                if guard is not None and guard.attempts:
                    status = 1
                    print(f"\nFAIL: hardware guard blocked {len(guard.attempts)} attempt(s).", file=sys.stderr)
                    for attempt in guard.attempts:
                        print(f"  {attempt}", file=sys.stderr)
        return status


def shutdown_qt(QtCore, trace):
    # Dispose the offscreen Qt application before interpreter shutdown.
    application = QtCore.QCoreApplication.instance()
    if application is not None:
        if trace:
            print('Test teardown: flushing deferred Qt deletions', flush=True)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        application.processEvents()
        if trace:
            print('Test teardown: shutting down Qt application', flush=True)
        application.shutdown()
    if trace:
        print('Test teardown: returning to interpreter shutdown', flush=True)

if __name__ == "__main__":
    raise SystemExit(main())
