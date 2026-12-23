// Hand-written runtime for the E-MU Xboard web app and Node:
//   transports (Web MIDI, in-process loopback), an async request/response client,
//   a simulated Xboard, and the editor model (mirror of python/xboard/editor.py).
// The protocol itself comes from the generated ./xboard-protocol.mjs.
import * as P from './xboard-protocol.mjs';

// ----------------------------------------------------------------------------- transports

class BaseTransport {
  constructor() { this.handlers = new Set(); this.name = 'transport'; }
  addHandler(fn) { this.handlers.add(fn); return fn; }
  removeHandler(fn) { this.handlers.delete(fn); }
  deliver(data) { for (const fn of [...this.handlers]) { try { fn(data); } catch (e) { console.error(e); } } }
  close() {}
}

/** Two connected in-process endpoints; delivery is asynchronous like real MIDI. */
export function loopbackPair() {
  const a = new BaseTransport(), b = new BaseTransport();
  a.name = 'loopback A'; b.name = 'loopback B';
  a.send = (d) => { const c = Uint8Array.from(d); setTimeout(() => b.deliver(c), 0); };
  b.send = (d) => { const c = Uint8Array.from(d); setTimeout(() => a.deliver(c), 0); };
  return [a, b];
}

/** Web MIDI (Chrome, Edge, Opera, Firefox with site permission). SysEx permission is required. */
export class WebMidiTransport extends BaseTransport {
  static async requestAccess() {
    if (!globalThis.navigator || !navigator.requestMIDIAccess) {
      throw new Error('This browser has no Web MIDI. Use Chrome, Edge, Opera or Firefox (and open the page via http://localhost or https).');
    }
    return navigator.requestMIDIAccess({ sysex: true });
  }

  /** Input/output pairs, Xboard-looking ports first. */
  static pairs(access) {
    const ins = [...access.inputs.values()], outs = [...access.outputs.values()];
    const isX = (p) => P.PORT_NAME_HINTS.some((h) => (p.name || '').toLowerCase().includes(h.toLowerCase()));
    const pairs = [];
    for (const i of ins) {
      const o = outs.find((x) => x.name === i.name) || outs.find((x) => isX(x) && isX(i)) || outs.find((x) => (x.manufacturer || '') === (i.manufacturer || '') && x.manufacturer);
      if (o) pairs.push({ label: i.name, input: i, output: o, xboard: isX(i) });
    }
    pairs.sort((a, b) => Number(b.xboard) - Number(a.xboard));
    return pairs;
  }

  constructor(input, output) {
    super();
    this.input = input; this.output = output; this.name = `${input.name} / ${output.name}`;
    this._listener = (ev) => this.deliver(Uint8Array.from(ev.data));
    input.addEventListener('midimessage', this._listener);
    if (input.open) input.open();
  }
  send(data) { this.output.send(Array.from(data)); }
  close() { this.input.removeEventListener('midimessage', this._listener); }
}

// ----------------------------------------------------------------------------- client

export class XboardTimeout extends P.XboardError {}
export class XboardNak extends P.XboardError {
  constructor(reason) { super(`device answered NAK (${P.ENUMS.nak_reason[reason] ?? reason})`); this.reason = reason; }
}

export class XboardClient {
  constructor(transport, { timeout = P.REPLY_TIMEOUT_MS, retries = Math.max(1, P.DEFAULT_RETRIES), deviceId = P.BROADCAST_DEVICE_ID } = {}) {
    this.transport = transport; this.timeout = timeout; this.retries = retries; this.deviceId = deviceId;
    this.identity = null; this.listeners = new Set(); this.log = null;
    this._waiter = null; this._chain = Promise.resolve();
    this._onMidi = (data) => {
      if (this.log) this.log('in', data);
      if (data[0] === 0xf0 && this._waiter) this._waiter(data);
      for (const fn of [...this.listeners]) fn(data);
    };
    transport.addHandler(this._onMidi);
  }
  addListener(fn) { this.listeners.add(fn); return fn; }
  removeListener(fn) { this.listeners.delete(fn); }
  close() { this.transport.removeHandler(this._onMidi); }

