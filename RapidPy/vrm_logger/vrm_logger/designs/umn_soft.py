from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Mapping, Sequence

from rapidpy_common.plots import pg
from rapidpy_common.tokens import TOKENS
from PySide6 import QtCore, QtGui, QtWidgets

from .. import dock_utils
from ..dock_utils import (
    LAYOUT_KEY_GEOMETRY,
    LAYOUT_KEY_LIVE,
    LAYOUT_KEY_LIVE_VERSION,
    LAYOUT_SIDEBAR_OPEN,
    LAYOUT_SIDEBAR_WIDTH,
    LAYOUT_VERSION,
    PLOT_MODE_KEY_LIVE,
    create_dock_host,
    make_dock_widget,
    make_layout_menu_button,
    populate_panels_menu,
    refresh_dock_title_bars,
    restore_dock_layout,
    save_dock_layout,
)
from ..models import normalize_display_unit
from ..plot_widget import MultiAxisPlotWidget
from .common import (
    DesignHooks,
    apply_soft_shadow,
    chevron_paths,
    choose_mono_font,
    choose_ui_font,
    create_core_widgets,
    make_scroll_area,
    make_section_label,
)

if TYPE_CHECKING:
    from ..app import MainWindow

THEMES: tuple[str, str] = ("light", "dark")
DEFAULT_THEME: str = "light"
THEME_ENV_VAR: str = "VRM_THEME"
THEME_CLI_OPTION: str = "--theme"


@dataclass(frozen=True, slots=True)
class UmnSoftPalette:
    theme: str
    canvas: str
    card: str
    card_border: str
    section_bg: str
    section_border: str
    gold_panel_bg: str
    gold_panel_border: str
    gold_accent: str
    gold_soft: str
    gold_text: str
    maroon: str
    maroon_btn_bg: str
    maroon_hover: str
    maroon_pressed: str
    maroon_border: str
    maroon_soft_bg: str
    maroon_soft_border: str
    maroon_on_primary: str
    text_primary: str
    text_secondary: str
    text_disabled: str
    input_bg: str
    input_border: str
    input_disabled_bg: str
    input_disabled_border: str
    btn_bg: str
    btn_hover_bg: str
    btn_pressed_bg: str
    btn_border: str
    btn_disabled_bg: str
    btn_disabled_border: str
    danger_bg: str
    danger_text: str
    danger_border: str
    danger_hover_bg: str
    danger_hover_text: str
    plot_bg: str
    plot_frame_border: str
    grid_alpha: float
    axis_pen: str
    axis_text: str
    legend_bg: str
    legend_border: str
    legend_text: str
    trace_x: str
    trace_y: str
    trace_z: str
    trace_total: str
    readout_x_bg: str
    readout_x_border: str
    readout_y_bg: str
    readout_y_border: str
    readout_z_bg: str
    readout_z_border: str
    status_bg: str
    status_border: str
    status_text: str
    console_bg: str
    console_border: str
    console_text: str
    toggle_track_bg: str
    toggle_track_border: str
    toggle_inactive_text: str
    table_bg: str
    table_alt_bg: str
    table_header_bg: str
    table_grid: str
    table_sel_bg: str
    table_sel_text: str
    badge_ok_bg: str
    badge_ok_text: str
    badge_ok_border: str
    badge_open_bg: str
    badge_open_text: str
    badge_open_border: str
    badge_unreadable_bg: str
    badge_unreadable_text: str
    badge_unreadable_border: str
    badge_neutral_bg: str
    badge_neutral_text: str
    badge_neutral_border: str
    gold_rule_css: str
    chevron_variant: str
    shadow_rgba: tuple[int, int, int, int]
    splitter_rgba: str
    splitter_hover_rgba: str
    dock_title_bg: str
    dock_title_border: str
    dock_grip: str
    dock_tab_bg: str
    dock_tab_active_bg: str
    dock_sep_bg: str
    dock_sep_hover: str
    scrollbar_rgba: str
    dropdown_tint: str
    tooltip_bg: str
    tooltip_text: str
    tooltip_border: str

    @property
    def trace_colors(self) -> tuple[str, str, str]:
        return (self.trace_x, self.trace_y, self.trace_z)


LIGHT_PALETTE = UmnSoftPalette(
    theme="light",
    canvas="#FAF7F2",
    card="#FFFDF9",
    card_border="#E4DBD0",
    section_bg="#F5F0E6",
    section_border="#E6DDD0",
    gold_panel_bg="#FBF3DC",
    gold_panel_border="#E2CD96",
    gold_accent="#E9C46A",
    gold_soft="#F3D98B",
    gold_text="#5A4312",
    maroon="#7F2A3C",
    maroon_btn_bg="#7F2A3C",
    maroon_hover="#8C3A4B",
    maroon_pressed="#6E2232",
    maroon_border="#6A2131",
    maroon_soft_bg="#F6EBEE",
    maroon_soft_border="#DEC4CA",
    maroon_on_primary="#FFFDF9",
    text_primary="#2E2A28",
    text_secondary="#5C5450",
    text_disabled="#6F6661",
    input_bg="#FFFFFF",
    input_border="#D7CBC0",
    input_disabled_bg="#EFE9E0",
    input_disabled_border="#DDD4C9",
    btn_bg="#FFFDF9",
    btn_hover_bg="#F8F1EA",
    btn_pressed_bg="#EFE5DC",
    btn_border="#CFC2B7",
    btn_disabled_bg="#F0EAE1",
    btn_disabled_border="#DED5CA",
    danger_bg="#FFFDF9",
    danger_text="#8C2F41",
    danger_border="#9E4A5A",
    danger_hover_bg="#8C2F41",
    danger_hover_text="#FFFDF9",
    plot_bg="#FCF9F4",
    plot_frame_border="#E3D9CC",
    grid_alpha=0.22,
    axis_pen="#8C807A",
    axis_text="#463F3B",
    legend_bg="#FFFDF9EB",
    legend_border="#DFD4C8",
    legend_text="#2E2A28",
    trace_x="#882D40",  # Muted Maroon (~8.1:1 on #FCF9F4)
    trace_y="#32678F",  # Slate Blue (~5.8:1 on #FCF9F4)
    trace_z="#946616",  # Deep Ochre (~4.8:1 on #FCF9F4)
    trace_total=TOKENS.secondary,
    readout_x_bg="#FBF5F6",
    readout_x_border="#E4CFD4",
    readout_y_bg="#F3F7FA",
    readout_y_border="#C9DAE6",
    readout_z_bg="#FBF6EC",
    readout_z_border="#E6D6B8",
    status_bg="#F6F0E6",
    status_border="#E1D6C7",
    status_text="#3B3431",
    console_bg="#FCF9F4",
    console_border="#E1D7CA",
    console_text="#2E2A28",
    toggle_track_bg="#EFE8DC",
    toggle_track_border="#DDD2C2",
    toggle_inactive_text="#5C5450",
    table_bg="#FCF9F4",
    table_alt_bg="#F7F2EA",
    table_header_bg="#F3ECE1",
    table_grid="#E8DFD3",
    table_sel_bg="#F6EBEE",
    table_sel_text="#2E2A28",
    badge_ok_bg="#EDF3EE",
    badge_ok_text="#2F593A",
    badge_ok_border="#C4D7C8",
    badge_open_bg="#FBF3DC",
    badge_open_text="#5A4312",
    badge_open_border="#DFC78A",
    badge_unreadable_bg="#F6E8EB",
    badge_unreadable_text="#7F2A3C",
    badge_unreadable_border="#D9B5BE",
    badge_neutral_bg="#F2ECE3",
    badge_neutral_text="#4E4642",
    badge_neutral_border="#DCD2C4",
    gold_rule_css="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7F2A3C, stop:0.55 #D6AE58, stop:1 #E9C46A)",
    chevron_variant="maroon",
    shadow_rgba=(45, 32, 28, 24),
    splitter_rgba="rgba(127, 42, 60, 0.24)",
    splitter_hover_rgba="rgba(127, 42, 60, 0.48)",
    dock_title_bg="#F3ECE2",
    dock_title_border="#DDD2C4",
    dock_grip="#9C8A80",
    dock_tab_bg="#EFE7DB",
    dock_tab_active_bg="#FFFDF9",
    dock_sep_bg="#DDD1C3",
    dock_sep_hover="#B47683",
    scrollbar_rgba="rgba(127, 42, 60, 0.24)",
    dropdown_tint="rgba(127, 42, 60, 0.08)",
    tooltip_bg="#FFFDF9",
    tooltip_text="#2E2A28",
    tooltip_border="#CFC2B7",
)

