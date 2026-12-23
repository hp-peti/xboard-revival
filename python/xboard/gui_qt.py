"""PySide6 editor for the E-MU Xboard 25/49/61.

Run:  python -m xboard.gui_qt            (or apps/xboard_qt.py)
      python -m xboard.gui_qt --sim       (start with a simulated Xboard 61)

The window is rendered from the toolkit-neutral layout in :mod:`xboard.ui.layout` by
:class:`xboard.qt.render.Renderer`. This module adds only what is Qt-specific: the window shell,
menus, dialogs and the few ``custom`` widgets (device picker, patch list, velocity curves, zone map,
MIDI monitor, simulated front panel).
"""
from __future__ import annotations

import argparse
import sys
from typing import Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QScrollArea, QTabWidget, QVBoxLayout, QWidget)

from . import protocol as P
from .editor import EditorModel, velocity_curve_points
from .qt.render import Renderer
from .qt.style import apply_theme
from .qt.widgets import Button, Combo, CurveButton, KnobField, Piano, ZoneMap
from .ui.layout import XBOARD_LAYOUT, expand
from .ui.theme import THEME
from .ui.viewmodel import ViewModel
from .ui_common import APP_TITLE, describe_midi, device_choices, open_device

ZONE_TOKENS = ['zone0', 'zone1', 'zone2', 'zone3']
STATUS_INSET = 14       # px kept clear at each end of the status bar (rounded window corners)


class Bridge(QObject):
    """Marshals EditorModel events (worker thread) onto the Qt GUI thread."""
    event = Signal(str, object)