  _send(data) { if (this.log) this.log('out', data); this.transport.send(data); }

  /** Serialized request/response with timeout and retries (like the original SynchronousSendAlgorithm). */
  _transact(out, match, what) {
    const run = async () => {
      let lastErr = null;
      for (let attempt = 0; attempt <= this.retries; attempt++) {
        try {
          return await new Promise((resolve, reject) => {
            const timer = setTimeout(() => { this._waiter = null; reject(new XboardTimeout(`no reply to ${what} within ${this.timeout} ms`)); }, this.timeout);
            this._waiter = (data) => {
              let r;
              try { r = match(data); } catch (e) { clearTimeout(timer); this._waiter = null; reject(e); return; }
              if (r != null) { clearTimeout(timer); this._waiter = null; resolve(r); }
            };
            this._send(out);
          });
        } catch (e) { lastErr = e; }
      }
      throw lastErr;
    };
    const p = this._chain.then(run, run);
    this._chain = p.catch(() => {});
    return p;
  }

  _expect(command, location = null) {
    return (data) => {
      const ev = P.evaluate(data, this.deviceId);
      if ([P.Status.DEVICE_ID_MISMATCH, P.Status.BAD_HEADER, P.Status.MALFORMED].includes(ev.status)) return null;
      if (ev.command === P.Command.NAK && ev.status === P.Status.OK) throw new XboardNak(ev.reason);
      if (ev.command !== command || (location != null && ev.location !== location)) return null;
      if (ev.status !== P.Status.OK) throw new P.ProtocolError(ev.status);
      return P.decode(data, this.deviceId);
    };
  }

  async identify() {
    const ident = await this._transact(P.IDENTITY_REQUEST, (d) => P.parseIdentityReply(d), 'identity request');
    this.identity = ident; this.deviceId = ident.deviceId;
    return ident;
  }
  async requestPatch(loc) { return (await this._transact(P.encodePatchRequest(this.deviceId, loc), this._expect(P.Command.PATCH_TRANSFER, loc), `patch request ${loc}`)).image; }
  async requestZones(loc) { return (await this._transact(P.encodeZonesRequest(this.deviceId, loc), this._expect(P.Command.ZONES_TRANSFER, loc), `zones request ${loc}`)).image; }
  async requestBankSettings() { return (await this._transact(P.encodeBankSettingsRequest(this.deviceId), this._expect(P.Command.BANK_SETTINGS_TRANSFER), 'bank settings request')).image; }
  async sendPatch(loc, img) { await this._transact(P.encodePatchTransfer(this.deviceId, loc, img), this._expect(P.Command.ACK), `patch transfer ${loc}`); }
  async sendZones(loc, img) { await this._transact(P.encodeZonesTransfer(this.deviceId, loc, img), this._expect(P.Command.ACK), `zones transfer ${loc}`); }
  async sendBankSettings(img) { await this._transact(P.encodeBankSettingsTransfer(this.deviceId, img), this._expect(P.Command.ACK), 'bank settings transfer'); }

  async readAll(progress = () => {}) {
    const total = 1 + 2 * P.NUM_PATCHES + 1; let step = 0;
    const tick = (w) => progress(++step, total, w);
    const st = { bank: await this.requestBankSettings(), patches: [], zones: [] }; tick('bank settings');
    for (let n = P.FIRST_PATCH; n <= P.LAST_PATCH; n++) {
      st.patches.push(await this.requestPatch(n)); tick(`patch ${n}`);
      st.zones.push(await this.requestZones(n)); tick(`zones ${n}`);
    }
    st.activePatch = await this.requestPatch(P.ACTIVE_LOCATION);
    st.activeZones = await this.requestZones(P.ACTIVE_LOCATION); tick('active buffer');
    return st;
  }

