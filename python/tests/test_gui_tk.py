"""Interaction test of the tkinter GUI against the simulated Xboard (needs a display, e.g. xvfb-run)."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
try:
    import tkinter as tk
    from tkinter import ttk
    HAVE_TK = bool(os.environ.get('DISPLAY')) or sys.platform in ('darwin', 'win32')
except ImportError:  # pragma: no cover
    HAVE_TK = False


@unittest.skipUnless(HAVE_TK, 'tkinter or display not available')
class TkGuiTest(unittest.TestCase):
    def start(self):
        """An App connected to a simulated Xboard 25; returns (root, model, app, settle)."""
        from xboard.editor import EditorModel
        from xboard.gui_tk import App
        root = tk.Tk()
        model = EditorModel(backup_dir='')
        app = App(root, model)
        idx = next(i for i, c in enumerate(app.choices) if c.kind == 'sim' and c.model == 'xboard25')
        app.device_box.current(idx)
        app.toggle_connect()

        def settle():
            for _ in range(3):
                model.wait_idle(5)
                end = time.time() + 0.15
                while time.time() < end:
                    root.update()
        settle()
        return root, model, app, settle

    def test_edit_store_select(self):
        from xboard import protocol as P
        root, model, app, settle = self.start()
        sim = app.sim
        self.assertEqual(len(app.patch_list.get_children()), 16)
        card = app.cards[2]
        card.mode_var.set('3D MIDI')
        card._mode_changed()
        settle()
        self.assertEqual(sim.active_patch.controllers[2].mode, P.ControllerMode.MIDI_3D)
        self.assertEqual(card.val_lab.cget('text'), 'VAL')
        card.p3d_var.set('4 Maximum Distance')
        card.p3d.event_generate('<<ComboboxSelected>>')
        card.value14.var.set('12000')
        card.value14._commit_spin()
        settle()
        self.assertEqual(sim.active_patch.controllers[2].cc, 4)
        self.assertEqual(sim.active_patch.controllers[2].value14, 12000)
        oct_binder = next(b for b in app.binders if getattr(b, 'name', None) == 'octave')
        oct_binder.var.set('-2')
        oct_binder._commit_spin()
        settle()
        self.assertEqual(sim.active_patch.octave, 2)
        app.nb.select(1)          # the curves live on the Keyboard tab; events need a mapped widget
        settle()
        app.curves[7].event_generate('<Button-1>', x=10, y=10)
        settle()
        self.assertEqual(sim.active_patch.velocity_curve, 7)
        app.store_btn.invoke()
        settle()
        self.assertEqual(sim.patches[0].velocity_curve, 7)
        app.patch_list.selection_set('10')
        app._patch_selected()
        settle()
        self.assertEqual(sim.bank.current_patch, 10)
        self.assertEqual(app.lcd.cget('text'), '10')
        app.sim_scale.set(64)
        settle()
        self.assertIn('CC', app.monitor.get('1.0', 'end'))
        if os.environ.get('XBOARD_SCREENSHOT'):
            for k in range(5):
                app.nb.select(k)
                settle()
                os.system('python3 -c "from PIL import ImageGrab; ImageGrab.grab(xdisplay=\\"%s\\").save(\\"%s-%d.png\\")"'
                          % (os.environ['DISPLAY'], os.environ['XBOARD_SCREENSHOT'], k))
        model.shutdown()
        root.destroy()

    def test_zone_map_shows_held_notes(self):
        root, model, app, settle = self.start()
        app.nb.select(3)
        settle()
        cv, zmap = app.zone_canvas, app.zone_map
        items, _ = zmap._keys[60]
        before = cv.itemcget(items[-1], 'fill')
        app.sim.note_on(60)
        settle()
        self.assertIn(60, zmap.held)
        self.assertNotEqual(cv.itemcget(items[-1], 'fill'), before)       # C4 lit in the accent colour
        app.sim.note_off(60)
        settle()
        self.assertEqual(cv.itemcget(items[-1], 'fill'), before)
        model.shutdown()
        root.destroy()

    def test_dark_theme(self):
        from xboard.editor import EditorModel
        from xboard.gui_tk import App, BG
        root = tk.Tk()
        model = EditorModel(backup_dir='')
        app = App(root, model, theme='dark')
        root.update()
        self.assertEqual(app.palette['theme'], 'dark')
        self.assertEqual(app.zone_canvas.cget('background'), BG)
        model.shutdown()
        root.destroy()

    def test_patch_list_keyboard(self):
        root, model, app, settle = self.start()
        lst = app.patch_list
        for key in ('<Key-Down>', '<Key-Down>', '<Key-Down>', '<Key-Up>'):   # each step recalls a patch and refreshes the list
            # run the Treeview class binding itself: a generated key press goes to whichever window
            # the desktop has active, which makes the test flaky while someone uses the machine
            lst.tk.eval(lst.bind_class('Treeview', key).replace('%W', str(lst)))
            settle()
        self.assertEqual(model.current, 3)
        self.assertEqual(app.sim.bank.current_patch, 3)
        self.assertEqual(lst.focus(), '3')
        self.assertEqual(lst.selection(), ('3',))
        pal = app.palette                                       # rows alternate like a native list
        self.assertEqual([lst.item(str(n), 'tags')[0] for n in (1, 2, 3)], ['even', 'odd', 'even'])
        self.assertEqual(str(lst.tag_configure('odd', 'background')), pal['alt'])
        selected = ttk.Style(root).map('Patches.Treeview', 'background')
        self.assertIn(pal['select_bg'], [str(v[-1]) for v in selected])  # accent while focused, grey when not
        self.assertIn(pal['idle_bg'], [str(v[-1]) for v in selected])
        model.shutdown()
        root.destroy()


if __name__ == '__main__':
    unittest.main()
