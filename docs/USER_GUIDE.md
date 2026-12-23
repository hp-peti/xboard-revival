# User guide

## Concepts (same as the original Xboard Control)

| Term | Meaning |
|---|---|
| **Bank** | The 16 patches stored in the Xboard, plus a bank name. |
| **Patch** | Settings for the 16 knobs, pitch wheel, mod wheel and foot pedal, keyboard settings, velocity curve, 16 program-change slots and 4 keyboard zones. |
| **Edit buffer / active patch** | The patch currently in use. Every change you make in an editor is sent here immediately ("live"). |
| **Store** | Copies the edit buffer into the current patch slot (1–16). Until you store, switching patches discards edits; the app asks first. |
| **Revert** | Throws away edits and reloads the stored version. |
| **Refresh** | Reads everything back from the keyboard (35 SysEx exchanges, about a second). Do this after editing on the keyboard's front panel. |

Each Refresh writes a timestamped backup `.xbb` to `~/.xboard-revival/backups` (the 20 most recent are kept). This mirrors the original "revert" system.

## The desktop apps (PySide6 and tkinter)

Both apps edit the same settings. The PySide6 app is laid out like a mixer:

- **Top bar**:
  - connection LED, device selector (Xboard ports are listed first, followed by simulated Xboards), *Rescan*, *Connect* and *Refresh*;
  - the *MIDI IN* LED, which lights while the Xboard sends notes or controllers;
  - the patch number and name, the *EDITED* LED, **STORE** (lit red when there are unstored edits) and *Revert*.
- **Bank** panel: bank name, the 16 patches (click one to recall it), Move Up / Move Down, and *Auto-store on patch change*.
- **Numbers**: every numeric setting has a rotary knob with its value field underneath. Drag the knob up or down (hold Shift for fine steps), scroll on it, or use the arrow keys; double-click resets it to the factory value. You can also type in the field: notes as names (`C3`, `F#4`) or numbers, transposes with a sign (`+7`).
- **Controls**: one strip per controller, in rows like the hardware (knobs 1–8, knobs 9–16, then pitch wheel, mod wheel and pedal).
  - Each strip shows the number, *CH* (editable only when *Per-control channels* is on), an activity LED that lights when that control sends MIDI, the 8-character name shown on the Xboard display, and the type: CC, NRPN or 3D MIDI for knobs and the pedal; Pitch Bend or CC for the pitch wheel.
  - The two knobs depend on the type:

    | Type | Knobs |
    |---|---|
    | CC | **CC** (controller number), **VALUE** (initial value 0–127) |
    | NRPN | **NRPN M** (MSB), **NRPN L** (LSB) |
    | 3D MIDI | **3D PARAM** (list of parameters 0–8), **VALUE** (14-bit initial value 0–16383) |
    | Pitch Bend | **VALUE** (14-bit, 8192 = centre); *Edit ▸ Restore Pitch Wheel* resets it |
  - **16-Channel Mode**: the CC that knobs send in that mode, and whether the mode is on. The mode is switched on the Xboard itself and is not part of the patch, so the app works out its state from the knobs' MIDI: turn any knob and the LED shows *ACTIVE* or *OFF*. Until then it shows *NOT SEEN YET*.
- **Keyboard**: basic channel, per-control channels, octave (−4…+4), semitone (−64…+63), note latch and its key range, *Save in patch* / *Send on recall* for controller values, and the 8 velocity curves (the drawings show the shape only).
- **Program Change**: *Send on patch load*, then a strip per MIDI channel with *Send*, Program, and Bank MSB / LSB.
- **Zones**: zones on/off and octave transpose (Pre Zone / Post Zone). There is a strip per zone with channel, key range, transpose, velocity range, the send-on-zone-channel flags, note latch and post-zone octave. The keyboard map below shows the four ranges over a piano covering all 128 notes; keys outside the connected model are greyed and held keys light up.
- **MIDI Monitor**: everything the Xboard sends, and optionally all SysEx traffic. With a simulated Xboard, a side panel can turn any controller, switch the simulated 16-channel mode and play notes on a small keyboard.

