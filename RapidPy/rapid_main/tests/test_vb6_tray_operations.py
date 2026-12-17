from datetime import datetime
from pathlib import Path
import tempfile
import unittest

from rapid_main.data_model import MeasurementStep, SampleIndexRegistration, SampleIndexRegistrations, SpecimenMeta
from rapid_main.io.specimen_writer import append_step, write_header
from rapid_main.queue_compiler import QueueSample
from rapid_main.queue_station import QueueStationGeometry
from rapid_main.specimen_paths import specimen_run_directory
from rapid_main.tray_operations import place_registry, scan_saved_error_angles, shift_assignments


class TrayOperationsTest(unittest.TestCase):
    def test_registry_skips_reserved_slot_and_wraps_only_the_chain(self):
        registry = SampleIndexRegistrations([SampleIndexRegistration(name) for name in ("a", "b", "c")])
        xy = QueueStationGeometry("fixture", True, 1, 7, 3, 100)
        chain = QueueStationGeometry("fixture", False, 1, 8, 3, 100)
        self.assertEqual([slot for slot, _ in place_registry(registry, xy, 3, ascending=True)], [4, 5, 6])
        self.assertEqual([slot for slot, _ in place_registry(registry, chain, 7, ascending=True)], [7, 8, 1])
        with self.assertRaisesRegex(ValueError, "does not fit"):
            place_registry(registry, xy, 7, ascending=True)
        with self.assertRaisesRegex(ValueError, "overwrite"):
            place_registry(registry, xy, 3, ascending=True, occupied={5})

    def test_shift_preserves_group_and_checks_collisions(self):
        xy = QueueStationGeometry("fixture", True, 1, 7, 3, 100)
        a, b, c = QueueSample("a", "x", 1), QueueSample("b", "x", 2), QueueSample("c", "x", 6)
        shifted = shift_assignments([a, b, c], xy, 1, 2, 1)
        self.assertEqual([item.hole for item in shifted], [2, 4, 6])
        self.assertEqual([a.hole, b.hole, c.hole], [1, 2, 6])
        with self.assertRaisesRegex(ValueError, "overwrite"):
            shift_assignments([a, b, c], xy, 1, 2, 3)

    def test_error_angle_scan_uses_latest_saved_step_and_strict_threshold(self):
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "registry.sam"
            samples = [QueueSample(name, "file", slot, source_file=str(index))
                       for slot, name in enumerate(("high", "equal", "missing"), 1)]
            for name, angle in (("high", 9), ("equal", 8)):
                path = Path(directory) / name
                write_header(path, SpecimenMeta(name=name, volume=1))
                for step, error in (("NRM", 50), ("AF20", angle)):
                    append_step(path, MeasurementStep(step, 1, 2, 3, 4, 1e-6, error, 5, 6,
                                                      0, 0, 0, "test", datetime(2026, 12, 10)))
            selected, unreadable = scan_saved_error_angles(samples, 8)
        self.assertEqual([item.sample_name for item in selected], ["high"])
        self.assertEqual([name for name, _ in unreadable], ["missing"])

    def test_error_angle_scan_uses_whichever_copy_was_measured_last(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        index = root / "registry.sam"
        sample = QueueSample("S1", "file", 1, source_file=str(index))
        saved = specimen_run_directory(root / "data", "S1", index) / "S1"
        for path, day, error in ((root / "S1", 11, 9), (saved, 10, 1)):
            write_header(path, SpecimenMeta(name="S1", volume=1))
            append_step(path, MeasurementStep("NRM", 1, 2, 3, 4, 1e-6, error, 5, 6, 0, 0, 0, "test",
                                              datetime(2026, 12, day)))
        selected, _ = scan_saved_error_angles([sample], 8, data_dir=root / "data")
        self.assertEqual([item.sample_name for item in selected], ["S1"])
