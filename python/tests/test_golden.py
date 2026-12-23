"""Check the generated Python library against golden vectors: reference results
taken from the original E-MU Xboard Control editor."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from xboard import protocol as P  # noqa: E402

GOLDEN = json.load(open(os.path.join(HERE, '..', '..', 'tests', 'golden_vectors.json')))
CLASSES = {'patch': P.PatchImage, 'zones': P.ZonesImage, 'bank': P.BankImage}


class FactoryImages(unittest.TestCase):
    def test_factory(self):
        for name, cls in CLASSES.items():
            self.assertEqual(cls().to_bytes().hex(), GOLDEN['factory'][name], name)
            self.assertTrue(cls().is_valid(), name)


class ParameterEdits(unittest.TestCase):
    """Every edit sequence must produce exactly the bytes the original editor produced."""

    def test_edits(self):
        for n, vec in enumerate(GOLDEN['edits']):
            imgs = {k: cls() for k, cls in CLASSES.items()}
            for op in vec['ops']:
                target = imgs[op['image']]
                if op['group']:
                    target = getattr(target, op['group'])[op['index']]
                setattr(target, op['field'], op['value'])
            for k in CLASSES:
                self.assertEqual(imgs[k].to_bytes().hex(), vec[k], 'vector %d image %s ops %s' % (n, k, vec['ops']))

    def test_readback(self):
        for vec in GOLDEN['edits'][:200]:
            imgs = {k: cls(bytes.fromhex(vec[k])) for k, cls in CLASSES.items()}
            op = vec['ops'][-1]
            target = imgs[op['image']]
            if op['group']:
                target = getattr(target, op['group'])[op['index']]
            want = op['value'].rstrip(' ') if isinstance(op['value'], str) else op['value']
            self.assertEqual(getattr(target, op['field']), want)


class Validation(unittest.TestCase):
    """validate() must agree with the original editor's validity verdicts."""

    def test_validation(self):
        for vec in GOLDEN['validation']:
            img = CLASSES[vec['image']](bytes.fromhex(vec['hex']))
            self.assertEqual(img.is_valid(), vec['valid'], '%s %s %s' % (vec['image'], vec['hex'], img.validate()))


class SysexGeneration(unittest.TestCase):
    """encode_* must produce the bytes of the original editor's messages."""

    def test_generate(self):
        for vec in GOLDEN['sysex_generate']:
            name = vec['message']
            info = P.MESSAGES_BY_NAME[name]
            kw = {}
            if info['locationOffset'] is not None:
                kw['location'] = vec['location']
            if info['reasonOffset'] is not None:
                kw['reason'] = vec['reason']
            if info['image'] is not None:
                kw['image'] = CLASSES[info['image']](bytes.fromhex(vec['image']))
            out = getattr(P, 'encode_' + name)(vec['device_id'], **kw)
            self.assertEqual(out.hex(), vec['bytes'], name)
            msg = P.decode(out)
            self.assertEqual(msg.command, info['command'])
            self.assertEqual(msg.encode(), out)


class SysexEvaluation(unittest.TestCase):
    """evaluate() must classify messages exactly like the original editor."""

    def test_evaluate(self):
        for vec in GOLDEN['sysex_evaluate']:
            data = bytes.fromhex(vec['bytes'])
            ev = P.evaluate(data, vec['expected_device_id'])
            info = P.MESSAGES.get(data[5])
            if vec['status'] >= 3 and info and len(data) < info['length']:
                # Intentional deviation: the original reads past the end of a
                # truncated message; this library reports MALFORMED instead.
                self.assertEqual(ev.status, P.Status.MALFORMED, vec)
                continue
            self.assertEqual(int(ev.status), vec['status'], vec)
            if vec['status'] >= 3:
                self.assertEqual(ev.command, vec['command'], vec)


if __name__ == '__main__':
    unittest.main()
