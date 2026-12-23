"""The editor's screen, described as plain data that any toolkit can render.

Everything here is dicts, lists, strings and numbers, so the layout can be dumped to JSON
(``python -m xboard.ui.layout``) and rendered by the Qt, tkinter or web front end alike. A
renderer calls :func:`expand` first, which unrolls repeats, inlines templates and turns every
path into an absolute one, then maps node types to widgets and asks the
:class:`~xboard.ui.viewmodel.ViewModel` for values, labels, ranges and conditions.

Document
--------
``{"version", "title", "templates", "menus", "header", "sidebar", "pages"}``; ``header`` and
``sidebar`` are single nodes, ``pages`` a list of ``page`` nodes, ``menus`` a list of
``{"title", "items": [{"text", "action", "shortcut"?} | "-"]}``.

Nodes (``{"type": ...}``)
-------------------------
containers   page(id, title)  panel(title, accent?, tools?)  row  column  grid(columns)
             stack            shows the first child whose ``visible`` holds (one slot, many faces)
             repeat(count|items, start?, layout="row"|"grid", columns?, separators?, template)
             use(template)    inline a named template
leaves       field(path, widget?, caption?, choices?, size?)
             led(ref, text?, color?)   readout(ref, style?)   text(text, style?, wrap?)
             button(text, action, style?)   custom(widget, ...)   stretch(factor?)   separator
common       id, visible, enabled, highlight (conditions), tooltip, width, stretch

Paths and refs
--------------
``patch.controllers.3.cc`` names a field of a record (roots: patch = live edit buffer,
zones = live zones, bank = bank settings). A container's ``record`` sets the record for relative
names inside it, so ``{"field": "cc"}`` inside ``record="patch.controllers.{i}"`` is that
controller's CC. Names starting with ``@`` are view-model state (``@connected``, ``@modified``,
``@ch16_mode``, ``@activity.controller.3`` ...) or settings (``@auto_store``).

Field widgets: auto (default, picked from the field's format), knob (rotary + numeric entry),
spin, toggle, check, combo, segmented, lcd. ``choices`` is ``{"enum": name, "format": "{value} {label}"}``
or ``{"provider": "controller_modes"}``; enum/bool fields have their own choices otherwise.

Conditions: ``{"ref": path}`` (truthy), with ``"in": [...]``, ``"not_in": [...]`` or ``"eq": v``;
``{"not": c}``, ``{"all": [...]}``, ``{"any": [...]}``.
Dynamic text: ``{"ref": path, "map": {"10": "NRPN M", "true": "On"}, "default": "CC"}``; map keys
are the value as JSON text.

Templates: strings may use ``{i}`` (item index), ``{n}`` (i + 1), ``{title}`` and any key of a
repeat item.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from typing import Any, Dict, List, Optional

LAYOUT_VERSION = 1


# --------------------------------------------------------------------------- node constructors

def _node(type_: str, children=None, **props) -> dict:
    d: Dict[str, Any] = {'type': type_}
    for k, v in props.items():
        if v is not None:
            d[k.rstrip('_')] = v
    if children is not None:
        d['children'] = list(children)
    return d


def page(id, title, *children, **kw):
    return _node('page', children, id=id, title=title, **kw)


def panel(title, *children, **kw):
    return _node('panel', children, title=title, **kw)


def row(*children, **kw):
    return _node('row', children, **kw)


def column(*children, **kw):
    return _node('column', children, **kw)


def grid(columns, *children, **kw):
    return _node('grid', children, columns=columns, **kw)


def stack(*children, **kw):
    return _node('stack', children, **kw)


def repeat(template, count=None, items=None, start=0, layout='row', **kw):
    return _node('repeat', None, template=template, count=count, items=items, start=start, layout=layout, **kw)


def use(name):
    return {'type': 'use', 'template': name}


def field(path, widget=None, caption=None, **kw):
    return _node('field', None, field=path, widget=widget, caption=caption, **kw)


def knob(path, caption=None, **kw):
    return field(path, 'knob', caption, **kw)


def toggle(path, caption, **kw):
    return field(path, 'toggle', caption, **kw)


def led(ref, text=None, color='accent', **kw):
    return _node('led', None, ref=ref, text=text, color=color, **kw)


def readout(ref, style='lcd', **kw):
    return _node('readout', None, ref=ref, style=style, **kw)


def text(t, style='caption', **kw):
    return _node('text', None, text=t, style=style, **kw)


def button(t, action, **kw):
    return _node('button', None, text=t, action=action, **kw)


def custom(widget, **kw):
    return _node('custom', None, widget=widget, **kw)


def stretch(factor=1):
    return {'type': 'stretch', 'factor': factor}


def separator():
    return {'type': 'separator'}


def when(ref, in_=None, not_in=None, eq=None):
    c: Dict[str, Any] = {'ref': ref}
    if in_ is not None:
        c['in'] = list(in_)
    if not_in is not None:
        c['not_in'] = list(not_in)
    if eq is not None:
        c['eq'] = eq
    return c


def by(ref, mapping, default=None):
    return {'ref': ref, 'map': {_json_key(k): v for k, v in mapping.items()}, 'default': default}


def _json_key(v) -> str:
    return v if isinstance(v, str) else json.dumps(v)


# --------------------------------------------------------------------------- the Xboard editor

CC, NRPN, MIDI_3D, PRESSURE, PITCH_BEND = 11, 10, 8, 13, 14     # ControllerMode values

CONTROLLER_STRIP = column(
    row(text('{title}', style='strip_title'), stretch(),
        field('channel', 'spin', 'CH', enabled=when('patch.per_control_channels'),
              tooltip='MIDI channel of this control, used when "Per-control channels" is on (Keyboard page)'),
        led('@activity.controller.{i}', color='ok', tooltip='Lights up while this control sends MIDI'),
        spacing=4),
    field('label', 'lcd'),
    field('mode', 'combo', choices={'provider': 'controller_modes'}),
    row(
        stack(
            knob('cc', by('mode', {NRPN: 'NRPN M', PITCH_BEND: '—', PRESSURE: '—'}, 'CC'),
                 visible=when('mode', not_in=[MIDI_3D]), enabled=when('mode', in_=[CC, NRPN])),
            field('cc', 'combo', '3D PARAM', choices={'enum': 'midi3d_parameter', 'format': '{value} {label}'},
                  visible=when('mode', in_=[MIDI_3D]), width=56, min_chars=2),
        ),
        stack(
            knob('value14', 'VALUE', visible=when('mode', in_=[MIDI_3D, PITCH_BEND])),
            knob('value', by('mode', {NRPN: 'NRPN L'}, 'VALUE')),
        ),
    ),
    record='patch.controllers.{i}', id='controller.{i}', style='strip', width=118,
)

PROGRAM_STRIP = column(
    row(text('CH {n}', style='strip_title'), stretch(), toggle('enable', 'SEND')),
    knob('program', 'PROGRAM', size='l'),
    row(knob('bank_msb', 'MSB', size='s'), knob('bank_lsb', 'LSB', size='s')),
    record='patch.programs.{i}', id='program.{i}', style='strip', width=118,
)

ZONE_STRIP = panel(
    'ZONE {n}',
    grid(3,
         knob('channel', 'CHANNEL'), knob('low_note', 'LOW KEY'), knob('high_note', 'HIGH KEY'),
         knob('transpose', 'TRANSPOSE'), knob('low_velocity', 'LOW VEL'), knob('high_velocity', 'HIGH VEL')),
    text('SEND ON ZONE CHANNEL'),
    grid(2,
         toggle('send_pitch_wheel', 'PITCH WHEEL'), toggle('send_mod_wheel', 'MOD WHEEL'),
         toggle('send_aftertouch', 'AFTERTOUCH'), toggle('send_sustain', 'SUSTAIN')),
    grid(2, toggle('note_latch', 'NOTE LATCH'), toggle('post_zone_octave_transpose', 'POST-ZONE OCT')),
    tools=[toggle('enable', 'ON')],
    record='zones.zones.{i}', accent='zone{i}', id='zone.{i}',
)

CH16_TEXT = ('In 16-channel mode knob n sends this CC on MIDI channel n. The mode is switched on the '
             'Xboard and is not stored in the patch, so its state is read from what the knobs send.')

HEADER = row(
    led('@connected', color='ok', tooltip='Connected to an Xboard'),
    custom('device_picker'),
    button('Rescan', 'rescan', tooltip='Look for MIDI ports again'),
    button(by('@connected', {True: 'Disconnect'}, 'Connect'), 'connect', style='primary'),
    button('Refresh', 'refresh', enabled=when('@connected'), tooltip='Read the whole bank from the Xboard again'),
    led('@midi_in', 'MIDI IN', color='ok', tooltip='Lights up while the Xboard sends notes or controllers'),
    stretch(),
    text('PATCH'),
    readout('@patch_number', style='lcd_big', tooltip='Patch location being edited'),
    field('patch.name', 'lcd', width=170),
    led('@modified', 'EDITED', color='danger', tooltip='The edit buffer differs from the stored patch'),
    button('STORE', 'store', style='store', highlight=when('@modified'),
           tooltip='Write the edit buffer into the current patch location'),
    button('Revert', 'revert', enabled=when('@modified'), tooltip='Discard edits and reload the stored patch'),
    id='header', style='header',
)

SIDEBAR = panel(
    'BANK',
    field('bank.name', 'lcd'),
    custom('patch_list', stretch=1),
    row(button('▲ Move Up', 'move_up'), button('▼ Move Down', 'move_down')),
    toggle('@auto_store', 'AUTO-STORE ON PATCH CHANGE',
           tooltip='Store edits automatically when another patch is selected'),
    width=230, id='sidebar',
)

PAGES = [
    page('controls', 'Controls',
         panel('KNOBS 1 – 8', repeat(use('controller_strip'), count=8, start=0, separators=True)),
         panel('KNOBS 9 – 16', repeat(use('controller_strip'), count=8, start=8, separators=True)),
         row(
             panel('WHEELS & PEDAL', repeat(use('controller_strip'), separators=True, items=[
                 {'i': 19, 'title': 'PITCH'}, {'i': 16, 'title': 'MOD'}, {'i': 17, 'title': 'PEDAL'}])),
             panel('16-CHANNEL MODE',
                   row(knob('patch.ch16_mode_cc', 'CC'),
                       column(led('@ch16_mode', by('@ch16_mode', {True: 'ACTIVE', False: 'OFF'}, 'NOT SEEN YET'),
                                  tooltip='Read from the knobs\' MIDI: turn a knob to update'),
                              text(CH16_TEXT, style='small', wrap=True, width=230),
                              stretch()))),
             stretch()),
         stretch()),
    page('keyboard', 'Keyboard',
         row(
             panel('MIDI CHANNEL',
                   row(knob('basic_channel', 'BASIC CH'),
                       column(toggle('per_control_channels', 'PER-CONTROL CHANNELS'),
                              text('Off: every control uses the basic channel', style='small'), stretch()))),
             panel('TRANSPOSE', row(knob('octave', 'OCTAVE'), knob('semitone', 'SEMITONE'))),
             panel('NOTE LATCH', row(column(toggle('note_latch', 'LATCH'), stretch()),
                                     knob('note_latch_low', 'LOW KEY'), knob('note_latch_high', 'HIGH KEY'))),
             panel('CONTROLLER VALUES',
                   column(toggle('save_values_in_patch', 'SAVE IN PATCH'),
                          toggle('send_values_on_recall', 'SEND ON RECALL'), stretch())),
             stretch(),
             record='patch'),
         panel('VELOCITY CURVE', custom('velocity_curves', path='patch.velocity_curve')),
         stretch()),
    page('program', 'Program Change',
         panel('PROGRAM CHANGE / BANK SELECT',
               row(toggle('patch.program_send_master', 'SEND ON PATCH LOAD'),
                   text('Each enabled channel gets bank select and program change when the patch is recalled.',
                        style='small'),
                   stretch())),
         panel('CHANNELS 1 – 8', repeat(use('program_strip'), count=8, start=0, separators=True)),
         panel('CHANNELS 9 – 16', repeat(use('program_strip'), count=8, start=8, separators=True)),
         stretch()),
    page('zones', 'Zones',
         panel('ZONES',
               row(toggle('zones.zones_enable', 'ZONES ON'),
                   text('OCTAVE TRANSPOSE'), field('zones.octave_transpose_mode', 'segmented'),
                   stretch())),
         repeat(use('zone_strip'), count=4),
         panel('KEYBOARD MAP', custom('zone_map')),
         stretch()),
    page('monitor', 'MIDI Monitor',
         row(panel('MIDI MONITOR', custom('midi_monitor', stretch=1), stretch=3),
             panel('SIMULATED XBOARD', custom('sim_panel'), stretch(), visible=when('@simulated'), width=330),
             stretch=1),
         scroll=False),
]

MENUS = [
    {'title': '&File', 'items': [
        {'text': 'Open Patch / Bank / JSON…', 'action': 'open_file', 'shortcut': 'Open'},
        {'text': 'Save Patch (.xbp)…', 'action': 'save_patch'},
        {'text': 'Save Bank (.xbb)…', 'action': 'save_bank', 'shortcut': 'Save'},
        '-',
        {'text': 'Export Patch as JSON…', 'action': 'export_patch_json'},
        {'text': 'Export Bank as JSON…', 'action': 'export_bank_json'},
        '-',
        {'text': 'Quit', 'action': 'quit', 'shortcut': 'Quit'}]},
    {'title': '&Edit', 'items': [
        {'text': 'Store Patch', 'action': 'store', 'shortcut': 'Ctrl+Return'},
        {'text': 'Revert Patch', 'action': 'revert'},
        '-',
        {'text': 'Restore Pitch Wheel', 'action': 'restore_pitch_wheel'}]},
    {'title': '&Device', 'items': [
        {'text': 'Rescan MIDI Ports', 'action': 'rescan'},
        {'text': 'Refresh from Xboard', 'action': 'refresh', 'shortcut': 'Ctrl+R'},
        {'text': 'Send Everything to Xboard', 'action': 'sync_all'}]},
    {'title': '&Help', 'items': [
        {'text': 'About Xboard Revival', 'action': 'about'}]},
]

XBOARD_LAYOUT = {
    'version': LAYOUT_VERSION,
    'title': 'Xboard Revival',
    'templates': {'controller_strip': CONTROLLER_STRIP, 'program_strip': PROGRAM_STRIP, 'zone_strip': ZONE_STRIP},
    'menus': MENUS,
    'header': HEADER,
    'sidebar': SIDEBAR,
    'pages': PAGES,
}


# --------------------------------------------------------------------------- expansion

_VAR = re.compile(r'\{(\w+)\}')
_COND_KEYS = ('visible', 'enabled', 'highlight')
_TEXT_KEYS = ('text', 'caption', 'title', 'tooltip')


def _subst(obj, env: Dict[str, Any]):
    if isinstance(obj, str):
        return _VAR.sub(lambda m: str(env[m.group(1)]) if m.group(1) in env else m.group(0), obj)
    if isinstance(obj, list):
        return [_subst(x, env) for x in obj]
    if isinstance(obj, dict):
        return {k: _subst(v, env) for k, v in obj.items()}
    return obj


def absolute(path: str, record: Optional[str]) -> str:
    """Relative field name -> absolute path (names with a dot or starting with '@' are absolute)."""
    if path.startswith('@') or '.' in path or not record:
        return path
    return record + '.' + path


def _abs_refs(obj, record):
    if isinstance(obj, list):
        return [_abs_refs(x, record) for x in obj]
    if isinstance(obj, dict):
        out = {k: _abs_refs(v, record) for k, v in obj.items() if k != 'ref'}
        if 'ref' in obj:
            out['ref'] = absolute(obj['ref'], record)
        return out
    return obj


def expand(doc: dict) -> dict:
    """Return a copy of ``doc`` with repeats unrolled, templates inlined and all paths absolute."""
    templates = doc.get('templates', {})

    def walk(node: dict, record: Optional[str], env: Dict[str, Any]) -> dict:
        t = node['type']
        if t == 'use':
            return walk(templates[node['template']], record, env)
        template = node.get('template') if t == 'repeat' else None   # substituted per item, below
        node = _subst(copy.deepcopy({k: v for k, v in node.items() if not (t == 'repeat' and k == 'template')}), env)
        if t == 'repeat':
            node['template'] = template
            if node.get('items') is not None:
                items = node['items']
            else:
                items = [{'i': node.get('start', 0) + k} for k in range(node['count'])]
            kids = []
            for item in items:
                e = dict(env)
                e.update(item)
                e.setdefault('n', e['i'] + 1)
                e.setdefault('title', str(e['n']))
                kids.append(walk(node['template'], record, e))
            out = {k: v for k, v in node.items() if k not in ('template', 'items', 'count', 'start', 'layout')}
            out['type'] = node.get('layout', 'row')
            out['children'] = kids
            return walk_props(out, record)
        if node.get('record'):
            record = absolute(node['record'], record)
            node['record'] = record
        if t == 'field':
            node['path'] = absolute(node['field'], record)
        if t == 'custom' and 'path' in node:
            node['path'] = absolute(node['path'], record)
        node = walk_props(node, record)
        for key in ('children', 'tools'):
            if key in node:
                node[key] = [walk(c, record, env) for c in node[key]]
        return node

    def walk_props(node, record):
        for key in _COND_KEYS + _TEXT_KEYS:
            if isinstance(node.get(key), dict):
                node[key] = _abs_refs(node[key], record)
        return node

    out = {k: v for k, v in doc.items() if k not in ('templates', 'header', 'sidebar', 'pages')}
    out['header'] = walk(doc['header'], None, {})
    out['sidebar'] = walk(doc['sidebar'], None, {})
    out['pages'] = [walk(p, None, {}) for p in doc['pages']]
    return out


def iter_nodes(node: dict):
    """Depth-first walk over a node and everything inside it."""
    yield node
    for key in ('children', 'tools'):
        for c in node.get(key, ()):
            yield from iter_nodes(c)


def all_nodes(doc: dict):
    for root in [doc['header'], doc['sidebar']] + list(doc['pages']):
        yield from iter_nodes(root)


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description='Print the editor layout as JSON (for other front ends).')
    ap.add_argument('--expanded', action='store_true', help='unroll repeats and templates first')
    a = ap.parse_args(argv)
    json.dump(expand(XBOARD_LAYOUT) if a.expanded else XBOARD_LAYOUT, sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