DARK_PALETTE = UmnSoftPalette(
    theme="dark",
    canvas="#201C1D",
    card="#2B2526",
    card_border="#3F3638",
    section_bg="#332C2D",
    section_border="#463D3F",
    gold_panel_bg="#3A3224",
    gold_panel_border="#75623A",
    gold_accent="#E3C77D",
    gold_soft="#EAD49A",
    gold_text="#E3C77D",
    maroon="#C9808D",
    maroon_btn_bg="#8F3E4E",
    maroon_hover="#A14B5C",
    maroon_pressed="#7B3241",
    maroon_border="#A85565",
    maroon_soft_bg="#3D2A2F",
    maroon_soft_border="#6E4852",
    maroon_on_primary="#FAF7F2",
    text_primary="#ECE6E1",
    text_secondary="#BDB4AE",
    text_disabled="#968C87",
    input_bg="#1D191A",
    input_border="#4B4143",
    input_disabled_bg="#252021",
    input_disabled_border="#3B3234",
    btn_bg="#383032",
    btn_hover_bg="#443A3C",
    btn_pressed_bg="#2F282A",
    btn_border="#574C4F",
    btn_disabled_bg="#262122",
    btn_disabled_border="#3A3234",
    danger_bg="#35262A",
    danger_text="#E49CA8",
    danger_border="#9E5563",
    danger_hover_bg="#964353",
    danger_hover_text="#FAF7F2",
    plot_bg="#1B1718",
    plot_frame_border="#433A3C",
    grid_alpha=0.24,
    axis_pen="#675C5E",
    axis_text="#C9C0B9",
    legend_bg="#262021EB",
    legend_border="#4D4345",
    legend_text="#ECE6E1",
    trace_x="#CC7B8A",  # Desaturated Maroon/Rose (~5.5:1 on #1B1718)
    trace_y="#7BAFD4",  # Soft Slate Blue (~7.3:1 on #1B1718)
    trace_z="#DFB85C",  # Soft Ochre/Gold (~9.1:1 on #1B1718)
    trace_total="#65D1BD",
    readout_x_bg="#2E2427",
    readout_x_border="#594148",
    readout_y_bg="#222930",
    readout_y_border="#3E5061",
    readout_z_bg="#2E291F",
    readout_z_border="#5A4E34",
    status_bg="#2E2728",
    status_border="#473D3F",
    status_text="#DDD5CF",
    console_bg="#1B1718",
    console_border="#433A3C",
    console_text="#DDD5CF",
    toggle_track_bg="#1F1B1C",
    toggle_track_border="#463D3F",
    toggle_inactive_text="#BDB4AE",
    table_bg="#1D191A",
    table_alt_bg="#241F20",
    table_header_bg="#2F282A",
    table_grid="#3B3335",
    table_sel_bg="#452F35",
    table_sel_text="#FAF7F2",
    badge_ok_bg="#243329",
    badge_ok_text="#9ED0AC",
    badge_ok_border="#43614C",
    badge_open_bg="#3A3224",
    badge_open_text="#E3C77D",
    badge_open_border="#75623A",
    badge_unreadable_bg="#3F282E",
    badge_unreadable_text="#E49BA8",
    badge_unreadable_border="#7A4A55",
    badge_neutral_bg="#342D2F",
    badge_neutral_text="#CEC6C0",
    badge_neutral_border="#504648",
    gold_rule_css="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #8F3E4E, stop:0.55 #B59553, stop:1 #E3C77D)",
    chevron_variant="light",
    shadow_rgba=(8, 6, 7, 70),
    splitter_rgba="rgba(201, 128, 141, 0.28)",
    splitter_hover_rgba="rgba(201, 128, 141, 0.56)",
    dock_title_bg="#332C2E",
    dock_title_border="#493F41",
    dock_grip="#8D7F82",
    dock_tab_bg="#262122",
    dock_tab_active_bg="#332C2E",
    dock_sep_bg="#42383A",
    dock_sep_hover="#A66573",
    scrollbar_rgba="rgba(201, 128, 141, 0.30)",
    dropdown_tint="rgba(236, 230, 225, 0.08)",
    tooltip_bg="#2B2526",
    tooltip_text="#ECE6E1",
    tooltip_border="#574C4F",
)

PALETTES: dict[str, UmnSoftPalette] = {
    "light": LIGHT_PALETTE,
    "dark": DARK_PALETTE,
}

TRACE_COLORS: tuple[str, str, str] = LIGHT_PALETTE.trace_colors
DARK_TRACE_COLORS: tuple[str, str, str] = DARK_PALETTE.trace_colors


def normalize_theme(value: str | None) -> str:
    """Validate and normalize a theme name ('light' or 'dark')."""
    if value is None or str(value).strip() == "":
        return DEFAULT_THEME
    raw = str(value).strip().lower()
    if raw in PALETTES:
        return raw
    raise ValueError(f"Unknown VRM theme {value!r}; expected 'light' or 'dark'.")


def _extract_cli_theme(argv: Sequence[str] | None) -> str | None:
    if not argv:
        return None
    items = list(argv)
    for idx, token in enumerate(items):
        if token == THEME_CLI_OPTION:
            if idx + 1 >= len(items):
                raise ValueError(f"{THEME_CLI_OPTION} requires a value ('light' or 'dark').")
            return items[idx + 1]
        if token.startswith(f"{THEME_CLI_OPTION}="):
            return token.split("=", 1)[1]
    return None


def resolve_theme(
    cli_value: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    argv: Sequence[str] | None = None,
) -> str:
    """Resolve active UMN Soft theme from CLI arg, --theme in argv, or VRM_THEME env var."""
    if cli_value is not None and str(cli_value).strip() != "":
        return normalize_theme(cli_value)
    cli_args = sys.argv[1:] if argv is None else argv
    extracted = _extract_cli_theme(cli_args)
    if extracted is not None:
        return normalize_theme(extracted)
    source = os.environ if env is None else env
    env_val = source.get(THEME_ENV_VAR)
    if env_val is not None and env_val.strip() != "":
        return normalize_theme(env_val)
    return DEFAULT_THEME


def get_palette(theme: str | None = None) -> UmnSoftPalette:
    return PALETTES[normalize_theme(theme)]


def apply_plot_theme(
    plot: pg.PlotWidget,
    palette: UmnSoftPalette,
    *,
    curves: Sequence[pg.PlotDataItem] = (),
    trace_width: float = 2.3,
    left_label: str | None = None,
    bottom_label: str | None = "Elapsed Time (s)",
    abs_axis: pg.AxisItem | None = None,
) -> dict[str, str]:
    """Update a pyqtgraph PlotWidget and its traces/legend in-place for ``palette``."""
    label_style = {"font-size": "11pt", "color": palette.axis_text}
    plot.setBackground(palette.plot_bg)
    plot.showGrid(x=True, y=True, alpha=palette.grid_alpha)

    tick_font = choose_ui_font(8.5)
    axis_names = ("left", "bottom", "top") if abs_axis is not None else ("left", "bottom")
    for axis_name in axis_names:
        ax = plot.getAxis(axis_name)
        ax.setPen(pg.mkPen(palette.axis_pen, width=1))
        ax.setTextPen(pg.mkPen(palette.axis_text))
        if axis_name == "top":
            ax.setStyle(tickFont=choose_ui_font(8.0), autoExpandTextSpace=False)
            ax.picture = None
            ax.update()
        else:
            ax.setStyle(tickFont=tick_font, tickTextOffset=6)

    if left_label is not None:
        plot.setLabel("left", left_label, **label_style)
    if bottom_label is not None:
        plot.setLabel("bottom", bottom_label, **label_style)

    for curve, color in zip(curves, palette.trace_colors):
        curve.setPen(pg.mkPen(color, width=trace_width))

    legend = plot.getPlotItem().legend
    if legend is not None:
        legend.setBrush(pg.mkBrush(palette.legend_bg))
        legend.setPen(pg.mkPen(palette.legend_border, width=1))
        legend.setLabelTextColor(palette.legend_text)
        for sample_item, label_item in legend.items:
            label_item.setText(label_item.text, color=palette.legend_text, size="9.5pt")
            sample_item.update()
        legend.update()

    plot.update()
    return label_style


def make_theme_toggle(
    initial_theme: str,
    on_select: Callable[[str], None],
    parent: QtWidgets.QWidget | None = None,
) -> tuple[QtWidgets.QFrame, QtWidgets.QPushButton, QtWidgets.QPushButton]:
    """Create a compact segmented Light / Dark pill toggle for card headers."""
    frame = QtWidgets.QFrame(parent)
    frame.setObjectName("themeToggleFrame")
    lay = QtWidgets.QHBoxLayout(frame)
    lay.setContentsMargins(2, 2, 2, 2)
    lay.setSpacing(2)

    light_btn = QtWidgets.QPushButton("Light", frame)
    light_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    light_btn.setToolTip("Switch to UMN Soft Light theme")

    dark_btn = QtWidgets.QPushButton("Dark", frame)
    dark_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    dark_btn.setToolTip("Switch to UMN Soft Dark theme")

    lay.addWidget(light_btn)
    lay.addWidget(dark_btn)

    light_btn.clicked.connect(lambda: on_select("light"))
    dark_btn.clicked.connect(lambda: on_select("dark"))

    sync_theme_toggle(light_btn, dark_btn, initial_theme)
    return frame, light_btn, dark_btn


def sync_theme_toggle(
    light_btn: QtWidgets.QPushButton,
    dark_btn: QtWidgets.QPushButton,
    theme: str,
) -> None:
    resolved = normalize_theme(theme)
    light_btn.setObjectName("themeToggleActive" if resolved == "light" else "themeToggleInactive")
    dark_btn.setObjectName("themeToggleActive" if resolved == "dark" else "themeToggleInactive")
    for btn in (light_btn, dark_btn):
        btn.style().unpolish(btn)
        btn.style().polish(btn)


def make_view_toggle(
    initial_view: str,
    on_select: Callable[[str], None],
    parent: QtWidgets.QWidget | None = None,
) -> tuple[QtWidgets.QFrame, QtWidgets.QPushButton, QtWidgets.QPushButton]:
    """Create a compact segmented Live / History pill switch for UMN Soft headers."""
    frame = QtWidgets.QFrame(parent)
    frame.setObjectName("themeToggleFrame")
    lay = QtWidgets.QHBoxLayout(frame)
    lay.setContentsMargins(2, 2, 2, 2)
    lay.setSpacing(2)

    live_btn = QtWidgets.QPushButton("Live", frame)
    live_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    live_btn.setToolTip("Show live 3-axis SQUID acquisition view")

    history_btn = QtWidgets.QPushButton("History", frame)
    history_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    history_btn.setToolTip("Browse recorded VRM sessions and archive completed runs")

    lay.addWidget(live_btn)
    lay.addWidget(history_btn)

    live_btn.clicked.connect(lambda: on_select("live"))
    history_btn.clicked.connect(lambda: on_select("history"))

    sync_view_toggle(live_btn, history_btn, initial_view)
    return frame, live_btn, history_btn


