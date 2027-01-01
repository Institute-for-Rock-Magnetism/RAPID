"""The command queue and run log follow the changer run without driving it."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from rapid_main.panels.command_queue import TAB_KEY, CommandTable, RunTabs
from rapid_main.panels.measurement import MeasurementPanel
from rapid_main.panels.sample_queue import SampleQueuePanel
from rapid_main.queue_compiler import QueueOptions, QueueSample, compile_queue
from rapid_main.run_record import DONE, FAILED, RUNNING, SKIPPED, STOPPED, WAITING, RunRecord, rows_for
from tests.offline_window import offline_main_window


def two_samples():
    samples = [QueueSample(f'S{cup}', 'c:/x/set.sam', cup, source_file='C:/x/Set.SAM', measurement_labels=('NRM',))
               for cup in (1, 2)]
    return rows_for(compile_queue(samples, QueueOptions()), samples)


class RunRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_rows_use_vb6_commands_and_end_with_fin(self):
        rows = two_samples()
        self.assertEqual([row.command for row in rows], ['Holder', 'Meas', 'Meas', 'Goto', 'Goto', 'Fin'])
        self.assertEqual((rows[1].hole, rows[1].sample, rows[1].file), ('1', 'S1', 'Set.SAM'))
        self.assertEqual((rows[0].hole, rows[3].hole), ('Empty', 'Load'))
        self.assertEqual(rows_for([]), ())

    def test_states_follow_the_run_to_its_end(self):
        record = RunRecord()
        record.begin(two_samples(), operator='YZ')
        record.start(0)
        record.start(1)
        self.assertEqual(record.states[:3], [DONE, RUNNING, WAITING])
        self.assertIn('2 of 6: Cup 1: S1 (NRM). Next: Cup 2: S2', record.summary())
        record.plan(())                                  # a list edited meanwhile must not hide the run
        self.assertEqual(len(record.rows), 6)
        record.start(4)
        record.finishing()
        self.assertEqual(record.states[-1], RUNNING)
        record.finish('complete')
        self.assertEqual((set(record.states), record.measured), ({DONE}, 2))
        self.assertTrue(record.lines[-1].endswith('Measurements are done.'))

    def test_samples_to_measure_again_are_in_the_last_log_lines(self):
        for reason, last in (('Queue run complete.', 'Measurements are done.'),
                             ('Queue run complete. Measure again: S1.', 'Measure again: S1.')):
            with self.subTest(reason=reason):
                record = RunRecord()
                record.begin(two_samples())
                record.finish('complete', reason)
                self.assertTrue(record.lines[-1].endswith(last))
                self.assertEqual(sum('Measurements are done.' in line for line in record.lines), 1)

    def test_a_stopped_or_failed_run_never_looks_finished(self):
        for state, expected in (('halted', STOPPED), ('error', FAILED), (None, STOPPED)):
            with self.subTest(state=state):
                record = RunRecord()
                record.begin(two_samples())
                record.start(1)
                record.finish(state, 'Queue stopped after sample S1.')
                self.assertEqual(record.states[:3], [DONE, expected, SKIPPED])
                self.assertEqual(record.measured, 0)
                self.assertIn('stopped', record.summary())
                self.assertTrue(record.lines[-1].endswith('Queue stopped after sample S1.'))

    def test_log_is_saved_by_day_and_a_bad_folder_is_harmless(self):
        with TemporaryDirectory() as folder:
            record = RunRecord(folder=lambda: Path(folder) / 'runs')
            record.log('First\nSecond')
            self.assertEqual([line.split('  ')[1] for line in record.file.read_text('utf-8').splitlines()], ['First', 'Second'])
            blocker = Path(folder) / 'file'
            blocker.write_text('x')
            record = RunRecord(folder=lambda: blocker)
            record.log('Still shown')
            self.assertEqual(len(record.lines), 1)

    def test_table_marks_the_running_command(self):
        record = RunRecord()
        table = CommandTable(record)
        record.begin(two_samples())
        record.start(2)
        self.assertEqual((table.rowCount(), table.item(2, 3).text()), (6, 'S2'))
        self.assertIn('Running', table.item(2, 4).text())
        self.assertIn('Done', table.item(1, 4).text())

    def test_run_tab_is_remembered(self):
        with TemporaryDirectory() as folder:
            settings = QtCore.QSettings(str(Path(folder) / 'ui.ini'), QtCore.QSettings.Format.IniFormat)
            tabs = RunTabs(RunRecord(), QtWidgets.QWidget())
            tabs.use_settings(settings)
            self.assertEqual(tabs.pages.currentIndex(), 0)
            tabs.group.button(1).click()
            again = RunTabs(RunRecord(), QtWidgets.QWidget())
            again.use_settings(settings)
            self.assertEqual(again.pages.currentIndex(), 1)
            settings.setValue(TAB_KEY, 'nonsense')
            again.use_settings(settings)
            self.assertEqual(again.pages.currentIndex(), 0)
            del settings

    def test_measurement_page_keeps_one_run_panel(self):
        panel = MeasurementPanel()
        panel.attach_run(RunRecord(panel))
        self.assertEqual(len(panel.findChildren(RunTabs)), 1)
        panel._current_sample = 'S1'
        panel._on_squid_note('NRM: SQUID block repeated (try 2 of 3), Y jumped 0.106')
        self.assertTrue(panel._run_record.lines[-1].endswith('S1 NRM: SQUID block repeated (try 2 of 3), Y jumped 0.106'))
        self.assertIs(panel._results.parent(), panel._run_tabs.pages)

    def test_send_list_previews_commands_and_moves_nothing(self):
        panel = SampleQueuePanel()
        self.assertFalse(panel._send_btn.isEnabled())
        for cup in (1, 2):
            panel.add_sample(position=str(cup), name=f'S{cup}', sample_set='A')
        panel._send_btn.click()
        self.assertEqual(panel._pages.currentIndex(), 2)
        self.assertEqual([row.command for row in panel.record.rows], ['Holder', 'Meas', 'Meas', 'Goto', 'Goto', 'Fin'])
        self.assertFalse(panel.record.active)
        panel._table.item(1, 1).setText('nowhere')       # not a cup
        panel.refresh_commands()
        self.assertEqual(panel.record.rows, ())
        self.assertIn('Fix the changer list first', panel._command_note.text())

    def test_simulated_queue_fills_the_command_queue_and_log(self):
        window = offline_main_window()
        try:
            window._sequence_labels = ['NRM']
            record = window._run_record
            self.assertIs(window._measurement._run_record, record)
            with patch.object(window, '_queue_vacuum_fault_reason', return_value=None), \
                    patch.object(window, '_queue_squid_fault_reason', return_value=None), \
                    patch.object(QtWidgets.QMessageBox, 'critical') as failed:
                self.assertTrue(window.start_queue_run([QueueSample('S1', 'A', 1)], QueueOptions()))
                timer = QtCore.QElapsedTimer()
                timer.start()
                while not record.finished and timer.elapsed() < 20000:
                    self.app.processEvents()
                    QtCore.QThread.msleep(5)
                failed.assert_not_called()
            self.assertEqual(set(record.states), {DONE}, record.lines)
            log = '\n'.join(record.lines)
            for text in ('Start changer (No-Comm simulation)', 'Measuring the holder', 'Cup 1: S1 (NRM)', 'S1 NRM: ',
                         'Measurements are done.'):
                self.assertIn(text, log)
            self.assertFalse(window._measurement._holder_notice.isHidden())
        finally:
            window._queue_active = False
            window.deleteLater()

    def test_a_display_fault_never_reaches_the_run(self):
        window = offline_main_window()
        try:
            with patch.object(window._run_record, 'log', side_effect=RuntimeError('display')), \
                    self.assertLogs('rapid_main.app', 'ERROR'):
                window._note_run('log', 'text')
        finally:
            window.deleteLater()


if __name__ == '__main__':
    unittest.main()
