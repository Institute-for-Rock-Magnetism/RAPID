"""Compact Instrument twin card and full nonmodal InstrumentTwinPage dialog.

Reads immutable TwinView snapshots exclusively through one shared TwinPresenter.
"""
from __future__ import annotations

import math
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.panels.twin_cutaway import (
    ChangerInsetWidget,
    FieldTraceWidget,
    PickupTraceWidget,
    TwinCutawayWidget,
    TwinPalette,
    resolve_twin_palette,
)
from rapid_main.panels.twin_presenter import (
    TwinPresenter,
    axis_view,
    calibration_caption,
    channel_age,
    field_view_for,
    format_age,
    format_provenance,
    format_value,
    highest_alarm,
)
from rapid_main.twin.model import (
    Alarm,
    Axis,
    Channel,
    FieldKind,
    FieldPhase,
    Mode,
    Provenance,
    Severity,
    TwinView,
    ValueKind,
)
from rapid_main.twin.physics import emu_to_ampere_m2


def _rgba_css(col: QtGui.QColor) -> str:
    return f"rgba({col.red()}, {col.green()}, {col.blue()}, {col.alpha()})"


def _hex_css(col: QtGui.QColor) -> str:
    return col.name()


def _set_text(label: QtWidgets.QLabel, text: str, *, accessible_description: str | None = None) -> bool:
    """Update label text (and optional accessible description) only when changed."""
    if label.text() == text:
        return False
    label.setText(text)
    if accessible_description is not None:
        label.setAccessibleDescription(accessible_description)
    return True


def _selectable_label(text: str = "", *, accessible_name: str = "", word_wrap: bool = True) -> QtWidgets.QLabel:
    lbl = QtWidgets.QLabel(text)
    lbl.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    lbl.setWordWrap(word_wrap)
    if accessible_name:
        lbl.setAccessibleName(accessible_name)
    return lbl


def _format_vec3(values: tuple[float, float, float] | None, fmt: str = "+.3e") -> str:
    if values is None:
        return "X —  Y —  Z —"
    parts = []
    for axis, val in zip("XYZ", values):
        parts.append(f"{axis} {format(val, fmt)}" if math.isfinite(val) else f"{axis} —")
    return "  ".join(parts)


def _workflow_headline(view: TwinView | None) -> str:
    if view is None:
        return "Idle · — · —"
    wf = view.snapshot.workflow
    if wf is None:
        return "Idle · — · —"
    phase = wf.phase.replace("_", " ").capitalize() if wf.phase else "Idle"
    sample = wf.sample_id or "—"
    if wf.label:
        step = wf.label
    elif wf.step_index is not None and wf.step_count is not None:
        step = f"Step {wf.step_index}/{wf.step_count}"
    else:
        step = "—"
    return f"{phase} · {sample} · {step}"


def _alarm_style_and_text(alarm: Alarm | None, pal: TwinPalette) -> tuple[str, str, str]:
    """Return (visible_text, accessible_description, stylesheet) for an alarm bar/badge."""
    if alarm is None:
        css = (
            f"background: {_rgba_css(pal.surface)}; color: {_hex_css(pal.muted)}; "
            f"border: 1px solid {_rgba_css(pal.outline)}; border-radius: 8px; "
            f"padding: 4px 9px; font-size: 12px; font-weight: 500;"
        )
        return "No alarms reported", "No alarms reported", css
    if alarm.severity is Severity.FAULT:
        prefix = "FAULT"
        css = (
            f"background: {_rgba_css(pal.fault_bg)}; color: {_hex_css(pal.fault_text)}; "
            f"border: 1.5px solid {_hex_css(pal.fault_border)}; border-radius: 8px; "
            f"padding: 4px 9px; font-size: 12px; font-weight: 700;"
        )
    elif alarm.severity is Severity.WARNING:
        prefix = "WARNING"
        css = (
            f"background: {_rgba_css(pal.warning_bg)}; color: {_hex_css(pal.warning_text)}; "
            f"border: 1.5px solid {_hex_css(pal.warning_border)}; border-radius: 8px; "
            f"padding: 4px 9px; font-size: 12px; font-weight: 700;"
        )
    else:
        prefix = "INFO"
        css = (
            f"background: {_rgba_css(pal.surface_strong)}; color: {_hex_css(pal.ink)}; "
            f"border: 1px solid {_rgba_css(pal.outline)}; border-radius: 8px; "
            f"padding: 4px 9px; font-size: 12px; font-weight: 600;"
        )
    text = f"{prefix} · {alarm.channel.name}: {alarm.message}"
    return text, f"{prefix.title()} on {alarm.channel.name}. {alarm.message}", css


