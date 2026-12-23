"""A simulated Xboard: the device side of the SysEx protocol.

Use it to develop and test without hardware:

* in-process:  ``a, b = loopback_pair(); SimulatedXboard().attach(b); XboardClient(a)``
* as a virtual MIDI port that other programs (the GUIs, the web app, a DAW) can open:
  ``python -m xboard simulate --virtual "Xboard 61 (Simulated)"``

Behaviour follows the protocol recovered from E-MU Xboard Control. Where the real
firmware's behaviour is unknown (NAK reason codes, what happens on a bank-settings
write) the simulator takes the most plausible choice and says so in comments.
"""
from __future__ import annotations

import threading
from typing import Callable, List, Optional

from . import protocol as P
from .transport import Transport


class SimulatedXboard:
    def __init__(self, model: str = 'xboard61', device_id: int = 0, firmware: bytes = b'1.01'):
        self.model = P.model_by_id(model)
        self.device_id = device_id
        self.firmware = bytes(firmware[:4]).ljust(4, b' ')
        self.bank = P.BankImage()
        self.patches = [P.PatchImage() for _ in range(P.NUM_PATCHES)]
        self.zones = [P.ZonesImage() for _ in range(P.NUM_PATCHES)]
        for i, p in enumerate(self.patches):
            p.name = ('Patch %02d' % (i + 1)).ljust(16)
        self.active_patch = self.patches[0].copy()
        self.active_zones = self.zones[0].copy()
        self.transport: Optional[Transport] = None
        self.received: List[bytes] = []
        self.sent: List[bytes] = []
        self.on_change: Optional[Callable[[str], None]] = None
        self.drop_replies = False     # for timeout tests
        # Front-panel 16-channel mode: knob n sends CC patch.ch16_mode_cc on channel n (spec realtime.channel_rule).
        # It is switched on the hardware, not stored in the patch image.
        self.ch16_mode = False
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ wiring
    def attach(self, transport: Transport) -> 'SimulatedXboard':
        self.transport = transport
        transport.add_handler(self.handle)
        return self

    def _reply(self, data: bytes) -> None:
        self.sent.append(data)
        if self.transport is not None and not self.drop_replies:
            self.transport.send(data)

    def _changed(self, what: str) -> None:
        if self.on_change:
            self.on_change(what)

    # ------------------------------------------------------------------ protocol
    def identity_reply(self) -> bytes:
        return bytes([0xF0, 0x7E, self.device_id, 0x06, 0x02, P.MANUFACTURER_ID, 0x02, 0x40,
                      self.model['member_code'], 0x00]) + self.firmware + b'\xF7'

    def handle(self, data: bytes) -> None:
        with self._lock:
            self.received.append(bytes(data))
            if len(data) >= 6 and data[:2] == b'\xF0\x7E' and data[3:5] == b'\x06\x01':
                if data[2] in (0x7F, self.device_id):
                    self._reply(self.identity_reply())
                return
            if not P.is_xboard_sysex(data):
                return
            # Assumption: like most E-MU gear the device also answers the broadcast id 0x7F.
            # (The original editor's message check would reject it; the editor never relies on it
            # because it always uses the id from the identity reply.)
            expected = P.BROADCAST_DEVICE_ID if data[4] == P.BROADCAST_DEVICE_ID else self.device_id
            ev = P.evaluate(data, expected)
            if ev.status in (P.Status.BAD_HEADER, P.Status.DEVICE_ID_MISMATCH, P.Status.MALFORMED):
                return
            if ev.status != P.Status.OK:
                # Assumption: the firmware reports its evaluation status as the NAK reason
                # when it fits the 1..5 range the editor accepts, otherwise 3 ("unspecified").
                reason = ev.status if 1 <= ev.status <= 5 and ev.status != 3 else 3
                self._reply(P.encode_nak(self.device_id, reason))
                return
            msg = P.decode(data, expected)
            C = P.Command
            if msg.command == C.PATCH_REQUEST:
                img = self.active_patch if msg.location == 0 else self.patches[msg.location - 1]
                self._reply(P.encode_patch_transfer(self.device_id, msg.location, img))
            elif msg.command == C.ZONES_REQUEST:
                img = self.active_zones if msg.location == 0 else self.zones[msg.location - 1]
                self._reply(P.encode_zones_transfer(self.device_id, msg.location, img))
            elif msg.command == C.BANK_SETTINGS_REQUEST:
                self._reply(P.encode_bank_settings_transfer(self.device_id, self.bank))
            elif msg.command == C.PATCH_TRANSFER:
                if msg.location == 0:
                    self.active_patch = msg.image
                else:
                    self.patches[msg.location - 1] = msg.image
                self._reply(P.encode_ack(self.device_id))
                self._changed('patch %d' % msg.location)
            elif msg.command == C.ZONES_TRANSFER:
                if msg.location == 0:
                    self.active_zones = msg.image
                else:
                    self.zones[msg.location - 1] = msg.image
                self._reply(P.encode_ack(self.device_id))
                self._changed('zones %d' % msg.location)
            elif msg.command == C.BANK_SETTINGS_TRANSFER:
                old = self.bank.current_patch
                self.bank = msg.image
                # Assumption: selecting a different current patch recalls it into the edit buffer.
                if self.bank.current_patch != old:
                    self.active_patch = self.patches[self.bank.current_patch - 1].copy()
                    self.active_zones = self.zones[self.bank.current_patch - 1].copy()
                self._reply(P.encode_ack(self.device_id))
                self._changed('bank')
            # ACK/NAK from the editor need no answer

    # ------------------------------------------------------------------ front panel
    def move_controller(self, index: int, value: int) -> List[bytes]:
        """Simulate turning a knob/wheel: sends the MIDI the controller would send."""
        if self.ch16_mode and P.ControllerRecord.ITEMS[index]['kind'] == 'knob':
            msgs = [bytes([0xB0 | (index & 0x0F), self.active_patch.ch16_mode_cc, value & 0x7F])]
        else:
            msgs = P.controller_messages(self.active_patch, index, value)
        for m in msgs:
            self._reply(m)
        return msgs

    def note_on(self, note: int, velocity: int = 100) -> None:
        self._reply(bytes([0x90 | self.active_patch.basic_channel, note & 0x7F, velocity & 0x7F]))

    def note_off(self, note: int) -> None:
        self._reply(bytes([0x80 | self.active_patch.basic_channel, note & 0x7F, 0]))

    def play_note(self, note: int, velocity: int = 100) -> None:
        self.note_on(note, velocity)
        self.note_off(note)


def run_virtual(name: str = 'Xboard 61 (Simulated)', model: str = 'xboard61', verbose: bool = True) -> None:
    """Expose a simulated Xboard as a virtual MIDI port until Ctrl-C."""
    import time
    from .transport import open_transport
    t = open_transport(virtual_name=name)
    sim = SimulatedXboard(model=model).attach(t)
    if verbose:
        sim.on_change = lambda what: print('device updated:', what)
        print('Simulated %s on virtual port %r - Ctrl-C to stop' % (sim.model['name'], name))
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        t.close()
