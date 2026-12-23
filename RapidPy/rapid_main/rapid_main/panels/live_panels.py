"""Live Measure's panels: drag one by its title, resize at any gap, and find them the same next time."""
from __future__ import annotations

import json

from PySide6 import QtCore, QtWidgets

from rapidpy_common.tiling import TILE_MIME, Split, TilingCanvas, leaves

SETTINGS_KEY = 'ui/live_measure_panels'


def _stack(orientation: str, *parts) -> dict:
    """One row or column; ``parts`` are (share, panel key or nested stack)."""
    return {'split': orientation, 'ratios': [share for share, _ in parts],
            'children': [{'leaf': part} if isinstance(part, str) else part for _, part in parts]}


# VB6's three columns. A panel never gets less than its text needs, so small shares go to
# panels of fixed height and the plots take the rest.
DEFAULT = _stack(
    'h',
    (.34, _stack('v', (.19, 'live_sample'), (.36, 'live_readings'), (.25, 'live_result'), (.20, 'live_holder'))),
    (.33, _stack('v', (.57, 'live_equal_area'), (.43, 'live_moment'))),
    (.33, _stack('v', (.40, 'live_zijderveld'), (.21, 'live_positions'), (.08, 'live_change'), (.31, 'live_results'))),
)

_STYLE = """
QSplitter#tilingSplit, QSplitter#tilingSplit::handle { background: transparent; border: none; }
QSplitter#tilingSplit::handle:hover { background: rgba(122, 2, 25, 60); border-radius: 3px; }
QFrame#tile, QFrame#tile[active="true"] {
    background: rgba(255, 253, 250, 205); border: 1px solid rgba(122, 2, 25, 30); border-radius: 12px;
}
QFrame#tile QWidget#tileHeader, QFrame#tile[active="true"] QWidget#tileHeader {
    background: transparent; border: none;
}
QFrame#tile QLabel#tileTitle, QFrame#tile[active="true"] QLabel#tileTitle {
    color: #7A0219; font-size: 11px; font-weight: 700; background: transparent;
}
"""


class LivePanels(TilingCanvas):
    """A page's own panels. They fill the page and are never closed, so nothing can go missing."""

    def __init__(self) -> None:
        super().__init__(workspaces=1, gap=8)
        self._settings = None
        self._layout.setContentsMargins(12, 2, 12, 8)
        self.setStyleSheet(_STYLE)
        self._save_later = QtCore.QTimer(self)
        self._save_later.setSingleShot(True)
        self._save_later.setInterval(400)
        self._save_later.timeout.connect(self.save)

    def add(self, key: str, title: str) -> QtWidgets.QVBoxLayout:
        """A new panel's layout. Its smallest size is what its contents need."""
        body = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(body)
        column.setContentsMargins(12, 0, 12, 10)
        column.setSpacing(6)
        frame = self.register(key, body, title, closable=False, scroll=False).frame
        frame.header.setToolTip('Drag to move this panel. Double-click to enlarge it.')
        frame.header.layout().setContentsMargins(12, 3, 6, 2)
        frame.monocle_button.setToolTip('Enlarge this panel, or put it back')
        return column

    def title(self, key: str) -> QtWidgets.QLabel:
        return self.frame(key).title_label

    # Arrangement ---------------------------------------------------------------
    def reset(self) -> None:
        self.set_layout({1: DEFAULT}, focus={1: 'live_readings'})

    def use_settings(self, settings) -> None:
        """Bring back the operator's arrangement, and keep it from now on."""
        self._settings = settings
        saved = settings.value(SETTINGS_KEY)
        if not saved:
            return
        if not self.restore_state(str(saved)) or sorted(leaves(self.tree())) != sorted(self.registered_keys()):
            self.reset()  # unreadable, or from a version with other panels

    def save(self) -> None:
        self._save_later.stop()
        if self._settings is None:
            return
        state = self.save_state()
        state['monocle'] = []  # an enlarged panel hides the others, so it isn't kept
        if self.tree().to_dict() == DEFAULT:
            self._settings.remove(SETTINGS_KEY)
        else:
            self._settings.setValue(SETTINGS_KEY, json.dumps(state))

    # Fitting -------------------------------------------------------------------
    def minimumSizeHint(self) -> QtCore.QSize:
        return self._layout.totalMinimumSize()  # the page scrolls when the window is smaller than this

    def fit(self) -> None:
        """Give every split its shares of the present size, outermost first."""
        self._layout.activate()
        for splitter in reversed(self._splitters):
            node = self._split_nodes[id(splitter)]
            length = splitter.width() if splitter.orientation() == QtCore.Qt.Orientation.Horizontal else splitter.height()
            room = max(1, length - splitter.handleWidth() * (splitter.count() - 1))
            splitter.setSizes([max(1, round(share * room)) for share in node.ratios])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit()

    def _rebuild_tree(self) -> None:
        super()._rebuild_tree()
        self.updateGeometry()
        self.fit()
        self._save_later.start()

    def _set_focus_key(self, key) -> None:
        super()._set_focus_key(key)
        for spec in self._specs.values():
            spec.frame.set_active(False)  # one page: no panel needs a ring around it

    def _capture_ratios(self, splitter: QtWidgets.QSplitter, node: Split) -> None:
        super()._capture_ratios(splitter, node)
        self._save_later.start()

    # The main workspace is a canvas too: leave its panels' drags to it ---------
    def _is_mine(self, event) -> bool:
        data = event.mimeData()
        if data.hasFormat(TILE_MIME) and bytes(data.data(TILE_MIME)).decode('utf-8', 'replace') in self._specs:
            return True
        event.ignore()
        return False

    def dragEnterEvent(self, event) -> None:
        if self._is_mine(event):
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if self._is_mine(event):
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if self._is_mine(event):
            super().dropEvent(event)
