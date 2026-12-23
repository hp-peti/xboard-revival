"""Zone map with a piano keyboard, drawn on a tkinter Canvas with the Qt front end's proportions and shading.

The key geometry is shared (``ui.piano.Keyboard``). Tk's canvas has no gradients, transparency or clipping, so:
gradients are stacks of thin bands (1 px under the key cover, where the shadow falls, and at the rounded front
edge), translucent colours are mixed with the background beforehand, and the rounded fronts are the last bands
inset like a rasterised arc. Held notes recolour only their own key's bands.
"""
from __future__ import annotations

import math
import tkinter as tk
import tkinter.font as tkfont
from typing import Dict, List, Optional, Sequence, Tuple

from . import protocol as P
from .ui.piano import BLACK_LENGTH, Keyboard
from .ui.theme import THEME

RGB = Tuple[float, float, float]
Stops = Sequence[Tuple[float, RGB]]

KEYBED = '#0b0c0e'
BLACK_EDGE = '#050506'
LABEL_ON, LABEL_OFF = '#6b6e74', '#2a2b2e'
# Keys outside the connected model: the theme's greys suit a dark window; on a light one they are washed out.
OFF_ON_LIGHT = {'white': '#cbcdd0', 'black': '#7c7f84', 'label': '#8e9196'}
SHADOW_PX, SHADOW = 7, 140 / 255        # shadow under the key cover: black, fading out over 7 px
MID_BAND = 4                            # px per band where nothing changes fast


def rgb(color: str) -> RGB:
    c = color.lstrip('#')
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def hexc(c: RGB) -> str:
    return '#%02x%02x%02x' % tuple(max(0, min(255, round(v))) for v in c)


def mix(a: RGB, b: RGB, t: float) -> RGB:
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def darker(c: RGB, factor: int) -> RGB:
    """Like QColor.darker: ``factor`` 150 means 1/1.5 as bright."""
    return tuple(v * 100 / factor for v in c)


def lighter(c: RGB, factor: int) -> RGB:
    return tuple(min(255.0, v * factor / 100) for v in c)


def at(stops: Stops, t: float) -> RGB:
    """Colour of a linear gradient at ``t`` (0..1)."""
    if t <= stops[0][0]:
        return stops[0][1]
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            return mix(c0, c1, (t - t0) / (t1 - t0) if t1 > t0 else 1.0)
    return stops[-1][1]


def bands(height: float, radius: float) -> List[Tuple[float, float, float]]:
    """(top, bottom, inset) of the bands that make up one key, from its back edge to its rounded front."""
    r = max(0, math.ceil(radius))
    edges = [float(y) for y in range(0, min(SHADOW_PX + 1, int(height)))]
    y = edges[-1]
    while y + MID_BAND < height - r:
        y += MID_BAND
        edges.append(y)
    edges += [height - k for k in range(r, 0, -1) if height - k > edges[-1]]
    edges.append(height)
    out = []
    for top, bottom in zip(edges, edges[1:]):
        d = height - (top + bottom) / 2                 # distance of the band's middle from the front edge
        inset = radius - math.sqrt(max(0.0, radius ** 2 - (radius - d) ** 2)) if d < radius else 0.0
        out.append((top, bottom, inset))
    return out


def fit(font: tkfont.Font, text: str, width: float) -> str:
    """``text`` shortened with an ellipsis to fit ``width`` px (Tk cannot clip canvas text)."""
    if font.measure(text) <= width:
        return text
    while text and font.measure(text.rstrip() + '…') > width:
        text = text[:-1]
    return text.rstrip() + '…' if text else ''


