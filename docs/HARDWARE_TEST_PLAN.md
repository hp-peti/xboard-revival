# Hardware test plan

Everything below was derived from the original editor and checked against its behaviour. These checks confirm the parts only the keyboard itself can answer. Each step takes about a minute. Record the results and adjust `spec/xboard.spec.json` if anything differs, then run `make generate test`.

Use `-v` to see raw traffic, e.g. `xboard -v identify`.

## 0. Safety first

`xboard get-bank before.xbb` saves a full backup (the GUIs also make one automatically on connect). `xboard put-bank before.xbb` restores it.

## 1. Identity (expected to work)

`xboard -v identify`. Expect `F0 7E dd 06 02 18 02 40 mm 00 f1 f2 f3 f4 F7` with `mm` = 0/1/2 for the 25/49/61. Note the 4 firmware bytes; the original About box shows them as "Firmware version".

## 2. Read and write (expected to work)

1. `xboard get-bank b.xbb`: 35 request/reply pairs.
2. `xboard set controllers.0.label=TEST controllers.0.cc=20`: the first knob's display name should change immediately.
3. `xboard put-patch b.xbp 0` after `xboard get-patch 1 b.xbp`: loads stored patch 1 into the edit buffer.

## 3. Open questions

| # | Question | How to test | Where to record |
|---|---|---|---|
| Q1 | Exact NRPN stream from a knob in NRPN mode | `xboard set controllers.0.mode=NRPN controllers.0.cc=1 controllers.0.value=2`, then `xboard monitor` and turn knob 1. Expect CC99=1, CC98=2, CC6, CC38 in some order; note the order and whether the parameter number is re-sent for every value. | `realtime.modes.nrpn` |
| Q2 | 3D MIDI stream | `mode=3D MIDI cc=0`; expect CC101=0x3D, CC100=0, CC6/38. | `realtime.modes.3d_midi` |
| Q3 | NAK reasons | `xboard raw "F0 18 42 00 dd 10 00 11 F7"` (location 17), `xboard raw "F0 18 42 00 dd 10 01 01 F7"` (reserved byte 1), `xboard raw "F0 18 42 00 dd 30 00 F7"` (unknown command). Note each reply. | `sysex.nak_reasons` |
| Q4 | Broadcast device ID | `xboard raw "F0 18 42 00 7F 12 00 F7"` (bank settings request to 0x7F). Reply or silence? | simulator assumption in `simulator.py` |
| Q5 | Bank settings with a new `current_patch` | `xboard set` doesn't do this; in a GUI, rename the bank only (sends bank settings with an unchanged current patch), then select another patch. Does the display change before the patch transfer arrives? | `flows.select_patch` |
| Q6 | Message pacing | `xboard --delay 0 get-bank x.xbb` repeated 5 times. Any timeouts → find the smallest `--delay` that works. | `sysex.reply_timeout_ms` / README |
| Q7 | Product byte 0x55 | `xboard raw "F0 18 55 00 dd 12 00 F7"`. The editor accepts 0x55 on receive; does the keyboard? | `sysex.accepted_product_ids` |
| Q8 | Aftertouch record (#18) | The editor hides it. Try `xboard set aftertouch.channel=...` and observe. | `items[18].hidden` |

## 4. Front ends

- PySide6 and tkinter apps: connect, move each knob, and watch the MIDI Monitor tab. Edit a knob's CC and confirm it changes on the hardware without storing. Then Store, power-cycle the Xboard and Refresh.
- Web app: same checks in Chrome. Confirm the SysEx permission prompt appears.
