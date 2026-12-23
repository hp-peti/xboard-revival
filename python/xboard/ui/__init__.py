"""Toolkit-neutral UI scaffolding shared by every front end.

The editor's screen is described once, as data, and each toolkit only supplies a renderer:

  layout     the screen as plain JSON-serialisable data: shell, pages, panels, strips, fields, menus
  viewmodel  binds layout paths ("patch.controllers.3.cc", "@modified") to the EditorModel
  activity   live MIDI from the device: which control moved, held notes, 16-channel mode
  piano      piano-keyboard geometry (real key widths and black-key offsets)
  theme      colour tokens

A renderer walks ``layout.expand(XBOARD_LAYOUT)`` and maps node types to its own widgets; all
values, labels, ranges, conditions and actions come from :class:`viewmodel.ViewModel`.
"""
from .layout import XBOARD_LAYOUT, expand  # noqa: F401
from .viewmodel import ViewModel  # noqa: F401
