#!/usr/bin/env python3
"""Code generator for the E-MU Xboard protocol libraries.

Reads the language-neutral device description (spec/xboard.spec.json) and emits:

  python/xboard/protocol.py     Python library (stdlib only)
  js/xboard-protocol.mjs        JavaScript ES module (no dependencies)
  web/xboard-protocol.mjs       same module, copied next to the web app
  docs/PROTOCOL.md              human-readable protocol reference

Usage:
  python3 codegen/generate.py            # regenerate everything
  python3 codegen/generate.py --check    # fail if generated files are stale

The generator has no third-party dependencies. Everything device-specific
comes from the spec; the code templates below are device-agnostic, so the
same generator can describe other SysEx devices with a new spec file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC_PATH = os.path.join(ROOT, 'spec', 'xboard.spec.json')
ENCODINGS = {'u7', 'bit', 'u14', 'u8split', 'ascii'}


# --------------------------------------------------------------------------- spec loading / checking

class SpecError(Exception):
    pass


def load_spec(path=SPEC_PATH):
    with open(path, encoding='utf-8') as fh:
        raw = fh.read()
    spec = json.loads(raw)
    spec['_sha256'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]
    check_spec(spec)
    return spec


def _ranges_contain(ranges, c):
    return any(a <= c <= b for a, b in ranges)


def check_spec(spec):
    """Structural checks so that a broken spec fails loudly at generation time."""
    for key in ('device', 'sysex', 'enums', 'charsets', 'images'):
        if key not in spec:
            raise SpecError('spec is missing top-level key %r' % key)
    enums = spec['enums']
    for iname, img in spec['images'].items():
        size = img['size']
        used = {}
        fac = bytes.fromhex(img['factory_default_hex'])
        if len(fac) != size:
            raise SpecError('%s: factory image is %d bytes, expected %d' % (iname, len(fac), size))

        def claim(field, abs_off, nbytes, group=''):
            for b in range(abs_off, abs_off + nbytes):
                if b >= size:
                    raise SpecError('%s.%s%s overflows image (byte %d)' % (iname, group, field['name'], b))
                if field['encoding'] == 'bit':
                    continue
                prev = used.get(b)
                if prev and field.get('overlaps') != prev and prev not in (field['name'],):
                    other = prev
                    if not field.get('overlaps'):
                        raise SpecError('%s: byte %d claimed by %s and %s' % (iname, b, other, field['name']))
                used[b] = field['name']

        def check_field(f, base, group=''):
            enc = f['encoding']
            if enc not in ENCODINGS:
                raise SpecError('%s.%s: unknown encoding %r' % (iname, f['name'], enc))
            if f.get('enum') and f['enum'] not in enums:
                raise SpecError('%s.%s: unknown enum %r' % (iname, f['name'], f['enum']))
            if enc == 'ascii':
                if f.get('charset') not in spec['charsets']:
                    raise SpecError('%s.%s: unknown charset' % (iname, f['name']))
                claim(f, base + f['offset'], f['length'], group)
            else:
                nb = {'u7': 1, 'bit': 1, 'u14': 2, 'u8split': 2}[enc]
                claim(f, base + f['offset'], nb, group)
                if enc != 'bit' and ('min' not in f or 'max' not in f):
                    raise SpecError('%s.%s: min/max required' % (iname, f['name']))
        for f in img['fields']:
            check_field(f, 0)
        for g in img.get('groups', []):
            if g['offset'] + g['stride'] * g['count'] > size:
                raise SpecError('%s.%s overflows the image' % (iname, g['name']))
            for i in range(g['count']):
                for f in g['fields']:
                    check_field(f, g['offset'] + i * g['stride'], g['name'] + '[%d].' % i)
    names = [m['name'] for m in spec['sysex']['messages']]
    if len(set(names)) != len(names):
        raise SpecError('duplicate message names')
    for m in spec['sysex']['messages']:
        for f in m['fields']:
            if 'image' in f and f['image'] not in spec['images']:
                raise SpecError('message %s refers to unknown image %r' % (m['name'], f['image']))


# --------------------------------------------------------------------------- helpers

def camel(name):
    parts = name.split('_')
    return parts[0] + ''.join(p[:1].upper() + p[1:] for p in parts[1:])


def pascal(name):
    return ''.join(p[:1].upper() + p[1:] for p in name.split('_'))


def const(name):
    return re.sub(r'[^A-Z0-9]+', '_', name.upper()).strip('_')


def singular(name):
    return name[:-1] if name.endswith('s') else name


def record_class(group_name):
    return pascal(singular(group_name)) + 'Record'


def image_class(image_name):
    return pascal(image_name) + 'Image'


def enum_values(spec, name):
    return {int(k): v for k, v in spec['enums'][name].items() if k != 'doc'}


def field_meta(spec, f, group=None):
    """Flatten a spec field into the metadata dict embedded in both libraries."""
    enc = f['encoding']
    lo, hi = f.get('min'), f.get('max')
    if enc == 'bit':
        lo, hi = 0, 1
    meta = {
        'name': f['name'],
        'jsName': camel(f['name']),
        'label': f.get('label', f['name']),
        'offset': f['offset'],
        'encoding': enc,
        'min': lo,
        'max': hi,
        'length': f.get('length'),
        'bit': f.get('bit'),
        'format': f.get('format') or ('text' if enc == 'ascii' else 'number'),
        'enum': f.get('enum'),
        'displayOffset': f.get('display_offset', 0),
        'charset': f.get('charset'),
        'overlaps': f.get('overlaps'),
        'constraint': f.get('constraint'),
        'doc': f.get('doc', ''),
        'param': (f.get('param_id') if group is None else [group['param_id'], f.get('param_sub')]),
    }
    return meta


def py_literal(v):
    if v is None:
        return 'None'
    if isinstance(v, bool):
        return 'True' if v else 'False'
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return repr(v)
    if isinstance(v, (list, tuple)):
        inner = ', '.join(py_literal(x) for x in v)
        return '(' + inner + (',)' if len(v) == 1 else ')')
    if isinstance(v, dict):
        return '{' + ', '.join('%s: %s' % (py_literal(k), py_literal(x)) for k, x in v.items()) + '}'
    raise TypeError(type(v))


def js_literal(v):
    return json.dumps(v, ensure_ascii=True)


def wrap_doc(text, width=88, indent=''):
    return '\n'.join(textwrap.wrap(text, width, initial_indent=indent, subsequent_indent=indent)) if text else ''


def message_table(spec):
    """Per-command metadata shared by encoder/decoder: offsets of location/reason/image."""
    rows = []
    for m in spec['sysex']['messages']:
        loc = reason = img = img_off = None
        for f in m['fields']:
            if f['name'] == 'location':
                loc = f['offset']
            elif f['name'] == 'reason':
                reason = f['offset']
            elif 'image' in f:
                img, img_off = f['image'], f['offset']
        rows.append({
            'name': m['name'], 'command': m['command'], 'length': m['length'],
            'locationOffset': loc, 'reasonOffset': reason, 'image': img, 'imageOffset': img_off,
            'reply': m.get('reply'), 'direction': m.get('direction'), 'doc': m.get('doc', ''),
            'reasonMin': next((f.get('min') for f in m['fields'] if f['name'] == 'reason'), None),
            'reasonMax': next((f.get('max') for f in m['fields'] if f['name'] == 'reason'), None),
            'locationMax': next((f.get('max') for f in m['fields'] if f['name'] == 'location'), None),
        })
    return rows


def banner(spec, comment):
    lines = [
        'AUTO-GENERATED by codegen/generate.py from spec/xboard.spec.json - DO NOT EDIT.',
        'Spec version %s, spec sha256 %s.' % (spec['spec_version'], spec['_sha256']),
        spec['device']['name'] + ' protocol library (' + ', '.join(m['name'] for m in spec['device']['models']) + ').',
    ]
    return '\n'.join(comment + (' ' + l if l else '') for l in lines)


# --------------------------------------------------------------------------- Python

PY_RUNTIME = r'''
class XboardError(Exception):
    """Base class for protocol errors."""


class ProtocolError(XboardError):
    """Raised when a SysEx message cannot be decoded. ``status`` is an Evaluation status."""

    def __init__(self, status, message=''):
        super().__init__(message or Status(status).name)
        self.status = status


class FieldInfo:
    """Metadata of one field inside an image record (generated from the spec)."""

    __slots__ = ('name', 'js_name', 'label', 'offset', 'encoding', 'min', 'max', 'length', 'bit',
                 'format', 'enum', 'display_offset', 'charset', 'overlaps', 'constraint', 'doc', 'param')

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))
        if self.display_offset is None:
            self.display_offset = 0

    def __repr__(self):
        return 'FieldInfo(%s @%d %s)' % (self.name, self.offset, self.encoding)

    @property
    def size(self):
        return {'u7': 1, 'bit': 1, 'u14': 2, 'u8split': 2}.get(self.encoding, self.length or 0)

    def choices(self):
        """(stored value, display label) pairs for enum/bool fields, else None."""
        if self.format == 'enum':
            return [(v, ENUMS[self.enum][v]) for v in sorted(ENUMS[self.enum]) if self.min is None or self.min <= v <= self.max]
        if self.format == 'bool':
            return [(0, 'Off'), (1, 'On')]
        return None

    def to_display(self, value):
        """Stored value -> human readable string."""
        if self.encoding == 'ascii':
            return value
        if self.format == 'enum':
            return ENUMS[self.enum].get(value, str(value))
        if self.format == 'bool':
            return 'On' if value else 'Off'
        if self.format == 'note':
            return note_name(value)
        return str(value + self.display_offset)

    def from_display(self, text):
        """Inverse of :meth:`to_display`; also accepts plain stored numbers for enums/notes."""
        if self.encoding == 'ascii':
            return text
        t = str(text).strip()
        if self.format == 'enum':
            for v, lab in ENUMS[self.enum].items():
                if lab.lower() == t.lower():
                    return v
            return int(t)
        if self.format == 'bool':
            return 1 if t.lower() in ('1', 'on', 'true', 'yes') else 0
        if self.format == 'note':
            return parse_note(t)
        return int(t) - self.display_offset

    @property
    def display_min(self):
        return None if self.min is None else self.min + (self.display_offset if self.format == 'number' else 0)

    @property
    def display_max(self):
        return None if self.max is None else self.max + (self.display_offset if self.format == 'number' else 0)


class GroupInfo:
    __slots__ = ('name', 'label', 'offset', 'stride', 'count', 'record', 'items', 'kinds', 'item_label', 'doc')

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


NOTE_NAMES = ('C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B')


def note_name(n):
    """MIDI note number -> name, using C4 = 60 (the Xboard 61 spans C2..C7)."""
    return '%s%d' % (NOTE_NAMES[n % 12], n // 12 - 1)


def parse_note(text):
    t = str(text).strip().upper().replace('♯', '#')
    if re.fullmatch(r'-?\d+', t):
        return int(t)
    m = re.fullmatch(r'([A-G])([#B]?)(-?\d+)', t)
    if not m:
        raise ValueError('not a note name: %r' % text)
    base = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}[m.group(1)]
    acc = {'#': 1, 'B': -1, '': 0}[m.group(2)]
    return (int(m.group(3)) + 1) * 12 + base + acc


def _in_charset(name, ch):
    c = ord(ch)
    return any(a <= c <= b for a, b in CHARSETS[name]['ranges'])


def decode_field(buf, base, info):
    o = base + info.offset
    enc = info.encoding
    if enc == 'u7':
        return buf[o]
    if enc == 'bit':
        return (buf[o] >> info.bit) & 1
    if enc == 'u14':
        return (buf[o] << 7) | buf[o + 1]
    if enc == 'u8split':
        return buf[o] | (buf[o + 1] << 7)
    if enc == 'ascii':
        return bytes(buf[o:o + info.length]).decode('latin-1').rstrip(' ')
    raise XboardError('unknown encoding %s' % enc)


def encode_field(buf, base, info, value):
    o = base + info.offset
    enc = info.encoding
    if enc == 'ascii':
        if not isinstance(value, str):
            raise TypeError('%s expects a string' % info.name)
        bad = sorted({ch for ch in value if not _in_charset(info.charset, ch)})
        if bad:
            raise ValueError('%s: characters not allowed: %s' % (info.name, ''.join(bad)))
        raw = value[:info.length].ljust(info.length, chr(CHARSETS[info.charset]['pad']))
        buf[o:o + info.length] = raw.encode('latin-1')
        return
    if isinstance(value, bool):
        value = int(value)
    if not isinstance(value, int):
        raise TypeError('%s expects an int, got %r' % (info.name, value))
    if not (info.min <= value <= info.max):
        raise ValueError('%s: %d out of range %d..%d' % (info.name, value, info.min, info.max))
    if enc == 'u7':
        buf[o] = value
    elif enc == 'bit':
        buf[o] = (buf[o] & ~(1 << info.bit) & 0xFF) | (value << info.bit)
    elif enc == 'u14':
        buf[o] = (value >> 7) & 0x7F
        buf[o + 1] = value & 0x7F
    elif enc == 'u8split':
        buf[o] = value & 0x7F
        buf[o + 1] = (value >> 7) & 0x01
    else:
        raise XboardError('unknown encoding %s' % enc)


def firmware_check(buf, base, info):
    """Validates one field like the original editor. Returns an error string or None."""
    o = base + info.offset
    enc = info.encoding
    if enc == 'u7':
        v = buf[o]
        return None if info.min <= v <= info.max else '%s=%d not in %d..%d' % (info.name, v, info.min, info.max)
    if enc == 'u14':
        v = buf[o]
        return None if v <= 0x7F else '%s high byte %d > 127' % (info.name, v)
    if enc == 'u8split':
        if buf[o] > 0x7F or buf[o + 1] > 1:
            return '%s bytes %d,%d invalid' % (info.name, buf[o], buf[o + 1])
        return None
    if enc == 'ascii' and CHARSETS[info.charset].get('firmware_validated', True):
        for i in range(info.length):
            if not _in_charset(info.charset, chr(buf[o + i])):
                return '%s: byte %d (0x%02X) not allowed' % (info.name, i, buf[o + i])
    return None


class _Field:
    """Descriptor that maps an attribute to a field of the underlying buffer."""

    __slots__ = ('info',)

    def __init__(self, info):
        self.info = info

    def __get__(self, rec, owner=None):
        if rec is None:
            return self
        return decode_field(rec._buf, rec._base, self.info)

    def __set__(self, rec, value):
        encode_field(rec._buf, rec._base, self.info, value)
        rec._changed(self.info)


class _Group:
    __slots__ = ('info', 'cls', 'attr')

    def __init__(self, info, cls):
        self.info = info
        self.cls = cls
        self.attr = '_g_' + info.name

    def __get__(self, rec, owner=None):
        if rec is None:
            return self
        items = rec.__dict__.get(self.attr)
        if items is None:
            g = self.info
            items = tuple(self.cls(rec._buf, rec._base + g.offset + i * g.stride, parent=rec, index=i) for i in range(g.count))
            rec.__dict__[self.attr] = items
        return items


class Record:
    """A typed view onto a slice of an image buffer."""

    SIZE = 0
    FIELDS = ()
    GROUPS = ()

    def __init__(self, buf, base=0, parent=None, index=None):
        self._buf = buf
        self._base = base
        self._parent = parent
        self.index = index

    def _changed(self, info):
        if self._parent is not None:
            self._parent._changed(info)

    def raw(self):
        return bytes(self._buf[self._base:self._base + self.SIZE])

    def get(self, name):
        return getattr(self, name)

    def set(self, name, value):
        setattr(self, name, value)

    def field(self, name):
        for f in self.FIELDS:
            if f.name == name:
                return f
        raise KeyError(name)

    def to_dict(self):
        d = {f.name: getattr(self, f.name) for f in self.FIELDS}
        for g in self.GROUPS:
            d[g.name] = [item.to_dict() for item in getattr(self, g.name)]
        return d

    def update(self, data):
        """Set fields from a dict produced by :meth:`to_dict` (missing keys are left alone)."""
        for f in self.FIELDS:
            if f.name in data and not (f.overlaps and f.encoding == 'u7' and f.overlaps in data):
                setattr(self, f.name, data[f.name])
        for f in self.FIELDS:
            if f.overlaps and f.encoding != 'u7' and f.name in data:
                setattr(self, f.name, data[f.name])
        for g in self.GROUPS:
            if g.name in data:
                for item, sub in zip(getattr(self, g.name), data[g.name]):
                    item.update(sub)
        return self

    def problems(self, firmware_only=True):
        out = []
        for f in self.FIELDS:
            err = firmware_check(self._buf, self._base, f)
            if err:
                out.append(err)
        for g in self.GROUPS:
            for item in getattr(self, g.name):
                out.extend('%s[%d].%s' % (g.name, item.index, p) for p in item.problems(firmware_only))
        if not firmware_only:
            out.extend(self._lint())
        return out

    def _lint(self):
        out = []
        for f in self.FIELDS:
            if f.encoding == 'ascii' and not CHARSETS[f.charset].get('firmware_validated', True):
                raw = self._buf[self._base + f.offset:self._base + f.offset + f.length]
                if any(not (32 <= b <= 126) for b in raw):
                    out.append('%s contains non-printable characters' % f.name)
            if f.constraint:
                a, op, b = f.constraint.split()
                va, vb = getattr(self, a), getattr(self, b)
                if not {'<=': va <= vb, '<': va < vb, '>=': va >= vb}[op]:
                    out.append('%s (%s) violates %s' % (a, va, f.constraint))
        return out

    def __repr__(self):
        return '<%s %s>' % (type(self).__name__, self.to_dict())


class Image(Record):
    """A complete image (owns its buffer). ``Image(bytes)`` wraps existing data."""

    FACTORY = b''

    def __init__(self, data=None):
        if data is None:
            data = self.FACTORY
        if isinstance(data, Image):
            data = data.to_bytes()
        if len(data) != self.SIZE:
            raise ValueError('%s needs %d bytes, got %d' % (type(self).__name__, self.SIZE, len(data)))
        super().__init__(bytearray(data), 0)
        self._listeners = []

    @classmethod
    def factory(cls):
        return cls(cls.FACTORY)

    @classmethod
    def from_dict(cls, data):
        return cls.factory().update(data)

    def to_bytes(self):
        return bytes(self._buf)

    def copy(self):
        return type(self)(self.to_bytes())

    def load(self, data):
        """Replace the whole contents in place (views stay valid)."""
        data = data.to_bytes() if isinstance(data, Image) else bytes(data)
        if len(data) != self.SIZE:
            raise ValueError('%s needs %d bytes, got %d' % (type(self).__name__, self.SIZE, len(data)))
        self._buf[:] = data
        self._changed(None)

    def on_change(self, callback):
        """Register ``callback(image, field_info_or_None)`` called after every write."""
        self._listeners.append(callback)
        return callback

    def _changed(self, info):
        for cb in list(self._listeners):
            cb(self, info)

    def validate(self):
        """Firmware-equivalent validation. Returns a list of problems."""
        return self.problems(firmware_only=True)

    def is_valid(self):
        return not self.validate()

    def lint(self):
        """Firmware checks plus editor-level rules (ranges low<=high, printable labels, 7-bit data)."""
        out = self.problems(firmware_only=False)
        if any(b > 0x7F for b in self._buf):
            out.append('image contains bytes > 0x7F (not transmittable in SysEx)')
        return out

    def __eq__(self, other):
        return type(self) is type(other) and self.to_bytes() == other.to_bytes()

    def __hash__(self):
        return hash(self.to_bytes())
'''

PY_MESSAGES = r'''

# --------------------------------------------------------------------------- SysEx messages

def _byte(v, what):
    if not isinstance(v, int) or not 0 <= v <= 0x7F:
        raise ValueError('%s must be 0..127, got %r' % (what, v))
    return v


def _header(device_id, command, length):
    msg = bytearray(length)
    msg[0] = 0xF0
    msg[1] = MANUFACTURER_ID
    msg[2] = PRODUCT_ID
    msg[3] = 0
    msg[4] = _byte(device_id, 'device_id')
    msg[5] = command
    msg[6] = 0
    msg[-1] = 0xF7
    return msg


def _image_bytes(image, cls):
    if isinstance(image, Image):
        if not isinstance(image, cls):
            raise TypeError('expected %s, got %s' % (cls.__name__, type(image).__name__))
        data = image.to_bytes()
    else:
        data = bytes(image)
    if len(data) != cls.SIZE:
        raise ValueError('%s needs %d bytes' % (cls.__name__, cls.SIZE))
    if any(b > 0x7F for b in data):
        raise ValueError('image contains bytes > 0x7F')
    return data


class Message:
    """A decoded Xboard SysEx message."""

    __slots__ = ('command', 'device_id', 'location', 'reason', 'image', 'raw')

    def __init__(self, command, device_id=BROADCAST_DEVICE_ID, location=None, reason=None, image=None, raw=None):
        self.command = Command(command)
        self.device_id = device_id
        self.location = location
        self.reason = reason
        self.image = image
        self.raw = raw

    @property
    def name(self):
        return MESSAGES[self.command]['name']

    def encode(self):
        return encode(self)

    def __repr__(self):
        extra = ''.join(' %s=%r' % (k, getattr(self, k)) for k in ('location', 'reason') if getattr(self, k) is not None)
        if self.image is not None:
            extra += ' image=%s' % type(self.image).__name__
        return '<Message %s dev=%d%s>' % (self.name, self.device_id, extra)


class Evaluation:
    """Result of :func:`evaluate`."""

    __slots__ = ('status', 'command', 'device_id', 'reserved', 'location', 'reason')

    def __init__(self, status, command=None, device_id=None, reserved=None, location=None, reason=None):
        self.status, self.command, self.device_id = status, command, device_id
        self.reserved, self.location, self.reason = reserved, location, reason

    @property
    def ok(self):
        return self.status == Status.OK

    def __repr__(self):
        return '<Evaluation %s cmd=%s dev=%s loc=%s>' % (Status(self.status).name, self.command, self.device_id, self.location)


def is_xboard_sysex(data):
    """True if ``data`` starts like an Xboard SysEx message (any device id)."""
    return len(data) >= 8 and data[0] == 0xF0 and data[1] == MANUFACTURER_ID and data[2] in ACCEPTED_PRODUCT_IDS


def evaluate(data, expected_device_id=BROADCAST_DEVICE_ID):
    """Classify a message exactly like the original editor.

    ``expected_device_id`` = 0x7F accepts any device. Status MALFORMED (0) is an
    extension of this library for messages too short to evaluate.
    """
    data = bytes(data)
    if len(data) < 7 or data[0] != 0xF0:
        return Evaluation(Status.MALFORMED)
    if data[1] != MANUFACTURER_ID or data[2] not in ACCEPTED_PRODUCT_IDS:
        return Evaluation(Status.BAD_HEADER)
    dev = data[4]
    if expected_device_id != BROADCAST_DEVICE_ID and dev != expected_device_id:
        return Evaluation(Status.DEVICE_ID_MISMATCH, device_id=dev)
    cmd, res = data[5], data[6]
    ev = Evaluation(Status.OK, cmd, dev, res)
    info = MESSAGES.get(cmd)
    if info is None:
        ev.status = Status.UNKNOWN_COMMAND
        return ev
    if len(data) < info['length']:
        ev.status = Status.MALFORMED
        return ev
    if info['locationOffset'] is not None:
        ev.location = data[info['locationOffset']]
    if info['reasonOffset'] is not None:
        ev.reason = data[info['reasonOffset']]
    if res != 0:
        ev.status = Status.RESERVED_BYTE_NOT_ZERO
        return ev
    if info['reasonOffset'] is not None and not (info['reasonMin'] <= ev.reason <= info['reasonMax']):
        ev.status = Status.NAK_REASON_OUT_OF_RANGE
        return ev
    if info['locationOffset'] is not None and ev.location > info['locationMax']:
        ev.status = Status.LOCATION_OUT_OF_RANGE
        return ev
    if info['image'] is not None:
        cls = IMAGE_CLASSES[info['image']]
        start = info['imageOffset']
        img = cls(data[start:start + cls.SIZE])
        if not img.is_valid():
            ev.status = Status.IMAGE_FAILED_VALIDATION
    return ev


def decode(data, expected_device_id=BROADCAST_DEVICE_ID, strict=True):
    """Decode an Xboard SysEx message into a :class:`Message`.

    With ``strict`` (default) any non-OK evaluation raises :class:`ProtocolError`;
    with ``strict=False`` images that fail firmware validation are still returned.
    """
    data = bytes(data)
    ev = evaluate(data, expected_device_id)
    if ev.status != Status.OK and (strict or ev.status != Status.IMAGE_FAILED_VALIDATION):
        raise ProtocolError(ev.status)
    info = MESSAGES[ev.command]
    image = None
    if info['image'] is not None:
        cls = IMAGE_CLASSES[info['image']]
        image = cls(data[info['imageOffset']:info['imageOffset'] + cls.SIZE])
    return Message(ev.command, ev.device_id, ev.location, ev.reason, image, data)


def encode(msg):
    """Encode a :class:`Message` (or any object with the same attributes)."""
    info = MESSAGES[int(msg.command)]
    out = _header(msg.device_id, info['command'], info['length'])
    if info['locationOffset'] is not None:
        out[info['locationOffset']] = _location(msg.location, info)
    if info['reasonOffset'] is not None:
        r = msg.reason
        if not (info['reasonMin'] <= r <= info['reasonMax']):
            raise ValueError('reason out of range')
        out[info['reasonOffset']] = r
    if info['image'] is not None:
        cls = IMAGE_CLASSES[info['image']]
        data = _image_bytes(msg.image, cls)
        out[info['imageOffset']:info['imageOffset'] + cls.SIZE] = data
    return bytes(out)


def _location(loc, info):
    if not isinstance(loc, int) or not 0 <= loc <= info['locationMax']:
        raise ValueError('location must be 0..%d, got %r' % (info['locationMax'], loc))
    return loc


# --------------------------------------------------------------------------- identity

class Identity:
    __slots__ = ('device_id', 'member_code', 'model', 'firmware', 'raw')

    def __init__(self, device_id, member_code, model, firmware, raw):
        self.device_id, self.member_code, self.model, self.firmware, self.raw = device_id, member_code, model, firmware, raw

    @property
    def firmware_text(self):
        return ''.join(chr(b) if 32 <= b < 127 else '.' for b in self.firmware)

    def __repr__(self):
        return '<Identity %s dev=%d fw=%s>' % (self.model['name'] if self.model else 'unknown', self.device_id, self.firmware.hex())


def parse_identity_reply(data):
    """Return an :class:`Identity` for a valid Xboard identity reply, else None."""
    data = bytes(data)
    if len(data) < IDENTITY_REPLY_MIN_LENGTH:
        return None
    for off, val in IDENTITY_REPLY_FIXED:
        if data[off] != val:
            return None
    member = data[IDENTITY_MEMBER_OFFSET]
    model = MODELS_BY_MEMBER.get(member)
    fw = data[IDENTITY_FIRMWARE_OFFSET:IDENTITY_FIRMWARE_OFFSET + 4]
    return Identity(data[2], member, model, fw, data)


def model_by_id(model_id):
    for m in MODELS:
        if m['id'] == model_id:
            return m
    raise KeyError(model_id)


# --------------------------------------------------------------------------- files (.xbp / .xbb)

def split_sysex(stream):
    """Split a byte stream into complete F0..F7 messages (bytes outside are ignored)."""
    out, cur = [], None
    for b in bytes(stream):
        if b == 0xF0:
            cur = bytearray([b])
        elif cur is not None:
            cur.append(b)
            if b == 0xF7:
                out.append(bytes(cur))
                cur = None
            elif b > 0x7F and b < 0xF8:
                cur = None
    return out


class PatchFile:
    """Contents of a .xbp file: one patch image and optionally its zones."""

    def __init__(self, patch=None, zones=None):
        self.patch = patch if patch is not None else PatchImage()
        self.zones = zones

    @classmethod
    def parse(cls, data):
        patch = zones = None
        for m in split_sysex(data):
            try:
                msg = decode(m, strict=False)
            except ProtocolError:
                continue
            if msg.command == Command.PATCH_TRANSFER and patch is None:
                patch = msg.image
            elif msg.command == Command.ZONES_TRANSFER and zones is None:
                zones = msg.image
        if patch is None:
            raise XboardError('not an Xboard patch file')
        return cls(patch, zones)

    def to_bytes(self):
        out = encode_patch_transfer(FILE_DEVICE_ID, FILE_LOCATION, self.patch)
        if self.zones is not None:
            out += encode_zones_transfer(FILE_DEVICE_ID, FILE_LOCATION, self.zones)
        return out


class BankFile:
    """Contents of a .xbb file: bank settings + 16 patches + 16 zone sets."""

    def __init__(self, bank=None, patches=None, zones=None):
        self.bank = bank if bank is not None else BankImage()
        self.patches = list(patches) if patches is not None else [PatchImage() for _ in range(NUM_PATCHES)]
        self.zones = list(zones) if zones is not None else [ZonesImage() for _ in range(NUM_PATCHES)]

    @classmethod
    def parse(cls, data):
        bank, patches, zones = None, [], []
        for m in split_sysex(data):
            try:
                msg = decode(m, strict=False)
            except ProtocolError:
                continue
            if msg.command == Command.BANK_SETTINGS_TRANSFER and bank is None:
                bank = msg.image
            elif msg.command == Command.PATCH_TRANSFER:
                patches.append(msg.image)
            elif msg.command == Command.ZONES_TRANSFER:
                zones.append(msg.image)
        if bank is None or len(patches) != NUM_PATCHES:
            raise XboardError('not an Xboard bank file (bank=%s, patches=%d)' % (bank is not None, len(patches)))
        if len(zones) != NUM_PATCHES:
            zones = [ZonesImage() for _ in range(NUM_PATCHES)]
        return cls(bank, patches, zones)

    def to_bytes(self):
        out = encode_bank_settings_transfer(FILE_DEVICE_ID, self.bank)
        for p in self.patches:
            out += encode_patch_transfer(FILE_DEVICE_ID, FILE_LOCATION, p)
        for z in self.zones:
            out += encode_zones_transfer(FILE_DEVICE_ID, FILE_LOCATION, z)
        return out


def read_file(data):
    """Parse .xbp or .xbb data; returns a PatchFile or BankFile."""
    msgs = split_sysex(data)
    if any(len(m) > 5 and m[5] == Command.BANK_SETTINGS_TRANSFER for m in msgs):
        return BankFile.parse(data)
    return PatchFile.parse(data)


# --------------------------------------------------------------------------- real-time output of controllers

def controller_channel(patch, index):
    """MIDI channel (0..15) a controller transmits on, following the patch channel rules."""
    c = patch.controllers[index]
    return c.channel if patch.per_control_channels else patch.basic_channel


def controller_messages(patch, index, value, channel=None):
    """Raw MIDI messages a controller sends for ``value`` (7-bit or 14-bit by mode).

    Mirrors the documented behaviour (owner's manual, MIDI 1.0, RP-049); the exact
    firmware ordering of NRPN/RPN streams has not been captured from hardware.
    """
    c = patch.controllers[index]
    ch = controller_channel(patch, index) if channel is None else channel
    mode = c.mode
    if mode == ControllerMode.CC:
        return [bytes([0xB0 | ch, c.cc, value & 0x7F])]
    if mode == ControllerMode.PITCH_BEND:
        return [bytes([0xE0 | ch, value & 0x7F, (value >> 7) & 0x7F])]
    if mode == ControllerMode.CHANNEL_PRESSURE:
        return [bytes([0xD0 | ch, value & 0x7F])]
    if mode == ControllerMode.NRPN:
        return [bytes([0xB0 | ch, 99, c.cc]), bytes([0xB0 | ch, 98, c.value]),
                bytes([0xB0 | ch, 6, (value >> 7) & 0x7F]), bytes([0xB0 | ch, 38, value & 0x7F])]
    if mode == ControllerMode.MIDI_3D:
        return [bytes([0xB0 | ch, 101, 0x3D]), bytes([0xB0 | ch, 100, c.cc]),
                bytes([0xB0 | ch, 6, (value >> 7) & 0x7F]), bytes([0xB0 | ch, 38, value & 0x7F])]
    return []


def controller_is_14bit(mode):
    return mode in (ControllerMode.NRPN, ControllerMode.MIDI_3D, ControllerMode.PITCH_BEND)
'''


def gen_python(spec):
    S = spec['sysex']
    dev = spec['device']
    L = []
    w = L.append
    w('# -*- coding: utf-8 -*-')
    w(banner(spec, '#'))
    w('"""%s' % spec['device']['name'] + ' SysEx protocol: images, messages, files.')
    w('')
    w(wrap_doc(spec['doc']))
    w('"""')
    w('from __future__ import annotations')
    w('')
    w('import enum')
    w('import re')
    w('')
    w('SPEC_VERSION = %r' % spec['spec_version'])
    w('SPEC_SHA256 = %r' % spec['_sha256'])
    w('DEVICE_NAME = %r' % dev['name'])
    w('PORT_NAME_HINTS = %s' % py_literal(dev['port_name_hints']))
    w('MANUFACTURER_ID = 0x%02X' % S['manufacturer_id'])
    w('PRODUCT_ID = 0x%02X' % S['product_id'])
    w('ACCEPTED_PRODUCT_IDS = frozenset(%s)' % py_literal(S['accepted_product_ids']))
    w('BROADCAST_DEVICE_ID = 0x%02X' % S['broadcast_device_id'])
    w('REPLY_TIMEOUT_MS = %d' % S['reply_timeout_ms'])
    w('DEFAULT_RETRIES = %d' % S['default_retries'])
    loc = S['locations']
    w('ACTIVE_LOCATION = %d' % loc['active'])
    w('FIRST_PATCH = %d' % loc['first_stored'])
    w('LAST_PATCH = %d' % loc['last_stored'])
    w('NUM_PATCHES = LAST_PATCH - FIRST_PATCH + 1')
    w('FILE_DEVICE_ID = %d' % spec['files']['device_id'])
    w('FILE_LOCATION = %d' % spec['files']['location'])
    w('PATCH_FILE_EXTENSION = %r' % spec['files']['patch']['extension'])
    w('BANK_FILE_EXTENSION = %r' % spec['files']['bank']['extension'])
    w('')
    ident = dev['identity']
    w('IDENTITY_REQUEST = bytes(%r)' % ident['request'])
    fixed = [(f['offset'], f['value']) for f in ident['reply_layout'] if 'value' in f]
    w('IDENTITY_REPLY_FIXED = %s' % py_literal(fixed))
    w('IDENTITY_REPLY_MIN_LENGTH = %d' % ident['min_length'])
    w('IDENTITY_MEMBER_OFFSET = %d' % next(f['offset'] for f in ident['reply_layout'] if f['name'] == 'member_lsb'))
    w('IDENTITY_FIRMWARE_OFFSET = %d' % next(f['offset'] for f in ident['reply_layout'] if f['name'] == 'firmware'))
    w('MODELS = (')
    for m in dev['models']:
        w('    %s,' % py_literal(m))
    w(')')
    w("MODELS_BY_MEMBER = {m['member_code']: m for m in MODELS}")
    w('')
    # Commands / statuses
    w('')
    w('class Command(enum.IntEnum):')
    w('    """SysEx command byte (message byte 5)."""')
    for m in S['messages']:
        w('    %s = 0x%02X' % (const(m['name']), m['command']))
    w('')
    w('')
    w('class Status(enum.IntEnum):')
    w('    """Evaluation status as the original editor reports it; 0 is a library extension."""')
    w('    MALFORMED = 0')
    for k, v in S['evaluation_status']['values'].items():
        w('    %s = %s' % (const(v.split(' ')[0]), k))
    w('')
    w('')
    w('class ControllerMode(enum.IntEnum):')
    w('    """Controller record "mode" byte (a MIDI status nibble)."""')
    for k, v in enum_values(spec, 'controller_mode').items():
        w('    %s = %d' % ({'3d_midi': 'MIDI_3D'}.get(v, const(v)), k))
    w('')
    w('')
    w('ENUMS = {')
    for name in spec['enums']:
        w('    %r: %s,' % (name, py_literal(enum_values(spec, name))))
    w('}')
    w('CHARSETS = {')
    for name, cs in spec['charsets'].items():
        w('    %r: %s,' % (name, py_literal({'ranges': [tuple(r) for r in cs['ranges']], 'pad': cs['pad'],
                                               'firmware_validated': cs.get('firmware_validated', True)})))
    w('}')
    w('MESSAGES = {')
    for row in message_table(spec):
        w('    0x%02X: %s,' % (row['command'], py_literal({k: v for k, v in row.items() if k != 'doc'})))
    w('}')
    w("MESSAGES_BY_NAME = {v['name']: v for v in MESSAGES.values()}")
    w('FLOWS = %s' % py_literal({k: v for k, v in spec['flows'].items() if k != 'doc'}))
    w(PY_RUNTIME)

    # records
    for iname, img in spec['images'].items():
        for g in img.get('groups', []):
            cls = record_class(g['name'])
            w('')
            w('class %s(Record):' % cls)
            w('    """%s record (%d bytes, %d per %s image).' % (g['label'], g['stride'], g['count'], iname))
            if g.get('doc'):
                w('')
                w(wrap_doc(g['doc'], 84, '    '))
            w('    """')
            w('')
            w('    SIZE = %d' % g['stride'])
            w('    FIELDS = (')
            for f in g['fields']:
                w('        FieldInfo(**%s),' % py_literal(dict((k, v) for k, v in _py_meta(field_meta(spec, f, g)).items())))
            w('    )')
            for i, f in enumerate(g['fields']):
                w('    %s = _Field(FIELDS[%d])' % (f['name'], i))
                if f.get('doc'):
                    w('    """%s"""' % f['doc'].replace('"', "'"))
            if g.get('items'):
                w('')
                w('    ITEMS = %s' % py_literal(g['items']))
                w('')
                w('    @property')
                w('    def key(self):')
                w("        return self.ITEMS[self.index]['key']")
                w('')
                w('    @property')
                w('    def kind(self):')
                w("        return self.ITEMS[self.index]['kind']")
                w('')
                w('    @property')
                w('    def allowed_modes(self):')
                w("        return KINDS_%s[self.kind]['modes']" % const(g['name']))
            w('')
        w('')
        cls = image_class(iname)
        w('class %s(Image):' % cls)
        w('    """%s image (%d bytes)."""' % (iname.capitalize(), img['size']))
        w('')
        w('    SIZE = %d' % img['size'])
        w("    FACTORY = bytes.fromhex(%r)" % img['factory_default_hex'])
        w('    FIELDS = (')
        for f in img['fields']:
            w('        FieldInfo(**%s),' % py_literal(_py_meta(field_meta(spec, f))))
        w('    )')
        groups = img.get('groups', [])
        if groups:
            w('    GROUPS = (')
            for g in groups:
                gi = {'name': g['name'], 'label': g['label'], 'offset': g['offset'], 'stride': g['stride'], 'count': g['count'],
                      'item_label': g.get('item_label', g['label'] + ' {n}'), 'doc': g.get('doc', '')}
                w('        GroupInfo(record=%s, %s),' % (record_class(g['name']), ', '.join('%s=%s' % (k, py_literal(v)) for k, v in gi.items())))
            w('    )')
        for i, f in enumerate(img['fields']):
            w('    %s = _Field(FIELDS[%d])' % (f['name'], i))
            if f.get('doc'):
                w('    """%s"""' % f['doc'].replace('"', "'"))
        for i, g in enumerate(groups):
            w('    %s = _Group(GROUPS[%d], %s)' % (g['name'], i, record_class(g['name'])))
        for g in groups:
            if g.get('items'):
                w('')
                w('    def %s_by_key(self, key):' % singular(g['name']))
                w('        for item in self.%s:' % g['name'])
                w('            if item.key == key:')
                w('                return item')
                w('        raise KeyError(key)')
        w('')
        for g in groups:
            if g.get('kinds'):
                w('KINDS_%s = %s' % (const(g['name']), py_literal(g['kinds'])))
        w('')
    w('IMAGE_CLASSES = {%s}' % ', '.join('%r: %s' % (n, image_class(n)) for n in spec['images']))
    w(PY_MESSAGES)

    # message builders
    w('')
    w('# --------------------------------------------------------------------------- message builders (one per spec message)')
    for row in message_table(spec):
        args = ['device_id=BROADCAST_DEVICE_ID']
        call = ['device_id']
        if row['locationOffset'] is not None:
            args.insert(0, 'location')
        if row['reasonOffset'] is not None:
            args.insert(0, 'reason')
        if row['image'] is not None:
            args.insert(0, 'image')
        # natural order: device_id first for transfers/requests to match the JS API
        params = ['device_id']
        if row['locationOffset'] is not None:
            params.append('location')
        if row['reasonOffset'] is not None:
            params.append('reason')
        if row['image'] is not None:
            params.append('image')
        sig = ', '.join(params)
        w('')
        w('')
        w('def encode_%s(%s):' % (row['name'], sig))
        w('    """%s (command 0x%02X, %d bytes)."""' % (row['doc'].replace('"', "'"), row['command'], row['length']))
        kw = ', '.join('%s=%s' % (p, p) for p in params if p != 'device_id')
        w('    return encode(Message(Command.%s, device_id%s))' % (const(row['name']), (', ' + kw) if kw else ''))
    w('')
    w('')
    w("__all__ = [n for n in dir() if not n.startswith('_')]")
    return '\n'.join(L) + '\n'


def _py_meta(meta):
    m = dict(meta)
    m['js_name'] = m.pop('jsName')
    m['display_offset'] = m.pop('displayOffset')
    if m['param'] is not None:
        m['param'] = tuple(m['param'])
    return m


# --------------------------------------------------------------------------- JavaScript

JS_RUNTIME = r'''
export class XboardError extends Error {}

export class ProtocolError extends XboardError {
  constructor(status, message) {
    super(message || statusName(status));
    this.status = status;
  }
}

export function statusName(status) {
  for (const [k, v] of Object.entries(Status)) if (v === status) return k;
  return String(status);
}

const NOTE_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'];

/** MIDI note number -> name, using C4 = 60. */
export function noteName(n) {
  return NOTE_NAMES[n % 12] + (Math.floor(n / 12) - 1);
}

export function parseNote(text) {
  const t = String(text).trim().toUpperCase().replace('♯', '#');
  if (/^-?\d+$/.test(t)) return parseInt(t, 10);
  const m = /^([A-G])([#B]?)(-?\d+)$/.exec(t);
  if (!m) throw new Error('not a note name: ' + text);
  const base = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 }[m[1]];
  const acc = { '#': 1, B: -1, '': 0 }[m[2]];
  return (parseInt(m[3], 10) + 1) * 12 + base + acc;
}

function inCharset(name, code) {
  return CHARSETS[name].ranges.some(([a, b]) => code >= a && code <= b);
}

export function fieldChoices(info) {
  if (info.format === 'enum') {
    return Object.keys(ENUMS[info.enum]).map(Number).sort((a, b) => a - b)
      .filter((v) => info.min == null || (v >= info.min && v <= info.max))
      .map((v) => [v, ENUMS[info.enum][v]]);
  }
  if (info.format === 'bool') return [[0, 'Off'], [1, 'On']];
  return null;
}

export function toDisplay(info, value) {
  if (info.encoding === 'ascii') return value;
  if (info.format === 'enum') return ENUMS[info.enum][value] ?? String(value);
  if (info.format === 'bool') return value ? 'On' : 'Off';
  if (info.format === 'note') return noteName(value);
  return String(value + info.displayOffset);
}

export function fromDisplay(info, text) {
  if (info.encoding === 'ascii') return text;
  const t = String(text).trim();
  if (info.format === 'enum') {
    for (const [v, lab] of Object.entries(ENUMS[info.enum])) if (lab.toLowerCase() === t.toLowerCase()) return Number(v);
    return parseInt(t, 10);
  }
  if (info.format === 'bool') return ['1', 'on', 'true', 'yes'].includes(t.toLowerCase()) ? 1 : 0;
  if (info.format === 'note') return parseNote(t);
  return parseInt(t, 10) - info.displayOffset;
}

export function decodeField(buf, base, info) {
  const o = base + info.offset;
  switch (info.encoding) {
    case 'u7': return buf[o];
    case 'bit': return (buf[o] >> info.bit) & 1;
    case 'u14': return (buf[o] << 7) | buf[o + 1];
    case 'u8split': return buf[o] | (buf[o + 1] << 7);
    case 'ascii': {
      let s = '';
      for (let i = 0; i < info.length; i++) s += String.fromCharCode(buf[o + i]);
      return s.replace(/ +$/, '');
    }
    default: throw new XboardError('unknown encoding ' + info.encoding);
  }
}

export function encodeField(buf, base, info, value) {
  const o = base + info.offset;
  if (info.encoding === 'ascii') {
    if (typeof value !== 'string') throw new TypeError(info.name + ' expects a string');
    const bad = [...new Set([...value].filter((ch) => !inCharset(info.charset, ch.charCodeAt(0))))];
    if (bad.length) throw new RangeError(info.name + ': characters not allowed: ' + bad.join(''));
    const pad = CHARSETS[info.charset].pad;
    for (let i = 0; i < info.length; i++) buf[o + i] = i < value.length ? value.charCodeAt(i) : pad;
    return;
  }
  if (typeof value === 'boolean') value = value ? 1 : 0;
  if (!Number.isInteger(value)) throw new TypeError(info.name + ' expects an integer, got ' + value);
  if (value < info.min || value > info.max) throw new RangeError(`${info.name}: ${value} out of range ${info.min}..${info.max}`);
  switch (info.encoding) {
    case 'u7': buf[o] = value; break;
    case 'bit': buf[o] = (buf[o] & ~(1 << info.bit) & 0xff) | (value << info.bit); break;
    case 'u14': buf[o] = (value >> 7) & 0x7f; buf[o + 1] = value & 0x7f; break;
    case 'u8split': buf[o] = value & 0x7f; buf[o + 1] = (value >> 7) & 0x01; break;
    default: throw new XboardError('unknown encoding ' + info.encoding);
  }
}

/** Validates one field like the original editor; returns an error string or null. */
export function firmwareCheck(buf, base, info) {
  const o = base + info.offset;
  switch (info.encoding) {
    case 'u7': return buf[o] >= info.min && buf[o] <= info.max ? null : `${info.name}=${buf[o]} not in ${info.min}..${info.max}`;
    case 'u14': return buf[o] <= 0x7f ? null : `${info.name} high byte ${buf[o]} > 127`;
    case 'u8split': return buf[o] > 0x7f || buf[o + 1] > 1 ? `${info.name} bytes ${buf[o]},${buf[o + 1]} invalid` : null;
    case 'ascii':
      if (CHARSETS[info.charset].firmware_validated === false) return null;
      for (let i = 0; i < info.length; i++) if (!inCharset(info.charset, buf[o + i])) return `${info.name}: byte ${i} (0x${buf[o + i].toString(16)}) not allowed`;
      return null;
    default: return null;
  }
}

export class Record {
  constructor(buf, base = 0, parent = null, index = null) {
    this.buf = buf;
    this.base = base;
    this.parent = parent;
    this.index = index;
  }
  _get(info) { return decodeField(this.buf, this.base, info); }
  _set(info, value) { encodeField(this.buf, this.base, info, value); this._changed(info); }
  _changed(info) { if (this.parent) this.parent._changed(info); }
  _group(name, Cls) {
    this._groups = this._groups || {};
    if (!this._groups[name]) {
      const g = this.constructor.GROUPS.find((x) => x.name === name);
      this._groups[name] = Array.from({ length: g.count }, (_, i) => new Cls(this.buf, this.base + g.offset + i * g.stride, this, i));
    }
    return this._groups[name];
  }
  field(name) { const f = this.constructor.FIELDS.find((x) => x.name === name); if (!f) throw new Error('no field ' + name); return f; }
  get(name) { return this._get(this.field(name)); }
  set(name, value) { this._set(this.field(name), value); }
  raw() { return this.buf.slice(this.base, this.base + this.constructor.SIZE); }
  toDict() {
    const d = {};
    for (const f of this.constructor.FIELDS) d[f.name] = this._get(f);
    for (const g of this.constructor.GROUPS) d[g.name] = this[g.jsName].map((r) => r.toDict());
    return d;
  }
  update(data) {
    const F = this.constructor.FIELDS;
    for (const f of F) if (f.name in data && !(f.overlaps && f.encoding === 'u7' && f.overlaps in data)) this._set(f, data[f.name]);
    for (const f of F) if (f.overlaps && f.encoding !== 'u7' && f.name in data) this._set(f, data[f.name]);
    for (const g of this.constructor.GROUPS) if (g.name in data) this[g.jsName].forEach((r, i) => data[g.name][i] && r.update(data[g.name][i]));
    return this;
  }
  problems(firmwareOnly = true) {
    const out = [];
    for (const f of this.constructor.FIELDS) { const e = firmwareCheck(this.buf, this.base, f); if (e) out.push(e); }
    for (const g of this.constructor.GROUPS) for (const r of this[g.jsName]) for (const p of r.problems(firmwareOnly)) out.push(`${g.name}[${r.index}].${p}`);
    if (!firmwareOnly) out.push(...this._lint());
    return out;
  }
  _lint() {
    const out = [];
    for (const f of this.constructor.FIELDS) {
      if (f.encoding === 'ascii' && CHARSETS[f.charset].firmware_validated === false) {
        for (let i = 0; i < f.length; i++) { const b = this.buf[this.base + f.offset + i]; if (b < 32 || b > 126) { out.push(`${f.name} contains non-printable characters`); break; } }
      }
      if (f.constraint) {
        const [a, op, b] = f.constraint.split(' ');
        const va = this.get(a), vb = this.get(b);
        const ok = op === '<=' ? va <= vb : op === '<' ? va < vb : va >= vb;
        if (!ok) out.push(`${a} (${va}) violates ${f.constraint}`);
      }
    }
    return out;
  }
}
Record.FIELDS = [];
Record.GROUPS = [];

export class Image extends Record {
  constructor(data) {
    const Cls = new.target;
    if (data == null) data = Cls.FACTORY;
    if (data instanceof Image) data = data.toBytes();
    if (data.length !== Cls.SIZE) throw new RangeError(`${Cls.name} needs ${Cls.SIZE} bytes, got ${data.length}`);
    super(Uint8Array.from(data), 0);
    this._listeners = [];
  }
  static factory() { return new this(this.FACTORY); }
  static fromDict(d) { return this.factory().update(d); }
  toBytes() { return Uint8Array.from(this.buf); }
  copy() { return new this.constructor(this.toBytes()); }
  load(data) {
    if (data instanceof Image) data = data.toBytes();
    if (data.length !== this.constructor.SIZE) throw new RangeError('wrong size');
    this.buf.set(data);
    this._changed(null);
  }
  onChange(cb) { this._listeners.push(cb); return cb; }
  _changed(info) { for (const cb of [...this._listeners]) cb(this, info); }
  validate() { return this.problems(true); }
  isValid() { return this.validate().length === 0; }
  lint() {
    const out = this.problems(false);
    if (this.buf.some((b) => b > 0x7f)) out.push('image contains bytes > 0x7F (not transmittable in SysEx)');
    return out;
  }
  equals(other) { return other && other.constructor === this.constructor && this.buf.every((b, i) => b === other.buf[i]); }
}

export function hexToBytes(hex) {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.substr(i * 2, 2), 16);
  return out;
}

export function bytesToHex(bytes, sep = '') {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join(sep);
}
'''

JS_MESSAGES = r'''
// --------------------------------------------------------------------------- SysEx messages

function checkByte(v, what) {
  if (!Number.isInteger(v) || v < 0 || v > 0x7f) throw new RangeError(`${what} must be 0..127, got ${v}`);
  return v;
}

function header(deviceId, command, length) {
  const m = new Uint8Array(length);
  m[0] = 0xf0; m[1] = MANUFACTURER_ID; m[2] = PRODUCT_ID; m[3] = 0;
  m[4] = checkByte(deviceId, 'deviceId'); m[5] = command; m[6] = 0; m[length - 1] = 0xf7;
  return m;
}

function imageBytes(image, Cls) {
  let data;
  if (image instanceof Image) {
    if (!(image instanceof Cls)) throw new TypeError(`expected ${Cls.name}`);
    data = image.toBytes();
  } else data = Uint8Array.from(image);
  if (data.length !== Cls.SIZE) throw new RangeError(`${Cls.name} needs ${Cls.SIZE} bytes`);
  if (data.some((b) => b > 0x7f)) throw new RangeError('image contains bytes > 0x7F');
  return data;
}

export function isXboardSysex(data) {
  return data.length >= 8 && data[0] === 0xf0 && data[1] === MANUFACTURER_ID && ACCEPTED_PRODUCT_IDS.includes(data[2]);
}

/** Classify a message exactly like the original editor. */
export function evaluate(data, expectedDeviceId = BROADCAST_DEVICE_ID) {
  const ev = { status: Status.OK, command: null, deviceId: null, reserved: null, location: null, reason: null };
  if (data.length < 7 || data[0] !== 0xf0) return { ...ev, status: Status.MALFORMED };
  if (data[1] !== MANUFACTURER_ID || !ACCEPTED_PRODUCT_IDS.includes(data[2])) return { ...ev, status: Status.BAD_HEADER };
  const dev = data[4];
  if (expectedDeviceId !== BROADCAST_DEVICE_ID && dev !== expectedDeviceId) return { ...ev, status: Status.DEVICE_ID_MISMATCH, deviceId: dev };
  ev.command = data[5]; ev.deviceId = dev; ev.reserved = data[6];
  const info = MESSAGES[ev.command];
  if (!info) { ev.status = Status.UNKNOWN_COMMAND; return ev; }
  if (data.length < info.length) { ev.status = Status.MALFORMED; return ev; }
  if (info.locationOffset != null) ev.location = data[info.locationOffset];
  if (info.reasonOffset != null) ev.reason = data[info.reasonOffset];
  if (ev.reserved !== 0) { ev.status = Status.RESERVED_BYTE_NOT_ZERO; return ev; }
  if (info.reasonOffset != null && !(ev.reason >= info.reasonMin && ev.reason <= info.reasonMax)) { ev.status = Status.NAK_REASON_OUT_OF_RANGE; return ev; }
  if (info.locationOffset != null && ev.location > info.locationMax) { ev.status = Status.LOCATION_OUT_OF_RANGE; return ev; }
  if (info.image != null) {
    const Cls = IMAGE_CLASSES[info.image];
    const img = new Cls(data.slice(info.imageOffset, info.imageOffset + Cls.SIZE));
    if (!img.isValid()) ev.status = Status.IMAGE_FAILED_VALIDATION;
  }
  return ev;
}

/** Decode into {command, name, deviceId, location, reason, image, raw}; throws ProtocolError. */
export function decode(data, expectedDeviceId = BROADCAST_DEVICE_ID, strict = true) {
  data = Uint8Array.from(data);
  const ev = evaluate(data, expectedDeviceId);
  if (ev.status !== Status.OK && (strict || ev.status !== Status.IMAGE_FAILED_VALIDATION)) throw new ProtocolError(ev.status);
  const info = MESSAGES[ev.command];
  let image = null;
  if (info.image != null) {
    const Cls = IMAGE_CLASSES[info.image];
    image = new Cls(data.slice(info.imageOffset, info.imageOffset + Cls.SIZE));
  }
  return { command: ev.command, name: info.name, deviceId: ev.deviceId, location: ev.location, reason: ev.reason, image, raw: data };
}

/** Encode {command, deviceId, location?, reason?, image?}. */
export function encode(msg) {
  const info = MESSAGES[msg.command];
  if (!info) throw new RangeError('unknown command ' + msg.command);
  const out = header(msg.deviceId ?? BROADCAST_DEVICE_ID, info.command, info.length);
  if (info.locationOffset != null) {
    if (!Number.isInteger(msg.location) || msg.location < 0 || msg.location > info.locationMax) throw new RangeError('location must be 0..' + info.locationMax);
    out[info.locationOffset] = msg.location;
  }
  if (info.reasonOffset != null) {
    if (!(msg.reason >= info.reasonMin && msg.reason <= info.reasonMax)) throw new RangeError('reason out of range');
    out[info.reasonOffset] = msg.reason;
  }
  if (info.image != null) out.set(imageBytes(msg.image, IMAGE_CLASSES[info.image]), info.imageOffset);
  return out;
}

// --------------------------------------------------------------------------- identity

export function parseIdentityReply(data) {
  if (data.length < IDENTITY_REPLY_MIN_LENGTH) return null;
  for (const [off, val] of IDENTITY_REPLY_FIXED) if (data[off] !== val) return null;
  const member = data[IDENTITY_MEMBER_OFFSET];
  const firmware = Uint8Array.from(data.slice(IDENTITY_FIRMWARE_OFFSET, IDENTITY_FIRMWARE_OFFSET + 4));
  return {
    deviceId: data[2], memberCode: member, model: MODELS.find((m) => m.member_code === member) || null, firmware,
    firmwareText: Array.from(firmware, (b) => (b >= 32 && b < 127 ? String.fromCharCode(b) : '.')).join(''),
  };
}

// --------------------------------------------------------------------------- files (.xbp / .xbb)

export function splitSysex(stream) {
  const out = []; let cur = null;
  for (const b of stream) {
    if (b === 0xf0) cur = [b];
    else if (cur) {
      cur.push(b);
      if (b === 0xf7) { out.push(Uint8Array.from(cur)); cur = null; } else if (b > 0x7f && b < 0xf8) cur = null;
    }
  }
  return out;
}

function concat(parts) {
  const n = parts.reduce((a, p) => a + p.length, 0);
  const out = new Uint8Array(n); let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

export function parsePatchFile(data) {
  let patch = null, zones = null;
  for (const m of splitSysex(data)) {
    let msg; try { msg = decode(m, BROADCAST_DEVICE_ID, false); } catch (e) { continue; }
    if (msg.command === Command.PATCH_TRANSFER && !patch) patch = msg.image;
    else if (msg.command === Command.ZONES_TRANSFER && !zones) zones = msg.image;
  }
  if (!patch) throw new XboardError('not an Xboard patch file');
  return { kind: 'patch', patch, zones };
}

export function writePatchFile({ patch, zones = null }) {
  const parts = [encodePatchTransfer(FILE_DEVICE_ID, FILE_LOCATION, patch)];
  if (zones) parts.push(encodeZonesTransfer(FILE_DEVICE_ID, FILE_LOCATION, zones));
  return concat(parts);
}

export function parseBankFile(data) {
  let bank = null; const patches = []; let zones = [];
  for (const m of splitSysex(data)) {
    let msg; try { msg = decode(m, BROADCAST_DEVICE_ID, false); } catch (e) { continue; }
    if (msg.command === Command.BANK_SETTINGS_TRANSFER && !bank) bank = msg.image;
    else if (msg.command === Command.PATCH_TRANSFER) patches.push(msg.image);
    else if (msg.command === Command.ZONES_TRANSFER) zones.push(msg.image);
  }
  if (!bank || patches.length !== NUM_PATCHES) throw new XboardError('not an Xboard bank file');
  if (zones.length !== NUM_PATCHES) zones = Array.from({ length: NUM_PATCHES }, () => new ZonesImage());
  return { kind: 'bank', bank, patches, zones };
}

export function writeBankFile({ bank, patches, zones }) {
  const parts = [encodeBankSettingsTransfer(FILE_DEVICE_ID, bank)];
  for (const p of patches) parts.push(encodePatchTransfer(FILE_DEVICE_ID, FILE_LOCATION, p));
  for (const z of zones) parts.push(encodeZonesTransfer(FILE_DEVICE_ID, FILE_LOCATION, z));
  return concat(parts);
}

export function readFile(data) {
  const msgs = splitSysex(data);
  return msgs.some((m) => m.length > 5 && m[5] === Command.BANK_SETTINGS_TRANSFER) ? parseBankFile(data) : parsePatchFile(data);
}

// --------------------------------------------------------------------------- real-time output of controllers

export function controllerChannel(patch, index) {
  return patch.perControlChannels ? patch.controllers[index].channel : patch.basicChannel;
}

export function controllerIs14Bit(mode) {
  return mode === ControllerMode.NRPN || mode === ControllerMode.MIDI_3D || mode === ControllerMode.PITCH_BEND;
}

export function controllerMessages(patch, index, value, channel = null) {
  const c = patch.controllers[index];
  const ch = channel == null ? controllerChannel(patch, index) : channel;
  switch (c.mode) {
    case ControllerMode.CC: return [[0xb0 | ch, c.cc, value & 0x7f]];
    case ControllerMode.PITCH_BEND: return [[0xe0 | ch, value & 0x7f, (value >> 7) & 0x7f]];
    case ControllerMode.CHANNEL_PRESSURE: return [[0xd0 | ch, value & 0x7f]];
    case ControllerMode.NRPN: return [[0xb0 | ch, 99, c.cc], [0xb0 | ch, 98, c.value], [0xb0 | ch, 6, (value >> 7) & 0x7f], [0xb0 | ch, 38, value & 0x7f]];
    case ControllerMode.MIDI_3D: return [[0xb0 | ch, 101, 0x3d], [0xb0 | ch, 100, c.cc], [0xb0 | ch, 6, (value >> 7) & 0x7f], [0xb0 | ch, 38, value & 0x7f]];
    default: return [];
  }
}
'''


def gen_js(spec):
    S = spec['sysex']
    dev = spec['device']
    L = []
    w = L.append
    w(banner(spec, '//'))
    w('// %s' % spec['doc'][:200])
    w('/* eslint-disable */')
    w('')
    w('export const SPEC_VERSION = %s;' % js_literal(spec['spec_version']))
    w('export const SPEC_SHA256 = %s;' % js_literal(spec['_sha256']))
    w('export const DEVICE_NAME = %s;' % js_literal(dev['name']))
    w('export const PORT_NAME_HINTS = %s;' % js_literal(dev['port_name_hints']))
    w('export const MANUFACTURER_ID = 0x%02x;' % S['manufacturer_id'])
    w('export const PRODUCT_ID = 0x%02x;' % S['product_id'])
    w('export const ACCEPTED_PRODUCT_IDS = %s;' % js_literal(S['accepted_product_ids']))
    w('export const BROADCAST_DEVICE_ID = 0x%02x;' % S['broadcast_device_id'])
    w('export const REPLY_TIMEOUT_MS = %d;' % S['reply_timeout_ms'])
    w('export const DEFAULT_RETRIES = %d;' % S['default_retries'])
    loc = S['locations']
    w('export const ACTIVE_LOCATION = %d;' % loc['active'])
    w('export const FIRST_PATCH = %d;' % loc['first_stored'])
    w('export const LAST_PATCH = %d;' % loc['last_stored'])
    w('export const NUM_PATCHES = LAST_PATCH - FIRST_PATCH + 1;')
    w('export const FILE_DEVICE_ID = %d;' % spec['files']['device_id'])
    w('export const FILE_LOCATION = %d;' % spec['files']['location'])
    w('export const PATCH_FILE_EXTENSION = %s;' % js_literal(spec['files']['patch']['extension']))
    w('export const BANK_FILE_EXTENSION = %s;' % js_literal(spec['files']['bank']['extension']))
    ident = dev['identity']
    w('export const IDENTITY_REQUEST = Uint8Array.from(%s);' % js_literal(ident['request']))
    w('export const IDENTITY_REPLY_FIXED = %s;' % js_literal([[f['offset'], f['value']] for f in ident['reply_layout'] if 'value' in f]))
    w('export const IDENTITY_REPLY_MIN_LENGTH = %d;' % ident['min_length'])
    w('export const IDENTITY_MEMBER_OFFSET = %d;' % next(f['offset'] for f in ident['reply_layout'] if f['name'] == 'member_lsb'))
    w('export const IDENTITY_FIRMWARE_OFFSET = %d;' % next(f['offset'] for f in ident['reply_layout'] if f['name'] == 'firmware'))
    w('export const MODELS = %s;' % js_literal(dev['models']))
    w('')
    w('export const Command = Object.freeze({')
    for m in S['messages']:
        w('  %s: 0x%02x,' % (const(m['name']), m['command']))
    w('});')
    w('export const Status = Object.freeze({')
    w('  MALFORMED: 0,')
    for k, v in S['evaluation_status']['values'].items():
        w('  %s: %s,' % (const(v.split(' ')[0]), k))
    w('});')
    w('export const ControllerMode = Object.freeze({')
    for k, v in enum_values(spec, 'controller_mode').items():
        w('  %s: %d,' % ({'3d_midi': 'MIDI_3D'}.get(v, const(v)), k))
    w('});')
    w('export const ENUMS = %s;' % js_literal({n: {str(k): v for k, v in enum_values(spec, n).items()} for n in spec['enums']}))
    w('export const CHARSETS = %s;' % js_literal({n: {'ranges': c['ranges'], 'pad': c['pad'], 'firmware_validated': c.get('firmware_validated', True)}
                                                  for n, c in spec['charsets'].items()}))
    w('export const MESSAGES = {')
    for row in message_table(spec):
        w('  0x%02x: %s,' % (row['command'], js_literal({k: v for k, v in row.items() if k != 'doc'})))
    w('};')
    w('export const FLOWS = %s;' % js_literal({k: v for k, v in spec['flows'].items() if k != 'doc'}))
    w(JS_RUNTIME)

    image_names = list(spec['images'])
    for iname, img in spec['images'].items():
        for g in img.get('groups', []):
            cls = record_class(g['name'])
            w('/** %s record (%d bytes). */' % (g['label'], g['stride']))
            w('export class %s extends Record {' % cls)
            for i, f in enumerate(g['fields']):
                jn = camel(f['name'])
                w('  get %s() { return this._get(%s.FIELDS[%d]); }' % (jn, cls, i))
                w('  set %s(v) { this._set(%s.FIELDS[%d], v); }' % (jn, cls, i))
            if g.get('items'):
                w("  get key() { return %s.ITEMS[this.index].key; }" % cls)
                w("  get kind() { return %s.ITEMS[this.index].kind; }" % cls)
                w("  get allowedModes() { return %s.KINDS[this.kind].modes; }" % cls)
            w('}')
            w('%s.SIZE = %d;' % (cls, g['stride']))
            w('%s.FIELDS = %s;' % (cls, js_literal([field_meta(spec, f, g) for f in g['fields']])))
            w('%s.GROUPS = [];' % cls)
            if g.get('items'):
                w('%s.ITEMS = %s;' % (cls, js_literal(g['items'])))
                w('%s.KINDS = %s;' % (cls, js_literal(g.get('kinds', {}))))
            w('')
        cls = image_class(iname)
        groups = img.get('groups', [])
        w('/** %s image (%d bytes). */' % (iname.capitalize(), img['size']))
        w('export class %s extends Image {' % cls)
        for i, f in enumerate(img['fields']):
            jn = camel(f['name'])
            w('  get %s() { return this._get(%s.FIELDS[%d]); }' % (jn, cls, i))
            w('  set %s(v) { this._set(%s.FIELDS[%d], v); }' % (jn, cls, i))
        for g in groups:
            w("  get %s() { return this._group(%s, %s); }" % (camel(g['name']), js_literal(g['name']), record_class(g['name'])))
            if g.get('items'):
                w('  %sByKey(key) { const r = this.%s.find((x) => x.key === key); if (!r) throw new Error(key); return r; }'
                  % (camel(singular(g['name'])), camel(g['name'])))
        w('}')
        w('%s.SIZE = %d;' % (cls, img['size']))
        w('%s.FACTORY = hexToBytes(%s);' % (cls, js_literal(img['factory_default_hex'])))
        w('%s.FIELDS = %s;' % (cls, js_literal([field_meta(spec, f) for f in img['fields']])))
        w('%s.GROUPS = %s;' % (cls, js_literal([{'name': g['name'], 'jsName': camel(g['name']), 'label': g['label'], 'offset': g['offset'],
                                                 'stride': g['stride'], 'count': g['count'], 'record': record_class(g['name']),
                                                 'itemLabel': g.get('item_label', g['label'] + ' {n}'), 'doc': g.get('doc', '')}
                                                for g in groups])))
        w('')
    w('export const IMAGE_CLASSES = { %s };' % ', '.join('%s: %s' % (n, image_class(n)) for n in image_names))
    w('export const RECORD_CLASSES = { %s };' % ', '.join('%s' % record_class(g['name'])
                                                          for i in spec['images'].values() for g in i.get('groups', [])))
    w(JS_MESSAGES)
    w('// --------------------------------------------------------------------------- message builders (one per spec message)')
    for row in message_table(spec):
        params = ['deviceId']
        if row['locationOffset'] is not None:
            params.append('location')
        if row['reasonOffset'] is not None:
            params.append('reason')
        if row['image'] is not None:
            params.append('image')
        w('/** %s */' % row['doc'])
        w('export function encode%s(%s) { return encode({ command: Command.%s, %s }); }' % (
            pascal(row['name']), ', '.join(params), const(row['name']), ', '.join(params)))
    return '\n'.join(L) + '\n'


# --------------------------------------------------------------------------- docs

def hexb(v):
    return '0x%02X' % v


def gen_docs(spec):
    S = spec['sysex']
    dev = spec['device']
    L = []
    w = L.append
    w('<!-- %s -->' % banner(spec, '').replace('\n', ' '))
    w('# %s — MIDI / SysEx protocol reference' % dev['name'])
    w('')
    w(spec['doc'])
    w('')
    w('Models: ' + ', '.join('%s (%d keys, lowest note %d)' % (m['name'], m['keys'], m['lowest_note']) for m in dev['models']) + '.')
    w('')
    w('## 1. Device identity')
    w('')
    w(dev['identity']['doc'])
    w('')
    w('Request: `%s`' % ' '.join('%02X' % b for b in dev['identity']['request']))
    w('')
    w('| Offset | Field | Value |')
    w('|---:|---|---|')
    for f in dev['identity']['reply_layout']:
        v = hexb(f['value']) if 'value' in f else ('%d bytes' % f['length'] if 'length' in f else 'variable')
        w('| %d | %s | %s %s |' % (f['offset'], f['name'], v, f.get('doc', '')))
    w('')
    w('Member codes: ' + ', '.join('%d = %s' % (m['member_code'], m['name']) for m in dev['models']) + '.')
    w('')
    w('## 2. SysEx framing')
    w('')
    w(S['doc'])
    w('')
    w('| Offset | Field | Value | Notes |')
    w('|---:|---|---|---|')
    for f in S['header']:
        w('| %d | %s | %s | %s |' % (f['offset'], f['name'], hexb(f['value']) if 'value' in f else '', f.get('doc', '')))
    w('')
    w('Locations: `0` = active edit buffer, `1`–`16` = stored patches. Reply timeout %d ms.' % S['reply_timeout_ms'])
    w('')
    w('## 3. Messages')
    w('')
    w('| Cmd | Name | Dir | Bytes | Layout | Reply |')
    w('|---:|---|---|---:|---|---|')
    for row, m in zip(message_table(spec), S['messages']):
        lay = ['F0 18 42 00 dd %02X 00' % m['command']]
        for f in m['fields']:
            if f['name'] == 'location':
                lay.append('ll')
            elif f['name'] == 'reason':
                lay.append('rr')
            elif 'image' in f:
                lay.append('<%s image %d B>' % (f['image'], spec['images'][f['image']]['size']))
        lay.append('F7')
        w('| %s | `%s` | %s | %d | `%s` | %s |' % (hexb(m['command']), m['name'], m['direction'], m['length'], ' '.join(lay), m.get('reply') or '—'))
    w('')
    for m in S['messages']:
        w('* **%s** — %s' % (m['name'], m['doc']))
    w('')
    w('### Evaluation status (receiver side)')
    w('')
    w(S['evaluation_status']['doc'])
    w('')
    w('| Status | Meaning |')
    w('|---:|---|')
    for k, v in S['evaluation_status']['values'].items():
        w('| %s | %s |' % (k, v))
    w('')
    w('NAK reasons: ' + S['nak_reasons']['doc'])
    w('')
    w('## 4. Images')
    for iname, img in spec['images'].items():
        w('')
        w('### %s image — %d bytes' % (iname, img['size']))
        w('')
        w(img['doc'])
        w('')
        w('| Offset | Field | Encoding | Range | Display | Factory | Notes |')
        w('|---:|---|---|---|---|---|---|')
        fac = bytes.fromhex(img['factory_default_hex'])
        buf = bytearray(fac)

        def row(f, base, prefix=''):
            enc = f['encoding']
            o = base + f['offset']
            rng = ('%d..%d' % (f['min'], f['max'])) if 'min' in f else ('0..1' if enc == 'bit' else ('%d chars' % f['length']))
            disp = f.get('format') or ('text' if enc == 'ascii' else 'number')
            if f.get('display_offset'):
                disp += ' %+d' % f['display_offset']
            if f.get('enum'):
                disp = 'enum `%s`' % f['enum']
            if enc == 'bit':
                encs = 'bit %d' % f['bit']
            elif enc == 'ascii':
                encs = 'ascii[%d] (%s)' % (f['length'], f['charset'])
            else:
                encs = enc
            # factory value
            if enc == 'u7':
                fv = str(buf[o])
            elif enc == 'bit':
                fv = str((buf[o] >> f['bit']) & 1)
            elif enc == 'u14':
                fv = str((buf[o] << 7) | buf[o + 1])
            elif enc == 'u8split':
                fv = str(buf[o] | (buf[o + 1] << 7))
            else:
                fv = '"%s"' % bytes(buf[o:o + f['length']]).decode('latin-1')
            w('| %d | %s%s | %s | %s | %s | %s | %s |' % (o, prefix, f['name'], encs, rng, disp, fv, f.get('doc', '').replace('|', '\\|')))
        for f in img['fields']:
            row(f, 0)
        for g in img.get('groups', []):
            w('| %d | **%s[%d]** | record × %d, stride %d | | | | %s |' % (g['offset'], g['name'], g['count'], g['count'], g['stride'], g.get('doc', '')))
            for f in g['fields']:
                row(f, g['offset'], '%s[n].' % g['name'])
        if img.get('groups'):
            for g in img['groups']:
                w('')
                w('Record *n* of `%s` starts at byte %d + %d·n.' % (g['name'], g['offset'], g['stride']))
                if g.get('items'):
                    w('')
                    w('| n | Key | Kind | Allowed modes | Factory label |')
                    w('|---:|---|---|---|---|')
                    for it in g['items']:
                        o = g['offset'] + it['index'] * g['stride']
                        modes = ', '.join(spec['enums']['controller_mode_labels'][str(mo)] for mo in g['kinds'][it['kind']]['modes'])
                        w('| %d | %s | %s | %s | "%s" |' % (it['index'], it['key'], it['kind'], modes, fac[o:o + 8].decode('latin-1')))
    w('')
    w('## 5. Enumerations')
    for name, vals in spec['enums'].items():
        w('')
        w('**%s**%s' % (name, (' — ' + vals['doc']) if 'doc' in vals else ''))
        w('')
        w('| Value | Meaning |')
        w('|---:|---|')
        for k, v in vals.items():
            if k != 'doc':
                w('| %s | %s |' % (k, v))
    w('')
    w('## 6. Character sets')
    for name, cs in spec['charsets'].items():
        w('')
        w('* **%s**: %s Ranges: %s.' % (name, cs['doc'], ', '.join('%d–%d' % tuple(r) for r in cs['ranges'])))
    w('')
    w('## 7. Real-time output of controllers')
    w('')
    w(spec['realtime']['doc'])
    w('')
    w('Channel rule: `%s`.' % spec['realtime']['channel_rule'])
    w('')
    w('| Mode | Messages | Value range | Notes |')
    w('|---|---|---|---|')
    for k, v in spec['realtime']['modes'].items():
        msgs = '; '.join(' '.join(str(x) for x in m) for m in v['messages'])
        w('| %s | %s | %d..%d | %s |' % (k, msgs, v['value_range'][0], v['value_range'][1], v.get('doc', '')))
    w('')
    w('## 8. Message flows used by the original editor')
    w('')
    w(spec['flows']['doc'])
    w('')
    for k, v in spec['flows'].items():
        if k != 'doc':
            w('* **%s**: %s' % (k, ' → '.join(v)))
    w('')
    w('## 9. Files')
    w('')
    w(spec['files']['doc'])
    w('')
    for k in ('patch', 'bank'):
        f = spec['files'][k]
        w('* `.%s` (%s): %s' % (f['extension'], f['label'], ', '.join(f['sequence'])))
    return '\n'.join(L) + '\n'


# --------------------------------------------------------------------------- main

def outputs(spec):
    js = gen_js(spec)
    with open(os.path.join(ROOT, 'js', 'xboard-client.mjs'), encoding='utf-8') as fh:
        client_js = fh.read()          # hand-written runtime, synced next to the web app
    return {
        os.path.join(ROOT, 'web', 'xboard-client.mjs'): client_js,
        os.path.join(ROOT, 'python', 'xboard', 'protocol.py'): gen_python(spec),
        os.path.join(ROOT, 'js', 'xboard-protocol.mjs'): js,
        os.path.join(ROOT, 'web', 'xboard-protocol.mjs'): js,
        os.path.join(ROOT, 'docs', 'PROTOCOL.md'): gen_docs(spec),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--spec', default=SPEC_PATH)
    ap.add_argument('--check', action='store_true', help='exit 1 if any generated file is out of date')
    args = ap.parse_args(argv)
    spec = load_spec(args.spec)
    stale = []
    for path, text in outputs(spec).items():
        old = open(path, encoding='utf-8').read() if os.path.exists(path) else None
        if old != text:
            stale.append(path)
            if not args.check:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8', newline='\n') as fh:
                    fh.write(text)
    rel = [os.path.relpath(p, ROOT) for p in stale]
    if args.check:
        if rel:
            print('stale:', ', '.join(rel))
            return 1
        print('generated files are up to date')
        return 0
    print('wrote:' if rel else 'nothing to do', ', '.join(rel))
    return 0


if __name__ == '__main__':
    sys.exit(main())
