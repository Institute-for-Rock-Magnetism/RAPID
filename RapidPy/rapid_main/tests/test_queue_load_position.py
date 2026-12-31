"""A finished run parks the XY table at the load position, as VB6 SampleCommands.Execute does."""
from unittest.mock import patch

from PySide6 import QtWidgets

from rapid_main.queue_compiler import QueueOptions, QueueSample
from tests import test_native_queue_window as window_fixture


class QueueLoadPositionTests(window_fixture.NativeQueueWindowTests):
    """Run whole queues through the window on the fake station."""

    def run_queue(self, options, *, fail=False):
        self.finals, self.moves = [], []
        park = self.backend.park_queue_station
        finish = self.backend.finish_queue_lifetime

        def recorded_park(*args):
            record = park(*args)
            edges = [self.motor.check_internal_status(self.axes[key], bit) for key, bit in
                     (('changer_x', 4), ('changer_y', 5))]
            self.moves.append(('park', self.motor.read_position(self.axes['updown']), edges))
            return record

        def recorded_finish():
            record = finish()
            self.moves.append(('finish',))
            return record

        self.backend.park_queue_station, self.backend.finish_queue_lifetime = recorded_park, recorded_finish
        self.window._notify_queue_terminal = lambda state, reason: self.finals.append((state, reason))
        with self.arm_xy_edges(), patch.object(QtWidgets.QMessageBox, 'question',
                return_value=QtWidgets.QMessageBox.StandardButton.Yes), \
                patch.object(QtWidgets.QMessageBox, 'critical', return_value=None):
            self.assertTrue(self.window.start_queue_run([QueueSample('S1', 'F1', 1)], options))
            self.wait_for(lambda: bool(self.started) or bool(self.finals))
            self.assertTrue(self.started, self.finals)
            with self.backend.queue_worker_claim():
                self.backend.return_queue_specimen()
            self.window._measurement.take_last_run_error = lambda: fail
            self.window._on_queue_sample_finished(False, 'S1')
            self.wait_for(lambda: bool(self.finals), timeout=30)
        return self.finals[0]

    def test_completed_run_ends_at_the_load_position_with_the_lift_up(self):
        state, reason = self.run_queue(QueueOptions(use_xy_table=True))
        self.assertEqual(state, 'complete', reason)
        self.assertEqual([move[0] for move in self.moves], ['park', 'park', 'finish'])
        _name, lift, edges = self.moves[1]
        self.assertLess(abs(lift), 100)
        self.assertEqual(edges, [0, 0], 'both load-corner switches must be reached')
        self.assertEqual(self.store.read()['status'], 'verified')

    def test_failed_run_never_moves_to_the_load_position(self):
        state, reason = self.run_queue(QueueOptions(use_xy_table=True), fail=True)
        self.assertEqual(state, 'error', reason)
        self.assertNotIn('park', [move[0] for move in self.moves])


def load_tests(loader, tests, pattern):
    """Only this file's tests; the inherited window tests run in their own file."""
    names = [name for name in vars(QueueLoadPositionTests) if name.startswith('test')]
    return loader.suiteClass(QueueLoadPositionTests(name) for name in names)
