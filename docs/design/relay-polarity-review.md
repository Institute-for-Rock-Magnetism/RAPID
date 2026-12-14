# Relay polarity change review

Source only, bench-untested. The station file, installed programs and hardware were left untouched. The proposed role swap takes effect only after the shared wiring is updated. Keep amplifier drive disabled during setup. An unbooted or unpowered board drives zero and can connect active-low relays before software can act.

## Proposed station words

Bit 0 is active-high AF common, bit 1 is active-low transverse and bit 2 is active-low axial. Bits 3–5 are unused. The example has no IRM role.

| Request or observation | Logical mask | Physical output |
|---|---|---|
| All off | 000000 | 000110 (6) |
| Common on, coils disconnected | 000001 | 000111 (7) |
| Axial preset | 000101 | 000011 (3) |
| Transverse preset | 000011 | 000101 (5) |
| Unexpected zero readback | 000110, both coil relays connected | 000000 (0) |

`physical_word(mask)` and `logical_mask(word)` invert the configured active-low bits by XOR with `safe_off_word`. The inverse uses the same operation. `axial_word`, `transverse_word` and `irm_word` translate the corresponding logical masks. An IRM selection still requires a confirmed IRM assignment. `evidence(word)` pairs the physical word and logical mask. The low-level ADwin setter, getter, coil selection result and verified recovery result all use physical words. A recovery with relay clear withheld supplies no relay proof.

## Source audit

Locations are relative to `RapidPy/` in this worktree. Each row lists the relevant calls or enclosing functions.

| File and lines | Before | After |
|---|---|---|
| `rapidpy_common/relay_wiring.py:28,48,70–96,130,173,200` | Version 1 roles implicitly active-high | Validated per-bit polarity, reversible translation and physical presets. Existing v1 journal identity is retained on read. Explicit saves write v2. |
| `rapidpy_common/adwin_af.py:235,260,266` | Board carried logical masks | Board profile carries polarity. A changed station polarity blocks use of a stale controller. |
| `rapidpy_common/adwin_af.py:600,614,735` | Boot and process load left the digital state to firmware | Immediately write and verify off under the output lock. Boot still invalidates old DAC acknowledgements. |
| `rapidpy_common/adwin_af.py:644,685` | Recovery wrote, checked and returned zero | Stop all process slots and acknowledge both DAC zeros first. If authorized, write the full safe word, log expected and observed words, reject mismatch and return the verified word. |
| `rapidpy_common/adwin_af.py:715,893` | Raw nonzero determined whether drive required relay checks | Process start compares the selected physical word. DAC and process interlocks check logical engagement, including physical zero. Firing history includes both words. |
| `rapidpy_common/adwin_af.py:770,783,795,836` | Zero used the immediate-off path. Bit counts and exclusions used physical highs | Only the physical safe word uses immediate off. Single-bit, mutual exclusion, unused and IRM checks use engaged bits. The DLL receives the physical word. |
| `rapidpy_common/adwin_af.py:941,953,980,987` | AF presets used masks directly and switched through zero | Physical presets switch through verified station off with the existing settle intervals, cancellation and error cleanup. |
| `rapidpy_common/adwin_af.py:991,1013` | Setup tested raw bits and proposed coil masks | One logical bit or the authorized proposed coil is translated, interlocked and read back. |
| `rapidpy_common/adwin_af.py:1103,1287` | Ramp and dense loopback selected before loading | Load and verify off first, then select and verify before starting. |
| `rapidpy_common/af_diagnostic_safety.py:18,70,80,104,127,180,229` | Cleanup recorded success or failure without the two word representations | Journal proposed wiring before setup I/O. Use that polarity during setup and matching retry, retain the saved station binding, and publish physical and logical observations for diagnostics and recovery. |
| `rapidpy_common/hardware_safety.py:56,83` | Mismatch report listed roles only | Saved and current roles include active-low bits. |
| `rapidpy_common/af_history.py:123`, `rapidpy_common/af_readback_guard.py:271` | History and commissioning compared logical relay masks only | Off word also binds polarity. Legacy captures imply active-high. |
| `rapidpy_common/af_relay_widget.py:10,18,45,48,104,115` | Roles only, logical masks labeled as output words | Show logical bits, physical presets, off word and active-low bits. Offline proposals preserve polarity and still require confirmation. |
| `adwin_comms/adwin_comms/app.py:492,510,695,711` | Raw probe and self-test words, boot range check | Preserve full probe, log translated tests, check boot against physical off. |
| `adwin_comms/adwin_comms/app.py:852,908,927,1289,2077,2127,2227,2236,2253` | Initial zero and raw bit checks | Unknown until readback. Buttons decode engagement and Digout remains physical. Failed recovery cannot establish verified off. |
| `adwin_comms/adwin_comms/app.py:1021,2085,2173,2192,2213,2283,2334` | Manual ownership ended at raw zero. Common toggled one bit and preserved coil selection | Use the station off word. Either common edge clears all axial and transverse bits in the same requested word. Manual acquisition still performs its separate safety preflight. Refresh idle wiring for DAC and loopback. |
| `adwin_comms/adwin_comms/relay_wizard.py:72,94,101,155,190,212,236,251` | Identification and verification assumed active-high | Choose HIGH or LOW before preflight. Test with proposed polarity, confirm both coils and each IRM and unused bit, verify off, then save under the existing lease and unchanged-file check. |
| `af_tuner/af_tuner/app.py:1685,1976,2027–2030`, `af_clip_test/af_clip_test/app.py:1798,1848–1851` | Raw display and synthetic zero after a relay test | Display physical and logical words, color by logical engagement, retain selected-word evidence and show the verified off word. |
| `rapid_main/rapid_main/pulse_circuit.py:61,110,122,126,135,203,299,323,404` | IRM mask sent directly and both clear checks expected zero | Physical IRM selection and off checks after verified discharge. Preserve logical and physical phase evidence. Native boot uses shared verification. Injected adapters also verify off before selection. |
| `rapid_main/rapid_main/queue_field_outputs.py:111,112,237,260,347` | Generic board serialization and delegated cutoff | Preserve v1 and v2 board profiles. The existing queue and session cutoff calls inherit exact physical readback through shared AF and pulse recovery. |
| `rapid_main/rapid_main/diagnostic_services.py:1265,1372` | AF and IRM/ARM reset logs contained one number | Record physical return and logical off. |
| `rapid_main/rapid_main/daq_diagnostics.py:52,70,87`, `rapid_main/rapid_main/app.py:3640` | DAQ channel meter displayed only the line level | Preserve the physical channel value and display the logical state from the same sample. |

