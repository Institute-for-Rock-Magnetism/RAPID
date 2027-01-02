"""Text pagination, STAT tables and the VB6 AF ramp XML format."""

from datetime import datetime
import json
import math
from pathlib import Path
from xml.etree import ElementTree as ET

from .block_statistics import block_collection_statistics
from .io.sequence_io import _atomic_write_text
from .specimen_reduction import reduce_specimen, specimen_action
from .specimen_orientation import specimen_directions


STAT_HEADER = "Sample     Sig/Drift     Sig/Holder     Sig/Ind     Sig/Noise     CSD     HorizErrAng     Up/Down"
STAT_KEYS = ("sig_drift", "sig_holder", "sig_induced", "sig_noise", "fischer_sd_deg", "error_horizontal_deg")


def _vb6_number(number):
    value = float(number)
    if not math.isfinite(value):
        raise ValueError("VB6 reports require finite statistics.")
    value = min(99999, max(-9999, value))
    if round(value, 1) >= 1000 or round(value, 1) <= -100:
        return f"{value:05.0f}"
    return f"{value:05.1f}"


def write_stat_table(path, rows):
    lines = [STAT_HEADER]
    for sample, stats in rows:
        if not sample.strip() or any(character in sample for character in "\r\n\t\f"):
            raise ValueError("Invalid specimen name for the STAT table.")
        ratio = float(stats["up_to_down"])
        if not math.isfinite(ratio):
            raise ValueError("Per-treatment Up/Down ratio must be finite.")
        lines.append("     ".join([sample, *[_vb6_number(stats[key]) for key in STAT_KEYS], f"{ratio:.3f}"]))
    _atomic_write_text(Path(path), "\r\n".join(lines) + "\r\n")


def _triplet(values):
    return "\t".join(f"{value:.6g}" for value in values)


def measurement_report_sections(meta, step, blocks):
    """Build the VB6 measurement and statistics print sections from accepted data."""
    blocks = tuple(blocks)
    stats = block_collection_statistics(blocks)
    block = blocks[-1]
    reduced = reduce_specimen(block)
    directions = []
    for vector in reduced.holder_frame_raw:
        direction = specimen_directions(vector, meta, label=step.demag_label, raw_squid=True).core
        directions.append("\t\t" + _triplet((*vector, direction.dec, direction.inc)))
    heading = f"Sample - {meta.name}   {step.demag_label}   {specimen_action(block)}"
    measurement = [
        "", "Measurement:", heading, "", "\t\tXZero\t\tYZero\t\tZZero",
        "First:\t\t" + _triplet(block.zero_before), "Second:\t\t" + _triplet(block.zero_after), "",
        "\t\tX\t\tY\t\tZ\t\tDec:\t\tInc:", *directions, "",
        "\t\tAvg. X\t\tAvg. Y\t\tAvg. Z", "\t\t" + _triplet(stats.mean_raw), "",
        f"Signal / Drift:  \t{stats.sig_drift:.6g}", f"Signal / Holder: \t{stats.sig_holder:.6g}",
        f"Signal / Induced:\t{stats.sig_induced:.6g}", "",
    ]
    sd, holder = stats.axis_sd_raw, reduced.holder_average_raw
    intensity = step.intensity_emu_per_cm3 if step.intensity_emu_per_cm3 is not None else step.moment
    statistics = [
        "", "Statistics:", heading, "", f"sdX: {sd[0]:.6g}\tsdy: {sd[1]:.6g}\tsdz: {sd[2]:.6g}", "",
        f"Signal / Noise:  \t{stats.sig_noise:.6g}", f"Signal / Holder: \t{stats.sig_holder:.6g}",
        f"Signal / Induced:\t{stats.sig_induced:.6g}", f"Moment / Vol:    \t{intensity:.6g}", "",
        f"Holder x: {holder[0]:.6g}\tHolder y: {holder[1]:.6g}\tHolder z: {holder[2]:.6g}", "",
        "\t\tCore\t\tGeog.\t\tBedding",
        "Dec:\t\t" + _triplet((step.crdec, step.gdec, step.sdec)),
        "Inc:\t\t" + _triplet((step.crinc, step.ginc, step.sinc)), "",
    ]
    return ((21, measurement), (19, statistics))


def write_paginated_report(path, sections):
    pages, page = [], []
    for reserved, lines in sections:
        if not len(lines) <= reserved <= 80 or any("\n" in line or "\r" in line or "\f" in line for line in lines):
            raise ValueError("Invalid measurement report section.")
        if len(page) + reserved > 80:
            pages.append("\r\n".join(page))
            page = []
        page.extend(lines)
    pages.append("\r\n".join(page))
    _atomic_write_text(Path(path), "\r\n\f\r\n".join(pages) + "\r\n")


