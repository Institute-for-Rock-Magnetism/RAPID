"""The GitHub build names each failed test in a public annotation."""
from pathlib import Path
import runpy
import unittest

TOOL = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools" / "ci_failures.py"))


class CiFailureTests(unittest.TestCase):
    def test_each_failure_is_named_with_its_error(self):
        log = "\n".join(("test_a (x.A.test_a) ... FAIL", "", "=" * 70, "FAIL: test_a (x.A.test_a)", "-" * 70,
                         "Traceback:", "AssertionError: 1, 50%", "", "-" * 70, "Ran 2 tests in 1s", "", "FAILED"))
        (title, details), = TOOL["failures"](log)
        self.assertEqual(title, "FAIL: test_a (x.A.test_a)")
        self.assertEqual(details, "Traceback:\nAssertionError: 1, 50%")
        self.assertEqual(TOOL["annotation"](title, details),
                         "::error title=FAIL%3A test_a (x.A.test_a)::Traceback:%0AAssertionError: 1, 50%25")

    def test_a_run_that_died_shows_its_last_lines(self):
        (title, details), = TOOL["failures"]("test_a ... ok\nWindows fatal exception")
        self.assertIn("without a test result", title)
        self.assertIn("fatal exception", details)


if __name__ == "__main__":
    unittest.main()
