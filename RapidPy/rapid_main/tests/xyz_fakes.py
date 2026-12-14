"""In-memory four-axis station. Never construct a serial client."""
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from PySide6 import QtTest, QtWidgets

from rapid_main.config import AppConfig
from rapidpy_common.hardware import MotorControllerConfig, MoveResult
from rapidpy_common.hardware_safety import HardwareSafetyStore
from rapidpy_common.sample_tray import tray_logical_position
from xyz_control.app import MainWindow
from xyz_control.controller import XYZController


def profile():
    cfg = AppConfig()
    m = cfg.motor_station
    m.calibration_source = "fake"
    m.use_xy_table = True
    m.xy_home = [-3, -2]
    m.hole_slot = 46
    for i in range(1, 101):
        col, row = tray_logical_position(i)
        m.xy_positions[str(i)] = [round(1000 * (4.02 - row)), round(1000 * (col - 5.5))]
    m.ports = dict(changer_x="COM31", changer_y="COM32", updown="COM33", turning="COM34")
    m.addresses = {key: 16 + i for i, key in enumerate(m.ports)}
    m.controller = asdict(MotorControllerConfig(slot_max=100, turning_motor_full_rotation=-8000))
    m.lift_counts_per_cm = 100
    m.lift_min_counts = -3600
    m.lift_floor_counts = -3500
    cfg.motion.meas_pos, cfg.motion.zero_pos = -3000, -1000
    cfg.motion.sample_bottom, cfg.motion.sample_top = -500, -400
    cfg.af_demag.enabled = True
    cfg.af_demag.coil_position = -2000
    return cfg


class Motor:
    def __init__(self, rig):
        self.rig = rig
        self.is_connected = False
        self.edge = 0

    def connect(self, port, *, baudrate):
        self.port = port
        self.is_connected = True
        self.rig.connections.append((port, baudrate))

    open_for_stop = connect

    def set_position_observer(self, callback):
        self.observe = callback

    def disconnect(self):
        self.is_connected = False

    def read_registers(self, axis, registers):
        assert registers == (1, 7)
        return self.rig.raw[axis.motor_id], self.rig.velocity

    def check_internal_status(self, axis, bit):
        if axis.motor_id == 3:
            assert bit == 4
            return int(self.rig.top)
        return int(bit != self.edge)

    def halt(self, axis):
        self.rig.halts.append(axis.motor_id)
        if self.rig.failed_port == self.port:
            raise OSError("halt failure")

    def stop(self, axis):
        self.rig.stops.append(axis.motor_id)

    def home_to_top(self, axis):
        self.rig.top = True
        self.zero_target_pos(axis)
        return MoveResult(0, 0, True)

    def zero_target_pos(self, axis):
        self.rig.raw[axis.motor_id] = 0

    relabel_turning_zero = zero_target_pos

    def move_motor(self, axis, target, speed, *, wait_for_stop, **options):
        assert self.rig.store.pending()["plan"]["owner_app"] == "xyz_control"
        assert self.is_connected and wait_for_stop and speed > 0
        self.rig.moves.append((axis.motor_id, target))
        if options.get("relative_mode"):
            self.edge = 3 - options["stop_enable"]
        if self.rig.block:
            self.observe(axis, 0, target // 2)
            self.rig.block.set()
            deadline = time.monotonic() + 4
            while not self._motion_cancel_check() and time.monotonic() < deadline:
                time.sleep(.005)
            raise RuntimeError("cancelled")
        if axis.motor_id == 3:
            self.rig.top = target == 0
        self.rig.raw[axis.motor_id] = target
        self.observe(axis, 0, target)
        return MoveResult(target, target, True)


class Rig:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = HardwareSafetyStore(self.root / "safety.json")
        self.path = self.root / "config.json"
        self.enterContext(patch.dict("os.environ", RAPID_CONFIG=str(self.path),
                                     RAPID_STATION_DATA_DIR=str(self.root)))
        self.cfg = profile()
        self.cfg.save()
        self.raw = {i: 0 for i in range(1, 5)}
        self.moves, self.connections, self.halts, self.stops = [], [], [], []
        self.top, self.velocity, self.block, self.failed_port = True, 0, None, None
        self.now = 10.
        self.c = self.create()

    def create(self):
        return XYZController(store=self.store, client_factory=lambda: Motor(self), clock=lambda: self.now)

    def ready(self):
        self.c.connect()
        self.c.arm()
        self.c.home("z")
        self.c.home("xy", confirmed=True)
        self.c.home("turn", confirmed=True)
        self.moves.clear()


class GuiRig(Rig):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def wait(self, predicate):
        end = time.monotonic() + 6
        while not predicate() and time.monotonic() < end:
            QtTest.QTest.qWait(10)
        self.assertTrue(predicate())

    def window(self):
        w = MainWindow(self.c, layout_path=self.root / "layout.json")
        w.timer.stop()
        w.resize(1240, 810)
        w.show()
        self.app.processEvents()
        self.addCleanup(self.dispose, w)
        return w

    def dispose(self, window):
        window.close()
        self.wait(lambda: not window.isVisible())
        window.deleteLater()
        self.app.processEvents()