def export_measurement_reports(provenance_path, report_path):
    from .acquisition_evidence import restore_block
    from .io.specimen_reader import read_specimen
    from .measurement_progress import MeasurementProgress
    from .specimen_paths import RECORD_PREFIX, contained_path

    provenance_path, report_path = Path(provenance_path), Path(report_path)
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    reference = provenance.get("acquisition_progress")
    if not reference or provenance.get("schema") != "rapidpy.measurement.provenance.v1":
        raise ValueError("Select a published measurement provenance file with accepted acquisitions.")
    specimen = provenance["specimen"]
    progress = MeasurementProgress.open_existing(provenance_path.parent, reference["identity_sha256"])
    if progress.identity["specimen"] != specimen or progress.identity["simulated"] is not False:
        raise ValueError("The report requires accepted live acquisition evidence for the selected specimen.")
    captures = progress.accepted_steps()
    source = contained_path(provenance_path.parent, specimen)
    if provenance_path.name.startswith(RECORD_PREFIX):
        source = source.with_name(RECORD_PREFIX + source.name)
    meta, steps = read_specimen(source, validate_format=True)
    current = steps[-len(captures):]
    if [step.demag_label for step in current] != [capture["label"] for capture in captures]:
        raise ValueError("Saved specimen labels do not match the accepted acquisition sequence.")
    sections, tables = [], []
    final_stats = {item["step_index"]: item for item in provenance.get("block_collection_statistics", [])}
    for capture, step in zip(captures, current):
        if not capture["blocks"]:
            continue
        sections.extend(measurement_report_sections(meta, step, [restore_block(block) for block in capture["blocks"]]))
        index = capture["index"]
        stats = final_stats.get(index, capture["block_statistics"])
        tables.append((report_path.with_name(report_path.stem + "-stats") / f"{index + 1:03d}.stat", stats))
    if not sections:
        raise ValueError("No bracketed measurements are available to report.")
    write_paginated_report(report_path, sections)
    for path, stats in tables:
        write_stat_table(path, [(specimen, stats)])
    return len(tables)


def af_ramp_xml(request, result, board, limits, *, started, ended, field, successful):
    stamp = "%Y/%m/%d, %H:%M:%S"
    coil = request.active_coil
    ramp = ET.Element("af_ramp_log", coil=coil, successful=str(successful), ramp_started=started.strftime(stamp),
                      ramp_ended=ended.strftime(stamp), program_duration_in_secs=str((ended - started).total_seconds()))
    ET.SubElement(ramp, "peak_values", field=field, target_voltage=f"{request.peak_monitor_voltage:g} V",
                  actual_voltage=f"{result.monitor_peak_v:g} V")
    durations = ET.SubElement(ramp, "duration", units="msecs")
    for name, count in (("total", result.in_count), ("ramp_up", result.up_count),
                        ("at_peak", result.down_start - result.up_count),
                        ("ramp_down", result.in_count - result.down_start)):
        ET.SubElement(durations, name).text = str(max(0, count) * max(0, result.timestep_s))
    inputs = ET.SubElement(ramp, "inputs", coil=coil)
    outputs = ET.SubElement(ramp, "outputs", coil=coil)

    def parameter(parent, name, kind, index, value):
        ET.SubElement(parent, name, type=kind, number=str(index)).text = str(value)

    prefix = "axial" if coil == "axial" else "trans"
    for name, index, value in (
        ("SLOPE_UP", 31, request.slope_up), ("SLOPE_DOWN", 32, request.slope_down),
        ("PEAKVOLTAGE", 33, request.peak_monitor_voltage), ("FREQ", 34, request.sine_freq_hz),
        ("AC_AMPL_LIMIT", 35, request.ramp_peak_voltage), ("MAX_PEAKVOLTAGE", 37, getattr(limits, prefix + "_monitor_max")),
        ("MAX_RAMPVOLTAGE", 36, getattr(limits, prefix + "_ramp_max")),
    ):
        parameter(inputs, name, "FPAR", index, value)
    mode = {1: "Monitored Ramp", 2: "Get Data, Monitored Ramp", 3: "Clip Test"}
    ET.SubElement(inputs, "RampMode", value=str(request.ramp_mode)).text = mode[request.ramp_mode]
    for name, index, value in (
        ("PORT_SINEOUT", 32, board.ramp_dac_chan), ("PORT_ACCUR", 33, board.monitor_adc_chan),
        ("AFRAMP_PD", 34, round(1_000_000 / request.io_rate_hz * 40)), ("NOISELEVEL", 35, request.noise_level),
        ("PEAKDELAY_PERIODS", 36, round(request.hold_ms * request.sine_freq_hz / 1000)),
        ("NUMPERIODS", 37, round(request.ramp_peak_voltage * request.sine_freq_hz / request.slope_down)),
    ):
        parameter(inputs, name, "PAR", index, value)
    ET.SubElement(inputs, "RampDownMode", value=str(request.ramp_down_mode)).text = (
        "Use # Periods" if request.ramp_down_mode else "Unknown: 0")
    for name, kind, index, value in (
        ("MonitorMax", "FPAR", 4, result.monitor_peak_v), ("OutputMax", "FPAR", 5, result.ramp_peak_v),
        ("ACOUT_TIMESTEP", "FPAR", 6, result.timestep_s), ("NPointsPerPeriod", "FPAR", 7, result.points_per_period),
        ("OUTCOUNT", "PAR", 5, result.out_count), ("MonitorCount", "PAR", 6, result.in_count),
        ("RAMPUPLASTPT", "PAR", 7, result.up_count), ("RAMPDOWNFIRSTPT", "PAR", 8, result.down_start),
        ("ActualSlopeDown", "FPAR", 32, result.down_slope_vps),
    ):
        parameter(outputs, name, kind, index, value)
    return ramp


def write_af_xml_log(path, ramp_entries, *, created=None):
    created = created or datetime.now()
    root = ET.Element("logs", file_created=created.strftime("%Y/%m/%d, %H:%M:%S"))
    root.extend(ramp_entries)
    ET.indent(root)
    _atomic_write_text(Path(path), '<?xml version="1.0"?>\r\n' + ET.tostring(root, encoding="unicode") + "\r\n")
