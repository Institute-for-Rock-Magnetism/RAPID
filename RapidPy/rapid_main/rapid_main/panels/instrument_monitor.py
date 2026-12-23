"""Instrument dock: XY stage and Z lift twins, SQUID readings and baseline controls."""

from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Callable
from uuid import uuid4

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.instrument_monitor import legacy_companion_motion
from rapid_main.panels.floating_pane import FloatingPane
from rapid_main.panels.stage_map import StageLegend, StageMap
from rapid_main.panels.twin_cutaway import TwinCutawayWidget
from rapid_main.panels.twin_page import InstrumentTwinPage, TwinCompactCard
from rapid_main.panels.twin_presenter import TwinPresenter, axis_view, format_value, highest_alarm
from rapid_main.twin.model import Axis, Mode, Severity
from rapid_main.twin.store import TwinReader


class TwinTile(QtWidgets.QAbstractButton):
    """A small live view in the dock. Clicking it opens or closes the large floating view."""

    def __init__(self, title: str, view: QtWidgets.QWidget, tip: str, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        self.setToolTip(tip)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.view = view
        self._title = title
        self._caption = "—"
        view.setParent(self)
        view.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(5, 22, 5, 22)
        layout.addWidget(view, 0, QtCore.Qt.AlignmentFlag.AlignCenter)

    def sizeHint(self) -> QtCore.QSize:
        return self.layout().sizeHint()

    def caption(self) -> str:
        return self._caption

    def set_caption(self, text: str) -> None:
        if text != self._caption:
            self._caption = text
            self.setAccessibleDescription(text)
            self.update()

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        frame = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        active = self.isChecked() or self.hasFocus()
        painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 190 if active else 40), 1.6 if active else 1))
        painter.setBrush(QtGui.QColor(255, 255, 255, 245 if self.underMouse() or self.isChecked() else 190))
        painter.drawRoundedRect(frame, 10, 10)
        font = painter.font()
        font.setPixelSize(11)
        font.setWeight(QtGui.QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#2b2326"))
        painter.drawText(QtCore.QRectF(9, 4, self.width() - 30, 17),
                         QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft, self._title)
        # Two opposed arrows: this view opens larger.
        x, y = self.width() - 18., 8.
        painter.setPen(QtGui.QPen(QtGui.QColor("#7A0219"), 1.4))
        for start, end, (dx, dy) in (((x + 5, y + 4), (x + 9, y), (-1, 1)), ((x + 4, y + 5), (x, y + 9), (1, -1))):
            painter.drawLine(QtCore.QPointF(*start), QtCore.QPointF(*end))
            painter.drawLine(QtCore.QPointF(*end), QtCore.QPointF(end[0] + 3.4 * dx, end[1]))
            painter.drawLine(QtCore.QPointF(*end), QtCore.QPointF(end[0], end[1] + 3.4 * dy))
        font.setWeight(QtGui.QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QtGui.QColor("#5F5154"))
        text = QtGui.QFontMetrics(font).elidedText(self._caption, QtCore.Qt.TextElideMode.ElideRight, self.width() - 10)
        painter.drawText(QtCore.QRectF(5, self.height() - 21, self.width() - 10, 17),
                         QtCore.Qt.AlignmentFlag.AlignCenter, text)


class InstrumentMonitorPanel(QtWidgets.QFrame):
    """Small always-visible twins. The XY and Z views open as separate panes over ``pane_host``."""

    def __init__(
        self,
        monitor,
        config,
        workflow,
        source_cup,
        parent=None,
        *,
        twin_reader: TwinReader | None = None,
        now: Callable[[], float] = time.monotonic,
        pane_host: QtWidgets.QWidget | None = None,
    ):
        super().__init__(parent)
        self._monitor, self._config, self._workflow = monitor, config, workflow
        self._source_cup = source_cup
        self._now = now
        self._last = None
        self._log = None
        self._last_log = None
        self._twin_page: InstrumentTwinPage | None = None
        self._presenter = TwinPresenter(twin_reader, now=now, parent=self)
        self.setObjectName("instrumentDock")
        self.setAccessibleName("Instrument")

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 8)
        outer.setSpacing(6)

        # Shared baseline & idle-SQUID controls.
        self.idle_watch = QtWidgets.QCheckBox("Watch idle SQUID")
        self.idle_watch.setAccessibleName("Watch idle SQUID")
        self.idle_watch.setMinimumHeight(28)
        self.idle_watch.setToolTip("Take occasional, exclusive SQUID readings while no instrument workflow owns the port.")
        self.idle_watch.toggled.connect(self._on_baseline_control_changed)

        self._record = QtWidgets.QPushButton("Record baseline")
        self._record.setAccessibleName("Record baseline")
        self._record.setMinimumHeight(28)
        self._record.setToolTip("Record incoming SQUID samples to a CSV without changing the measurement baseline.")
        self._record.clicked.connect(self._toggle_recording)

        self._values = QtWidgets.QLabel()
        self._values.setAccessibleName("SQUID X Y Z readings in DVM volts and magnetic moment in emu")
        self._values.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self._values.setWordWrap(True)
        self._values.setStyleSheet("font-size: 11px; background: transparent;")

        self._status = QtWidgets.QLabel()
        self._status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._status.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        self._status.setWordWrap(True)
        self._status.setStyleSheet("font-size: 11px;")

        heading = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("INSTRUMENT")
        title.setObjectName("sectionHdr")
        self._mode_badge = QtWidgets.QLabel("SIMULATED")
        self._mode_badge.setStyleSheet("background: #4C0010; color: #FDB515; border-radius: 5px; padding: 1px 6px;"
                                       " font-size: 9px; font-weight: 700;")
        self._mode_badge.hide()
        heading.addWidget(title, 1)
        heading.addWidget(self._mode_badge)
        outer.addLayout(heading)

        # The card under the large Z view; its thumbnail is the Z tile in the dock.
        self._twin_card = TwinCompactCard(self._presenter, own_thumbnail=False)
        self._twin_card.open_full_requested.connect(self.open_twin_page)
        self._twin_card.baseline_host.addWidget(self.idle_watch)
        self._twin_card.baseline_host.addWidget(self._record)
        self._twin_card.baseline_host.addStretch(1)
        self._twin_card.add_footer(self._status)

        self._other_stages: list[StageMap] = []
        self._stage_tile_map = StageMap(self._presenter, compact=True)
        self.xy_tile = TwinTile("XY stage", self._stage_tile_map, "Open or close the XY stage view")
        self.z_tile = TwinTile("Z lift", self._twin_card.thumbnail, "Open or close the Z lift view")
        self.xy_tile.clicked.connect(lambda on: self.show_pane("xy", on))
        self.z_tile.clicked.connect(lambda on: self.show_pane("z", on))
        tiles = QtWidgets.QHBoxLayout()
        tiles.setSpacing(6)
        tiles.addWidget(self.xy_tile)
        tiles.addWidget(self.z_tile)
        outer.addLayout(tiles)

        self._alarm = QtWidgets.QPushButton()
        self._alarm.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._alarm.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        self._alarm.clicked.connect(self.open_twin_page)
        self._alarm.hide()
        outer.addWidget(self._alarm)
        self._alarm_text = ""
        outer.addWidget(self._values)
        self._settings_pending = QtWidgets.QLabel("Settings pending restart")
        self._settings_pending.hide()
        outer.addWidget(self._settings_pending)

        host = pane_host if pane_host is not None else self
        self._stage_map = StageMap(self._presenter)
        self.panes = {
            "xy": FloatingPane(host, "XY stage", self._build_xy_view(), minimum=(340, 360)),
            "z": FloatingPane(host, "Z lift", self._build_z_view(), minimum=(330, 440)),
            "twin": FloatingPane(host, "Digital twin", self._build_twin_view(), minimum=(260, 380)),
        }
        for key, tile in (("xy", self.xy_tile), ("z", self.z_tile)):
            self.panes[key].visibility_changed.connect(tile.setChecked)
        for pane in self.panes.values():
            self._presenter.register_surface(pane)

        self._presenter.tick_updated.connect(self._sync_dock)
        self._presenter.unavailable_changed.connect(lambda *_: self._sync_dock(self._presenter.view))
        self._presenter.baseline_refresh_requested.connect(self._refresh_monitor_and_baseline)
        self._presenter.register_surface(self)
        self.refresh()
        self._sync_dock(self._presenter.view)

    # Floating views ------------------------------------------------------------
    def _build_xy_view(self) -> QtWidgets.QWidget:
        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        layout.addWidget(self._stage_map, 1)
        self._stage_readout = QtWidgets.QLabel("Stage position unknown")
        self._stage_readout.setAccessibleName("XY stage position")
        self._stage_readout.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self._stage_readout.setWordWrap(True)
        self._stage_readout.setStyleSheet("font-size: 13px; font-weight: 600; color: #2b2326;")
        layout.addWidget(self._stage_readout)
        layout.addWidget(StageLegend())
        return body

    def _build_z_view(self) -> QtWidgets.QWidget:
        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)
        self._cutaway = TwinCutawayWidget(self._presenter)
        layout.addWidget(self._cutaway, 1)
        layout.addWidget(self._twin_card)
        return body

    def _build_twin_view(self) -> QtWidgets.QWidget:
        """The lift above the tray, for watching a run."""
        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)
        self._twin_tray = StageMap(self._presenter)
        self._twin_tray.setMinimumSize(200, 150)
        layout.addWidget(TwinCutawayWidget(self._presenter), 3)
        layout.addWidget(self._twin_tray, 2)
        return body

    def show_pane(self, key: str, visible: bool = True) -> FloatingPane:
        """Open or close the floating ``"xy"``, ``"z"`` or ``"twin"`` view."""
        pane = self.panes[key]
        if visible:
            if not pane.placed:
                pane.place(self._default_rect(key))
            pane.show_pane()
            self._presenter.refresh(force=True)
        else:
            pane.close_pane()
        return pane

    def _default_rect(self, key: str) -> QtCore.QRect:
        """Z stands at the right edge, XY beside it, so both can stay open together."""
        area = self.panes[key].parentWidget().rect()
        if key == "twin":  # the lower right corner, clear of the readings and the direction plots
            width, height = 330, min(area.height() - 24, 560)
            return QtCore.QRect(area.width() - width - 10, area.height() - height - 40, width, height)
        z_width = min(430, max(350, round(area.width() * .32)))
        if key == "z":
            height = min(area.height() - 24, 760)
            return QtCore.QRect(area.width() - z_width - 10, 12, z_width, height)
        side = min(560, max(330, area.width() - z_width - 280))
        return QtCore.QRect(max(8, area.width() - z_width - side - 12), 12, side, min(area.height() - 24, side + 60))

    def save_panes(self) -> dict:
        return {key: {"open": not pane.isHidden(), "rect": list(pane.geometry().getRect())}
                for key, pane in self.panes.items() if pane.placed}

    def restore_panes(self, state) -> None:
        if not isinstance(state, dict):
            return
        for key, pane in self.panes.items():
            saved = state.get(key)
            rect = saved.get("rect") if isinstance(saved, dict) else None
            if not isinstance(rect, list) or len(rect) != 4 or any(type(value) is not int for value in rect):
                continue
            pane.place(QtCore.QRect(*rect))
            if saved.get("open") is True:
                pane.show()

    def reset_panes(self) -> None:
        """Close both panes; each opens in its default place next time."""
        for pane in self.panes.values():
            pane.forget_place()

    def follow_stage(self, stage) -> None:
        """Keep a stage map on another page up to date with the live stage and the active cup."""
        stage.attach_presenter(self._presenter)
        self._other_stages.append(stage)

    def set_queue_cups(self, cups: dict[int, tuple[str, str]]) -> None:
        """Show the queue's specimens on every stage map."""
        for stage in (self._stage_tile_map, self._stage_map, self._twin_tray):
            stage.set_cups(cups)

    def _sync_dock(self, view) -> None:
        observed, requested = self._stage_map.observed_cup(), self._stage_map.requested_cup()
        place = f"Cup {observed}" if observed is not None else "Cup —"
        if requested is not None and requested != observed:
            place += f" → {requested}"
        self.xy_tile.set_caption(place)
        lift = axis_view(view, Axis.LIFT)
        height = None if lift is None else lift.position
        if view is not None and view.specimen_z_cm is not None:
            height = view.specimen_z_cm
        unavailable = self._presenter.unavailable
        self.z_tile.set_caption("Unavailable" if unavailable else format_value(height, ".2f", "cm"))
        self._mode_badge.setVisible(view is not None and view.snapshot.mode is Mode.SIMULATED)
        counts = []
        for name, axis in (("X", Axis.X), ("Y", Axis.Y)):
            reading = axis_view(view, axis)
            if reading is not None and reading.last_readback_raw is not None:
                counts.append(f"{name} {reading.last_readback_raw:,.0f}")
        self._stage_readout.setText((f"{place}   ·   " + "   ".join(counts) + " counts") if counts
                                    else (place if observed is not None else "Stage position unknown"))
        alarm = None if unavailable else highest_alarm(view)
        urgent = alarm is not None and alarm.severity in (Severity.WARNING, Severity.FAULT)
        text = f"{'Fault' if alarm.severity is Severity.FAULT else 'Warning'}: {alarm.message}" if urgent else ""
        if text != self._alarm_text:
            self._alarm_text = text
            fault = urgent and alarm.severity is Severity.FAULT
            self._alarm.setStyleSheet(
                "QPushButton { text-align: left; padding: 3px 8px; border-radius: 7px; font-size: 11px; font-weight: 600;"
                + (" background: #FEE2E2; color: #7F1D1D; border: 1px solid #DC2626; }" if fault
                   else " background: #FFF3D1; color: #5B3A00; border: 1px solid #C98A00; }"))
            self._alarm.setToolTip(f"{text}\nClick to open the full instrument twin.")
            self._alarm.setAccessibleName(text or "No alarms")
            self._fit_alarm()
            self._alarm.setVisible(bool(text))

    def _fit_alarm(self) -> None:
        room = max(40, self.width() - 36)
        self._alarm.setText(self._alarm.fontMetrics().elidedText(
            self._alarm_text, QtCore.Qt.TextElideMode.ElideRight, room).replace("&", "&&"))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_alarm()

    @property
    def presenter(self) -> TwinPresenter:
        return self._presenter

    @property
    def twin_card(self) -> TwinCompactCard:
        return self._twin_card

    @property
    def twin_page(self) -> InstrumentTwinPage | None:
        return self._twin_page

    @property
    def source_cup_widget(self) -> StageMap:
        return self._stage_tile_map

    def open_twin_page(self) -> InstrumentTwinPage:
        """Open or raise the single nonmodal InstrumentTwinPage sharing this panel's presenter."""
        if self._twin_page is None:
            self._twin_page = InstrumentTwinPage(
                self._presenter,
                parent=self.window(),
                on_toggle_idle_watch=self.idle_watch.setChecked,
                on_toggle_baseline=self.set_baseline_recording,
                baseline_state_provider=self._baseline_page_state,
            )
            self._twin_page.destroyed.connect(self._on_twin_page_destroyed)
        self._twin_page.sync_baseline_controls()
        self._twin_page.show()
        self._twin_page.raise_()
        self._twin_page.activateWindow()
        return self._twin_page

    def close_twin_page(self) -> None:
        if self._twin_page is not None:
            self._twin_page.close()

    def _on_twin_page_destroyed(self, _obj=None) -> None:
        self._twin_page = None

    def _baseline_page_state(self) -> tuple[bool, dict, str]:
        return self.idle_watch.isChecked(), self.baseline_status(), self._status.text()

    def _on_baseline_control_changed(self, _checked: bool = False) -> None:
        if self._twin_page is not None:
            self._twin_page.sync_baseline_controls()

    def refresh(self):
        self._presenter.refresh(force=False)

    def set_settings_pending(self, pending: bool) -> None:
        self._settings_pending.setVisible(pending)

    def _refresh_monitor_and_baseline(self):
        cfg = self._config()
        phase, _ = self._workflow()
        reading, _ = self._monitor.snapshot()
        for stage in (self._stage_tile_map, self._stage_map, *self._other_stages):
            stage.show_state(self._source_cup(), phase, cfg.motor_station)
        stale = reading is not None and self._now() - reading[0] > 3
        state = (reading, stale)
        if state != self._last:
            self._last = state
            if reading:
                _, sample = reading
                self._values.setText(f"SQUID emu\n{self._format(sample.moment_emu)}")
                self._values.setToolTip(f"{sample.timestamp} · {sample.source}\nDVM V  {self._format(sample.volts)}\nInstrument-axis moment before holder and background correction.")
            else:
                self._values.setText("SQUID emu\nX —  Y —  Z —")
        if self._log is not None:
            if self._log.thread.is_alive():
                self._status.setText(self._log.error or f"Recording · {self._log.count} samples")
                if self._twin_page is not None:
                    self._twin_page.sync_baseline_controls()
                return
            log, self._log = self._log, None
            self._last_log = log
            self._record.setEnabled(True)
            self._record.setText("Record baseline")
            result = log.error or f"Saved {log.count} samples · {log.path.name}"
            self._status.setText(result)
            self._status.setToolTip(str(log.path))
            if self._twin_page is not None:
                self._twin_page.sync_baseline_controls()
            return
        if self._status.toolTip():
            if self._twin_page is not None:
                self._twin_page.sync_baseline_controls()
            return
        if self._monitor.idle_error and (not reading or stale):
            self._status.setText(self._monitor.idle_error)
        elif reading:
            sample = reading[1]
            self._status.setText(("Last reading · " if stale else "") +
                                 ("Simulated · " if sample.simulated else "") + sample.source)
        else:
            self._status.setText("Waiting for SQUID readings")
        if self._twin_page is not None:
            self._twin_page.sync_baseline_controls()

    @staticmethod
    def _format(values):
        return "  ".join(f"{axis}\u00a0{value:+.2e}" for axis, value in zip("XYZ", values)) if values else "X —  Y —  Z —"

    def _toggle_recording(self):
        self.set_baseline_recording(self._log is None)

    def baseline_status(self):
        log = self._log or self._last_log
        if log is None:
            return {"state": "idle", "samples": 0}
        if log.error:
            state = "error"
        elif log.thread.is_alive():
            state = "stopping" if log.stopping else "recording"
        else:
            state = "saved"
        return {"state": state, "samples": log.count}

    def companion_motion(self, positions):
        return legacy_companion_motion(self._config(), positions)

    def baseline_action(self):
        if self._log is None:
            return "start_baseline" if self._config().general.data_dir.strip() else None
        if self._log.thread.is_alive() and not self._log.stopping:
            return "stop_baseline"
        return None

    def set_baseline_recording(self, enabled):
        cfg = self._config().general
        if not enabled:
            if self.baseline_action() != "stop_baseline":
                return False
            self._log.stop()
            self._record.setEnabled(False)
            if self._twin_page is not None:
                self._twin_page.sync_baseline_controls()
            return True
        if self.baseline_action() != "start_baseline":
            if not cfg.data_dir.strip():
                self._status.setText("Set a data folder in Settings before recording.")
            if self._twin_page is not None:
                self._twin_page.sync_baseline_controls()
            return False
        directory = Path(cfg.data_dir) / "SQUID baseline"
        if cfg.nocomm:
            directory /= "SIMULATED"
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self._log = self._monitor.record(directory / f"baseline-{timestamp}-{uuid4().hex[:8]}.csv")
        if not cfg.nocomm:
            self.idle_watch.setChecked(True)
        self._status.setToolTip("")
        self._record.setText("Stop baseline")
        if self._twin_page is not None:
            self._twin_page.sync_baseline_controls()
        return True

    def stop_recording(self):
        if self._log is not None:
            self._log.stop()
            return self._log.thread.is_alive()
        return False
