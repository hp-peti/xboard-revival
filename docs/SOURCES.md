# Where the protocol details come from

The protocol was worked out from E-MU's own editor, **E-MU Xboard Control 1.0.1f10** for Mac OS X (2006, from the *E-MU Xboard Apps & Docs* installer), so that the keyboards can be used again on current computers. This repository contains no E-MU code, images or other files from that application.

## Reference results

`tests/golden_vectors.json` holds reference results taken from the original editor: the factory patch, zones and bank images, 768 parameter-edit sequences, 1,200 image validity verdicts, 32 encoded messages and 400 message classifications. `python/tests/test_golden.py` and `js/test/golden.test.mjs` replay them against both generated libraries.

## Cross-checks with outside sources

- The **Owner's Manual** (archive.org scan of the 2006 edition) matches:
  - ranges: octave ±4, semitone −64…+63, zone velocity 1–127, program/bank 0–127;
  - NRPN "L/M" parameter bytes, and NRPN having no initial value;
  - the 3D parameter range 0–8, and pitch-wheel CC/"PW" behaviour;
  - the 8 velocity-curve names, in the same order as the editor's curve buttons.
- The patch-name check matches the "unacceptable characters" warning in the editor's ReadMe exactly.
- **MMA RP-049** (3D Sound Controllers) uses the same 9 parameter names, in the same order as the editor's 3D menu.
- Other E-MU products use the same SysEx convention (`F0 18 <product> <dev> <cmd> …`; Proteus, Morpheus, PX-7).

## Not verifiable from the editor alone

The editor never sees what the **firmware** transmits from the knobs, and it never receives a NAK in normal use. These items are best-effort and flagged in the spec (`realtime.doc`, `sysex.nak_reasons.doc`):

1. The byte order and running status of NRPN/RPN streams sent by knobs in NRPN / 3D MIDI mode.
2. The meaning of NAK reason codes 1–5. They are assumed to equal the editor's own status codes.
3. Whether the firmware answers device ID 0x7F. The editor always uses the ID from the identity reply, and so do these libraries.
4. What the device does on its own when the bank settings' `current_patch` changes. The editor always also sends the patch to location 0, which makes the question moot.

[HARDWARE_TEST_PLAN.md](HARDWARE_TEST_PLAN.md) lists the quick experiments that settle each one.