def snap(points: Sequence[Tuple[float, float]], tolerance: float = 0.4) -> List[int]:
    """A polyline ready for a Tk canvas: as few segments as stay within ``tolerance`` px of ``points``
    (Ramer-Douglas-Peucker), then on whole coordinates. Tk draws canvas lines on integer coordinates; a dense
    polyline would have every joint rounded on its own and look shaky."""
    def rdp(lo: int, hi: int, keep: List[int]) -> None:
        (ax, ay), (bx, by) = points[lo], points[hi]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy) or 1.0
        worst, at_ = 0.0, -1
        for i in range(lo + 1, hi):
            px, py = points[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / norm
            if d > worst:
                worst, at_ = d, i
        if worst > tolerance:
            rdp(lo, at_, keep)
            keep.append(at_)
            rdp(at_, hi, keep)
    if len(points) < 2:
        return [round(v) for p in points for v in p]
    keep = [0]
    rdp(0, len(points) - 1, keep)
    keep.append(len(points) - 1)
    out: List[int] = []
    for i in keep:
        x, y = round(points[i][0]), round(points[i][1])
        if out[-2:] != [x, y]:
            out += [x, y]
    return out


def rounded_rect(cv: tk.Canvas, x0, y0, x1, y1, r, **kw) -> int:
    """Rounded rectangle on whole coordinates: Tk rounds every point of a smoothed outline on its own, and an edge
    on a half coordinate comes out ragged."""
    x0, y0, x1, y1 = round(x0), round(y0), round(x1), round(y1)
    r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
           x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


class ZoneMapCanvas:
    """The full MIDI note range with the four zone ranges drawn above the keys (the Qt ZoneMap, in Tk)."""
    LANE, GAP, KEY_HEIGHT = 17, 4, 70

    def __init__(self, canvas: tk.Canvas, colors: Sequence[str], accent: str):
        self.cv, self.colors, self.accent = canvas, list(colors), accent
        self.kb = Keyboard(0, 127)
        self.board: Optional[Tuple[int, int]] = None
        self.held: Dict[int, int] = {}
        self._keys: Dict[int, Tuple[List[int], Optional[int]]] = {}   # note -> (band items, label item)
        self._geometry: Dict[int, Tuple[float, List[Tuple[float, float, float]], bool]] = {}
        self.font = tkfont.nametofont('TkDefaultFont', root=canvas).copy()
        self.font.configure(size=-11)
        self.light = False

    @classmethod
    def height(cls) -> int:
        return cls.KEY_HEIGHT + 4 * (cls.LANE + cls.GAP) + 10

    # ------------------------------------------------------------------ colours
    def _rgb(self, color: str) -> RGB:
        return tuple(v / 257 for v in self.cv.winfo_rgb(color))

    def _stops(self, black: bool, on_board: bool, held: bool) -> Stops:
        t, accent = THEME, self._rgb(self.accent)
        white_off = rgb(OFF_ON_LIGHT['white'] if self.light else t['key_white_off'])
        black_off = rgb(OFF_ON_LIGHT['black'] if self.light else t['key_black_off'])
        if not black:
            if held:
                return ((0, darker(accent, 115)), (1, accent))
            if on_board:
                return ((0, rgb(t['key_white_shade'])), (0.12, rgb(t['key_white'])), (1, rgb(t['key_white'])))
            return ((0, darker(white_off, 115)), (1, white_off))
        if held:
            return ((0, darker(accent, 160)), (1, darker(accent, 120)))
        if on_board:
            return ((0, rgb(t['key_black'])), (0.85, rgb(t['key_black_top'])), (1, rgb(t['key_black'])))
        return ((0, black_off), (1, lighter(black_off, 115)))

    def _band_colors(self, note: int) -> List[str]:
        height, layout, black = self._geometry[note]
        lo, hi = self.board if self.board else (0, 127)
        stops = self._stops(black, lo <= note <= hi, note in self.held)
        out = []
        for top, bottom, _ in layout:
            mid = (top + bottom) / 2
            c = at(stops, mid / height)
            if mid < SHADOW_PX:
                c = mix(c, (0, 0, 0), SHADOW * (1 - mid / SHADOW_PX))
            out.append(hexc(c))
        return out

    def _label_color(self, note: int) -> str:
        lo, hi = self.board if self.board else (0, 127)
        if lo <= note <= hi and note not in self.held:
            return LABEL_ON
        return OFF_ON_LIGHT['label'] if self.light and note not in self.held else LABEL_OFF

    # ------------------------------------------------------------------ drawing
    def draw(self, zones: P.ZonesImage, board: Optional[Tuple[int, int]], held: Dict[int, int]) -> None:
        cv = self.cv
        cv.delete('all')
        self.board, self.held = board, dict(held)
        self._keys.clear()
        self._geometry.clear()
        w = max(cv.winfo_width(), 300)
        h = max(cv.winfo_height(), self.height())
        left, top, width = 1.0, h - self.KEY_HEIGHT - 1.0, w - 2.0
        u = width / self.kb.width
        bg = self._rgb(cv.cget('background'))
        light = self.light = sum(bg) / 3 > 128
        if board:                                   # the physical keyboard's range, behind the lanes
            x0, x1 = self.kb.span(*board)
            rounded_rect(cv, left + x0 * u, 0, left + x1 * u, top - 3, 4,
                         fill=hexc(mix(bg, self._rgb(self.accent), 22 / 255)), outline='')
        for i, z in enumerate(zones.zones):
            y = 3 + i * (self.LANE + self.GAP)
            x0, x1 = self.kb.span(z.low_note, z.high_note)
            col = rgb(self.colors[i % len(self.colors)])
            active = bool(z.enable and zones.zones_enable)
            x1 = max(x0 * u + 2, x1 * u)
            if active:
                rounded_rect(cv, left + x0 * u, y, left + x1, y + self.LANE, 4, fill=hexc(col), outline='')
            else:
                rounded_rect(cv, left + x0 * u, y, left + x1, y + self.LANE, 4, fill=hexc(mix(bg, col, 55 / 255)),
                             outline=hexc(col), dash=(3, 2))
            label = 'ZONE %d   ch %d   %s – %s   %+d   vel %d–%d%s' % (
                i + 1, z.channel + 1, P.note_name(z.low_note), P.note_name(z.high_note), z.transpose - 128,
                z.low_velocity, z.high_velocity, '' if active else '   (off)')
            cv.create_text(left + x0 * u + 6, y + self.LANE / 2, text=fit(self.font, label, x1 - x0 * u - 10),
                           anchor='w', font=self.font,
                           fill='#141414' if active else hexc(darker(col, 165) if light else col))
        self._draw_keys(left, top, width, u)

    def _draw_keys(self, left: float, top: float, width: float, u: float) -> None:
        cv = self.cv
        rad = min(3.0, u * 0.18)
        rounded_rect(cv, left - 1, top - 1, left + width + 1, top + self.KEY_HEIGHT + 1, rad + 1, fill=KEYBED,
                     outline='')
        font = ('TkDefaultFont', -max(7, min(10, int(u * 0.55))))
        for k in self.kb.keys:
            if not k.black:         # whole coordinates, so that every gap between white keys is exactly 1
                x0, x1, height, r = round(left + k.x * u), round(left + (k.x + 1) * u) - 1, self.KEY_HEIGHT, rad
            else:
                x0, x1 = round(left + k.x * u), round(left + (k.x + k.width) * u)
                height, r = round(self.KEY_HEIGHT * BLACK_LENGTH), rad * 0.7
            layout = bands(height, r)
            self._geometry[k.note] = (height, layout, k.black)
            items = []
            for (y0, y1, inset), color in zip(layout, self._band_colors(k.note)):
                items.append(cv.create_rectangle(x0 + inset, top + y0, x1 - inset, top + y1, fill=color, outline=''))
            label = None
            if k.black:                            # a fine dark edge down the sides and round the front
                y1 = top + height
                cv.create_line(x0, top, x0, y1 - r, x0, y1, x0 + r, y1, x1 - r, y1, x1, y1, x1, y1 - r, x1, top,
                               smooth=True, fill=BLACK_EDGE)
            elif k.note % 12 == 0 and u >= 11:
                label = cv.create_text((x0 + x1) / 2, top + height - 9, text=P.note_name(k.note), font=font,
                                       fill=self._label_color(k.note))
            self._keys[k.note] = (items, label)

    def set_held(self, held: Dict[int, int]) -> None:
        """Recolour only the keys whose state changed."""
        changed = set(held) ^ set(self.held)
        self.held = dict(held)
        for note in changed:
            if note not in self._keys:
                continue
            items, label = self._keys[note]
            for item, color in zip(items, self._band_colors(note)):
                self.cv.itemconfigure(item, fill=color)
            if label is not None:
                self.cv.itemconfigure(label, fill=self._label_color(note))
