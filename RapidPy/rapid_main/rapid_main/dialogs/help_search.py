"""Type to find any command, setting, calibration, VB6 form or guide section, and open it."""
from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import logging
from pathlib import Path
import re
import sys
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets
import shiboken6

from rapid_main.dialogs.transition_help import TRANSITION_ENTRIES

logger = logging.getLogger(__name__)

#: Words operators use, and the words RAPID's own labels use for the same thing.
SYNONYMS = {
    'gauge': 'pressure', 'pump': 'vacuum', 'lift': 'motors', 'motor': 'motors', 'elevator': 'lift',
    'height': 'lift', 'github': 'sync', 'backup': 'sync', 'upload': 'sync', 'signin': 'log', 'login': 'log',
    'password': 'log', 'user': 'operator', 'com': 'port', 'serial': 'port', 'demag': 'af', 'magnetometer': 'squid',
    'camera': 'webcam', 'tray': 'changer', 'cup': 'tray', 'email': 'notifications', 'error': 'log', 'phone': 'companion',
    'plot': 'viewer', 'graph': 'viewer', 'home': 'homing', 'rock': 'specimen', 'chip': 'height',
}
KIND_ORDER = {'Command': 0, 'Calibration': 1, 'Setting': 2, 'Panel': 3, 'VB6': 4, 'Guide': 5}
LIMIT = 40


@dataclass(frozen=True)
class SearchEntry:
    title: str
    kind: str
    where: str
    open: Callable[[], None] = field(compare=False)
    words: str = ''
    enabled: bool = True


def tokens(text):
    return re.findall(r'[a-z0-9°]+', text.casefold())


def clean(text):
    """A label without its mnemonic, shortcut or trailing colon."""
    text = text.split('\t')[0].replace('&&', '\0').replace('&', '').replace('\0', '&')
    return ' '.join(text.split()).rstrip(':').strip()


def score(query, entry):
    """Higher is better, 0 is no match. Every typed word must match somewhere."""
    title, rest = tokens(entry.title), tokens(f'{entry.where} {entry.words}')
    total = 0.
    for word in query:
        best = 0.
        for alternative, weight in ((word, 1.), (SYNONYMS.get(word), .45)):
            if not alternative:
                continue
            if alternative in title:
                best = max(best, 10 * weight)
            elif any(part.startswith(alternative) for part in title):
                best = max(best, 7 * weight)
            elif alternative in rest or any(part.startswith(alternative) for part in rest):
                best = max(best, 3 * weight)
            elif len(alternative) > 2 and any(alternative in part for part in (*title, *rest)):
                best = max(best, 1.5 * weight)
        if not best:
            return 0.
        total += best
    if title[:len(query)] == query:
        total += 6
    return total + 4 * len(query) / max(len(title), len(query)) - .3 * KIND_ORDER.get(entry.kind, 5)


def find(text, entries, limit=LIMIT):
    query = tokens(text)
    if not query:
        return []
    ranked = sorted(((score(query, entry), -index, entry) for index, entry in enumerate(entries)),
                    key=lambda item: item[:2], reverse=True)
    found = [entry for value, _, entry in ranked if value > 0]
    if not found:
        known = sorted({word for entry in entries for word in tokens(f'{entry.title} {entry.words}')} | set(SYNONYMS))
        fixed = [word if word in known else (difflib.get_close_matches(word, known, 1, .72) or [word])[0]
                 for word in query]
        if fixed != query:
            return find(' '.join(fixed), entries, limit)
    return found[:limit]


# ── What can be found ────────────────────────────────────────────────────────

def menu_entries(menubar, *, show_only=('Flow',)):
    """Every menu command. ``show_only`` menus are opened, never run, from a search."""
    entries = []
    # Not QAction.menu(): its wrapper can outlive its use and invalidate the app's own menu object.
    menus = [(menu.menuAction(), menu) for menu in menubar.findChildren(QtWidgets.QMenu)]

    def submenu(action):
        return next((menu for owner, menu in menus if owner is action or owner == action), None)

    def walk(menu, path, root):
        for action in menu.actions():
            title = clean(action.text())
            if action.isSeparator() or not title or not action.isVisible():
                continue
            below = submenu(action)
            if below is not None:
                walk(below, (*path, title), root)
                continue
            if path[0] in show_only:
                run = lambda root=root, action=action: _pop_up(root, action)
            else:
                run = action.trigger
            tip = action.toolTip()
            entries.append(SearchEntry(title, 'Command', ' → '.join(path), run,
                                       '' if clean(tip) == title else tip, action.isEnabled()))

    for action in menubar.actions():
        top = submenu(action)
        if top is not None:
            walk(top, (clean(action.text()),), top)
    return entries


def _pop_up(menu, action):
    menu.popup(QtGui.QCursor.pos())
    menu.setActiveAction(action)


