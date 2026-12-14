# Field relay shutdown audit

Reviewed 2026-12-14. Source changes were exercised with fake drivers and offscreen Qt. Physical relay contacts, coil current and station hardware have not been tested. This is not a release or installation record.

## What counts as off

* **AF off** means the existing ADwin has stopped its processes, both DAC zero writes were acknowledged, the board was sent the station's `safe_off_word` and the full physical readback matched that word. There is no boot, firmware reload or implicit device discovery on exit. See [the ADwin recovery routine](../../RapidPy/rapidpy_common/adwin_af.py).
* **ARM off** means the bias DAC accepted zero, the settling interval completed and the active-low gate was commanded high and read back as 1. An unverified bias zero blocks the gate change and the shared relay clear.
* **Pulse off** means charge DAC zero, fire inhibited high, trim in the configured bleed state, both bits read back and three consecutive safe capacitor readings. The shared AF/IRM word can then be cleared once the other participating DACs are safe. The independent ARM gate follows its own bias zero and settle interval. Writing zero to every MCC bit would assert active-low controls.
* **Unverified** means the last output may persist. Retry repeats the checks where allowed. Cancel keeps the window open. An explicit **Close anyway (outputs NOT verified)** accepts the risk and does not constitute an off reading. Resolve outstanding recovery in the owning app before further use.

The [station wiring model](../../RapidPy/rapidpy_common/relay_wiring.py) converts the logical engagement mask to a physical word by inverting the bits listed in `active_low`. Logical zero means all relays disengaged. The physical off word sets only those active-low bits high and leaves all unused bits low. Version 1 files remain all active-high. With bit 0 common, bit 1 transverse and bit 2 axial, and bits 1 and 2 active-low, off is `0b000110`. A readback of zero means both coil relays are connected and cannot verify off.

**Power loss or an unbooted ADwin drives the outputs to zero and connects active-low relays. Software cannot prevent this.** On successful boot and process load, the controller immediately writes and checks the station's off word. AF selection follows loading. A failed check blocks process start. See [Relay Wiring Setup](../adwin-comms-user-manual.md#relay-wiring-setup). Polarity support is bench-untested.

DAC verification uses the drivers' acknowledgments. Digital readbacks are board indications. Neither measures contact position or residual coil current.

## Direct relay identification (bench-untested)

1. Keep amplifier drive disabled and the pulse/IRM supply off or disconnected. Stop sine capture, zero both DACs and select limited mode. Open **Relays → Relay Wiring Setup** in the tester, confirm isolation and arm **Raw relay test**.
2. Watch each relay while commanding bit 0 through 5 individually LOW and HIGH. Compare the commanded and read-back words. Record which level engages the contact, assign its role and check **All released**. Unchecked lines use their saved off level during identification.
3. Select **Save**, review the off and selection words, enter the operator name and complete both coil checks and every IRM and unused-line check. Verify **all released** on the relay box after saving.

[The setup session](../../RapidPy/adwin_comms/adwin_comms/relay_wizard.py) holds the diagnostic lease through final verification and file replacement. It refuses pending work, an active IRM indication or unexpected output, nonzero DAC commands and running processes. It verifies both DAC zero acknowledgments without clearing the relays first. Each bit change passes through the current verified off word. Cancel, X and Esc restore the saved wiring. A failed final readback blocks publication. A failed recovery retains the existing unverified-close warning and pending journal. The separate pulse supply requires operator isolation.

## Exit paths

The [hardware journal](../../RapidPy/rapidpy_common/hardware_safety.py) records the app, PID and process creation time before output. A matching live process or an inaccessible process blocks recovery by other processes, including reboot recovery. A missing process or a reused PID allows the usual lease, profile and readback checks. Older records without process identity retain their previous recovery rules. The tester, AF Tuner, AF Clip Test and XYZ Control each take a separate station lock before opening their window. A loopback coil stays under the tester's original manual lease until release. Closing the tester settles that record only after both DAC zero acknowledgments and a matching relay-off readback.

