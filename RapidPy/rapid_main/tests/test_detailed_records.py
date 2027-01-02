"""Detailed records are kept apart from the VB6-style files and say what they are."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from data_viewer.data_loading import load_magic_directory
from rapid_main.data_model import SpecimenMeta
from rapid_main.hardware_contracts import NoCommBackend
from rapid_main.io.bundle_backup import backup_measurement
from rapid_main.measurement_worker import MeasurementWorker
from rapid_main.specimen_metadata import resolve_specimen_meta
from rapid_main.specimen_paths import specimen_run_directory
from tests.test_measurement_worker import ReturnAwareBackend


class DetailedRecordTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.index = self.root / 'fulltray' / 'fulltray.sam'
        self.index.parent.mkdir()

    def measure(self, folder, label):
        worker = MeasurementWorker(SpecimenMeta('CUP-001', volume=8.), [label], folder, NoCommBackend())
        worker.run()
        self.assertIs(worker._pending_run_result, False, worker._error_messages)
        return folder / 'SIMULATED'

    def test_every_file_in_a_new_record_is_named_as_a_detailed_record(self):
        folder = specimen_run_directory(self.root, 'CUP-001', self.index)
        self.assertEqual(folder, self.index.parent / 'detailed_records' / 'CUP-001')
        for label in ('NRM', 'AF10'):
            record = self.measure(folder, label)
        visible = {path.name for path in record.iterdir() if not path.name.startswith('.')}
        self.assertEqual(visible - {'SIMULATION.txt'}, {f'detailed_{name}' for name in (
            'CUP-001', 'CUP-001.rmg', 'measurements.txt', 'specimens.txt', 'provenance.json', 'artifact_index.json',
            'workflow_summary.json', 'quicklook.json', 'communication.tsv', 'susceptibility.json')})
        provenance = json.loads((record / 'detailed_provenance.json').read_bytes())
        self.assertEqual(provenance['labels'], ['NRM', 'AF10'])
        history = (record / provenance['previous_publication']['relative_path']).parent
        backup = self.root / 'backup'
        backup.mkdir()
        saved = backup_measurement(record, backup)['archive']
        moved = record.rename(self.root / 'copied elsewhere')
        for source, steps in ((moved, 2), (saved, 2), (moved / history.relative_to(record), 1)):
            with self.subTest(source=source):
                specimen, = load_magic_directory(source).specimens
                self.assertEqual(len(specimen.steps), steps)
                self.assertEqual(specimen.coordinate_frames, ('specimen', 'geographic', 'tilt-corrected'))

    def test_a_sample_set_started_in_an_older_folder_continues_there(self):
        older = self.root / f"fulltray-{hashlib.sha256(str(self.index).encode('utf-8')).hexdigest()[:12]}"
        record = self.measure(older / 'CUP-001', 'NRM')
        self.assertTrue((record / 'measurements.txt').is_file())
        for name in ('CUP-001', 'CUP-002'):
            self.assertEqual(specimen_run_directory(self.root, name, self.index), older / name)
        self.measure(specimen_run_directory(self.root, 'CUP-001', self.index), 'AF10')
        self.assertEqual(json.loads((record / 'provenance.json').read_bytes())['labels'], ['NRM', 'AF10'])
        self.assertFalse([path for path in record.iterdir() if path.name.startswith('detailed_')])

    def test_older_records_move_into_the_project_folder_and_continue_there(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'tools'))
        self.addCleanup(sys.path.pop, 0)
        from move_detailed_records import move_records
        self.index.write_text('')
        older = self.root / f"fulltray-{hashlib.sha256(str(self.index).encode('utf-8')).hexdigest()[:12]}"
        for name in ('CUP-001', 'CUP-002'):
            self.record_live(older / name, name, 'NRM')
        before = (older / 'CUP-001' / 'CUP-001').read_bytes()
        pending = older / 'CUP-002' / '.rapidpy-pending-1'
        pending.mkdir()
        with self.assertRaisesRegex(ValueError, 'does not move'):
            move_records(older, self.index.parent)
        pending.rmdir()
        move_records(older, self.index.parent)
        self.assertTrue(older.is_dir())
        records = self.index.parent / 'detailed_records'
        copied = records / 'CUP-002' / 'detailed_CUP-002'
        kept = copied.read_bytes()
        copied.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Nothing was deleted'):
            move_records(older, self.index.parent, remove_old=True)
        self.assertTrue(older.is_dir())
        copied.write_bytes(kept)
        move_records(older, self.index.parent, remove_old=True)
        self.assertFalse(older.exists())
        folder = specimen_run_directory(self.root, 'CUP-001', self.index)
        self.assertEqual(folder, records / 'CUP-001')
        self.assertEqual((folder / 'detailed_CUP-001').read_bytes(), before)
        self.record_live(folder, 'CUP-001', 'AF10')
        self.assertEqual(json.loads((folder / 'detailed_provenance.json').read_bytes())['labels'], ['NRM', 'AF10'])
        specimen, = load_magic_directory(folder).specimens
        self.assertEqual(specimen.coordinate_frames, ('specimen', 'geographic', 'tilt-corrected'))

    def record_live(self, folder, name, label):
        worker = MeasurementWorker(SpecimenMeta(name, volume=8.), [label], folder, ReturnAwareBackend(),
                                   operator='Operator')
        worker.run()
        self.assertIs(worker._pending_run_result, False, worker._error_messages)

    def test_a_single_sample_without_a_sam_file(self):
        (self.root / 'CUP-001').mkdir()  # some other folder with the sample's name is not a record
        folder = specimen_run_directory(self.root, 'CUP-001')
        self.assertEqual(folder, self.root / 'detailed_records' / 'manual' / 'CUP-001')
        worker = MeasurementWorker(SpecimenMeta('CUP-001', volume=8., comment='Chip'), ['NRM'], folder, NoCommBackend(),
                                   allow_simulated_production_output=True)
        worker.run()
        self.assertEqual(resolve_specimen_meta('CUP-001', data_dir=self.root).header_path, folder / 'detailed_CUP-001')
        (self.root / 'CUP-001' / 'provenance.json').write_text('{}')
        self.assertEqual(specimen_run_directory(self.root, 'CUP-001'), self.root / 'CUP-001')


if __name__ == '__main__':
    unittest.main()
