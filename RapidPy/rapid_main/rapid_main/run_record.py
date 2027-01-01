"""The changer run as VB6 showed it: the command queue, and a timed log of what happened.

This only describes a run for the screen and the log file. The queue itself is driven by the main
window, and the hardware safety journal is separate.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore

WAITING, RUNNING, DONE, STOPPED, FAILED, SKIPPED = 'Waiting', 'Running', 'Done', 'Stopped', 'Error', 'Not run'

#: VB6's command names and what each one does.
MEANINGS = {
    'InitUp': 'Marks a file measured arrows up first. Nothing moves.',
    'Holder': 'Measure the empty holder at an empty cup.',
    'Meas': 'Pick up the sample, measure it and put it back.',
    'Goto': 'Move the changer to the load position.',
    'Flip': 'Move to the load position so the samples can be turned over.',
    'Fin': 'Finish the run: settle the motors and switch the vacuum off.',
}


@dataclass(frozen=True)
class Row:
    command: str
    hole: str = ''
    file: str = ''
    sample: str = ''
    steps: str = ''

    def describe(self) -> str:
        """One line for the log and the status bar."""
        if self.command == 'Meas':
            return f'Cup {self.hole}: {self.sample}' + (f' ({self.steps})' if self.steps else '')
        return {'Holder': 'Measuring the holder',
                'Goto': f'Moving to cup {self.hole}' if self.hole.isdigit() else 'Moving to the load position',
                'Flip': 'Moving to the load position to turn the samples over',
                'Fin': 'Finishing: settling the motors and vacuum'}.get(self.command, self.command)


def rows_for(commands, samples=()) -> tuple[Row, ...]:
    """The compiled commands in VB6's columns, ending with the Fin step RAPID always runs."""
    names = {item.file_id: Path(item.source_file).name for item in samples if item.source_file}
    rows = []
    for item in commands:
        kind = item.command_type
        hole = str(item.hole) if item.hole > 0 else {'Holder': 'Empty', 'Goto': 'Load', 'Flip': 'Load'}.get(kind, '')
        labels = item.measurement_labels
        steps = '' if not labels else labels[0] if len(labels) == 1 else f'{labels[0]} to {labels[-1]}, {len(labels)} steps'
        rows.append(Row(kind, hole, names.get(item.file_id) or Path(item.file_id).name, item.sample_name, steps))
    return (*rows, Row('Fin')) if rows else ()


class RunRecord(QtCore.QObject):
    changed = QtCore.Signal()
    logged = QtCore.Signal(str)

    def __init__(self, parent=None, *, folder=None) -> None:
        super().__init__(parent)
        self._folder = folder  # callable, so practice profiles keep their own logs
        self.rows: tuple[Row, ...] = ()
        self.states: list[str] = []
        self.current = -1
        self.active = self.finished = False
        self.lines: list[str] = []
        self.file: Path | None = None

    # The list ------------------------------------------------------------------
    def plan(self, rows) -> None:
        """Show what Start changer would run. A run in progress is never replaced."""
        rows = tuple(rows)
        if self.active or rows == self.rows and not self.finished:
            return
        self._set(rows)

    def begin(self, rows, *, operator: str = '', simulated: bool = False) -> None:
        self._set(tuple(rows))
        self.active = True
        measured = sum(row.command == 'Meas' for row in self.rows)
        self.log(f'Start changer{" (No-Comm simulation)" if simulated else ""}: '
                 f'{measured} sample{"" if measured == 1 else "s"}, {len(self.rows)} commands'
                 + (f', operator {operator}' if operator else ''))
        self.changed.emit()

    def _set(self, rows) -> None:
        self.rows, self.states = rows, [WAITING] * len(rows)
        self.current, self.active, self.finished = -1, False, False
        self.changed.emit()

    def start(self, index: int) -> None:
        """Command ``index`` is running, so those before it are done."""
        if not self.active or not 0 <= index < len(self.rows) or index == self.current:
            return
        for place in range(index):
            self.states[place] = DONE
        self.states[index] = RUNNING
        self.current = index
        if self.rows[index].command != 'InitUp':
            self.log(self.rows[index].describe())
        self.changed.emit()

    def finishing(self) -> None:
        """The closing step has begun. Earlier commands keep their state until the result is known."""
        if self.active and self.rows and self.states[-1] == WAITING:
            self.states[-1] = RUNNING
            self.log(self.rows[-1].describe())
            self.changed.emit()

    def finish(self, state: str | None, reason: str = '') -> None:
        if not self.active:
            return
        complete = state == 'complete'
        for place, now in enumerate(self.states):
            if complete:
                self.states[place] = DONE
            elif now == RUNNING:
                self.states[place] = FAILED if state == 'error' else STOPPED
            elif now == WAITING:
                self.states[place] = SKIPPED
        self.active, self.finished = False, True
        self.log('Measurements are done.' if complete else reason or 'Run stopped.')
        if complete:
            self.log(reason.removeprefix('Queue run complete.'))  # samples to measure again or check, if any
        self.changed.emit()

    @property
    def measured(self) -> int:
        return sum(row.command == 'Meas' and state == DONE for row, state in zip(self.rows, self.states))

    def summary(self) -> str:
        """Where the run is, in one line."""
        if not self.rows:
            return 'The command queue is empty.'
        if self.finished:
            return 'Measurements are done.' if set(self.states) == {DONE} else 'The run stopped before the end.'
        if not self.active:
            return f'{len(self.rows)} commands ready. Press Start changer to run them.'
        place = len(self.rows) - 1 if self.states[-1] == RUNNING else self.current
        if place < 0:
            return 'Homing the motors and centering the table'
        text = f'{place + 1} of {len(self.rows)}: {self.rows[place].describe()}'
        return text + (f'. Next: {self.rows[place + 1].describe()}' if place + 1 < len(self.rows) else '')

    # The log -------------------------------------------------------------------
    def log(self, text: str) -> None:
        now = datetime.now()
        for part in str(text).splitlines():
            if not part.strip():
                continue
            line = f'{now:%H:%M:%S}  {part.strip()}'
            self.lines = [*self.lines[-1999:], line]
            self._save(now, part.strip())
            self.logged.emit(line)

    def _save(self, now: datetime, text: str) -> None:
        if self._folder is None:
            return
        try:
            self.file = Path(self._folder()) / f'run_log_{now:%Y-%m-%d}.txt'
            self.file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.file, 'a', encoding='utf-8') as handle:
                handle.write(f'{now:%Y-%m-%d %H:%M:%S}  {text}\n')
        except OSError:
            pass  # the log on screen goes on, and a full disk must not stop a run