| App and path | Before | After |
|---|---|---|
| ADwin tester, connected idle, manual output, self-test or sine loopback | Waited for work and verified AF off on the retained controller. A layout save error could interrupt close. | Waits for work, then verifies AF off even if layout persistence fails. |
| Tester, failed reconnect or change of device number | Could retain the most recent connection but lose an earlier device. | Checks each retained board by number, including a previously connected board after a failed probe. A failed check stays unverified. |
| Tester, timeout and operator override | A command finishing in the grace period could go straight to exit. A hung thread could cause a forced exit. | Rechecks when the command settles. If the operator overrides and the call remains hung, the existing forced exit remains unverified. No competing driver call. |
| Relay Wiring Setup, Save, Cancel, X, Esc or worker in progress | Normal save and reject verified AF off. Direct dialog completion could bypass cleanup. | Waits for the step and verifies AF off before dismissal, including direct completion. Only verified Save accepts wiring. Override leaves the tester in recovery. |
| AF Tuner and AF Clip Test, idle probe, failed reconnect or changed board | Idle exit with a clear journal could leave the old word selected. | Checks AF off on the original session boards. A changed binding or failed readback prevents a verified close. |
| Tuner and Clip Test, relay test, scan, sweep, capture, stop or exception | Operation cleanup already attempted AF off. Close relied on pending recovery. | Keeps the worker controller, waits for cleanup and verifies AF off even after the journal was settled. A failed recovery goes to the existing warning. |
| RAPID main window, idle close, settings restore, failed connection after use | Could accept an empty journal without checking the live outputs. | Verifies the original connected circuits off before accepting close or saving restored settings. Hardware-to-No-Comm transition checks before dropping handles. |
| RAPID, active worker, Halt or cancellation | Worker recovery depended on treatment and motor connection. An early motor return could skip AF cutoff. | Close waits for workers and owned dialogs. Native return checks fields even with motor transport down. Failed cutoff inhibits the fallback relay reset and sample dropoff. Idle Halt remains a no-op. |
| IRM / ARM Control, idle, completed treatment, Cancel, X or direct completion | Treatment cleanup and error prompt, no idle field verification. | Waits for the treatment and verifies the connected circuits off before successful dismissal. A failed treatment retains the recovery prompt. Main checks again at shutdown. |
| AF with bias, ARM, RRM and durable recovery | Plain bias clear lacked gate readback. A failed zero could still be followed by gate or relay switching. | Verifies ARM off. Failed bias zero allows AF stop and DAC zero only. Rotation stop checks remain in force. |
| Pulse treatment, exception or recovery | Checked discharge and word 0. Fire and trim were write-only on cleanup. A standalone reset could skip AF DAC checks. | Verifies pulse off and native AF off. Failed inhibit, bleed, DAC or discharge verification withholds relay clearing. |
| Queue cutoff, containment, terminal release or restart | Checked ARM gate, AF zeros, discharge and word 0. Failed ARM DAC zero could still allow switching. | Requires bias zero before shared relay clearing. Original station, journal, transfer proof, NRM isolation confirmation and restart checks remain mandatory. An unfinished live queue blocks normal close. |
| Autocal, Clean Coils and transverse probe or scan | Existing station cleanup requests AF off and retains failed evidence. | Same cancellation, station recovery and evidence checks. Main now also checks idle session outputs after workers settle. |
| Main, matching unfinished treatment | Prompt only at final close. | Attempts field-only cutoff on the original matching treatment under the lease. No motor movement or journal clearance. The original prompt still applies. Foreign, busy or mismatched ownership never authorizes takeover. |
| Field windows, Ctrl+C or direct Qt exit | A direct exit could bypass normal close handling. | Routes through the window close protocol. Modal owners wait for dialog cleanup before releasing their lease. |
| Never connected, simulation or No-Comm | Normally no device I/O. A new pending record could cause some diagnostics to open hardware at exit. | No new exit-time connection. Explicit startup recovery and operator-requested recovery remain separate. The tester shows unknown state until readback. Saved geometry, coil choices and wiring definitions cannot energize outputs. |
| USB-234 Output Test, standalone or embedded | Bench cleanup zeroed DACs and released the digital lines to input mode. A late pending record could open an unused device. | Preserves the isolated bench procedure and waits on Qt exit. Close recovery is limited to serials used in the session. No live ARM or IRM readback is claimed. |

## Source references

Paths below are relative to `RapidPy/`. Line numbers refer to this change.

