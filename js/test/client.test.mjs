// Client + editor model against the JS simulated Xboard over an async loopback.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as P from '../xboard-protocol.mjs';
import { EditorModel, SimulatedXboard, XboardClient, XboardNak, XboardTimeout, loopbackPair, describeMidi, controllerLabels } from '../xboard-client.mjs';

function rig(model = 'xboard61', deviceId = 2) {
  const [host, dev] = loopbackPair();
  const sim = new SimulatedXboard({ model, deviceId }).attach(dev);
  return { sim, client: new XboardClient(host, { timeout: 300 }) };
}

test('identity, request, transfer', async () => {
  const { sim, client } = rig('xboard49', 7);
  const id = await client.identify();
  assert.equal(id.model.name, 'Xboard 49');
  assert.equal(client.deviceId, 7);
  const p = await client.requestPatch(3);
  assert.ok(p.equals(sim.patches[2]));
  p.controllers[5].cc = 11;
  await client.sendPatch(3, p);
  assert.equal(sim.patches[2].controllers[5].cc, 11);
  const st = await client.readAll();
  assert.equal(st.patches.length, 16);
});

test('NAK and timeout', async () => {
  const { sim, client } = rig();
  await client.identify();
  const bad = P.encodePatchRequest(client.deviceId, 1); bad[6] = 1;
  await assert.rejects(client._transact(bad, client._expect(P.Command.PATCH_TRANSFER, 1), 'bad'), XboardNak);
  sim.transport = null;
  await assert.rejects(client.requestPatch(1), XboardTimeout);
});

test('editor: live edits, store, select, files', async () => {
  const { sim, client } = rig();
  const ed = new EditorModel();
  await ed.connect(client);
  for (let v = 0; v < 128; v++) ed.activePatch.controllers[0].value = v;
  await ed.idle();
  assert.equal(sim.activePatch.controllers[0].value, 127);
  ed.activePatch.name = 'Web Edit';
  ed.store();
  await ed.idle();
  assert.equal(sim.patches[0].name, 'Web Edit');
  ed.selectPatch(12);
  await ed.idle();
  assert.equal(sim.bank.currentPatch, 12);
  const bytes = ed.bankFileBytes();
  assert.equal(bytes.length, 25 + 16 * (361 + 73));
  const json = JSON.parse(JSON.stringify(ed.toJson()));
  const ed2 = new EditorModel();
  assert.equal(ed2.loadJson(json), 'bank');
  assert.equal(ed2.state.patches[0].name, 'Web Edit');
  assert.equal(ed2.loadFileBytes(bytes, 'b.xbb'), 'bank');
  assert.equal(ed2.loadFileBytes(ed.patchFileBytes(), 'p.xbp'), 'patch');
});

test('helpers', () => {
  assert.equal(controllerLabels(P.ControllerMode.NRPN)[0], 'L');
  assert.match(describeMidi(Uint8Array.from([0xb0, 1, 64])), /Mod Wheel/);
  assert.match(describeMidi(P.encodeAck(0)), /ack/);
});