  async writeBank({ bank, patches, zones }, progress = () => {}, loadCurrent = true) {
    const total = 1 + 2 * P.NUM_PATCHES + (loadCurrent ? 2 : 0); let step = 0;
    const tick = (w) => progress(++step, total, w);
    for (let n = P.FIRST_PATCH; n <= P.LAST_PATCH; n++) {
      await this.sendPatch(n, patches[n - 1]); tick(`patch ${n}`);
      await this.sendZones(n, zones[n - 1]); tick(`zones ${n}`);
    }
    await this.sendBankSettings(bank); tick('bank settings');
    if (loadCurrent) {
      await this.sendPatch(P.ACTIVE_LOCATION, patches[bank.currentPatch - 1]); tick('active patch');
      await this.sendZones(P.ACTIVE_LOCATION, zones[bank.currentPatch - 1]); tick('active zones');
    }
  }
}

// ----------------------------------------------------------------------------- simulated device

export class SimulatedXboard {
  constructor({ model = 'xboard61', deviceId = 0, firmware = '1.01' } = {}) {
    this.model = P.MODELS.find((m) => m.id === model);
    this.deviceId = deviceId;
    this.firmware = Uint8Array.from((firmware + '    ').slice(0, 4), (c) => c.charCodeAt(0));
    this.bank = new P.BankImage();
    this.patches = Array.from({ length: P.NUM_PATCHES }, (_, i) => { const p = new P.PatchImage(); p.name = `Patch ${String(i + 1).padStart(2, '0')}`; return p; });
    this.zones = Array.from({ length: P.NUM_PATCHES }, () => new P.ZonesImage());
    this.activePatch = this.patches[0].copy();
    this.activeZones = this.zones[0].copy();
    this.transport = null; this.received = []; this.onChange = null;
  }
  attach(transport) { this.transport = transport; transport.addHandler((d) => this.handle(d)); return this; }
  reply(d) { if (this.transport) this.transport.send(d); }
  identityReply() {
    return Uint8Array.from([0xf0, 0x7e, this.deviceId, 0x06, 0x02, P.MANUFACTURER_ID, 0x02, 0x40, this.model.member_code, 0x00, ...this.firmware, 0xf7]);
  }
  handle(data) {
    this.received.push(data);
    if (data.length >= 6 && data[0] === 0xf0 && data[1] === 0x7e && data[3] === 0x06 && data[4] === 0x01) {
      if (data[2] === 0x7f || data[2] === this.deviceId) this.reply(this.identityReply());
      return;
    }
    if (!P.isXboardSysex(data)) return;
    const expected = data[4] === P.BROADCAST_DEVICE_ID ? P.BROADCAST_DEVICE_ID : this.deviceId;   // assumption, see python simulator
    const ev = P.evaluate(data, expected);
    if ([P.Status.BAD_HEADER, P.Status.DEVICE_ID_MISMATCH, P.Status.MALFORMED].includes(ev.status)) return;
    if (ev.status !== P.Status.OK) { this.reply(P.encodeNak(this.deviceId, ev.status >= 1 && ev.status <= 5 && ev.status !== 3 ? ev.status : 3)); return; }
    const m = P.decode(data, expected), C = P.Command;
    switch (m.command) {
      case C.PATCH_REQUEST: this.reply(P.encodePatchTransfer(this.deviceId, m.location, m.location ? this.patches[m.location - 1] : this.activePatch)); break;
      case C.ZONES_REQUEST: this.reply(P.encodeZonesTransfer(this.deviceId, m.location, m.location ? this.zones[m.location - 1] : this.activeZones)); break;
      case C.BANK_SETTINGS_REQUEST: this.reply(P.encodeBankSettingsTransfer(this.deviceId, this.bank)); break;
      case C.PATCH_TRANSFER: if (m.location) this.patches[m.location - 1] = m.image; else this.activePatch = m.image; this.reply(P.encodeAck(this.deviceId)); this.onChange?.(`patch ${m.location}`); break;
      case C.ZONES_TRANSFER: if (m.location) this.zones[m.location - 1] = m.image; else this.activeZones = m.image; this.reply(P.encodeAck(this.deviceId)); this.onChange?.(`zones ${m.location}`); break;
      case C.BANK_SETTINGS_TRANSFER: {
        const old = this.bank.currentPatch; this.bank = m.image;
        if (this.bank.currentPatch !== old) { this.activePatch = this.patches[this.bank.currentPatch - 1].copy(); this.activeZones = this.zones[this.bank.currentPatch - 1].copy(); }
        this.reply(P.encodeAck(this.deviceId)); this.onChange?.('bank'); break;
      }
      default: break;
    }
  }
  moveController(index, value) { const msgs = P.controllerMessages(this.activePatch, index, value); for (const m of msgs) this.reply(Uint8Array.from(m)); return msgs; }
  playNote(note, vel = 100) { const ch = this.activePatch.basicChannel; this.reply(Uint8Array.from([0x90 | ch, note, vel])); setTimeout(() => this.reply(Uint8Array.from([0x80 | ch, note, 0])), 250); }
}

