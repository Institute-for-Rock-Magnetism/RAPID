"""Every RapidPy plot is created without pyqtgraph's "A" auto-range button."""
import os
from pathlib import Path
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from rapidpy_common.plots import pg

RAPIDPY = Path(__file__).resolve().parents[2]
DIRECT_IMPORT = re.compile(r"^\s*(import pyqtgraph\b|from pyqtgraph\b)", re.MULTILINE)


class PlotButtonsHiddenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_new_plots_hide_the_auto_range_button(self):
        widget = pg.PlotWidget()
        layout = pg.GraphicsLayoutWidget()
        plots = [widget.getPlotItem(), layout.addPlot(), pg.PlotItem()]
        try:
            for plot in plots:
                plot.vb.disableAutoRange()
                plot.mouseHovering = True
                plot.updateButtons()
                self.assertTrue(plot.buttonsHidden)
                self.assertFalse(plot.autoBtn.isVisible())
        finally:
            widget.close()
            layout.close()

    def test_app_code_imports_pyqtgraph_through_the_shared_module(self):
        offenders = [
            str(path.relative_to(RAPIDPY))
            for path in RAPIDPY.rglob("*.py")
            if not {"tests", "build", "dist", "__pycache__"} & set(path.relative_to(RAPIDPY).parts)
            and path != RAPIDPY / "rapidpy_common" / "plots.py"
            and DIRECT_IMPORT.search(path.read_text(encoding="utf-8", errors="replace"))
        ]
        self.assertEqual(offenders, [], "Import pg from rapidpy_common.plots so plots hide the 'A' button")


if __name__ == "__main__":
    unittest.main()
