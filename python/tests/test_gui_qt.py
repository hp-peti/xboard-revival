"""Headless interaction test of the PySide6 GUI against the simulated Xboard."""
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
try:
    from PySide6.QtWidgets import QApplication  # noqa: F401 - availability probe
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, 'PySide6 not installed')
class QtGuiTest(unittest.TestCase):
    def setUp(self):
        from xboard.editor import EditorModel
        from xboard.gui_qt import MainWindow, make_app
        self.app = make_app([])
        self.model = EditorModel(backup_dir='')
        self.win = MainWindow(self.model)
        for i in range(self.win.device_combo.count()):
            d = self.win.device_combo.itemData(i)
            if d.kind == 'sim' and d.model == 'xboard49':
                self.win.device_combo.setCurrentIndex(i)
        self.win.toggle_connect()
        self.settle()
        self.sim = self.win.sim

    def tearDown(self):
        self.model.shutdown()
        self.win.anim.stop()
        self.win.deleteLater()
        self.app.processEvents()

    def settle(self):
        for _ in range(3):
            self.model.wait_idle(5)
            self.app.processEvents()

    def one(self, key):
        found = self.win.ui.find(key)
        self.assertEqual(len(found), 1, key)
        return found[0]

    def test_every_custom_widget_is_implemented(self):
        from xboard.ui.layout import all_nodes
        for node in all_nodes(self.win.doc):
            if node['type'] == 'custom':
                self.assertIn(node['widget'], self.win.ui.customs)

    def test_edit_store_select(self):
        from xboard import protocol as P
        win, sim = self.win, self.sim
        self.assertEqual(win.patch_list.count(), 16)
        mode = self.one('patch.controllers.0.mode')
        mode.setCurrentIndex(mode.findData(int(P.ControllerMode.NRPN)))
        self.settle()
        self.assertEqual(sim.active_patch.controllers[0].mode, P.ControllerMode.NRPN)
        cc = self.win.ui.find('patch.controllers.0.cc')[0]      # [knob, 3D-parameter combo]
        self.assertEqual(cc.caption.text(), 'NRPN M')
        cc.commit(99)
        name = self.one('patch.controllers.0.label')
        name.setText('Cutoff')
        name.editingFinished.emit()
        self.settle()
        self.assertEqual(sim.active_patch.controllers[0].cc, 99)
        self.assertEqual(sim.active_patch.controllers[0].label.rstrip(), 'Cutoff')
        self.assertTrue(win.ui.find('@modified')[0].state)
        win.curve_group.button(2).click()
        self.settle()
        self.assertEqual(sim.active_patch.velocity_curve, 2)
        win.store_btn.click()
        self.settle()
        self.assertEqual(sim.patches[0].controllers[0].label.rstrip(), 'Cutoff')
        win.patch_list.setCurrentRow(5)                          # what a click does
        self.settle()
        self.assertEqual(sim.bank.current_patch, 6)
        self.assertEqual(win.patch_lcd.text(), '06')

    def test_patch_list_keyboard(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        win, sim = self.win, self.sim
        win.patch_list.setFocus()
        QTest.keyClick(win.patch_list, Qt.Key_Down)               # moving the selection recalls the patch
        self.settle()
        self.assertEqual(sim.bank.current_patch, 2)
        self.assertEqual(win.patch_lcd.text(), '02')
        for _ in range(3):
            QTest.keyClick(win.patch_list, Qt.Key_Down)
        QTest.keyClick(win.patch_list, Qt.Key_Up)
        self.settle()
        self.assertEqual(sim.bank.current_patch, 4)
        self.assertEqual(win.patch_list.currentRow(), 3)

    def test_patch_list_cancel_keeps_modified_patch(self):
        from unittest import mock
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QMessageBox
        win, sim = self.win, self.sim
        self.one('patch.octave').commit(2)
        self.settle()
        with mock.patch('xboard.gui_qt.QMessageBox.question', return_value=QMessageBox.Cancel) as ask:
            QTest.keyClick(win.patch_list, Qt.Key_Down)
            self.settle()
        ask.assert_called_once()
        self.assertEqual(self.model.current, 1)
        self.assertEqual(win.patch_list.currentRow(), 0)         # the selection goes back to the patch being edited
        self.assertTrue(self.model.modified)

    def test_display_units_and_3d_mode(self):
        from xboard import protocol as P
        octave = self.one('patch.octave')
        self.assertEqual((octave.knob.minimum(), octave.knob.maximum()), (-4, 4))
        octave.commit(-2)
        transpose = self.one('zones.zones.1.transpose')
        transpose.edit.setText('+7')
        transpose.edit.editingFinished.emit()
        low = self.one('zones.zones.1.low_note')
        low.edit.setText('C3')
        low.edit.editingFinished.emit()
        self.settle()
        self.assertEqual(self.sim.active_patch.octave, 2)            # stored 0..8
        self.assertEqual(self.sim.active_zones.zones[1].transpose, 135)   # stored 128 + 7
        self.assertEqual(self.sim.active_zones.zones[1].low_note, 48)
        mode = self.one('patch.controllers.3.mode')
        mode.setCurrentIndex(mode.findData(int(P.ControllerMode.MIDI_3D)))
        self.settle()
        knob, combo = self.win.ui.find('patch.controllers.3.cc')
        self.assertTrue(combo.isVisibleTo(self.win))
        self.assertFalse(knob.isVisibleTo(self.win))
        combo.setCurrentIndex(combo.findData(4))
        self.settle()
        self.assertEqual(self.sim.active_patch.controllers[3].cc, 4)

    def test_monitor_activity_and_16_channel_mode(self):
        win, sim = self.win, self.sim
        win.sim_ctrl.setCurrentIndex(win.sim_ctrl.findData(4))
        win.sim_knob.commit(100)
        self.settle()
        self.assertIn('CC', win.monitor.toPlainText())
        self.assertIs(win.vm.activity.ch16_mode, False)
        self.assertTrue(win.vm.state('activity.controller.4'))
        win.sim_ch16.click()
        self.assertTrue(sim.ch16_mode)
        win.sim_knob.commit(10)
        self.settle()
        self.assertIs(win.vm.activity.ch16_mode, True)
        self.assertEqual(win.ui.find('@ch16_mode')[0].state, True)
        win.sim_piano.notePressed.emit(60)
        self.settle()
        self.assertIn(60, win.zone_map.held)
        win.sim_piano.noteReleased.emit(60)
        self.settle()
        self.assertNotIn(60, win.vm.activity.notes)


if __name__ == '__main__':
    unittest.main()