// ----------------------------------------------------------------------------- editor model

/**
 * Mirrors python/xboard/editor.py. Dispatches CustomEvents:
 *  'state', 'active' (detail: field info), 'bank', 'modified' (bool), 'status' (text),
 *  'progress' ({step,total,text}), 'error' (text), 'connected' (identity|null), 'midi' (bytes), 'sysex' ({dir,data})
 */
export class EditorModel extends EventTarget {
  constructor() {
    super();
    this.state = { bank: new P.BankImage(), patches: Array.from({ length: P.NUM_PATCHES }, () => new P.PatchImage()), zones: Array.from({ length: P.NUM_PATCHES }, () => new P.ZonesImage()) };
    this.activePatch = new P.PatchImage(); this.activeZones = new P.ZonesImage();
    this.client = null; this.live = true; this.autoStore = false;
    this._pending = new Map(); this._queue = Promise.resolve();
    this.activePatch.onChange((img, info) => this._activeChanged('patch', info));
    this.activeZones.onChange((img, info) => this._activeChanged('zones', info));
  }
  emit(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail })); }
  get connected() { return this.client != null; }
  get current() { return this.state.bank.currentPatch; }
  get storedPatch() { return this.state.patches[this.current - 1]; }
  get storedZones() { return this.state.zones[this.current - 1]; }
  get modified() { return !this.activePatch.equals(this.storedPatch) || !this.activeZones.equals(this.storedZones); }
  patchNames() { return this.state.patches.map((p) => p.name); }

  /** Run fn on the serialized I/O queue; jobs with the same key coalesce to the latest. */
  submit(fn, key = null) {
    if (key != null) {
      const fresh = !this._pending.has(key);
      this._pending.set(key, fn);
      if (!fresh) return this._queue;
      fn = () => { const f = this._pending.get(key); this._pending.delete(key); return f(); };
    }
    this._queue = this._queue.then(fn).catch((e) => this.emit('error', `${e.name || 'Error'}: ${e.message}`));
    return this._queue;
  }
  idle() { return this.submit(() => {}); }

  _activeChanged(which, info) {
    this.emit('active', info); this.emit('modified', this.modified);
    if (this.live && this.client) {
      if (which === 'patch') { const s = this.activePatch.copy(); this.submit(() => this.client.sendPatch(P.ACTIVE_LOCATION, s), 'active-patch'); }
      else { const s = this.activeZones.copy(); this.submit(() => this.client.sendZones(P.ACTIVE_LOCATION, s), 'active-zones'); }
    }
  }
  _setActive(patch, zones, send = true) {
    const live = this.live; this.live = false;
    try { this.activePatch.load(patch); this.activeZones.load(zones); } finally { this.live = live; }
    if (send && this.client) {
      const p = this.activePatch.copy(), z = this.activeZones.copy();
      this.submit(() => this.client.sendPatch(P.ACTIVE_LOCATION, p), 'active-patch');
      this.submit(() => this.client.sendZones(P.ACTIVE_LOCATION, z), 'active-zones');
    }
  }
  _sendBank() { if (this.client) { const b = this.state.bank.copy(); this.submit(() => this.client.sendBankSettings(b), 'bank'); } }

  connect(client, refresh = true) {
    return this.submit(async () => {
      this.emit('status', 'Identifying device...');
      const ident = await client.identify();
      this.client = client;
      client.addListener((d) => { if (d[0] !== 0xf0) this.emit('midi', d); });
      this.emit('connected', ident);
      this.emit('status', `Connected to ${ident.model ? ident.model.name : 'unknown Xboard'} (device id ${ident.deviceId}, firmware ${ident.firmwareText})`);
      if (refresh) await this._refreshJob();
    });
  }
  disconnect() {
    return this.submit(() => { if (this.client) { this.client.close(); this.client.transport.close(); } this.client = null; this.emit('connected', null); this.emit('status', 'Disconnected'); });
  }
  refresh() { return this.submit(() => this._refreshJob()); }
  async _refreshJob() {
    if (!this.client) return;
    const st = await this.client.readAll((i, n, w) => this.emit('progress', { step: i, total: n, text: 'Reading ' + w }));
    this._loadState(st);
    this.emit('status', `Read bank "${st.bank.name}" from the device`);
  }
  _loadState(st) {
    this.state.bank.load(st.bank);
    st.patches.forEach((p, i) => this.state.patches[i].load(p));
    st.zones.forEach((z, i) => this.state.zones[i].load(z));
    this._setActive(st.activePatch, st.activeZones, false);
    this.emit('state'); this.emit('modified', this.modified);
  }

  selectPatch(n) {
    if (this.modified && this.autoStore) this.store();
    this.state.bank.currentPatch = n;
    this._setActive(this.state.patches[n - 1], this.state.zones[n - 1], true);
    this._sendBank();
    this.emit('state'); this.emit('modified', false); this.emit('status', `Patch ${n} "${this.activePatch.name}"`);
  }
  store(n = null) {
    n = n || this.current;
    this.state.patches[n - 1].load(this.activePatch); this.state.zones[n - 1].load(this.activeZones);
    if (this.client) { const p = this.activePatch.copy(), z = this.activeZones.copy(); this.submit(async () => { await this.client.sendPatch(n, p); await this.client.sendZones(n, z); }); }
    if (n !== this.current) { this.state.bank.currentPatch = n; this._sendBank(); }
    this.emit('bank'); this.emit('modified', this.modified); this.emit('status', `Stored patch ${n}`);
  }
  revert() { this._setActive(this.storedPatch, this.storedZones, true); this.emit('state'); this.emit('modified', false); }
  renameBank(name) { this.state.bank.name = name; this._sendBank(); this.emit('bank'); }
  swapPatches(a, b) {
    const S = this.state;
    const pa = S.patches[a - 1].copy(), pb = S.patches[b - 1].copy(), za = S.zones[a - 1].copy(), zb = S.zones[b - 1].copy();
    S.patches[a - 1].load(pb); S.patches[b - 1].load(pa); S.zones[a - 1].load(zb); S.zones[b - 1].load(za);
    if (this.client) this.submit(async () => { await this.client.sendPatch(a, pb); await this.client.sendZones(a, zb); await this.client.sendPatch(b, pa); await this.client.sendZones(b, za); });
    if (this.current === a || this.current === b) { S.bank.currentPatch = this.current === a ? b : a; this._sendBank(); }
    this.emit('bank');
  }
  restorePitchWheel() { const pw = this.activePatch.controllerByKey('pitch_wheel'); pw.mode = P.ControllerMode.PITCH_BEND; pw.cc = 0; pw.value14 = 8192; }

  // files ------------------------------------------------------------------
  loadFileBytes(bytes, name = '', sendBank = false) {
    if (name.toLowerCase().endsWith('.json')) return this.loadJson(JSON.parse(new TextDecoder().decode(bytes)), sendBank);
    const content = P.readFile(bytes);
    if (content.kind === 'bank') { this._loadBank(content, sendBank); return 'bank'; }
    this._setActive(content.patch, content.zones || this.activeZones.copy(), true);
    this.emit('state'); this.emit('modified', this.modified);
    this.emit('status', `Loaded patch "${content.patch.name}" into the edit buffer (Store to keep it)`);
    return 'patch';
  }
  _loadBank(bf, send) {
    const cur = bf.bank.currentPatch;
    this._loadState({ bank: bf.bank, patches: bf.patches, zones: bf.zones, activePatch: bf.patches[cur - 1].copy(), activeZones: bf.zones[cur - 1].copy() });
    if (send) this.uploadBank();
    this.emit('status', `Loaded bank "${bf.bank.name}"`);
  }
  uploadBank() {
    if (!this.client) return;
    const bf = this.bankFile();
    this.submit(() => this.client.writeBank(bf, (i, n, w) => this.emit('progress', { step: i, total: n, text: 'Writing ' + w })));
  }
  bankFile() { return { bank: this.state.bank.copy(), patches: this.state.patches.map((p) => p.copy()), zones: this.state.zones.map((z) => z.copy()) }; }
  patchFileBytes() { return P.writePatchFile({ patch: this.activePatch, zones: this.activeZones }); }
  bankFileBytes() { return P.writeBankFile(this.bankFile()); }
  toJson(what = 'bank') {
    if (what === 'patch') return { format: 'xboard-patch', spec_version: P.SPEC_VERSION, patch: this.activePatch.toDict(), zones: this.activeZones.toDict() };
    return { format: 'xboard-bank', spec_version: P.SPEC_VERSION, bank: this.state.bank.toDict(), patches: this.state.patches.map((p) => p.toDict()), zones: this.state.zones.map((z) => z.toDict()) };
  }
  loadJson(doc, sendBank = false) {
    if (doc.format === 'xboard-patch') {
      this._setActive(P.PatchImage.fromDict(doc.patch), P.ZonesImage.fromDict(doc.zones || {}), true);
      this.emit('state'); this.emit('modified', this.modified); return 'patch';
    }
    if (doc.format === 'xboard-bank') {
      this._loadBank({ bank: P.BankImage.fromDict(doc.bank), patches: doc.patches.map((d) => P.PatchImage.fromDict(d)), zones: doc.zones.map((d) => P.ZonesImage.fromDict(d)) }, sendBank);
      return 'bank';
    }
    throw new P.XboardError('unknown JSON document');
  }
}

