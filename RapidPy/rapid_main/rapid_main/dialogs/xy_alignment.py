"""Align the empty glass tube over the tray, one cup at a time."""
from __future__ import annotations

import csv
from dataclasses import replace
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.calibration_archive import new_run_folder, run_folders
from rapid_main.diagnostic_services import DCMotorNoCommBackend, UnavailableBackend, XY_JOG_MAX, check_xy_target
from rapid_main.dialogs.dc_motors import MotorCommandWorker
from rapid_main.panels.stage_map import StageMap, fit_stage
from rapid_main.tray_survey import format_cups, parse_cups, saved_floors
from rapidpy_common.hardware import HardwareError
from rapidpy_common.motor_config import build_motor_controller_config
from rapidpy_common.queue_station import QueueStationGeometry
from rapidpy_common.sample_tray import tray_logical_position

log = logging.getLogger(__name__)
buttons = QtWidgets.QMessageBox.StandardButton


def _survey_offsets(root):
    folders = run_folders(root, 'tray_survey')
    if not folders:
        return {}
    floors = saved_floors(folders[0], include_touches=False)
    return {cup: f'{floor.dx:+d}, {floor.dy:+d}' for cup, floor in floors.items()
            if floor.dx is not None and floor.dy is not None}


def _practice_geometry(station, controller):
    positions = station.xy_positions or {
        str(cup): [round(v * 1000) for v in tray_logical_position(cup)] for cup in range(1, 101)}
    return QueueStationGeometry('No-Comm', True, 1, controller.slot_max, station.hole_slot or 46,
                                controller.one_step, tuple((int(k), *v) for k, v in positions.items()),
                                tuple(station.xy_home or (0, 0)))


