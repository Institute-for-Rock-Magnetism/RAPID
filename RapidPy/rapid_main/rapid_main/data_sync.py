"""Keep the data folder's git repository in step with GitHub: commit, pull, push.

The schedule is kept in the repository's own git settings (``rapid.autosync`` and
``rapid.syncminutes``), so it belongs to the folder and this PC.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from PySide6 import QtCore

from rapidpy_common.paths import absolute_io_path

DEFAULT_MINUTES = 30
_NETWORK_SECONDS = 180
_LARGEST_FILE = 95 * 1024 * 1024  # GitHub refuses a push that holds a file over 100 MB
_LAUNCH = threading.Lock()


class DataSyncError(RuntimeError):
    """Why the data folder could not be synced, in words for the operator."""


@dataclass(frozen=True)
class SyncSettings:
    enabled: bool = False
    minutes: int = DEFAULT_MINUTES


def _git(folder, *args, timeout=None, accept=(0,)) -> subprocess.CompletedProcess:
    """Run git without ever waiting for a password or an editor."""
    program = shutil.which("git")
    if program is None:
        raise DataSyncError("Git isn't installed on this PC.")
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_EDITOR="true", LC_ALL="C")
    # Without core.longpaths, git on Windows skips files with paths over 260 characters and only warns.
    command = [program, "-c", "core.quotepath=off", "-c", "core.longpaths=true", "-C", str(folder), *args]
    kernel = ctypes.windll.kernel32 if sys.platform == "win32" and getattr(sys, "frozen", False) else None
    try:
        with _LAUNCH:
            # The packaged app's DLL folder would reach git too, and both ship an OpenSSL.
            if kernel is not None:
                kernel.SetDllDirectoryW(None)
            try:
                process = subprocess.Popen(
                    command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            finally:
                if kernel is not None:
                    kernel.SetDllDirectoryW(sys._MEIPASS)
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise DataSyncError("GitHub didn't answer in time.") from None
    except OSError as exc:
        raise DataSyncError(f"Git could not be started: {exc}") from exc
    if process.returncode not in accept:
        raise DataSyncError((err.strip() or out.strip() or f"git {args[0]} failed").splitlines()[-1])
    return subprocess.CompletedProcess(command, process.returncode, out.strip(), err.strip())


def is_repository(folder) -> bool:
    return folder is not None and (Path(folder) / ".git").exists()


def read_settings(folder) -> SyncSettings:
    if not is_repository(folder):
        return SyncSettings()
    enabled = _git(folder, "config", "--local", "--type=bool", "rapid.autosync", accept=(0, 1)).stdout == "true"
    minutes = _git(folder, "config", "--local", "rapid.syncminutes", accept=(0, 1)).stdout
    return SyncSettings(enabled, max(1, int(minutes)) if minutes.isdecimal() else DEFAULT_MINUTES)


def write_settings(folder, settings: SyncSettings) -> None:
    _check(folder)
    _git(folder, "config", "--local", "rapid.autosync", "true" if settings.enabled else "false")
    _git(folder, "config", "--local", "rapid.syncminutes", str(int(settings.minutes)))


def remote_address(folder) -> str:
    return _git(folder, "config", "--local", "remote.origin.url", accept=(0, 1)).stdout if is_repository(folder) else ""


def _check(folder) -> None:
    if not is_repository(folder):  # never sync a repository that merely contains the data folder
        raise DataSyncError("The data folder isn't a git repository.")


def _files(count: int) -> str:
    return f"{count} file{'' if count == 1 else 's'}"


def sync(folder) -> str:
    """Commit what is new, merge what GitHub has, and push. Nothing here is ever forced or rewritten."""
    folder = Path(folder)
    _check(folder)
    git_dir = Path(_git(folder, "rev-parse", "--absolute-git-dir").stdout)
    if any((git_dir / name).exists() for name in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD")):
        raise DataSyncError("The data repository has an unfinished merge. Finish it in GitHub Desktop.")
    branch = _git(folder, "symbolic-ref", "--short", "-q", "HEAD", accept=(0, 1)).stdout
    if not branch:
        raise DataSyncError("The data repository isn't on a branch.")

    listed = _git(folder, "ls-files", "-z", "--others", "--modified", "--exclude-standard").stdout
    large = [name for name in listed.split("\0")
             if name and (path := absolute_io_path(folder / name)).is_file() and path.stat().st_size > _LARGEST_FILE]
    _git(folder, "add", "--all", "--", ".", *(f":(exclude,literal,top){name}" for name in large))
    saved = [name for name in _git(folder, "diff", "--cached", "--name-only", "-z").stdout.split("\0") if name]
    if saved:
        _git(folder, "commit", "--quiet", "-m", f"RAPID data, {datetime.now():%Y-%m-%d %H:%M} ({_files(len(saved))})")
    left_out = f" {_files(len(large))} over 95 MB left out: {', '.join(large)}." if large else ""
    if not remote_address(folder):
        return f"Saved {_files(len(saved))} on this PC. No GitHub repository is set.{left_out}"

    kept = "Your data is saved on this PC. RAPID will try again."
    try:
        _git(folder, "fetch", "--quiet", "origin", timeout=_NETWORK_SECONDS)
    except DataSyncError as exc:
        raise DataSyncError(f"Couldn't reach GitHub: {exc} {kept}") from exc
    upstream = f"refs/remotes/origin/{branch}"
    received = 0
    if not _git(folder, "rev-parse", "--verify", "-q", upstream, accept=(0, 1)).returncode:
        if not _git(folder, "rev-parse", "--verify", "-q", "HEAD", accept=(0, 1)).returncode:
            changed = _git(folder, "diff", "--name-only", "-z", f"HEAD...{upstream}").stdout
            received = len([name for name in changed.split("\0") if name])
        try:
            # A merge touches only the files that changed on GitHub. A rebase would lift ours out and back.
            _git(folder, "merge", "--quiet", "--no-edit", upstream)
        except DataSyncError as exc:
            if (git_dir / "MERGE_HEAD").exists():
                _git(folder, "merge", "--abort")
            raise DataSyncError("The same file changed here and on GitHub, so nothing was sent. "
                                f"Merge it in GitHub Desktop. ({exc})") from exc
        waiting = _git(folder, "rev-list", "--count", f"{upstream}..HEAD").stdout != "0"
    else:
        waiting = not _git(folder, "rev-parse", "--verify", "-q", "HEAD", accept=(0, 1)).returncode
    if waiting:
        try:
            _git(folder, "push", "--quiet", "--set-upstream", "origin", branch, timeout=_NETWORK_SECONDS)
        except DataSyncError as exc:
            raise DataSyncError(f"Couldn't send to GitHub: {exc} {kept}") from exc
    news = ", ".join(filter(None, (f"{_files(len(saved))} saved" if saved else "",
                                   f"{_files(received)} received" if received else "")))
    return f"Data synced with GitHub at {datetime.now():%H:%M}{': ' + news if news else ''}.{left_out}"


class DataSync(QtCore.QObject):
    """Syncs on the operator's schedule, in the background, and only while the instrument is idle."""

    finished = QtCore.Signal(bool, str)

    def __init__(self, folder, busy, parent=None, *, clock=time.monotonic) -> None:
        super().__init__(parent)
        self._folder, self._busy, self._clock = folder, busy, clock
        self._known = self._settings = None
        self._last = None
        self._thread: threading.Thread | None = None
        self.last_message = ""
        self.finished.connect(self._remember)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(60_000)
        self._timer.timeout.connect(self.tick)
        self._timer.start()

    @property
    def folder(self) -> Path | None:
        """The folder chosen in Settings. The default folder is never synced by itself."""
        chosen = str(self._folder() or "").strip()
        return Path(chosen).expanduser() if chosen else None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def settings(self) -> SyncSettings:
        if self._known != self.folder or self._settings is None:
            self._settings = read_settings(self.folder)
            self._known = self.folder if is_repository(self.folder) else None
        return self._settings

    def change(self, settings: SyncSettings) -> None:
        write_settings(self.folder, settings)
        self._settings, self._known = settings, self.folder

    def tick(self) -> None:
        """Called every minute. A sync that comes due during a run waits for the run to end."""
        if not is_repository(self.folder) or self.running:
            return
        try:
            settings = self.settings()
        except DataSyncError:
            return
        due = self._last is None or self._clock() - self._last >= settings.minutes * 60
        if settings.enabled and due and not self._busy():
            self.start()

    def start(self) -> bool:
        if self.running:
            return False
        self._last = self._clock()
        self._thread = threading.Thread(target=self._run, args=(self.folder,), name="data-sync", daemon=True)
        self._thread.start()
        return True

    def _run(self, folder) -> None:
        try:
            result = True, sync(folder)
        except (DataSyncError, OSError) as exc:
            result = False, str(exc)
        try:
            self.finished.emit(*result)
        except RuntimeError:
            pass  # the window closed first

    def _remember(self, _ok: bool, message: str) -> None:
        self.last_message = message