class TwinCompactCard(QtWidgets.QFrame):
    """Compact Instrument twin summary card (>=104 px tall, reflows below 580 px)."""

    open_full_requested = QtCore.Signal()

    def __init__(
        self,
        presenter: TwinPresenter,
        *,
        parent: QtWidgets.QWidget | None = None,
        own_thumbnail: bool = True,
    ) -> None:
        super().__init__(parent)
        self._presenter = presenter
        self._own_thumbnail = own_thumbnail  # False: the host places the thumbnail elsewhere
        self._narrow_layout: bool | None = None
        self._last_semantic_key: tuple | None = None
        self._last_alarm_css: str = ""
        self._applying_palette = False
        self._last_palette_key: tuple | None = None
        self._explicit_palette: QtGui.QPalette | None = None
        self.setObjectName("twinCompactCard")
        self.setAccessibleName("Instrument twin summary")
        self.setMinimumHeight(104)
        self.setMinimumWidth(300)

        self._grid = QtWidgets.QGridLayout(self)
        self._grid.setContentsMargins(12, 12, 12, 12)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(8)

        # Left: 92x76 cutaway thumbnail.
        self.thumbnail = TwinCutawayWidget(presenter, compact=True, parent=self)

        # Center text summary (>=180 px wide).
        self._center_box = QtWidgets.QWidget(self)
        self._center_box.setMinimumWidth(180)
        center_lay = QtWidgets.QVBoxLayout(self._center_box)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_lay.setSpacing(3)

        top_row = QtWidgets.QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)
        self.headline_label = _selectable_label("Idle · — · —", accessible_name="Workflow phase, sample, and step")
        self.headline_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        self.sim_badge = QtWidgets.QLabel("SIMULATED")
        self.sim_badge.setAccessibleName("Simulation mode active")
        self.sim_badge.setVisible(False)
        top_row.addWidget(self.headline_label, 1)
        top_row.addWidget(self.sim_badge, 0, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        center_lay.addLayout(top_row)

        self.lift_label = _selectable_label("Lift —", accessible_name="Lift position in centimetres")
        self.lift_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        center_lay.addWidget(self.lift_label)

        self.meta_label = _selectable_label("NO DATA", accessible_name="Twin provenance and update age")
        self.meta_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        center_lay.addWidget(self.meta_label)

        self.squid_summary = _selectable_label(
            "Moment emu  X —  Y —  Z —",
            accessible_name="SQUID moment in emu",
        )
        self.squid_summary.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        center_lay.addWidget(self.squid_summary)

        # Right actions + alarm + baseline host.
        self._right_box = QtWidgets.QWidget(self)
        right_lay = QtWidgets.QVBoxLayout(self._right_box)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(6)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)
        self.open_button = QtWidgets.QPushButton("Open instrument twin")
        self.open_button.setAccessibleName("Open full instrument twin")
        self.open_button.setMinimumHeight(28)
        self.open_button.clicked.connect(self.open_full_requested.emit)
        btn_row.addWidget(self.open_button)
        right_lay.addLayout(btn_row)

        self.alarm_label = _selectable_label("No alarms reported", accessible_name="Highest priority alarm")
        self.alarm_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        right_lay.addWidget(self.alarm_label)

        # Slot for baseline controls & optional source-cup indicator supplied by panel.
        self.baseline_host = QtWidgets.QHBoxLayout()
        self.baseline_host.setContentsMargins(0, 0, 0, 0)
        self.baseline_host.setSpacing(6)
        right_lay.addLayout(self.baseline_host)

        self._apply_reflow(narrow=False)
        self._apply_palette_styles()

        self._presenter.tick_updated.connect(self._sync_view)
        self._presenter.unavailable_changed.connect(self._on_unavailable_changed)
        self._sync_view(self._presenter.view)

    def add_footer(self, widget: QtWidgets.QWidget) -> None:
        """Place a full-width status line under the baseline controls."""
        self._right_box.layout().addWidget(widget)

    def is_reflowed(self) -> bool:
        return bool(self._narrow_layout)

    def _apply_reflow(self, *, narrow: bool) -> None:
        if self._narrow_layout is narrow:
            return
        self._narrow_layout = narrow
        while self._grid.count():
            self._grid.takeAt(0)
        if narrow:
            if self._own_thumbnail:
                self._grid.addWidget(self.thumbnail, 0, 0, QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
            self._grid.addWidget(self._center_box, 0, 1)
            self._grid.addWidget(self._right_box, 1, 0, 1, 2)
            self._grid.setColumnStretch(0, 0)
            self._grid.setColumnStretch(1, 1)
            self._grid.setColumnStretch(2, 0)
        else:
            if self._own_thumbnail:
                self._grid.addWidget(self.thumbnail, 0, 0, QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
            self._grid.addWidget(self._center_box, 0, 1)
            self._grid.addWidget(self._right_box, 0, 2, QtCore.Qt.AlignmentFlag.AlignTop)
            self._grid.setColumnStretch(0, 0)
            self._grid.setColumnStretch(1, 1)
            self._grid.setColumnStretch(2, 1)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._apply_reflow(narrow=event.size().width() < 580)

    def setPalette(self, palette: QtGui.QPalette) -> None:  # type: ignore[override]
        self._explicit_palette = QtGui.QPalette(palette)
        super().setPalette(palette)
        self.thumbnail.setPalette(palette)
        self._apply_palette_styles()
        self._sync_view(self._presenter.view)
        self.thumbnail.update()

    def _effective_palette(self) -> TwinPalette:
        if self._explicit_palette is not None:
            return resolve_twin_palette(self._explicit_palette)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            return resolve_twin_palette(app.palette())
        return resolve_twin_palette(self.palette())

    def changeEvent(self, event: QtCore.QEvent) -> None:  # type: ignore[override]
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.Type.PaletteChange, QtCore.QEvent.Type.ApplicationPaletteChange) and not self._applying_palette:
            self._apply_palette_styles()
            self._sync_view(self._presenter.view)
            self.thumbnail.update()

    def _apply_palette_styles(self) -> None:
        pal = self._effective_palette()
        if pal.key == self._last_palette_key:
            return
        self._applying_palette = True
        self._last_palette_key = pal.key
        try:
            self.setStyleSheet(
                f"QFrame#twinCompactCard {{ "
                f"background: {_rgba_css(pal.surface)}; "
                f"border: 1px solid {_rgba_css(pal.outline)}; "
                f"border-radius: 12px; }}"
            )
            self.headline_label.setStyleSheet(f"color: {_hex_css(pal.ink)}; font-size: 13px; font-weight: 700;")
            self.lift_label.setStyleSheet(f"color: {_hex_css(pal.ink)}; font-size: 12px; font-weight: 600;")
            self.meta_label.setStyleSheet(f"color: {_hex_css(pal.muted)}; font-size: 11px;")
            self.squid_summary.setStyleSheet(f"color: {_hex_css(pal.muted)}; font-size: 11px;")
            self.sim_badge.setStyleSheet(
                f"background: {_hex_css(pal.sim_badge_bg)}; color: {_hex_css(pal.sim_badge_text)}; "
                f"border: 1px solid {_hex_css(pal.gold)}; border-radius: 6px; "
                f"padding: 2px 7px; font-size: 10px; font-weight: 700;"
            )
            self.open_button.setStyleSheet(
                f"QPushButton {{ background: {_hex_css(pal.maroon_dark if pal.dark else pal.maroon)}; "
                f"color: #FFFFFF; border: 1px solid {_hex_css(pal.maroon_dark)}; "
                f"border-radius: 8px; padding: 4px 12px; font-size: 12px; font-weight: 600; }}"
                f"QPushButton:hover {{ background: {_hex_css(pal.maroon_dark)}; }}"
            )
        finally:
            self._applying_palette = False

    def _on_unavailable_changed(self, unavailable: bool, reason: str) -> None:
        self._sync_view(self._presenter.view)
        if unavailable:
            self.meta_label.setText(f"Twin unavailable · {reason}" if reason else "Twin unavailable")

    def _set_alarm_style(self, css: str) -> None:
        if css != self._last_alarm_css:
            self._last_alarm_css = css
            self.alarm_label.setStyleSheet(css)

    def _sync_view(self, view: TwinView | None) -> None:
        pal = self._effective_palette()
        if self._presenter.unavailable:
            self.headline_label.setText("Twin unavailable")
            self.lift_label.setText("Lift —")
            self.lift_label.setAccessibleDescription("No data")
            self.meta_label.setText("Twin rendering disabled for this epoch; baseline controls remain active.")
            self.sim_badge.setVisible(False)
            self.alarm_label.setText("Twin unavailable")
            self._set_alarm_style(
                f"background: {_rgba_css(pal.fault_bg)}; color: {_hex_css(pal.fault_text)}; "
                f"border: 1.5px solid {_hex_css(pal.fault_border)}; border-radius: 8px; "
                f"padding: 4px 9px; font-size: 12px; font-weight: 700;"
            )
            return

        if view is None:
            self.headline_label.setText("Idle · — · —")
            self.lift_label.setText("Lift —")
            self.lift_label.setAccessibleDescription("No data")
            self.meta_label.setText("NO DATA")
            self.sim_badge.setVisible(False)
            text, desc, css = _alarm_style_and_text(None, pal)
            self.alarm_label.setText(text)
            self._set_alarm_style(css)
            return

        self.sim_badge.setVisible(view.snapshot.mode is Mode.SIMULATED)
        self.headline_label.setText(_workflow_headline(view))

        lift = axis_view(view, Axis.LIFT)
        if lift is None or lift.provenance is Provenance.NO_DATA:
            self.lift_label.setText("Lift —")
            self.lift_label.setAccessibleDescription("No data")
            self.meta_label.setText("NO DATA")
        else:
            pos_txt = format_value(view.specimen_z_cm if view.specimen_z_cm is not None else lift.position, ".2f", "cm")
            if lift.target is not None:
                tgt_txt = format_value(lift.target, ".2f", "cm")
                self.lift_label.setText(f"Lift {pos_txt} → {tgt_txt}")
            else:
                self.lift_label.setText(f"Lift {pos_txt}")
            self.lift_label.setAccessibleDescription(
                "No data" if pos_txt == "—" else f"Lift {pos_txt}"
            )
            self.meta_label.setText(
                format_provenance(lift.provenance, lift.kind, stale=lift.stale, age_s=lift.age_s)
            )

        sq = view.snapshot.squid
        if sq is not None and sq.moment_emu is not None:
            self.squid_summary.setText(f"SQUID emu  {_format_vec3(sq.moment_emu, '+.2e')}")
        else:
            self.squid_summary.setText("SQUID emu  X —  Y —  Z —")

        top_alarm = highest_alarm(view)
        text, desc, css = _alarm_style_and_text(top_alarm, pal)
        if self.alarm_label.text() != text:
            self.alarm_label.setText(text)
        self._set_alarm_style(css)
        semantic_key = (
            view.snapshot.workflow.phase if view.snapshot.workflow else "",
            top_alarm.code if top_alarm else None,
        )
        if semantic_key != self._last_semantic_key:
            self._last_semantic_key = semantic_key
            self.alarm_label.setAccessibleDescription(desc)


class _ReadoutCard(QtWidgets.QFrame):
    """Glass card for one subsystem readout group in InstrumentTwinPage."""

    def __init__(self, title: str, *, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("twinReadoutCard")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(11, 7, 11, 7)
        lay.setSpacing(3)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        self.title_label = QtWidgets.QLabel(title)
        self.badge_label = QtWidgets.QLabel("NO DATA")
        hdr.addWidget(self.title_label, 1)
        hdr.addWidget(self.badge_label, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        lay.addLayout(hdr)

        self.body_layout = QtWidgets.QVBoxLayout()
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(2)
        lay.addLayout(self.body_layout)

    def apply_palette(self, pal: TwinPalette) -> None:
        self.setStyleSheet(
            f"QFrame#twinReadoutCard {{ "
            f"background: {_rgba_css(pal.surface)}; "
            f"border: 1px solid {_rgba_css(pal.outline)}; "
            f"border-radius: 12px; }}"
        )
        self.title_label.setStyleSheet(f"color: {_hex_css(pal.maroon)}; font-size: 13px; font-weight: 700;")
        self.badge_label.setStyleSheet(
            f"color: {_hex_css(pal.muted)}; font-size: 10px; font-weight: 600;"
        )


class InstrumentTwinPage(QtWidgets.QDialog):
    """Full-size nonmodal Instrument twin dialog sharing one TwinPresenter."""

    def __init__(
        self,
        presenter: TwinPresenter,
        *,
        parent: QtWidgets.QWidget | None = None,
        on_toggle_idle_watch: Callable[[bool], None] | None = None,
        on_toggle_baseline: Callable[[bool], None] | None = None,
        baseline_state_provider: Callable[[], tuple[bool, dict, str]] | None = None,
    ) -> None:
        super().__init__(parent)
        self._presenter = presenter
        self._on_toggle_idle_watch = on_toggle_idle_watch
        self._on_toggle_baseline = on_toggle_baseline
        self._baseline_state_provider = baseline_state_provider
        self._stacked_narrow: bool | None = None
        self._last_semantic_key: tuple | None = None
        self._last_alarm_css: str = ""
        self._syncing_baseline = False
        self._applying_palette = False
        self._last_palette_key: tuple | None = None
        self._explicit_palette: QtGui.QPalette | None = None

        self.setModal(False)
        self.setObjectName("instrumentTwinPage")
        self.setWindowTitle("Instrument twin")
        self.setAccessibleName("Instrument twin full view")
        self.setMinimumSize(680, 480)
        self.resize(1080, 720)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # 1. Header bar
        self._header_frame = QtWidgets.QFrame(self)
        self._header_frame.setObjectName("twinHeader")
        hdr_lay = QtWidgets.QHBoxLayout(self._header_frame)
        hdr_lay.setContentsMargins(14, 10, 14, 10)
        hdr_lay.setSpacing(10)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        self.title_label = QtWidgets.QLabel("Instrument twin")
        self.subtitle_label = _selectable_label("Idle · — · —", accessible_name="Workflow phase, sample, step, and profile")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)
        hdr_lay.addLayout(title_col, 1)

        self.sim_badge = QtWidgets.QLabel("SIMULATED")
        self.sim_badge.setAccessibleName("Simulation mode active")
        self.sim_badge.setVisible(False)
        hdr_lay.addWidget(self.sim_badge)

        self.reduced_motion_check = QtWidgets.QCheckBox("Reduced motion")
        self.reduced_motion_check.setAccessibleName("Reduced motion")
        self.reduced_motion_check.setMinimumHeight(28)
        self.reduced_motion_check.setChecked(self._presenter.reduced_motion)
        self.reduced_motion_check.toggled.connect(self._presenter.set_reduced_motion)
        hdr_lay.addWidget(self.reduced_motion_check)

        self.close_button = QtWidgets.QPushButton("Close")
        self.close_button.setAccessibleName("Close instrument twin")
        self.close_button.setMinimumHeight(28)
        self.close_button.clicked.connect(self.close)
        hdr_lay.addWidget(self.close_button)
        root.addWidget(self._header_frame)

        # 2. Wrapped alarm bar directly below header.
        self.alarm_bar = _selectable_label("No alarms reported", accessible_name="Alarm summary")
        self.alarm_bar.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
        root.addWidget(self.alarm_bar)

        # 3. Main body host (60/40 horizontal splitter >=800 px, stacked scroll <800 px).
        self._body_host = QtWidgets.QWidget(self)
        self._body_layout = QtWidgets.QVBoxLayout(self._body_host)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(0)
        root.addWidget(self._body_host, 1)

        # Left visual card: Cutaway + Plan-view Changer Inset + selectable summary.
        self._visual_card = QtWidgets.QFrame(self)
        self._visual_card.setObjectName("twinVisualCard")
        vis_lay = QtWidgets.QVBoxLayout(self._visual_card)
        vis_lay.setContentsMargins(12, 12, 12, 12)
        vis_lay.setSpacing(8)

        vis_row = QtWidgets.QHBoxLayout()
        vis_row.setContentsMargins(0, 0, 0, 0)
        vis_row.setSpacing(10)
        self.cutaway = TwinCutawayWidget(presenter, compact=False, parent=self._visual_card)
        vis_row.addWidget(self.cutaway, 1)

        inset_col = QtWidgets.QVBoxLayout()
        inset_col.setContentsMargins(0, 0, 0, 0)
        inset_col.setSpacing(8)
        self.changer_inset = ChangerInsetWidget(presenter, parent=self._visual_card)
        inset_col.addWidget(self.changer_inset, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        inset_col.addStretch(1)
        vis_row.addLayout(inset_col, 0)
        vis_lay.addLayout(vis_row, 1)

        self.cutaway_summary = _selectable_label(
            "No specimen telemetry available.",
            accessible_name="Cutaway text summary",
            word_wrap=False,
        )
        self.cutaway_summary.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        vis_lay.addWidget(self.cutaway_summary)

        # Right readouts container (Motion, Fields, SQUID, Susceptibility, Vacuum).
        self._readouts_inner = QtWidgets.QWidget(self)
        readouts_lay = QtWidgets.QVBoxLayout(self._readouts_inner)
        readouts_lay.setContentsMargins(0, 0, 4, 0)
        readouts_lay.setSpacing(6)

        self.motion_card = _ReadoutCard("Motion", parent=self._readouts_inner)
        self.lift_readout = _selectable_label("Lift: —", accessible_name="Lift position in centimetres", word_wrap=False)
        self.turn_readout = _selectable_label("Turn: —", accessible_name="Turning angle in degrees", word_wrap=False)
        self.changer_readout = _selectable_label("Changer slot: —", accessible_name="Changer slot", word_wrap=False)
        for lbl in (self.lift_readout, self.turn_readout, self.changer_readout):
            lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        self.motion_card.body_layout.addWidget(self.lift_readout)
        self.motion_card.body_layout.addWidget(self.turn_readout)
        self.motion_card.body_layout.addWidget(self.changer_readout)
        readouts_lay.addWidget(self.motion_card)

        self.fields_card = _ReadoutCard("Fields", parent=self._readouts_inner)
        self.af_axial_readout = _selectable_label("AF Axial: —", accessible_name="AF axial field envelope")
        self.af_transverse_readout = _selectable_label("AF Transverse: —", accessible_name="AF transverse field envelope")
        self.irm_readout = _selectable_label("IRM: —", accessible_name="IRM pulse field")
        self.arm_readout = _selectable_label("ARM Bias: —", accessible_name="ARM bias field")
        self.fields_card.body_layout.addWidget(self.af_axial_readout)
        self.fields_card.body_layout.addWidget(self.af_transverse_readout)
        irm_arm_row = QtWidgets.QHBoxLayout()
        irm_arm_row.setContentsMargins(0, 0, 0, 0)
        irm_arm_row.setSpacing(10)
        irm_arm_row.addWidget(self.irm_readout, 1)
        irm_arm_row.addWidget(self.arm_readout, 1)
        self.fields_card.body_layout.addLayout(irm_arm_row)
        readouts_lay.addWidget(self.fields_card)

        self.squid_card = _ReadoutCard("SQUID", parent=self._readouts_inner)
        self.squid_moment_readout = _selectable_label("Moment (emu): X —  Y —  Z —", accessible_name="SQUID moment in emu")
        self.squid_si_readout = _selectable_label("Moment (A·m²): X —  Y —  Z —", accessible_name="SQUID moment in ampere square metres")
        self.squid_detail_readout = _selectable_label("Range: — · Angle: —", accessible_name="SQUID range and angle")
        self.squid_card.body_layout.addWidget(self.squid_moment_readout)
        self.squid_card.body_layout.addWidget(self.squid_si_readout)
        self.squid_card.body_layout.addWidget(self.squid_detail_readout)
        readouts_lay.addWidget(self.squid_card)

        self.susc_card = _ReadoutCard("Susceptibility", parent=self._readouts_inner)
        self.susc_readout = _selectable_label("Value: —", accessible_name="Susceptibility reading")
        self.susc_card.body_layout.addWidget(self.susc_readout)
        readouts_lay.addWidget(self.susc_card)

        self.vacuum_card = _ReadoutCard("Vacuum", parent=self._readouts_inner)
        vac_row = QtWidgets.QHBoxLayout()
        vac_row.setContentsMargins(0, 0, 0, 0)
        vac_row.setSpacing(10)
        self.vacuum_readout = _selectable_label("Output: —", accessible_name="Vacuum output status")
        self.vacuum_pressure_readout = _selectable_label("Pressure: —", accessible_name="Vacuum pressure in mTorr")
        vac_row.addWidget(self.vacuum_readout, 1)
        vac_row.addWidget(self.vacuum_pressure_readout, 1)
        self.vacuum_card.body_layout.addLayout(vac_row)
        readouts_lay.addWidget(self.vacuum_card)
        readouts_lay.addStretch(1)

        self._readout_cards = (
            self.motion_card,
            self.fields_card,
            self.squid_card,
            self.susc_card,
            self.vacuum_card,
        )

        self._readouts_scroll = QtWidgets.QScrollArea(self)
        self._readouts_scroll.setWidgetResizable(True)
        self._readouts_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._readouts_scroll.setWidget(self._readouts_inner)

        self._splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, self._body_host)
        self._splitter.setChildrenCollapsible(False)

        self._narrow_scroll = QtWidgets.QScrollArea(self._body_host)
        self._narrow_scroll.setWidgetResizable(True)
        self._narrow_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._narrow_container = QtWidgets.QWidget(self._narrow_scroll)
        self._narrow_vbox = QtWidgets.QVBoxLayout(self._narrow_container)
        self._narrow_vbox.setContentsMargins(0, 0, 0, 0)
        self._narrow_vbox.setSpacing(12)
        self._narrow_scroll.setWidget(self._narrow_container)

        # 4. Lower area: two 132 px traces + raw readbacks drawer + baseline controls.
        traces_row = QtWidgets.QHBoxLayout()
        traces_row.setContentsMargins(0, 0, 0, 0)
        traces_row.setSpacing(12)
        self.field_trace = FieldTraceWidget(presenter, parent=self)
        self.pickup_trace = PickupTraceWidget(presenter, parent=self)
        traces_row.addWidget(self.field_trace, 1)
        traces_row.addWidget(self.pickup_trace, 1)
        root.addLayout(traces_row)

        self.raw_drawer = _selectable_label("", accessible_name="Raw readbacks detail")
        self.raw_drawer.setObjectName("twinRawDrawer")
        self.raw_drawer.setVisible(False)
        root.addWidget(self.raw_drawer)

        footer = QtWidgets.QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(10)

        self.raw_toggle = QtWidgets.QPushButton("Show raw readbacks")
        self.raw_toggle.setCheckable(True)
        self.raw_toggle.setMinimumHeight(28)
        self.raw_toggle.setAccessibleName("Show raw readbacks")
        self.raw_toggle.toggled.connect(self._on_raw_toggled)
        footer.addWidget(self.raw_toggle)
        footer.addStretch(1)

        self.idle_watch_check = QtWidgets.QCheckBox("Watch idle SQUID")
        self.idle_watch_check.setMinimumHeight(28)
        self.idle_watch_check.setAccessibleName("Watch idle SQUID")
        self.idle_watch_check.toggled.connect(self._handle_idle_watch_toggled)
        footer.addWidget(self.idle_watch_check)

        self.baseline_button = QtWidgets.QPushButton("Record baseline")
        self.baseline_button.setMinimumHeight(28)
        self.baseline_button.setAccessibleName("Record baseline")
        self.baseline_button.clicked.connect(self._handle_baseline_clicked)
        footer.addWidget(self.baseline_button)

        self.baseline_status_label = _selectable_label("Baseline idle", accessible_name="Baseline recording status", word_wrap=False)
        footer.addWidget(self.baseline_status_label)
        root.addLayout(footer)

        # Explicit focus order: header controls -> alarm summary -> readouts/traces -> baseline actions.
        self._configure_focus_order()
        self._apply_responsive_layout(narrow=False)
        self._apply_palette_styles()

        self._presenter.register_surface(self)
        self._presenter.tick_updated.connect(self._sync_view)
        self._presenter.unavailable_changed.connect(self._on_unavailable_changed)
        self._presenter.reduced_motion_changed.connect(self._on_reduced_motion_changed)
        self._presenter.baseline_refresh_requested.connect(self.sync_baseline_controls)
        self._sync_view(self._presenter.view)
        self.sync_baseline_controls()

    def _configure_focus_order(self) -> None:
        self.setTabOrder(self.reduced_motion_check, self.close_button)
        self.setTabOrder(self.close_button, self.alarm_bar)
        self.setTabOrder(self.alarm_bar, self.raw_toggle)
        self.setTabOrder(self.raw_toggle, self.idle_watch_check)
        self.setTabOrder(self.idle_watch_check, self.baseline_button)

    def focus_order_widgets(self) -> tuple[QtWidgets.QWidget, ...]:
        """Return the logical keyboard focus chain for accessibility testing."""
        return (
            self.reduced_motion_check,
            self.close_button,
            self.alarm_bar,
            self.raw_toggle,
            self.idle_watch_check,
            self.baseline_button,
        )

    def is_stacked_narrow(self) -> bool:
        return bool(self._stacked_narrow)

    def _apply_responsive_layout(self, *, narrow: bool) -> None:
        if self._stacked_narrow is narrow:
            return
        self._stacked_narrow = narrow
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()

        if narrow:
            self._visual_card.setParent(self._narrow_container)
            self._readouts_inner.setParent(self._narrow_container)
            self._visual_card.setMinimumHeight(310)
            self._narrow_vbox.addWidget(self._visual_card)
            self._narrow_vbox.addWidget(self._readouts_inner)
            self._body_layout.addWidget(self._narrow_scroll)
            self._visual_card.show()
            self._readouts_inner.show()
            self._narrow_scroll.show()
        else:
            self._visual_card.setMinimumHeight(0)
            self._readouts_scroll.setWidget(self._readouts_inner)
            self._splitter.addWidget(self._visual_card)
            self._splitter.addWidget(self._readouts_scroll)
            self._splitter.setStretchFactor(0, 3)
            self._splitter.setStretchFactor(1, 2)
            total = max(600, self.width() - 32)
            self._splitter.setSizes([int(total * 0.60), int(total * 0.40)])
            self._body_layout.addWidget(self._splitter)
            self._visual_card.show()
            self._readouts_inner.show()
            self._readouts_scroll.show()
            self._splitter.show()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._apply_responsive_layout(narrow=self.width() < 800)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def setPalette(self, palette: QtGui.QPalette) -> None:  # type: ignore[override]
        self._explicit_palette = QtGui.QPalette(palette)
        super().setPalette(palette)
        for child in (self.cutaway, self.changer_inset, self.field_trace, self.pickup_trace):
            child.setPalette(palette)
            child.update()
        self._apply_palette_styles()
        self._sync_view(self._presenter.view)

    def _effective_palette(self) -> TwinPalette:
        if self._explicit_palette is not None:
            return resolve_twin_palette(self._explicit_palette)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            return resolve_twin_palette(app.palette())
        return resolve_twin_palette(self.palette())

    def changeEvent(self, event: QtCore.QEvent) -> None:  # type: ignore[override]
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.Type.PaletteChange, QtCore.QEvent.Type.ApplicationPaletteChange) and not self._applying_palette:
            for child in (self.cutaway, self.changer_inset, self.field_trace, self.pickup_trace):
                child.update()
            self._apply_palette_styles()
            self._sync_view(self._presenter.view)

    def _apply_palette_styles(self) -> None:
        pal = self._effective_palette()
        if pal.key == self._last_palette_key:
            return
        self._applying_palette = True
        self._last_palette_key = pal.key
        try:
            self.setStyleSheet(
                f"QDialog#instrumentTwinPage {{ "
                f"background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                f"stop:0 {_hex_css(pal.canvas_top)}, stop:1 {_hex_css(pal.canvas_bottom)}); "
                f"color: {_hex_css(pal.ink)}; }}"
                f"QFrame#twinHeader, QFrame#twinVisualCard {{ "
                f"background: {_rgba_css(pal.surface)}; "
                f"border: 1px solid {_rgba_css(pal.outline)}; "
                f"border-radius: 12px; }}"
                f"QLabel#twinRawDrawer {{ "
                f"background: {_rgba_css(pal.surface_strong)}; "
                f"color: {_hex_css(pal.ink)}; "
                f"border: 1px solid {_rgba_css(pal.outline)}; "
                f"border-radius: 10px; padding: 8px 12px; font-size: 11px; }}"
            )
            self.title_label.setStyleSheet(f"color: {_hex_css(pal.maroon)}; font-size: 17px; font-weight: 700;")
            self.subtitle_label.setStyleSheet(f"color: {_hex_css(pal.muted)}; font-size: 12px;")
            self.cutaway_summary.setStyleSheet(f"color: {_hex_css(pal.muted)}; font-size: 11px;")
            self.sim_badge.setStyleSheet(
                f"background: {_hex_css(pal.sim_badge_bg)}; color: {_hex_css(pal.sim_badge_text)}; "
                f"border: 1.5px solid {_hex_css(pal.gold)}; border-radius: 7px; "
                f"padding: 3px 10px; font-size: 11px; font-weight: 700;"
            )
            btn_css = (
                f"QPushButton {{ background: {_rgba_css(pal.surface_strong)}; color: {_hex_css(pal.ink)}; "
                f"border: 1px solid {_rgba_css(pal.outline)}; border-radius: 8px; padding: 4px 12px; font-size: 12px; font-weight: 600; }}"
                f"QPushButton:checked {{ background: {_hex_css(pal.maroon_dark)}; color: #FFFFFF; border-color: {_hex_css(pal.maroon)}; }}"
            )
            self.raw_toggle.setStyleSheet(btn_css)
            self.baseline_button.setStyleSheet(btn_css)
            self.close_button.setStyleSheet(btn_css)
            self.reduced_motion_check.setStyleSheet(f"color: {_hex_css(pal.ink)}; font-size: 12px;")
            self.idle_watch_check.setStyleSheet(f"color: {_hex_css(pal.ink)}; font-size: 12px;")
            self.baseline_status_label.setStyleSheet(f"color: {_hex_css(pal.muted)}; font-size: 11px;")

            readout_css = f"color: {_hex_css(pal.ink)}; font-size: 12px;"
            for card in self._readout_cards:
                card.apply_palette(pal)
            for lbl in (
                self.lift_readout,
                self.turn_readout,
                self.changer_readout,
                self.af_axial_readout,
                self.af_transverse_readout,
                self.irm_readout,
                self.arm_readout,
                self.squid_moment_readout,
                self.squid_si_readout,
                self.squid_detail_readout,
                self.susc_readout,
                self.vacuum_readout,
                self.vacuum_pressure_readout,
            ):
                lbl.setStyleSheet(readout_css)
        finally:
            self._applying_palette = False

    def _on_raw_toggled(self, checked: bool) -> None:
        self.raw_drawer.setVisible(checked)
        self.raw_toggle.setText("Hide raw readbacks" if checked else "Show raw readbacks")
        if checked:
            self._update_raw_drawer(self._presenter.view)

    def _on_reduced_motion_changed(self, enabled: bool) -> None:
        if self.reduced_motion_check.isChecked() != enabled:
            self.reduced_motion_check.blockSignals(True)
            self.reduced_motion_check.setChecked(enabled)
            self.reduced_motion_check.blockSignals(False)

    def _handle_idle_watch_toggled(self, checked: bool) -> None:
        if self._syncing_baseline:
            return
        if self._on_toggle_idle_watch is not None:
            self._on_toggle_idle_watch(checked)

    def _handle_baseline_clicked(self) -> None:
        if self._on_toggle_baseline is None:
            return
        recording = False
        if self._baseline_state_provider is not None:
            _, status, _ = self._baseline_state_provider()
            recording = status.get("state") in ("recording", "stopping")
        self._on_toggle_baseline(not recording)
        self.sync_baseline_controls()

    def sync_baseline_controls(self) -> None:
        if self._baseline_state_provider is None:
            return
        idle_checked, status, status_text = self._baseline_state_provider()
        self._syncing_baseline = True
        try:
            if self.idle_watch_check.isChecked() != bool(idle_checked):
                self.idle_watch_check.setChecked(bool(idle_checked))
            state = status.get("state", "idle")
            if state == "recording":
                self.baseline_button.setText("Stop baseline")
                self.baseline_button.setEnabled(True)
            elif state == "stopping":
                self.baseline_button.setText("Stopping…")
                self.baseline_button.setEnabled(False)
            else:
                self.baseline_button.setText("Record baseline")
                self.baseline_button.setEnabled(True)
            self.baseline_status_label.setText(status_text or f"Baseline {state}")
        finally:
            self._syncing_baseline = False

    def _on_unavailable_changed(self, _unavailable: bool, _reason: str) -> None:
        self._sync_view(self._presenter.view)

    def _set_alarm_bar_style(self, css: str) -> None:
        if css != self._last_alarm_css:
            self._last_alarm_css = css
            self.alarm_bar.setStyleSheet(css)

    def _sync_view(self, view: TwinView | None) -> None:
        pal = self._effective_palette()
        if self._presenter.unavailable:
            self.subtitle_label.setText("Twin unavailable · baseline controls remain active")
            self.sim_badge.setVisible(False)
            self.alarm_bar.setText(f"FAULT · Twin unavailable: {self._presenter.unavailable_reason}")
            self._set_alarm_bar_style(
                f"background: {_rgba_css(pal.fault_bg)}; color: {_hex_css(pal.fault_text)}; "
                f"border: 1.5px solid {_hex_css(pal.fault_border)}; border-radius: 8px; "
                f"padding: 6px 10px; font-size: 12px; font-weight: 700;"
            )
            return

        if view is None:
            self.subtitle_label.setText("Idle · — · — · No geometry")
            self.sim_badge.setVisible(False)
            text, desc, css = _alarm_style_and_text(None, pal)
            if self.alarm_bar.text() != text:
                self.alarm_bar.setText(text)
            self._set_alarm_bar_style(css)
            self._sync_no_data_cards()
            return

        snap = view.snapshot
        if self.sim_badge.isVisible() != (snap.mode is Mode.SIMULATED):
            self.sim_badge.setVisible(snap.mode is Mode.SIMULATED)
        cal_text = calibration_caption(snap.geometry)
        _set_text(self.subtitle_label, f"{_workflow_headline(view)} · {cal_text}")

        # Alarm bar
        top_alarm = highest_alarm(view)
        text, desc, css = _alarm_style_and_text(top_alarm, pal)
        if len(view.alarms) > 1:
            extra = "  |  ".join(f"{a.severity.name} · {a.channel.name}: {a.message}" for a in view.alarms[1:4])
            text = f"{text}  |  {extra}"
        _set_text(self.alarm_bar, text)
        self._set_alarm_bar_style(css)
        semantic_key = (
            snap.workflow.phase if snap.workflow else "",
            tuple((a.code, a.channel) for a in view.alarms[:4]),
        )
        if semantic_key != self._last_semantic_key:
            self._last_semantic_key = semantic_key
            self.alarm_bar.setAccessibleDescription(desc)

        # Motion card
        lift = axis_view(view, Axis.LIFT)
        turn = axis_view(view, Axis.TURN)
        ch = snap.changer
        if lift is not None and lift.provenance is not Provenance.NO_DATA:
            z_disp = view.specimen_z_cm if view.specimen_z_cm is not None else lift.position
            pos_s = format_value(z_disp, ".2f", "cm")
            tgt_s = f" → {format_value(lift.target, '.2f', 'cm')}" if lift.target is not None else ""
            spd_s = f" ({lift.speed:.2f} cm/s)" if lift.speed is not None and lift.speed > 0 else ""
            _set_text(
                self.lift_readout,
                f"Lift: {pos_s}{tgt_s}{spd_s}  [{lift.phase.name}]",
                accessible_description="No data" if pos_s == "—" else None,
            )
            _set_text(
                self.motion_card.badge_label,
                format_provenance(lift.provenance, lift.kind, stale=lift.stale, age_s=lift.age_s),
            )
        else:
            _set_text(self.lift_readout, "Lift: —", accessible_description="No data")
            _set_text(self.motion_card.badge_label, "NO DATA")

        if turn is not None and turn.position is not None:
            wrapped = turn.position % 360.0
            spd_s = f" ({turn.speed:.1f} °/s)" if turn.speed is not None and turn.speed > 0 else ""
            _set_text(
                self.turn_readout,
                f"Turn: {wrapped:.1f}°{spd_s}  [{format_provenance(turn.provenance, turn.kind, stale=turn.stale, age_s=turn.age_s)}]",
            )
        else:
            _set_text(self.turn_readout, "Turn: —", accessible_description="No data")

        if ch is not None:
            obs = str(ch.observed_slot) if ch.observed_slot is not None else "—"
            req = f" → {ch.requested_slot}" if ch.requested_slot is not None and ch.requested_slot != ch.observed_slot else ""
            held = " · Specimen held" if ch.specimen_held is True else (" · Released" if ch.specimen_held is False else "")
            _set_text(
                self.changer_readout,
                f"Changer slot: {obs}{req}{held}",
                accessible_description="No data" if obs == "—" else f"Changer slot {obs}",
            )
        else:
            _set_text(self.changer_readout, "Changer slot: —", accessible_description="No data")

        # Cutaway text summary
        _set_text(
            self.cutaway_summary,
            f"Specimen: {format_value(view.specimen_z_cm, '.2f', 'cm')} · "
            f"Turn: {format_value(turn.position % 360.0 if turn and turn.position is not None else None, '.1f', '°')} · "
            f"{cal_text}",
        )

        # Fields card
        self._sync_field_row(self.af_axial_readout, "AF Axial", view, FieldKind.AF_AXIAL)
        self._sync_field_row(self.af_transverse_readout, "AF Transverse", view, FieldKind.AF_TRANSVERSE)
        self._sync_field_row(self.irm_readout, "IRM", view, FieldKind.IRM)
        self._sync_field_row(self.arm_readout, "ARM Bias", view, FieldKind.ARM_BIAS)
        active_field = next((f for f in view.fields if f.provenance is not Provenance.NO_DATA), None)
        if active_field is not None:
            f_kind = (
                ValueKind.MODELLED
                if active_field.envelope_mT is not None or active_field.normalized_envelope is not None
                else (ValueKind.REQUESTED if active_field.requested_mT is not None else ValueKind.OBSERVED)
            )
            _set_text(
                self.fields_card.badge_label,
                format_provenance(active_field.provenance, f_kind, stale=active_field.stale, age_s=active_field.age_s),
            )
        else:
            _set_text(self.fields_card.badge_label, "NO DATA")

        # SQUID card
        sq = snap.squid
        sq_age = channel_age(view, Channel.SQUID)
        sq_stale = Channel.SQUID in view.stale_channels
        if sq is not None and sq.moment_emu is not None:
            si = emu_to_ampere_m2(sq.moment_emu)
            _set_text(self.squid_moment_readout, f"Moment (emu): {_format_vec3(sq.moment_emu, '+.3e')}")
            _set_text(self.squid_si_readout, f"Moment (A·m²): {_format_vec3(si, '+.3e')}")
            ang = format_value(sq.angle_deg, ".1f", "°")
            rng = sq.range_label or "—"
            _set_text(self.squid_detail_readout, f"Range: {rng} · Angle: {ang}")
            _set_text(
                self.squid_card.badge_label,
                format_provenance(sq.stamp.provenance, sq.stamp.kind, stale=sq_stale, age_s=sq_age),
            )
        else:
            _set_text(self.squid_moment_readout, "Moment (emu): X —  Y —  Z —")
            _set_text(self.squid_si_readout, "Moment (A·m²): X —  Y —  Z —")
            _set_text(self.squid_detail_readout, "Range: — · Angle: —")
            _set_text(self.squid_card.badge_label, "NO DATA")

        # Susceptibility card
        susc = snap.susceptibility
        susc_age = channel_age(view, Channel.SUSCEPTIBILITY)
        if susc is not None and susc.corrected_cgs is not None:
            units = susc.reported_units or "cgs"
            _set_text(self.susc_readout, f"Corrected: {format_value(susc.corrected_cgs, '+.4g', units)}  [{susc.phase or 'ok'}]")
            _set_text(
                self.susc_card.badge_label,
                format_provenance(susc.stamp.provenance, susc.stamp.kind, age_s=susc_age),
            )
        else:
            _set_text(self.susc_readout, "Value: —", accessible_description="No data")
            _set_text(self.susc_card.badge_label, "NO DATA")

        # Vacuum card
        vac = snap.vacuum
        vac_age = channel_age(view, Channel.VACUUM)
        vac_stale = Channel.VACUUM in view.stale_channels
        if vac is not None:
            pump_txt = "ON" if vac.pump_on is True else ("OFF" if vac.pump_on is False else "—")
            valve_txt = "Connected" if vac.valve_connected is True else ("Closed" if vac.valve_connected is False else "—")
            _set_text(
                self.vacuum_readout,
                f"Pump: {pump_txt} · Valve: {valve_txt}",
                accessible_description=f"Vacuum pump {pump_txt}, valve {valve_txt}",
            )
            if vac.pressure_telemetry_available is False:
                _set_text(self.vacuum_pressure_readout, "Pressure: Pressure unavailable")
            else:
                _set_text(self.vacuum_pressure_readout, f"Pressure: {format_value(vac.pressure_mtorr, '.2f', 'mTorr')}")
            _set_text(
                self.vacuum_card.badge_label,
                format_provenance(vac.stamp.provenance, vac.stamp.kind, stale=vac_stale, age_s=vac_age),
            )
        else:
            _set_text(self.vacuum_readout, "Output: —", accessible_description="No data")
            _set_text(self.vacuum_pressure_readout, "Pressure: —")
            _set_text(self.vacuum_card.badge_label, "NO DATA")

        if self.raw_drawer.isVisible():
            self._update_raw_drawer(view)

    def _sync_no_data_cards(self) -> None:
        self.lift_readout.setText("Lift: —")
        self.turn_readout.setText("Turn: —")
        self.changer_readout.setText("Changer slot: —")
        self.af_axial_readout.setText("AF Axial: —")
        self.af_transverse_readout.setText("AF Transverse: —")
        self.irm_readout.setText("IRM: —")
        self.arm_readout.setText("ARM Bias: —")
        self.squid_moment_readout.setText("Moment (emu): X —  Y —  Z —")
        self.squid_si_readout.setText("Moment (A·m²): X —  Y —  Z —")
        self.squid_detail_readout.setText("Range: — · Angle: —")
        self.susc_readout.setText("Value: —")
        self.vacuum_readout.setText("Output: —")
        self.vacuum_pressure_readout.setText("Pressure: —")
        for card in self._readout_cards:
            card.badge_label.setText("NO DATA")

    def _sync_field_row(self, label: QtWidgets.QLabel, title: str, view: TwinView, kind: FieldKind) -> None:
        fv = field_view_for(view, kind)
        if fv is None or fv.provenance is Provenance.NO_DATA:
            _set_text(label, f"{title}: —", accessible_description="No data")
            return
        if fv.envelope_mT is not None:
            env = format_value(fv.envelope_mT, ".2f", "mT")
            spec = f" (specimen {format_value(fv.specimen_envelope_mT, '.2f', 'mT')})" if fv.specimen_envelope_mT is not None else ""
            basis = f" · {fv.model_basis}" if fv.model_basis else ""
            _set_text(label, f"{title}: {env}{spec}  [{fv.phase.name}{basis}]")
        elif fv.normalized_envelope is not None:
            pct = f"{fv.normalized_envelope * 100.0:.0f}%"
            _set_text(label, f"{title}: {pct}  [{fv.phase.name} · {fv.model_basis or 'Normalized'}]")
        elif fv.requested_mT is not None:
            req = format_value(fv.requested_mT, ".2f", "mT")
            basis = f" · {fv.model_basis}" if fv.model_basis else ""
            _set_text(label, f"{title}: Req {req}  [{fv.phase.name}{basis}]")
        else:
            basis = f" · {fv.model_basis}" if fv.model_basis else ""
            _set_text(label, f"{title}: {fv.phase.name}{basis}")

    def _update_raw_drawer(self, view: TwinView | None) -> None:
        if view is None:
            self.raw_drawer.setText("Raw readbacks: NO DATA")
            return
        snap = view.snapshot
        lines: list[str] = []
        raw_axes = []
        for av in view.axes:
            if av.last_readback_raw is not None:
                raw_axes.append(f"{av.axis.name}={av.last_readback_raw:.0f} counts")
        lines.append("Raw axes: " + (", ".join(raw_axes) if raw_axes else "—"))
        sq = snap.squid or snap.squid_raw
        if sq is not None:
            lines.append(f"SQUID DVM V: {_format_vec3(sq.dvm_v, '+.4g')} · Counts: {_format_vec3(sq.counts, '.0f')}")
        if snap.susceptibility is not None and snap.susceptibility.scaled_raw is not None:
            lines.append(f"Susceptibility scaled raw: {snap.susceptibility.scaled_raw:+.4g}")
        cap_events = [e for e in snap.fields if e.capacitor_v is not None or e.temperature_c]
        if cap_events:
            last_f = cap_events[-1]
            temps = ", ".join(f"{t:.1f}°C" for t in last_f.temperature_c) if last_f.temperature_c else "—"
            lines.append(f"Field electrical: Cap {format_value(last_f.capacitor_v, '.1f', 'V')} · Temp {temps}")
        if snap.geometry.issues:
            lines.append("Geometry issues: " + ", ".join(issue.name for issue in snap.geometry.issues))
        lines.append(f"Epoch {snap.epoch} · Rev {snap.revision} · Geom rev {snap.geometry.revision} · Feed drops {snap.feed_errors}")
        self.raw_drawer.setText("\n".join(lines))
