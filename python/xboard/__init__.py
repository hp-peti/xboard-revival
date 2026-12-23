"""xboard - control E-MU Xboard 25/49/61 controllers from modern macOS (Apple silicon) and Linux.

Layers:
  protocol   generated from spec/xboard.spec.json (images, SysEx messages, files)
  transport  MIDI I/O (python-rtmidi, mido, in-process loopback)
  client     request/response protocol client (ACK/NAK, timeouts)
  simulator  a software Xboard for testing without hardware
  editor     toolkit-neutral editor model used by the GUIs
"""
from .protocol import *  # noqa: F401,F403
from . import protocol
from .client import XboardClient, XboardNak, XboardTimeout, DeviceState  # noqa: F401
from .simulator import SimulatedXboard  # noqa: F401
from .transport import (Transport, TransportError, loopback_pair, list_ports, open_transport,  # noqa: F401
                        guess_xboard_ports)

__version__ = '1.0.0'
