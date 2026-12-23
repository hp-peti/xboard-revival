# Xboard Revival

Open re-implementation of **E-MU Xboard Control** for the **E-MU Xboard 25 / 49 / 61** USB/MIDI controllers. It runs natively on Apple-silicon Macs and on Linux, and in the browser.

E-MU's editor (version 1.0.1, 2006) only ships as a PowerPC Mac app, which won't run on any Mac made since 2011. This project reverse engineered that app's protocol and rebuilt it:

| Part | Where | What it is |
|---|---|---|
| Device spec | `spec/xboard.spec.json` | One language-neutral description of the whole protocol: identity, SysEx framing, 8 messages, the three binary images, enums, file formats and message flows |
| Code generator | `codegen/generate.py` | Turns the spec into the libraries below and `docs/PROTOCOL.md` |
| Python library | `python/xboard/` | Generated protocol module plus a hand-written MIDI transport, client, simulator, editor model and CLI |
| JavaScript library | `js/` | Generated ES module (same API, same JSON format) plus the async client, simulator and editor model |
| UI layout | `python/xboard/ui/` | The editor screen described once, as data, for every front end (see below) |
| PySide6 app | `python/xboard/gui_qt.py`, `python/xboard/qt/`, `apps/xboard_qt.py` | Full editor/librarian with knobs, activity LEDs and a piano keyboard map; `apps/make_macos_app.py` builds a macOS app |
| tkinter app | `python/xboard/gui_tk.py`, `apps/xboard_tk.py` | The same editor using only the Python standard library |
| Web app | `web/` | Static page using Web MIDI, with a built-in simulated Xboard for a no-hardware demo |
| Docs | `docs/` | Protocol reference, sources, user guide, spec format, hardware test plan |

Everything the original editor did is covered:

- **Controllers:** 16 knobs, pitch wheel, mod wheel and foot pedal. Each has a name, channel, type (CC / NRPN / 3D MIDI / pitch bend), CC or parameter number, and initial value.
- **Keyboard settings:** basic channel, per-control channels, 16-channel mode CC, octave, semitone, note latch, save/send controller values.
- **Velocity and program change:** 8 velocity curves; program change with bank MSB/LSB for each of the 16 channels.
- **Zones:** 4 keyboard zones (channel, key and velocity range, transpose, send flags, latch) plus the pre/post octave-transpose mode.
- **Bank:** 16 stored patches, bank name, Store / Revert / Move Up / Move Down, live editing of the edit buffer.
- **Files:** the original `.xbp` / `.xbb` formats, a JSON form, and automatic backups.

| PySide6 | tkinter | Web |
|---|---|---|
| ![PySide6](docs/screenshots/pyside6-controls.png) | ![tkinter](docs/screenshots/tkinter-controls.png) | ![Web](docs/screenshots/web-zones.png) |

## Verified against the original

Reference results taken from the original editor are kept as golden test vectors ([docs/SOURCES.md](docs/SOURCES.md)). The generated Python **and** JS libraries match them byte for byte:

- **768** parameter-edit sequences.
- **1,200** image validity verdicts.
- **32** encoded messages.
- **400** message classifications.

A few points could not be pinned down without real hardware: the exact NRPN/RPN byte order the firmware transmits, the NAK reason codes, and broadcast device-ID handling. They are marked in the spec and listed in [docs/HARDWARE_TEST_PLAN.md](docs/HARDWARE_TEST_PLAN.md).

## Quick start

### macOS (Apple silicon or Intel)

```bash
# Python 3.9+ from python.org or Homebrew (Homebrew users: brew install python-tk for the tkinter app)
python3 -m venv ~/.venvs/xboard && source ~/.venvs/xboard/bin/activate
pip install "./python[all]"          # python-rtmidi + PySide6 + mido; all have arm64 wheels

xboard ports                         # the Xboard shows up as a CoreMIDI device, no driver needed
xboard identify
xboard-qt                            # PySide6 editor
xboard-tk                            # tkinter editor
python apps/make_macos_app.py        # ~/Applications/Xboard Revival.app (icon, Dock, Spotlight) for this Python
```

### Linux

```bash
sudo apt install python3-venv python3-tk libasound2-dev   # Debian/Ubuntu (Fedora: alsa-lib-devel python3-tkinter)
python3 -m venv ~/.venvs/xboard && source ~/.venvs/xboard/bin/activate
pip install "./python[all]"
xboard ports && xboard-qt
```

The Xboard is a class-compliant USB-MIDI device (`snd-usb-audio`). If no ports show up, load the ALSA sequencer (`sudo modprobe snd-seq`) and make sure you are in the `audio` group.

### Web

