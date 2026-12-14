"""Reusable UMN Soft dock widgets, title bars, layout menu, and QSettings persistence."""

from __future__ import annotations

from typing import Callable, Sequence

from PySide6 import QtCore, QtGui, QtWidgets

SETTINGS_ORG: str = "RapidPy"
SETTINGS_APP: str = "VRM Logger"
LAYOUT_VERSION: int = 1

LAYOUT_KEY_VERSION: str = "layout/umn_soft/version"
LAYOUT_KEY_LIVE: str = "layout/umn_soft/live"
LAYOUT_SIDEBAR_OPEN = "layout/umn_soft/history_sidebar_open"
LAYOUT_SIDEBAR_WIDTH = "layout/umn_soft/history_sidebar_width"
LAYOUT_KEY_LIVE_VERSION: str = "layout/umn_soft/live_version"
LAYOUT_KEY_HISTORY: str = "layout/umn_soft/history"
LAYOUT_KEY_HISTORY_VERSION: str = "layout/umn_soft/history_version"
LAYOUT_KEY_GEOMETRY: str = "layout/umn_soft/geometry"
LAYOUT_KEY_HISTORY_GEOMETRY: str = "layout/umn_soft/history_geometry"
PLOT_MODE_KEY_LIVE: str = "plot/umn_soft/live_mode"
PLOT_MODE_KEY_HISTORY: str = "plot/umn_soft/history_mode"


def make_layout_settings() -> QtCore.QSettings:
    """Return the QSettings store used for UMN Soft dock layouts."""
    return QtCore.QSettings(SETTINGS_ORG, SETTINGS_APP)


def _to_byte_array(value: object) -> QtCore.QByteArray:
    if isinstance(value, QtCore.QByteArray):
        return value
    if isinstance(value, (bytes, bytearray)):
        return QtCore.QByteArray(bytes(value))
    return QtCore.QByteArray()


def _parse_version(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def save_dock_layout(
    dock_window: QtWidgets.QMainWindow,
    state_key: str,
    version_key: str,
    *,
    settings: QtCore.QSettings | None = None,
    geometry_widget: QtWidgets.QWidget | None = None,
    geometry_key: str | None = None,
    version: int = LAYOUT_VERSION,
) -> None:
    """Persist dock layout state, version, and optional window geometry."""
    store = settings if settings is not None else make_layout_settings()
    store.setValue(LAYOUT_KEY_VERSION, int(version))
    store.setValue(version_key, int(version))
    store.setValue(state_key, dock_window.saveState(int(version)))
    if geometry_widget is not None and geometry_key:
        store.setValue(geometry_key, geometry_widget.saveGeometry())
    store.sync()


def restore_dock_layout(
    dock_window: QtWidgets.QMainWindow,
    state_key: str,
    version_key: str,
    *,
    settings: QtCore.QSettings | None = None,
    geometry_widget: QtWidgets.QWidget | None = None,
    geometry_key: str | None = None,
    version: int = LAYOUT_VERSION,
) -> bool:
    """Restore dock layout state if the stored layout version matches ``version``.

    Discards stale state when the stored version is missing or mismatched.
    """
    store = settings if settings is not None else make_layout_settings()

    overall_ver = _parse_version(store.value(LAYOUT_KEY_VERSION)) if store.contains(LAYOUT_KEY_VERSION) else version
    stored_ver = _parse_version(store.value(version_key)) if store.contains(version_key) else None

    if stored_ver != version or overall_ver != version:
        # Discard stale state for this view so future startups stay clean.
        discarded = False
        for key in (state_key, version_key, geometry_key):
            if key and store.contains(key):
                store.remove(key)
                discarded = True
        if discarded:
            store.sync()
        return False

    state = _to_byte_array(store.value(state_key))
    if state.isEmpty():
        return False

    if geometry_widget is not None and geometry_key and store.contains(geometry_key):
        geom = _to_byte_array(store.value(geometry_key))
        if not geom.isEmpty():
            geometry_widget.restoreGeometry(geom)

    restored = dock_window.restoreState(state, int(version))
    if not restored:
        store.remove(state_key)
        store.remove(version_key)
        store.sync()
    return restored


def _draw_float_icon(color: str, *, floating: bool = False) -> QtGui.QIcon:
    pix = QtGui.QPixmap(14, 14)
    pix.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pix)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    pen = QtGui.QPen(QtGui.QColor(color), 1.35)
    painter.setPen(pen)
    if floating:
        # Dock-back icon: outer frame + inward bottom-left square
        painter.drawRect(QtCore.QRectF(2.0, 2.0, 10.0, 10.0))
        painter.fillRect(QtCore.QRectF(3.5, 6.5, 4.5, 4.0), QtGui.QColor(color))
    else:
        # Float icon: two overlapping window rectangles
        painter.drawRect(QtCore.QRectF(4.5, 2.0, 7.5, 7.0))
        painter.drawLine(QtCore.QPointF(4.5, 4.0), QtCore.QPointF(12.0, 4.0))
        painter.drawLine(QtCore.QPointF(2.0, 5.0), QtCore.QPointF(2.0, 12.0))
        painter.drawLine(QtCore.QPointF(2.0, 12.0), QtCore.QPointF(9.5, 12.0))
        painter.drawLine(QtCore.QPointF(9.5, 12.0), QtCore.QPointF(9.5, 9.5))
    painter.end()
    return QtGui.QIcon(pix)


