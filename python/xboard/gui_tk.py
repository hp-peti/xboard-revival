"""tkinter editor for the E-MU Xboard 25/49/61 (no third-party GUI dependency).

Run:  python -m xboard.gui_tk            (or apps/xboard_tk.py)
      python -m xboard.gui_tk --sim       (start with a simulated Xboard 61)
"""
from __future__ import annotations

import argparse
import queue
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk
from typing import Callable, List

from . import protocol as P
from .editor import EditorModel, controller_labels, controller_value_field, velocity_curve_points
from .tk_piano import ZoneMapCanvas, hexc, mix, rounded_rect, snap
from .ui.activity import Activity
from .ui_common import (APP_TITLE, KEYBOARD_FIELDS, PROGRAM_FIELDS, WHEEL_KEYS, ZONE_COLORS, ZONE_FIELDS,
                        ZONE_GLOBAL_FIELDS, describe_midi, device_choices, mode_choices, note_choices, open_device,
                        widget_spec)

BG, PANEL, LCD_BG, LCD_FG, ACCENT = '#2b2d30', '#323539', '#0d1a3a', '#9fd0ff', '#f0b44c'
LED_OFF, LED_ON, STORE_FG = '#555555', '#ff5533', '#d0342c'
STATUS_INSET = 14       # keeps the status line clear of the window's rounded bottom corners (macOS, Windows 11)

# The platform's own ttk theme, best first. Elsewhere (Linux/X11) there is none; 'clam' ships with every Tk.
NATIVE_THEMES = {'darwin': ('aqua',), 'win32': ('vista', 'xpnative', 'winnative')}
SYSTEM_ACCENT = {'aqua': 'systemControlAccentColor', 'vista': 'SystemHighlight', 'xpnative': 'SystemHighlight',
                 'winnative': 'SystemHighlight'}
# Field (list / curve tile) background, and list selection when focused and when not, per family of themes.
_AQUA = dict(field='systemTextBackgroundColor', alt='systemAlternatingContentBackgroundColor',
             select_bg='systemSelectedContentBackgroundColor', select_fg='white',
             idle_bg='systemUnemphasizedSelectedContentBackgroundColor', idle_fg='systemTextColor')
_WIN = dict(field='SystemWindow', alt='SystemWindow', select_bg='SystemHighlight', select_fg='SystemHighlightText',
            idle_bg='SystemButtonFace', idle_fg='SystemWindowText')
_PLAIN = dict(field='white', alt='white', select_bg='#4a6984', select_fg='white', idle_bg='#c3c3c3', idle_fg='black')
SYSTEM_FIELDS = {'aqua': _AQUA, 'vista': _WIN, 'xpnative': _WIN, 'winnative': _WIN}


def pick_theme(available, platform: str = sys.platform) -> str:
    for name in NATIVE_THEMES.get(platform, ()):
        if name in available:
            return name
    return 'clam'


def _style(root, theme: str = 'auto') -> dict:
    """Apply a look and return the colours that canvases and plain tk widgets need to match it.

    ``theme``: 'auto' (the platform's native ttk theme, else clam), 'dark' (the editor's own dark look) or the
    name of any installed ttk theme. The patch list and the velocity curves use the theme's colours (the dark look
    keeps a blue display-style patch list); the MIDI monitor and the patch number keep the Xboard display's blue.
    """
    st = ttk.Style(root)
    if theme == 'dark':
        _dark_style(root, st)
        return dict(theme='dark', window=BG, box=PANEL, text='#e4e4e4', accent=ACCENT, nested=False, field='#1a1c20',
                    alt=LCD_BG, select_bg='#2f5fbf', select_fg=LCD_FG, idle_bg='#2f5fbf', idle_fg=LCD_FG)
    name = pick_theme(st.theme_names()) if theme == 'auto' else theme
    st.theme_use(name)
    bold = ('TkDefaultFont', 10, 'bold')
    st.configure('Card.TLabelframe.Label', font=bold)
    st.configure('Small.TLabel', font=('TkDefaultFont', 8))
    st.configure('LCD.TLabel', background=LCD_BG, foreground=LCD_FG, font=('TkFixedFont', 13), padding=(8, 1))
    st.configure('Store.TButton', foreground=STORE_FG, font=bold)
    for z, col in enumerate(ZONE_COLORS):
        st.configure('Zone%d.TLabel' % z, foreground=col, font=bold)
    window = st.lookup('.', 'background') or 'white'
    return dict(theme=name, window=window, box=window, text=st.lookup('.', 'foreground') or 'black',
                accent=SYSTEM_ACCENT.get(name, '#4a6984'), nested=name == 'aqua', **SYSTEM_FIELDS.get(name, _PLAIN))