## Boundaries

The board-number scan is a raw device probe. It assigns no station relay meaning and makes no off claim. USB-234 Output Test uses separate MCC lines. System Shell has no ADwin relay writer. The shipped `VB6/ADwin/sineout.bas` and includes expose no relay word parameter. No firmware was modified or run. Compiled firmware behavior, relay contacts and coil current remain unverified. Per-bit engagement polarity does not provide an IRM backfield route.

See [operator instructions](../adwin-comms-user-manual.md#relay-wiring-setup) and the [field shutdown audit](field-relay-closeout.md). **Close anyway (outputs NOT verified)** remains an override and supplies no off proof.

## Verification

The Windows virtual environment ran `tools/test_rapid_main.py --pattern` with the hardware guard enabled, Qt offscreen and temporary profile, station and journal paths. The requested patterns passed in 491 test executions. Counts overlap because AF startup tests also match the startup pattern.

| Pattern | Passed | Pattern | Passed |
|---|---:|---|---:|
| `test_relay*.py` | 39 | `test_adwin*.py` | 69 |
| `test_af*.py` | 109 | `test_aux_adwin_safety.py` | 17 |
| `test_queue_field_outputs.py` | 30 | `test_pulse*.py` | 23 |
| `test_arm_bias.py` | 11 | `test_rrm_treatment.py` | 13 |
| `test_*startup_closeout.py` | 118 | `test_hardware_safety.py` | 31 |
| `test_queue_hardware_backend.py` | 23 | `test_manual_treatment.py` | 8 |

An earlier tester run exceeded two worker deadlines and encountered a temporary journal lock during teardown. All 69 tester tests passed in isolation using a fresh temporary profile with the same deadlines. An additional 97 executions passed across zero-field IRM, live treatment validation with fakes, VB6 DAQ, wire and clean-coil tests, dense capture contracts, diagnostic services and twin feed and transparency tests.

Local checks parsed the app page script, checked the four affected route entries and verified their local assets and repository links. Nothing was published.
