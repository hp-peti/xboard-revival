"""Request/response client for the Xboard SysEx protocol.

Implements the editor side of the protocol exactly as E-MU Xboard Control did:
every transfer waits for an ACK, every request waits for the matching transfer
(same command and location), with a reply timeout and optional retries.
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from . import protocol as P
from .transport import Transport


class XboardTimeout(P.XboardError):
    pass


class XboardNak(P.XboardError):
    def __init__(self, reason):
        super().__init__('device answered NAK (%s)' % P.ENUMS['nak_reason'].get(reason, reason))
        self.reason = reason


@dataclass
class DeviceState:
    """Everything stored in an Xboard."""
    bank: P.BankImage = field(default_factory=P.BankImage)
    patches: List[P.PatchImage] = field(default_factory=lambda: [P.PatchImage() for _ in range(P.NUM_PATCHES)])
    zones: List[P.ZonesImage] = field(default_factory=lambda: [P.ZonesImage() for _ in range(P.NUM_PATCHES)])
    active_patch: P.PatchImage = field(default_factory=P.PatchImage)
    active_zones: P.ZonesImage = field(default_factory=P.ZonesImage)

    def to_bank_file(self) -> P.BankFile:
        return P.BankFile(self.bank.copy(), [p.copy() for p in self.patches], [z.copy() for z in self.zones])


class XboardClient:
    """Talk to one Xboard over a :class:`~xboard.transport.Transport`.

    >>> client = XboardClient(open_transport())
    >>> client.identify().model['name']
    'Xboard 61'
    >>> patch = client.request_patch(0)          # the live edit buffer
    >>> patch.controllers[0].cc = 74
    >>> client.send_patch(0, patch)              # takes effect immediately
    """

    def __init__(self, transport: Transport, device_id: int = P.BROADCAST_DEVICE_ID,
                 timeout: float = P.REPLY_TIMEOUT_MS / 1000.0, retries: int = max(1, P.DEFAULT_RETRIES),
                 send_delay: float = 0.0):
        self.transport = transport
        self.device_id = device_id
        self.timeout = timeout
        self.retries = retries
        self.identity: Optional[P.Identity] = None
        self._replies: 'queue.Queue[bytes]' = queue.Queue()
        self._listeners: List[Callable[[bytes], None]] = []
        self._io_lock = threading.RLock()
        transport.send_delay = send_delay
        transport.add_handler(self._on_midi)
        self.log: Optional[Callable[[str, bytes], None]] = None

    # ------------------------------------------------------------------ plumbing
    def add_listener(self, fn: Callable[[bytes], None]) -> Callable[[bytes], None]:
        """``fn(bytes)`` is called for every incoming message (keys, knobs, SysEx...)."""
        self._listeners.append(fn)
        return fn

    def remove_listener(self, fn) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _on_midi(self, data: bytes) -> None:
        if self.log:
            self.log('in', data)
        if data and data[0] == 0xF0:
            self._replies.put(data)
        for fn in list(self._listeners):
            fn(data)

    def _send(self, data: bytes) -> None:
        if self.log:
            self.log('out', data)
        self.transport.send(data)

    def _drain(self) -> None:
        while True:
            try:
                self._replies.get_nowait()
            except queue.Empty:
                return

    def _transact(self, out: bytes, match: Callable[[bytes], Optional[object]], what: str):
        with self._io_lock:
            last_exc: Optional[Exception] = None
            for _attempt in range(self.retries + 1):
                self._drain()
                self._send(out)
                deadline = time.monotonic() + self.timeout
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        last_exc = XboardTimeout('no reply to %s within %.1fs' % (what, self.timeout))
                        break
                    try:
                        data = self._replies.get(timeout=left)
                    except queue.Empty:
                        continue
                    try:
                        result = match(data)
                    except XboardNak as exc:
                        last_exc = exc
                        break
                    if result is not None:
                        return result
            assert last_exc is not None
            raise last_exc

    def _expect(self, command: int, location: Optional[int] = None):
        def match(data: bytes):
            ev = P.evaluate(data, self.device_id)
            if ev.status == P.Status.DEVICE_ID_MISMATCH or ev.status == P.Status.BAD_HEADER or ev.status == P.Status.MALFORMED:
                return None
            if ev.command == P.Command.NAK and ev.status == P.Status.OK:
                raise XboardNak(ev.reason)
            if ev.command != command or (location is not None and ev.location != location):
                return None
            if ev.status != P.Status.OK:
                raise P.ProtocolError(ev.status)
            return P.decode(data, self.device_id)
        return match

    # ------------------------------------------------------------------ identity
    def identify(self) -> P.Identity:
        """Send the universal identity request and remember the device id."""
        def match(data: bytes):
            return P.parse_identity_reply(data)
        ident = self._transact(P.IDENTITY_REQUEST, match, 'identity request')
        self.identity = ident
        self.device_id = ident.device_id
        return ident

    # ------------------------------------------------------------------ requests
    def request_patch(self, location: int) -> P.PatchImage:
        msg = self._transact(P.encode_patch_request(self.device_id, location),
                             self._expect(P.Command.PATCH_TRANSFER, location), 'patch request %d' % location)
        return msg.image

    def request_zones(self, location: int) -> P.ZonesImage:
        msg = self._transact(P.encode_zones_request(self.device_id, location),
                             self._expect(P.Command.ZONES_TRANSFER, location), 'zones request %d' % location)
        return msg.image

    def request_bank_settings(self) -> P.BankImage:
        msg = self._transact(P.encode_bank_settings_request(self.device_id),
                             self._expect(P.Command.BANK_SETTINGS_TRANSFER), 'bank settings request')
        return msg.image

    # ------------------------------------------------------------------ transfers
    def send_patch(self, location: int, image: P.PatchImage) -> None:
        self._transact(P.encode_patch_transfer(self.device_id, location, image), self._expect(P.Command.ACK), 'patch transfer %d' % location)

    def send_zones(self, location: int, image: P.ZonesImage) -> None:
        self._transact(P.encode_zones_transfer(self.device_id, location, image), self._expect(P.Command.ACK), 'zones transfer %d' % location)

    def send_bank_settings(self, image: P.BankImage) -> None:
        self._transact(P.encode_bank_settings_transfer(self.device_id, image), self._expect(P.Command.ACK), 'bank settings transfer')

    # ------------------------------------------------------------------ bulk
    def read_all(self, progress: Optional[Callable[[int, int, str], None]] = None) -> DeviceState:
        """The original editor's *Refresh*: bank settings, patches 1-16 (+zones), active buffer."""
        total = 1 + 2 * P.NUM_PATCHES + 1
        step = 0

        def tick(what):
            nonlocal step
            step += 1
            if progress:
                progress(step, total, what)
        st = DeviceState()
        st.bank = self.request_bank_settings(); tick('bank settings')
        for n in range(P.FIRST_PATCH, P.LAST_PATCH + 1):
            st.patches[n - 1] = self.request_patch(n); tick('patch %d' % n)
            st.zones[n - 1] = self.request_zones(n); tick('zones %d' % n)
        st.active_patch = self.request_patch(P.ACTIVE_LOCATION)
        st.active_zones = self.request_zones(P.ACTIVE_LOCATION); tick('active buffer')
        return st

    def write_bank(self, bank_file: P.BankFile, progress: Optional[Callable[[int, int, str], None]] = None,
                   load_current: bool = True) -> None:
        """Upload a whole bank (settings + 16 patches + zones) and load its current patch."""
        total = 1 + 2 * P.NUM_PATCHES + (2 if load_current else 0)
        step = 0

        def tick(what):
            nonlocal step
            step += 1
            if progress:
                progress(step, total, what)
        for n in range(P.FIRST_PATCH, P.LAST_PATCH + 1):
            self.send_patch(n, bank_file.patches[n - 1]); tick('patch %d' % n)
            self.send_zones(n, bank_file.zones[n - 1]); tick('zones %d' % n)
        self.send_bank_settings(bank_file.bank); tick('bank settings')
        if load_current:
            cur = bank_file.bank.current_patch
            self.send_patch(P.ACTIVE_LOCATION, bank_file.patches[cur - 1]); tick('active patch')
            self.send_zones(P.ACTIVE_LOCATION, bank_file.zones[cur - 1]); tick('active zones')

    def close(self) -> None:
        self.transport.remove_handler(self._on_midi)