def sync_view_toggle(
    live_btn: QtWidgets.QPushButton,
    history_btn: QtWidgets.QPushButton,
    active_view: str,
) -> None:
    selected = "history" if str(active_view).strip().lower() == "history" else "live"
    live_btn.setObjectName("themeToggleActive" if selected == "live" else "themeToggleInactive")
    history_btn.setObjectName("themeToggleActive" if selected == "history" else "themeToggleInactive")
    for btn in (live_btn, history_btn):
        btn.style().unpolish(btn)
        btn.style().polish(btn)


def make_unit_toggle(
    initial_unit: str,
    on_select: Callable[[str], None],
    parent: QtWidgets.QWidget | None = None,
) -> tuple[QtWidgets.QFrame, QtWidgets.QPushButton, QtWidgets.QPushButton]:
    """Create a compact segmented V / emu pill switch for plot headers."""
    frame = QtWidgets.QFrame(parent)
    frame.setObjectName("plotToggleFrame")
    frame.setAccessibleName("Display unit toggle")
    lay = QtWidgets.QHBoxLayout(frame)
    lay.setContentsMargins(2, 2, 2, 2)
    lay.setSpacing(2)

    group = QtWidgets.QButtonGroup(frame)
    group.setExclusive(True)

    volts_btn = QtWidgets.QPushButton("V", frame)
    volts_btn.setCheckable(True)
    volts_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    volts_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    volts_btn.setMinimumWidth(30)
    volts_btn.setAccessibleName("Display unit: Volts")
    volts_btn.setToolTip("Show baseline-subtracted voltage")

    moment_btn = QtWidgets.QPushButton("emu", frame)
    moment_btn.setCheckable(True)
    moment_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    moment_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    moment_btn.setMinimumWidth(38)
    moment_btn.setAccessibleName("Display unit: Moment (emu)")
    moment_btn.setToolTip("Show calibrated moment (V \u00d7 calibration \u00d7 range factor)")

    group.addButton(volts_btn)
    group.addButton(moment_btn)
    frame._unit_button_group = group  # type: ignore[attr-defined]

    lay.addWidget(volts_btn)
    lay.addWidget(moment_btn)

    volts_btn.clicked.connect(lambda _checked=False: on_select("Volts"))
    moment_btn.clicked.connect(lambda _checked=False: on_select("Moment"))

    sync_unit_toggle(volts_btn, moment_btn, initial_unit)
    return frame, volts_btn, moment_btn


def sync_unit_toggle(
    volts_btn: QtWidgets.QPushButton,
    moment_btn: QtWidgets.QPushButton,
    unit: str,
) -> None:
    resolved = normalize_display_unit(unit)
    is_moment = resolved == "Moment"
    group = volts_btn.group()
    prev_group_block = group.blockSignals(True) if group is not None else False
    prev_v = volts_btn.blockSignals(True)
    prev_m = moment_btn.blockSignals(True)
    try:
        if is_moment:
            moment_btn.setChecked(True)
            volts_btn.setChecked(False)
        else:
            volts_btn.setChecked(True)
            moment_btn.setChecked(False)
    finally:
        volts_btn.blockSignals(prev_v)
        moment_btn.blockSignals(prev_m)
        if group is not None:
            group.blockSignals(prev_group_block)
    volts_btn.setObjectName("plotToggleInactive" if is_moment else "plotToggleActive")
    moment_btn.setObjectName("plotToggleActive" if is_moment else "plotToggleInactive")
    for btn in (volts_btn, moment_btn):
        btn.style().unpolish(btn)
        btn.style().polish(btn)


