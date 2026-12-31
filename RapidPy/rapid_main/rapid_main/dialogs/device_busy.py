"""Say what is holding a device, and offer the step that frees it."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets


def ask_device_busy(parent, title: str, text: str, actions=()) -> str:
    """Return the key of the chosen ``(key, label)`` action, or an empty string."""
    box = QtWidgets.QMessageBox(parent)
    box.setIcon(QtWidgets.QMessageBox.Icon.Information)
    box.setWindowTitle(title)
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    box.setText(text)
    buttons = {box.addButton(label, QtWidgets.QMessageBox.ButtonRole.AcceptRole): key for key, label in actions}
    close = box.addButton(QtWidgets.QMessageBox.StandardButton.Close)
    box.setDefaultButton(next(iter(buttons), close))
    box.setEscapeButton(close)
    try:
        box.exec()
        return buttons.get(box.clickedButton(), '')
    finally:
        box.deleteLater()
