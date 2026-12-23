# The common representation (`spec/xboard.spec.json`) and the code generator

The spec describes the device declaratively. `codegen/generate.py` reads it and writes:

| Output | Contents |
|---|---|
| `python/xboard/protocol.py` | constants, `Command`/`Status`/`ControllerMode` enums, `PatchImage`/`ZonesImage`/`BankImage` with typed record views, firmware-equivalent validation, message encoders/`evaluate`/`decode`, identity parsing, `.xbp/.xbb` files, controller real-time output |
| `js/xboard-protocol.mjs`, copied to `web/` | the same API in JavaScript (camelCase properties, snake_case keys in `toDict()`) |
| `docs/PROTOCOL.md` | reference tables |
| `web/xboard-client.mjs` | a sync copy of the hand-written `js/xboard-client.mjs` |

Run `python3 codegen/generate.py` after editing the spec. `--check` fails if any output is stale; CI uses it. The generator needs only the standard library.

## Top-level keys

| Key | Purpose |
|---|---|
| `device` | name, models (`member_code`, `keys`, `lowest_note`), `port_name_hints`, identity request/reply layout |
| `sysex` | manufacturer/product IDs, header layout, timeout/retries, evaluation status codes, NAK reasons, location numbering, **messages** |
| `enums` | value → label maps (`"doc"` keys are ignored) |
| `charsets` | allowed characters for ASCII fields as inclusive ranges, pad byte, `firmware_validated` |
| `images` | binary images: `size`, `factory_default_hex`, `fields`, repeated `groups` |
| `realtime` | what each controller mode transmits (documentation and simulator) |
| `flows` | message sequences used by the original editor |
| `files` | `.xbp/.xbb` composition |

## Messages

```json
{"name": "patch_transfer", "command": 17, "direction": "both", "length": 361, "reply": "ack",
 "fields": [{"name": "location", "offset": 7, "min": 0, "max": 16},
            {"name": "image", "offset": 8, "image": "patch"}]}
```

Recognised field names are `location`, `reason` (with `min`/`max`) and `image` (with a reference to `images`). The header (bytes 0–6) and the trailing `F7` are implied. Each message yields `encode_<name>()` / `encode<Name>()`.

## Fields

| Key | Meaning |
|---|---|
| `name`, `label`, `doc` | identifier (snake_case), UI label, help text |
| `offset` | byte offset (relative to the record start inside groups) |
| `encoding` | `u7` (one byte), `bit` (+`bit`), `u14` (MSB7, LSB7), `u8split` (low 7 bits, then bit 7 in the next byte), `ascii` (+`length`, `charset`) |
| `min`, `max` | stored range; writes outside it raise errors, and validation checks it like the firmware does |
| `format` | `number` (default), `bool`, `enum` (+`enum`), `note` (MIDI note names), `text` |
| `display_offset` | added for display (`octave` 0..8 is shown as −4..+4) |
| `overlaps` | another field sharing these bytes (`value` is the MSB of `value14`) |
| `constraint` | editor-level rule such as `"low_note <= high_note"`; reported by `lint()`, not by firmware validation |
| `param_id` / `param_sub` | the original editor's parameter IDs, used by the golden vectors |

## Groups

```json
{"name": "controllers", "offset": 28, "stride": 13, "count": 20, "param_id": 15,
 "items": [{"index": 0, "key": "knob1", "label": "Knob 1", "kind": "knob"}, ...],
 "kinds": {"knob": {"modes": [11, 10, 8]}, ...},
 "fields": [...]}
```

A group becomes a record class (`ControllerRecord`) and a tuple/array property on the image (`patch.controllers[i]`). `items` and `kinds` add keys (`patch.controller_by_key('pitch_wheel')`) and the per-kind list of modes the UIs offer.

## Adapting to another device

Nothing in `generate.py` is Xboard-specific except the controller-output helper and the `ControllerMode` enum, which are generated only because the spec has a `controller_mode` enum. To describe another device with simple fixed-layout SysEx dumps, write a new spec with its header, messages and images, and run `python3 codegen/generate.py --spec other.json` with output paths adjusted in `outputs()`.

## Tests that keep generated code honest

- `tests/golden_vectors.json` holds reference results taken from the original editor (see [SOURCES.md](SOURCES.md)).
- `python/tests/test_golden.py` and `js/test/golden.test.mjs` replay it against both generated libraries.
- `python/tests/test_runtime.py`, `js/test/client.test.mjs` and the GUI tests cover the hand-written layers against the simulator.