def build_stylesheet(palette: UmnSoftPalette) -> str:
    """Build the complete UMN Soft QSS stylesheet for both Live and History views."""
    down_url, up_url = chevron_paths(palette.chevron_variant)
    p = palette
    return f"""
        QWidget {{
            background: {p.canvas};
            color: {p.text_primary};
        }}
        QToolTip {{
            background: {p.tooltip_bg};
            color: {p.tooltip_text};
            border: 1px solid {p.tooltip_border};
            border-radius: 6px;
            padding: 4px 8px;
        }}
        QLabel {{
            background: transparent;
        }}
        QWidget#scrollHost, QScrollArea#panelScroll,
        QScrollArea#panelScroll > QWidget > QWidget {{
            background: transparent;
            border: none;
        }}
        QFrame#card {{
            background: {p.card};
            border: 1px solid {p.card_border};
            border-radius: 16px;
        }}
        QFrame#historySidebar {{
            background: #DB{p.card.lstrip("#")};
            border: 1px solid {p.card_border};
            border-radius: 16px;
        }}
        QListWidget#sessionList, QListWidget#sessionList > QWidget {{
            background: transparent;
            border: none;
        }}
        QListWidget#sessionList:focus, QPushButton#sidebarToggle:focus {{
            border: 2px solid {p.maroon};
        }}
        QPushButton#sidebarToggle:checked {{
            color: {p.maroon};
            background: {p.maroon_soft_bg};
            border-color: {p.maroon_soft_border};
        }}
        QFrame#goldRule {{
            background: {p.gold_rule_css};
            border: none;
            border-radius: 2px;
        }}
        QFrame#sectionBox {{
            background: {p.section_bg};
            border: 1px solid {p.section_border};
            border-radius: 11px;
        }}
        QFrame#goldPanel {{
            background: {p.gold_panel_bg};
            border: 1px solid {p.gold_panel_border};
            border-radius: 11px;
        }}
        QFrame#plotFrame {{
            background: {p.plot_bg};
            border: 1px solid {p.plot_frame_border};
            border-radius: 11px;
        }}
        QFrame#themeToggleFrame {{
            background: {p.toggle_track_bg};
            border: 1px solid {p.toggle_track_border};
            border-radius: 11px;
        }}
        QFrame#headerDivider {{
            background: {p.card_border};
            border: none;
        }}
        QWidget#headerControls {{
            background: transparent;
        }}
        QPushButton#themeToggleActive {{
            background: {p.maroon_btn_bg};
            color: {p.maroon_on_primary};
            border: none;
            border-radius: 8px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 700;
        }}
        QPushButton#themeToggleActive:hover {{
            background: {p.maroon_hover};
        }}
        QPushButton#themeToggleInactive {{
            background: transparent;
            color: {p.toggle_inactive_text};
            border: none;
            border-radius: 8px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPushButton#themeToggleInactive:hover {{
            background: {p.btn_hover_bg};
            color: {p.text_primary};
        }}
        QFrame#plotToggleFrame {{
            background: {p.toggle_track_bg};
            border: 1px solid {p.toggle_track_border};
            border-radius: 9px;
        }}
        QPushButton#plotToggleActive, QFrame#dockBody QPushButton#plotToggleActive {{
            background: {p.maroon_btn_bg};
            color: {p.maroon_on_primary};
            border: 1px solid transparent;
            border-radius: 7px;
            padding: 1px 8px;
            font-size: 10px;
            font-weight: 700;
        }}
        QPushButton#plotToggleActive:hover, QFrame#dockBody QPushButton#plotToggleActive:hover {{
            background: {p.maroon_hover};
        }}
        QPushButton#plotToggleActive:focus, QFrame#dockBody QPushButton#plotToggleActive:focus {{
            border: 1px solid {p.gold_accent};
        }}
        QPushButton#plotToggleInactive, QFrame#dockBody QPushButton#plotToggleInactive {{
            background: transparent;
            color: {p.toggle_inactive_text};
            border: 1px solid transparent;
            border-radius: 7px;
            padding: 1px 8px;
            font-size: 10px;
            font-weight: 600;
        }}
        QPushButton#plotToggleInactive:hover, QFrame#dockBody QPushButton#plotToggleInactive:hover {{
            background: {p.btn_hover_bg};
            color: {p.text_primary};
        }}
        QPushButton#plotToggleInactive:focus, QFrame#dockBody QPushButton#plotToggleInactive:focus {{
            border: 1px solid {p.maroon};
        }}
        QPushButton#autoRangeBtn, QFrame#dockBody QPushButton#autoRangeBtn {{
            background: {p.gold_panel_bg};
            color: {p.gold_text};
            border: 1px solid {p.gold_panel_border};
            border-radius: 8px;
            padding: 2px 9px;
            font-size: 10px;
            font-weight: 700;
        }}
        QPushButton#autoRangeBtn:hover, QFrame#dockBody QPushButton#autoRangeBtn:hover {{
            background: {p.gold_soft if p.theme == "light" else "#493F2D"};
            border-color: {p.gold_accent};
        }}
        QLabel#title {{
            font-size: 18px;
            font-weight: 700;
            color: {p.maroon};
        }}
        QLabel#subtitle {{
            font-size: 11px;
            color: {p.text_secondary};
        }}
        QLabel#plotTitle {{
            font-size: 14.5px;
            font-weight: 700;
            color: {p.text_primary};
        }}
        QLabel#sectionTitle {{
            font-size: 10px;
            font-weight: 700;
            color: {p.maroon};
            letter-spacing: 0.8px;
        }}
        QLabel#fieldLabel {{
            font-size: 10.5px;
            font-weight: 600;
            color: {p.text_secondary};
        }}
        QLabel#modeBadgeSim {{
            background: {p.gold_panel_bg};
            color: {p.gold_text};
            border: 1px solid {p.gold_panel_border};
            border-radius: 10px;
            padding: 3px 9px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#modeBadgeLive {{
            background: {p.maroon_soft_bg};
            color: {p.maroon};
            border: 1px solid {p.maroon_soft_border};
            border-radius: 10px;
            padding: 3px 9px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#unitBadge {{
            background: {p.maroon_soft_bg};
            color: {p.maroon};
            border: 1px solid {p.maroon_soft_border};
            border-radius: 10px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 700;
        }}
        QLabel#metaBadge {{
            background: {p.gold_panel_bg};
            color: {p.gold_text};
            border: 1px solid {p.gold_panel_border};
            border-radius: 10px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 600;
        }}
        QLabel#axisReadoutX {{
            background: {p.readout_x_bg};
            color: {p.text_primary};
            border: 1px solid {p.readout_x_border};
            border-left: 4px solid {p.trace_x};
            border-radius: 10px;
            padding: 7px 11px;
        }}
        QLabel#axisReadoutY {{
            background: {p.readout_y_bg};
            color: {p.text_primary};
            border: 1px solid {p.readout_y_border};
            border-left: 4px solid {p.trace_y};
            border-radius: 10px;
            padding: 7px 11px;
        }}
        QLabel#axisReadoutZ {{
            background: {p.readout_z_bg};
            color: {p.text_primary};
            border: 1px solid {p.readout_z_border};
            border-left: 4px solid {p.trace_z};
            border-radius: 10px;
            padding: 7px 11px;
        }}
        QLabel#axisReadoutTotal {{
            background: {p.card};
            color: {p.text_primary};
            border: 1px solid {p.card_border};
            border-left: 4px solid {p.trace_total};
            border-radius: 10px;
            padding: 7px 11px;
        }}
        QLabel#baselinePill {{
            background: {p.card};
            color: {p.text_primary};
            border: 1px solid {p.section_border};
            border-radius: 8px;
            padding: 5px 6px;
            font-weight: 600;
        }}
        QLabel#status {{
            background: {p.status_bg};
            color: {p.status_text};
            border: 1px solid {p.status_border};
            border-radius: 9px;
            padding: 6px 10px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPlainTextEdit#console, QPlainTextEdit#historySummary, QTextBrowser#historySummary {{
            background: {p.console_bg};
            color: {p.console_text};
            border: 1px solid {p.console_border};
            border-radius: 9px;
            padding: 6px 8px;
            selection-background-color: {p.maroon_btn_bg};
            selection-color: {p.maroon_on_primary};
        }}
        QFrame#workspaceHeader {{
            background: {p.card};
            border-bottom: 1px solid {p.card_border};
        }}
        QMainWindow#liveDockHost, QMainWindow#historyDockHost {{
            background: {p.canvas};
        }}
        QMainWindow::separator {{
            background: {p.dock_sep_bg};
            width: 9px;
            height: 9px;
            border: 2px solid {p.canvas};
            border-radius: 4px;
        }}
        QMainWindow::separator:hover {{
            background: {p.dock_sep_hover};
        }}
        QDockWidget {{
            color: {p.text_primary};
            titlebar-close-icon: none;
            titlebar-normal-icon: none;
        }}
        QDockWidget::title {{
            background: {p.dock_title_bg};
            color: {p.maroon};
            border: 1px solid {p.dock_title_border};
            border-top-left-radius: 10px;
            border-top-right-radius: 10px;
            padding: 4px 8px;
            font-size: 10px;
            font-weight: 700;
        }}
        QFrame#dockTitleBar {{
            background: {p.dock_title_bg};
            border: 1px solid {p.dock_title_border};
            border-top-left-radius: 10px;
            border-top-right-radius: 10px;
        }}
        QLabel#dockTitleLabel {{
            background: transparent;
            color: {p.maroon};
            font-size: 10px;
            font-weight: 700;
            letter-spacing: 0.7px;
        }}
        QToolButton#dockTitleBtn {{
            background: transparent;
            border: 1px solid transparent;
            border-radius: 5px;
            padding: 2px;
        }}
        QToolButton#dockTitleBtn:hover {{
            background: {p.btn_hover_bg};
            border-color: {p.btn_border};
        }}
        QToolButton#dockTitleBtn:pressed {{
            background: {p.btn_pressed_bg};
        }}
        QFrame#dockBody {{
            background: {p.card};
            border: 1px solid {p.card_border};
            border-top: none;
            border-bottom-left-radius: 10px;
            border-bottom-right-radius: 10px;
        }}
        QFrame#dockBodyGold {{
            background: {p.gold_panel_bg};
            border: 1px solid {p.gold_panel_border};
            border-top: none;
            border-bottom-left-radius: 10px;
            border-bottom-right-radius: 10px;
        }}
        QFrame#dockBody QPushButton, QFrame#dockBodyGold QPushButton {{
            padding: 4px 10px;
        }}
        QFrame#dockBody QLineEdit, QFrame#dockBody QComboBox, QFrame#dockBody QDoubleSpinBox {{
            padding: 3px 6px;
        }}
        QFrame#dockBody QComboBox {{
            padding-right: 3px;
        }}
        QFrame#dockBody QAbstractSpinBox {{
            padding-right: 17px;
        }}
        QTabBar::tab {{
            background: {p.dock_tab_bg};
            color: {p.text_secondary};
            border: 1px solid {p.card_border};
            border-bottom: none;
            border-top-left-radius: 8px;
            border-top-right-radius: 8px;
            padding: 4px 12px;
            margin-right: 3px;
            font-size: 10.5px;
            font-weight: 600;
        }}
        QTabBar::tab:selected {{
            background: {p.dock_tab_active_bg};
            color: {p.maroon};
            border-color: {p.dock_title_border};
            font-weight: 700;
        }}
        QTabBar::tab:hover:!selected {{
            background: {p.btn_hover_bg};
            color: {p.text_primary};
        }}
        QPushButton#layoutMenuBtn {{
            background: {p.btn_bg};
            color: {p.text_primary};
            border: 1px solid {p.btn_border};
            border-radius: 9px;
            padding: 3px 22px 3px 10px;
            font-size: 11px;
            font-weight: 700;
        }}
        QPushButton#layoutMenuBtn:hover {{
            background: {p.btn_hover_bg};
            border-color: {p.maroon};
        }}
        QPushButton#layoutMenuBtn::menu-indicator {{
            subcontrol-origin: padding;
            subcontrol-position: center right;
            right: 7px;
            image: url({down_url});
            width: 10px;
            height: 10px;
        }}
        QPushButton#compactAction {{
            background: {p.btn_bg};
            color: {p.text_primary};
            border: 1px solid {p.btn_border};
            border-radius: 6px;
            padding: 1px 8px;
            font-size: 10px;
            font-weight: 600;
        }}
        QPushButton#compactAction:hover {{
            background: {p.btn_hover_bg};
            border-color: {p.maroon};
        }}
        QPushButton#compactAction:disabled {{
            background: {p.btn_disabled_bg};
            color: {p.text_disabled};
            border-color: {p.btn_disabled_border};
        }}
        QMenu {{
            background: {p.card};
            color: {p.text_primary};
            border: 1px solid {p.card_border};
            border-radius: 9px;
            padding: 4px;
        }}
        QMenu::item {{
            padding: 5px 22px 5px 10px;
            border-radius: 6px;
        }}
        QMenu::item:selected {{
            background: {p.maroon_soft_bg};
            color: {p.maroon};
        }}
        QMenu::separator {{
            height: 1px;
            background: {p.section_border};
            margin: 4px 6px;
        }}
        QPushButton {{
            background: {p.btn_bg};
            color: {p.text_primary};
            border: 1px solid {p.btn_border};
            border-radius: 9px;
            padding: 6px 12px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background: {p.btn_hover_bg};
            border-color: {p.maroon};
        }}
        QPushButton:pressed {{
            background: {p.btn_pressed_bg};
        }}
        QPushButton:disabled {{
            background: {p.btn_disabled_bg};
            color: {p.text_disabled};
            border-color: {p.btn_disabled_border};
        }}
        QPushButton#accent, QPushButton#primaryAction {{
            background: {p.maroon_btn_bg};
            color: {p.maroon_on_primary};
            border: 1px solid {p.maroon_border};
            font-weight: 700;
        }}
        QPushButton#accent:hover, QPushButton#primaryAction:hover {{
            background: {p.maroon_hover};
        }}
        QPushButton#accent:pressed, QPushButton#primaryAction:pressed {{
            background: {p.maroon_pressed};
        }}
        QPushButton#accent:disabled, QPushButton#primaryAction:disabled {{
            background: {p.btn_disabled_bg};
            color: {p.text_disabled};
            border-color: {p.btn_disabled_border};
        }}
        QPushButton#secondaryAccent {{
            background: {p.gold_panel_bg};
            color: {p.gold_text};
            border: 1px solid {p.gold_panel_border};
            font-weight: 700;
            padding: 5px 11px;
        }}
        QPushButton#secondaryAccent:hover {{
            background: {p.gold_soft if p.theme == "light" else "#493F2D"};
            border-color: {p.gold_accent};
        }}
        QPushButton#secondaryAccent:disabled {{
            background: {p.btn_disabled_bg};
            color: {p.text_disabled};
            border-color: {p.btn_disabled_border};
        }}
        QPushButton#dangerAction {{
            background: {p.danger_bg};
            color: {p.danger_text};
            border: 1.5px solid {p.danger_border};
            font-weight: 700;
        }}
        QPushButton#dangerAction:hover {{
            background: {p.danger_hover_bg};
            color: {p.danger_hover_text};
            border-color: {p.danger_hover_bg};
        }}
        QPushButton#dangerAction:disabled {{
            background: {p.btn_disabled_bg};
            color: {p.text_disabled};
            border: 1px solid {p.btn_disabled_border};
        }}
        QLineEdit, QComboBox, QDoubleSpinBox {{
            background: {p.input_bg};
            color: {p.text_primary};
            border: 1px solid {p.input_border};
            border-radius: 8px;
            padding: 4px 6px;
            selection-background-color: {p.maroon_btn_bg};
            selection-color: {p.maroon_on_primary};
        }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
            border-color: {p.maroon};
        }}
        QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {{
            background: {p.input_disabled_bg};
            color: {p.text_disabled};
            border-color: {p.input_disabled_border};
        }}
        QComboBox {{
            padding-right: 22px;
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 20px;
            margin: 2px;
            border: none;
            border-radius: 6px;
            background: {p.dropdown_tint};
        }}
        QComboBox::down-arrow {{
            image: url({down_url});
            width: 11px;
            height: 11px;
        }}
        QComboBox QAbstractItemView {{
            background: {p.card};
            color: {p.text_primary};
            border: 1px solid {p.card_border};
            selection-background-color: {p.maroon_btn_bg};
            selection-color: {p.maroon_on_primary};
        }}
        QAbstractSpinBox {{
            padding-right: 17px;
        }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            width: 15px;
            border: none;
            border-radius: 3px;
            background: {p.dropdown_tint};
        }}
        QAbstractSpinBox::up-button {{
            subcontrol-origin: border;
            subcontrol-position: top right;
            margin: 3px 3px 1px 0px;
        }}
        QAbstractSpinBox::down-button {{
            subcontrol-origin: border;
            subcontrol-position: bottom right;
            margin: 1px 3px 3px 0px;
        }}
        QAbstractSpinBox::up-arrow {{
            image: url({up_url});
            width: 10px;
            height: 10px;
        }}
        QAbstractSpinBox::down-arrow {{
            image: url({down_url});
            width: 10px;
            height: 10px;
        }}
        QTableWidget#historyTable {{
            background: {p.table_bg};
            alternate-background-color: {p.table_alt_bg};
            color: {p.text_primary};
            border: 1px solid {p.section_border};
            border-radius: 10px;
            gridline-color: {p.table_grid};
            selection-background-color: {p.table_sel_bg};
            selection-color: {p.table_sel_text};
            outline: 0;
        }}
        QTableWidget#historyTable::item {{
            padding: 4px 7px;
            border-bottom: 1px solid {p.table_grid};
        }}
        QTableWidget#historyTable::item:selected {{
            background: {p.table_sel_bg};
            color: {p.table_sel_text};
        }}
        QHeaderView::section {{
            background: {p.table_header_bg};
            color: {p.text_secondary};
            border: none;
            border-bottom: 1px solid {p.section_border};
            padding: 6px 8px;
            font-size: 10.5px;
            font-weight: 700;
        }}
        QLabel#statusBadgeOk {{
            background: {p.badge_ok_bg};
            color: {p.badge_ok_text};
            border: 1px solid {p.badge_ok_border};
            border-radius: 8px;
            padding: 2px 8px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#statusBadgeOpen {{
            background: {p.badge_open_bg};
            color: {p.badge_open_text};
            border: 1px solid {p.badge_open_border};
            border-radius: 8px;
            padding: 2px 8px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#statusBadgeUnreadable {{
            background: {p.badge_unreadable_bg};
            color: {p.badge_unreadable_text};
            border: 1px solid {p.badge_unreadable_border};
            border-radius: 8px;
            padding: 2px 8px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#statusBadgeNeutral {{
            background: {p.badge_neutral_bg};
            color: {p.badge_neutral_text};
            border: 1px solid {p.badge_neutral_border};
            border-radius: 8px;
            padding: 2px 8px;
            font-size: 10px;
            font-weight: 700;
        }}
        QSplitter::handle {{
            background: {p.splitter_rgba};
            border-radius: 3px;
            margin: 24px 2px;
        }}
        QSplitter#verticalSplitter::handle {{
            background: {p.splitter_rgba};
            border-radius: 3px;
            margin: 2px 24px;
        }}
        QSplitter::handle:hover, QSplitter#verticalSplitter::handle:hover {{
            background: {p.splitter_hover_rgba};
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: {p.scrollbar_rgba};
            border-radius: 5px;
            min-height: 28px;
        }}
        QScrollBar:horizontal {{
            background: transparent;
            height: 10px;
            margin: 2px;
        }}
        QScrollBar::handle:horizontal {{
            background: {p.scrollbar_rgba};
            border-radius: 5px;
            min-width: 28px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical,
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
            background: transparent;
            border: none;
            width: 0px;
            height: 0px;
        }}
    """