def _draw_close_icon(color: str) -> QtGui.QIcon:
    pix = QtGui.QPixmap(14, 14)
    pix.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pix)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    pen = QtGui.QPen(QtGui.QColor(color), 1.5, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(QtCore.QPointF(3.2, 3.2), QtCore.QPointF(10.8, 10.8))
    painter.drawLine(QtCore.QPointF(10.8, 3.2), QtCore.QPointF(3.2, 10.8))
    painter.end()
    return QtGui.QIcon(pix)


class _DockGrip(QtWidgets.QWidget):
    """Subtle 2x3 grip indicator showing that a dock title bar can be dragged."""

    def __init__(self, color: str = "#8C807A", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QtGui.QColor(color)
        self.setFixedSize(10, 14)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_color(self, color: str) -> None:
        self._color = QtGui.QColor(color)
        self.update()

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        for col_x in (2.0, 6.0):
            for row_y in (2.5, 6.2, 9.9):
                painter.drawEllipse(QtCore.QRectF(col_x, row_y, 2.0, 2.0))
        painter.end()


class UmnDockTitleBar(QtWidgets.QFrame):
    """Themed UMN Soft dock title bar with drag grip, optional extras, float, and hide buttons."""

    def __init__(
        self,
        dock: QtWidgets.QDockWidget,
        title: str,
        *,
        icon_color: str = "#5C5450",
        grip_color: str = "#9E8E85",
        extra_widgets: Sequence[QtWidgets.QWidget] = (),
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent or dock)
        self._dock = dock
        self._icon_color = icon_color
        self.setObjectName("dockTitleBar")
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 6, 3)
        lay.setSpacing(6)

        self._grip = _DockGrip(grip_color, self)
        lay.addWidget(self._grip)

        self.title_label = QtWidgets.QLabel(title.upper(), self)
        self.title_label.setObjectName("dockTitleLabel")
        self.title_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.title_label)

        lay.addStretch(1)

        for widget in extra_widgets:
            widget.setParent(self)
            lay.addWidget(widget)

        self.float_btn = QtWidgets.QToolButton(self)
        self.float_btn.setObjectName("dockTitleBtn")
        self.float_btn.setFixedSize(20, 20)
        self.float_btn.setIconSize(QtCore.QSize(12, 12))
        self.float_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.float_btn.setToolTip("Float or dock panel")
        self.float_btn.clicked.connect(self._toggle_floating)
        lay.addWidget(self.float_btn)

        self.close_btn = QtWidgets.QToolButton(self)
        self.close_btn.setObjectName("dockTitleBtn")
        self.close_btn.setFixedSize(20, 20)
        self.close_btn.setIconSize(QtCore.QSize(12, 12))
        self.close_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip("Hide panel (restore from Layout > Panels)")
        self.close_btn.clicked.connect(dock.hide)
        lay.addWidget(self.close_btn)

        dock.topLevelChanged.connect(self._on_top_level_changed)
        self.apply_colors(icon_color, grip_color)

    def _toggle_floating(self) -> None:
        self._dock.setFloating(not self._dock.isFloating())

    def _on_top_level_changed(self, floating: bool) -> None:
        self.float_btn.setIcon(_draw_float_icon(self._icon_color, floating=floating))
        self.float_btn.setToolTip("Dock panel" if floating else "Float panel")

    def apply_colors(self, icon_color: str, grip_color: str) -> None:
        self._icon_color = icon_color
        self._grip.set_color(grip_color)
        self.float_btn.setIcon(_draw_float_icon(icon_color, floating=self._dock.isFloating()))
        self.close_btn.setIcon(_draw_close_icon(icon_color))