def reveal(widget, page):
    """Turn to the tab holding ``widget``, scroll to it and give it a brief outline."""
    if not shiboken6.isValid(widget):
        return
    child, parent = widget, widget.parentWidget()
    while parent is not None and child is not page:
        if isinstance(parent, QtWidgets.QStackedWidget):
            tabs = parent.parentWidget()
            if isinstance(tabs, QtWidgets.QTabWidget):
                tabs.setCurrentWidget(child)
        child, parent = parent, parent.parentWidget()

    def show():
        if not shiboken6.isValid(widget):
            return
        above = widget.parentWidget()
        while above is not None and above is not page:
            if isinstance(above, QtWidgets.QScrollArea):
                above.ensureWidgetVisible(widget, 40, 80)
            above = above.parentWidget()
        widget.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        frame = QtWidgets.QFrame(widget.parentWidget())
        frame.setObjectName('searchHighlight')
        frame.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        frame.setStyleSheet('#searchHighlight { border: 3px solid #257de0; border-radius: 6px; background: transparent; }')
        frame.setGeometry(widget.geometry().adjusted(-5, -5, 5, 5))
        frame.show()
        frame.raise_()
        QtCore.QTimer.singleShot(2500, frame, frame.deleteLater)

    QtCore.QTimer.singleShot(0, widget, show)


def _reachable(widget, page):
    """Whether only an unselected tab hides the widget."""
    while widget is not None and widget is not page:
        parent = widget.parentWidget()
        if widget.isHidden() and not isinstance(parent, QtWidgets.QStackedWidget):
            return False
        widget = parent
    return widget is page


def _tab_name(widget, page):
    while widget is not None and widget is not page:
        parent = widget.parentWidget()
        if isinstance(parent, QtWidgets.QStackedWidget) and isinstance(parent.parentWidget(), QtWidgets.QTabWidget):
            tabs = parent.parentWidget()
            return clean(tabs.tabText(tabs.indexOf(widget)))
        widget = parent
    return ''


def panel_entries(page, name, go, *, kind='Panel'):
    """The labelled fields, buttons and group boxes of one panel. Opening one never presses it."""
    seen, entries = set(), []

    def add(title, widget, words=''):
        title = clean(title)
        where = ' → '.join(filter(None, (name, _tab_name(widget, page))))
        if len(title) < 2 or len(title) > 90 or (title, where) in seen or not _reachable(widget, page):
            return
        seen.add((title, where))

        def show():
            go()
            reveal(widget, page)

        entries.append(SearchEntry(title, kind, where, show, words))

    for form in page.findChildren(QtWidgets.QFormLayout):
        for row in range(form.rowCount()):
            label = form.itemAt(row, QtWidgets.QFormLayout.ItemRole.LabelRole)
            value = form.itemAt(row, QtWidgets.QFormLayout.ItemRole.FieldRole)
            label = label.widget() if label is not None else None
            widget = value.widget() if value is not None else None
            if isinstance(label, QtWidgets.QLabel) and widget is not None:
                add(label.text(), widget, widget.toolTip())
    for box in page.findChildren(QtWidgets.QGroupBox):
        add(box.title(), box)
    for button in page.findChildren(QtWidgets.QAbstractButton):
        if button.text() and not isinstance(button.parentWidget(), (QtWidgets.QTabBar, QtWidgets.QAbstractItemView)):
            add(button.text(), button, button.toolTip())
    return entries


def vb6_entries(open_destination):
    return [SearchEntry(entry.rapidpy, 'VB6', f'was {entry.vb6}', lambda key=entry.destination: open_destination(key),
                        entry.task) for entry in TRANSITION_ENTRIES]


def guide_path():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / 'OperatorGuide.md'
    return Path(__file__).resolve().parents[4] / 'docs' / 'rapid-main-portable-release.md'


def guide_sections(path):
    """The guide's headings, each with its own text."""
    try:
        text = path.read_text(encoding='utf-8-sig')
    except OSError as exc:
        logger.warning('Could not read the operator guide: %s', exc)
        return []
    sections, title, lines, fenced = [], '', [], False
    for line in text.splitlines():
        fenced ^= line.startswith('```')
        heading = None if fenced else re.match(r'#{1,6}\s+(.+?)\s*$', line)
        if heading:
            if title and any(map(str.strip, lines)):
                sections.append((title, '\n'.join(lines).strip()))
            title, lines = heading[1], []
        else:
            lines.append(line)
    if title and any(map(str.strip, lines)):
        sections.append((title, '\n'.join(lines).strip()))
    return sections


def guide_entries(show, path=None):
    return [SearchEntry(title, 'Guide', 'Operator guide', lambda title=title, body=body: show(title, body), body)
            for title, body in guide_sections(path or guide_path())]


