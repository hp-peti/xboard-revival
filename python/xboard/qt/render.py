"""Qt renderer for the toolkit-neutral layout (:mod:`xboard.ui.layout`).

Maps each node type to a widget and keeps a flat list of *elements* (widget + how to update it).
``refresh()`` re-reads every value, label and condition from the view model; ``refresh_live()``
updates only the fast-changing parts (activity LEDs, held keys).

Front-end specific widgets are ``custom`` nodes: the window passes a factory per name that returns
``(widget, update or None, live)``.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QRegularExpression, Qt, QTimer
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QAbstractSpinBox, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..ui.theme import color
from ..ui.viewmodel import ViewModel
from .widgets import Button, Combo, KnobField, Led, hline, vline

CustomFactory = Callable[[dict], Tuple[QWidget, Optional[Callable[[], None]], bool]]


class Element:
    __slots__ = ('node', 'widget', 'update', 'live', 'visible', 'enabled', 'highlight', 'shown_highlight')

    def __init__(self, node: dict, widget: QWidget, update=None, live=False, in_stack=False):
        self.node, self.widget, self.update, self.live = node, widget, update, live
        self.visible = None if in_stack else node.get('visible')
        self.enabled = node.get('enabled')
        self.highlight = node.get('highlight')
        self.shown_highlight = None


class Renderer:
    def __init__(self, vm: ViewModel, actions: Dict[str, Callable[[], object]],
                 customs: Dict[str, CustomFactory], status: Callable[[str], None]):
        self.vm, self.actions, self.customs, self.status = vm, actions, customs, status
        self.elements: List[Element] = []
        self.index: Dict[str, List[QWidget]] = {}
        self.updating = False
        self._pending = False

    # ------------------------------------------------------------------ lookup
    def find(self, key: str) -> List[QWidget]:
        """Widgets built for a node id, a field path, a ref ('@modified'), 'action:<name>' or 'custom:<name>'."""
        return self.index.get(key, [])

    def _remember(self, key: Optional[str], w: QWidget) -> None:
        if key:
            self.index.setdefault(key, []).append(w)

    # ------------------------------------------------------------------ build
    def build(self, node: dict, in_stack: bool = False) -> QWidget:
        t = node['type']
        maker = getattr(self, '_build_' + t, None)
        if maker is None:
            w, update, live = self._placeholder('unknown node type %r' % t), None, False
        else:
            w, update, live = maker(node)
        if node.get('tooltip') and isinstance(node['tooltip'], str):
            w.setToolTip(node['tooltip'])
        if node.get('width'):
            w.setFixedWidth(int(node['width']))
        if update or live or node.get('visible') or node.get('enabled') or node.get('highlight'):
            self.elements.append(Element(node, w, update, live, in_stack))
        self._remember(node.get('id'), w)
        return w

    def _placeholder(self, why: str) -> QLabel:
        lab = QLabel('[%s]' % why)
        lab.setObjectName('small')
        return lab

    def _fill(self, lay, children: List[dict], separators: bool = False) -> None:
        first = True
        for c in children:
            t = c['type']
            if t == 'stretch':
                lay.addStretch(int(c.get('factor', 1)))
                continue
            if t == 'separator':
                lay.addWidget(vline() if isinstance(lay, QHBoxLayout) else hline())
                continue
            if separators and not first:
                lay.addWidget(vline() if isinstance(lay, QHBoxLayout) else hline())
            first = False
            lay.addWidget(self.build(c), int(c.get('stretch', 0)))

    # containers -------------------------------------------------------------
    def _box(self, node, horizontal: bool):
        w = QWidget()
        w.setObjectName(node.get('style', ''))
        lay = QHBoxLayout(w) if horizontal else QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        default_spacing = 8 if node.get('separators') else (8 if horizontal else 6)
        lay.setSpacing(int(node.get('spacing', default_spacing)))
        self._fill(lay, node.get('children', []), bool(node.get('separators')))
        return w, None, False

    def _build_row(self, node):
        return self._box(node, True)

    def _build_column(self, node):
        return self._box(node, False)

    def _build_page(self, node):
        w, _, _ = self._box(dict(node, spacing=node.get('spacing', 12)), False)
        w.setObjectName('page')
        return w, None, False

    def _build_grid(self, node):
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(int(node.get('spacing', 6)))
        g.setVerticalSpacing(int(node.get('spacing', 6)))
        cols = int(node.get('columns', 2))
        k = 0
        for c in node.get('children', []):
            if c['type'] == 'stretch':
                continue
            cw = self.build(c)
            fixed = cw.sizePolicy().horizontalPolicy() == QSizePolicy.Fixed
            if fixed:
                g.addWidget(cw, k // cols, k % cols, Qt.AlignHCenter)
            else:
                g.addWidget(cw, k // cols, k % cols)
            k += 1
        for col in range(cols):
            g.setColumnStretch(col, 1)
        return w, None, False

    def _build_panel(self, node):
        f = QFrame()
        f.setObjectName('panel')
        v = QVBoxLayout(f)
        v.setContentsMargins(12, 9, 12, 12)
        v.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        accent = node.get('accent')
        if accent:
            dot = QFrame()
            dot.setFixedSize(10, 10)
            dot.setStyleSheet('background: %s; border-radius: 5px;' % color(accent))
            head.addWidget(dot)
        title = QLabel(self.vm.text(node.get('title', '')))
        title.setObjectName('panelTitle')
        if accent:
            title.setStyleSheet('color: %s;' % color(accent))
        head.addWidget(title)
        head.addStretch(1)
        for t in node.get('tools', []):
            head.addWidget(self.build(t))
        v.addLayout(head)
        self._fill(v, node.get('children', []), bool(node.get('separators')))
        return f, None, False

    def _build_stack(self, node):
        st = QStackedWidget()
        kids = node.get('children', [])
        for c in kids:
            st.addWidget(self.build(c, in_stack=True))

        def update():
            for i, c in enumerate(kids):
                if self.vm.test(c.get('visible')):
                    st.setCurrentIndex(i)
                    return
            st.setCurrentIndex(len(kids) - 1)
        st.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        return st, update, False

    # leaves -------------------------------------------------------------------
    def _build_text(self, node):
        spec = node.get('text', '')
        lab = QLabel(self.vm.text(spec) if isinstance(spec, str) else '')
        lab.setObjectName(node.get('style', 'caption'))
        if node.get('wrap'):
            lab.setWordWrap(True)
        update = (lambda: lab.setText(self.vm.text(spec))) if isinstance(spec, dict) else None
        return lab, update, False

    def _build_readout(self, node):
        lab = QLabel()
        lab.setObjectName(node.get('style', 'lcd'))
        lab.setAlignment(Qt.AlignCenter)
        self._remember(node['ref'], lab)
        return lab, lambda: lab.setText(self.vm.text({'ref': node['ref']})), False

    def _build_led(self, node):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        led = Led(node.get('color', 'accent'))
        h.addWidget(led)
        spec = node.get('text')
        lab = None
        if spec:
            lab = QLabel(spec if isinstance(spec, str) else '')
            lab.setObjectName('ledText')
            h.addWidget(lab)
        self._remember(node['ref'], led)

        def update():
            led.set_state(self.vm.value(node['ref']))
            if lab is not None and isinstance(spec, dict):
                lab.setText(self.vm.text(spec))
        return w, update, True

    def _build_button(self, node):
        spec = node.get('text', '')
        b = Button(spec if isinstance(spec, str) else '')
        b.setObjectName(node.get('style', ''))
        b.clicked.connect(lambda: self.run(node['action']))
        self._remember('action:' + node['action'], b)
        update = (lambda: b.setText(self.vm.text(spec))) if isinstance(spec, dict) else None
        return b, update, False

    def _build_custom(self, node):
        factory = self.customs.get(node['widget'])
        if factory is None:
            return self._placeholder('%s is not available in this front end' % node['widget']), None, False
        w, update, live = factory(node)
        self._remember('custom:' + node['widget'], w)
        return w, update, live

    # fields -------------------------------------------------------------------
    def _build_field(self, node):
        b = self.vm.binding(node['path'])
        kind = node.get('widget', 'auto')
        if kind == 'auto':
            kind = {'text': 'lcd', 'bool': 'toggle', 'enum': 'combo'}.get(b.kind, 'knob')
        maker = getattr(self, '_field_' + kind, None)
        if maker is None:
            return self._placeholder('field widget %r' % kind), None, False
        outer, inner, update = maker(node, b)
        if not isinstance(node.get('tooltip'), str):
            inner.setToolTip('%s\n(%s)' % (b.tooltip, node['path']))
        self._remember(node['path'], inner)
        return outer, update, False

    def write(self, binding, value) -> None:
        if self.updating:
            return
        try:
            binding.set(value)
        except (ValueError, TypeError, KeyError) as exc:
            self.status(str(exc))
        self.request_refresh()

    def _captioned(self, node, widget: QWidget, where: str = 'above') -> QWidget:
        cap = node.get('caption')
        if not cap:
            return widget
        w = QWidget()
        lay = QHBoxLayout(w) if where == 'left' else QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4 if where == 'left' else 2)
        lab = QLabel(self.vm.text(cap) if isinstance(cap, str) else '')
        lab.setObjectName('caption')
        lay.addWidget(lab)
        lay.addWidget(widget)
        return w

    def _field_knob(self, node, b):
        kf = KnobField(b.minimum, b.maximum, b.default, b.bipolar, node.get('size', 'm'), b.format, b.parse)
        kf.valueChanged.connect(lambda v: self.write(b, v))
        cap = node.get('caption', b.label)

        def update():
            kf.setValue(b.get())
            kf.set_caption(self.vm.text(cap))
        return kf, kf, update

    def _field_spin(self, node, b):
        sb = QSpinBox()
        sb.setRange(b.minimum, b.maximum)
        sb.setButtonSymbols(QAbstractSpinBox.NoButtons)
        sb.setAlignment(Qt.AlignCenter)
        sb.setKeyboardTracking(False)
        sb.setFixedWidth(34)
        sb.valueChanged.connect(lambda v: self.write(b, v))

        def update():
            sb.blockSignals(True)
            sb.setValue(b.get())
            sb.blockSignals(False)
        return self._captioned(node, sb, 'left'), sb, update

    def _field_toggle(self, node, b):
        btn = Button(self.vm.text(node.get('caption') or b.label))
        btn.setObjectName('toggle')
        btn.setCheckable(True)
        btn.toggled.connect(lambda on: self.write(b, 1 if on else 0))

        def update():
            btn.blockSignals(True)
            btn.setChecked(bool(b.get()))
            btn.blockSignals(False)
        return btn, btn, update

    def _field_check(self, node, b):
        cb = QCheckBox(self.vm.text(node.get('caption') or ''))
        cb.toggled.connect(lambda on: self.write(b, 1 if on else 0))

        def update():
            cb.blockSignals(True)
            cb.setChecked(bool(b.get()))
            cb.blockSignals(False)
        return cb, cb, update

    def _field_combo(self, node, b):
        cb = Combo()
        spec = node.get('choices')
        cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        cb.setMinimumContentsLength(int(node.get('min_chars', 5)))
        cb.view().setMinimumWidth(200)
        state = {'choices': None}
        cb.currentIndexChanged.connect(lambda i: self.write(b, cb.itemData(i)) if i >= 0 and cb.itemData(i) is not None else None)

        def update():
            choices = b.choices(spec)
            cb.blockSignals(True)
            try:
                if choices != state['choices']:
                    cb.clear()
                    for v, lab in choices:
                        cb.addItem(lab, v)
                    state['choices'] = choices
                v = b.get()
                i = cb.findData(v)
                if i < 0:                  # show whatever the device holds, even if unusual
                    cb.addItem(str(v), v)
                    state['choices'] = None
                    i = cb.findData(v)
                cb.setCurrentIndex(i)
            finally:
                cb.blockSignals(False)
            if len(choices) <= 1:
                cb.setEnabled(False)
        return self._captioned(node, cb), cb, update

    def _field_segmented(self, node, b):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        group = QButtonGroup(w)
        group.setExclusive(True)
        choices = b.choices(node.get('choices'))
        for k, (v, lab) in enumerate(choices):
            btn = Button(lab.upper())
            btn.setObjectName('segment')
            btn.setCheckable(True)
            if k == 0:
                btn.setProperty('segment_pos', 'first')
            elif k == len(choices) - 1:
                btn.setProperty('segment_pos', 'last')
            group.addButton(btn, int(v))
            h.addWidget(btn)
        group.idClicked.connect(lambda v: self.write(b, v))

        def update():
            btn = group.button(int(b.get()))
            if btn is not None:
                btn.setChecked(True)
        return self._captioned(node, w), w, update

    def _field_lcd(self, node, b):
        e = QLineEdit()
        e.setObjectName('lcd')
        if b.maxlen:
            e.setMaxLength(b.maxlen)
        if b.pattern:
            e.setValidator(QRegularExpressionValidator(QRegularExpression(b.pattern)))
        e.editingFinished.connect(lambda: self.write(b, e.text()))

        def update():
            v = str(b.get()).rstrip()
            if e.text().rstrip() != v and not e.hasFocus():
                e.setText(v)
        return self._captioned(node, e), e, update

    _field_text = _field_lcd

    # ------------------------------------------------------------------ actions
    def run(self, action: str) -> None:
        fn = self.actions.get(action)
        if fn is None:
            self.status('"%s" is not available' % action)
            return
        try:
            fn()
        except Exception as exc:  # keep the UI alive, report
            self.status('%s: %s' % (type(exc).__name__, exc))
        self.request_refresh()

    # ------------------------------------------------------------------ refresh
    def request_refresh(self) -> None:
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self.refresh)

    def refresh(self) -> None:
        self._pending = False
        self._refresh(self.elements)

    def refresh_live(self) -> None:
        self._refresh([e for e in self.elements if e.live])

    def _refresh(self, elements) -> None:
        self.updating = True
        try:
            for el in elements:
                w = el.widget
                if el.visible is not None:
                    show = self.vm.test(el.visible)
                    if show != (not w.isHidden()):
                        w.setVisible(show)
                if el.enabled is not None:
                    w.setEnabled(self.vm.test(el.enabled))
                if el.highlight is not None:
                    hl = self.vm.test(el.highlight)
                    if hl != el.shown_highlight:
                        el.shown_highlight = hl
                        w.setProperty('highlight', hl)
                        w.style().unpolish(w)
                        w.style().polish(w)
                if el.update is not None:
                    el.update()
        finally:
            self.updating = False