LIVE_DOCK_OBJECT_NAMES: tuple[str, ...] = (
    "dock_live_connection",
    "dock_live_acquisition",
    "dock_live_calibration",
    "dock_live_baseline_run",
    "dock_live_console",
    "dock_live_plot",
)


@dataclass
class _ThemeBinding:
    theme: str
    cards: tuple[QtWidgets.QFrame, ...]
    light_btn: QtWidgets.QPushButton
    dark_btn: QtWidgets.QPushButton
    live_btn: QtWidgets.QPushButton
    history_btn: QtWidgets.QPushButton
    unit_volts_btn: QtWidgets.QPushButton
    unit_moment_btn: QtWidgets.QPushButton
    layout_btn: QtWidgets.QPushButton
    layout_menu: QtWidgets.QMenu
    panels_menu: QtWidgets.QMenu
    reset_layout_action: QtGui.QAction
    view_stack: QtWidgets.QStackedWidget
    live_page: QtWidgets.QWidget
    live_dock_window: QtWidgets.QMainWindow
    live_docks: tuple[QtWidgets.QDockWidget, ...]
    label_style: dict[str, str]
    listeners: list[Callable[[str], None]]
    active_view: str = "live"


def register_theme_listener(window: "MainWindow", callback: Callable[[str], None]) -> None:
    """Register a callback invoked whenever ``apply_theme`` switches the window's theme."""
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is not None and callback not in binding.listeners:
        binding.listeners.append(callback)


def current_theme(window: "MainWindow") -> str:
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is not None:
        return binding.theme
    return resolve_theme(getattr(window, "_initial_theme", None))


def _apply_default_live_layout(
    host: QtWidgets.QMainWindow,
    docks: tuple[QtWidgets.QDockWidget, ...],
) -> None:
    conn_dock, acq_dock, cal_dock, run_dock, console_dock, plot_dock = docks
    for dock in docks:
        dock.setFloating(False)
        host.removeDockWidget(dock)

    host.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, conn_dock)
    host.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, acq_dock)
    host.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, cal_dock)
    host.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, run_dock)
    host.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, console_dock)
    host.splitDockWidget(conn_dock, acq_dock, QtCore.Qt.Orientation.Vertical)
    host.splitDockWidget(acq_dock, cal_dock, QtCore.Qt.Orientation.Vertical)
    host.splitDockWidget(cal_dock, run_dock, QtCore.Qt.Orientation.Vertical)
    host.splitDockWidget(run_dock, console_dock, QtCore.Qt.Orientation.Vertical)
    host.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, plot_dock)

    for dock in docks:
        dock.show()

    host.resizeDocks([conn_dock, plot_dock], [372, 990], QtCore.Qt.Orientation.Horizontal)
    host.resizeDocks(
        [conn_dock, acq_dock, cal_dock, run_dock, console_dock],
        [106, 144, 166, 144, 140],
        QtCore.Qt.Orientation.Vertical,
    )


def reset_live_layout(window: "MainWindow") -> None:
    """Restore the UMN Soft Live view docks to their default positions, visibility, and sizes."""
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is None:
        return
    _apply_default_live_layout(binding.live_dock_window, binding.live_docks)
    window.history_sidebar.preferred_width = window.history_sidebar.DEFAULT_WIDTH
    window.sidebar_toggle.setChecked(True)
    window.history_splitter.setSizes([window.history_sidebar.preferred_width, 1000])


def reset_active_layout(window: "MainWindow") -> None:
    """Reset the dock layout for whichever UMN Soft view (Live or History) is currently active."""
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is None:
        return
    history_view = getattr(window, "history_view", None)
    if binding.active_view == "history" and history_view is not None:
        history_view.reset_layout()
    else:
        reset_live_layout(window)


def save_workspace_layout(
    window: "MainWindow",
    *,
    settings: QtCore.QSettings | None = None,
) -> None:
    """Persist Live dock state, History dock state, and window geometry to QSettings."""
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is None:
        return
    if settings is None:
        settings = dock_utils.make_layout_settings()
    settings.setValue(LAYOUT_SIDEBAR_OPEN, window.sidebar_toggle.isChecked())
    settings.setValue(LAYOUT_SIDEBAR_WIDTH, window.history_sidebar.preferred_width)
    save_dock_layout(
        binding.live_dock_window,
        LAYOUT_KEY_LIVE,
        LAYOUT_KEY_LIVE_VERSION,
        settings=settings,
        geometry_widget=window,
        geometry_key=LAYOUT_KEY_GEOMETRY,
        version=LAYOUT_VERSION,
    )
    history_view = getattr(window, "history_view", None)
    if history_view is not None and hasattr(history_view, "save_layout"):
        history_view.save_layout(settings=settings, include_geometry=False)