def _dark_style(root, st):
    st.theme_use('clam')
    root.configure(background=BG)
    st.configure('.', background=BG, foreground='#e4e4e4', fieldbackground=LCD_BG, bordercolor='#4a4d52')
    st.configure('TFrame', background=BG)
    st.configure('Card.TLabelframe', background=PANEL)
    st.configure('Card.TLabelframe.Label', background=PANEL, foreground=ACCENT, font=('TkDefaultFont', 10, 'bold'))
    st.configure('TLabelframe', background=PANEL)
    st.configure('TLabelframe.Label', background=PANEL, foreground=ACCENT)
    st.configure('TLabel', background=PANEL)
    st.configure('Top.TLabel', background=BG)
    st.configure('Small.TLabel', background=PANEL, foreground='#aaaaaa', font=('TkDefaultFont', 8))
    st.configure('LCD.TLabel', background=LCD_BG, foreground=LCD_FG, font=('TkFixedFont', 13), padding=(8, 1))
    st.configure('TEntry', fieldbackground=LCD_BG, foreground=LCD_FG, insertcolor=LCD_FG)
    st.configure('TSpinbox', fieldbackground=LCD_BG, foreground=LCD_FG, arrowcolor=LCD_FG, arrowsize=10)
    st.configure('TCombobox', fieldbackground=LCD_BG, foreground=LCD_FG, arrowcolor=LCD_FG)
    st.map('TCombobox', fieldbackground=[('readonly', LCD_BG), ('disabled', '#22252a')], foreground=[('readonly', LCD_FG), ('disabled', '#666')])
    st.map('TSpinbox', fieldbackground=[('disabled', '#22252a')], foreground=[('disabled', '#666')])
    st.configure('TCheckbutton', background=PANEL, foreground='#e4e4e4')
    st.map('TCheckbutton', background=[('active', PANEL)])
    st.configure('TButton', background='#44484e', foreground='#e4e4e4', padding=(8, 3))
    st.map('TButton', background=[('active', '#50555c')])
    st.configure('Store.TButton', background='#9b2b1e', foreground='white', font=('TkDefaultFont', 10, 'bold'))
    st.map('Store.TButton', background=[('active', '#c4473a')])
    st.configure('TNotebook', background=BG)
    st.configure('TNotebook.Tab', background='#3a3d42', foreground='#e4e4e4', padding=(12, 4))
    st.map('TNotebook.Tab', background=[('selected', '#4d5157')], foreground=[('selected', ACCENT)])
    for z, col in enumerate(ZONE_COLORS):
        st.configure('Zone%d.TLabel' % z, background=PANEL, foreground=col, font=('TkDefaultFont', 10, 'bold'))
    root.option_add('*TCombobox*Listbox.background', LCD_BG)
    root.option_add('*TCombobox*Listbox.foreground', LCD_FG)


class Binder:
    """One widget <-> one field of the record returned by ``get_record``."""

    def __init__(self, app: 'App', parent, get_record: Callable[[], P.Record], name: str, info: P.FieldInfo, width=None):
        self.app, self.get_record, self.name, self.info = app, get_record, name, info
        ws = widget_spec(info)
        self.kind = ws.kind
        if ws.kind == 'text':
            self.var = tk.StringVar()
            allowed = set(chr(c) for a, b in P.CHARSETS[info.charset]['ranges'] for c in range(a, b + 1))
            vcmd = (parent.register(lambda s: len(s) <= ws.maxlen and all(ch in allowed for ch in s)), '%P')
            w = ttk.Entry(parent, textvariable=self.var, width=width or ws.maxlen + 1, validate='key', validatecommand=vcmd)
            w.bind('<Return>', lambda e: self.write(self.var.get()))
            w.bind('<FocusOut>', lambda e: self.write(self.var.get()))
        elif ws.kind == 'check':
            self.var = tk.IntVar()
            w = ttk.Checkbutton(parent, variable=self.var, command=lambda: self.write(self.var.get()))
        elif ws.kind == 'combo':
            self.choices = ws.choices
            self.var = tk.StringVar()
            w = ttk.Combobox(parent, textvariable=self.var, values=[lab for _, lab in ws.choices], state='readonly',
                             width=width or max(len(lab) for _, lab in ws.choices) + 1)
            w.bind('<<ComboboxSelected>>', lambda e: self.write(dict((lab, v) for v, lab in self.choices)[self.var.get()]))
        elif ws.kind == 'note':
            self.var = tk.StringVar()
            w = ttk.Spinbox(parent, textvariable=self.var, values=note_choices(ws.minimum, ws.maximum), wrap=False,
                            width=width or 9, command=self._commit_spin)
            w.bind('<Return>', lambda e: self._commit_spin())
            w.bind('<FocusOut>', lambda e: self._commit_spin())
        else:
            self.var = tk.StringVar()
            w = ttk.Spinbox(parent, textvariable=self.var, from_=ws.minimum, to=ws.maximum, increment=1,
                            width=width or max(4, len(str(ws.maximum)) + 1), command=self._commit_spin)
            w.bind('<Return>', lambda e: self._commit_spin())
            w.bind('<FocusOut>', lambda e: self._commit_spin())
        self.widget = w
        app.binders.append(self)

    def _commit_spin(self):
        text = self.var.get()
        try:
            v = P.parse_note(text.split('(')[-1].rstrip(')')) if self.kind == 'note' else int(text) - self.info.display_offset
        except ValueError:
            self.refresh()
            return
        self.write(v)

    def write(self, value):
        if self.app.updating:
            return
        try:
            rec = self.get_record()
            if getattr(rec, self.name) != value:
                setattr(rec, self.name, value)
        except (ValueError, TypeError) as exc:
            self.app.status(str(exc))
            self.refresh()

    def refresh(self):
        v = getattr(self.get_record(), self.name)
        if self.kind == 'text':
            if self.app.root.focus_get() is not self.widget:
                self.var.set(v)
        elif self.kind == 'check':
            self.var.set(int(v))
        elif self.kind == 'combo':
            self.var.set(dict(self.choices).get(v, str(v)))
        elif self.kind == 'note':
            self.var.set('%s (%d)' % (P.note_name(v), v))
        else:
            self.var.set(str(v + self.info.display_offset))

    def set_enabled(self, on: bool):
        if self.kind == 'combo':
            self.widget.configure(state='readonly' if on else 'disabled')
        else:
            self.widget.configure(state='normal' if on else 'disabled')