The tkinter app shows the same settings with plain entry fields in tabs, the same keyboard map, and uses the platform's own look: Aqua on macOS (following light and dark mode), the Windows visual style on Windows, and Tk's *clam* theme elsewhere. `--theme dark` gives the editor's dark look instead, and any installed ttk theme name works too.

File menu: open `.xbp` (patch), `.xbb` (bank) or `.json`; save a patch or bank; export JSON. Opening a bank asks before replacing the 16 stored patches on the keyboard.

Launching:

```bash
xboard-qt            # or: python3 apps/xboard_qt.py
xboard-tk            # or: python3 apps/xboard_tk.py
xboard-qt --sim      # start connected to a simulated Xboard 61
xboard-tk --theme dark   # tkinter editor in the dark look
```

On macOS, `python apps/make_macos_app.py` makes `~/Applications/Xboard Revival.app`, which can be started from the Dock, Finder or Spotlight. Run the script with the Python you use for the editor, for example your venv or conda env. The app is a small launcher that runs `apps/xboard_qt.py` from this checkout with that Python, so rerun the script if you move either. Output goes to `~/Library/Logs/Xboard Revival.log`. Arguments after `--` are passed to the editor on every launch, e.g. `-- --sim`.

## The web app

`python3 web/serve.py` serves the app at `http://localhost:8061`; `?demo` starts it with a simulated Xboard. Click **Scan MIDI** and allow SysEx access when the browser asks, then pick the device and **Connect**. Files are opened with the browser's file picker and saved as downloads. The UI and behaviour match the desktop apps.

The `web/` folder is self-contained static content. You can host it on any HTTPS server (e.g. GitHub Pages) to use it on any computer with Chrome or Edge.

## Command line

See `xboard --help`. Field paths for `xboard set`:

| Path | Example |
|---|---|
| patch field | `name=Lead` `octave=6` `velocity_curve=0` `per_control_channels=1` |
| controller by number | `controllers.0.cc=74` `controllers.15.label="FX B"` |
| controller by key | `pitch_wheel.mode=CC` `mod_wheel.cc=11` `foot_pedal.cc=4` |
| program slot | `programs.9.enable=1 programs.9.program=12` |
| zones | `zones_enable=1` `zones.0.high_note=B3` `zones.1.low_note=C4` `zones.1.channel=1` |

Values are stored numbers (channel 0 = MIDI channel 1, octave 4 = 0). Enum labels (`mode=NRPN`, `velocity_curve=Linear`) and note names (`C#3`) are accepted too. `xboard fields` lists everything.

## JSON format

`{"format": "xboard-bank", "spec_version": "1.0.0", "bank": {...}, "patches": [16 × patch], "zones": [16 × zones]}`. A single patch is `{"format": "xboard-patch", "patch": {...}, "zones": {...}}`. Field names and stored values are exactly those in [PROTOCOL.md](PROTOCOL.md). Python and JS read and write identical documents, and `.xbb ↔ .json` round trips are byte-identical.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `xboard ports` shows nothing (Linux) | `sudo modprobe snd-seq snd-usb-audio`; add yourself to the `audio` group; check `aconnect -l`. |
| Nothing on macOS | Open *Audio MIDI Setup → MIDI Studio*: the Xboard must be listed and not greyed out. Use a powered USB hub or port (E-MU's ReadMe warns about unpowered hubs). |
| `no reply to identity request` | Wrong port pair (try `--in/--out`). Also check that the Xboard's MIDI port is not set to "Thru" for the wrong direction. |
| Timeouts on large transfers | Add `--delay 5` (ms between messages) or raise `--timeout`. Some USB hubs or MIDI interfaces need pacing. |
| Browser says no Web MIDI | Use Chrome, Edge or Opera, and open via `http://localhost` (not `file://`). |
| Patch name rejected | Names can't contain `" * / : < > ? \ |` (the original editor crashed on them). |
| After using the front panel, the editor is stale | Click **Refresh**: like the original, changes made on the keyboard are not pushed to the editor. |
