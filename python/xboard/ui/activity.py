"""What the device is doing right now, read from the MIDI it sends (keys, knobs, wheels).

16-channel mode: the patch image stores only the CC number that knobs send in that mode
(``patch.ch16_mode_cc``); whether the mode is switched on is not part of the data the protocol
exposes. In 16-channel mode knob n sends that CC on MIDI channel n (spec ``realtime.channel_rule``),
so the mode can be told apart from normal operation as soon as a knob is turned:

* a CC that only the 16-channel mapping explains  -> mode is on
* a knob message that only the patch mapping explains -> mode is off
* anything else (wheels, keys, or a message both mappings explain) leaves the verdict unchanged.
"""
from __future__ import annotations

import math
import time
from typing import Callable, Dict, Optional, Tuple

from .. import protocol as P

KNOB_INDICES = tuple(it['index'] for it in P.ControllerRecord.ITEMS if it['kind'] == 'knob')


def controller_signature(patch: P.PatchImage, index: int) -> Optional[Tuple[int, ...]]:
    """Leading bytes that identify MIDI sent by controller ``index`` in normal (patch) mode."""
    msgs = P.controller_messages(patch, index, 0)
    if not msgs:
        return None
    mode = patch.controllers[index].mode
    if mode == P.ControllerMode.NRPN:
        return tuple(msgs[0][:3])            # CC99 = NRPN MSB
    if mode == P.ControllerMode.MIDI_3D:
        return tuple(msgs[1][:3])            # CC100 = 3D parameter (CC101 = 0x3D is shared by all)
    if mode == P.ControllerMode.CC:
        return tuple(msgs[0][:2])            # status + controller number
    return tuple(msgs[0][:1])                # pitch bend / channel pressure: status only


def controller_map(patch: P.PatchImage) -> Dict[Tuple[int, ...], int]:
    out: Dict[Tuple[int, ...], int] = {}
    for it in P.ControllerRecord.ITEMS:
        sig = controller_signature(patch, it['index'])
        if sig is not None and sig not in out:
            out[sig] = it['index']
    return out


class Activity:
    FLASH_SECONDS = 0.15

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.reset()

    def reset(self) -> None:
        self.notes: Dict[int, int] = {}                 # held note -> velocity
        self.controller_time: Dict[int, float] = {}     # controller index -> time of last message
        self.midi_time = -math.inf
        self.ch16_mode: Optional[bool] = None           # None = no knob traffic seen yet

    # ------------------------------------------------------------------ input
    def feed(self, patch: P.PatchImage, data: bytes) -> Optional[str]:
        """Interpret one incoming (non-SysEx) message. Returns 'note', 'controller' or None."""
        if not data or data[0] >= 0xF0:
            return None
        now = self.clock()
        self.midi_time = now
        status, ch = data[0] & 0xF0, data[0] & 0x0F
        if status in (0x80, 0x90) and len(data) >= 3:
            if status == 0x90 and data[2]:
                self.notes[data[1]] = data[2]
            else:
                self.notes.pop(data[1], None)
            return 'note'
        normal = None
        sigs = controller_map(patch)
        for n in (3, 2, 1):
            if len(data) >= n and tuple(data[:n]) in sigs:
                normal = sigs[tuple(data[:n])]
                break
        sixteen = None
        if status == 0xB0 and len(data) >= 2 and data[1] == patch.ch16_mode_cc and ch < len(KNOB_INDICES):
            sixteen = KNOB_INDICES[ch]
        if sixteen is not None and normal is None:
            self.ch16_mode = True
        elif normal in KNOB_INDICES and sixteen is None:
            self.ch16_mode = False
        index = normal if normal is not None else sixteen
        if index is None:
            return None
        self.controller_time[index] = now
        return 'controller'

    # ------------------------------------------------------------------ queries
    def recent_midi(self) -> bool:
        return self.clock() - self.midi_time < self.FLASH_SECONDS

    def recent_controller(self, index: int) -> bool:
        return self.clock() - self.controller_time.get(index, -math.inf) < self.FLASH_SECONDS
