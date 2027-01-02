"""Finished detailed records are packed into one file per run, and continue from there."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6 import QtTest, QtWidgets

from data_viewer.data_loading import load_input
from rapid_main.data_model import SpecimenMeta
from rapid_main.hardware_contracts import NoCommBackend
from rapid_main.manual_run_recovery import reconcile_manual_run
from rapid_main.measurement_worker import MeasurementWorker
from rapid_main import record_packing
from rapid_main.record_packing import RecordPacking
from rapidpy_common.io import record_archive
from rapidpy_common.io.record_archive import PackReport, archives, pack_records, read_records, record_in_use, restore_record, unpack_records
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
            (packed,), removed = pack_records(self.records)
            self.assertRegex(packed.name, rf'^detailed_00{number}_{label}_\d{{4}}-\d\d-\d\d\.tar\.xz$')
            self.assertEqual((removed, len(self.visible())), (2, number))
            self.assertEqual(pack_records(self.records), ([], 0))
        dataset = load_input(packed)
        self.assertEqual([specimen.name for specimen in dataset.specimens], list(SAMPLES))
        self.assertEqual([step.demag_label for step in dataset.specimens[0].steps], ['NRM', 'TT100', 'TT200'])
        self.assertEqual(dataset.specimens[0].coordinate_frames, ('specimen', 'geographic', 'tilt-corrected'))
        names = dict(read_records(packed))['CUP-001']
        self.assertTrue(any(name.endswith('-captured.json') for name in names), 'the raw readings are kept')

    def test_several_steps_in_one_run_keep_every_earlier_version(self):
        for label in ('NRM', 'AF10', 'AF20'):
            self.measure(label, 'CUP-001')
        before = {path.relative_to(self.records).as_posix(): path.read_bytes()
                  for path in (self.records / 'CUP-001').rglob('*') if path.is_file()}
        (packed,), _ = pack_records(self.records)
        names = dict(read_records(packed))['CUP-001']
        self.assertEqual(sum(name.endswith('/bundle/detailed_provenance.json') for name in names), 2)
        for name in before:
            if not name.endswith(('bundle.zip', '.lock')):
                self.assertIn(name.removeprefix('CUP-001/'), names)

    def test_an_unmeasured_restored_sample_is_not_packed_again(self):
        self.measure('NRM')
        pack_records(self.records)
        self.assertTrue(restore_record(self.records / 'CUP-001', 'CUP-001'))
        self.assertFalse(restore_record(self.records / 'CUP-001', 'CUP-001'))
        self.assertEqual(pack_records(self.records), ([], 1))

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
        self.assertEqual(pack_records(self.records), ([], 1))
        self.measure('TT100')
        self.assertEqual(self.labels(), ['NRM', 'TT100'])

    def test_nothing_is_removed_when_the_archive_cannot_be_written_or_checked(self):
        self.measure('NRM')
        with patch.object(record_archive, '_Archive', side_effect=ValueError('damaged')):
            report = PackReport()
            self.assertEqual(pack_records(self.records, report=report), ([], 0))
            self.assertEqual(list(report.left), list(SAMPLES))
        self.assertEqual(self.visible(), list(SAMPLES))
        # Stopped after the archive was written, before any folder was removed.
        with patch.object(record_archive, '_remove', side_effect=OSError('busy')):
            (packed,), removed = pack_records(self.records)
        self.assertEqual((removed, self.visible()), (0, [*SAMPLES, packed.name]))
        self.assertEqual(pack_records(self.records), ([], 2))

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

    def test_samples_in_use_waiting_or_skipped_keep_their_folders(self):
        self.measure('NRM')
        waiting = self.records / 'CUP-001' / '.rapidpy-manual-recovery' / 'pending.json'
        waiting.parent.mkdir()
        waiting.write_text('{}')
        self.assertEqual(pack_records(self.records, skip=[self.records / 'CUP-002']), ([], 0))
        with record_in_use(self.records / 'CUP-002'):
            self.assertEqual(pack_records(self.records), ([], 0))
        self.assertEqual(self.visible(), list(SAMPLES))
        waiting.unlink()  # reviewed
        self.assertEqual(pack_records(self.records)[1], 2)

    def test_an_up_measurement_waits_for_its_down_only_while_the_queue_runs(self):
        self.measure('NRM', 'CUP-001')
        pair = self.records / 'CUP-001' / '.rapidpy-pairs' / ('a' * 64) / 'up-started.json'
        pair.parent.mkdir(parents=True)
        pair.write_text('{}')
        self.assertEqual(pack_records(self.records, queue_active=True), ([], 0))
        (packed,), _ = pack_records(self.records)
        self.assertIn(f".rapidpy-pairs/{'a' * 64}/up-started.json", dict(read_records(packed))['CUP-001'])

    def test_samples_of_one_run_share_a_file_and_earlier_ones_stay_as_they_are(self):
        before, kept = [], {}
        for name in (*SAMPLES, 'CUP-003'):
            self.measure('TT200', name)
            folder = self.records / name
            kept[name] = {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob('*')
                          if path.is_file() and not path.name.endswith('.lock')}
            (packed,), removed = pack_records(self.records)
            self.assertEqual((removed, self.visible()), (1, [packed.name]))
            archive = record_archive._open(packed)
            self.assertEqual(archive.texts[:len(before)], before)
            before = archive.texts
        self.assertEqual(dict(read_records(packed)), kept)
        unpack_records(packed, self.project / 'unpacked')
        for name, files in kept.items():
            for file, data in files.items():
                self.assertEqual((self.project / 'unpacked' / name / file).read_bytes(), data)

    def test_a_repeated_step_is_added_to_the_same_file(self):
        for _ in range(3):
            self.measure('NRM', 'CUP-001')
            (packed,), _ = pack_records(self.records)
        self.assertEqual(self.visible(), [packed.name])
        self.assertEqual(self.labels_packed(packed), ['NRM'] * 3)

    def labels_packed(self, packed, name='CUP-001'):
        return json.loads(dict(read_records(packed))[name]['.rapidpy-steps.json'])['labels']

    def test_long_series_store_only_new_lines_but_start_afresh_now_and_then(self):
        for step in range(1, 24):
            self.measure(f'TT{step * 10}', 'CUP-001')
            pack_records(self.records)
        packed = archives(self.records)
        self.assertEqual(len(packed), 23)
        self.assertEqual([record_archive._open(path).chain(0) for path in reversed(packed)],
                         [*range(1, 11), *range(1, 11), 1, 2, 3])
        self.assertEqual(len(self.labels_packed(packed[0])), 23)
        packed[1].rename(self.project / 'elsewhere')
        with self.assertRaisesRegex(ValueError, 'detailed_022, which is not in the same folder'):
            dict(read_records(packed[0]))

    def test_an_aborted_run_is_packed_and_the_next_one_continues_the_series(self):
        self.measure('NRM', 'CUP-001')
        pack_records(self.records)
        worker = MeasurementWorker(SpecimenMeta('CUP-001', volume=8.), ['TT100'], self.records / 'CUP-001',
                                   ReturnAwareBackend(return_fail=True), operator='Operator')
        worker.run()
        self.assertTrue(worker._error_messages)
        self.assertEqual(pack_records(self.records)[1], 1)
        self.assertFalse((self.records / 'CUP-001').exists())
        self.measure('TT200', 'CUP-001')
        self.assertEqual(self.labels()[0], 'NRM')
        self.assertEqual(self.labels()[-1], 'TT200')

    def test_samples_without_a_sam_file_are_packed_too(self):
        folder = self.records / 'manual' / 'Specimen-A'
        for label in ('NRM', 'AF10'):
            MeasurementWorker(SpecimenMeta('Specimen-A', volume=8.), [label], folder, ReturnAwareBackend(),
                              operator='Operator').run()
            self.assertEqual(pack_records(self.records), ([], 0))
            (packed,), _ = pack_records(record_archive.records_directory(folder))
            self.assertFalse(folder.exists())
        self.assertEqual(self.labels_packed(packed, 'Specimen-A'), ['NRM', 'AF10'])

    def test_a_stop_at_any_moment_leaves_every_reading_and_no_loose_folders(self):
        """Copy the records before every step that changes the disk. Each copy is what a crash would leave there."""
        self.measure('NRM')
        pack_records(self.records)
        moments, finished = [], []
        copies = self.project.parent / 'moments'

        def watch(module, name):
            original = getattr(module, name)

            def call(*args, **kwargs):
                if threading.current_thread() is main and not copying:
                    copying.append(1)
                    target = copies / str(len(moments)) / 'detailed_records'
                    shutil.copytree(self.records, target, ignore=shutil.ignore_patterns('*.lock'))
                    moments.append((name, target, len(finished)))
                    copying.clear()
                return original(*args, **kwargs)
            return patch.object(module, name, call)
        main, copying = threading.current_thread(), []
        with watch(os, 'replace'), watch(os, 'fsync'), watch(os, 'unlink'), watch(os, 'mkdir'), watch(os, 'rmdir'):
            for sample in SAMPLES:
                self.measure('TT100', sample)
                finished.append(sample)
                pack_records(self.records)
        self.assertGreater(len(moments), 50)
        for name, records, done in moments:
            with self.subTest(before=name, copy=records.parent.name):
                readings = {path.read_bytes() for path in records.rglob('*-captured.json')}
                pack_records(records, settle=reconcile_manual_run)
                left = [path for path in records.iterdir() if not path.name.endswith('.lock')]
                self.assertTrue(all(path.name.endswith('.tar.xz') for path in left), left)
                kept, labels = set(), {}
                for path in reversed(archives(records)):
                    archive = record_archive._open(path)
                    for place, record in enumerate(archive.records):
                        files = archive.files(place)
                        kept |= {data for file, data in files.items() if file.endswith('-captured.json')}
                        if record['finished']:
                            labels[record['sample']] = json.loads(files['.rapidpy-steps.json'])['labels']
                self.assertLessEqual(readings, kept)
                for number, sample in enumerate(SAMPLES):
                    self.assertIn(labels[sample], [['NRM', 'TT100']] + [['NRM']] * (number >= done))

    def held_open(self, *names):
        """As on Windows: a folder with an open file in it, or an open archive, can't be moved or replaced."""
        replace = record_archive._replace_snapshot

        def refuse(source, target):
            if Path(source).name in names or Path(target).name in names:
                raise PermissionError(13, 'open in another program', str(source))
            replace(source, target)
        return patch.object(record_archive, '_replace_snapshot', refuse)

    def test_an_open_file_keeps_only_its_own_sample_and_only_until_it_is_closed(self):
        self.measure('NRM')
        (self.records / 'CUP-001' / 'SIMULATED').mkdir()
        (self.records / 'CUP-001' / 'SIMULATED' / 'practice.txt').write_text('practice')
        report = PackReport()
        with self.held_open('CUP-001'):
            (packed,), removed = pack_records(self.records, report=report)
        self.assertEqual((removed, list(report.left), self.visible()), (1, ['CUP-001'], ['CUP-001', packed.name]))
        self.measure('NRM', 'CUP-003')
        self.assertEqual(pack_records(self.records), ([packed], 2))
        self.assertEqual(len(record_archive._open(packed).records), 3)
        self.assertEqual([path.name for path in (self.records / 'CUP-001').rglob('*')], ['SIMULATED', 'practice.txt'])

        self.measure('NRM', 'CUP-004')
        report = PackReport()
        with self.held_open(packed.name):
            self.assertEqual(pack_records(self.records, report=report), ([], 0))
        self.assertEqual(list(report.left), ['CUP-004'])
        self.assertEqual(pack_records(self.records), ([packed], 1))

    def test_one_bad_record_does_not_hold_up_the_others(self):
        self.measure('NRM')
        encode = record_archive.encode_record

        def fail(files, *args):
            if 'detailed_CUP-001' in files:
                raise ValueError('bad record')
            return encode(files, *args)
        report = PackReport()
        with patch.object(record_archive, 'encode_record', fail):
            (packed,), removed = pack_records(self.records, report=report)
        self.assertEqual((removed, report.left, self.visible()), (1, {'CUP-001': 'bad record'}, ['CUP-001', packed.name]))

    def test_a_missing_or_damaged_archive_does_not_stop_packing(self):
        for damage in (Path.unlink, lambda path: path.write_bytes(path.read_bytes()[:-40])):
            with self.subTest(damage=damage):
                shutil.rmtree(self.records, ignore_errors=True)
                self.measure('NRM')
                (first,), _ = pack_records(self.records)
                restore_record(self.records / 'CUP-001', 'CUP-001')
                self.measure('TT100', 'CUP-001')
                restore_record(self.records / 'CUP-002', 'CUP-002')  # not measured
                self.measure('TT100', 'CUP-003')
                damage(first)
                damaged = first.exists()  # a deleted archive's name may be used again
                report = PackReport()
                written, removed = pack_records(self.records, report=report)
                self.assertEqual((removed, report.left), (3, {}))
                self.assertEqual(list(report.unreadable), [first.name] * damaged)
                self.assertFalse(damaged and first in written)
                kept = {}
                for path in written:  # nothing in them needs the lost archive
                    kept |= {name: json.loads(files['.rapidpy-steps.json'])['labels'] for name, files in read_records(path)}
                self.assertEqual(kept, {'CUP-001': ['NRM', 'TT100'], 'CUP-002': ['NRM'], 'CUP-003': ['TT100']})
                self.measure('TT200', 'CUP-001')
                self.assertEqual(self.labels(), ['NRM', 'TT100', 'TT200'])

    def test_a_folder_is_kept_when_its_packed_copy_needs_a_missing_archive(self):
        for label in ('NRM', 'TT100'):
            self.measure(label, 'CUP-001')
            with patch.object(record_archive, '_remove', side_effect=OSError('busy')) if label == 'TT100' else nullcontext():
                (packed,), _ = pack_records(self.records)
        archives(self.records)[1].unlink()
        (again,), removed = pack_records(self.records)
        self.assertEqual((removed, self.labels_packed(again)), (1, ['NRM', 'TT100']))

    def test_rapid_tries_again_by_itself(self):
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.measure('NRM')
        packing = RecordPacking(lambda: False, list, lambda: False)
        self.addCleanup(packing.wait, 30)  # its thread must not be the last to let go of it
        packing.add(self.records / 'CUP-002')

        def tick():
            packing.tick()
            packing.wait(30)
        with patch.object(record_packing, '_RETRY_SECONDS', .01), self.held_open('CUP-002'):
            tick()
        self.assertFalse(packing.pending)  # Data Sync goes on meanwhile
        self.assertIn('CUP-002', self.visible())
        time.sleep(.02)
        tick()
        self.assertNotIn('CUP-002', self.visible())
        packing.tick()
        self.assertFalse(packing._timer.isActive())

    def test_bytes_that_look_like_tokens_or_times_come_back_as_they_were(self):
        self.measure('NRM', 'CUP-001')
        odd = {'binary': b'\x1f0+5\x1f\x1e\x00\xff', 'time': b'2026-99-99T10:00:00.000000+00:00', 'empty': b''}
        for name, data in odd.items():
            (self.records / 'CUP-001' / f'detailed_{name}').write_bytes(data)
        (packed,), _ = pack_records(self.records)
        files = dict(read_records(packed))['CUP-001']
        for name, data in odd.items():
            self.assertEqual(files[f'detailed_{name}'], data)

    def test_a_damaged_archive_starts_a_new_record_and_says_so(self):
        self.measure('NRM')
        (packed,), _ = pack_records(self.records)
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

    def test_packing_runs_during_a_queue_and_waits_for_a_backup(self):
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.measure('NRM')
        syncing, backups, reports = [True], [self.records / 'CUP-002'], []
        packing = RecordPacking(lambda: syncing[0], lambda: backups, lambda: True)
        self.addCleanup(packing.wait, 30)  # its thread must not be the last to let go of it
        packing.finished.connect(lambda ok, message: reports.append((ok, message)))

        def report():
            packing.tick()
            deadline = time.monotonic() + 30
            while not reports and time.monotonic() < deadline:
                QtTest.QTest.qWait(10)
            return reports.pop()
        packing.add(self.records / 'CUP-001')
        packing.add(self.records / 'CUP-001' / 'SIMULATED')
        packing.add(self.project / 'older-0123456789ab' / 'CUP-001')
        packing.tick()
        self.assertEqual((packing.pending, self.visible()), (True, list(SAMPLES)))
        syncing[0] = False
        self.assertRegex(report()[1], '1 sample packed in detailed_001_NRM')
        self.assertEqual(self.visible()[0], 'CUP-002')
        backups.clear()
        self.assertRegex(report()[1], '1 sample packed in detailed_001_NRM')
        self.assertEqual(len(self.visible()), 1)
        self.measure('TT100', 'CUP-001')  # left by a crash
        packing.tidy(self.project.parent)
        self.assertRegex(report()[1], '1 sample packed in detailed_002_TT100')


if __name__ == '__main__':
    unittest.main()
