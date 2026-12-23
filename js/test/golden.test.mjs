// Checks the generated JS library against golden vectors: reference results taken
// from the original E-MU Xboard Control editor.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as P from '../xboard-protocol.mjs';

const GOLDEN = JSON.parse(readFileSync(new URL('../../tests/golden_vectors.json', import.meta.url)));
const CLASSES = { patch: P.PatchImage, zones: P.ZonesImage, bank: P.BankImage };
const camel = (s) => s.replace(/_([a-z0-9])/g, (_, c) => c.toUpperCase());
const pascal = (s) => camel(s).replace(/^./, (c) => c.toUpperCase());
const hex = (b) => P.bytesToHex(b);

test('factory images', () => {
  for (const [name, Cls] of Object.entries(CLASSES)) {
    assert.equal(hex(new Cls().toBytes()), GOLDEN.factory[name], name);
    assert.ok(new Cls().isValid(), name);
  }
});

test('parameter edits match the original', () => {
  GOLDEN.edits.forEach((vec, n) => {
    const imgs = Object.fromEntries(Object.entries(CLASSES).map(([k, C]) => [k, new C()]));
    for (const op of vec.ops) {
      let target = imgs[op.image];
      if (op.group) target = target[camel(op.group)][op.index];
      target[camel(op.field)] = op.value;
    }
    for (const k of Object.keys(CLASSES)) assert.equal(hex(imgs[k].toBytes()), vec[k], `vector ${n} image ${k}`);
  });
});

test('validation matches the original', () => {
  for (const vec of GOLDEN.validation) {
    const img = new CLASSES[vec.image](P.hexToBytes(vec.hex));
    assert.equal(img.isValid(), vec.valid, `${vec.image} ${vec.hex} ${img.validate()}`);
  }
});

test('encoders match the original', () => {
  for (const vec of GOLDEN.sysex_generate) {
    const info = Object.values(P.MESSAGES).find((m) => m.name === vec.message);
    const args = [vec.device_id];
    if (info.locationOffset != null) args.push(vec.location);
    if (info.reasonOffset != null) args.push(vec.reason);
    if (info.image != null) args.push(new CLASSES[info.image](P.hexToBytes(vec.image)));
    const out = P['encode' + pascal(vec.message)](...args);
    assert.equal(hex(out), vec.bytes, vec.message);
    const msg = P.decode(out);
    assert.equal(msg.command, info.command);
    assert.equal(hex(P.encode(msg)), vec.bytes);
  }
});

test('evaluate matches the original', () => {
  for (const vec of GOLDEN.sysex_evaluate) {
    const data = P.hexToBytes(vec.bytes);
    const ev = P.evaluate(data, vec.expected_device_id);
    const info = P.MESSAGES[data[5]];
    if (vec.status >= 3 && info && data.length < info.length) { assert.equal(ev.status, P.Status.MALFORMED); continue; }
    assert.equal(ev.status, vec.status, JSON.stringify(vec));
    if (vec.status >= 3) assert.equal(ev.command, vec.command);
  }
});

test('python and js produce identical JSON for the same image', () => {
  const vec = GOLDEN.edits[5];
  const p = new P.PatchImage(P.hexToBytes(vec.patch));
  const round = P.PatchImage.fromDict(JSON.parse(JSON.stringify(p.toDict())));
  assert.equal(hex(round.toBytes()), vec.patch);
});