class ControllerCard:
    def __init__(self, app: 'App', parent, index: int):
        item = P.ControllerRecord.ITEMS[index]
        self.app, self.index = app, index
        self.frame = ttk.LabelFrame(parent, text=str(index + 1) if item['kind'] == 'knob' else item['label'], style='Card.TLabelframe', padding=4)
        rec = lambda: app.model.active_patch.controllers[index]  # noqa: E731
        self.rec = rec
        info = {f.name: f for f in P.ControllerRecord.FIELDS}
        f = self.frame
        self.label = Binder(app, f, rec, 'label', info['label'], width=10)
        self.channel = Binder(app, f, rec, 'channel', info['channel'], width=3)
        self.cc = Binder(app, f, rec, 'cc', info['cc'], width=4)
        self.value = Binder(app, f, rec, 'value', info['value'], width=4)
        self.value14 = Binder(app, f, rec, 'value14', info['value14'], width=6)
        for b in (self.label, self.channel, self.cc, self.value, self.value14):
            app.binders.remove(b)
        self.mode_var = tk.StringVar()
        self.mode = ttk.Combobox(f, textvariable=self.mode_var, state='readonly', width=9)
        self.mode.bind('<<ComboboxSelected>>', self._mode_changed)
        self.p3d_var = tk.StringVar()
        self.p3d = ttk.Combobox(f, textvariable=self.p3d_var, state='readonly', width=4,
                                values=['%d %s' % (k, v) for k, v in sorted(P.ENUMS['midi3d_parameter'].items())])
        self.p3d.bind('<<ComboboxSelected>>', lambda e: self.cc.write(int(self.p3d_var.get().split()[0])))
        self.val_lab = ttk.Label(f, text='VAL', style='Small.TLabel')
        self.cc_lab = ttk.Label(f, text='CC', style='Small.TLabel')
        self.label.widget.grid(row=0, column=0, columnspan=4, sticky='ew', pady=(0, 2))
        ttk.Label(f, text='CH', style='Small.TLabel').grid(row=1, column=0, sticky='w')
        self.channel.widget.grid(row=1, column=1, sticky='w')
        self.mode.grid(row=1, column=2, columnspan=2, sticky='ew')
        self.val_lab.grid(row=2, column=0, sticky='w')
        self.cc_lab.grid(row=2, column=2, sticky='e')
        app.binders.append(self)

    def _mode_changed(self, _e=None):
        if self.app.updating:
            return
        labels = {lab: v for v, lab in mode_choices(self.rec())}
        try:
            self.rec().mode = labels[self.mode_var.get()]
        except (KeyError, ValueError) as exc:
            self.app.status(str(exc))

    def refresh(self):
        c = self.rec()
        for b in (self.label, self.channel, self.cc, self.value, self.value14):
            b.refresh()
        choices = mode_choices(c)
        self.mode.configure(values=[lab for _, lab in choices], state='readonly' if len(choices) > 1 else 'disabled')
        self.mode_var.set(dict(choices).get(c.mode, str(c.mode)))
        vl, cl = controller_labels(c.mode)
        self.val_lab.configure(text=vl)
        self.cc_lab.configure(text=cl)
        for w in (self.value.widget, self.value14.widget, self.cc.widget, self.p3d):
            w.grid_forget()
        (self.value14 if controller_value_field(c).name == 'value14' else self.value).widget.grid(row=2, column=1, sticky='w')
        if c.mode == P.ControllerMode.MIDI_3D:
            self.p3d.grid(row=2, column=3, sticky='w')
            self.p3d_var.set('%d %s' % (c.cc, P.ENUMS['midi3d_parameter'].get(c.cc, '?')))
        else:
            self.cc.widget.grid(row=2, column=3, sticky='w')
        self.cc.set_enabled(c.mode != P.ControllerMode.PITCH_BEND)
        self.channel.set_enabled(bool(self.app.model.active_patch.per_control_channels))


