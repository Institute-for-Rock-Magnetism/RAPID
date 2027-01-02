"""Pack detailed records in the background: each sample as soon as it is finished, and leftovers at start."""
from __future__ import annotations

from pathlib import Path
import threading

from PySide6 import QtCore

from rapid_main.manual_run_recovery import reconcile_manual_run
from rapidpy_common.io.record_archive import pack_records, records_directory
from rapidpy_common.specimen_paths import MANUAL_DIRECTORY, RECORDS_DIRECTORY


def project_records(data_dir: str | Path) -> list[Path]:
    """The detailed records of the projects in the data folder, at most two folders down."""
    root = Path(data_dir)
    found = [path for pattern in ('', '*/', '*/*/') for path in root.glob(pattern + RECORDS_DIRECTORY)]
    return sorted(path for path in (*found, *(path / MANUAL_DIRECTORY for path in found)) if path.is_dir())


class RecordPacking(QtCore.QObject):
    finished = QtCore.Signal(bool, str)

    def __init__(self, busy, unfinished_backups, queue_active, parent=None) -> None:
        """``unfinished_backups`` gives the sample folders a waiting backup still has to read.

        While ``queue_active``, a sample measured Up keeps its folder for the Down measurement.
        """
        super().__init__(parent)
        self._busy, self._unfinished_backups, self._queue_active = busy, unfinished_backups, queue_active
        self._waiting: dict[Path, None] = {}
        self._held: set[Path] = set()  # sample folders that wait for their backup
        self._tidy: Path | None = None
        self._thread: threading.Thread | None = None
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.tick)

    @property
    def pending(self) -> bool:
        return bool(self._waiting) or self._tidy is not None or self._running()

    def _running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def add(self, folder: Path) -> None:
        """Pack a sample's folder. One in the older layout stays as it is."""
        records = records_directory(Path(folder).resolve())
        if records is not None:
            self._waiting[records] = None
            self._timer.start()

    def tidy(self, data_dir: str | Path) -> None:
        """Pack what an earlier session left in folders, for example because the PC lost power."""
        self._tidy = Path(data_dir)
        self._timer.start()

    def wait(self, seconds: float) -> None:
        """Let a packing that is under way finish. Stopping it is safe too."""
        if self._running():
            self._thread.join(seconds)

    def tick(self) -> None:
        if self._running() or self._busy():
            return
        if not (self._waiting or self._held or self._tidy):
            self._timer.stop()
            return
        try:
            skip = {Path(path).resolve() for path in self._unfinished_backups()}
        except (OSError, ValueError) as exc:
            self._waiting, self._held, self._tidy = {}, set(), None
            self.finished.emit(False, f"The detailed records weren't packed, and stay in their folders. {exc}")
            return
        for folder in self._held - skip:  # its backup is done
            self._waiting[records_directory(folder)] = None
        self._held = {folder for folder in skip if records_directory(folder) is not None}
        if self._waiting or self._tidy:
            waiting, tidy = list(self._waiting), self._tidy
            self._waiting, self._tidy = {}, None
            self._thread = threading.Thread(target=self._run, args=(waiting, tidy, skip, self._queue_active()),
                                            name="record-packing", daemon=True)
            self._thread.start()

    def _run(self, waiting: list[Path], tidy: Path | None, skip, queue_active: bool) -> None:
        if tidy is not None:
            waiting = list(dict.fromkeys((*waiting, *project_records(tidy))))
        for records in waiting:
            try:
                written, removed = pack_records(records, skip=skip, settle=reconcile_manual_run, queue_active=queue_active)
                names = ", ".join(path.name for path in written)
                result = True, f"Detailed records of {removed} sample{'' if removed == 1 else 's'} packed in {names}" if written else ""
            except Exception as exc:  # the records stay in their folders
                result = False, f"The detailed records in {records} weren't packed, and stay in their folders. {exc}"
            try:
                self.finished.emit(*result)
            except RuntimeError:
                return  # the window closed first
