"""End-to-end tests: client + editor model against the simulated Xboard over an
asynchronous in-process MIDI loopback (no hardware or MIDI drivers needed)."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from xboard import protocol as P  # noqa: E402
from xboard.client import XboardClient, XboardNak, XboardTimeout  # noqa: E402
from xboard.editor import EditorModel, controller_labels, controller_value_field  # noqa: E402
from xboard.simulator import SimulatedXboard  # noqa: E402
from xboard.transport import SysexAssembler, loopback_pair  # noqa: E402


def rig(model='xboard61', device_id=3):
    host, dev = loopback_pair(threaded=True)
    sim = SimulatedXboard(model=model, device_id=device_id).attach(dev)
    client = XboardClient(host, timeout=1.0)
    return sim, client


class ClientTests(unittest.TestCase):
    def test_identity_all_models(self):
        for mid, keys in (('xboard25', 25), ('xboard49', 49), ('xboard61', 61)):
            sim, client = rig(mid, device_id=9)
            ident = client.identify()
            self.assertEqual(ident.model['id'], mid)
            self.assertEqual(ident.model['keys'], keys)
            self.assertEqual(ident.device_id, 9)
            self.assertEqual(client.device_id, 9)

    def test_request_and_transfer(self):
        sim, client = rig()
        client.identify()
        p = client.request_patch(5)
        self.assertEqual(p, sim.patches[4])
        p.name = 'Strings'
        p.controllers[0].cc = 74
        client.send_patch(5, p)
        self.assertEqual(sim.patches[4].name, 'Strings')
        self.assertEqual(sim.patches[4].controllers[0].cc, 74)
        z = client.request_zones(0)
        z.zones_enable = 1
        z.zones[1].low_note = 60
        client.send_zones(0, z)
        self.assertEqual(sim.active_zones.zones[1].low_note, 60)
        b = client.request_bank_settings()
        b.name = 'Live Set'
        b.current_patch = 7
        client.send_bank_settings(b)
        self.assertEqual(sim.bank.name, 'Live Set')
        self.assertEqual(sim.active_patch, sim.patches[6])   # simulator recalls the selected patch

    def test_read_all_and_write_bank(self):
        sim, client = rig()
        client.identify()
        sim.patches[15].name = 'Last One'
        st = client.read_all()
        self.assertEqual(st.patches[15].name, 'Last One')
        self.assertEqual(st.bank, sim.bank)
        bf = st.to_bank_file()
        bf.patches[0].name = 'First'
        bf.bank.name = 'Uploaded'
        client.write_bank(bf)
        self.assertEqual(sim.patches[0].name, 'First')
        self.assertEqual(sim.bank.name, 'Uploaded')

    def test_nak_and_timeout(self):
        sim, client = rig()
        client.identify()
        # a message the device rejects (reserved byte != 0) -> NAK
        bad = bytearray(P.encode_patch_request(client.device_id, 1))
        bad[6] = 1
        with self.assertRaises(XboardNak):
            client._transact(bytes(bad), client._expect(P.Command.PATCH_TRANSFER, 1), 'bad')
        sim.drop_replies = True
        client.timeout = 0.2
        t0 = time.monotonic()
        with self.assertRaises(XboardTimeout):
            client.request_patch(1)
        self.assertLess(time.monotonic() - t0, 2.0)

    def test_device_id_filtering(self):
        sim, client = rig(device_id=4)
        client.device_id = 5          # talking to the wrong id: device must ignore us
        client.timeout = 0.2
        with self.assertRaises(XboardTimeout):
            client.request_bank_settings()
        client.device_id = P.BROADCAST_DEVICE_ID
        self.assertEqual(client.request_bank_settings(), sim.bank)


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sim, self.client = rig()
        self.ed = EditorModel(backup_dir=os.path.join(self.tmp, 'backups'))
        self.events = []
        self.ed.subscribe(lambda e, p: self.events.append(e))
        self.ed.connect(self.client)
        self.ed.wait_idle()

    def tearDown(self):
        self.ed.shutdown()

    def test_connect_reads_device_and_backs_up(self):
        self.assertIn('connected', self.events)
        self.assertEqual(self.ed.patch_names()[2], 'Patch 03')
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, 'backups'))), 1)

    def test_live_edit_is_sent_and_coalesced(self):
        before = len(self.sim.received)
        for v in range(0, 128):
            self.ed.active_patch.controllers[3].value = v
        self.ed.wait_idle()
        self.assertEqual(self.sim.active_patch.controllers[3].value, 127)
        self.assertLess(len(self.sim.received) - before, 128)   # coalesced, not 128 transfers
        self.assertTrue(self.ed.modified)

    def test_store_revert_select(self):
        self.ed.active_patch.name = 'Edited'
        self.ed.store()
        self.ed.wait_idle()
        self.assertEqual(self.sim.patches[0].name, 'Edited')
        self.assertFalse(self.ed.modified)
        self.ed.active_patch.octave = 6
        self.ed.revert()
        self.ed.wait_idle()
        self.assertEqual(self.sim.active_patch.octave, self.ed.stored_patch.octave)
        self.ed.select_patch(4)
        self.ed.wait_idle()
        self.assertEqual(self.sim.bank.current_patch, 4)
        self.assertEqual(self.sim.active_patch.name, 'Patch 04')
        self.ed.swap_patches(4, 5)
        self.ed.wait_idle()
        self.assertEqual(self.sim.patches[3].name, 'Patch 05')
        self.assertEqual(self.ed.current, 5)

    def test_files_roundtrip(self):
        bank_path = os.path.join(self.tmp, 'bank.xbb')
        patch_path = os.path.join(self.tmp, 'p.xbp')
        json_path = os.path.join(self.tmp, 'bank.json')
        self.ed.active_patch.name = 'For File'
        self.ed.save_patch_file(patch_path)
        self.ed.store(9)
        self.ed.save_bank_file(bank_path)
        self.ed.save_json(json_path)
        self.ed.wait_idle()
        # .xbp = 361 + 73 bytes, .xbb = 25 + 16*361 + 16*73 bytes, all device id 0x7F location 0
        self.assertEqual(os.path.getsize(patch_path), 361 + 73)
        self.assertEqual(os.path.getsize(bank_path), 25 + 16 * (361 + 73))
        with open(bank_path, 'rb') as fh:
            bf = P.read_file(fh.read())
        self.assertIsInstance(bf, P.BankFile)
        self.assertEqual(bf.patches[8].name, 'For File')
        sim2, client2 = rig()
        ed2 = EditorModel(backup_dir='')
        ed2.connect(client2)
        ed2.wait_idle()
        self.assertEqual(ed2.load_file(bank_path), 'bank')
        ed2.wait_idle()
        self.assertEqual(sim2.patches[8].name, 'For File')
        self.assertEqual(ed2.load_file(json_path), 'bank')
        self.assertEqual(ed2.load_file(patch_path), 'patch')
        ed2.wait_idle()
        self.assertEqual(sim2.active_patch.name, 'For File')
        ed2.shutdown()


class HelperTests(unittest.TestCase):
    def test_display_conversions(self):
        p = P.PatchImage()
        f = p.field('octave')
        self.assertEqual(f.to_display(4), '0')
        self.assertEqual(f.from_display('-4'), 0)
        self.assertEqual(p.field('semitone').to_display(64), '0')
        self.assertEqual(P.note_name(60), 'C4')
        self.assertEqual(P.parse_note('C#3'), 49)
        self.assertEqual(p.field('velocity_curve').to_display(0), 'Linear')
        self.assertEqual(p.controllers[0].field('mode').from_display('NRPN'), P.ControllerMode.NRPN)

    def test_controller_messages(self):
        p = P.PatchImage()
        p.per_control_channels = 1
        k = p.controllers[0]
        self.assertEqual(P.controller_messages(p, 0, 100), [bytes([0xB4, 21, 100])])
        k.mode = P.ControllerMode.NRPN
        k.cc, k.value = 1, 2
        self.assertEqual(P.controller_messages(p, 0, 300)[0], bytes([0xB4, 99, 1]))
        self.assertEqual(controller_labels(k.mode), ('L', 'M'))
        k.mode = P.ControllerMode.MIDI_3D
        self.assertEqual(controller_value_field(k).name, 'value14')
        pw = p.controller_by_key('pitch_wheel')
        self.assertEqual(P.controller_messages(p, pw.index, 8192), [bytes([0xE7, 0, 64])])

    def test_assembler_and_split(self):
        got = []
        a = SysexAssembler(got.append)
        msg = P.encode_ack(1)
        a.feed(msg[:3]); a.feed(bytes([0xF8])); a.feed(msg[3:])
        a.feed(bytes([0x90, 60, 100]))
        self.assertEqual(got, [bytes([0xF8]), msg, bytes([0x90, 60, 100])])
        self.assertEqual(P.split_sysex(b'\x00' + msg + b'\x90' + msg), [msg, msg])

    def test_invalid_values_rejected(self):
        p = P.PatchImage()
        with self.assertRaises(ValueError):
            p.basic_channel = 16
        with self.assertRaises(ValueError):
            p.name = 'bad*name'
        with self.assertRaises(ValueError):
            p.controllers[0].mode = 3
        z = P.ZonesImage()
        z.zones[0].transpose = 255
        self.assertEqual(z.to_bytes()[11:13], bytes([127, 1]))
        p.note_latch_low, p.note_latch_high = 70, 60
        self.assertTrue(any('note_latch_low' in s for s in p.lint()))
        self.assertTrue(p.is_valid())          # firmware does not check low<=high


if __name__ == '__main__':
    unittest.main()
