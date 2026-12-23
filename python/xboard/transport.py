"""MIDI transports for the Xboard client.

A transport moves raw MIDI messages (bytes) in both directions:

* :class:`RtMidiTransport` - python-rtmidi (CoreMIDI on macOS incl. Apple silicon, ALSA on Linux)
* :class:`MidoTransport`   - mido, as a fallback when python-rtmidi is not installed directly
* :func:`loopback_pair`    - two in-process endpoints wired together (tests, simulator, demo mode)

All transports deliver *complete* messages to the handler; SysEx arriving in
fragments is reassembled by :class:`SysexAssembler`.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, List, Optional, Sequence, Tuple

from . import protocol as P

Handler = Callable[[bytes], None]


class TransportError(Exception):
    pass


class SysexAssembler:
    """Reassembles SysEx that some backends deliver in several packets."""

    def __init__(self, emit: Handler):
        self._emit = emit
        self._buf: Optional[bytearray] = None

    def feed(self, data: Sequence[int]) -> None:
        data = bytes(data)
        if not data:
            return
        if self._buf is None:
            if data[0] != 0xF0:
                self._emit(data)          # ordinary channel/system message
                return
            self._buf = bytearray()
        for b in data:
            if b >= 0xF8:                 # real-time bytes may be interleaved
                self._emit(bytes([b]))
                continue
            if b == 0xF0:
                self._buf = bytearray([b])
                continue
            if self._buf is None:
                continue
            if b & 0x80 and b != 0xF7:    # a new status byte aborts the SysEx
                self._buf = None
                self._emit(bytes([b]))
                continue
            self._buf.append(b)
            if b == 0xF7:
                msg, self._buf = bytes(self._buf), None
                self._emit(msg)


class Transport:
    """Base class. Subclasses implement :meth:`_write` and call :meth:`_deliver`."""

    name = 'transport'

    def __init__(self):
        self._handlers: List[Handler] = []
        self._lock = threading.Lock()
        self.send_delay = 0.0
        self._last_send = 0.0

    def add_handler(self, fn: Handler) -> Handler:
        with self._lock:
            self._handlers.append(fn)
        return fn

    def remove_handler(self, fn: Handler) -> None:
        with self._lock:
            if fn in self._handlers:
                self._handlers.remove(fn)

    def _deliver(self, data: bytes) -> None:
        with self._lock:
            handlers = list(self._handlers)
        for fn in handlers:
            try:
                fn(data)
            except Exception:  # a broken listener must not kill the MIDI thread
                import traceback
                traceback.print_exc()

    def send(self, data: bytes) -> None:
        if self.send_delay:
            wait = self._last_send + self.send_delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        self._write(bytes(data))
        self._last_send = time.monotonic()

    def _write(self, data: bytes) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# --------------------------------------------------------------------------- loopback

class LoopbackEndpoint(Transport):
    def __init__(self, name: str, threaded: bool):
        super().__init__()
        self.name = name
        self.peer: Optional['LoopbackEndpoint'] = None
        self._threaded = threaded

    def _write(self, data: bytes) -> None:
        peer = self.peer
        if peer is None:
            raise TransportError('loopback endpoint is not connected')
        if self._threaded:
            threading.Thread(target=peer._deliver, args=(data,), daemon=True).start()
        else:
            peer._deliver(data)


def loopback_pair(threaded: bool = False) -> Tuple[LoopbackEndpoint, LoopbackEndpoint]:
    """Two connected endpoints: what one sends, the other receives."""
    a, b = LoopbackEndpoint('loopback A', threaded), LoopbackEndpoint('loopback B', threaded)
    a.peer, b.peer = b, a
    return a, b


# --------------------------------------------------------------------------- python-rtmidi

def _rtmidi():
    try:
        import rtmidi  # type: ignore
        return rtmidi
    except ImportError as exc:  # pragma: no cover - depends on the system
        raise TransportError('python-rtmidi is not installed (pip install python-rtmidi)') from exc


MIDI_UNAVAILABLE_HINT = ('the MIDI system is not available ({}). On Linux make sure ALSA sequencer support is '
                         'loaded (sudo modprobe snd-seq) and that you are in the "audio" group; on macOS check '
                         'that the Xboard appears in Audio MIDI Setup.')


def _guard(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except TransportError:
        raise
    except Exception as exc:  # rtmidi raises its own SystemError/RtMidiError types
        raise TransportError(MIDI_UNAVAILABLE_HINT.format(exc)) from exc


def _match(names: Sequence[str], wanted) -> int:
    if isinstance(wanted, int):
        if not 0 <= wanted < len(names):
            raise TransportError('port index %d out of range' % wanted)
        return wanted
    for i, n in enumerate(names):
        if n == wanted:
            return i
    low = str(wanted).lower()
    for i, n in enumerate(names):
        if low in n.lower():
            return i
    raise TransportError('no MIDI port matching %r (have: %s)' % (wanted, ', '.join(names) or 'none'))


class RtMidiTransport(Transport):
    """MIDI in/out through python-rtmidi. SysEx is enabled on input."""

    def __init__(self, in_port=None, out_port=None, virtual_name: Optional[str] = None, client_name='Xboard Revival'):
        super().__init__()
        rtmidi = _rtmidi()
        self._in = _guard(rtmidi.MidiIn, name=client_name)
        self._out = _guard(rtmidi.MidiOut, name=client_name)
        self._in.ignore_types(sysex=False, timing=True, active_sense=True)
        self._asm = SysexAssembler(self._deliver)
        if virtual_name:
            self._in.open_virtual_port(virtual_name)
            self._out.open_virtual_port(virtual_name)
            self.name = 'virtual: %s' % virtual_name
        else:
            ins, outs = self._in.get_ports(), self._out.get_ports()
            i = _match(ins, in_port)
            o = _match(outs, out_port if out_port is not None else in_port)
            self._in.open_port(i)
            self._out.open_port(o)
            self.name = '%s / %s' % (ins[i], outs[o])
        self._in.set_callback(lambda ev, _data=None: self._asm.feed(ev[0]))

    @staticmethod
    def list_ports() -> Tuple[List[str], List[str]]:
        rtmidi = _rtmidi()
        mi, mo = _guard(rtmidi.MidiIn), _guard(rtmidi.MidiOut)
        try:
            return mi.get_ports(), mo.get_ports()
        finally:
            mi.delete()
            mo.delete()

    def _write(self, data: bytes) -> None:
        self._out.send_message(list(data))

    def close(self) -> None:
        for p in (self._in, self._out):
            try:
                p.close_port()
            except Exception:
                pass


# --------------------------------------------------------------------------- mido fallback

class MidoTransport(Transport):
    def __init__(self, in_port=None, out_port=None, virtual_name: Optional[str] = None):
        super().__init__()
        try:
            import mido  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise TransportError('mido is not installed') from exc
        self._mido = mido
        self._asm = SysexAssembler(self._deliver)
        cb = lambda msg: self._asm.feed(msg.bytes())  # noqa: E731
        if virtual_name:
            self._in = mido.open_input(virtual_name, virtual=True, callback=cb)
            self._out = mido.open_output(virtual_name, virtual=True)
            self.name = 'virtual: %s' % virtual_name
        else:
            ins, outs = mido.get_input_names(), mido.get_output_names()
            i = ins[_match(ins, in_port)]
            o = outs[_match(outs, out_port if out_port is not None else in_port)]
            self._in = mido.open_input(i, callback=cb)
            self._out = mido.open_output(o)
            self.name = '%s / %s' % (i, o)

    @staticmethod
    def list_ports():
        try:
            import mido  # type: ignore
        except ImportError as exc:
            raise TransportError('neither python-rtmidi nor mido is installed') from exc
        return _guard(lambda: (mido.get_input_names(), mido.get_output_names()))

    def _write(self, data: bytes) -> None:
        self._out.send(self._mido.Message.from_bytes(list(data)))

    def close(self) -> None:
        self._in.close()
        self._out.close()


# --------------------------------------------------------------------------- helpers

def list_ports() -> Tuple[List[str], List[str]]:
    """(input names, output names) using whichever backend is available."""
    try:
        return RtMidiTransport.list_ports()
    except TransportError as first:
        try:
            return MidoTransport.list_ports()
        except TransportError:
            raise first


def guess_xboard_ports(ins: Sequence[str], outs: Sequence[str]) -> Tuple[Optional[str], Optional[str]]:
    """Pick the port pair whose name looks like an Xboard (None if nothing matches)."""
    def pick(names):
        for hint in P.PORT_NAME_HINTS:
            for n in names:
                if hint.lower() in n.lower():
                    return n
        return None
    return pick(ins), pick(outs)


def open_transport(in_port=None, out_port=None, virtual_name=None, backend: str = 'auto') -> Transport:
    """Open MIDI ports by index, exact name or substring; ``None`` = auto-detect the Xboard."""
    if in_port is None and out_port is None and virtual_name is None:
        ins, outs = list_ports()
        in_port, out_port = guess_xboard_ports(ins, outs)
        if in_port is None or out_port is None:
            raise TransportError('no Xboard MIDI port found; pick one explicitly (have inputs: %s)' % (', '.join(ins) or 'none'))
    if backend in ('auto', 'rtmidi'):
        try:
            return RtMidiTransport(in_port, out_port, virtual_name)
        except TransportError:
            if backend == 'rtmidi':
                raise
    return MidoTransport(in_port, out_port, virtual_name)