class MainWindow(QMainWindow):
    def __init__(self, model: EditorModel, layout: Optional[dict] = None):
        super().__init__()
        self.model = model
        self.vm = ViewModel(model)
        self.doc = expand(layout or XBOARD_LAYOUT)
        self.sim = None
        self.bridge = Bridge()
        self.bridge.event.connect(self.on_event, Qt.QueuedConnection)
        model.subscribe(lambda e, p: self.bridge.event.emit(e, p))
        actions = dict(self.vm.actions)
        actions.update(connect=self.toggle_connect, rescan=self.reload_devices, open_file=self.open_file,
                       save_patch=self.save_patch, save_bank=self.save_bank,
                       export_patch_json=lambda: self.save_json('patch'),
                       export_bank_json=lambda: self.save_json('bank'), quit=self.close, about=self.about)
        customs = {'device_picker': self._device_picker, 'patch_list': self._patch_list,
                   'velocity_curves': self._velocity_curves, 'zone_map': self._zone_map,
                   'midi_monitor': self._midi_monitor, 'sim_panel': self._sim_panel}
        self.ui = Renderer(self.vm, actions, customs, self.status)
        self.setWindowTitle(APP_TITLE)
        self.resize(1400, 900)
        self._build()
        self.ui.refresh()
        self.anim = QTimer(self, interval=40, timeout=self.ui.refresh_live)
        self.anim.start()

    # ------------------------------------------------------------------ shell
    def _build(self):
        root = QWidget()
        root.setObjectName('root')
        v = QVBoxLayout(root)
        v.setContentsMargins(14, 10, 14, 4)
        v.setSpacing(10)
        v.addWidget(self.ui.build(self.doc['header']))
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.ui.build(self.doc['sidebar']))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for pg in self.doc['pages']:
            w = self.ui.build(pg)
            if pg.get('scroll', True):
                s = QScrollArea()
                s.setWidget(w)
                s.setWidgetResizable(True)
                s.setFrameShape(QFrame.NoFrame)
                w = s
            self.tabs.addTab(w, pg['title'])
        body.addWidget(self.tabs, 1)
        v.addLayout(body, 1)
        self.setCentralWidget(root)
        # Messages go in a label: QStatusBar draws its own messages 6 px from the edge, where the rounded bottom
        # corners of macOS (and Windows 11) windows cut them off. The margins keep the label and progress clear.
        self.status_label = QLabel()
        self.status_timer = QTimer(self)
        self.status_timer.setSingleShot(True)
        self.status_timer.timeout.connect(self.status_label.clear)
        self.statusBar().addWidget(self.status_label, 1)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().setContentsMargins(STATUS_INSET, 0, STATUS_INSET, 0)
        self._menus()
        self.store_btn = self.ui.find('action:store')[0]
        self.patch_lcd = self.ui.find('@patch_number')[0]

    def _menus(self):
        mb = self.menuBar()
        for menu in self.doc.get('menus', []):
            m = mb.addMenu(menu['title'])
            for item in menu['items']:
                if item == '-':
                    m.addSeparator()
                    continue
                a = QAction(item['text'], self)
                a.triggered.connect(lambda _=False, name=item['action']: self.ui.run(name))
                sc = item.get('shortcut')
                if sc:
                    std = getattr(QKeySequence.StandardKey, sc, None)
                    a.setShortcut(QKeySequence(std) if std is not None else QKeySequence(sc))
                if item['action'] == 'about':
                    a.setMenuRole(QAction.AboutRole)
                elif item['action'] == 'quit':
                    a.setMenuRole(QAction.QuitRole)
                m.addAction(a)

    # ------------------------------------------------------------------ custom widgets
    def _device_picker(self, node):
        self.device_combo = Combo()
        self.device_combo.setMinimumWidth(250)
        self.reload_devices()
        return self.device_combo, None, False

    def _patch_list(self, node):
        lst = QListWidget()
        lst.setObjectName('patchList')
        lst.currentRowChanged.connect(self._patch_row_changed)    # mouse and arrow keys alike
        self.patch_list = lst
        shown = {'names': None}

        def update():
            names = ['%02d  %s' % (i + 1, n.rstrip()) for i, n in enumerate(self.model.patch_names())]
            lst.blockSignals(True)
            if names != shown['names']:
                lst.clear()
                for t in names:
                    lst.addItem(QListWidgetItem(t))
                shown['names'] = names
            lst.setCurrentRow(self.model.current - 1)
            lst.blockSignals(False)
        return lst, update, False

    def _velocity_curves(self, node):
        b = self.vm.binding(node['path'])
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(10)
        self.curve_group = QButtonGroup(w)
        for c, name in sorted(P.ENUMS['velocity_curve'].items()):
            btn = CurveButton(c, name, velocity_curve_points(c))
            self.curve_group.addButton(btn, c)
            g.addWidget(btn, c // 4, c % 4)
        self.curve_group.idClicked.connect(lambda c: self.ui.write(b, c))

        def update():
            btn = self.curve_group.button(b.get())
            if btn is not None:
                btn.setChecked(True)
        return w, update, False

    def _board(self):
        ident = self.model.client.identity if self.model.client else None
        if ident and ident.model:
            lo = ident.model['lowest_note']
            return lo, lo + ident.model['keys'] - 1
        return None

    def _zone_map(self, node):
        self.zone_map = ZoneMap(lambda: self.model.active_zones, [THEME[t] for t in ZONE_TOKENS])
        return self.zone_map, lambda: self.zone_map.sync(self._board(), self.vm.activity.notes), True

    def _midi_monitor(self, node):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        h = QHBoxLayout()
        self.show_sysex = Button('SHOW SYSEX')
        self.show_sysex.setObjectName('toggle')
        self.show_sysex.setCheckable(True)
        self.show_sysex.setToolTip('Also log the editor\'s SysEx traffic with the Xboard')
        clear = Button('Clear')
        h.addWidget(self.show_sysex)
        h.addStretch(1)
        h.addWidget(clear)
        v.addLayout(h)
        self.monitor = QPlainTextEdit()
        self.monitor.setReadOnly(True)
        self.monitor.setMaximumBlockCount(2000)
        self.monitor.setPlaceholderText('Play keys or move controls on the Xboard…')
        clear.clicked.connect(self.monitor.clear)
        v.addWidget(self.monitor, 1)
        return w, None, False

    def _sim_panel(self, node):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        cap = QLabel('TURN A CONTROL')
        cap.setObjectName('caption')
        v.addWidget(cap)
        row = QHBoxLayout()
        self.sim_ctrl = Combo()
        for it in P.ControllerRecord.ITEMS:
            if not it.get('hidden'):
                self.sim_ctrl.addItem(it['label'], it['index'])
        self.sim_knob = KnobField(0, 127, 0, size='l', caption='SENDS')
        self.sim_knob.valueChanged.connect(self._sim_move)
        self.sim_ctrl.currentIndexChanged.connect(lambda _: self._sim_range())
        row.addWidget(self.sim_ctrl, 1)
        row.addWidget(self.sim_knob)
        v.addLayout(row)
        self.sim_ch16 = Button('16-CHANNEL MODE')
        self.sim_ch16.setObjectName('toggle')
        self.sim_ch16.setCheckable(True)
        self.sim_ch16.setToolTip('The Xboard\'s front-panel 16-channel mode: knob n sends the 16-channel CC on channel n')
        self.sim_ch16.toggled.connect(lambda on: setattr(self.sim, 'ch16_mode', on) if self.sim else None)
        v.addWidget(self.sim_ch16)
        cap = QLabel('PLAY')
        cap.setObjectName('caption')
        v.addWidget(cap)
        self.sim_piano = Piano(48, 72, playable=True)
        self.sim_piano.key_height = 64
        self.sim_piano.setMinimumHeight(68)
        self.sim_piano.notePressed.connect(lambda n: self.sim and self.sim.note_on(n))
        self.sim_piano.noteReleased.connect(lambda n: self.sim and self.sim.note_off(n))
        v.addWidget(self.sim_piano)
        note = QLabel('The simulated Xboard sends MIDI like the real one: watch the monitor, the activity LEDs on '
                      'the Controls page and the keyboard map on the Zones page.')
        note.setObjectName('small')
        note.setWordWrap(True)
        v.addWidget(note)

        def update():
            self.sim_piano.set_held(self.vm.activity.notes)
        return w, update, True

    def _sim_range(self):
        if self.sim:
            mode = self.sim.active_patch.controllers[self.sim_ctrl.currentData()].mode
            self.sim_knob.knob.setRange(0, 16383 if P.controller_is_14bit(mode) else 127)

    def _sim_move(self, value):
        if self.sim:
            self.sim.move_controller(self.sim_ctrl.currentData(), value)

    # ------------------------------------------------------------------ device
    def reload_devices(self):
        self.device_combo.clear()
        choices, err = device_choices()
        for c in choices:
            self.device_combo.addItem(c.label, c)
        if err:
            self.status(err)

    def toggle_connect(self):
        if self.model.connected:
            self.model.disconnect()
            self.sim = None
            self.vm.simulated = False
            return
        choice = self.device_combo.currentData()
        if choice is None:
            return
        try:
            client, self.sim = open_device(choice)
        except Exception as exc:
            QMessageBox.warning(self, APP_TITLE, 'Could not open %s:\n%s' % (choice.label, exc))
            return
        if self.sim is not None:
            self.sim.ch16_mode = self.sim_ch16.isChecked()
        client.log = lambda d, b: self.bridge.event.emit('sysex', (d, b))
        self.model.connect(client)

    # ------------------------------------------------------------------ events
    def on_event(self, event, payload):
        if event in ('state', 'active', 'bank', 'modified'):
            self.ui.request_refresh()
        elif event == 'status':
            self.status(payload)
        elif event == 'error':
            self.status('Error: %s' % payload)
            self.monitor.appendPlainText('! %s' % payload)
        elif event == 'progress':
            i, n, text = payload
            self.progress.show()
            self.progress.setRange(0, n)
            self.progress.setValue(i)
            self.status(text)
            if i >= n:
                QTimer.singleShot(600, self.progress.hide)
        elif event == 'connected':
            self.vm.activity.reset()
            self.vm.simulated = self.sim is not None and payload is not None
            name = payload.model['name'] if payload and payload.model else None
            self.setWindowTitle('%s — %s' % (APP_TITLE, name) if name else APP_TITLE)
            if self.vm.simulated and name:
                m = P.model_by_id(next(mm['id'] for mm in P.MODELS if mm['name'] == name))
                self.sim_piano.set_range(m['lowest_note'], m['lowest_note'] + m['keys'] - 1)
                self._sim_range()
            self.ui.request_refresh()
        elif event == 'midi':
            self.vm.activity.feed(self.model.active_patch, payload)
            self.monitor.appendPlainText('←  ' + describe_midi(payload))
            self.ui.refresh_live()
        elif event == 'sysex':
            direction, data = payload
            if self.show_sysex.isChecked():
                self.monitor.appendPlainText('%s  %s' % ('→' if direction == 'out' else '←', describe_midi(data)))

    def refresh_all(self):
        self.ui.refresh()

    def _patch_row_changed(self, row: int):
        if row >= 0:
            self.select_patch(row + 1)

    def select_patch(self, n: int):
        if n == self.model.current:
            return
        if self.model.modified and not self.model.auto_store:
            r = QMessageBox.question(self, APP_TITLE, 'The current patch is modified. Store it before switching?',
                                     QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                self.ui.refresh()
                return
            if r == QMessageBox.Yes:
                self.model.store()
        self.model.select_patch(n)

    def status(self, text):
        self.status_label.setText(str(text))
        self.status_timer.start(8000)

    # ------------------------------------------------------------------ files
    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Open', '', 'Xboard files (*.xbp *.xbb *.json);;All files (*)')
        if not path:
            return
        try:
            kind = self.model.load_file(path, send_bank=False)
            if kind == 'bank' and self.model.client and QMessageBox.question(
                    self, APP_TITLE, 'Write this bank to the Xboard now? This replaces all 16 stored patches.') == QMessageBox.Yes:
                bf = self.model.state.to_bank_file()
                self.model.submit(lambda: self.model.client.write_bank(
                    bf, progress=lambda i, n, w: self.model.emit('progress', (i, n, 'Writing ' + w))))
        except Exception as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))

    def save_patch(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Save patch', self.model.active_patch.name.strip() + '.xbp', 'Patch (*.xbp)')
        if path:
            self.model.save_patch_file(path)

    def save_bank(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Save bank', self.model.state.bank.name.strip() + '.xbb', 'Bank (*.xbb)')
        if path:
            self.model.save_bank_file(path)

    def save_json(self, what):
        path, _ = QFileDialog.getSaveFileName(self, 'Export JSON', what + '.json', 'JSON (*.json)')
        if path:
            self.model.save_json(path, what)

    def about(self):
        c = self.model.client
        ident = c.identity if c else None
        QMessageBox.about(self, APP_TITLE, '<b>Xboard Revival</b> — an open re-implementation of E-MU Xboard Control 1.0.1<br>'
                          'Protocol spec %s<br><br>Device: %s<br>Device ID: %s<br>Firmware: %s' % (
                              P.SPEC_VERSION, ident.model['name'] if ident and ident.model else '–',
                              ident.device_id if ident else '–', ident.firmware_text if ident else '–'))

    def closeEvent(self, ev):  # noqa: N802
        if self.model.modified and self.model.connected:
            r = QMessageBox.question(self, APP_TITLE, 'The current patch is modified. Store it before quitting?',
                                     QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if r == QMessageBox.Cancel:
                ev.ignore()
                return
            if r == QMessageBox.Yes:
                self.model.store()
        self.anim.stop()
        self.model.wait_idle(3)
        self.model.shutdown()
        ev.accept()


def make_app(argv) -> QApplication:
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName('Xboard Revival')
    app.setOrganizationName('xboard-revival')
    apply_theme(app)
    return app


def main(argv=None):
    ap = argparse.ArgumentParser(description='PySide6 editor for the E-MU Xboard')
    ap.add_argument('--sim', action='store_true', help='connect to a simulated Xboard 61 on start')
    ap.add_argument('--screenshot', help=argparse.SUPPRESS)
    args, qt_args = ap.parse_known_args(argv)
    app = make_app([sys.argv[0]] + qt_args)
    win = MainWindow(EditorModel())
    win.show()
    if args.sim or args.screenshot:
        for i in range(win.device_combo.count()):
            d = win.device_combo.itemData(i)
            if d.kind == 'sim' and d.model == 'xboard61':
                win.device_combo.setCurrentIndex(i)
        win.toggle_connect()
    if args.screenshot:
        def shot():
            win.model.wait_idle(5)
            app.processEvents()
            if win.sim:                     # something to look at: a held chord and a knob being turned
                for n in (60, 64, 67):
                    win.sim.note_on(n)
                win.sim.move_controller(2, 90)
            win.model.wait_idle(5)
            app.processEvents()
            for k, pg in enumerate(win.doc['pages']):
                win.tabs.setCurrentIndex(k)
                win.vm.activity.controller_time = {2: win.vm.activity.clock()}
                win.ui.refresh_live()
                app.processEvents()
                win.grab().save('%s-%s.png' % (args.screenshot, pg['id']))
            app.quit()
        QTimer.singleShot(1500, shot)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