```bash
python3 web/serve.py        # opens http://localhost:8061 ; add ?demo for a simulated Xboard
```

Use Chrome, Edge or Opera; Firefox also works after you grant MIDI access for the site. Safari has no Web MIDI. SysEx access requires `localhost` or HTTPS, so open the page through the server rather than as a local file.

### No hardware handy?

Every front end can talk to a **simulated Xboard**:

```bash
xboard --sim show                          # CLI against an in-process simulator
python3 apps/xboard_qt.py --sim            # GUI with a simulated Xboard 61
xboard simulate --virtual "Xboard 61 (Sim)"   # expose a fake Xboard as a virtual MIDI port (macOS/Linux)
```

## Command line

```text
xboard ports | identify | fields
xboard show [N|active] [--json]
xboard set controllers.0.cc=74 controllers.0.label=Cutoff pitch_wheel.mode=CC octave=5 zones.1.low_note=C3 [--store]
xboard get-bank backup.xbb          xboard put-bank backup.xbb
xboard get-patch 3 lead.xbp         xboard put-patch lead.xbp [N]
xboard convert bank.xbb bank.json   (and back: the round trip is byte-identical)
xboard monitor                      print knobs/keys/wheels as you play
```

Add `-v` to hex-dump every SysEx message, and `--in/--out` to pick ports by index or by part of their name.

## Python and JavaScript API

```python
from xboard import XboardClient, open_transport, PatchImage, ControllerMode
c = XboardClient(open_transport())          # auto-detects the Xboard port
print(c.identify().model['name'])           # 'Xboard 61'
p = c.request_patch(0)                      # 0 = live edit buffer, 1..16 = stored patches
k = p.controllers[0]
k.label, k.mode, k.cc = 'Cutoff', ControllerMode.CC, 74
c.send_patch(0, p)                          # takes effect immediately; c.send_patch(3, p) stores into slot 3
```

```js
import * as P from './js/xboard-protocol.mjs';
import { XboardClient, WebMidiTransport } from './js/xboard-client.mjs';
const access = await WebMidiTransport.requestAccess();
const { input, output } = WebMidiTransport.pairs(access)[0];
const c = new XboardClient(new WebMidiTransport(input, output));
await c.identify();
const p = await c.requestPatch(0);
p.controllers[0].cc = 74;
await c.sendPatch(0, p);
```

Patches and banks convert to the same JSON in both languages (`to_dict()` / `toDict()`).

## Development

```bash
make generate     # regenerate libraries + docs from the spec
make check        # fail if generated files are stale
make test         # Python + JS unit/golden tests (+ Qt GUI test if PySide6 is installed)
make test-gui     # tkinter GUI test (needs a display; on Linux CI use xvfb-run)
```

To change the protocol description, edit `spec/xboard.spec.json` (format: [docs/SPEC_FORMAT.md](docs/SPEC_FORMAT.md)) and run `make generate test`.

### One layout, several front ends

The editor screen is described once, as plain data, in `python/xboard/ui/layout.py`. That covers pages, panels, strips, which field each control edits (`patch.controllers.3.cc`), when a control is shown or enabled (`{"ref": "mode", "in": [8]}`), captions that depend on a value, menus, and actions. A front end supplies only a renderer that maps node types (`panel`, `row`, `field` with `widget: "knob"`, `led`, ...) to its own widgets. Everything else comes from `xboard.ui.viewmodel.ViewModel`: values in display units, ranges, defaults, labels, conditions and toolkit-neutral actions. The piano geometry (`ui/piano.py`), the live-MIDI interpretation behind the activity LEDs and the 16-channel-mode detector (`ui/activity.py`), and the colours (`ui/theme.py`) are shared too.

`python -m xboard.ui.layout [--expanded]` prints the layout as JSON for non-Python front ends. The PySide6 app is the first renderer (`python/xboard/qt/render.py`, about 400 lines). Things that only make sense in one toolkit, such as the device picker or the MIDI monitor, are `custom` nodes that each front end implements or shows as unavailable.

## Documentation

- [docs/PROTOCOL.md](docs/PROTOCOL.md): protocol reference, generated from the spec
- [docs/SOURCES.md](docs/SOURCES.md): where the protocol details come from, and how they were cross-checked
- [docs/USER_GUIDE.md](docs/USER_GUIDE.md): the apps, CLI, files, backups and troubleshooting
- [docs/SPEC_FORMAT.md](docs/SPEC_FORMAT.md): the common representation and the code generator
- [docs/HARDWARE_TEST_PLAN.md](docs/HARDWARE_TEST_PLAN.md): what to verify once the keyboard is connected

E-MU, Xboard and Proteus are trademarks of their owners. This project contains no E-MU code or assets.