class XYAlignmentDialog(QtWidgets.QDialog):
    position_read = QtCore.Signal(object, object)
    tube_read = QtCore.Signal(object)
    shutdown_blocked = QtCore.Signal(str)

    def __init__(self, parent=None, *, backend, config, blocked='', busy=None, webcam=None, presenter=None):
        super().__init__(parent)
        self.setWindowTitle('XY Tray Alignment')
        self.resize(1440, 820)
        self._presenter = presenter
        self._backend, self._config, self._busy = backend, config, busy
        self._simulated = backend.simulated is True
        self._thread = self._worker = self._position = None
        self._confirmed = self._close_when_done = self._connected = False
        self._started = datetime.now(timezone.utc)
        self._root = self._station_root = Path(config.general.data_dir or Path.home() / 'RAPID_data').expanduser()
        if self._simulated:
            self._root /= 'SIMULATED'
        self._problem = blocked
        self._geometry = None
        self._saved, self._how = {}, {}
        try:
            self._controller = build_motor_controller_config(config)
            if isinstance(backend, UnavailableBackend):
                raise ValueError(backend.reason)
            if self._simulated:
                self._geometry = _practice_geometry(config.motor_station, self._controller)
                if isinstance(backend, DCMotorNoCommBackend):
                    backend.reload_xy_positions(self._geometry, self._controller, config.motor_station.lift_counts_per_cm)
            else:
                self._geometry = QueueStationGeometry.from_config(config, use_xy_table=True)
            self._saved = {cup: (x, y) for cup, x, y in self._geometry.xy_positions}
        except (TypeError, ValueError) as exc:
            self._problem = blocked or str(exc)
        self._positions = self._saved.copy()
        self._cups = sorted(self._positions)
        self._build(webcam)
        self.position_read.connect(self._show_position)
        self.tube_read.connect(self._show_tube)
        self._set_running(False)
        self.status.setText(self._problem or 'Select a cup. Double-click X or Y to change it.')

    def _build(self, webcam):
        layout = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        layout.addLayout(top)
        self.live = QtWidgets.QLabel('X  —      Y  —      No reading yet')
        top.addWidget(self.live, 1)
        if self._simulated:
            top.addWidget(QtWidgets.QLabel('No-Comm · Simulated tray'))

        def button(row, title, action):
            widget = QtWidgets.QPushButton(title)
            widget.setAutoDefault(False)
            if action is not None:
                widget.clicked.connect(action)
            else:
                widget.setEnabled(False)
            row.addWidget(widget)
            return widget

        button(top, 'Webcam', webcam)
        self.after_button = button(top, 'Stop After This Cup', self._stop_after)
        self.stop_button = button(top, 'Stop Now', self._stop)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        body = QtWidgets.QHBoxLayout()
        layout.addLayout(body, 1)
        offsets = _survey_offsets(self._station_root)  # practice uses the station's own cups
        headers = ['Cup', 'X', 'Y', 'ΔX', 'ΔY']
        if offsets:
            headers.append('Survey ΔX, ΔY')
        self.table = QtWidgets.QTableWidget(len(self._cups), len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        if offsets:
            self.table.horizontalHeader().setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        # The station's own XY stage map: click a cup to select it, double-click to move there.
        self.map = StageMap(self._presenter, interactive=True)
        self.map.setAccessibleName('XY tray map. Click a cup to select it, double-click to move to it.')
        self.map.show_state(None, '', SimpleNamespace(
            use_xy_table=True, hole_slot=self._config.motor_station.hole_slot or 46,
            controller={'slot_max': len(self._cups)}))
        self.map.cup_clicked.connect(self._pick)
        self.map.cup_activated.connect(self._pick_and_move)
        body.addWidget(self.map, 1)
        body.addWidget(self.table, 1)
        for row, cup in enumerate(self._cups):
            title = f'{cup} (hole)' if self._geometry.is_empty(cup) else str(cup)
            for col in range(len(headers)):
                item = QtWidgets.QTableWidgetItem(title if col == 0 else offsets.get(cup, '') if col == 5 else '')
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                if col not in (1, 2):
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, col, item)
            self._paint_row(row)
        self.table.currentCellChanged.connect(lambda row, *_: self.map.set_selected(
            self._cups[row] if 0 <= row < len(self._cups) else None))
        if self._cups:
            self.table.setCurrentCell(0, 1)
        self.table.cellChanged.connect(self._typed)

        self.controls = QtWidgets.QWidget()
        # On a short screen the controls scroll; they never squeeze or cut off.
        self.controls_scroll = controls_scroll = QtWidgets.QScrollArea()
        controls_scroll.setWidgetResizable(True)
        controls_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        controls_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        controls_scroll.setWidget(self.controls)
        body.addWidget(controls_scroll)
        side = QtWidgets.QVBoxLayout(self.controls)
        side.setContentsMargins(0, 0, 0, 0)

        def line():
            row = QtWidgets.QHBoxLayout()
            side.addLayout(row)
            return row

        pair = line()
        self.move_button = button(pair, 'Move To Cup', self._move)
        self.set_button = button(pair, 'Set Cup', self._set_cup)
        pair = line()
        self.home_button = button(pair, 'Move Home', lambda: self._run('Move Home'))
        side.addSpacing(10)
        pair = line()
        self.counts = QtWidgets.QSpinBox()
        self.counts.setRange(1, XY_JOG_MAX)
        self.counts.setValue(25)  # about 0.3 mm for centring; VB6 started at 5000, two cups
        self.speed = QtWidgets.QSpinBox()
        cap = min(100_000_000, self._controller.changer_speed) if self._geometry else 1
        self.speed.setRange(min(100_000, cap), cap)
        self.speed.setValue(self.speed.maximum())
        for name, widget in (('Counts', self.counts), ('Speed', self.speed)):
            pair.addWidget(QtWidgets.QLabel(name))
            pair.addWidget(widget)
        # VB6's X buttons follow tray direction, opposite to the motor counter.
        pair = line()
        for title, dx, dy in (('−X', 1, 0), ('+X', -1, 0), ('−Y', 0, -1), ('+Y', 0, 1)):
            button(pair, title, lambda checked=False, x=dx, y=dy: self._jog(x, y))
        side.addWidget(QtWidgets.QLabel('+X decreases X counts. +Y increases Y counts.'))
        tube = QtWidgets.QGroupBox('Tube')
        side.addWidget(tube)
        column = QtWidgets.QVBoxLayout(tube)
        row = QtWidgets.QHBoxLayout()
        column.addLayout(row)
        row.addWidget(QtWidgets.QLabel('View height'))
        self.view_height = QtWidgets.QDoubleSpinBox()
        self.view_height.setDecimals(1)
        self.view_height.setSuffix(' mm below the top')
        self._scale = self._backend._lift_counts_per_cm if self._geometry else 0
        self._limit = self._backend.view_depth_limit() if self._geometry else 0
        maximum = max(0, -10 * self._limit / self._scale) if self._scale else 0
        self.view_height.setRange(0, maximum)
        settings = QtCore.QSettings('RAPID', 'RapidPy-rapid_main')
        key = 'ui/xy_alignment_view_mm'
        self.view_height.setValue(settings.value(key, max(0., maximum - 10), type=float))
        self.view_height.valueChanged.connect(lambda mm: settings.setValue(key, mm))
        row.addWidget(self.view_height, 1)
        row = QtWidgets.QHBoxLayout()
        column.addLayout(row)
        self.lower_button = button(row, 'Lower to view', lambda: self._run('Lower to view'))
        self.raise_button = button(row, 'Raise to top', lambda: self._run('Raise to top'))
        self.tube = QtWidgets.QLabel('Tube: no reading yet')
        column.addWidget(self.tube)
        self.lower_again = QtWidgets.QCheckBox('Lower again after Move Home and at each tested cup')
        self.lower_again.setToolTip('Jog and Move To Cup keep a lowered tube where it is. '
                                    'Move Home and Test All Cups raise it first.')
        self.lower_again.setChecked(True)
        column.addWidget(self.lower_again)
        if not maximum:
            self.tube.setText('Check the lift scale and pickup height.')
            for control in (self.view_height, self.lower_button, self.lower_again):
                control.setEnabled(False)
        side.addSpacing(12)
        self.row_shift = QtWidgets.QCheckBox('Apply the same change to the rest of this row')
        self.all_shift = QtWidgets.QCheckBox('Apply the same change to every cup')
        self.row_shift.setToolTip('Only the following cups in this row of ten will change.')
        self.row_shift.toggled.connect(lambda on: on and self.all_shift.setChecked(False))
        self.all_shift.toggled.connect(lambda on: on and self.row_shift.setChecked(False))
        side.addWidget(self.row_shift)
        side.addWidget(self.all_shift)
        side.addStretch()
        pair = line()
        pair.addWidget(QtWidgets.QLabel('Cups'))
        self.cups_edit = QtWidgets.QLineEdit(format_cups(self._cups))
        self.cups_edit.setPlaceholderText('For example, 1-10, 45')
        pair.addWidget(self.cups_edit, 1)
        pair.addWidget(QtWidgets.QLabel('Dwell'))
        self.dwell = QtWidgets.QDoubleSpinBox()
        self.dwell.setRange(0, 600)
        self.dwell.setValue(5)
        self.dwell.setSuffix(' s')
        pair.addWidget(self.dwell)
        self.return_home = QtWidgets.QCheckBox('Move home between cups')
        side.addWidget(self.return_home)
        self.test_button = button(side, 'Test All Cups', self._test)
        side.addStretch()
        self.reason = QtWidgets.QLineEdit()
        self.reason.setPlaceholderText('Reason for changes (optional)')
        side.addWidget(self.reason)
        pair = line()
        self.revert_button = button(pair, 'Revert', self._revert)
        self.save_button = button(pair, 'Save', self._save)
        bar = self.controls_scroll.verticalScrollBar().sizeHint().width()
        self.controls_scroll.setMinimumWidth(self.controls.minimumSizeHint().width() + bar)
        self.controls.setMinimumHeight(self.controls.minimumSizeHint().height())
        self.controls_scroll.setMinimumHeight(0)
        header = self.table.horizontalHeader()
        self.table.setMinimumWidth(sum(header.sectionSizeHint(col) for col in range(self.table.columnCount()))
                                   + self.table.verticalScrollBar().sizeHint().width() + 4)

    def _paint_row(self, row):
        cup = self._cups[row]
        x, y = self._positions[cup]
        old_x, old_y = self._saved[cup]
        edited = cup in self._how
        with QtCore.QSignalBlocker(self.table):
            for col, value in enumerate((str(x), str(y), f'{x-old_x:+d}' if edited else '',
                                         f'{y-old_y:+d}' if edited else ''), 1):
                self.table.item(row, col).setText(value)
            for col in range(self.table.columnCount()):
                self.table.item(row, col).setBackground(QtGui.QColor('#ffe4ad') if edited else QtGui.QBrush())

    def _typed(self, row, col):
        if col not in (1, 2):
            return
        cup = self._cups[row]
        xy = list(self._positions[cup])
        try:
            xy[col-1] = int(self.table.item(row, col).text())
        except ValueError:
            self.status.setText('Enter a whole number of counts.')
            self._paint_row(row)
            return
        self._edit(cup, tuple(xy), 'typed')

    def _edit(self, cup, xy, how):
        old_x, old_y = self._positions[cup]
        dx, dy = xy[0] - old_x, xy[1] - old_y
        for row, other in enumerate(self._cups):
            if other == cup:
                method = how
            elif self.all_shift.isChecked():
                method = 'all shift'
            elif self.row_shift.isChecked() and cup < other <= ((cup - 1) // 10 + 1) * 10:
                method = 'row shift'
            else:
                continue
            x, y = self._positions[other]
            target = self._positions[other] = x + dx, y + dy
            if target == self._saved[other]:
                self._how.pop(other, None)
            elif dx or dy:
                self._how[other] = method
            log.info('XY cup %s %s: (%s, %s) -> %s', other, method, x, y, target)
            self._paint_row(row)
        self._refresh()

    def _refresh(self):
        self.save_button.setEnabled(bool(self._how))
        self.revert_button.setEnabled(bool(self._how))
        self._show_position(None, self._position)
        texts = {}
        for cup, (x, y) in self._positions.items():
            old_x, old_y = self._saved[cup]
            change = f' · changed {x - old_x:+d}, {y - old_y:+d}' if cup in self._how else ''
            texts[cup] = f'Cup {cup} · X {x} · Y {y}{change}'
        self.map.set_marked(self._how, texts)

    def _pick(self, cup):
        if cup in self._cups:
            self.table.setCurrentCell(self._cups.index(cup), 1)
            self.table.scrollToItem(self.table.item(self._cups.index(cup), 0))

    def _pick_and_move(self, cup):
        self._pick(cup)
        if cup in self._cups and self.move_button.isEnabled() and self.controls.isEnabled():
            self._move()

    def _tray_point(self, xy):
        """Where a readback sits on the tray drawing, from the cup positions being edited."""
        fit = fit_stage([SimpleNamespace(raw_xy=xy_, number=cup) for cup, xy_ in self._positions.items()])
        if fit is None or xy is None:
            return None
        return tuple(a * xy[0] + b * xy[1] + c for a, b, c in fit)

    @QtCore.Slot(object, object)
    def _show_position(self, cup, xy):
        self._position = xy
        self.map.set_reading(self._tray_point(xy))
        if xy is None:
            self.live.setText('X  —      Y  —      No reading yet')
            return
        if cup is not None:
            self.table.setCurrentCell(self._cups.index(cup), 1)
            self.status.setText(f'Cup {cup}.')
        try:
            match = self._current_geometry().slot_from_xy_counts(*xy)
            title = f'Hole {match}' if self._geometry.is_empty(match) else f'Cup {match}'
        except ValueError:
            title = 'between cups'
        self.live.setText(f'X  {xy[0]}      Y  {xy[1]}      {title}')

    @QtCore.Slot(object)
    def _show_tube(self, position):
        if position is None:
            self.tube.setText('Tube: no reading yet')
        elif position == 0:
            self.tube.setText('Tube: at top')
        elif self._scale:
            self.tube.setText(f'Tube: {-10 * position / self._scale:.1f} mm below top')
        else:
            self.tube.setText('Tube: check the lift scale.')

    def _current_geometry(self):
        return replace(self._geometry, xy_positions=tuple((cup, *xy) for cup, xy in self._positions.items()))

    def _revert(self):
        log.info('Revert XY edits for cups %s', sorted(self._how))
        self._positions = self._saved.copy()
        self._how.clear()
        for row in range(len(self._cups)):
            self._paint_row(row)
        self._refresh()
        self.status.setText('Unsaved changes dropped.')

    def _set_running(self, running, testing=False):
        self.table.setEnabled(not running and not self._problem)
        self.controls.setEnabled(not running and not self._problem)
        self.stop_button.setEnabled(running)
        self.after_button.setEnabled(running and testing)
        self._refresh()

    def _admitted(self):
        if self._thread is not None:
            return False
        problem = self._problem
        if self._busy and self._busy():
            problem = 'Wait for the active run to finish.'
        elif self._config.general.nocomm != self._simulated:
            problem = 'Check the operating mode and reopen XY Tray Alignment.'
        elif not self._simulated and not str(self._config.general.operator or '').strip():
            problem = 'Sign in before aligning the tray.'
        if problem:
            self.status.setText(problem)
        return not problem

    def _move(self):
        self._run('Move To Cup', [self._cups[self.table.currentRow()]])

    def _set_cup(self):
        self._run('Set Cup', set_cup=self._cups[self.table.currentRow()])

    def _jog(self, dx, dy):
        step = self.counts.value()
        self._run('Jog', jog=(dx * step, dy * step, self.speed.value()))

    def _test(self):
        try:
            cups = parse_cups(self.cups_edit.text(), self._positions)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self._run('Test All Cups', cups)

    def _run(self, label, cups=(), *, jog=None, set_cup=None):
        if not self._admitted():
            return
        testing = label == 'Test All Cups'
        dwell = self.dwell.value() if testing else 0
        between = self.return_home.isChecked() and testing
        backend = self._backend
        try:
            for cup in cups:
                check_xy_target(self._geometry, self._controller, *self._positions[cup])
        except HardwareError as exc:
            self.status.setText(f'Cup {cup}. {exc}')
            return
        needs_home = not getattr(backend, 'can_address_slots', True)
        if needs_home and (jog or set_cup is not None or label == 'Lower to view'):
            self._notify(label, 'The motors were reconnected, or X and Y are not homed yet. '
                         'Use Move Home or Move To Cup first.')
            return
        home = label == 'Move Home' or (bool(cups) and needs_home)
        if not self._simulated and (home or between or not self._confirmed):
            note = 'RAPID will home X and Y first.\n' if home else ''
            if between:
                note += 'RAPID will home X and Y between cups.\n'
            answer = QtWidgets.QMessageBox.question(self, label,
                note + 'Confirm that the glass tube is empty, the vacuum is off and nothing is in the way. '
                'Keep the emergency stop within reach.\n\nContinue?', buttons.Yes | buttons.No, buttons.No)
            if answer != buttons.Yes or not self._admitted():
                return
            self._confirmed = True

        self._after = Event()
        self._set_target = set_cup
        depth = max(self._limit, -round(self.view_height.value() * self._scale / 10))
        repeat = self.lower_again.isChecked() and depth < 0

        def check_stop():
            if worker._stop_event.is_set():
                raise InterruptedError('Stopped.')

        def raise_tube():
            check_stop()
            log.info('XY raise tube to top')
            self.tube_read.emit(None)
            backend.home_to_top()
            self.tube_read.emit(0)

        def lower_tube():
            check_stop()
            log.info('XY lower tube to %s counts', depth)
            self.tube_read.emit(None)
            self.tube_read.emit(backend.lower_tube_to_view(depth))

        def go_home():
            backend.read_xy_position()
            check_stop()
            log.info('XY move home')
            xy = backend.home_xy_to_center(empty_rod_confirmed=True)
            self.position_read.emit(None, xy)
            return xy

        def command():
            if label == 'Raise to top':
                raise_tube()
                return backend.read_xy_position()
            x, y, z = backend.read_alignment_position()
            self.tube_read.emit(z)
            if set_cup is not None:
                return x, y
            if label == 'Lower to view':
                self.position_read.emit(None, (x, y))
                lower_tube()
                return x, y

            def view_again(xy):
                if not (z and repeat):
                    return False
                try:
                    # Only saved cups count. An edit alone cannot make a safe landing.
                    slot = self._geometry.slot_from_xy_counts(*xy)
                except ValueError:
                    return False
                if self._geometry.is_empty(slot):
                    return False
                lower_tube()
                return True

            # Jog and Move To Cup keep a lowered tube where it is, above the tray bottom.
            # Homing runs X and Y into their limit switches, so it raises the tube first.
            stay = bool(z) and not home and not testing
            if z and not stay:
                raise_tube()
            if home:
                xy = go_home()
                if not cups:
                    view_again(xy)
            if jog:
                check_stop()
                dx, dy, speed = jog
                log.info('XY jog (%s, %s) at %s', dx, dy, speed)
                xy = backend.jog_xy(dx, dy, speed=speed, **({'tube_down': True} if stay else {}))
                self.position_read.emit(None, xy)
                if not stay:
                    view_again(xy)
            down = False
            for index, cup in enumerate(cups):
                if worker._stop_event.is_set() or (index and self._after.is_set()):
                    break
                if down:
                    raise_tube()
                if index and between:
                    go_home()
                    if self._after.is_set():
                        break
                check_stop()
                target = self._positions[cup]
                log.info('XY move to cup %s at %s', cup, target)
                if stay:
                    xy = backend.move_xy_to(*target, tube_down=True)
                elif target == self._saved[cup]:
                    backend.goto_hole(hole=cup)
                    xy = backend.read_xy_position()
                else:
                    xy = backend.move_xy_to(*target)
                log.info('XY cup %s stopped at %s', cup, xy)
                self.position_read.emit(cup, xy)
                down = False if stay else view_again(xy)
                if worker._stop_event.wait(dwell) or self._after.is_set():
                    break

        def run():
            finished = False
            observe = getattr(backend, 'set_lift_observer', None)
            try:
                if not backend.is_connected():
                    backend.connect_for_survey()
                self._connected = True
                if observe:
                    observe(self.tube_read.emit)
                result = command()
                finished = True
                return result
            finally:
                if observe:
                    observe(None)
                # Keep the reference for the next jog. Disconnecting loses it.
                if not finished or worker._stop_event.is_set():
                    if self._connected:
                        try:
                            self.tube_read.emit(backend.read_alignment_position()[2])
                        except Exception:
                            self.tube_read.emit(None)
                    backend.finish_tray_survey()
                    self._connected = False

        worker = MotorCommandWorker(backend, label, run)
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._succeeded)
        worker.failed.connect(self._failed)
        worker.settled.connect(worker.deleteLater)
        worker.settled.connect(thread.quit)
        thread.finished.connect(self._settled)
        self._worker, self._thread = worker, thread
        self._position = None
        self._set_running(True, testing)
        self.status.setText(f'{label}…')
        thread.start()

    def _stop_after(self):
        self._after.set()
        self.after_button.setEnabled(False)
        self.status.setText('Stopping after this cup.')

    def _stop(self):
        if self._worker is not None:
            log.info('XY stop now')
            self._worker.stop()
            self.status.setText('Stopping…')

    @QtCore.Slot(str, object)
    def _succeeded(self, label, result):
        if result is not None:
            self._position = result
        if self._set_target is not None:
            self._edit(self._set_target, result, 'set from readback')
            self.status.setText(f'Cup {self._set_target} set. Save to keep changes.')
        elif label == 'Raise to top':
            self.status.setText('The tube is at the top.')
        elif self._after.is_set():
            self.status.setText('Stopped after this cup.')
        else:
            self.status.setText('Done.')

    @QtCore.Slot(str, str)
    def _failed(self, label, message):
        self._position = None
        self._confirmed = False
        log.info('XY %s stopped: %s', label, message)
        if 'lift clearance' in message:
            message = 'The tube must be at the top. Use Raise to top.'
        elif 'between cups' in message:
            message = 'The tray is not over a cup. Select a cup and press Move To Cup first.'
        self._notify(label, f'{label} stopped. {message}')

    def _notify(self, title, text):
        """Show why nothing moved in the status line and in a box that can't be missed."""
        self.status.setText(text)
        if getattr(self, '_notice', None) is not None:
            self._notice.close()
        self._notice = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Warning, title, text,
                                             QtWidgets.QMessageBox.StandardButton.Ok, self)
        self._notice.open()  # not exec(): the motors' worker and timers keep running

    @QtCore.Slot()
    def _settled(self):
        self._thread.wait()
        self._thread.deleteLater()
        self._thread = self._worker = None
        self._set_running(False)
        if self._close_when_done:
            self._close_when_done = False
            self.close()

    def reject(self):
        self.close()

    def closeEvent(self, event):
        if self._thread is not None:
            self._close_when_done = True
            self._stop()
            event.ignore()
            return
        if self._how and QtWidgets.QMessageBox.question(self, 'XY Tray Alignment',
                'Discard the unsaved cup changes?', buttons.Yes | buttons.No, buttons.No) != buttons.Yes:
            event.ignore()
            self.shutdown_blocked.emit('There are unsaved cup changes.')
            return
        if self._connected:
            try:
                self._backend.finish_tray_survey()
                self._connected = False
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self, 'XY Tray Alignment', str(exc))
        event.accept()

    def _validate(self):
        for cup, xy in self._positions.items():
            try:
                check_xy_target(self._geometry, self._controller, *xy)
            except HardwareError as exc:
                raise ValueError(f'Cup {cup}. {exc}') from exc
        geometry = self._current_geometry()
        for index, (cup, x, y) in enumerate(geometry.xy_positions):
            try:
                geometry.slot_from_xy_counts(x, y)
            except ValueError as exc:
                raise ValueError(f'Cup {cup} is too close to another cup.') from exc
            # A stopped count between two targets must not match both cups.
            span = 2 * int(geometry.xy_cup_reach())
            for other, a, b in geometry.xy_positions[:index]:
                if abs(x-a) <= span and abs(y-b) <= span:
                    raise ValueError(f'Cups {other} and {cup} are too close.')
        return geometry

    def _changes(self):
        for cup in sorted(self._how):
            x, y = self._saved[cup]
            a, b = self._positions[cup]
            yield cup, x, y, a, b, a-x, b-y, self._how[cup]

    def _confirm_save(self, changes):
        lines = '\n'.join(f'Cup {cup}    ({x}, {y}) → ({a}, {b})    ({dx:+d}, {dy:+d})'
                          for cup, x, y, a, b, dx, dy, _ in changes)
        title = 'Save practice positions' if self._simulated else 'Save tray positions'
        question = f'Save changes to {len(changes)} cup{"s" if len(changes) != 1 else ""}?'
        if self._simulated:
            question += '\nPractice changes stay in the simulated tray.'
        if len(changes) <= 10:
            return QtWidgets.QMessageBox.question(self, title, question + '\n\n' + lines,
                                                   buttons.Yes | buttons.No, buttons.No) == buttons.Yes
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Question, title,
                                    question + '\nShow details to see every change.', buttons.Yes | buttons.No, self)
        box.setDetailedText(lines)
        box.setDefaultButton(buttons.No)
        return box.exec() == buttons.Yes

    def _save(self):
        if not self._how or not self._admitted():
            return
        changes = list(self._changes())
        if not self._confirm_save(changes) or not self._admitted():
            return
        try:
            geometry = self._validate()
            folder = self._write_session(changes)
        except (OSError, ValueError, TypeError) as exc:
            self.status.setText(f'Could not save. {exc}')
            return
        self._backend.reload_xy_positions(geometry)
        self._geometry = geometry
        self._saved = self._positions.copy()
        self._how.clear()
        self.reason.clear()
        self._started = datetime.now(timezone.utc)
        for row in range(len(self._cups)):
            self._paint_row(row)
        self._refresh()
        log.info('XY saved %s cups in %s', len(changes), folder)
        self.status.setText(f'Saved in {folder}')

    def _write_session(self, changes):
        folder = new_run_folder(self._root, 'xy_alignment', self._started)
        details = dict(operator=self._config.general.operator, started_at=self._started.isoformat(),
                       saved_at=datetime.now(timezone.utc).isoformat(), simulated=self._simulated,
                       cups_changed=sorted(self._how), reason=self.reason.text().strip())
        station = self._config.motor_station
        original = station.xy_positions
        try:
            for name, positions in (('before', self._saved), ('after', self._positions)):
                with (folder / f'positions_{name}.csv').open('w', newline='', encoding='utf-8') as stream:
                    writer = csv.writer(stream)
                    writer.writerow(['cup', 'x', 'y'])
                    writer.writerows((cup, *positions[cup]) for cup in self._cups)
            with (folder / 'changes.csv').open('w', newline='', encoding='utf-8') as stream:
                writer = csv.writer(stream)
                writer.writerow(['cup', 'old_x', 'old_y', 'new_x', 'new_y', 'dx', 'dy', 'how'])
                writer.writerows(changes)
            (folder / 'session.json').write_text(json.dumps(details, indent=2), encoding='utf-8')
            if not self._simulated:
                station.xy_positions = {str(cup): list(xy) for cup, xy in self._positions.items()}
                self._config.save()
        except Exception:
            station.xy_positions = original
            for name in ('session.json', 'positions_before.csv', 'positions_after.csv', 'changes.csv'):
                (folder / name).unlink(missing_ok=True)
            folder.rmdir()
            raise
        return folder