// ----------------------------------------------------------------------------- UI helpers (shared with the Python apps)

export function controllerLabels(mode) {
  const M = P.ControllerMode;
  return { [M.CC]: ['VAL', 'CC'], [M.MIDI_3D]: ['VAL', '3D'], [M.NRPN]: ['L', 'M'], [M.PITCH_BEND]: ['VAL', 'PW'], [M.CHANNEL_PRESSURE]: ['VAL', '—'] }[mode] || ['VAL', 'CC'];
}
export function controllerValueField(ctrl) {
  return P.controllerIs14Bit(ctrl.mode) && ctrl.mode !== P.ControllerMode.NRPN ? 'value14' : 'value';
}
export function modeChoices(ctrl) {
  const modes = [...ctrl.allowedModes];
  if (!modes.includes(ctrl.mode)) modes.push(ctrl.mode);
  return modes.map((m) => [m, P.ENUMS.controller_mode_labels[m]]);
}
// The curve pictures of the original Xboard Control editor, traced from a screenshot (see
// VELOCITY_CURVE_SEGMENTS in python/xboard/editor.py). Each segment is a line (2 points) or a cubic Bezier (4 points).
export const VELOCITY_CURVE_SEGMENTS = [
  [[[0, 0], [1, 1]]],
  [[[0, 0], [0.168, 0.086], [0.387, 0.151], [0.552, 0.297]],
    [[0.552, 0.297], [0.733, 0.457], [0.878, 0.748], [1, 0.962]]],
  [[[0, 0], [0.021, 0.229], [0.238, 0.479], [0.44, 0.492]],
    [[0.44, 0.492], [0.718, 0.51], [0.898, 0.579], [1, 0.907]]],
  [[[0, 0], [0.394, 0.171], [0.63, 0.4], [0.856, 0.814]],
    [[0.856, 0.814], [0.863, 0.826], [0.874, 0.834], [0.885, 0.844]],
    [[0.885, 0.844], [0.924, 0.88], [0.953, 0.869], [1, 0.876]]],
  [[[0, 0], [0, 0.056], [0.154, 0.09], [0.174, 0.09]],
    [[0.174, 0.09], [0.37, 0.094]],
    [[0.37, 0.094], [0.654, 0.1], [0.907, 0.552], [1, 0.828]]],
  [[[0, 0], [0, 0.059], [0.092, 0.087], [0.115, 0.089]],
    [[0.115, 0.089], [0.313, 0.107]],
    [[0.313, 0.107], [0.722, 0.144], [0.892, 0.3], [1, 0.763]]],
  [[[0, 0], [0.008, 0.039], [0.037, 0.098], [0.055, 0.128]],
    [[0.055, 0.128], [0.436, 0.205], [0.877, 0.24], [0.927, 0.803]],
    [[0.927, 0.803], [0.928, 0.819], [0.938, 0.836], [0.943, 0.855]],
    [[0.943, 0.855], [0.953, 0.892], [0.967, 0.884], [1, 0.885]]],
  [[[0, 0.902], [1, 0.902]]],
];
export function velocityCurvePoints(curve, steps = 16) {
  const segs = VELOCITY_CURVE_SEGMENTS[curve], pts = [segs[0][0]];
  for (const seg of segs) {
    if (seg.length === 2) { pts.push(seg[1]); continue; }
    const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = seg;
    for (let i = 1; i <= steps; i++) {
      const t = i / steps, a = (1 - t) ** 3, b = 3 * (1 - t) ** 2 * t, c = 3 * (1 - t) * t * t, d = t ** 3;
      pts.push([a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3]);
    }
  }
  return pts;
}
export function describeMidi(d) {
  if (!d || !d.length) return '';
  const s = d[0];
  if (s === 0xf0) {
    const ev = P.evaluate(d);
    if ((ev.status === P.Status.OK || ev.status === P.Status.IMAGE_FAILED_VALIDATION) && P.MESSAGES[ev.command]) {
      return `SysEx Xboard ${P.MESSAGES[ev.command].name}${ev.location == null ? '' : ' loc ' + ev.location} dev ${ev.deviceId} (${d.length} bytes)`;
    }
    return `SysEx (${d.length} bytes)`;
  }
  if (s >= 0xf8) return ({ 0xf8: 'Clock', 0xfa: 'Start', 0xfb: 'Continue', 0xfc: 'Stop', 0xfe: 'Active sensing', 0xff: 'Reset' })[s] || 'Realtime';
  const hi = s & 0xf0, ch = (s & 0x0f) + 1, a = d[1] ?? 0, b = d[2] ?? 0;
  const CC = { 0: 'Bank MSB', 1: 'Mod Wheel', 6: 'Data MSB', 7: 'Volume', 32: 'Bank LSB', 38: 'Data LSB', 64: 'Sustain', 98: 'NRPN LSB', 99: 'NRPN MSB', 100: 'RPN LSB', 101: 'RPN MSB' };
  if (hi === 0x90 && b) return `Ch${ch} Note On  ${P.noteName(a)} vel ${b}`;
  if (hi === 0x80 || hi === 0x90) return `Ch${ch} Note Off ${P.noteName(a)}`;
  if (hi === 0xb0) return `Ch${ch} CC ${a} ${CC[a] || ''} = ${b}`;
  if (hi === 0xc0) return `Ch${ch} Program ${a}`;
  if (hi === 0xd0) return `Ch${ch} Aftertouch ${a}`;
  if (hi === 0xe0) return `Ch${ch} Pitch Bend ${((b << 7) | a) - 8192}`;
  return P.bytesToHex(d, ' ');
}
