"""Toolkit-neutral editor model shared by the PySide6 and tkinter apps.

Reproduces the behaviour of E-MU Xboard Control:

* the bank (16 stored patches + zones + bank settings) mirrors the device;
* the *active patch* is the device's live edit buffer (location 0) - every edit
  is sent immediately ("remote control");
* *Store* writes the active patch into the current location, *Revert* reloads it;
* selecting another patch recalls it into the edit buffer;
* every refresh writes a timestamped backup bank (like the original "revert" system).

All device traffic happens on one background worker thread; edits are coalesced
so dragging a knob in the UI never floods the MIDI port. Observers are called
from that worker thread - GUIs must marshal them onto their UI thread.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import queue
import threading
import traceback
from typing import Callable, Dict, List, Optional

from . import protocol as P
from .client import DeviceState, XboardClient

Observer = Callable[[str, object], None]


def default_backup_dir() -> str:
    return os.path.join(os.path.expanduser('~'), '.xboard-revival', 'backups')


class EditorModel:
    """State + commands. Events sent to observers (name, payload):

    ``state``      everything changed (connect, refresh, file load)
    ``active``     a field of the active patch/zones changed (payload: FieldInfo or None)
    ``bank``       bank list/name changed
    ``modified``   payload: bool
    ``status``     payload: str (for a status bar)
    ``progress``   payload: (step, total, text)
    ``error``      payload: str
    ``connected``  payload: Identity or None
    ``midi``       payload: bytes - non-SysEx MIDI from the device (keys, knobs)
    """

    def __init__(self, backup_dir: Optional[str] = None, keep_backups: int = 20):
        self.state = DeviceState()
        self.active_patch = self.state.active_patch
        self.active_zones = self.state.active_zones
        self.client: Optional[XboardClient] = None
        self.observers: List[Observer] = []
        self.backup_dir = backup_dir if backup_dir is not None else default_backup_dir()
        self.keep_backups = keep_backups
        self.auto_store = False
        self.live = True
        self._stored_modified = [False] * P.NUM_PATCHES   # patch edited in the bank since last refresh
        self._jobs: 'queue.Queue' = queue.Queue()
        self._pending: Dict[str, Callable[[], None]] = {}
        self._pending_lock = threading.Lock()
        self._worker = threading.Thread(target=self._run, name='xboard-io', daemon=True)
        self._worker.start()
        self._wire(self.active_patch, self.active_zones)

    # ------------------------------------------------------------------ observers
    def subscribe(self, fn: Observer) -> Observer:
        self.observers.append(fn)
        return fn

    def emit(self, event: str, payload=None) -> None:
        for fn in list(self.observers):
            try:
                fn(event, payload)
            except Exception:
                traceback.print_exc()

    # ------------------------------------------------------------------ worker
    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            name, fn = job
            if name is not None:
                with self._pending_lock:
                    fn = self._pending.pop(name, None)
                if fn is None:
                    continue
            try:
                fn()
            except Exception as exc:  # report, keep the worker alive
                self.emit('error', '%s: %s' % (type(exc).__name__, exc))

    def submit(self, fn: Callable[[], None], coalesce: Optional[str] = None) -> None:
        """Run ``fn`` on the I/O thread. Jobs with the same ``coalesce`` key collapse to the latest."""
        if coalesce is None:
            self._jobs.put((None, fn))
            return
        with self._pending_lock:
            fresh = coalesce not in self._pending
            self._pending[coalesce] = fn
        if fresh:
            self._jobs.put((coalesce, None))

    def wait_idle(self, timeout: float = 10.0) -> None:
        """Block until all queued device traffic is done (tests/CLI)."""
        ev = threading.Event()
        self.submit(ev.set)
        ev.wait(timeout)

    def shutdown(self) -> None:
        self._jobs.put(None)

    # ------------------------------------------------------------------ properties
    @property
    def connected(self) -> bool:
        return self.client is not None

    @property
    def current(self) -> int:
        return self.state.bank.current_patch

    @property
    def stored_patch(self) -> P.PatchImage:
        return self.state.patches[self.current - 1]

    @property
    def stored_zones(self) -> P.ZonesImage:
        return self.state.zones[self.current - 1]

    @property
    def modified(self) -> bool:
        return self.active_patch != self.stored_patch or self.active_zones != self.stored_zones

    def patch_names(self) -> List[str]:
        return [p.name for p in self.state.patches]

    # ------------------------------------------------------------------ wiring of the active images
    def _wire(self, patch: P.PatchImage, zones: P.ZonesImage) -> None:
        patch.on_change(lambda img, info: self._active_changed('patch', info))
        zones.on_change(lambda img, info: self._active_changed('zones', info))

    def _active_changed(self, which: str, info) -> None:
        self.emit('active', info)
        self.emit('modified', self.modified)
        if self.live and self.client is not None:
            if which == 'patch':
                snap = self.active_patch.copy()
                self.submit(lambda: self.client.send_patch(P.ACTIVE_LOCATION, snap), coalesce='active-patch')
            else:
                snap = self.active_zones.copy()
                self.submit(lambda: self.client.send_zones(P.ACTIVE_LOCATION, snap), coalesce='active-zones')

    def _set_active(self, patch: P.PatchImage, zones: P.ZonesImage, send: bool = True) -> None:
        """Replace active contents in place (keeps listeners), optionally sending them."""
        live, self.live = self.live, False
        try:
            self.active_patch.load(patch)
            self.active_zones.load(zones)
        finally:
            self.live = live
        if send and self.client is not None:
            p, z = self.active_patch.copy(), self.active_zones.copy()
            self.submit(lambda: self.client.send_patch(P.ACTIVE_LOCATION, p), coalesce='active-patch')
            self.submit(lambda: self.client.send_zones(P.ACTIVE_LOCATION, z), coalesce='active-zones')

    # ------------------------------------------------------------------ connection
    def connect(self, client: XboardClient, refresh: bool = True) -> None:
        """Identify the device and (by default) read everything from it - runs on the worker."""
        def job():
            self.emit('status', 'Identifying device...')
            ident = client.identify()
            self.client = client
            client.add_listener(self._on_midi)
            self.emit('connected', ident)
            self.emit('status', 'Connected to %s (device id %d, firmware %s)' % (
                ident.model['name'] if ident.model else 'unknown Xboard', ident.device_id, ident.firmware_text))
            if refresh:
                self._refresh_job()
        self.submit(job)

    def disconnect(self) -> None:
        def job():
            if self.client:
                self.client.remove_listener(self._on_midi)
                self.client.close()
                try:
                    self.client.transport.close()
                except Exception:
                    pass
            self.client = None
            self.emit('connected', None)
            self.emit('status', 'Disconnected')
        self.submit(job)

    def _on_midi(self, data: bytes) -> None:
        if data and data[0] != 0xF0:
            self.emit('midi', data)

    def refresh(self) -> None:
        self.submit(self._refresh_job)

    def _refresh_job(self) -> None:
        if self.client is None:
            return
        st = self.client.read_all(progress=lambda i, n, what: self.emit('progress', (i, n, 'Reading ' + what)))
        self._load_state(st)
        self.emit('status', 'Read bank "%s" from the device' % st.bank.name)
        self._backup()

    def _load_state(self, st: DeviceState) -> None:
        self.state.bank.load(st.bank)
        for i in range(P.NUM_PATCHES):
            self.state.patches[i].load(st.patches[i])
            self.state.zones[i].load(st.zones[i])
        self._stored_modified = [False] * P.NUM_PATCHES
        self._set_active(st.active_patch, st.active_zones, send=False)
        self.emit('state')
        self.emit('modified', self.modified)

    def _backup(self) -> Optional[str]:
        if not self.backup_dir:
            return None
        try:
            os.makedirs(self.backup_dir, exist_ok=True)
            stamp = _dt.datetime.now().strftime('%Y-%m-%d_%H%M%S')
            safe = ''.join(c for c in self.state.bank.name if c.isalnum() or c in ' -_').strip() or 'bank'
            path = os.path.join(self.backup_dir, '%s %s.%s' % (stamp, safe, P.BANK_FILE_EXTENSION))
            with open(path, 'wb') as fh:
                fh.write(self.state.to_bank_file().to_bytes())
            backups = sorted(f for f in os.listdir(self.backup_dir) if f.endswith('.' + P.BANK_FILE_EXTENSION))
            for old in backups[:-self.keep_backups] if self.keep_backups else []:
                os.remove(os.path.join(self.backup_dir, old))
            return path
        except OSError as exc:
            self.emit('error', 'backup failed: %s' % exc)
            return None

    # ------------------------------------------------------------------ patch commands
    def select_patch(self, number: int) -> None:
        """Recall stored patch ``number`` (1..16) into the edit buffer and make it current."""
        if not P.FIRST_PATCH <= number <= P.LAST_PATCH:
            raise ValueError('patch number must be 1..16')
        if self.modified and self.auto_store:
            self.store()
        self.state.bank.current_patch = number
        self._set_active(self.state.patches[number - 1], self.state.zones[number - 1], send=True)
        if self.client is not None:
            bank = self.state.bank.copy()
            self.submit(lambda: self.client.send_bank_settings(bank), coalesce='bank')
        self.emit('state')
        self.emit('modified', False)
        self.emit('status', 'Patch %d "%s"' % (number, self.active_patch.name))

    def store(self, number: Optional[int] = None) -> None:
        """Write the edit buffer into stored location ``number`` (default: current)."""
        n = number or self.current
        self.state.patches[n - 1].load(self.active_patch)
        self.state.zones[n - 1].load(self.active_zones)
        self._stored_modified[n - 1] = True
        if self.client is not None:
            p, z = self.active_patch.copy(), self.active_zones.copy()
            self.submit(lambda: (self.client.send_patch(n, p), self.client.send_zones(n, z)))
        if n != self.current:
            self.state.bank.current_patch = n
            if self.client is not None:
                bank = self.state.bank.copy()
                self.submit(lambda: self.client.send_bank_settings(bank), coalesce='bank')
        self.emit('bank')
        self.emit('modified', self.modified)
        self.emit('status', 'Stored patch %d' % n)

    def revert(self) -> None:
        """Discard edits: reload the stored version of the current patch."""
        self._set_active(self.stored_patch, self.stored_zones, send=True)
        self.emit('state')
        self.emit('modified', False)

    def rename_bank(self, name: str) -> None:
        self.state.bank.name = name
        if self.client is not None:
            bank = self.state.bank.copy()
            self.submit(lambda: self.client.send_bank_settings(bank), coalesce='bank')
        self.emit('bank')

    def swap_patches(self, a: int, b: int) -> None:
        """Exchange two stored patches (Move Up / Move Down in the bank view)."""
        pa, pb = self.state.patches[a - 1].copy(), self.state.patches[b - 1].copy()
        za, zb = self.state.zones[a - 1].copy(), self.state.zones[b - 1].copy()
        self.state.patches[a - 1].load(pb); self.state.patches[b - 1].load(pa)
        self.state.zones[a - 1].load(zb); self.state.zones[b - 1].load(za)
        if self.client is not None:
            def job():
                self.client.send_patch(a, pb); self.client.send_zones(a, zb)
                self.client.send_patch(b, pa); self.client.send_zones(b, za)
            self.submit(job)
        if self.current in (a, b):
            self.state.bank.current_patch = b if self.current == a else a
            if self.client is not None:
                bank = self.state.bank.copy()
                self.submit(lambda: self.client.send_bank_settings(bank), coalesce='bank')
        self.emit('bank')

    def restore_pitch_wheel(self) -> None:
        """Edit > Restore Pitch Wheel: make the pitch wheel a centred pitch-bend controller again."""
        pw = self.active_patch.controller_by_key('pitch_wheel')
        pw.mode = P.ControllerMode.PITCH_BEND
        pw.cc = 0
        pw.value14 = 8192

    # ------------------------------------------------------------------ files
    def load_file(self, path: str, send_bank: bool = True) -> str:
        """Open .xbp (into the edit buffer), .xbb (whole bank) or .json. Returns the kind loaded."""
        with open(path, 'rb') as fh:
            data = fh.read()
        if path.lower().endswith('.json'):
            return self.load_json(json.loads(data.decode('utf-8')), send_bank=send_bank)
        content = P.read_file(data)
        if isinstance(content, P.BankFile):
            self._load_bank_file(content, send_bank)
            return 'bank'
        zones = content.zones if content.zones is not None else self.active_zones.copy()
        self._set_active(content.patch, zones, send=True)
        self.emit('state')
        self.emit('modified', self.modified)
        self.emit('status', 'Loaded patch "%s" into the edit buffer (Store to keep it)' % content.patch.name)
        return 'patch'

    def _load_bank_file(self, bank_file: P.BankFile, send: bool) -> None:
        st = DeviceState(bank_file.bank, bank_file.patches, bank_file.zones,
                         bank_file.patches[bank_file.bank.current_patch - 1].copy(),
                         bank_file.zones[bank_file.bank.current_patch - 1].copy())
        self._load_state(st)
        if send and self.client is not None:
            self.submit(lambda: self.client.write_bank(bank_file, progress=lambda i, n, w: self.emit('progress', (i, n, 'Writing ' + w))))
        self.emit('status', 'Loaded bank "%s"' % bank_file.bank.name)

    def save_patch_file(self, path: str, include_zones: bool = True) -> None:
        pf = P.PatchFile(self.active_patch.copy(), self.active_zones.copy() if include_zones else None)
        with open(path, 'wb') as fh:
            fh.write(pf.to_bytes())

    def save_bank_file(self, path: str) -> None:
        with open(path, 'wb') as fh:
            fh.write(self.state.to_bank_file().to_bytes())

    def to_json(self, what: str = 'bank') -> dict:
        """The common JSON representation (identical in the Python and JS libraries)."""
        if what == 'patch':
            return {'format': 'xboard-patch', 'spec_version': P.SPEC_VERSION,
                    'patch': self.active_patch.to_dict(), 'zones': self.active_zones.to_dict()}
        return {'format': 'xboard-bank', 'spec_version': P.SPEC_VERSION, 'bank': self.state.bank.to_dict(),
                'patches': [p.to_dict() for p in self.state.patches], 'zones': [z.to_dict() for z in self.state.zones]}

    def load_json(self, doc: dict, send_bank: bool = True) -> str:
        if doc.get('format') == 'xboard-patch':
            self._set_active(P.PatchImage.from_dict(doc['patch']), P.ZonesImage.from_dict(doc.get('zones', {})), send=True)
            self.emit('state')
            self.emit('modified', self.modified)
            return 'patch'
        if doc.get('format') == 'xboard-bank':
            bf = P.BankFile(P.BankImage.from_dict(doc['bank']), [P.PatchImage.from_dict(d) for d in doc['patches']],
                            [P.ZonesImage.from_dict(d) for d in doc['zones']])
            self._load_bank_file(bf, send_bank)
            return 'bank'
        raise P.XboardError('unknown JSON document (format=%r)' % doc.get('format'))

    def save_json(self, path: str, what: str = 'bank') -> None:
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(self.to_json(what), fh, indent=1)


# ---------------------------------------------------------------------------- UI helpers shared by both toolkits

def controller_value_field(ctrl: P.ControllerRecord) -> P.FieldInfo:
    """Which value field the UI should show for a controller in its current mode."""
    return ctrl.field('value14') if P.controller_is_14bit(ctrl.mode) and ctrl.mode != P.ControllerMode.NRPN else ctrl.field('value')


def controller_labels(mode: int):
    """(label of the value field, label of the cc field) - like the original's VAL/CC, VAL/3D, L/M."""
    return {
        P.ControllerMode.CC: ('VAL', 'CC'),
        P.ControllerMode.MIDI_3D: ('VAL', '3D'),
        P.ControllerMode.NRPN: ('L', 'M'),
        P.ControllerMode.PITCH_BEND: ('VAL', 'PW'),
        P.ControllerMode.CHANNEL_PRESSURE: ('VAL', '—'),
    }.get(mode, ('VAL', 'CC'))


