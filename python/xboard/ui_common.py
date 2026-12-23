"""Toolkit-neutral pieces shared by the PySide6 and tkinter apps.

Widgets are derived from the generated field metadata (FieldInfo), so both GUIs
stay in sync with spec/xboard.spec.json automatically.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from . import protocol as P
from .client import XboardClient
from .simulator import SimulatedXboard
from .transport import TransportError, guess_xboard_ports, list_ports, loopback_pair, open_transport

APP_TITLE = 'Xboard Revival - E-MU Xboard Control'

KEYBOARD_FIELDS = ['basic_channel', 'per_control_channels', 'ch16_mode_cc', 'octave', 'semitone',
                   'note_latch', 'note_latch_low', 'note_latch_high', 'save_values_in_patch', 'send_values_on_recall']
PROGRAM_FIELDS = ['enable', 'bank_msb', 'bank_lsb', 'program']
ZONE_FIELDS = [f.name for f in P.ZoneRecord.FIELDS]
ZONE_GLOBAL_FIELDS = ['zones_enable', 'octave_transpose_mode']
ZONE_COLORS = ['#e8a33d', '#4fa3e0', '#7bc96f', '#d46ab0']
KNOB_ROWS = [list(range(0, 8)), list(range(8, 16))]
WHEEL_KEYS = ['pitch_wheel', 'mod_wheel', 'foot_pedal']


# --------------------------------------------------------------------------- widget specs

@dataclass
class WidgetSpec:
    kind: str                      # 'spin' | 'combo' | 'check' | 'text' | 'note'
    minimum: int = 0
    maximum: int = 127
    choices: Optional[List[Tuple[int, str]]] = None
    maxlen: int = 0
    pattern: str = ''


def charset_regex(name: str) -> str:
    parts = []
    for a, b in P.CHARSETS[name]['ranges']:
        parts.append(re.escape(chr(a)) if a == b else '%s-%s' % (re.escape(chr(a)), re.escape(chr(b))))
    return '[%s]*' % ''.join(parts)


def widget_spec(info: P.FieldInfo) -> WidgetSpec:
    if info.encoding == 'ascii':
        return WidgetSpec('text', maxlen=info.length, pattern=charset_regex(info.charset))
    if info.format == 'bool':
        return WidgetSpec('check')
    if info.format == 'enum':
        return WidgetSpec('combo', choices=info.choices())
    if info.format == 'note':
        return WidgetSpec('note', info.min, info.max)
    return WidgetSpec('spin', info.display_min, info.display_max)


def note_choices(lo: int = 0, hi: int = 127) -> List[str]:
    return ['%s (%d)' % (P.note_name(n), n) for n in range(lo, hi + 1)]


def mode_choices(ctrl: P.ControllerRecord) -> List[Tuple[int, str]]:
    labels = P.ENUMS['controller_mode_labels']
    modes = list(ctrl.allowed_modes)
    if ctrl.mode not in modes:          # show whatever the device holds, even if unusual
        modes.append(ctrl.mode)
    return [(m, labels[m]) for m in modes]


# --------------------------------------------------------------------------- devices

@dataclass
class DeviceChoice:
    label: str
    kind: str                      # 'port' | 'sim'
    in_port: Optional[str] = None
    out_port: Optional[str] = None
    model: str = 'xboard61'


def device_choices() -> Tuple[List[DeviceChoice], Optional[str]]:
    """Available devices: real MIDI port pairs (Xboard first) plus simulated Xboards.

    Returns (choices, error message if the MIDI system could not be queried)."""
    out: List[DeviceChoice] = []
    err = None
    try:
        ins, outs = list_ports()
        gi, go = guess_xboard_ports(ins, outs)
        if gi and go:
            out.append(DeviceChoice('%s' % gi, 'port', gi, go))
        for name in ins:
            if name == gi:
                continue
            match = next((o for o in outs if o == name), None) or next((o for o in outs if o.split(':')[0] == name.split(':')[0]), None)
            if match:
                out.append(DeviceChoice(name, 'port', name, match))
    except TransportError as exc:
        err = str(exc)
    for m in P.MODELS:
        out.append(DeviceChoice('Simulated %s (no hardware)' % m['name'], 'sim', model=m['id']))
    return out, err


def open_device(choice: DeviceChoice, timeout: float = 1.0) -> Tuple[XboardClient, Optional[SimulatedXboard]]:
    if choice.kind == 'sim':
        host, dev = loopback_pair(threaded=True)
        sim = SimulatedXboard(model=choice.model).attach(dev)
        return XboardClient(host, timeout=timeout), sim
    return XboardClient(open_transport(choice.in_port, choice.out_port), timeout=timeout), None


# --------------------------------------------------------------------------- MIDI monitor

def describe_midi(data: bytes) -> str:
    if not data:
        return ''
    s = data[0]
    if s == 0xF0:
        ev = P.evaluate(data)
        if ev.status in (P.Status.OK, P.Status.IMAGE_FAILED_VALIDATION) and ev.command in P.MESSAGES:
            name = P.MESSAGES[ev.command]['name']
            loc = '' if ev.location is None else ' loc %d' % ev.location
            return 'SysEx Xboard %s%s dev %d (%d bytes)' % (name, loc, ev.device_id, len(data))
        if data[1:2] == b'\x7E':
            return 'SysEx universal non-real-time (%d bytes)' % len(data)
        if data[1:2] == b'\x7F':
            return 'SysEx universal real-time (%d bytes)' % len(data)
        return 'SysEx (%d bytes)' % len(data)
    if s >= 0xF8:
        return {0xF8: 'Clock', 0xFA: 'Start', 0xFB: 'Continue', 0xFC: 'Stop', 0xFE: 'Active sensing', 0xFF: 'Reset'}.get(s, 'Realtime %02X' % s)
    hi, ch = s & 0xF0, (s & 0x0F) + 1
    d = list(data[1:]) + [0, 0]
    if hi == 0x90 and d[1]:
        return 'Ch%-2d Note On  %-4s vel %d' % (ch, P.note_name(d[0]), d[1])
    if hi in (0x80, 0x90):
        return 'Ch%-2d Note Off %-4s' % (ch, P.note_name(d[0]))
    if hi == 0xA0:
        return 'Ch%-2d Poly AT  %-4s %d' % (ch, P.note_name(d[0]), d[1])
    if hi == 0xB0:
        names = {0: 'Bank MSB', 1: 'Mod Wheel', 6: 'Data MSB', 7: 'Volume', 32: 'Bank LSB', 38: 'Data LSB', 64: 'Sustain',
                 98: 'NRPN LSB', 99: 'NRPN MSB', 100: 'RPN LSB', 101: 'RPN MSB', 120: 'All Sound Off', 123: 'All Notes Off'}
        return 'Ch%-2d CC %-3d %-10s = %d' % (ch, d[0], names.get(d[0], ''), d[1])
    if hi == 0xC0:
        return 'Ch%-2d Program %d' % (ch, d[0])
    if hi == 0xD0:
        return 'Ch%-2d Aftertouch %d' % (ch, d[0])
    if hi == 0xE0:
        return 'Ch%-2d Pitch Bend %+d' % (ch, ((d[1] << 7) | d[0]) - 8192)
    return ' '.join('%02X' % b for b in data)