def restore_workspace_layout(
    window: "MainWindow",
    *,
    settings: QtCore.QSettings | None = None,
) -> tuple[bool, bool]:
    """Restore Live and History dock layouts from QSettings, discarding stale versions."""
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is None:
        return False, False
    if settings is None:
        settings = dock_utils.make_layout_settings()
    live_ok = restore_dock_layout(
        binding.live_dock_window,
        LAYOUT_KEY_LIVE,
        LAYOUT_KEY_LIVE_VERSION,
        settings=settings,
        geometry_widget=window,
        geometry_key=LAYOUT_KEY_GEOMETRY,
        version=LAYOUT_VERSION,
    )
    if not live_ok:
        _apply_default_live_layout(binding.live_dock_window, binding.live_docks)
    else:
        sidebar = window.history_sidebar
        width = settings.value(LAYOUT_SIDEBAR_WIDTH, sidebar.DEFAULT_WIDTH, type=int)
        sidebar.preferred_width = max(sidebar.minimumWidth(), min(width, sidebar.maximumWidth()))
        window.history_splitter.setSizes([sidebar.preferred_width, 1000])
        window.sidebar_toggle.setChecked(settings.value(LAYOUT_SIDEBAR_OPEN, True, type=bool))

    history_ok = False
    history_view = getattr(window, "history_view", None)
    if history_view is not None and hasattr(history_view, "restore_layout"):
        history_ok = history_view.restore_layout(settings=settings, include_geometry=False)
    return live_ok, history_ok


def switch_workspace_view(window: "MainWindow", view_name: str) -> str:
    """Switch UMN Soft between 'live' and 'history' pages while keeping header controls synced."""
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is None:
        return "live"

    target = "history" if str(view_name).strip().lower() == "history" else "live"
    history_view = getattr(window, "history_view", None)
    if target == "history" and history_view is None:
        target = "live"

    if target == "history" and history_view is not None:
        binding.view_stack.setCurrentWidget(history_view)
        populate_panels_menu(binding.panels_menu, history_view.docks)
    else:
        binding.view_stack.setCurrentWidget(binding.live_page)
        populate_panels_menu(binding.panels_menu, binding.live_docks)

    binding.active_view = target
    window.sidebar_toggle.setVisible(target == "live")
    sync_view_toggle(binding.live_btn, binding.history_btn, target)
    return target


def apply_theme(window: "MainWindow", theme: str | None = None) -> str:
    """Switch the UMN Soft theme ('light' or 'dark') on ``window`` at runtime.

    Updates the application QSS stylesheet, card shadows, header toggle state,
    dock title bar icons, live pyqtgraph plot colours, and any registered child
    listeners (such as a mounted HistoryView) without restarting the window.
    """
    resolved = resolve_theme() if theme is None else normalize_theme(theme)
    palette = get_palette(resolved)

    app = QtWidgets.QApplication.instance()
    if app is not None:
        app.setStyle("Fusion")
        ui_font = choose_ui_font(9.2)
        app.setFont(ui_font)
        window.setFont(ui_font)
        app.setStyleSheet(build_stylesheet(palette))

    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    if binding is not None:
        binding.theme = resolved
        sync_theme_toggle(binding.light_btn, binding.dark_btn, resolved)
        sync_view_toggle(binding.live_btn, binding.history_btn, binding.active_view)
        current_unit = window.unit_combo.currentText() if hasattr(window, "unit_combo") else "Volts"
        sync_unit_toggle(binding.unit_volts_btn, binding.unit_moment_btn, current_unit)
        for card in binding.cards:
            effect = card.graphicsEffect()
            if isinstance(effect, QtWidgets.QGraphicsDropShadowEffect):
                effect.setColor(QtGui.QColor(*palette.shadow_rgba))
        binding.label_style["color"] = palette.axis_text

    refresh_dock_title_bars(window, palette.text_secondary, palette.dock_grip)

    if hasattr(window, "plot_panel") and isinstance(window.plot_panel, MultiAxisPlotWidget):
        unit = window.unit_combo.currentText() if hasattr(window, "unit_combo") else "Volts"
        window.plot_panel.set_unit(unit)
        window.plot_panel.apply_palette(palette)
    elif hasattr(window, "plot") and hasattr(window, "curve_x"):
        unit = window.unit_combo.currentText() if hasattr(window, "unit_combo") else "Volts"
        left_label = "Moment (emu)" if unit == "Moment" else "Voltage (V)"
        apply_plot_theme(
            window.plot,
            palette,
            curves=(window.curve_x, window.curve_y, window.curve_z),
            trace_width=2.3,
            left_label=left_label,
            bottom_label="Elapsed Time (s)",
            abs_axis=getattr(window, "_abs_axis", None),
        )

    if binding is not None:
        for listener in list(binding.listeners):
            listener(resolved)

    # Also propagate to any embedded HistoryView children automatically.
    for child in window.findChildren(QtWidgets.QWidget):
        setter = getattr(child, "_apply_embedded_theme", None)
        if callable(setter):
            setter(resolved)

    return resolved


def _wrap_dock_body(
    inner: QtWidgets.QWidget,
    *,
    object_name: str = "dockBody",
    scrollable: bool = True,
    min_height: int = 44,
    min_width: int = 220,
) -> QtWidgets.QFrame:
    body = QtWidgets.QFrame()
    body.setObjectName(object_name)
    body.setMinimumWidth(min_width)
    body.setMinimumHeight(min_height)
    lay = QtWidgets.QVBoxLayout(body)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)
    if scrollable:
        scroll = make_scroll_area(inner)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        scroll.setMinimumHeight(min_height)
        lay.addWidget(scroll)
    else:
        lay.addWidget(inner)
    return body


