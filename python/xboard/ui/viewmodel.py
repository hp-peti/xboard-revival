"""Binds layout paths to the EditorModel, independent of any GUI toolkit.

A renderer needs only this interface:

  vm.binding(path)    FieldBinding: kind, range, default, get/set in display units, format/parse, choices
  vm.value(ref)       a field value or view-model state ('@connected', '@ch16_mode', ...)
  vm.test(cond)       evaluate a layout condition
  vm.text(spec)       static or value-dependent text
  vm.run(action)      run a toolkit-neutral command ('store', 'revert', 'move_up', ...)
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import protocol as P
from ..editor import EditorModel
from ..ui_common import charset_regex, mode_choices
from .activity import Activity


def json_key(v) -> str:
    """The text a dynamic-text map uses for a value: 'true', 'null', '10', 'Pre Zone'."""
    if isinstance(v, str):
        return v
    if isinstance(v, bool) or v is None:
        return json.dumps(v)
    if isinstance(v, int):
        return str(int(v))
    return json.dumps(v)


class FieldBinding:
    """One field of one record, in the units the user sees (channel 1..16, octave -4..+4, notes)."""

    def __init__(self, vm: 'ViewModel', path: str):
        self.vm, self.path = vm, path
        self.record_path, self.name = path.rsplit('.', 1)
        self.info: P.FieldInfo = self.record.field(self.name)
        i = self.info
        if i.encoding == 'ascii':
            self.kind = 'text'
        elif i.format in ('bool', 'enum', 'note'):
            self.kind = i.format
        else:
            self.kind = 'number'
        self.offset = i.display_offset if self.kind == 'number' else 0
        self.minimum = (i.min or 0) + self.offset
        self.maximum = (i.max if i.max is not None else 127) + self.offset
        self.bipolar = self.kind == 'number' and self.minimum < 0 < self.maximum
        self.maxlen = i.length or 0
        self.pattern = charset_regex(i.charset) if self.kind == 'text' else ''
        try:
            self.default = self._to_display(getattr(vm.resolve(self.record_path, factory=True), self.name))
        except (KeyError, AttributeError, IndexError):
            self.default = None

    @property
    def record(self) -> P.Record:
        return self.vm.resolve(self.record_path)

    @property
    def label(self) -> str:
        return self.info.label

    @property
    def tooltip(self) -> str:
        return '%s\n%s' % (self.info.label, self.info.doc) if self.info.doc else self.info.label

    def _to_display(self, stored):
        return stored + self.offset if self.kind == 'number' else stored

    def get(self):
        """Value in display units (int for numbers/notes/enums/bools, str for text)."""
        return self._to_display(getattr(self.record, self.name))

    def set(self, display_value) -> None:
        stored = display_value - self.offset if self.kind == 'number' else display_value
        self.vm.write(self.path, stored)

    def format(self, display_value) -> str:
        if self.kind == 'note':
            return P.note_name(display_value)
        if self.kind == 'number':
            return '%+d' % display_value if self.bipolar and display_value else str(display_value)
        if self.kind in ('enum', 'bool'):
            return dict(self.choices()).get(display_value, str(display_value))
        return str(display_value)

    def parse(self, text: str):
        """Typed text -> display value; raises ValueError."""
        t = text.strip()
        if self.kind == 'note':
            return P.parse_note(t)
        if self.kind == 'text':
            return t
        return int(t)

    def choices(self, spec: Optional[dict] = None) -> List[Tuple[int, str]]:
        return self.vm.choices(self, spec)


class SettingBinding:
    """A view-model setting ('@auto_store') presented like a bool field."""
    kind = 'bool'
    minimum, maximum, bipolar, default, offset, maxlen, pattern = 0, 1, False, 0, 0, 0, ''

    def __init__(self, vm: 'ViewModel', path: str, getter: Callable[[], Any], setter: Callable[[Any], None]):
        self.vm, self.path, self._get, self._set = vm, path, getter, setter
        self.label = self.tooltip = path[1:].replace('_', ' ').capitalize()

    def get(self):
        return int(bool(self._get()))

    def set(self, value) -> None:
        self._set(value)

    def format(self, v) -> str:
        return 'On' if v else 'Off'

    def parse(self, text):
        return 1 if text.strip().lower() in ('1', 'on', 'true', 'yes') else 0

    def choices(self, spec=None):
        return [(0, 'Off'), (1, 'On')]


class ViewModel:
    ROOTS = ('patch', 'zones', 'bank')

    def __init__(self, model: EditorModel):
        self.model = model
        self.activity = Activity()
        self.simulated = False
        self._bindings: Dict[str, Any] = {}
        self._factory = {'patch': P.PatchImage.factory(), 'zones': P.ZonesImage.factory(), 'bank': P.BankImage.factory()}
        self.settings: Dict[str, Tuple[Callable[[], Any], Callable[[Any], None]]] = {
            'auto_store': (lambda: model.auto_store, lambda v: setattr(model, 'auto_store', bool(v))),
        }
        self.actions: Dict[str, Callable[[], Any]] = {
            'refresh': model.refresh,
            'store': lambda: model.store(),
            'revert': model.revert,
            'restore_pitch_wheel': model.restore_pitch_wheel,
            'sync_all': self.sync_all,
            'move_up': lambda: self.move_patch(-1),
            'move_down': lambda: self.move_patch(1),
        }
        self.write_hooks: Dict[str, Callable[[Any], None]] = {'bank.name': model.rename_bank}

    # ------------------------------------------------------------------ paths
    def root(self, name: str, factory: bool = False):
        if factory:
            return self._factory[name]
        if name == 'patch':
            return self.model.active_patch
        if name == 'zones':
            return self.model.active_zones
        if name == 'bank':
            return self.model.state.bank
        raise KeyError('unknown root %r (expected one of %s)' % (name, ', '.join(self.ROOTS)))

    def resolve(self, path: str, factory: bool = False):
        parts = path.split('.')
        obj = self.root(parts[0], factory)
        for p in parts[1:]:
            obj = obj[int(p)] if p.isdigit() else getattr(obj, p)
        return obj

    def binding(self, path: str):
        b = self._bindings.get(path)
        if b is None:
            if path.startswith('@'):
                getter, setter = self.settings[path[1:]]
                b = SettingBinding(self, path, getter, setter)
            else:
                b = FieldBinding(self, path)
            self._bindings[path] = b
        return b

    def write(self, path: str, stored) -> None:
        hook = self.write_hooks.get(path)
        record_path, name = path.rsplit('.', 1)
        rec = self.resolve(record_path)
        if getattr(rec, name) == stored:
            return
        if hook is not None:
            hook(stored)
        else:
            setattr(rec, name, stored)

    # ------------------------------------------------------------------ state
    def state(self, name: str):
        m = self.model
        if name == 'connected':
            return m.connected
        if name == 'modified':
            return m.modified
        if name == 'simulated':
            return self.simulated
        if name == 'midi_in':
            return self.activity.recent_midi()
        if name == 'ch16_mode':
            return self.activity.ch16_mode
        if name == 'patch_number':
            return '%02d' % m.current
        if name == 'device_name':
            ident = m.client.identity if m.client else None
            return ident.model['name'] if ident and ident.model else ''
        if name.startswith('activity.controller.'):
            return self.activity.recent_controller(int(name.rsplit('.', 1)[1]))
        if name in self.settings:
            return self.settings[name][0]()
        raise KeyError('unknown view-model state @%s' % name)

    def value(self, ref: str):
        if ref.startswith('@'):
            return self.state(ref[1:])
        record_path, name = ref.rsplit('.', 1)
        return getattr(self.resolve(record_path), name)

    def test(self, cond) -> bool:
        if cond is None:
            return True
        if isinstance(cond, bool):
            return cond
        if 'not' in cond:
            return not self.test(cond['not'])
        if 'all' in cond:
            return all(self.test(c) for c in cond['all'])
        if 'any' in cond:
            return any(self.test(c) for c in cond['any'])
        v = self.value(cond['ref'])
        if 'in' in cond:
            return v in cond['in']
        if 'not_in' in cond:
            return v not in cond['not_in']
        if 'eq' in cond:
            return v == cond['eq']
        return bool(v)

    def text(self, spec) -> str:
        if spec is None:
            return ''
        if isinstance(spec, str):
            return spec
        v = self.value(spec['ref'])
        mapping = spec.get('map')
        if mapping is not None:
            key = json_key(v)
            if key in mapping:
                return mapping[key]
            if spec.get('default') is not None:
                return spec['default']
        return '' if v is None else str(v)

    def choices(self, binding, spec: Optional[dict] = None) -> List[Tuple[int, str]]:
        if spec and 'provider' in spec:
            if spec['provider'] == 'controller_modes':
                return [(int(v), lab) for v, lab in mode_choices(binding.record)]
            raise KeyError('unknown choices provider %r' % spec['provider'])
        if spec and 'enum' in spec:
            fmt = spec.get('format', '{label}')
            return [(v, fmt.format(value=v, label=lab)) for v, lab in sorted(P.ENUMS[spec['enum']].items())]
        info = getattr(binding, 'info', None)
        return (info.choices() if info is not None else None) or [(0, 'Off'), (1, 'On')]

    # ------------------------------------------------------------------ actions
    def run(self, action: str) -> None:
        self.actions[action]()

    def move_patch(self, delta: int) -> None:
        a = self.model.current
        b = a + delta
        if P.FIRST_PATCH <= b <= P.LAST_PATCH:
            self.model.swap_patches(a, b)

    def sync_all(self) -> None:
        m = self.model
        if m.client:
            c = m.client
            p, z, b = m.active_patch.copy(), m.active_zones.copy(), m.state.bank.copy()
            m.submit(lambda: (c.send_patch(0, p), c.send_zones(0, z), c.send_bank_settings(b)))
            m.emit('status', 'Sent the edit buffer, zones and bank settings')
