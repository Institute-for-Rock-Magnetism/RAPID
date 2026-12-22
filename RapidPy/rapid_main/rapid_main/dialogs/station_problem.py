"""What went wrong, in plain words, with the button that puts it right."""
from PySide6 import QtCore, QtWidgets

_PLAIN = (
    ('ARM active-low gate remains enabled',
     'RAPID could not confirm that the ARM bias output is off, so it stopped before moving anything. '
     'This can happen after the PC sleeps or the USB-234 board loses power.'),
)


def recorded_error(state):
    """The error saved with an unfinished operation, or an empty string."""
    record = ((state or {}).get('stage') or {}).get('record') or (state or {}).get('record') or {}
    errors = record.get('errors') or [record.get('error'), record.get('cleanup_error')]
    return '; '.join(str(error) for error in errors if error)


def explain(reason):
    for text, plain in _PLAIN:
        if text in reason:
            return plain
    return reason or 'RAPID stopped with an error, but no details were recorded.'


def problem_box(parent, reason, fix_label, fix_note):
    """Return (box, fix button). The button is None when RAPID has no fix to offer."""
    box = QtWidgets.QMessageBox(parent)
    box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
    box.setWindowTitle('What went wrong')
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    plain = explain(reason)
    box.setText(plain)
    box.setInformativeText(fix_note)
    if plain != reason and reason:
        box.setDetailedText(reason)
    fix = box.addButton(fix_label, QtWidgets.QMessageBox.ButtonRole.AcceptRole) if fix_label else None
    close = box.addButton(QtWidgets.QMessageBox.StandardButton.Close)
    box.setDefaultButton(fix or close)
    box.setEscapeButton(close)
    return box, fix