def create_dock_host(
    object_name: str,
    parent: QtWidgets.QWidget | None = None,
) -> QtWidgets.QMainWindow:
    """Create an embedded QMainWindow configured for full nested/tabbed dock layouts."""
    host = QtWidgets.QMainWindow(parent)
    host.setObjectName(object_name)
    host.setWindowFlags(QtCore.Qt.WindowType.Widget)
    host.setCentralWidget(None)
    host.setDockNestingEnabled(True)
    host.setDockOptions(
        QtWidgets.QMainWindow.DockOption.AllowNestedDocks
        | QtWidgets.QMainWindow.DockOption.AllowTabbedDocks
        | QtWidgets.QMainWindow.DockOption.AnimatedDocks
    )
    host.setTabPosition(
        QtCore.Qt.DockWidgetArea.AllDockWidgetAreas,
        QtWidgets.QTabWidget.TabPosition.North,
    )
    return host


def make_dock_widget(
    title: str,
    object_name: str,
    content: QtWidgets.QWidget,
    parent: QtWidgets.QWidget,
    *,
    icon_color: str = "#5C5450",
    grip_color: str = "#9E8E85",
    extra_title_widgets: Sequence[QtWidgets.QWidget] = (),
) -> QtWidgets.QDockWidget:
    """Create a movable, floatable, hideable QDockWidget with a UMN Soft title bar."""
    dock = QtWidgets.QDockWidget(title, parent)
    dock.setObjectName(object_name)
    dock.setAllowedAreas(QtCore.Qt.DockWidgetArea.AllDockWidgetAreas)
    dock.setFeatures(
        QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetMovable
        | QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetFloatable
        | QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetClosable
    )
    title_bar = UmnDockTitleBar(
        dock,
        title,
        icon_color=icon_color,
        grip_color=grip_color,
        extra_widgets=extra_title_widgets,
        parent=dock,
    )
    dock.setTitleBarWidget(title_bar)
    dock.setWidget(content)
    return dock


def refresh_dock_title_bars(
    root: QtWidgets.QWidget,
    icon_color: str,
    grip_color: str,
) -> None:
    """Re-tint all UmnDockTitleBar icons and grips beneath ``root``."""
    for bar in root.findChildren(UmnDockTitleBar):
        bar.apply_colors(icon_color, grip_color)


def make_layout_menu_button(
    parent: QtWidgets.QWidget,
    *,
    docks: Sequence[QtWidgets.QDockWidget] = (),
    on_reset: Callable[[], None] | None = None,
) -> tuple[QtWidgets.QPushButton, QtWidgets.QMenu, QtWidgets.QMenu, QtGui.QAction]:
    """Create a header 'Layout' dropdown button with a 'Panels' submenu and 'Reset layout'."""
    btn = QtWidgets.QPushButton("Layout", parent)
    btn.setObjectName("layoutMenuBtn")
    btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    btn.setToolTip("Show/hide panels or reset the panel layout to defaults")

    menu = QtWidgets.QMenu(btn)
    menu.setObjectName("layoutMenu")
    panels_menu = menu.addMenu("Panels")
    panels_menu.setObjectName("panelsSubmenu")
    menu.addSeparator()
    reset_action = menu.addAction("Reset layout")
    if on_reset is not None:
        reset_action.triggered.connect(on_reset)

    populate_panels_menu(panels_menu, docks)
    btn.setMenu(menu)
    return btn, menu, panels_menu, reset_action


def populate_panels_menu(
    panels_menu: QtWidgets.QMenu,
    docks: Sequence[QtWidgets.QDockWidget],
) -> None:
    """Populate a 'Panels' submenu with each dock's synchronized toggleViewAction()."""
    panels_menu.clear()
    for dock in docks:
        panels_menu.addAction(dock.toggleViewAction())


__all__ = [
    "LAYOUT_KEY_GEOMETRY",
    "LAYOUT_KEY_HISTORY",
    "LAYOUT_KEY_HISTORY_GEOMETRY",
    "LAYOUT_KEY_HISTORY_VERSION",
    "LAYOUT_KEY_LIVE",
    "LAYOUT_KEY_LIVE_VERSION",
    "LAYOUT_KEY_VERSION",
    "LAYOUT_VERSION",
    "PLOT_MODE_KEY_HISTORY",
    "PLOT_MODE_KEY_LIVE",
    "SETTINGS_APP",
    "SETTINGS_ORG",
    "UmnDockTitleBar",
    "create_dock_host",
    "make_dock_widget",
    "make_layout_menu_button",
    "make_layout_settings",
    "populate_panels_menu",
    "refresh_dock_title_bars",
    "restore_dock_layout",
    "save_dock_layout",
]
