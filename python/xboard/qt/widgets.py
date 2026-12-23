"""Painted widgets for the Qt front end: LEDs, rotary knobs, velocity curves, piano keyboards."""
from __future__ import annotations

import math
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF,
                           QRadialGradient)
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFrame, QLabel, QLineEdit, QPushButton, QSizePolicy,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from .. import protocol as P
from ..ui.piano import BLACK_LENGTH, Keyboard
from ..ui.theme import color


def qc(token: str, alpha: Optional[int] = None) -> QColor:
    c = QColor(color(token))
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def vline() -> QFrame:
    f = QFrame()
    f.setObjectName('vsep')
    f.setFixedWidth(1)
    f.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
    return f


def hline() -> QFrame:
    f = QFrame()
    f.setObjectName('hsep')
    f.setFixedHeight(1)
    f.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return f


class Button(QPushButton):
    """A push button with a soft bevel. The style sheet draws the face and a one-colour outline; the bevel is a
    gradient line just inside the outline, so light and shade fade around the corners instead of switching
    colour at them: light along the top when raised, a soft shadow under the top edge when pressed in.
    Use it for every push button."""

    RADIUS = 4.5            # the style sheet's 6 px corner radius, minus the inset

    def _radii(self) -> Tuple[float, float]:
        """Left and right corner radii: segments are square except at the ends of their row."""
        if self.objectName() != 'segment':
            return self.RADIUS, self.RADIUS
        pos = self.property('segment_pos')
        return (self.RADIUS if pos == 'first' else 0.0), (self.RADIUS if pos == 'last' else 0.0)

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        if self.isDown() or self.isChecked():
            g.setColorAt(0, QColor(0, 0, 0, 75))
            g.setColorAt(0.4, QColor(0, 0, 0, 0))
            g.setColorAt(1, QColor(255, 255, 255, 14))
        else:
            g.setColorAt(0, QColor(255, 255, 255, 60))
            g.setColorAt(0.5, QColor(255, 255, 255, 0))
            g.setColorAt(1, QColor(0, 0, 0, 45))
        p.setPen(QPen(QBrush(g), 1.0))
        p.setBrush(Qt.NoBrush)
        left, right = self._radii()
        if left == right:
            p.drawRoundedRect(r, left, left)
        else:
            path = QPainterPath()
            path.moveTo(r.left() + left, r.top())
            path.lineTo(r.right() - right, r.top())
            path.arcTo(QRectF(r.right() - 2 * right, r.top(), 2 * right, 2 * right), 90, -90)
            path.lineTo(r.right(), r.bottom() - right)
            path.arcTo(QRectF(r.right() - 2 * right, r.bottom() - 2 * right, 2 * right, 2 * right), 0, -90)
            path.lineTo(r.left() + left, r.bottom())
            path.arcTo(QRectF(r.left(), r.bottom() - 2 * left, 2 * left, 2 * left), 270, -90)
            path.lineTo(r.left(), r.top() + left)
            path.arcTo(QRectF(r.left(), r.top(), 2 * left, 2 * left), 180, -90)
            p.drawPath(path)
        p.end()