class GuideSection(QtWidgets.QDialog):
    def __init__(self, title, body, parent=None):
        super().__init__(parent)
        self.setObjectName('glassDialog')
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(title)
        self.resize(720, 560)
        layout = QtWidgets.QVBoxLayout(self)
        view = QtWidgets.QTextBrowser()
        view.setOpenExternalLinks(True)
        view.setMarkdown(f'## {title}\n\n{body}')
        view.setAccessibleName(f'Operator guide: {title}')
        layout.addWidget(view)


# ── The search window ────────────────────────────────────────────────────────

class HelpSearchDialog(QtWidgets.QDialog):
    SUGGESTIONS = ('Tray Survey…', 'SQUID Height Survey…', 'Load SAM File…', 'DC Motors', 'Vacuum', 'Data Sync…',
                   'Webcam Monitor', 'Quick Start')

    def __init__(self, parent, entries, text=''):
        super().__init__(parent)
        self.setObjectName('glassDialog')
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle('Search RAPID')
        self.resize(680, 520)
        self._entries, self._shown = list(entries), []
        layout = QtWidgets.QVBoxLayout(self)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText('Search commands, settings, calibrations, VB6 forms and the guide')
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName('Search RAPID')
        self.search.setMinimumHeight(38)
        self.list = QtWidgets.QListWidget()
        self.list.setAccessibleName('Search results')
        self.list.setAlternatingRowColors(False)
        self.list.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        for widget in (self.search, self.list, self.note):
            layout.addWidget(widget)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self.open_current)
        self.search.installEventFilter(self)
        self.list.itemClicked.connect(lambda _item: self.open_current())
        self.list.itemActivated.connect(lambda _item: self.open_current())
        self.search.setText(text)
        self._filter(text)
        self.search.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        # Focus can select the text, and then the next key would replace what was typed in the menu.
        QtCore.QTimer.singleShot(0, self.search, lambda: self.search.setCursorPosition(len(self.search.text())))

    def _filter(self, text):
        if text.strip():
            self._shown = find(text, self._entries)
            self.note.setText('Enter opens the selected result. Settings and buttons are shown, never pressed.'
                              if self._shown else f'Nothing in RAPID matches “{text.strip()}”. Try another word.')
        else:
            by_title = {entry.title: entry for entry in reversed(self._entries) if entry.kind == 'Command'}
            self._shown = [by_title[title] for title in self.SUGGESTIONS if title in by_title]
            self.note.setText('Start typing, for example “vacuum gauge”, “COM port” or “frmMeasure”.')
        self.list.clear()
        for entry in self._shown:
            item = QtWidgets.QListWidgetItem(f'{entry.title}\n{entry.kind} · {entry.where}'
                                             + ('' if entry.enabled else ' · not available now'))
            item.setSizeHint(QtCore.QSize(0, 2 * self.list.fontMetrics().height() + 14))
            if not entry.enabled:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEnabled)
            self.list.addItem(item)
        first = next((row for row, entry in enumerate(self._shown) if entry.enabled), -1)
        self.list.setCurrentRow(first)

    def eventFilter(self, watched, event):
        if watched is self.search and event.type() == QtCore.QEvent.Type.KeyPress:
            step = {QtCore.Qt.Key.Key_Down: 1, QtCore.Qt.Key.Key_Up: -1}.get(event.key())
            if step:
                row = self.list.currentRow() + step
                while 0 <= row < len(self._shown) and not self._shown[row].enabled:
                    row += step
                if 0 <= row < len(self._shown):
                    self.list.setCurrentRow(row)
                return True
        return super().eventFilter(watched, event)

    def open_current(self):
        row = self.list.currentRow()
        if not 0 <= row < len(self._shown) or not self._shown[row].enabled:
            return
        entry = self._shown[row]
        self.accept()
        # Leave this window's event first, because the command may open a modal dialog.
        QtCore.QTimer.singleShot(0, self.parent() or QtWidgets.QApplication.instance(), entry.open)


class MenuSearchField(QtWidgets.QWidgetAction):
    """A search box at the top of the Help menu. Typing moves into the search window."""

    def __init__(self, menu, search):
        super().__init__(menu)
        host = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(host)
        layout.setContentsMargins(8, 6, 8, 6)
        self.field = QtWidgets.QLineEdit()
        self.field.setPlaceholderText('Search RAPID…')
        self.field.setMinimumWidth(240)
        self.field.setAccessibleName('Search RAPID')
        layout.addWidget(self.field)
        self.setDefaultWidget(host)
        self._menu, self._search = menu, search
        self.field.textEdited.connect(self._start)
        self.field.returnPressed.connect(lambda: self._start(self.field.text()))
        menu.aboutToShow.connect(lambda: QtCore.QTimer.singleShot(0, self.field, self.field.setFocus))

    def _start(self, text):
        self.field.clear()
        self._menu.close()
        QtCore.QTimer.singleShot(0, self, lambda: self._search(text))