| Area | Locations |
|---|---|
| Tester connections, timeout and wizard | `adwin_comms/adwin_comms/app.py:908, 2771, 2835` and `adwin_comms/adwin_comms/relay_wizard.py:251, 286` |
| AF diagnostics and UI | `af_tuner/af_safety.py:131, 217, 297`, `af_tuner/af_tuner/app.py:612, 732, 806, 1936, 2382` and `af_clip_test/af_clip_test/app.py:624, 733, 1759, 1987` |
| Qt exit and bench isolation | `rapidpy_common/safety_ui.py:11`, `usb234_output_test/app.py:202` and `usb234_output_test/safety.py:120` |
| Main and manual controls | `rapid_main/rapid_main/app.py:2624, 3218, 3483, 4160, 4229, 4254` and `rapid_main/rapid_main/dialogs/irm_arm.py:283, 339` |
| Session, Halt and durable recovery | `rapid_main/rapid_main/hardware_contracts.py:484, 2247, 2362, 2447` and `rapid_main/rapid_main/queue_field_outputs.py:200, 217, 274` |
| ARM and AF cleanup | `rapid_main/rapid_main/arm_bias.py:47, 139, 164`, `rapid_main/rapid_main/af_treatment.py:446` and `rapid_main/rapid_main/rrm_treatment.py:160, 184` |
| Pulse cleanup | `rapid_main/rapid_main/pulse_circuit.py:126, 157, 203, 388, 404` |
| Existing queue and station cleanup | `rapid_main/rapid_main/queue_terminal.py:123`, `autocal/runner.py:388`, `autocal/station.py:48`, `transverse_scan.py:176` and `af_clean_coils.py:40` under the same package |

## Boundaries

The ADwin-only tools use their existing diagnostic ownership and off-only protocol. They do not open an MCC device to check a capacitor. Pulse discharge verification belongs to the configured pulse circuit. The bench tester requires the harness disconnected and uses high impedance on release. The COM port mapper only probes identity. Vacuum and cooler controls use their own bindings. The pulse planner computes requests without I/O. Logical mask meanings and confirmation requirements are unchanged. Role assignments and polarity come from the shared station file.

A crash, external process kill, failed driver, busy owner or explicit override can leave outputs unverified. The tester's `os._exit(1)` at `adwin_comms/adwin_comms/app.py:2783` is reserved for an explicitly overridden timeout with a worker still running. A second driver call while that worker is hung cannot establish a safe state.

## Verification

See the [relay polarity review](relay-polarity-review.md) for the current call sites and active-low regression results.

### Earlier field shutdown regression run

The Windows virtual environment ran `tools/test_rapid_main.py --pattern <pattern>` from the worktree root with the hardware guard enabled, Qt offscreen and temporary profile and data paths inside the worktree. Counts overlap where a file was rerun.

| Pattern or file | Result |
|---|---|
| `test_adwin*.py` | 67 passed in isolation. Earlier overlapping runs hit worker deadlines. |
| `test_af*.py`, `test_aux_adwin_safety.py` | 107 and 17 passed. |
| `test_queue_*.py` | 448 of 455 passed in the full run. All seven failures were in `test_queue_pair.py` with long temporary file paths. All 13 tests in that file passed using a shorter worktree-local temporary path. |
| `test_queue_field_outputs.py` | 28 passed on the final focused run, including failed DAC, unavailable pulse, failed discharge, stuck bits and disconnected motor cases. |
| `test_arm_bias.py`, `test_pulse*.py`, `test_rrm_treatment.py`, `test_af_treatment.py` | 11, 22, 13 and 14 passed. |
| `test_relay_wiring.py`, `test_hardware_safety.py` | 28 and 31 passed. |
| `test_startup_closeout.py`, `test_main_startup_closeout.py`, `test_bench_startup_closeout.py`, `test_usb234_output_test.py` | 29, 17, 17 and 12 passed. |
| `test_manual_treatment.py`, `test_manual_run_recovery.py`, `test_transverse_scan.py`, `test_squid_transport.py` | 8, 5, 16 and 34 passed. |
| `test_autocal*.py` | 55 of 56 passed. `test_autocal_app.py` reproduced the one failure in isolation. The simulated sweep was still active with two of five points at the five-second limit in `release_smoke.py:418`. The deadline is unchanged. |

Two existing failure-case expectations changed to enforce the no-switch rule after a failed bias DAC zero. The tests still require the other available zero and discharge attempts. No test deadline, hardware guard or readback requirement was relaxed.