class App:
    def __init__(self, root: tk.Tk, model: EditorModel, theme: str = 'auto'):
        self.root, self.model = root, model
        self.binders: List = []
        self.updating = False
        self.sim = None
        self.events: 'queue.Queue' = queue.Queue()
        self.activity = Activity()          # held notes, from the Xboard's MIDI output
        model.subscribe(lambda e, p: self.events.put((e, p)))
        root.title(APP_TITLE)
        root.geometry('1280x880')
        self.palette = _style(root, theme)
        self._build()
        self.refresh_all()
        # Named system colours follow light/dark mode by themselves; colours mixed from them need a redraw.
        for ev in ('<<LightAqua>>', '<<DarkAqua>>', '<<AppearanceChanged>>'):
            root.bind(ev, lambda e: e.widget is root and self._redraw_canvases(), add='+')
        root.after(30, self._poll)
        root.protocol('WM_DELETE_WINDOW', self.quit)

    # ------------------------------------------------------------------ layout
    def _build(self):
        self.status_var = tk.StringVar()
        top = ttk.Frame(self.root, padding=6)
        top.pack(fill='x')
        ttk.Label(top, text='Device:', style='Top.TLabel').pack(side='left')
        self.device_var = tk.StringVar()
        self.device_box = ttk.Combobox(top, textvariable=self.device_var, state='readonly', width=34)
        self.device_box.pack(side='left', padx=4)
        ttk.Button(top, text='⟳', width=3, command=self.reload_devices).pack(side='left')
        self.connect_btn = ttk.Button(top, text='Connect', command=self.toggle_connect)
        self.connect_btn.pack(side='left', padx=4)
        ttk.Button(top, text='Refresh from Xboard', command=self.model.refresh).pack(side='left')
        top = ttk.Frame(self.root, padding=(6, 0, 6, 6))
        top.pack(fill='x')
        self.name = Binder(self, top, lambda: self.model.active_patch, 'name', P.PatchImage.FIELDS[0], width=18)
        ttk.Label(top, text='Editing patch:', style='Top.TLabel').pack(side='left', padx=(0, 4))
        self.lcd = ttk.Label(top, text='--', style='LCD.TLabel')
        self.lcd.pack(side='left')
        self.led = ttk.Label(top, text='● Modified', style='Top.TLabel', foreground=LED_OFF)
        self.led.pack(side='left', padx=8)
        self.store_btn = ttk.Button(top, text='STORE', style='Store.TButton', command=lambda: self.model.store())
        self.store_btn.pack(side='left', padx=2)
        ttk.Button(top, text='Revert', command=self.model.revert).pack(side='left', padx=2)
        ttk.Label(top, text='Patch name:', style='Top.TLabel').pack(side='left', padx=(16, 4))
        self.name.widget.pack(side='left')
        self.reload_devices()

        body = ttk.Frame(self.root, padding=(6, 0))
        body.pack(fill='both', expand=True)
        bank = ttk.LabelFrame(body, text='Bank', padding=6)
        bank.pack(side='left', fill='y')
        self.bank_name = Binder(self, bank, lambda: self.model.state.bank, 'name', P.BankImage.FIELDS[0], width=20)
        self.binders.remove(self.bank_name)
        self.bank_name.write = lambda v: self.model.rename_bank(v) if not self.updating and v != self.model.state.bank.name else None
        self.bank_name.widget.pack(fill='x')
        self.patch_list = self._patch_tree(bank)
        self.patch_list.pack(fill='y', expand=True, pady=6)
        self.patch_list.bind('<<TreeviewSelect>>', self._patch_selected)
        row = ttk.Frame(bank)
        row.pack(fill='x')
        ttk.Button(row, text='Move Up', command=lambda: self._move(-1)).pack(side='left', expand=True, fill='x')
        ttk.Button(row, text='Move Down', command=lambda: self._move(1)).pack(side='left', expand=True, fill='x')
        self.auto_store = tk.IntVar()
        ttk.Checkbutton(bank, text='Auto-store on patch change', variable=self.auto_store,
                        command=lambda: setattr(self.model, 'auto_store', bool(self.auto_store.get()))).pack(anchor='w', pady=4)

        self.nb = ttk.Notebook(body)
        self.nb.pack(side='left', fill='both', expand=True, padx=(6, 0))
        self.nb.add(self._controls_tab(), text='Controls')
        self.nb.add(self._keyboard_tab(), text='Keyboard & Velocity')
        self.nb.add(self._program_tab(), text='Program Change')
        self.nb.add(self._zones_tab(), text='Zones')
        self.nb.add(self._monitor_tab(), text='MIDI Monitor')

        bar = ttk.Frame(self.root, padding=(STATUS_INSET, 2))
        bar.pack(fill='x', before=body, side='bottom')
        ttk.Label(bar, textvariable=self.status_var, style='Top.TLabel').pack(side='left')
        self.progress = ttk.Progressbar(bar, length=220)
        self._menus()

    def _bg(self, parent) -> str:
        """Background for a plain tk widget placed in ``parent``, so that it matches the ttk containers around it."""
        pal, w, depth, boxed = self.palette, parent, 0, False
        while w is not None:
            cls = w.winfo_class()
            depth += cls in ('TNotebook', 'TLabelframe')
            boxed |= cls == 'TLabelframe'
            w = w.master
        if pal['nested']:       # Aqua shades every enclosing notebook page and group box one step further
            return 'systemWindowBackgroundColor%s' % (depth or '')
        return pal['box'] if boxed else pal['window']

    def _tab(self):
        return ttk.Frame(self.nb, padding=6, style='TFrame')

    def _controls_tab(self):
        t = self._tab()
        self.cards = {}
        for i in range(16):
            card = ControllerCard(self, t, i)
            card.frame.grid(row=i // 4, column=i % 4, padx=3, pady=3, sticky='nsew')
            self.cards[i] = card
        for col, key in enumerate(WHEEL_KEYS):
            idx = next(it['index'] for it in P.ControllerRecord.ITEMS if it['key'] == key)
            card = ControllerCard(self, t, idx)
            card.frame.grid(row=4, column=col, padx=3, pady=3, sticky='nsew')
            self.cards[idx] = card
        for c in range(4):
            t.columnconfigure(c, weight=1)
        return t

    def _form(self, parent, title, get_record, names, cls, cols=2):
        box = ttk.LabelFrame(parent, text=title, padding=6)
        infos = {f.name: f for f in cls.FIELDS}
        for i, name in enumerate(names):
            r, c = divmod(i, cols)
            ttk.Label(box, text=infos[name].label).grid(row=r, column=c * 2, sticky='w', padx=(0, 6), pady=2)
            Binder(self, box, get_record, name, infos[name]).widget.grid(row=r, column=c * 2 + 1, sticky='w', padx=(0, 18))
        return box

    def _keyboard_tab(self):
        t = self._tab()
        self._form(t, 'Keyboard Settings', lambda: self.model.active_patch, KEYBOARD_FIELDS, P.PatchImage).pack(fill='x')
        box = ttk.LabelFrame(t, text='Velocity Curve', padding=6)
        box.pack(fill='x', pady=8)
        self.curves = []
        for c in range(8):
            cv = tk.Canvas(box, width=200, height=110, bg=self._bg(box), highlightthickness=0, cursor='hand2')
            cv.grid(row=c // 4, column=c % 4, padx=4, pady=4)
            cv.bind('<Button-1>', lambda e, c=c: None if self.updating else setattr(self.model.active_patch, 'velocity_curve', c))
            cv.bind('<Enter>', lambda e, c=c: self._curve_hover(c))
            cv.bind('<Leave>', lambda e, c=c: self._curve_hover(None))
            self.curves.append(cv)
        self.curve_hover = None
        return t

    def _curve_hover(self, c):
        self.curve_hover = c
        self._draw_curves()

    def _draw_curves(self):
        """Velocity-curve buttons in the theme's colours: a field-coloured tile with a faint grid; the selected one
        has an accent outline, an accent curve and a tint under it (the Qt CurveButton, in Tk)."""
        if not self.curves:
            return
        pal, sel = self.palette, self.model.active_patch.velocity_curve
        rgb = lambda c: tuple(v / 257 for v in self.curves[0].winfo_rgb(c))  # noqa: E731
        field, text, accent = rgb(pal['field']), rgb(pal['text']), rgb(pal['accent'])
        shade = lambda t: mix(text, field, t)                               # noqa: E731
        bold = ('TkDefaultFont', -11, 'bold')
        for c, cv in enumerate(self.curves):
            cv.delete('all')
            on, hover = c == sel, c == self.curve_hover
            w, h = int(cv.cget('width')), int(cv.cget('height'))
            edge = accent if on else shade(0.55 if hover else 0.8)
            rounded_rect(cv, 1, 1, w - 2, h - 2, 7, fill=hexc(field), outline=hexc(edge), width=2 if on else 1)
            x0, y0, x1, y1 = 10, 10, w - 10, h - 30
            for k in range(1, 4):
                gx, gy = x0 + (x1 - x0) * k / 4, y0 + (y1 - y0) * k / 4
                cv.create_line(gx, y0, gx, y1, fill=hexc(shade(0.88)), dash=(1, 3))
                cv.create_line(x0, gy, x1, gy, fill=hexc(shade(0.88)), dash=(1, 3))
            pts = snap([(x0 + x * (x1 - x0), y1 - y * (y1 - y0)) for x, y in velocity_curve_points(c, steps=64)])
            if on:
                cv.create_polygon(*pts, x1, y1, x0, y1, fill=hexc(mix(accent, field, 0.84)), outline='')
            cv.create_line(*pts, fill=hexc(accent if on else shade(0.4)), width=2, capstyle='round', joinstyle='round')
            cv.create_text(9, h - 13, anchor='w', text='%d  %s' % (c + 1, P.ENUMS['velocity_curve'][c]),
                           font=bold if on else ('TkDefaultFont', -11), fill=hexc(text if on else shade(0.4)))

    def _program_tab(self):
        t = self._tab()
        self._form(t, 'Program Change / Bank Select', lambda: self.model.active_patch, ['program_send_master'], P.PatchImage, 1).pack(fill='x')
        box = ttk.LabelFrame(t, text='Per MIDI channel (sent on patch load)', padding=6)
        box.pack(fill='x', pady=8)
        infos = {f.name: f for f in P.ProgramRecord.FIELDS}
        n = len(PROGRAM_FIELDS) + 2
        for half in range(2):
            base = half * n
            ttk.Label(box, text='Channel').grid(row=0, column=base, padx=4)
            for c, name in enumerate(PROGRAM_FIELDS, start=1):
                ttk.Label(box, text=infos[name].label).grid(row=0, column=base + c, padx=4)
            for r in range(8):
                ch = half * 8 + r
                ttk.Label(box, text=str(ch + 1)).grid(row=r + 1, column=base)
                for c, name in enumerate(PROGRAM_FIELDS, start=1):
                    Binder(self, box, lambda ch=ch: self.model.active_patch.programs[ch], name, infos[name]).widget.grid(
                        row=r + 1, column=base + c, padx=4, pady=2)
            ttk.Label(box, text='   ').grid(row=0, column=base + n - 1)
        return t

    def _zones_tab(self):
        t = self._tab()
        self._form(t, 'Zones', lambda: self.model.active_zones, ZONE_GLOBAL_FIELDS, P.ZonesImage).pack(fill='x')
        box = ttk.LabelFrame(t, text='Zone settings', padding=6)
        box.pack(fill='x', pady=8)
        infos = {f.name: f for f in P.ZoneRecord.FIELDS}
        for r, name in enumerate(ZONE_FIELDS, start=1):
            ttk.Label(box, text=infos[name].label).grid(row=r, column=0, sticky='w', padx=(0, 10))
        for z in range(4):
            ttk.Label(box, text='ZONE %d' % (z + 1), style='Zone%d.TLabel' % z).grid(row=0, column=z + 1)
            for r, name in enumerate(ZONE_FIELDS, start=1):
                Binder(self, box, lambda z=z: self.model.active_zones.zones[z], name, infos[name]).widget.grid(row=r, column=z + 1, padx=8, pady=1)
        self.zone_canvas = tk.Canvas(t, height=ZoneMapCanvas.height(), bg=self._bg(t), highlightthickness=0)
        self.zone_canvas.pack(fill='x')
        self.zone_map = ZoneMapCanvas(self.zone_canvas, ZONE_COLORS, self.palette['accent'])
        self.zone_canvas.bind('<Configure>', lambda e: self._draw_zones())
        return t

    def _redraw_canvases(self):
        self._draw_curves()
        self._draw_zones()

    def _draw_zones(self):
        ident = self.model.client.identity if self.model.client else None
        board = None
        if ident and ident.model:
            lo = ident.model['lowest_note']
            board = (lo, lo + ident.model['keys'] - 1)
        self.zone_map.draw(self.model.active_zones, board, self.activity.notes)

    def _monitor_tab(self):
        t = self._tab()
        row = ttk.Frame(t)
        row.pack(fill='x')
        self.show_sysex = tk.IntVar()
        ttk.Checkbutton(row, text='Show SysEx traffic', variable=self.show_sysex).pack(side='left')
        ttk.Button(row, text='Clear', command=lambda: self.monitor.delete('1.0', 'end')).pack(side='right')
        self.monitor = tk.Text(t, bg=LCD_BG, fg=LCD_FG, font=('TkFixedFont', 10), height=24, insertbackground=LCD_FG)
        self.monitor.pack(fill='both', expand=True, pady=6)
        self.sim_box = ttk.LabelFrame(t, text='Simulated front panel (only with a simulated Xboard)', padding=6)
        self.sim_box.pack(fill='x')
        self.sim_ctrl = ttk.Combobox(self.sim_box, state='readonly', values=[it['label'] for it in P.ControllerRecord.ITEMS], width=18)
        self.sim_ctrl.current(0)
        self.sim_ctrl.pack(side='left')
        self.sim_scale = ttk.Scale(self.sim_box, from_=0, to=127, command=self._sim_move)
        self.sim_scale.pack(side='left', fill='x', expand=True, padx=8)
        ttk.Button(self.sim_box, text='Play C4', command=lambda: self.sim and self.sim.play_note(60)).pack(side='left')
        return t

    def _menus(self):
        m = tk.Menu(self.root)
        f = tk.Menu(m, tearoff=False)
        f.add_command(label='Open patch / bank / JSON...', command=self.open_file, accelerator='Ctrl+O')
        f.add_command(label='Save patch (.xbp)...', command=self.save_patch)
        f.add_command(label='Save bank (.xbb)...', command=self.save_bank, accelerator='Ctrl+S')
        f.add_command(label='Export bank as JSON...', command=lambda: self.save_json('bank'))
        f.add_command(label='Export patch as JSON...', command=lambda: self.save_json('patch'))
        f.add_separator()
        f.add_command(label='Quit', command=self.quit)
        m.add_cascade(label='File', menu=f)
        e = tk.Menu(m, tearoff=False)
        e.add_command(label='Restore Pitch Wheel', command=self.model.restore_pitch_wheel)
        m.add_cascade(label='Edit', menu=e)
        d = tk.Menu(m, tearoff=False)
        d.add_command(label='Rescan MIDI ports', command=self.reload_devices)
        d.add_command(label='Refresh from Xboard', command=self.model.refresh)
        m.add_cascade(label='Device', menu=d)
        h = tk.Menu(m, tearoff=False)
        h.add_command(label='About', command=self.about)
        m.add_cascade(label='Help', menu=h)
        self.root.config(menu=m)
        self.root.bind_all('<Control-o>', lambda e: self.open_file())
        self.root.bind_all('<Control-s>', lambda e: self.save_bank())

    # ------------------------------------------------------------------ device
    def reload_devices(self):
        self.choices, err = device_choices()
        self.device_box.configure(values=[c.label for c in self.choices])
        if self.choices:
            self.device_box.current(0)
        if err:
            self.status(err)

    def toggle_connect(self):
        if self.model.connected:
            self.model.disconnect()
            self.sim = None
            return
        idx = self.device_box.current()
        if idx < 0:
            return
        choice = self.choices[idx]
        try:
            client, self.sim = open_device(choice)
        except Exception as exc:
            messagebox.showwarning(APP_TITLE, 'Could not open %s:\n%s' % (choice.label, exc))
            return
        client.log = lambda d, b: self.events.put(('sysex', (d, b)))
        self.model.connect(client)

    def _sim_move(self, value):
        if self.sim:
            idx = self.sim_ctrl.current()
            v = int(float(value))
            mode = self.sim.active_patch.controllers[idx].mode
            self.sim.move_controller(idx, v * 129 if P.controller_is_14bit(mode) else v)

    # ------------------------------------------------------------------ events
    def _poll(self):
        try:
            while True:
                self.on_event(*self.events.get_nowait())
        except queue.Empty:
            pass
        self.root.after(30, self._poll)

    def on_event(self, event, payload):
        if event in ('state', 'active', 'bank'):
            self.refresh_all()
        elif event == 'modified':
            self.led.configure(foreground=LED_ON if payload else LED_OFF)
        elif event == 'status':
            self.status(payload)
        elif event == 'error':
            self.status('Error: %s' % payload)
            self.monitor.insert('end', '! %s\n' % payload)
        elif event == 'progress':
            i, n, text = payload
            self.progress.pack(side='right')
            self.progress.configure(maximum=n, value=i)
            self.status(text)
            if i >= n:
                self.root.after(600, self.progress.pack_forget)
        elif event == 'connected':
            self.activity.reset()
            self.connect_btn.configure(text='Disconnect' if payload else 'Connect')
            if payload:
                self.root.title('%s - %s' % (APP_TITLE, payload.model['name'] if payload.model else 'Xboard'))
            self._draw_zones()
        elif event == 'midi':
            self._log('<- ' + describe_midi(payload))
            if self.activity.feed(self.model.active_patch, payload) == 'note':
                self.zone_map.set_held(self.activity.notes)
        elif event == 'sysex':
            d, data = payload
            if self.show_sysex.get():
                self._log('%s %s' % ('->' if d == 'out' else '<-', describe_midi(data)))

    def _log(self, line):
        self.monitor.insert('end', line + '\n')
        self.monitor.see('end')

    def refresh_all(self):
        self.updating = True
        try:
            for b in self.binders:
                b.refresh()
            self.bank_name.refresh()
            tv = self.patch_list
            for i, name in enumerate(self.model.patch_names()):
                iid, values, tags = str(i + 1), (i + 1, name.rstrip()), ('odd' if i % 2 else 'even',)
                if tv.exists(iid):
                    tv.item(iid, values=values, tags=tags)
                else:
                    tv.insert('', 'end', iid=iid, values=values, tags=tags)
            current = str(self.model.current)
            if tv.selection() != (current,):
                tv.selection_set(current)
            tv.focus(current)           # Up/Down move from the focus row, not from the selection
            tv.see(current)
            self.lcd.configure(text='%02d' % self.model.current)
            self.led.configure(foreground=LED_ON if self.model.modified else LED_OFF)
            self._draw_curves()
            self._draw_zones()
        finally:
            self.updating = False

    def _patch_tree(self, parent) -> ttk.Treeview:
        """The patch list drawn the way the platform draws a list: the system font, roomy rows, alternating row
        colours where the platform uses them (macOS), the number in a column of its own, and the selection in the
        accent colour while the list has focus, grey when not. The dark look keeps the blue display."""
        pal, st = self.palette, ttk.Style(self.root)
        dark = pal['theme'] == 'dark'
        font = tkfont.nametofont('TkFixedFont' if dark else 'TkDefaultFont')
        st.configure('Patches.Treeview', font=font, rowheight=font.metrics('linespace') + 6,
                     background=LCD_BG if dark else pal['field'], fieldbackground=LCD_BG if dark else pal['field'],
                     foreground=LCD_FG if dark else pal['text'])
        st.map('Patches.Treeview',
               background=[('selected', 'focus', pal['select_bg']), ('selected', pal['idle_bg'])],
               foreground=[('selected', 'focus', pal['select_fg']), ('selected', pal['idle_fg'])])
        tv = ttk.Treeview(parent, style='Patches.Treeview', columns=('num', 'name'), show=(), selectmode='browse',
                          height=P.NUM_PATCHES)
        tv.column('num', width=30, minwidth=30, anchor='e', stretch=False)
        tv.column('name', width=170, anchor='w')
        tv.tag_configure('even', background=LCD_BG if dark else pal['field'])
        tv.tag_configure('odd', background=pal['alt'])
        return tv

    def _patch_selected(self, _e=None):
        if self.updating:
            return
        sel = self.patch_list.selection()
        if not sel:
            return
        n = int(sel[0])
        if n == self.model.current:
            return
        if self.model.modified and not self.model.auto_store:
            r = messagebox.askyesnocancel(APP_TITLE, 'The current patch is modified. Do you wish to store it before continuing?')
            if r is None:
                self.refresh_all()
                return
            if r:
                self.model.store()
        self.model.select_patch(n)

    def _move(self, delta):
        sel = self.patch_list.selection()
        if not sel:
            return
        a, b = int(sel[0]), int(sel[0]) + delta
        if 1 <= b <= P.NUM_PATCHES:
            self.model.swap_patches(a, b)

    def status(self, text):
        self.status_var.set(str(text))

    # ------------------------------------------------------------------ files
    def open_file(self):
        path = filedialog.askopenfilename(filetypes=[('Xboard files', '*.xbp *.xbb *.json'), ('All files', '*')])
        if not path:
            return
        try:
            kind = self.model.load_file(path, send_bank=False)
            if kind == 'bank' and self.model.client and messagebox.askyesno(APP_TITLE, 'Write this bank to the Xboard now? This replaces all 16 stored patches.'):
                bf = self.model.state.to_bank_file()
                self.model.submit(lambda: self.model.client.write_bank(bf, progress=lambda i, n, w: self.model.emit('progress', (i, n, 'Writing ' + w))))
        except Exception as exc:
            messagebox.showwarning(APP_TITLE, str(exc))

    def save_patch(self):
        path = filedialog.asksaveasfilename(defaultextension='.xbp', initialfile=self.model.active_patch.name.strip() + '.xbp',
                                            filetypes=[('Patch', '*.xbp')])
        if path:
            self.model.save_patch_file(path)

    def save_bank(self):
        path = filedialog.asksaveasfilename(defaultextension='.xbb', initialfile=self.model.state.bank.name.strip() + '.xbb',
                                            filetypes=[('Bank', '*.xbb')])
        if path:
            self.model.save_bank_file(path)

    def save_json(self, what):
        path = filedialog.asksaveasfilename(defaultextension='.json', initialfile=what + '.json', filetypes=[('JSON', '*.json')])
        if path:
            self.model.save_json(path, what)

    def about(self):
        c = self.model.client
        ident = c.identity if c else None
        messagebox.showinfo(APP_TITLE, 'Xboard Revival - an open re-implementation of E-MU Xboard Control 1.0.1\n'
                            'Protocol spec %s\n\nDevice: %s\nDevice ID: %s\nFirmware: %s' % (
                                P.SPEC_VERSION, ident.model['name'] if ident and ident.model else '-',
                                ident.device_id if ident else '-', ident.firmware_text if ident else '-'))

    def quit(self):
        if self.model.modified and self.model.connected:
            r = messagebox.askyesnocancel(APP_TITLE, 'The current patch is modified. Store it before quitting?')
            if r is None:
                return
            if r:
                self.model.store()
        self.model.wait_idle(3)
        self.model.shutdown()
        self.root.destroy()


def main(argv=None):
    ap = argparse.ArgumentParser(description='tkinter editor for the E-MU Xboard')
    ap.add_argument('--sim', action='store_true', help='connect to a simulated Xboard 61 on start')
    ap.add_argument('--theme', default='auto',
                    help="'auto' (the platform's native look; clam on Linux), 'dark', or any ttk theme name")
    args = ap.parse_args(argv)
    root = tk.Tk()
    app = App(root, EditorModel(), theme=args.theme)
    if args.sim:
        for i, c in enumerate(app.choices):
            if c.kind == 'sim' and c.model == 'xboard61':
                app.device_box.current(i)
        app.toggle_connect()
    root.mainloop()


if __name__ == '__main__':
    sys.exit(main())
