"""Piano-keyboard geometry, in white-key widths, for any note range.

White keys are all the same width. Black keys sit where they do on a real piano: the octave's
top edge is split into equal parts per group, five parts over C..E and seven over F..B, so C#
and D# lean apart, F# and A# lean away from G#, and G# is centred. Black keys are 0.58 of a
white key wide and 0.63 of its length.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

WHITE_PCS = (0, 2, 4, 5, 7, 9, 11)
BLACK_PCS = (1, 3, 6, 8, 10)
# Centre of each black key, measured in white keys from the left edge of the octave's C.
BLACK_CENTRES = {
    1: 1.5 * 3 / 5,          # C#  0.900
    3: 3.5 * 3 / 5,          # D#  2.100
    6: 3 + 1.5 * 4 / 7,      # F#  3.857
    8: 3 + 3.5 * 4 / 7,      # G#  5.000
    10: 3 + 5.5 * 4 / 7,     # A#  6.143
}
BLACK_WIDTH = 0.58
BLACK_LENGTH = 0.63


def is_black(note: int) -> bool:
    return note % 12 in BLACK_PCS


def white_index(note: int) -> int:
    """Index of a white key counted from MIDI note 0 (C-1)."""
    octave, pc = divmod(note, 12)
    return octave * 7 + WHITE_PCS.index(pc)


@dataclass(frozen=True)
class Key:
    note: int
    x: float        # left edge, in white-key widths from the left edge of the keyboard
    width: float
    black: bool


class Keyboard:
    """Keys for notes ``lo``..``hi``; the range is widened to start and end on white keys."""

    def __init__(self, lo: int = 0, hi: int = 127):
        if is_black(lo):
            lo -= 1
        if is_black(hi):
            hi += 1
        self.lo, self.hi = max(0, lo), min(127, hi)
        self.origin = white_index(self.lo)
        self.width = white_index(self.hi) - self.origin + 1          # number of white keys
        whites, blacks = [], []
        for n in range(self.lo, self.hi + 1):
            octave, pc = divmod(n, 12)
            if pc in BLACK_CENTRES:
                centre = octave * 7 + BLACK_CENTRES[pc] - self.origin
                blacks.append(Key(n, centre - BLACK_WIDTH / 2, BLACK_WIDTH, True))
            else:
                whites.append(Key(n, white_index(n) - self.origin, 1.0, False))
        self.keys: List[Key] = whites + blacks        # draw in this order: blacks on top
        self._by_note = {k.note: k for k in self.keys}

    def key(self, note: int) -> Optional[Key]:
        return self._by_note.get(note)

    def span(self, low: int, high: int) -> Tuple[float, float]:
        """(left, right) edges covering notes low..high, clamped to the drawn range."""
        low, high = max(low, self.lo), min(high, self.hi)
        if low > high:
            return (0.0, 0.0)
        a, b = self._by_note[low], self._by_note[high]
        return (a.x, b.x + b.width)

    def note_at(self, x: float, y: float) -> Optional[int]:
        """Note under a point; ``x`` in white-key widths, ``y`` from 0 (back) to 1 (front edge)."""
        if y < BLACK_LENGTH:
            for k in self.keys:
                if k.black and k.x <= x < k.x + k.width:
                    return k.note
        for k in self.keys:
            if not k.black and k.x <= x < k.x + k.width:
                return k.note
        return None
