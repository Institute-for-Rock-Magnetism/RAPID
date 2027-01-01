from __future__ import annotations

from copy import deepcopy
from datetime import date
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from rapid_main.config import (
    AppConfig,
    SequenceTimesConfig,
    read_config_backup,
    write_config_backup,
)
from rapid_main.bench_ports import apply_bench_ports, bench_port_changes, clear_missing_folders
from rapid_main.legacy_ini import import_vb6_ini
from rapid_main.holder_model import HOLDER_MODELS
from rapidpy_common.af_relay_widget import RelayWiringSummary
from rapidpy_common.widgets import ContentComboBox, PathEdit


def _sec_hdr(text: str) -> QtWidgets.QLabel:
    lbl = QtWidgets.QLabel(text)
    lbl.setStyleSheet(
        "font-size: 10px; font-weight: 700; color: #9a8885; letter-spacing: 1.2px;"
        " margin-top: 6px;"
    )
    return lbl


class SettingsPanel(QtWidgets.QWidget):
    """System settings panel — tabbed interface.

    Maps to: frmSettings_new in VB6.
    Tabs mirror the VB6 frameOptions index array (8 pages).
    Phase 2: all 8 tabs fully populated.
    """

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 16)
        root.setSpacing(10)

        hdr = QtWidgets.QLabel("SYSTEM SETTINGS")
        hdr.setObjectName("sectionHdr")
        root.addWidget(hdr)

        self._tabs = QtWidgets.QTabWidget()
        root.addWidget(self._tabs)

        self._tabs.addTab(self._build_general_tab(),    "General")
        self._tabs.addTab(self._build_squid_tab(),      "SQUID")
        self._tabs.addTab(self._build_irm_arm_tab(),    "IRM / ARM")
        self._tabs.addTab(self._build_af_demag_tab(),   "AF Demag")
        self._tabs.addTab(self._build_vacuum_tab(),     "Vacuum")
        self._tabs.addTab(self._build_susceptibility_tab(), "Susceptibility")
        self._tabs.addTab(self._build_data_files_tab(), "Data Files")
        self._tabs.addTab(self._build_changer_tab(),    "Changer")
        self._tabs.addTab(self._build_calibration_tab(), "Calibration")
        self._tabs.addTab(self._build_sequence_tab(),   "Sequence")

        bottom = QtWidgets.QHBoxLayout()
        import_btn = QtWidgets.QPushButton("⬆️  Import VB6 INI…")
        import_btn.clicked.connect(self._import_vb6_ini)
        backup_btn = QtWidgets.QPushButton("Export Backup…")
        backup_btn.clicked.connect(self._export_backup)
        restore_btn = QtWidgets.QPushButton("Restore Backup…")
        restore_btn.clicked.connect(self._restore_backup)
        save_btn = QtWidgets.QPushButton("💾  Save Settings")
        save_btn.setObjectName("accent")
        save_btn.clicked.connect(self._save)
        cancel_btn = QtWidgets.QPushButton("Cancel")
        cancel_btn.clicked.connect(self._revert)
        bottom.addWidget(import_btn)
        bottom.addWidget(backup_btn)
        bottom.addWidget(restore_btn)
        bottom.addStretch()
        root.addLayout(bottom)
        actions = QtWidgets.QHBoxLayout()
        actions.addStretch()
        actions.addWidget(cancel_btn)
        actions.addWidget(save_btn)
        root.addLayout(actions)

    # ── General tab ───────────────────────────────────────────────────────────
    def _build_general_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)

        inner = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(inner)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        self._path_browse_buttons: dict[str, QtWidgets.QPushButton] = {}

        def _path_row(label: str) -> QtWidgets.QLineEdit:
            rl = QtWidgets.QHBoxLayout()
            edit = PathEdit()
            edit.setPlaceholderText("Browse or type path…")
            browse = QtWidgets.QPushButton("Browse…")
            browse.setFixedWidth(80)
            browse.clicked.connect(
                lambda _checked=False, target=edit: self._browse_directory(target)
            )
            self._path_browse_buttons[label] = browse
            rl.addWidget(edit)
            rl.addWidget(browse)
            fl.addRow(label, rl)
            return edit

        self._data_dir    = _path_row("Data folder:")
        self._sample_dir  = _path_row("Sample index folder:")
        self._backup_dir  = _path_row("Backup folder:")

        self._operator    = QtWidgets.QLineEdit()
        self._operator.setPlaceholderText("Operator name")
        fl.addRow("Operator:", self._operator)

        self._lab_name    = QtWidgets.QLineEdit()
        self._lab_name.setPlaceholderText("Laboratory name")
        fl.addRow("Laboratory:", self._lab_name)
        self._instrument_name = QtWidgets.QLineEdit()
        self._instrument_name.setPlaceholderText("Uses the operator's name if empty")
        self._instrument_name.setToolTip("Written in the sample and .rmg files, as VB6 did. "
                                         "Sample files keep the first 8 letters.")
        fl.addRow("Instrument name:", self._instrument_name)

        self._nocomm_chk  = QtWidgets.QCheckBox("Start in No-Comm mode")
        fl.addRow("", self._nocomm_chk)

        self._auto_save   = QtWidgets.QCheckBox("Auto-save after each measurement")
        self._auto_save.setChecked(True)
        fl.addRow("", self._auto_save)

        scroll.setWidget(inner)
        vl = QtWidgets.QVBoxLayout(w)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(scroll)
        return w

    def _browse_directory(self, target: QtWidgets.QLineEdit) -> bool:
        current = target.text().strip()
        selected = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            "Select folder",
            current,
            QtWidgets.QFileDialog.Option.ShowDirsOnly,
        )
        if not selected:
            return False
        target.setText(str(Path(selected)))
        return True

    # ── SQUID tab ─────────────────────────────────────────────────────────────
    def _build_squid_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(w)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        self._squid_port = ContentComboBox()
        self._squid_port.setEditable(True)
        self._squid_port.addItems(["COM1", "COM2", "COM3", "COM4"])
        fl.addRow("Serial port:", self._squid_port)

        self._squid_baud = ContentComboBox()
        self._squid_baud.addItems(["1200", "2400", "4800", "9600", "19200"])
        self._squid_baud.setCurrentText("9600")
        fl.addRow("Baud rate:", self._squid_baud)

        self._squid_range = ContentComboBox()
        self._squid_range.addItems(["1×", "10×", "100×", "1000×"])
        fl.addRow("Default range:", self._squid_range)

        self._squid_samples = QtWidgets.QSpinBox()
        self._squid_samples.setRange(1, 64)
        self._squid_samples.setValue(4)
        fl.addRow("Samples per position:", self._squid_samples)

        self._holder_model = ContentComboBox()
        self._holder_model.addItems(HOLDER_MODELS)
        self._holder_model.setToolTip(
            "Next holder measurement only. Moment subtracts only above both limits. "
            "vb6_raw subtracts the full average for comparison.")
        fl.addRow("Holder model:", self._holder_model)
        self._holder_drift_factor = QtWidgets.QDoubleSpinBox()
        self._holder_sigma_factor = QtWidgets.QDoubleSpinBox()
        for label, control, quantity in (
            ("Holder drift factor", self._holder_drift_factor, "median zero drift"),
            ("Holder sigma factor", self._holder_sigma_factor, "fit uncertainty"),
        ):
            control.setDecimals(4)
            control.setRange(0., 1e6)
            control.setSingleStep(0.1)
            control.setToolTip(f"Next moment-mode holder must exceed this multiple of {quantity}.")
            fl.addRow(label + ":", control)

        self._squid_settle = QtWidgets.QDoubleSpinBox()
        self._squid_settle.setRange(0.0, 30.0)
        self._squid_settle.setValue(1.5)
        self._squid_settle.setSuffix(" s")
        fl.addRow("Settle time:", self._squid_settle)

        self._csd_limit = QtWidgets.QDoubleSpinBox()
        self._csd_limit.setRange(0.1, 180.0)
        self._csd_limit.setDecimals(1)
        self._csd_limit.setSingleStep(0.5)
        self._csd_limit.setValue(8.0)
        self._csd_limit.setSuffix("°")
        self._csd_limit.setAccessibleName("CSD limit in degrees")
        self._csd_limit.setToolTip(
            "A sample whose four positions scatter more than this is measured again, up to three tries in all. "
            "The last try is then kept and marked, and the queue goes on. 8° is VB6's default. "
            "A lower limit means more repeats. A change applies from the next sample.")
        fl.addRow("CSD limit:", self._csd_limit)

        return w

    # ── IRM / ARM tab ─────────────────────────────────────────────────────────
    def _build_irm_arm_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(w)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        fl.addRow(_sec_hdr("IRM (Isothermal Remanence)"))

        self._irm_max_field = QtWidgets.QDoubleSpinBox()
        self._irm_max_field.setRange(0, 2000)
        self._irm_max_field.setValue(1000)
        self._irm_max_field.setSuffix(" mT")
        self._irm_max_field.setSingleStep(50)
        fl.addRow("Max IRM field:", self._irm_max_field)

        self._irm_axis = ContentComboBox()
        self._irm_axis.addItems(["Z (up-axis)", "X", "Y"])
        fl.addRow("Default axis:", self._irm_axis)

        self._irm_ramp = ContentComboBox()
        self._irm_ramp.addItems(["Slow (60 s)", "Medium (30 s)", "Fast (10 s)"])
        fl.addRow("Ramp speed:", self._irm_ramp)

        self._irm_steps = QtWidgets.QSpinBox()
        self._irm_steps.setRange(1, 50)
        self._irm_steps.setValue(10)
        fl.addRow("Default step count:", self._irm_steps)

        fl.addRow(_sec_hdr("IRM voltage calibration"))

        self._irm_voltage_slope = QtWidgets.QDoubleSpinBox()
        self._irm_voltage_slope.setRange(0.0, 1.0)
        self._irm_voltage_slope.setDecimals(6)
        self._irm_voltage_slope.setSingleStep(0.001)
        self._irm_voltage_slope.setValue(0.01)
        self._irm_voltage_slope.setSuffix(" V/mT")
        fl.addRow("Field-to-voltage slope:", self._irm_voltage_slope)

        self._irm_voltage_intercept = QtWidgets.QDoubleSpinBox()
        self._irm_voltage_intercept.setRange(0.0, 10.0)
        self._irm_voltage_intercept.setDecimals(6)
        self._irm_voltage_intercept.setSingleStep(0.01)
        self._irm_voltage_intercept.setValue(0.0)
        self._irm_voltage_intercept.setSuffix(" V")
        fl.addRow("Voltage intercept:", self._irm_voltage_intercept)

        self._irm_max_voltage = QtWidgets.QDoubleSpinBox()
        self._irm_max_voltage.setRange(0.1, 10.0)
        self._irm_max_voltage.setDecimals(3)
        self._irm_max_voltage.setSingleStep(0.1)
        self._irm_max_voltage.setValue(10.0)
        self._irm_max_voltage.setSuffix(" V")
        fl.addRow("DAC voltage limit:", self._irm_max_voltage)
        self._pulse_calibration_summary = QtWidgets.QLabel()
        self._pulse_calibration_summary.setWordWrap(True)
        self._pulse_calibration_summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        fl.addRow("Capacitor pulse circuit:",self._pulse_calibration_summary)

        fl.addRow(_sec_hdr("ARM (Anhysteretic Remanence)"))

        self._arm_peak_af = QtWidgets.QDoubleSpinBox()
        self._arm_peak_af.setRange(0, 200)
        self._arm_peak_af.setValue(100)
        self._arm_peak_af.setSuffix(" mT")
        fl.addRow("Default peak AF:", self._arm_peak_af)

        self._arm_bias = QtWidgets.QDoubleSpinBox()
        self._arm_bias.setRange(0, 100)
        self._arm_bias.setValue(0.05)
        self._arm_bias.setDecimals(3)
        self._arm_bias.setSingleStep(0.005)
        self._arm_bias.setSuffix(" mT")
        fl.addRow("Bias field:", self._arm_bias)
        self._arm_calibration_summary = QtWidgets.QLabel()
        self._arm_calibration_summary.setWordWrap(True)
        self._arm_calibration_summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        fl.addRow("Imported bias circuit:", self._arm_calibration_summary)

        return w

    # ── AF Demag tab ───────────────────────────────────────────────────────────
    def _build_af_demag_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(w)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        fl.addRow(_sec_hdr("ADwin Connection"))

        self._af_board = QtWidgets.QSpinBox()
        self._af_board.setRange(0, 7)
        self._af_board.setValue(0)
        fl.addRow("ADwin board #:", self._af_board)

        fl.addRow(_sec_hdr("Coil Parameters"))

        self._relay_wiring = RelayWiringSummary()
        fl.addRow("Station relay wiring", self._relay_wiring)

        self._af_peak = QtWidgets.QDoubleSpinBox()
        self._af_peak.setRange(0, 300)
        self._af_peak.setValue(180)
        self._af_peak.setSuffix(" mT")
        fl.addRow("Peak AF field:", self._af_peak)

        self._af_ramp_speed = ContentComboBox()
        self._af_ramp_speed.addItems(["Slow (3 Hz)", "Medium (8 Hz)", "Fast (15 Hz)"])
        fl.addRow("Ramp speed:", self._af_ramp_speed)

        self._af_settle = QtWidgets.QDoubleSpinBox()
        self._af_settle.setRange(0.1, 10.0)
        self._af_settle.setValue(1.5)
        self._af_settle.setSuffix(" s")
        self._af_settle.setSingleStep(0.1)
        fl.addRow("Settle time:", self._af_settle)

        fl.addRow(_sec_hdr("3-Axis Tumbling"))

        self._af_tumble = QtWidgets.QCheckBox("Enable 3-axis tumbling sequence")
        fl.addRow("", self._af_tumble)

        self._af_tumble_pause = QtWidgets.QDoubleSpinBox()
        self._af_tumble_pause.setRange(0.1, 5.0)
        self._af_tumble_pause.setValue(0.5)
        self._af_tumble_pause.setSuffix(" s")
        self._af_tumble_pause.setSingleStep(0.1)
        fl.addRow("Inter-axis pause:", self._af_tumble_pause)
        self._af_calibration_summary = QtWidgets.QLabel()
        self._af_calibration_summary.setWordWrap(True)
        self._af_calibration_summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        fl.addRow("Calibrated live treatment:", self._af_calibration_summary)

        return w

    # ── Vacuum tab ─────────────────────────────────────────────────────────────
    def _build_vacuum_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(w)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        fl.addRow(_sec_hdr("Sensor Connection"))

        self._vac_port = ContentComboBox()
        self._vac_port.setEditable(True)
        self._vac_port.addItems([f"COM{i}" for i in range(1, 9)])
        fl.addRow("Serial port:", self._vac_port)

        self._vac_baud = ContentComboBox()
        self._vac_baud.addItems(["1200", "2400", "4800", "9600"])
        self._vac_baud.setCurrentText("9600")
        fl.addRow("Baud rate:", self._vac_baud)

        fl.addRow(_sec_hdr("Pressure Thresholds"))

        self._vac_target = QtWidgets.QDoubleSpinBox()
        self._vac_target.setRange(0.0, 100.0)
        self._vac_target.setValue(5.0)
        self._vac_target.setSuffix(" mTorr")
        fl.addRow("Target pressure:", self._vac_target)

        self._vac_warn = QtWidgets.QDoubleSpinBox()
        self._vac_warn.setRange(0.0, 200.0)
        self._vac_warn.setValue(20.0)
        self._vac_warn.setSuffix(" mTorr")
        fl.addRow("Warning threshold:", self._vac_warn)

        self._vac_auto_pump = QtWidgets.QCheckBox("Auto-start pump on program launch")
        fl.addRow("", self._vac_auto_pump)

        self._vac_poll = QtWidgets.QDoubleSpinBox()
        self._vac_poll.setRange(0.5, 30.0)
        self._vac_poll.setValue(2.0)
        self._vac_poll.setSuffix(" s")
        fl.addRow("Poll interval:", self._vac_poll)

        fl.addRow(_sec_hdr("Runs Without a Pressure Gauge"))
        self._vac_approved = QtWidgets.QCheckBox("Allow queue runs with no pressure reading")
        self._vac_approved.setToolTip(
            "RAPID checks the pump and valve outputs but can't tell whether the rod holds a sample. "
            "Watch each pickup.")
        fl.addRow("", self._vac_approved)
        self._vac_approver = QtWidgets.QLineEdit()
        self._vac_approver.setPlaceholderText("Name of the person allowing this")
        fl.addRow("Approved by:", self._vac_approver)
        self._vac_approved_on = QtWidgets.QLabel()
        fl.addRow("Approved on:", self._vac_approved_on)
        self._vac_approved.toggled.connect(self._vac_approver.setEnabled)
        self._vac_approver.setEnabled(False)

        return w

    def _build_susceptibility_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(w)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        self._susc_enabled = QtWidgets.QCheckBox(
            "Enable configured Bartington bridge diagnostics"
        )
        fl.addRow("", self._susc_enabled)

        self._susc_port = ContentComboBox()
        self._susc_port.setEditable(True)
        self._susc_port.addItems(["", *[f"COM{i}" for i in range(1, 17)]])
        fl.addRow("Serial port:", self._susc_port)

        self._susc_baud = ContentComboBox()
        self._susc_baud.setEditable(True)
        self._susc_baud.addItems(["1200", "2400", "4800", "9600", "19200"])
        fl.addRow("Baud rate:", self._susc_baud)

        self._susc_parity = ContentComboBox()
        self._susc_parity.addItems(["N", "E", "O", "M", "S"])
        fl.addRow("Parity:", self._susc_parity)

        self._susc_bytesize = QtWidgets.QSpinBox()
        self._susc_bytesize.setRange(5, 8)
        fl.addRow("Data bits:", self._susc_bytesize)

        self._susc_stopbits = ContentComboBox()
        self._susc_stopbits.addItems(["1", "1.5", "2"])
        fl.addRow("Stop bits:", self._susc_stopbits)

        self._susc_timeout = QtWidgets.QDoubleSpinBox()
        self._susc_timeout.setRange(0.1, 120.0)
        self._susc_timeout.setSuffix(" s")
        fl.addRow("Response timeout:", self._susc_timeout)

        self._susc_scale = QtWidgets.QDoubleSpinBox()
        self._susc_scale.setDecimals(9)
        self._susc_scale.setRange(1.0e-9, 1.0e9)
        fl.addRow("Bridge scale factor:", self._susc_scale)

        self._susc_moment_factor = QtWidgets.QDoubleSpinBox()
        self._susc_moment_factor.setDecimals(12)
        self._susc_moment_factor.setRange(1.0e-12, 1.0e3)
        fl.addRow("Moment factor (CGS):", self._susc_moment_factor)

        self._susc_coil_position = QtWidgets.QSpinBox()
        self._susc_coil_position.setRange(-2_000_000_000, 2_000_000_000)
        fl.addRow("Coil center position:", self._susc_coil_position)

        note = QtWidgets.QLabel(
            "These settings enable bridge diagnostics only. Automated SUSC queue steps "
            "remain blocked until coil motion and holder correction are validated."
        )
        note.setWordWrap(True)
        note.setObjectName("readLbl")
        fl.addRow("", note)
        return w

    # ── Data Files tab ─────────────────────────────────────────────────────────
    def _build_data_files_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(w)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        fl.addRow(_sec_hdr("File Format"))

        self._df_format = ContentComboBox()
        self._df_format.addItems(["CSV (comma-separated)", "Tab-Delimited", "SRM Format"])
        fl.addRow("Output format:", self._df_format)

        self._df_naming = ContentComboBox()
        self._df_naming.addItems([
            "SampleName_Date",
            "Date_SampleName",
            "SampleName only",
        ])
        fl.addRow("File naming:", self._df_naming)

        self._df_decimals = QtWidgets.QSpinBox()
        self._df_decimals.setRange(2, 10)
        self._df_decimals.setValue(6)
        fl.addRow("Decimal places:", self._df_decimals)

        fl.addRow(_sec_hdr("Auto-Save"))

        self._df_auto_save = QtWidgets.QCheckBox("Auto-save after each position")
        self._df_auto_save.setChecked(True)
        fl.addRow("", self._df_auto_save)

        self._df_auto_append = QtWidgets.QCheckBox("Append to existing file (do not overwrite)")
        fl.addRow("", self._df_auto_append)

        self._df_backup = QtWidgets.QCheckBox("Create .bak backup before overwrite")
        self._df_backup.setChecked(True)
        fl.addRow("", self._df_backup)

        fl.addRow(_sec_hdr("Headers"))

        self._df_write_header = QtWidgets.QCheckBox("Write column headers on first row")
        self._df_write_header.setChecked(True)
        fl.addRow("", self._df_write_header)

        self._df_write_meta = QtWidgets.QCheckBox("Include sample metadata block at top")
        self._df_write_meta.setChecked(True)
        fl.addRow("", self._df_write_meta)

        return w

    # ── Changer tab ────────────────────────────────────────────────────────────
    def _build_changer_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)

        inner = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(inner)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        fl.addRow(_sec_hdr("Motor Connection"))

        self._ch_port = ContentComboBox()
        self._ch_port.setEditable(True)
        self._ch_port.addItems([f"COM{i}" for i in range(1, 9)])
        fl.addRow("Serial port:", self._ch_port)

        self._ch_baud = ContentComboBox()
        self._ch_baud.addItems(["9600", "19200", "38400", "57600", "115200"])
        fl.addRow("Baud rate:", self._ch_baud)
        self._motor_station_summary = QtWidgets.QLabel()
        self._motor_station_summary.setWordWrap(True)
        fl.addRow("Station calibration:", self._motor_station_summary)
        self._lift_positions = QtWidgets.QLabel()
        self._lift_positions.setWordWrap(True)
        self._lift_positions.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        fl.addRow("Lift positions:", self._lift_positions)

        fl.addRow(_sec_hdr("Stage Speeds"))

        self._ch_speed_xy = QtWidgets.QDoubleSpinBox()
        self._ch_speed_xy.setRange(1, 100)
        self._ch_speed_xy.setValue(20)
        self._ch_speed_xy.setSuffix(" %")
        fl.addRow("XY traverse speed:", self._ch_speed_xy)

        self._ch_speed_z = QtWidgets.QDoubleSpinBox()
        self._ch_speed_z.setRange(1, 100)
        self._ch_speed_z.setValue(15)
        self._ch_speed_z.setSuffix(" %")
        fl.addRow("Z up/down speed:", self._ch_speed_z)

        fl.addRow(_sec_hdr("Home Position"))

        self._ch_home_x = QtWidgets.QDoubleSpinBox()
        self._ch_home_x.setRange(-999, 999)
        self._ch_home_x.setValue(0.0)
        self._ch_home_x.setSuffix(" mm")
        fl.addRow("Home X:", self._ch_home_x)

        self._ch_home_y = QtWidgets.QDoubleSpinBox()
        self._ch_home_y.setRange(-999, 999)
        self._ch_home_y.setValue(0.0)
        self._ch_home_y.setSuffix(" mm")
        fl.addRow("Home Y:", self._ch_home_y)

        self._ch_home_z = QtWidgets.QDoubleSpinBox()
        self._ch_home_z.setRange(-999, 999)
        self._ch_home_z.setValue(0.0)
        self._ch_home_z.setSuffix(" mm")
        fl.addRow("Home Z (inserted):", self._ch_home_z)

        fl.addRow(_sec_hdr("Safety"))

        self._ch_soft_limits = QtWidgets.QCheckBox("Enable software travel limits")
        self._ch_soft_limits.setChecked(True)
        fl.addRow("", self._ch_soft_limits)

        self._ch_limit_stop = QtWidgets.QCheckBox("Stop on limit-switch contact (halt all motion)")
        self._ch_limit_stop.setChecked(True)
        fl.addRow("", self._ch_limit_stop)

        scroll.setWidget(inner)
        vl = QtWidgets.QVBoxLayout(w)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(scroll)
        return w

    # ── Calibration tab ────────────────────────────────────────────────────────
    def _build_calibration_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)

        inner = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(inner)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        fl.addRow(_sec_hdr("Cal Rod Reference"))

        self._cal_rod_moment = QtWidgets.QDoubleSpinBox()
        self._cal_rod_moment.setRange(1e-12, 1.0)
        self._cal_rod_moment.setDecimals(8)
        self._cal_rod_moment.setValue(1.234e-5)
        self._cal_rod_moment.setSuffix(" A·m²")
        fl.addRow("Cal rod moment:", self._cal_rod_moment)

        self._cal_date = QtWidgets.QDateEdit()
        self._cal_date.setCalendarPopup(True)
        self._cal_date.setDate(QtCore.QDate.currentDate())
        fl.addRow("Calibration date:", self._cal_date)

        fl.addRow(_sec_hdr("SQUID Sensitivity Factors"))

        self._cal_x = QtWidgets.QDoubleSpinBox()
        self._cal_x.setRange(-1_000_000, 1_000_000)
        self._cal_x.setDecimals(6)
        self._cal_x.setValue(1.0)
        fl.addRow("X-axis cal factor:", self._cal_x)

        self._cal_y = QtWidgets.QDoubleSpinBox()
        self._cal_y.setRange(-1_000_000, 1_000_000)
        self._cal_y.setDecimals(6)
        self._cal_y.setValue(1.0)
        fl.addRow("Y-axis cal factor:", self._cal_y)

        self._cal_z = QtWidgets.QDoubleSpinBox()
        self._cal_z.setRange(-1_000_000, 1_000_000)
        self._cal_z.setDecimals(6)
        self._cal_z.setValue(1.0)
        fl.addRow("Z-axis cal factor:", self._cal_z)

        self._range_factor = QtWidgets.QDoubleSpinBox()
        self._range_factor.setRange(1e-12, 1.0)
        self._range_factor.setDecimals(8)
        self._range_factor.setValue(1e-5)
        fl.addRow("Range factor:", self._range_factor)

        fl.addRow(_sec_hdr("Background Subtraction"))

        self._bg_x = QtWidgets.QDoubleSpinBox()
        self._bg_x.setRange(-10, 10)
        self._bg_x.setDecimals(6)
        self._bg_x.setValue(0.0)
        fl.addRow("Background X (V):", self._bg_x)

        self._bg_y = QtWidgets.QDoubleSpinBox()
        self._bg_y.setRange(-10, 10)
        self._bg_y.setDecimals(6)
        self._bg_y.setValue(0.0)
        fl.addRow("Background Y (V):", self._bg_y)

        self._bg_z = QtWidgets.QDoubleSpinBox()
        self._bg_z.setRange(-10, 10)
        self._bg_z.setDecimals(6)
        self._bg_z.setValue(0.0)
        fl.addRow("Background Z (V):", self._bg_z)

        self._bg_subtract = QtWidgets.QCheckBox("Apply background subtraction to all readings")
        fl.addRow("", self._bg_subtract)

        scroll.setWidget(inner)
        vl = QtWidgets.QVBoxLayout(w)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(scroll)
        return w

    # ── Sequence tab ───────────────────────────────────────────────────────────
    def _build_sequence_tab(self) -> QtWidgets.QWidget:
        """Per-step-type time estimate inputs for the runtime estimator."""
        w = QtWidgets.QWidget()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)

        inner = QtWidgets.QWidget()
        fl = QtWidgets.QFormLayout(inner)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(10)
        fl.setLabelAlignment(QtCore.Qt.AlignRight)

        fl.addRow(_sec_hdr("Step Time Estimates (seconds)"))
        note = QtWidgets.QLabel(
            "These estimates are used to compute estimated sequence run time "
            "and display a live countdown in the status bar."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #7a6f6e; font-size: 12px;")
        fl.addRow(note)

        def _spin(default: int) -> QtWidgets.QSpinBox:
            s = QtWidgets.QSpinBox()
            s.setRange(5, 7200)
            s.setSingleStep(10)
            s.setSuffix(" s")
            s.setValue(default)
            return s

        self._seq_nrm  = _spin(120);  fl.addRow("NRM measurement:",           self._seq_nrm)
        self._seq_af   = _spin(180);  fl.addRow("AF demagnetisation step:",   self._seq_af)
        self._seq_tt   = _spin(600);  fl.addRow("Thermal (TT/TH) step:",      self._seq_tt)
        self._seq_irm  = _spin(300);  fl.addRow("IRM acquisition step:",       self._seq_irm)
        self._seq_arm  = _spin(240);  fl.addRow("ARM acquisition step:",       self._seq_arm)
        self._seq_rrm  = _spin(200);  fl.addRow("RRM step:",                   self._seq_rrm)
        self._seq_ptrm = _spin(600);  fl.addRow("pTRM check step:",            self._seq_ptrm)
        self._seq_def  = _spin(120);  fl.addRow("Default (unknown type):",     self._seq_def)

        scroll.setWidget(inner)
        vl = QtWidgets.QVBoxLayout(w)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.addWidget(scroll)
        return w

    # ── Config I/O ────────────────────────────────────────────────────────────

    def load_from_config(self, cfg: AppConfig) -> None:
        """Populate all widgets from *cfg*."""
        g = cfg.general
        self._data_dir.setText(g.data_dir)
        self._sample_dir.setText(g.sample_dir)
        self._backup_dir.setText(g.backup_dir)
        self._operator.setText(g.operator)
        self._lab_name.setText(g.lab_name)
        self._instrument_name.setText(g.instrument_name)
        self._nocomm_chk.setChecked(g.nocomm)
        self._auto_save.setChecked(g.auto_save)

        sq = cfg.squid
        self._squid_port.setCurrentText(sq.port)
        self._squid_baud.setCurrentText(str(sq.baud))
        self._squid_range.setCurrentText(sq.range_label)
        self._squid_samples.setValue(sq.samples_per_pos)
        self._holder_model.setCurrentText(sq.holder_model)
        self._holder_drift_factor.setValue(sq.holder_drift_factor)
        self._holder_sigma_factor.setValue(sq.holder_sigma_factor)
        self._squid_settle.setValue(sq.settle_time)
        self._csd_limit.setValue(cfg.measurement_checks.csd_limit_deg)

        ia = cfg.irm_arm
        self._irm_max_field.setValue(ia.irm_max_field)
        self._irm_axis.setCurrentText({"X axis":"X","Y axis":"Y","Z axis":"Z (up-axis)"}.get(ia.irm_axis,ia.irm_axis))
        self._irm_ramp.setCurrentText(ia.irm_ramp)
        self._irm_steps.setValue(ia.irm_steps)
        self._irm_voltage_slope.setValue(ia.irm_voltage_slope)
        self._irm_voltage_intercept.setValue(ia.irm_voltage_intercept)
        self._irm_max_voltage.setValue(ia.irm_max_voltage)
        pulse = cfg.pulse_irm
        self._pulse_calibration_summary.setText(
            f"{pulse.system or 'Not configured'}; axial {'enabled' if pulse.axial_enabled else 'disabled'}, transverse {'enabled' if pulse.transverse_enabled else 'disabled'}, "
            f"backfield {'enabled' if pulse.backfield_enabled else 'disabled'}.\n"
            f"Axial field limit {pulse.axial_max_mT:g} mT; capacitor limit {pulse.axial_capacitor_max_v:g} V. "
            f"Transverse field limit {pulse.transverse_max_mT:g} mT; capacitor limit {pulse.transverse_capacitor_max_v:g} V.\n"
            f"MCC board {pulse.board}, DAC {pulse.dac_channel}, capacitor ADC {pulse.capacitor_adc_channel}, fire/trim bits {pulse.fire_bit}/{pulse.trim_bit}.\n"
            f"Coil position {pulse.coil_position}; calibration: {pulse.calibration_source or 'not configured'}. "
            "Pulse charge and discharge use calibrated readback; ramp and incremental step settings apply to simulation."
        )
        for control in (self._irm_ramp,self._irm_steps,self._irm_voltage_slope,self._irm_voltage_intercept,self._irm_max_voltage):
            control.setEnabled(cfg.general.nocomm or not pulse.calibration_source)
        self._arm_peak_af.setValue(ia.arm_peak_af)
        self._arm_bias.setValue(ia.arm_bias)
        self._arm_calibration_summary.setText(
            f"{'Enabled' if ia.arm_enabled else 'Disabled'}; bias limit {ia.arm_bias_max_mT:g} mT; "
            f"{ia.arm_voltage_per_mT:g} V/mT; voltage limit {ia.arm_voltage_max:g} V.\n"
            f"MCC board {ia.arm_board}, DAC {ia.arm_dac_channel}, active-low gate {ia.arm_gate_bit}.\n"
            f"Calibration: {ia.arm_calibration_source or 'not configured'}. ARM uses one axial AF pass."
        )

        af = cfg.af_demag
        self._af_board.setValue(af.board)
        self._relay_wiring.legacy = {"axial_relay_mask": af.axial_relay_mask, "transverse_relay_mask": af.transverse_relay_mask}
        self._relay_wiring.refresh()
        self._af_peak.setValue(af.peak)
        self._af_ramp_speed.setCurrentText(af.ramp_speed)
        self._af_settle.setValue(af.settle)
        self._af_tumble.setChecked(af.tumble)
        self._af_tumble_pause.setValue(af.tumble_pause)
        self._af_calibration_summary.setText(
            f"{'Enabled' if af.enabled else 'Disabled'} {af.system}; coil position {af.coil_position}.\n"
            f"Axial: {len(af.axial_calibration)} points, {af.axial_frequency_hz:g} Hz, {af.axial_min_mT:g}–{af.axial_max_mT:g} mT.\n"
            f"Transverse: {len(af.transverse_calibration)} points, {af.transverse_frequency_hz:g} Hz, {af.transverse_min_mT:g}–{af.transverse_max_mT:g} mT.\n"
            f"Calibration: {af.calibration_source or 'not configured'}.\n"
            "Live AF uses all three passes; AFZ uses the axial pass. Calibrated timing comes from the imported profile."
        )

        v = cfg.vacuum
        self._vac_port.setCurrentText(v.port)
        self._vac_baud.setCurrentText(str(v.baud))
        self._vac_target.setValue(v.target_pressure)
        self._vac_warn.setValue(v.warn_threshold)
        self._vac_auto_pump.setChecked(v.auto_pump)
        self._vac_poll.setValue(v.poll_interval)
        self._vac_approved.setChecked(v.output_only_approved is True)
        self._vac_approver.setText(v.output_only_approver)
        self._vac_approved_on.setText(v.output_only_date or "Not approved")

        susc = cfg.susceptibility
        self._susc_enabled.setChecked(susc.enabled)
        self._susc_port.setCurrentText(susc.port)
        self._susc_baud.setCurrentText(str(susc.baud))
        self._susc_parity.setCurrentText(susc.parity)
        self._susc_bytesize.setValue(susc.bytesize)
        self._susc_stopbits.setCurrentText(f"{susc.stopbits:g}")
        self._susc_timeout.setValue(susc.response_timeout)
        self._susc_scale.setValue(susc.scale_factor)
        self._susc_moment_factor.setValue(susc.moment_factor_cgs)
        self._susc_coil_position.setValue(susc.coil_position)

        df = cfg.data_files
        self._df_format.setCurrentText(df.format)
        self._df_naming.setCurrentText(df.naming)
        self._df_decimals.setValue(df.decimals)
        self._df_auto_save.setChecked(df.auto_save)
        self._df_auto_append.setChecked(df.auto_append)
        self._df_backup.setChecked(df.backup)
        self._df_write_header.setChecked(df.write_header)
        self._df_write_meta.setChecked(df.write_meta)

        ch = cfg.changer
        self._ch_port.setCurrentText(ch.port)
        self._ch_baud.setCurrentText(str(ch.baud))
        self._ch_speed_xy.setValue(ch.speed_xy)
        self._ch_speed_z.setValue(ch.speed_z)
        station = cfg.motor_station
        imported = bool(station.calibration_source)
        for control in (self._ch_port, self._ch_baud, self._ch_speed_xy, self._ch_speed_z):
            control.setEnabled(not imported)
        if imported:
            self._ch_baud.setCurrentText(str(station.baud))
            wiring = "; ".join(f"{axis}: {port} @{station.addresses.get(axis, '?')}" for axis, port in station.ports.items())
            summary = [wiring, f"Native speeds and travel calibration from {station.calibration_source}"]
            limits = [f"{label} {value:,d} counts" for label, value in (
                ("Carriage limit", station.lift_min_counts), ("Floor obstruction", station.lift_floor_counts),
            ) if type(value) is int and value < 0]
            if limits:
                summary.append(" · ".join(limits))
            self._motor_station_summary.setText("\n".join(summary))
        else:
            self._motor_station_summary.setText("No native station calibration imported.")
        self.show_lift_positions(cfg)
        self._ch_home_x.setValue(ch.home_x)
        self._ch_home_y.setValue(ch.home_y)
        self._ch_home_z.setValue(ch.home_z)
        self._ch_soft_limits.setChecked(ch.soft_limits)
        self._ch_limit_stop.setChecked(ch.limit_stop)

        cal = cfg.calibration
        self._cal_rod_moment.setValue(cal.cal_rod_moment)
        if cal.cal_date_iso:
            try:
                from datetime import date as _date
                d = _date.fromisoformat(cal.cal_date_iso)
                self._cal_date.setDate(QtCore.QDate(d.year, d.month, d.day))
            except ValueError:
                pass
        self._cal_x.setValue(cal.cal_x)
        self._cal_y.setValue(cal.cal_y)
        self._cal_z.setValue(cal.cal_z)
        self._range_factor.setValue(cal.range_factor)
        self._bg_x.setValue(cal.bg_x)
        self._bg_y.setValue(cal.bg_y)
        self._bg_z.setValue(cal.bg_z)
        self._bg_subtract.setChecked(cal.bg_subtract)

        seq = cfg.sequence
        self._seq_nrm.setValue(seq.NRM)
        self._seq_af.setValue(seq.AF)
        self._seq_tt.setValue(seq.TT)
        self._seq_irm.setValue(seq.IRM)
        self._seq_arm.setValue(seq.ARM)
        self._seq_rrm.setValue(seq.RRM)
        self._seq_ptrm.setValue(seq.PTRM)
        self._seq_def.setValue(seq.default)

    def save_to_config(self, cfg: AppConfig) -> None:
        """Read all widget values into *cfg* (mutates in-place)."""
        g = cfg.general
        g.data_dir    = self._data_dir.text()
        g.sample_dir  = self._sample_dir.text()
        g.backup_dir  = self._backup_dir.text()
        g.operator    = self._operator.text()
        g.lab_name    = self._lab_name.text()
        g.instrument_name = self._instrument_name.text().strip()
        g.nocomm      = self._nocomm_chk.isChecked()
        g.auto_save   = self._auto_save.isChecked()

        sq = cfg.squid
        sq.port            = self._squid_port.currentText()
        sq.baud            = int(self._squid_baud.currentText())
        sq.range_label     = self._squid_range.currentText()
        sq.samples_per_pos = self._squid_samples.value()
        sq.holder_model = self._holder_model.currentText()
        sq.holder_drift_factor = self._holder_drift_factor.value()
        sq.holder_sigma_factor = self._holder_sigma_factor.value()
        sq.settle_time     = self._squid_settle.value()
        cfg.measurement_checks.csd_limit_deg = self._csd_limit.value()

        ia = cfg.irm_arm
        ia.irm_max_field = self._irm_max_field.value()
        ia.irm_axis      = self._irm_axis.currentText()
        ia.irm_ramp      = self._irm_ramp.currentText()
        ia.irm_steps     = self._irm_steps.value()
        ia.irm_voltage_slope = self._irm_voltage_slope.value()
        ia.irm_voltage_intercept = self._irm_voltage_intercept.value()
        ia.irm_max_voltage = self._irm_max_voltage.value()
        ia.arm_peak_af   = self._arm_peak_af.value()
        ia.arm_bias      = self._arm_bias.value()

        af = cfg.af_demag
        af.board        = self._af_board.value()
        af.peak         = self._af_peak.value()
        af.ramp_speed   = self._af_ramp_speed.currentText()
        af.settle       = self._af_settle.value()
        af.tumble       = self._af_tumble.isChecked()
        af.tumble_pause = self._af_tumble_pause.value()

        v = cfg.vacuum
        v.port            = self._vac_port.currentText()
        v.baud            = int(self._vac_baud.currentText())
        v.target_pressure = self._vac_target.value()
        v.warn_threshold  = self._vac_warn.value()
        v.auto_pump       = self._vac_auto_pump.isChecked()
        v.poll_interval   = self._vac_poll.value()
        approver = self._vac_approver.text().strip()
        approved = self._vac_approved.isChecked() and bool(approver)
        if not approved:
            v.output_only_date = ""
        elif v.output_only_approved is not True or approver != v.output_only_approver or not v.output_only_date:
            v.output_only_date = date.today().isoformat()
        v.output_only_approved = approved
        v.output_only_approver = approver

        susc = cfg.susceptibility
        susc.enabled = self._susc_enabled.isChecked()
        susc.port = self._susc_port.currentText().strip()
        susc.baud = int(self._susc_baud.currentText())
        susc.parity = self._susc_parity.currentText()
        susc.bytesize = self._susc_bytesize.value()
        susc.stopbits = float(self._susc_stopbits.currentText())
        susc.response_timeout = self._susc_timeout.value()
        susc.scale_factor = self._susc_scale.value()
        susc.moment_factor_cgs = self._susc_moment_factor.value()
        susc.coil_position = self._susc_coil_position.value()

        df = cfg.data_files
        df.format       = self._df_format.currentText()
        df.naming       = self._df_naming.currentText()
        df.decimals     = self._df_decimals.value()
        df.auto_save    = self._df_auto_save.isChecked()
        df.auto_append  = self._df_auto_append.isChecked()
        df.backup       = self._df_backup.isChecked()
        df.write_header = self._df_write_header.isChecked()
        df.write_meta   = self._df_write_meta.isChecked()

        ch = cfg.changer
        ch.port        = self._ch_port.currentText()
        ch.baud        = int(self._ch_baud.currentText())
        ch.speed_xy    = self._ch_speed_xy.value()
        ch.speed_z     = self._ch_speed_z.value()
        ch.home_x      = self._ch_home_x.value()
        ch.home_y      = self._ch_home_y.value()
        ch.home_z      = self._ch_home_z.value()
        ch.soft_limits = self._ch_soft_limits.isChecked()
        ch.limit_stop  = self._ch_limit_stop.isChecked()

        cal = cfg.calibration
        cal.cal_rod_moment = self._cal_rod_moment.value()
        qd = self._cal_date.date()
        cal.cal_date_iso = f"{qd.year():04d}-{qd.month():02d}-{qd.day():02d}"
        cal.cal_x        = self._cal_x.value()
        cal.cal_y        = self._cal_y.value()
        cal.cal_z        = self._cal_z.value()
        cal.range_factor = self._range_factor.value()
        cal.bg_x         = self._bg_x.value()
        cal.bg_y         = self._bg_y.value()
        cal.bg_z         = self._bg_z.value()
        cal.bg_subtract  = self._bg_subtract.isChecked()

        seq = cfg.sequence
        seq.NRM     = self._seq_nrm.value()
        seq.AF      = self._seq_af.value()
        seq.TH      = self._seq_tt.value()
        seq.TT      = self._seq_tt.value()
        seq.IRM     = self._seq_irm.value()
        seq.ARM     = self._seq_arm.value()
        seq.RRM     = self._seq_rrm.value()
        seq.PTRM    = self._seq_ptrm.value()
        seq.default = self._seq_def.value()

    def show_lift_positions(self, cfg: AppConfig) -> None:
        motion = cfg.motion
        positions = f"SampleTop {motion.sample_top} counts · SampleBottom {motion.sample_bottom} counts"
        source = motion.sample_bottom_source
        if isinstance(source, dict) and source and source.get("counts", motion.sample_bottom) == motion.sample_bottom:
            stamp = str(source.get("survey", "")).removeprefix("tray-survey-")[:8]
            try:
                day = date.fromisoformat(stamp).isoformat()
            except ValueError:
                day = str(source.get("set_at", ""))[:10]
            method = str(source.get("method", "")).replace(" sigma", "σ")
            cups = len(source.get("cups_used", []))
            positions += f"\nfrom tray survey {day}, {method}, {cups} cup{'s' if cups != 1 else ''}"
        positions += f"\nMeasPos {motion.meas_pos} counts"
        source = motion.meas_pos_source
        if isinstance(source, dict) and source and source.get("counts") == motion.meas_pos:
            positions += f", from SQUID height survey {source.get('survey', '')}"
        self._lift_positions.setText(positions)

    # ── Actions ───────────────────────────────────────────────────────────────
    def _settings_change_blocked(self, title: str, *, nocomm: bool = False) -> bool:
        check = getattr(self.window(), "_operating_mode_change_blocker", None)
        reason = check(nocomm) if callable(check) else ""
        if reason:
            QtWidgets.QMessageBox.warning(self, title, reason)
        return bool(reason)

    def _apply_settings(self, candidate: AppConfig, title: str) -> bool:
        if self._settings_change_blocked(title, nocomm=candidate.general.nocomm):
            return False
        try:
            candidate.save()
        except OSError as exc:
            QtWidgets.QMessageBox.critical(self, title, f"Settings could not be saved:\n{exc}")
            return False
        mw = self.window()
        mw.config = candidate
        mode_button = getattr(mw, "_nocomm_btn", None)
        if mode_button is not None:
            with QtCore.QSignalBlocker(mode_button):
                mode_button.setChecked(candidate.general.nocomm)
        if hasattr(mw, "_on_nocomm_toggled"):
            mw._on_nocomm_toggled(candidate.general.nocomm)
        if hasattr(mw, "_estimator"):
            mw._estimator.step_times = candidate.sequence.as_estimator_dict()
        return True

    def _save(self) -> None:
        mw = self.window()
        if not hasattr(mw, "config"):
            return
        if self._vac_approved.isChecked() and not self._vac_approver.text().strip():
            QtWidgets.QMessageBox.warning(self, "Settings", "Nothing was saved. “Allow queue runs with no pressure "
                                          "reading” needs a name. Fill in Approved by on the Vacuum tab, or untick the box.")
            return
        candidate = deepcopy(mw.config)
        self.save_to_config(candidate)
        if not self._apply_settings(candidate, "Settings"):
            return
        QtWidgets.QMessageBox.information(self, "Settings", "Settings saved.")

    def _revert(self) -> None:
        mw = self.window()
        if hasattr(mw, "navigate_to"):
            mw.navigate_to("dashboard")

    def _import_vb6_ini(self) -> None:
        mw = self.window()
        if not hasattr(mw, "config"):
            QtWidgets.QMessageBox.warning(self, "Import VB6 INI", "Unable to access application settings model.")
            return
        if self._settings_change_blocked("Import VB6 INI"):
            return

        initial_dir = ""
        cfg = getattr(mw, "config", None)
        if hasattr(cfg, "general"):
            general = cfg.general
            if general.data_dir:
                initial_dir = general.data_dir
            elif general.backup_dir:
                initial_dir = general.backup_dir
            elif general.sample_dir:
                initial_dir = general.sample_dir

        if not initial_dir:
            initial_dir = str(Path.home())

        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Import VB6 INI",
            initial_dir,
            "INI Files (*.ini *.INI);;All Files (*)",
        )
        if not selected:
            return

        candidate = deepcopy(mw.config)
        try:
            report = import_vb6_ini(candidate, selected)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Import VB6 INI", f"Import failed:\n{exc}")
            return

        # An INI from a running station has No-Comm off. Importing must not open its hardware.
        kept_nocomm = mw.config.general.nocomm and not candidate.general.nocomm
        if kept_nocomm:
            candidate.general.nocomm = True

        folder_notes = clear_missing_folders(candidate)
        changes = bench_port_changes(candidate)
        if changes:
            lines = "\n".join(f"{label}: {old or 'none'} in the file, {new} in use here" for _, label, old, new in changes)
            answer = QtWidgets.QMessageBox.question(
                self, "Use This PC's Ports",
                "The INI's COM ports differ from the ones XYZ Control and VRM Logger use on this PC.\n\n"
                f"{lines}\n\nUse this PC's ports?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.Yes)
            if answer == QtWidgets.QMessageBox.StandardButton.Yes:
                apply_bench_ports(candidate, changes)
            else:
                changes = []

        if not self._apply_settings(candidate, "Import VB6 INI"):
            return
        self.load_from_config(candidate)

        summary_lines = [f"Imported legacy VB6 INI: {Path(selected).name}"]
        summary_lines.append(f"Mapped fields: {len(report.mapped_fields)}")
        if report.unmapped_fields:
            summary_lines.append(f"Unmapped fields: {len(report.unmapped_fields)}")
        if changes:
            summary_lines.append("Ports used on this PC: " + ", ".join(f"{label} {new}" for _, label, _, new in changes))
        if kept_nocomm:
            summary_lines.append("No-Comm stays on. Turn it off when you are ready to use the hardware.")
        summary_lines.extend(folder_notes)
        missing = candidate.general.data_dir
        if missing and not Path(missing).is_dir():
            summary_lines.append(f"The data folder {missing} isn't on this PC. Choose one in General.")
        if report.warnings:
            summary_lines.append("")
            summary_lines.append("Warnings:")
            summary_lines.extend(f"• {w}" for w in report.warnings[:15])
            if len(report.warnings) > 15:
                summary_lines.append(f"… and {len(report.warnings) - 15} additional warnings.")
        message = "\n".join(summary_lines)
        QtWidgets.QMessageBox.information(self, "Import VB6 INI", message)

    def _backup_start_directory(self, cfg: AppConfig) -> str:
        return (
            cfg.general.backup_dir.strip()
            or cfg.general.data_dir.strip()
            or str(AppConfig.default_path().parent)
        )

    def _export_backup(self) -> Path | None:
        """Export the currently saved model, excluding unsaved widget edits."""

        mw = self.window()
        cfg = getattr(mw, "config", None)
        if not isinstance(cfg, AppConfig):
            QtWidgets.QMessageBox.warning(
                self, "Export Settings Backup", "Unable to access application settings model."
            )
            return None
        suggested = str(Path(self._backup_start_directory(cfg)) / "rapid-settings-backup.json")
        selected, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Settings Backup",
            suggested,
            "RAPID settings backup (*.json)",
        )
        if not selected:
            return None
        target = Path(selected)
        if target.suffix.lower() != ".json":
            target = target.with_suffix(".json")
        try:
            write_config_backup(cfg, target)
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.critical(
                self, "Export Settings Backup", f"Backup failed:\n{exc}"
            )
            return None
        QtWidgets.QMessageBox.information(
            self,
            "Export Settings Backup",
            f"Saved the current persisted settings to:\n{target}\n\n"
            "Unsaved edits in this panel were not included.",
        )
        return target

    def _restore_backup(self) -> bool:
        """Validate a backup and close RAPID before using the new configuration."""

        mw = self.window()
        current = getattr(mw, "config", None)
        if not isinstance(current, AppConfig):
            QtWidgets.QMessageBox.warning(
                self, "Restore Settings Backup", "Unable to access application settings model."
            )
            return False
        if self._settings_change_blocked("Restore Settings Backup"):
            return False
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Restore Settings Backup",
            self._backup_start_directory(current),
            "RAPID settings backup (*.json)",
        )
        if not selected:
            return False
        try:
            restored = read_config_backup(selected)
        except ValueError as exc:
            QtWidgets.QMessageBox.critical(
                self, "Restore Settings Backup", f"Restore refused:\n{exc}"
            )
            return False
        if (
            QtWidgets.QMessageBox.question(
                self,
                "Restore Settings Backup",
                "Restore this backup and close RAPID? The restored settings will be used the next time RAPID opens.",
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            != QtWidgets.QMessageBox.StandardButton.Yes
        ):
            return False
        return mw._restore_settings_and_close(restored)