class Combo(QComboBox):
    """Flat, slightly recessed drop-down. The style sheet draws a flat face and a one-colour outline; the inset is
    a gradient line inside it (shadow under the top edge, faint light along the bottom). Fusion's square arrow box
    pokes out of the rounded frame, so the style sheet hides it and a chevron is drawn instead."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(QStyledItemDelegate(self))     # without it the list's ::item style rules are ignored

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0, QColor(0, 0, 0, 90))
        g.setColorAt(0.45, QColor(0, 0, 0, 0))
        g.setColorAt(1, QColor(255, 255, 255, 22))
        p.setPen(QPen(QBrush(g), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, 4.5, 4.5)
        x, y = self.width() - 14.0, self.height() / 2
        p.setPen(QPen(qc('text') if self.isEnabled() else qc('faint'), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(QPolygonF([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)]))
        p.end()


# --------------------------------------------------------------------------- LED

class Led(QWidget):
    """Round indicator. State True = lit, False = off, None = unknown (hollow)."""

    def __init__(self, token: str = 'accent', size: int = 10, parent=None):
        super().__init__(parent)
        self.color = qc(token)
        self.state: Optional[bool] = False
        self.setFixedSize(size + 6, size + 6)

    def set_state(self, state: Optional[bool]) -> None:
        if state is not None:
            state = bool(state)
        if state != self.state:
            self.state = state
            self.update()

    def paintEvent(self, _):  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        r = (min(self.width(), self.height()) - 6) / 2
        if self.state:
            glow = QRadialGradient(c, r + 3)
            glow.setColorAt(0.5, QColor(self.color.red(), self.color.green(), self.color.blue(), 110))
            glow.setColorAt(1.0, QColor(self.color.red(), self.color.green(), self.color.blue(), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(c, r + 3, r + 3)
            p.setBrush(self.color)
            p.setPen(QPen(self.color.darker(140), 1))
        elif self.state is None:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(qc('dim'), 1, Qt.DotLine))
        else:
            p.setBrush(qc('led_off'))
            p.setPen(QPen(QColor('#24262a'), 1))
        p.drawEllipse(c, r, r)
        p.end()


# --------------------------------------------------------------------------- knob

class Knob(QWidget):
    """Rotary control: drag up/down (Shift = fine), mouse wheel, arrow keys; double-click resets."""
    valueChanged = Signal(int)
    START, SWEEP = 225.0, 270.0           # degrees: 7:30 o'clock, clockwise to 4:30

    def __init__(self, minimum: int = 0, maximum: int = 127, value: int = 0, default: Optional[int] = None,
                 bipolar: bool = False, diameter: int = 40, parent=None):
        super().__init__(parent)
        self._min, self._max = minimum, maximum
        self._value = max(minimum, min(maximum, value))
        self.default = default
        self.bipolar = bipolar
        self.diameter = diameter
        self._drag: Optional[Tuple[QPointF, float]] = None
        self._wheel_px = 0.0
        self.setFixedSize(diameter + 8, diameter + 8)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.SizeVerCursor)

    # value ---------------------------------------------------------------
    def minimum(self) -> int:
        return self._min

    def maximum(self) -> int:
        return self._max

    def value(self) -> int:
        return self._value

    def setRange(self, minimum: int, maximum: int) -> None:  # noqa: N802 - Qt naming
        self._min, self._max = minimum, maximum
        self._value = max(minimum, min(maximum, self._value))
        self.update()

    def setValue(self, v: int) -> None:  # noqa: N802
        """Set from the program; does not emit valueChanged."""
        v = max(self._min, min(self._max, int(v)))
        if v != self._value:
            self._value = v
            self.update()

    def set_by_user(self, v: float) -> None:
        v = max(self._min, min(self._max, int(round(v))))
        if v != self._value:
            self._value = v
            self.update()
            self.valueChanged.emit(v)

    def _span(self) -> int:
        return max(1, self._max - self._min)

    def _step(self, fine: bool) -> int:
        return 1 if fine or self._span() <= 255 else self._span() // 128

    # input ---------------------------------------------------------------
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._drag = (e.position(), float(self._value))
            self.setFocus(Qt.MouseFocusReason)
            e.accept()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is None:
            return
        start, v0 = self._drag
        d = (start.y() - e.position().y()) + (e.position().x() - start.x()) * 0.5
        travel = max(120.0, min(240.0, self._span() * 4.0))     # pixels for the full range
        if e.modifiers() & Qt.ShiftModifier:
            travel *= 8
        self.set_by_user(v0 + d * self._span() / travel)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        if self.default is not None:
            self.set_by_user(self.default)

    def wheelEvent(self, e):  # noqa: N802
        fine = bool(e.modifiers() & Qt.ShiftModifier)
        px = e.pixelDelta().y() or e.pixelDelta().x()
        if px:                                    # trackpad: one step per 8 px of scrolling
            self._wheel_px += px
            steps = int(self._wheel_px / 8)
            self._wheel_px -= steps * 8
        else:
            steps = round((e.angleDelta().y() or e.angleDelta().x()) / 120)
        if steps:
            self.set_by_user(self._value + steps * self._step(fine))
        e.accept()

    def keyPressEvent(self, e):  # noqa: N802
        k, fine = e.key(), bool(e.modifiers() & Qt.ShiftModifier)
        big = max(1, self._span() // 10)
        moves = {Qt.Key_Up: self._step(fine), Qt.Key_Right: self._step(fine), Qt.Key_Down: -self._step(fine),
                 Qt.Key_Left: -self._step(fine), Qt.Key_PageUp: big, Qt.Key_PageDown: -big}
        if k in moves:
            self.set_by_user(self._value + moves[k])
        elif k == Qt.Key_Home:
            self.set_by_user(self._min)
        elif k == Qt.Key_End:
            self.set_by_user(self._max)
        else:
            super().keyPressEvent(e)

    # painting --------------------------------------------------------------
    def _angle(self, v: float) -> float:
        return self.START - self.SWEEP * (v - self._min) / self._span()

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isEnabled()
        d = float(self.diameter)
        c = QPointF(self.width() / 2, self.height() / 2)
        ring = QRectF(c.x() - d / 2 + 2, c.y() - d / 2 + 2, d - 4, d - 4)
        track = QPen(qc('knob_track'), 4)
        track.setCapStyle(Qt.RoundCap)
        p.setPen(track)
        p.drawArc(ring, int(self.START * 16), int(-self.SWEEP * 16))
        a = self._angle(self._value)
        a0 = self._angle(max(self._min, min(self._max, 0))) if self.bipolar else self.START
        if abs(a - a0) > 0.01:
            arc = QPen(qc('accent') if on else qc('faint'), 4)
            arc.setCapStyle(Qt.RoundCap)
            p.setPen(arc)
            p.drawArc(ring, int(a0 * 16), int((a - a0) * 16))
        if self.bipolar:                              # centre tick
            rad = math.radians(a0)
            p.setPen(QPen(qc('dim'), 1.5))
            p.drawLine(QPointF(c.x() + math.cos(rad) * (d / 2 + 1), c.y() - math.sin(rad) * (d / 2 + 1)),
                       QPointF(c.x() + math.cos(rad) * (d / 2 + 4), c.y() - math.sin(rad) * (d / 2 + 4)))
        rb = d / 2 - 7
        body = QLinearGradient(c.x(), c.y() - rb, c.x(), c.y() + rb)
        body.setColorAt(0, qc('knob_body_top'))
        body.setColorAt(1, qc('knob_body_bottom'))
        p.setPen(QPen(QColor('#0b0c0e'), 1))
        p.setBrush(body)
        p.drawEllipse(c, rb, rb)
        if self.hasFocus():
            p.setPen(QPen(qc('accent', 120), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, rb + 1.5, rb + 1.5)
        rad = math.radians(a)
        dx, dy = math.cos(rad), -math.sin(rad)
        pointer = QPen(qc('knob_pointer') if on else qc('faint'), 2.2)
        pointer.setCapStyle(Qt.RoundCap)
        p.setPen(pointer)
        p.drawLine(QPointF(c.x() + dx * rb * 0.3, c.y() + dy * rb * 0.3), QPointF(c.x() + dx * rb * 0.85, c.y() + dy * rb * 0.85))
        p.end()


class KnobField(QWidget):
    """A knob with its numeric entry and caption below it; either one edits the value."""
    valueChanged = Signal(int)
    SIZES: Dict[str, Tuple[int, int]] = {'s': (32, 52), 'm': (38, 56), 'l': (48, 68)}    # knob diameter, width

    def __init__(self, minimum: int, maximum: int, default: Optional[int] = None, bipolar: bool = False,
                 size: str = 'm', fmt: Callable[[int], str] = str, parse: Callable[[str], int] = int,
                 caption: str = '', parent=None):
        super().__init__(parent)
        diameter, width = self.SIZES.get(size, self.SIZES['m'])
        self.fmt, self.parse = fmt, parse
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        self.knob = Knob(minimum, maximum, minimum, default, bipolar, diameter)
        self.edit = QLineEdit()
        self.edit.setObjectName('knobValue')
        self.edit.setAlignment(Qt.AlignCenter)
        self.edit.setFixedWidth(width - 6)
        self.caption = QLabel(caption)
        self.caption.setObjectName('caption')
        self.caption.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.knob, 0, Qt.AlignHCenter)
        lay.addWidget(self.edit, 0, Qt.AlignHCenter)
        lay.addWidget(self.caption, 0, Qt.AlignHCenter)
        self.base_width = width
        self.setFixedWidth(width)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._fit_caption()
        self.knob.valueChanged.connect(self._knob_moved)
        self.edit.editingFinished.connect(self._typed)
        self.edit.installEventFilter(self)
        self.edit.setText(fmt(self.knob.value()))

    def value(self) -> int:
        return self.knob.value()

    def setValue(self, v: int) -> None:  # noqa: N802
        self.knob.setValue(v)
        if not self.edit.hasFocus():
            self.edit.setText(self.fmt(self.knob.value()))

    def set_caption(self, text: str) -> None:
        if self.caption.text() != text:
            self.caption.setText(text)
            self._fit_caption()

    def _fit_caption(self) -> None:
        """Grow (never shrink) to fit the caption, so changing captions don't make the layout jump."""
        self.caption.ensurePolished()
        need = self.caption.sizeHint().width() + 2
        if need > self.width():
            self.setFixedWidth(max(self.base_width, need))

    def commit(self, v: int) -> None:
        """Set the value as if the user had entered it (emits valueChanged)."""
        self.knob.set_by_user(v)

    def setToolTip(self, text: str) -> None:  # noqa: N802
        for w in (self.knob, self.edit, self.caption):
            w.setToolTip(text)

    def _knob_moved(self, v: int) -> None:
        self.edit.setText(self.fmt(v))
        self.valueChanged.emit(v)

    def _typed(self) -> None:
        try:
            v = self.parse(self.edit.text())
        except (ValueError, TypeError):
            self.edit.setText(self.fmt(self.knob.value()))
            return
        self.knob.set_by_user(v)
        self.edit.setText(self.fmt(self.knob.value()))

    def eventFilter(self, obj, e):  # noqa: N802
        if obj is self.edit and e.type() == QEvent.KeyPress and e.key() in (Qt.Key_Up, Qt.Key_Down):
            self.knob.keyPressEvent(e)
            return True
        if obj is self.edit and e.type() == QEvent.Wheel:
            self.knob.wheelEvent(e)
            return True
        return super().eventFilter(obj, e)


