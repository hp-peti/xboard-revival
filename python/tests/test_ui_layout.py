"""The toolkit-neutral UI layer: layout expansion, bindings, piano geometry, live-MIDI activity."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from xboard import protocol as P  # noqa: E402
from xboard.editor import EditorModel  # noqa: E402
from xboard.simulator import SimulatedXboard  # noqa: E402
from xboard.ui.activity import Activity  # noqa: E402
from xboard.ui.layout import XBOARD_LAYOUT, all_nodes, expand, iter_nodes  # noqa: E402
from xboard.ui.piano import BLACK_WIDTH, Keyboard, is_black  # noqa: E402
from xboard.ui.viewmodel import ViewModel  # noqa: E402


class LayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = EditorModel(backup_dir='')
        cls.vm = ViewModel(cls.model)
        cls.doc = expand(XBOARD_LAYOUT)

    @classmethod
    def tearDownClass(cls):
        cls.model.shutdown()

    def test_layout_is_plain_json(self):
        self.assertEqual(json.loads(json.dumps(XBOARD_LAYOUT)), XBOARD_LAYOUT)
        self.assertEqual(json.loads(json.dumps(self.doc)), self.doc)

    def test_every_path_condition_and_text_resolves(self):
        fields = 0
        for n in all_nodes(self.doc):
            self.assertNotIn(n['type'], ('repeat', 'use'))
            if n['type'] == 'field':
                fields += 1
                b = self.vm.binding(n['path'])
                b.get()
                self.assertNotIn('{', n['path'])
            for k in ('visible', 'enabled', 'highlight'):
                if k in n:
                    self.vm.test(n[k])
            for k in ('text', 'caption', 'title', 'tooltip'):
                if isinstance(n.get(k), dict):
                    self.vm.text(n[k])
            if n['type'] in ('led', 'readout'):
                self.vm.value(n['ref'])
            if n['type'] == 'button':
                self.assertIsInstance(n['action'], str)
        self.assertGreater(fields, 200)

    def test_repeat_gives_each_strip_its_own_record(self):
        ids = {n.get('id') for n in all_nodes(self.doc)}
        for i in list(range(16)) + [16, 17, 19]:
            self.assertIn('controller.%d' % i, ids)
        for i in range(16):
            self.assertIn('program.%d' % i, ids)
        paths = {n['path'] for n in all_nodes(self.doc) if n['type'] == 'field'}
        self.assertIn('patch.controllers.19.value14', paths)
        self.assertIn('zones.zones.3.post_zone_octave_transpose', paths)

    def test_menu_actions_are_known(self):
        backend_only = {'connect', 'rescan', 'open_file', 'save_patch', 'save_bank', 'export_patch_json',
                        'export_bank_json', 'quit', 'about'}
        for menu in self.doc['menus']:
            for item in menu['items']:
                if item != '-':
                    self.assertIn(item['action'], set(self.vm.actions) | backend_only)

    def test_binding_display_units(self):
        b = self.vm.binding('patch.octave')
        self.assertEqual((b.minimum, b.maximum, b.bipolar), (-4, 4, True))
        b.set(-3)
        self.assertEqual(self.model.active_patch.octave, 1)
        self.assertEqual(b.format(b.get()), '-3')
        ch = self.vm.binding('patch.basic_channel')
        self.assertEqual((ch.minimum, ch.maximum, ch.bipolar), (1, 16, False))
        note = self.vm.binding('zones.zones.0.high_note')
        self.assertEqual(note.parse('C4'), 60)
        self.assertEqual(note.format(60), 'C4')

    def test_conditions_follow_the_controller_mode(self):
        strip = next(n for n in all_nodes(self.doc) if n.get('id') == 'controller.0')
        knob = next(n for n in iter_nodes(strip) if n['type'] == 'field' and n['field'] == 'cc' and n['widget'] == 'knob')
        c = self.model.active_patch.controllers[0]
        c.mode = P.ControllerMode.NRPN
        self.assertEqual(self.vm.text(knob['caption']), 'NRPN M')
        self.assertTrue(self.vm.test(knob['visible']))
        c.mode = P.ControllerMode.MIDI_3D
        self.assertFalse(self.vm.test(knob['visible']))
        c.mode = P.ControllerMode.CC
        self.assertEqual(self.vm.text(knob['caption']), 'CC')


class PianoTest(unittest.TestCase):
    def test_widths_and_black_key_positions(self):
        kb = Keyboard(36, 96)                              # Xboard 61: C2..C7
        self.assertEqual(kb.width, 36)
        self.assertEqual(sum(1 for k in kb.keys if k.black), 25)
        c, cs, d = kb.key(36), kb.key(37), kb.key(38)
        self.assertAlmostEqual(c.width, 1.0)
        self.assertAlmostEqual(cs.width, BLACK_WIDTH)
        self.assertLess(cs.x + cs.width / 2, d.x)              # C# leans towards C
        gs = kb.key(44)
        self.assertAlmostEqual(gs.x + gs.width / 2, 5.0)       # G# centred between G and A
        self.assertEqual(kb.note_at(0.9, 0.3), 37)             # back of the key: the black key
        self.assertEqual(kb.note_at(0.9, 0.9), 36)             # front edge: the white key under it
        self.assertEqual(kb.span(36, 96), (0.0, 36.0))

    def test_range_starts_and_ends_on_white_keys(self):
        kb = Keyboard(37, 70)
        self.assertFalse(is_black(kb.lo))
        self.assertFalse(is_black(kb.hi))


class ActivityTest(unittest.TestCase):
    def test_16_channel_mode_is_inferred_from_knob_traffic(self):
        sim = SimulatedXboard()
        patch = sim.active_patch
        act = Activity()
        self.assertIsNone(act.ch16_mode)
        for m in sim.move_controller(16, 50):                  # mod wheel says nothing about the mode
            act.feed(patch, m)
        self.assertIsNone(act.ch16_mode)
        for m in sim.move_controller(4, 50):
            self.assertEqual(act.feed(patch, m), 'controller')
        self.assertIs(act.ch16_mode, False)
        self.assertTrue(act.recent_controller(4))
        sim.ch16_mode = True
        msgs = sim.move_controller(9, 70)
        self.assertEqual(msgs, [bytes([0xB9, patch.ch16_mode_cc, 70])])
        act.feed(patch, msgs[0])
        self.assertIs(act.ch16_mode, True)
        self.assertTrue(act.recent_controller(9))

    def test_notes(self):
        act = Activity()
        patch = P.PatchImage()
        self.assertEqual(act.feed(patch, bytes([0x90, 60, 100])), 'note')
        self.assertEqual(act.notes, {60: 100})
        act.feed(patch, bytes([0x90, 60, 0]))
        self.assertEqual(act.notes, {})


if __name__ == '__main__':
    unittest.main()
