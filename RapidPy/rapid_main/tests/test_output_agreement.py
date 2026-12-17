"""One run writes the sample file, its .rmg and MagIC's measurements. All three must tell the same story."""
import csv
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
import uuid

from data_viewer.analysis import vector_for_step
from data_viewer.data_loading import load_input
from rapid_main.acquisition import BlockContext
from rapid_main.data_model import SpecimenMeta
from rapid_main.measurement_worker import MeasurementWorker
from rapidpy_common.io.rmg_reader import read_rmg
from rapidpy_common.io.sample_files import SampleFiles
from rapidpy_common.io.specimen_reader import read_specimen
from rapidpy_common.io.specimen_writer import write_header
from tests.acquisition_fakes import counts_for
from tests.test_acquisition import ARCHIVED_CALIBRATION, _build_service
from tests.test_queue_pair import InjectedStation

LABELS = ['NRM', 'AF5', 'AF20', 'AFmax100', 'SUSC']
FIELDS_T = [None, .005, .02, .1, None]


class ObliqueStation(InjectedStation):
    """A sample whose moment points off every axis and shrinks with each step."""

    def read_squid(self):
        scale = 3. * .6 ** len(self.completed)
        # The four positions a real cube gives: X and Y turn with the sample and Z stays.
        x, y, z = .5 * scale, -.8 * scale, scale
        wobble = .02 * scale  # gives each step a real error angle
        turns = ((x + wobble, y), (-y, x - wobble), (-x, -y + wobble), (y, -x))
        observations = [counts_for(vector, ARCHIVED_CALIBRATION)
                        for vector in ((0., 0., 0.), *((a, b, z) for a, b in turns), (0., 0., 0.))]
        service, *_ = _build_service(observations)
        context = BlockContext(**self.context, config_hash='station', holder_record_id='holder')
        block = service.acquire(is_up=True, context=context).block
        block = replace(block, audit=replace(block.audit, block_id=uuid.uuid4().hex))
        self.completed.append(block)
        return block

    def read_susceptibility(self):
        return 1.25e-4


class OutputAgreementTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder, self.data = root / 'KL07', root / 'data'
        self.folder.mkdir()
        self.meta = SpecimenMeta('S1', comment='core', volume=8.2, core_plate_strike=123, core_plate_dip=45,
                                 bedding_strike=67, bedding_dip=18)
        write_header(self.folder / 'S1', self.meta)
        (self.folder / 'KL07.sam').write_text('CIT\nKL07\n 44.1 -103.5   8.2\nS1\n', encoding='ascii')
        self.meta = read_specimen(self.folder / 'S1')[0]
        files = SampleFiles(self.folder, self.data / 'pending', instrument='Hargraves Magnetometer')
        for labels in (LABELS, ['NRM']):  # a later run is added to the same files
            worker = MeasurementWorker(self.meta, labels, self.data, ObliqueStation(), sample_files=files,
                                       run_id=uuid.uuid4().hex, operator='Operator')
            worker.run()
            self.assertEqual(worker._error_messages, [])

    def rows(self):
        _, steps = read_specimen(self.folder / 'S1')
        records = read_rmg(self.folder / 'S1.rmg')
        lines = (self.data / 'measurements.txt').read_text(encoding='utf-8').splitlines()[1:]
        magic = list(csv.DictReader(lines, delimiter='\t'))
        self.assertEqual((len(steps), len(records), len(magic)), (6, 6, 6))
        return zip(steps, records, magic, [*FIELDS_T, None])

    def test_sample_file_rmg_and_magic_agree(self):
        for step, record, magic, field in self.rows():
            with self.subTest(step.demag_label):
                self.assertEqual(record.timestamp, str(step.timestamp))
                self.assertEqual(magic['timestamp'].replace('T', ' '), str(step.timestamp))
                moment = math.sqrt(record.moment_x_emu ** 2 + record.moment_y_emu ** 2 + record.moment_z_emu ** 2)
                self.assertGreater(moment, 0)
                self.assertGreater(step.error_angle, .1)
                # emu to Am2, and per cubic centimetre in the sample file
                self.assertTrue(math.isclose(float(magic['magn_moment']), moment * 1e-3, rel_tol=1e-5))
                self.assertTrue(math.isclose(record.intensity_emu_per_cm3, moment / 8.2, rel_tol=1e-9))
                self.assertTrue(math.isclose(step.moment, moment / 8.2, rel_tol=6e-3))  # three digits, as in VB6
                for found, saved in ((record.core_dec, step.crdec), (record.core_inc, step.crinc),
                                     (float(magic['dir_dec']), step.gdec), (float(magic['dir_inc']), step.ginc),
                                     (record.csd, step.error_angle), (float(magic['dir_csd']), step.error_angle)):
                    self.assertLessEqual(abs((found - saved + 180) % 360 - 180), .0501)
                self.assertEqual(record.step_value or 0, (field or 0) * 1e4)
                self.assertEqual(float(magic['treat_ac_field'] or 0), field or 0)

    def test_the_viewer_shows_the_same_vectors_from_every_file(self):
        loaded = [load_input(path).specimens[0] for path in
                  (self.folder / 'S1', self.folder / 'KL07.sam', self.data)]
        for specimen in loaded:
            self.assertEqual(len(specimen.steps), 6)
            self.assertEqual(specimen.experiment_type, loaded[0].experiment_type)
            self.assertEqual(len(specimen.susceptibility_points), len(loaded[0].susceptibility_points))
        for frame in ('specimen', 'geographic', 'tilt-corrected'):
            for steps in zip(*(specimen.steps for specimen in loaded)):
                first, *others = (vector_for_step(step, frame) for step in steps)
                for other in others:
                    unit = [v / math.hypot(*v) for v in (first, other)]
                    angle = math.degrees(math.acos(min(1., float(unit[0] @ unit[1]))))
                    self.assertLess(angle, .1, (frame, steps[0].demag_label))


if __name__ == '__main__':
    unittest.main()