# --------------------------------------------------------------------------- velocity curve

class CurveButton(QAbstractButton):
    def __init__(self, curve: int, name: str, points: Iterable[Tuple[float, float]], parent=None):
        super().__init__(parent)
        self.curve, self.name, self.points = curve, name, list(points)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip('%d  %s' % (curve + 1, name))
        self.setMinimumSize(150, 104)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self):  # noqa: N802
        return QSize(170, 110)

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        sel = self.isChecked()
        box = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setPen(QPen(qc('accent') if sel else (qc('control_hover') if self.underMouse() else qc('inset_border')), 1.2))
        p.setBrush(qc('inset'))
        p.drawRoundedRect(box, 7, 7)
        r = QRectF(10, 10, self.width() - 20, self.height() - 34)
        p.setPen(QPen(qc('panel_border'), 1, Qt.DotLine))
        for k in range(1, 4):
            x, y = r.left() + r.width() * k / 4, r.top() + r.height() * k / 4
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        path = QPainterPath()
        for i, (x, y) in enumerate(self.points):
            pt = QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        if sel:
            fill = QPainterPath(path)
            fill.lineTo(r.bottomRight())
            fill.lineTo(r.bottomLeft())
            fill.closeSubpath()
            g = QLinearGradient(0, r.top(), 0, r.bottom())
            g.setColorAt(0, qc('accent', 90))
            g.setColorAt(1, qc('accent', 10))
            p.fillPath(fill, g)
        p.setPen(QPen(qc('accent') if sel else qc('dim'), 2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        f = QFont(self.font())
        f.setPixelSize(11)
        f.setBold(sel)
        p.setFont(f)
        p.setPen(qc('text') if sel else qc('dim'))
        p.drawText(QRectF(8, self.height() - 22, self.width() - 16, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   '%d  %s' % (self.curve + 1, self.name))
        p.end()


# --------------------------------------------------------------------------- piano

class Piano(QWidget):
    """Piano keyboard with real key proportions. Optionally playable with the mouse."""
    notePressed = Signal(int)
    noteReleased = Signal(int)

    def __init__(self, lo: int = 36, hi: int = 96, playable: bool = False, parent=None):
        super().__init__(parent)
        self.kb = Keyboard(lo, hi)
        self.board: Optional[Tuple[int, int]] = None     # keys outside this range are drawn greyed out
        self.held: Dict[int, int] = {}
        self.playable = playable
        self._mouse_note: Optional[int] = None
        self.key_height = 76
        self.setMinimumHeight(self.key_height + 4)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if playable:
            self.setCursor(Qt.PointingHandCursor)

    def set_range(self, lo: int, hi: int) -> None:
        if (lo, hi) != (self.kb.lo, self.kb.hi):
            self.kb = Keyboard(lo, hi)
            self.update()

    def set_board(self, board: Optional[Tuple[int, int]]) -> None:
        if board != self.board:
            self.board = board
            self.update()

    def set_held(self, held: Dict[int, int]) -> None:
        if held != self.held:
            self.held = dict(held)
            self.update()

    def keys_rect(self) -> QRectF:
        return QRectF(1, self.height() - self.key_height - 1, self.width() - 2, self.key_height)

    def sizeHint(self):  # noqa: N802
        return QSize(600, self.key_height + 4)

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.paint_keys(p, self.keys_rect())
        p.end()

    def paint_keys(self, p: QPainter, area: QRectF) -> None:
        u = area.width() / self.kb.width
        lo_b, hi_b = self.board if self.board else (0, 127)
        rad = min(3.0, u * 0.18)
        f = QFont(self.font())
        f.setPixelSize(max(7, min(10, int(u * 0.55))))
        p.setFont(f)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#0b0c0e'))
        p.drawRoundedRect(area.adjusted(-1, -1, 1, 1), rad + 1, rad + 1)
        for k in self.kb.keys:
            on_board = lo_b <= k.note <= hi_b
            held = k.note in self.held
            if not k.black:
                r = QRectF(area.left() + k.x * u + 0.5, area.top(), u - 1, area.height())
                path = QPainterPath()
                path.addRoundedRect(r, rad, rad)
                if held:
                    g = QLinearGradient(0, r.top(), 0, r.bottom())
                    g.setColorAt(0, qc('accent').darker(115))
                    g.setColorAt(1, qc('accent'))
                elif on_board:
                    g = QLinearGradient(0, r.top(), 0, r.bottom())
                    g.setColorAt(0, qc('key_white_shade'))
                    g.setColorAt(0.12, qc('key_white'))
                    g.setColorAt(1, qc('key_white'))
                else:
                    g = QLinearGradient(0, r.top(), 0, r.bottom())
                    g.setColorAt(0, qc('key_white_off').darker(115))
                    g.setColorAt(1, qc('key_white_off'))
                p.fillPath(path, g)
                if k.note % 12 == 0 and u >= 11:
                    p.setPen(QColor('#6b6e74') if on_board and not held else QColor('#2a2b2e'))
                    p.drawText(QRectF(r.left(), r.bottom() - 16, r.width(), 14), Qt.AlignCenter, P.note_name(k.note))
                    p.setPen(Qt.NoPen)
            else:
                r = QRectF(area.left() + k.x * u, area.top(), k.width * u, area.height() * BLACK_LENGTH)
                path = QPainterPath()
                path.addRoundedRect(r, rad * 0.7, rad * 0.7)
                g = QLinearGradient(0, r.top(), 0, r.bottom())
                if held:
                    g.setColorAt(0, qc('accent').darker(160))
                    g.setColorAt(1, qc('accent').darker(120))
                elif on_board:
                    g.setColorAt(0, qc('key_black'))
                    g.setColorAt(0.85, qc('key_black_top'))
                    g.setColorAt(1, qc('key_black'))
                else:
                    g.setColorAt(0, qc('key_black_off'))
                    g.setColorAt(1, qc('key_black_off').lighter(115))
                p.setPen(QPen(QColor('#050506'), 1))
                p.setBrush(g)
                p.drawPath(path)
                p.setPen(Qt.NoPen)
        shade = QLinearGradient(0, area.top(), 0, area.top() + 7)       # shadow under the key cover
        shade.setColorAt(0, QColor(0, 0, 0, 140))
        shade.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(area.left(), area.top(), area.width(), 7), shade)

    def note_at(self, pos: QPointF) -> Optional[int]:
        area = self.keys_rect()
        if not area.contains(pos):
            return None
        return self.kb.note_at((pos.x() - area.left()) / area.width() * self.kb.width,
                               (pos.y() - area.top()) / area.height())

    def mousePressEvent(self, e):  # noqa: N802
        if self.playable and e.button() == Qt.LeftButton:
            self._play(self.note_at(e.position()))

    def mouseMoveEvent(self, e):  # noqa: N802
        if self.playable and self._mouse_note is not None:
            n = self.note_at(e.position())
            if n != self._mouse_note:
                self._play(n)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._play(None)

    def _play(self, n: Optional[int]) -> None:
        if self._mouse_note is not None:
            self.noteReleased.emit(self._mouse_note)
        self._mouse_note = n
        if n is not None:
            self.notePressed.emit(n)


class ZoneMap(Piano):
    """The full MIDI note range with the four zone ranges drawn above the keys."""
    LANE, GAP = 17, 4

    def __init__(self, zones: Callable[[], object], colors: List[str], parent=None):
        super().__init__(0, 127)
        self.zones = zones
        self.colors = colors
        self.key_height = 70
        self.setMinimumHeight(self.key_height + 4 * (self.LANE + self.GAP) + 10)
        self._sig = None

    def sizeHint(self):  # noqa: N802
        return QSize(900, self.minimumHeight())

    def sync(self, board: Optional[Tuple[int, int]], held: Dict[int, int]) -> None:
        z = self.zones()
        sig = (z.to_bytes(), board, tuple(sorted(held.items())))
        if sig != self._sig:
            self._sig = sig
            self.board, self.held = board, dict(held)
            self.update()

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = self.keys_rect()
        u = area.width() / self.kb.width
        zones = self.zones()
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        if self.board:
            x0, x1 = self.kb.span(*self.board)
            p.setPen(Qt.NoPen)
            p.setBrush(qc('accent', 22))
            p.drawRoundedRect(QRectF(area.left() + x0 * u, 0, (x1 - x0) * u, area.top() - 3), 4, 4)
        for i, z in enumerate(zones.zones):
            y = 3 + i * (self.LANE + self.GAP)
            x0, x1 = self.kb.span(z.low_note, z.high_note)
            r = QRectF(area.left() + x0 * u, y, max(2.0, (x1 - x0) * u), self.LANE)
            active = bool(z.enable and zones.zones_enable)
            col = qc(self.colors[i % len(self.colors)])
            fill = QColor(col)
            fill.setAlpha(235 if active else 55)
            p.setPen(Qt.NoPen if active else QPen(col, 1, Qt.DashLine))
            p.setBrush(fill)
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor('#141414') if active else col)
            label = 'ZONE %d   ch %d   %s – %s   %+d   vel %d–%d%s' % (
                i + 1, z.channel + 1, P.note_name(z.low_note), P.note_name(z.high_note), z.transpose - 128,
                z.low_velocity, z.high_velocity, '' if active else '   (off)')
            p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, label)
        self.paint_keys(p, area)
        p.end()
