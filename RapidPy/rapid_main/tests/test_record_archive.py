"""Finished detailed records are packed into one file per run, and continue from there."""
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6 import QtTest, QtWidgets

from data_viewer.data_loading import load_input
from rapid_main.app import MainWindow
from rapid_main.data_model import SpecimenMeta
from rapid_main.hardware_contracts import NoCommBackend
from rapid_main.measurement_worker import MeasurementWorker
from rapid_main.record_packing import RecordPacking
from rapidpy_common.io import record_archive
from rapidpy_common.io.record_archive import archives, pack_records, read_contents, restore_record
from tests.test_measurement_worker import ReturnAwareBackend

SAMPLES = ('CUP-001', 'CUP-002')


class RecordArchiveTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / 'fulltray'
        self.records = self.project / 'detailed_records'

    def measure(self, label, *names, backend=ReturnAwareBackend):
        for name in names or SAMPLES:
            worker = MeasurementWorker(SpecimenMeta(name, volume=8.), [label], self.records / name, backend(),
                                       operator='Operator')
            worker.run()
            self.assertIs(worker._pending_run_result, False, worker._error_messages)
        return worker

    def labels(self, name='CUP-001'):
        return json.loads((self.records / name / 'detailed_provenance.json').read_bytes())['labels']

    def visible(self):
        return sorted(path.name for path in self.records.iterdir() if not path.name.startswith('.'))

    def test_each_run_becomes_one_file_that_later_runs_continue_from(self):
        for number, label in enumerate(('NRM', 'TT100', 'TT200'), 1):
            self.measure(label)
            provenance = json.loads((self.records / 'CUP-001' / 'detailed_provenance.json').read_bytes())
            self.assertEqual(provenance['labels'], ['NRM', 'TT100', 'TT200'][:number])
            self.assertNotIn('series_restarted', provenance)
            if number > 1:  # refers to the earlier file instead of copying it
                self.assertEqual((self.records / 'CUP-001' / provenance['previous_publication']['relative_path']).resolve(),
                                 archives(self.records)[0])
                self.assertFalse((self.records / 'CUP-001' / '.rapidpy-history').exists())
            packed, removed = pack_records(self.records)
            self.assertRegex(packed.name, rf'^detailed_00{number}_{label}_\d{{4}}-\d\d-\d\d\.tar\.xz$')
            self.assertEqual((removed, len(self.visible())), (2, number))
            self.assertEqual(pack_records(self.records), (None, 0))
        dataset = load_input(packed)
        self.assertEqual([specimen.name for specimen in dataset.specimens], list(SAMPLES))
        self.assertEqual([step.demag_label for step in dataset.specimens[0].steps], ['NRM', 'TT100', 'TT200'])
        self.assertEqual(dataset.specimens[0].coordinate_frames, ('specimen', 'geographic', 'tilt-corrected'))
        names = read_contents(packed)['CUP-001']
        self.assertTrue(any(name.endswith('-captured.json') for name in names), 'the raw readings are kept')

    def test_several_steps_in_one_run_keep_every_earlier_version(self):
        for label in ('NRM', 'AF10', 'AF20'):
            self.measure(label, 'CUP-001')
        before = {path.relative_to(self.records).as_posix(): path.read_bytes()
                  for path in (self.records / 'CUP-001').rglob('*') if path.is_file()}
        packed, _ = pack_records(self.records)
        names = read_contents(packed)['CUP-001']
        self.assertEqual(sum(name.endswith('/bundle/detailed_provenance.json') for name in names), 2)
        for name in before:
            if not name.endswith(('bundle.zip', '.lock')):
                self.assertIn(name.removeprefix('CUP-001/'), names)

    def test_an_unmeasured_restored_sample_is_not_packed_again(self):
        self.measure('NRM')
        pack_records(self.records)
        self.assertTrue(restore_record(self.records / 'CUP-001', 'CUP-001'))
        self.assertFalse(restore_record(self.records / 'CUP-001', 'CUP-001'))
        self.assertEqual(pack_records(self.records), (None, 1))

    def test_an_interrupted_restore_is_finished_the_next_time(self):
        self.measure('NRM')
        pack_records(self.records)
        write = record_archive._write

        def fail(path, data):
            if path.name == 'detailed_measurements.txt':
                raise OSError('power cut')
            write(path, data)
        with patch.object(record_archive, '_write', fail), self.assertRaises(OSError):
            restore_record(self.records / 'CUP-001', 'CUP-001')
        self.assertEqual(pack_records(self.records), (None, 0))
        self.measure('TT100')
        self.assertEqual(self.labels(), ['NRM', 'TT100'])

    def test_nothing_is_removed_when_the_archive_cannot_be_written_or_checked(self):
        self.measure('NRM')
        with patch.object(record_archive, '_members', lambda path: iter([('contents.json', b'')])), \
                self.assertRaises(OSError):
            pack_records(self.records)
        self.assertEqual(self.visible(), list(SAMPLES))
        # Stopped after the archive was written, before any folder was removed.
        with patch.object(record_archive, '_remove', side_effect=OSError('busy')):
            packed, removed = pack_records(self.records)
        self.assertEqual((removed, self.visible()), (0, [*SAMPLES, packed.name]))
        self.assertEqual(pack_records(self.records), (None, 2))

    def test_a_folder_set_aside_by_a_crash_is_cleared_and_practice_runs_stay(self):
        self.measure('NRM')
        self.measure('AF5', 'CUP-001', backend=NoCommBackend)
        clear = record_archive._clear_removed
        with patch.object(record_archive, '_clear_removed'):
            pack_records(self.records)
        self.assertFalse((self.records / 'CUP-001').exists())
        clear(self.records)
        self.assertEqual([path.name for path in (self.records / 'CUP-001').iterdir()], ['SIMULATED'])
        self.measure('TT100')
        self.assertEqual(self.labels(), ['NRM', 'TT100'])

    def test_unfinished_and_skipped_samples_keep_their_folders(self):
        self.measure('NRM')
        (self.records / 'CUP-001' / '.rapidpy-pending-1').mkdir()
        self.assertEqual(pack_records(self.records, skip=[self.records / 'CUP-002']), (None, 0))
        self.assertEqual(self.visible(), list(SAMPLES))

    def test_a_damaged_archive_starts_a_new_record_and_says_so(self):
        self.measure('NRM')
        packed, _ = pack_records(self.records)
        data = bytearray(packed.read_bytes())
        data[len(data) // 2] ^= 255
        packed.write_bytes(data)
        self.measure("TT100", "CUP-001")
        self.assertIn('damaged', json.loads(
            (self.records / 'CUP-001' / 'detailed_provenance.json').read_bytes())['series_restarted'])
        self.assertEqual(self.labels(), ['TT100'])

    def test_a_run_that_failed_first_keeps_its_diagnostics(self):
        self.measure('NRM')
        pack_records(self.records)
        folder = self.records / 'CUP-001'
        folder.mkdir()
        (folder / 'detailed_artifact_index.json').write_text('{"aborted": true}')
        self.measure('TT100', 'CUP-001')
        self.assertEqual(self.labels(), ['NRM', 'TT100'])
        kept, = folder.glob('.rapidpy-attempts/*/detailed_artifact_index.json')
        self.assertEqual(kept.read_text(), '{"aborted": true}')

    def test_packing_waits_for_the_instrument_and_reports(self):
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.measure('NRM')
        busy, reports = [True], []
        packing = RecordPacking(lambda: busy[0], lambda: [self.records / 'CUP-002'])
        packing.finished.connect(lambda ok, message: reports.append((ok, message)))
        backend = SimpleNamespace(simulated=False)
        window = SimpleNamespace(_measurement_backend=backend, _record_packing=packing, _queue_source_indexes={
            'a': {'source_file': str(self.project / 'fulltray.sam')}, 'b': {'source_file': str(self.project / 'x.csv')}})
        backend.simulated = True
        MainWindow._pack_queue_records(window)
        self.assertFalse(packing.pending)
        backend.simulated = False
        MainWindow._pack_queue_records(window)
        packing.tick()
        self.assertTrue(packing.pending)
        self.assertEqual(self.visible(), list(SAMPLES))
        busy[0] = False
        packing.tick()
        deadline = time.monotonic() + 30
        while not reports and time.monotonic() < deadline:
            QtTest.QTest.qWait(10)
        (ok, message), = reports
        self.assertTrue(ok, message)
        self.assertIn('detailed_001_NRM', message)
        self.assertEqual(self.visible()[0], 'CUP-002')


if __name__ == '__main__':
    unittest.main()