# The curve pictures of the original Xboard Control editor, traced from a screenshot of its
# velocity-curve buttons and fitted with Bezier segments (within ~2 px of the 140x117 px bitmaps).
# The frame is the Linear curve, which runs corner to corner. The Owner's Manual draws the same shapes,
# but lets curves 4-8 reach higher. Each segment is a line (2 points) or a cubic Bezier (4 points),
# in (in, out) 0..1. They show the shape only: the firmware's tables are not published.
VELOCITY_CURVE_SEGMENTS = (
    (((0, 0), (1, 1)),),
    (((0, 0), (.168, .086), (.387, .151), (.552, .297)),
     ((.552, .297), (.733, .457), (.878, .748), (1, .962)),),
    (((0, 0), (.021, .229), (.238, .479), (.44, .492)),
     ((.44, .492), (.718, .51), (.898, .579), (1, .907)),),
    (((0, 0), (.394, .171), (.63, .4), (.856, .814)),
     ((.856, .814), (.863, .826), (.874, .834), (.885, .844)),
     ((.885, .844), (.924, .88), (.953, .869), (1, .876)),),
    (((0, 0), (0, .056), (.154, .09), (.174, .09)),
     ((.174, .09), (.37, .094)),
     ((.37, .094), (.654, .1), (.907, .552), (1, .828)),),
    (((0, 0), (0, .059), (.092, .087), (.115, .089)),
     ((.115, .089), (.313, .107)),
     ((.313, .107), (.722, .144), (.892, .3), (1, .763)),),
    (((0, 0), (.008, .039), (.037, .098), (.055, .128)),
     ((.055, .128), (.436, .205), (.877, .24), (.927, .803)),
     ((.927, .803), (.928, .819), (.938, .836), (.943, .855)),
     ((.943, .855), (.953, .892), (.967, .884), (1, .885)),),
    (((0, .902), (1, .902)),),
)


def velocity_curve_points(curve: int, steps: int = 16):
    """Polyline through velocity curve `curve` as the original editor draws it: [(x, y)] in 0..1, left to right.

    `steps` points per Bezier segment. For drawing only, not the firmware tables.
    """
    pts = [VELOCITY_CURVE_SEGMENTS[curve][0][0]]
    for seg in VELOCITY_CURVE_SEGMENTS[curve]:
        if len(seg) == 2:
            pts.append(seg[1])
            continue
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = seg
        for i in range(1, steps + 1):
            t = i / steps
            a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
            pts.append((a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3))
    return [(float(x), float(y)) for x, y in pts]
