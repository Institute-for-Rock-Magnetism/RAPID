"""Pack a project's detailed records after a queue run, in the background while RAPID is idle."""
from __future__ import annotations

from pathlib import Path
import threading

from PySide6 import QtCore

from rapidpy_common.io.record_archive import pack_records


class RecordPacking(QtCore.QObject):
    finished = QtCore.Signal(bool, str)

    def __init__(self, busy, unfinished_backups, parent=None) -> None:
        """``unfinished_backups`` gives the sample folders a waiting backup still has to read."""
        super().__init__(parent)
        self._busy, self._unfinished_backups = busy, unfinished_backups
        self._waiting: set[Path] = set()
        self._thread: threading.Thread | None = None
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.tick)

    @property
    def pending(self) -> bool:
        return bool(self._waiting) or (self._thread is not None and self._thread.is_alive())

    def add(self, records: Path) -> None:
        self._waiting.add(Path(records))
        self._timer.start()

    def tick(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if not self._waiting:
            self._timer.stop()
        elif not self._busy():
            records = self._waiting.pop()
            try:
                skip = self._unfinished_backups()
            except (OSError, ValueError) as exc:
                self.finished.emit(False, f"The detailed records in {records} weren't packed. {exc}")
                return
            self._thread = threading.Thread(target=self._run, args=(records, skip),
                                            name="record-packing", daemon=True)
            self._thread.start()

    def _run(self, records: Path, skip) -> None:
        try:
            archive, _ = pack_records(records, skip=skip)
            result = True, f"Detailed records packed in {archive}" if archive else ""
        except Exception as exc:  # the records stay in their folders
            result = False, f"The detailed records in {records} weren't packed, and stay in their folders. {exc}"
        try:
            self.finished.emit(*result)
        except RuntimeError:
            pass  # the window closed first
