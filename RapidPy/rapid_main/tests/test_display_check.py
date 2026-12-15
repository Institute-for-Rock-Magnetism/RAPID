"""The offline display check passes on small and scaled work areas."""
from __future__ import annotations

import json
import os
import sys
import unittest

from hardware_guard import run_guarded_python


class DisplayCheckTests(unittest.TestCase):
    def test_compact_layouts_fit_at_each_windows_scale(self) -> None:
        # Qt reads the scale factor once per process.
        for scale, work_area in (("1.5", 533), ("2", 400)):
            with self.subTest(scale=scale):
                result = run_guarded_python(
                    ["-c", "from rapid_main.display_check import run_display_check; "
                           "raise SystemExit(run_display_check())"],
                    env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale,
                         "PYTHONPATH": os.pathsep.join(filter(None, sys.path))},
                    capture_output=True, text=True, timeout=120,
                )
                self.assertTrue(result.stdout.strip(), result.stderr)
                report = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual(report["work_area"], [work_area, work_area])
                self.assertEqual(report["clipped_controls"], [])
                self.assertEqual(report["overlapping_controls"], [])
                self.assertTrue(report["data_review"]["ok"], report["data_review"])
                self.assertTrue(report["ok"], report)
                self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