class _LivePlotBody(QtWidgets.QFrame):
    """Keep the numeric readouts in view as the splitter narrows."""

    def __init__(self):
        super().__init__()
        self.readouts = QtWidgets.QGridLayout()
        self._columns = 0

    def arrange_readouts(self):
        labels = [self.readouts.itemAt(i).widget() for i in range(self.readouts.count())]
        count = len(labels) - int(labels[-1].isHidden())
        available = self.width() // 210
        columns = count if available >= count else 2 if count == 4 and available >= 2 else 1
        if columns != self._columns:
            self._columns = columns
            for i, label in enumerate(labels):
                self.readouts.addWidget(label, i // columns, i % columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange_readouts()


def build_ui(window: "MainWindow", abs_axis: pg.AxisItem) -> DesignHooks:
    from ..history_sidebar import HistorySidebar, SidebarRail

    initial_theme = resolve_theme(getattr(window, "_initial_theme", None))
    palette = get_palette(initial_theme)

    lbl_style = create_core_widgets(
        window,
        abs_axis,
        trace_colors=palette.trace_colors,
        trace_width=2.3,
        plot_bg=palette.plot_bg,
        grid_alpha=palette.grid_alpha,
        axis_pen_color=palette.axis_pen,
        axis_text_color=palette.axis_text,
        label_style={"font-size": "11pt", "color": palette.axis_text},
        legend_bg=palette.legend_bg,
        legend_border=palette.legend_border,
        legend_text=palette.legend_text,
    )

    root = QtWidgets.QWidget()
    root.setObjectName("designRoot")
    window.setCentralWidget(root)

    root_layout = QtWidgets.QVBoxLayout(root)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(0)

    # ---------------- Unified Top Workspace Header Bar ----------------
    header_bar = QtWidgets.QFrame(root)
    header_bar.setObjectName("workspaceHeader")
    header_outer = QtWidgets.QVBoxLayout(header_bar)
    header_outer.setContentsMargins(0, 0, 0, 0)
    header_outer.setSpacing(0)

    gold_bar = QtWidgets.QFrame(header_bar)
    gold_bar.setObjectName("goldRule")
    gold_bar.setFixedHeight(3)
    header_outer.addWidget(gold_bar)

    header_row = QtWidgets.QHBoxLayout()
    header_row.setContentsMargins(14, 6, 14, 6)
    header_row.setSpacing(10)

    title = QtWidgets.QLabel("VRM Decay Logger", header_bar)
    title.setObjectName("title")
    subtitle = QtWidgets.QLabel(
        "Simulated 2G SQUID \u00b7 CSV under SIMULATED"
        if window._simulated
        else "Three-axis 2G SQUID live decay & CSV logger",
        header_bar,
    )
    subtitle.setObjectName("subtitle")
    subtitle.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)

    mode_badge = QtWidgets.QLabel("SIMULATED" if window._simulated else "LIVE", header_bar)
    mode_badge.setObjectName("modeBadgeSim" if window._simulated else "modeBadgeLive")
    mode_badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

    window.sidebar_toggle = QtWidgets.QPushButton("‹  Sessions", header_bar)
    window.sidebar_toggle.setObjectName("sidebarToggle")
    window.sidebar_toggle.setAccessibleName("Toggle session history sidebar")
    window.sidebar_toggle.setToolTip("Show or hide session history (Ctrl+B)")
    window.sidebar_toggle.setCheckable(True)
    window.sidebar_toggle.setChecked(True)
    header_row.addWidget(window.sidebar_toggle)
    header_row.addWidget(title)
    header_row.addWidget(mode_badge)
    header_row.addWidget(subtitle, 1)
    # Keep Stop available when a sidebar selection takes the operator to History.
    header_stop = QtWidgets.QPushButton("Stop")
    header_stop.setObjectName("dangerAction")
    header_stop.setAccessibleName("Stop acquisition")
    header_stop.clicked.connect(window.stop_btn.click)
    window.stop_btn.clicked.connect(lambda: header_stop.setEnabled(False))
    header_row.addWidget(header_stop)
    header_stop.hide()

    layout_btn, layout_menu, panels_menu, reset_layout_action = make_layout_menu_button(
        header_bar,
        on_reset=lambda: reset_active_layout(window),
    )

    div_layout = QtWidgets.QFrame(header_bar)
    div_layout.setObjectName("headerDivider")
    div_layout.setFixedSize(1, 18)

    view_toggle_frame, live_btn, history_btn = make_view_toggle(
        "live",
        lambda chosen: window.set_active_view(chosen),
        parent=header_bar,
    )

    div_theme = QtWidgets.QFrame(header_bar)
    div_theme.setObjectName("headerDivider")
    div_theme.setFixedSize(1, 18)

    toggle_frame, light_btn, dark_btn = make_theme_toggle(
        initial_theme,
        lambda chosen: apply_theme(window, chosen),
        parent=header_bar,
    )

    header_row.addWidget(layout_btn)
    header_row.addWidget(div_layout)
    header_row.addWidget(view_toggle_frame)
    header_row.addWidget(div_theme)
    header_row.addWidget(toggle_frame)
    header_outer.addLayout(header_row)
    root_layout.addWidget(header_bar)

    # ---------------- Workspace Stack (Live + History) ----------------
    view_stack = QtWidgets.QStackedWidget(root)
    root_layout.addWidget(view_stack, stretch=1)

    live_page = QtWidgets.QWidget(view_stack)
    live_page.setObjectName("livePage")
    live_outer = QtWidgets.QVBoxLayout(live_page)
    live_outer.setContentsMargins(8, 8, 8, 8)
    live_outer.setSpacing(6)

    splitter = window.history_splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal, live_page)
    sidebar = window.history_sidebar = HistorySidebar(initial_theme)
    splitter.addWidget(sidebar)
    live_dock_window = create_dock_host("liveDockHost", live_page)
    splitter.addWidget(live_dock_window)
    # Dragging the divider to the left edge collapses the sidebar; the live
    # workspace itself never collapses.
    splitter.setCollapsible(0, True)
    splitter.setCollapsible(1, False)
    splitter.setHandleWidth(6)
    splitter.setStretchFactor(1, 1)
    splitter.setSizes([sidebar.preferred_width, 1000])
    rail = window.history_sidebar_rail = sidebar.rail = SidebarRail(sidebar)
    rail.setVisible(False)
    live_row = QtWidgets.QHBoxLayout()
    live_row.setContentsMargins(0, 0, 0, 0)
    live_row.setSpacing(6)
    live_row.addWidget(rail)
    live_row.addWidget(splitter, stretch=1)
    live_outer.addLayout(live_row, stretch=1)

    def toggle_sidebar(opened: bool) -> None:
        sidebar.setVisible(opened)
        rail.setVisible(not opened)
        window.sidebar_toggle.setText("‹  Sessions" if opened else "›  Sessions")
        if opened:
            splitter.setSizes([sidebar.preferred_width, 1000])

    def remember_width(_pos, _index):
        width = splitter.sizes()[0]
        if width == 0:
            window.sidebar_toggle.setChecked(False)
        else:
            sidebar.preferred_width = width

    splitter.splitterMoved.connect(remember_width)
    window.sidebar_toggle.toggled.connect(toggle_sidebar)
    sidebar.collapse_requested.connect(lambda: window.sidebar_toggle.setChecked(False))
    rail.clicked.connect(lambda: window.sidebar_toggle.setChecked(True))

    def shortcut_toggle() -> None:
        if window.sidebar_toggle.isVisible():
            window.sidebar_toggle.toggle()

    window.sidebar_shortcut = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+B"), window)
    window.sidebar_shortcut.activated.connect(shortcut_toggle)

    # ---------------- Dock 1: Connection ----------------
    conn_inner = QtWidgets.QWidget()
    conn_inner.setObjectName("scrollHost")
    conn_lay = QtWidgets.QVBoxLayout(conn_inner)
    conn_lay.setContentsMargins(8, 5, 8, 5)
    conn_lay.setSpacing(4)

    port_row = QtWidgets.QHBoxLayout()
    port_row.setSpacing(6)
    port_row.addWidget(window.port_combo, stretch=1)
    port_row.addWidget(window.refresh_btn)
    port_row.addWidget(window.find_btn)
    conn_lay.addLayout(port_row)

    conn_btns = QtWidgets.QHBoxLayout()
    conn_btns.setSpacing(6)
    conn_btns.addWidget(window.connect_btn, stretch=1)
    conn_btns.addWidget(window.disconnect_btn, stretch=1)
    conn_lay.addLayout(conn_btns)

    conn_dock = make_dock_widget(
        "Connection",
        "dock_live_connection",
        _wrap_dock_body(conn_inner, min_height=54, min_width=360),
        live_dock_window,
        icon_color=palette.text_secondary,
        grip_color=palette.dock_grip,
    )

    # ---------------- Dock 2: Acquisition & Output ----------------
    acq_inner = QtWidgets.QWidget()
    acq_inner.setObjectName("scrollHost")
    acq_lay = QtWidgets.QVBoxLayout(acq_inner)
    acq_lay.setContentsMargins(8, 5, 8, 5)
    acq_lay.setSpacing(4)

    acq_grid = QtWidgets.QGridLayout()
    acq_grid.setHorizontalSpacing(5)
    acq_grid.setVerticalSpacing(2)
    for col, text in enumerate(("Interval", "Step Scale", "Units")):
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("fieldLabel")
        acq_grid.addWidget(lbl, 0, col)
    acq_grid.addWidget(window.interval_spin, 1, 0)
    acq_grid.addWidget(window.spacing_combo, 1, 1)
    acq_grid.addWidget(window.unit_combo, 1, 2)
    acq_grid.addWidget(window._make_field_label("Settle", window.read_delay_spin), 0, 3)
    acq_grid.addWidget(window.read_delay_spin, 1, 3)
    for spin in (window.interval_spin, window.read_delay_spin):
        spin.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        spin.setMinimumWidth(78)
    acq_grid.setColumnStretch(3, 1)
    acq_grid.setColumnStretch(0, 1)
    acq_grid.setColumnStretch(1, 1)
    acq_grid.setColumnStretch(2, 1)
    acq_lay.addLayout(acq_grid)

    csv_lbl = QtWidgets.QLabel("CSV Output Path")
    csv_lbl.setObjectName("fieldLabel")
    acq_lay.addWidget(csv_lbl)
    file_row = QtWidgets.QHBoxLayout()
    file_row.setSpacing(6)
    file_row.addWidget(window.file_edit, stretch=1)
    file_row.addWidget(window.browse_btn)
    acq_lay.addLayout(file_row)

    acq_dock = make_dock_widget(
        "Acquisition & Output",
        "dock_live_acquisition",
        _wrap_dock_body(acq_inner, min_height=64),
        live_dock_window,
        icon_color=palette.text_secondary,
        grip_color=palette.dock_grip,
    )

    # ---------------- Dock 3: Calibration ----------------
    cal_inner = QtWidgets.QWidget()
    cal_inner.setObjectName("scrollHost")
    cal_lay = QtWidgets.QVBoxLayout(cal_inner)
    cal_lay.setContentsMargins(8, 5, 8, 5)
    cal_lay.setSpacing(4)

    cal_grid = QtWidgets.QGridLayout()
    cal_grid.setHorizontalSpacing(6)
    cal_grid.setVerticalSpacing(2)
    for col, (text, spin) in enumerate(
        (("X Cal", window.cal_x), ("Y Cal", window.cal_y), ("Z Cal", window.cal_z))
    ):
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("fieldLabel")
        cal_grid.addWidget(lbl, 0, col)
        cal_grid.addWidget(spin, 1, col)
        cal_grid.setColumnStretch(col, 1)
    cal_lay.addLayout(cal_grid)

    rf_row = QtWidgets.QHBoxLayout()
    rf_row.setSpacing(8)
    rf_lbl = QtWidgets.QLabel("Range Factor")
    rf_lbl.setObjectName("fieldLabel")
    rf_row.addWidget(rf_lbl)
    rf_row.addWidget(window.range_fact_spin, stretch=1)
    cal_lay.addLayout(rf_row)

    ini_row = QtWidgets.QHBoxLayout()
    ini_row.setSpacing(6)
    ini_row.addWidget(window.ini_path_edit, stretch=1)
    ini_row.addWidget(window.load_ini_btn)
    cal_lay.addLayout(ini_row)

    cal_dock = make_dock_widget(
        "Calibration",
        "dock_live_calibration",
        _wrap_dock_body(cal_inner, min_height=68),
        live_dock_window,
        icon_color=palette.text_secondary,
        grip_color=palette.dock_grip,
    )

    # ---------------- Dock 4: Baseline & Run (Gold-tinted highlight) ----------------
    run_inner = QtWidgets.QWidget()
    run_inner.setObjectName("scrollHost")
    run_lay = QtWidgets.QVBoxLayout(run_inner)
    run_lay.setContentsMargins(8, 5, 8, 5)
    run_lay.setSpacing(4)

    base_hdr = QtWidgets.QHBoxLayout()
    base_lbl = QtWidgets.QLabel("Baseline Volts")
    base_lbl.setObjectName("fieldLabel")
    base_hdr.addWidget(base_lbl)
    base_hdr.addStretch()
    base_hdr.addWidget(window.baseline_btn)
    run_lay.addLayout(base_hdr)

    mono_small = choose_mono_font(8.5)
    base_row = QtWidgets.QHBoxLayout()
    base_row.setSpacing(5)
    for lbl in (window.baseline_x_label, window.baseline_y_label, window.baseline_z_label):
        lbl.setObjectName("baselinePill")
        lbl.setFont(mono_small)
        lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        base_row.addWidget(lbl)
    run_lay.addLayout(base_row)

    actions = QtWidgets.QHBoxLayout()
    actions.setSpacing(6)
    actions.addWidget(window.start_btn, stretch=2)
    actions.addWidget(window.stop_btn, stretch=1)
    run_lay.addLayout(actions)

    run_dock = make_dock_widget(
        "Baseline & Run",
        "dock_live_baseline_run",
        _wrap_dock_body(run_inner, object_name="dockBodyGold", min_height=64),
        live_dock_window,
        icon_color=palette.text_secondary,
        grip_color=palette.dock_grip,
    )

    # ---------------- Dock 5: Console ----------------
    console_inner = QtWidgets.QWidget()
    console_inner.setObjectName("scrollHost")
    console_lay = QtWidgets.QVBoxLayout(console_inner)
    console_lay.setContentsMargins(8, 7, 8, 8)
    console_lay.setSpacing(4)
    window.console_output.setMinimumHeight(48)
    console_lay.addWidget(window.console_output, stretch=1)

    console_dock = make_dock_widget(
        "Console",
        "dock_live_console",
        _wrap_dock_body(console_inner, scrollable=False, min_height=64),
        live_dock_window,
        icon_color=palette.text_secondary,
        grip_color=palette.dock_grip,
    )

    # ---------------- Dock 6: Live Plot ----------------
    unit_toggle_frame, unit_volts_btn, unit_moment_btn = make_unit_toggle(
        window.unit_combo.currentText() or "Volts",
        lambda chosen: window.set_display_unit(chosen),
    )
    sample_badge = QtWidgets.QLabel("0 samples")
    sample_badge.setObjectName("metaBadge")

    plot_body = _LivePlotBody()
    plot_body.setObjectName("dockBody")
    plot_body.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Expanding,
        QtWidgets.QSizePolicy.Policy.Expanding,
    )
    view_layout = QtWidgets.QVBoxLayout(plot_body)
    view_layout.setContentsMargins(12, 10, 12, 10)
    view_layout.setSpacing(8)

    mono_val = choose_mono_font(10.5)
    mono_val.setBold(True)
    value_row = plot_body.readouts
    value_row.setSpacing(8)
    window.value_total = QtWidgets.QLabel()
    for col, (lbl, obj_name) in enumerate((
        (window.value_x, "axisReadoutX"),
        (window.value_y, "axisReadoutY"),
        (window.value_z, "axisReadoutZ"),
        (window.value_total, "axisReadoutTotal"),
    )):
        lbl.setObjectName(obj_name)
        lbl.setFont(mono_val)
        lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft)
        lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        value_row.addWidget(lbl, 0, col)
    view_layout.addLayout(value_row)

    plot_panel = MultiAxisPlotWidget(
        palette,
        overlay_plot=window.plot,
        overlay_curves=(window.curve_x, window.curve_y, window.curve_z),
        overlay_abs_axis=window._abs_axis,
        overlay_left_label="Voltage (V)",
        unit_suffix="V",
        settings_key=PLOT_MODE_KEY_LIVE,
        persist_mode=bool(getattr(window, "_persist_layout", True)),
        handle_overlay_hover=False,
    )

    def _show_total(checked: bool) -> None:
        window.value_total.setVisible(checked)
        window.value_total.setText(plot_panel.total_readout())
        plot_body.arrange_readouts()

    plot_panel.total_btn.toggled.connect(_show_total)
    _show_total(plot_panel.total_btn.isChecked())

    # Keep the controls together without widening the dock title at 960 px
    # with the session sidebar open. Auto can appear without moving this row.
    plot_controls = QtWidgets.QHBoxLayout()
    plot_controls.setSpacing(6)
    plot_controls.addStretch()
    plot_controls.addWidget(plot_panel.total_btn)
    plot_controls.addWidget(plot_panel.mode_toggle_frame)
    plot_controls.addWidget(unit_toggle_frame)
    view_layout.addLayout(plot_controls)

    plot_frame = QtWidgets.QFrame()
    plot_frame.setObjectName("plotFrame")
    pf_lay = QtWidgets.QVBoxLayout(plot_frame)
    pf_lay.setContentsMargins(4, 4, 4, 4)
    pf_lay.addWidget(plot_panel)
    view_layout.addWidget(plot_frame, stretch=1)

    plot_dock = make_dock_widget(
        "Live 3-Axis VRM Decay",
        "dock_live_plot",
        plot_body,
        live_dock_window,
        icon_color=palette.text_secondary,
        grip_color=palette.dock_grip,
        extra_title_widgets=(plot_panel.auto_btn,),
    )

    # Let the title yield space before any readouts or plot controls clip.
    plot_title = plot_dock.titleBarWidget().title_label
    plot_title.setText("LIVE DECAY")
    plot_title.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
    plot_title.setToolTip(plot_dock.windowTitle())
    plot_dock.titleBarWidget().layout().setStretchFactor(plot_title, 10)
    live_docks = (conn_dock, acq_dock, cal_dock, run_dock, console_dock, plot_dock)
    _apply_default_live_layout(live_dock_window, live_docks)
    populate_panels_menu(panels_menu, live_docks)

    # Permanent status footer on live_page so status stays visible in any dock arrangement
    footer = QtWidgets.QHBoxLayout()
    footer.addWidget(window.status_label, 1)
    footer.addWidget(sample_badge)
    live_outer.addLayout(footer)
    view_stack.addWidget(live_page)

    window._view_stack = view_stack
    window._live_page = live_page
    window.live_dock_window = live_dock_window
    window.live_docks = live_docks
    window.layout_btn = layout_btn
    window.layout_menu = layout_menu
    window.panels_menu = panels_menu
    window.reset_layout_action = reset_layout_action
    window._umn_soft_binding = _ThemeBinding(
        theme=initial_theme,
        cards=(),
        light_btn=light_btn,
        dark_btn=dark_btn,
        live_btn=live_btn,
        history_btn=history_btn,
        unit_volts_btn=unit_volts_btn,
        unit_moment_btn=unit_moment_btn,
        layout_btn=layout_btn,
        layout_menu=layout_menu,
        panels_menu=panels_menu,
        reset_layout_action=reset_layout_action,
        view_stack=view_stack,
        live_page=live_page,
        live_dock_window=live_dock_window,
        live_docks=live_docks,
        label_style=lbl_style,
        listeners=[],
    )
    window.view_toggle_live_btn = live_btn
    window.view_toggle_history_btn = history_btn
    window.theme_toggle_light_btn = light_btn
    window.theme_toggle_dark_btn = dark_btn
    window.unit_toggle_frame = unit_toggle_frame
    window.unit_toggle_volts_btn = unit_volts_btn
    window.unit_toggle_moment_btn = unit_moment_btn
    window.unit_toggle_group = unit_volts_btn.group()
    window.plot_panel = plot_panel
    window.plot_x = plot_panel.plot_x
    window.plot_y = plot_panel.plot_y
    window.plot_z = plot_panel.plot_z
    window.plot_mode_separate_btn = plot_panel.separate_btn
    window.plot_mode_overlay_btn = plot_panel.overlay_btn
    window.plot_auto_btn = plot_panel.auto_btn
    window.apply_umn_theme = lambda chosen: apply_theme(window, chosen)
    window.reset_live_layout = lambda: reset_live_layout(window)
    window.reset_active_layout = lambda: reset_active_layout(window)
    window.save_workspace_layout = lambda settings=None: save_workspace_layout(window, settings=settings)
    window.restore_workspace_layout = lambda settings=None: restore_workspace_layout(window, settings=settings)

    sample_count = [0]

    def _on_sample(t: float, _x: float, _y: float, _z: float, _unit: str) -> None:
        sample_count[0] += 1
        sample_badge.setText(f"{sample_count[0]} samples \u00b7 {t:.1f} s")

    def _on_series_changed(times, xs, ys, zs, _unit, reset_view) -> None:
        plot_panel.set_data(times, xs, ys, zs, reset_view=reset_view)
        if plot_panel.total_btn.isChecked():
            window.value_total.setText(plot_panel.total_readout())

    def _on_units(unit: str) -> None:
        plot_panel.set_unit(unit)
        sync_unit_toggle(unit_volts_btn, unit_moment_btn, unit)

    def _on_logging(active: bool) -> None:
        header_stop.setVisible(active)
        header_stop.setEnabled(active)

    def _on_reset() -> None:
        sample_count[0] = 0
        sample_badge.setText("0 samples")
        plot_panel.clear()

    return DesignHooks(
        plot_label_style=lbl_style,
        on_sample=_on_sample,
        on_units_changed=_on_units,
        on_reset_plot=_on_reset,
        on_logging_state_changed=_on_logging,
        on_series_changed=_on_series_changed,
    )


def apply_style(window: "MainWindow") -> None:
    binding: _ThemeBinding | None = getattr(window, "_umn_soft_binding", None)
    theme = binding.theme if binding is not None else resolve_theme(getattr(window, "_initial_theme", None))
    apply_theme(window, theme)
