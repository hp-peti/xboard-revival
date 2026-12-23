// Web front end for the E-MU Xboard. Widgets are generated from the field metadata
// of the generated protocol module, so the UI follows spec/xboard.spec.json.
import * as P from './xboard-protocol.mjs';
import {
  EditorModel, SimulatedXboard, WebMidiTransport, XboardClient, controllerLabels, controllerValueField,
  describeMidi, loopbackPair, modeChoices, velocityCurvePoints,
} from './xboard-client.mjs';

const $ = (sel) => document.querySelector(sel);
const model = new EditorModel();
const binders = [];
let updating = false;
let sim = null;
let midiAccess = null;
let devices = [];
const ZONE_COLORS = ['#e8a33d', '#4fa3e0', '#7bc96f', '#d46ab0'];
const KEYBOARD_FIELDS = ['basic_channel', 'per_control_channels', 'ch16_mode_cc', 'octave', 'semitone', 'note_latch', 'note_latch_low', 'note_latch_high', 'save_values_in_patch', 'send_values_on_recall'];
const PROGRAM_FIELDS = ['enable', 'bank_msb', 'bank_lsb', 'program'];

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (v != null) e.setAttribute(k, v);
  }
  for (const k of kids) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}
const fieldInfo = (Cls, name) => Cls.FIELDS.find((f) => f.name === name);
const status = (t) => { $('#status').textContent = t; };

// ----------------------------------------------------------------------------- field binding

function inCharset(name, ch) { return P.CHARSETS[name].ranges.some(([a, b]) => ch.charCodeAt(0) >= a && ch.charCodeAt(0) <= b); }

/** Create a widget for one field; returns the element. getRecord() yields the live record. */
function bind(getRecord, info, extra = {}) {
  let el, read;
  const write = (v) => {
    if (updating) return;
    try { const r = getRecord(); if (r.get(info.name) !== v) r.set(info.name, v); } catch (e) { status(e.message); refreshOne(); }
  };
  if (info.encoding === 'ascii') {
    el = h('input', { maxlength: info.length, size: info.length + 1, title: info.label });
    el.addEventListener('input', () => { const clean = [...el.value].filter((c) => inCharset(info.charset, c)).join(''); if (clean !== el.value) el.value = clean; });
    el.addEventListener('change', () => write(el.value));
    read = (v) => { if (document.activeElement !== el) el.value = v; };
  } else if (info.format === 'bool') {
    el = h('input', { type: 'checkbox', title: info.label });
    el.addEventListener('change', () => write(el.checked ? 1 : 0));
    read = (v) => { el.checked = !!v; };
  } else if (info.format === 'enum' || info.format === 'note') {
    el = h('select', { title: info.label });
    const opts = info.format === 'enum' ? P.fieldChoices(info) : Array.from({ length: info.max - info.min + 1 }, (_, i) => [info.min + i, `${P.noteName(info.min + i)} (${info.min + i})`]);
    for (const [v, lab] of opts) el.append(h('option', { value: v }, lab));
    el.addEventListener('change', () => write(Number(el.value)));
    read = (v) => { el.value = String(v); };
  } else {
    el = h('input', { type: 'number', min: info.min + info.displayOffset, max: info.max + info.displayOffset, step: 1, title: info.doc || info.label });
    el.addEventListener('change', () => { const n = parseInt(el.value, 10); if (Number.isNaN(n)) refreshOne(); else write(n - info.displayOffset); });
    read = (v) => { el.value = v + info.displayOffset; };
  }
  const refreshOne = () => read(getRecord().get(info.name));
  const b = { el, refresh: refreshOne, info };
  if (!extra.unregistered) binders.push(b);
  return extra.unregistered ? b : el;
}

// ----------------------------------------------------------------------------- controller cards

function controllerCard(index) {
  const item = P.ControllerRecord.ITEMS[index];
  const rec = () => model.activePatch.controllers[index];
  const F = (n) => fieldInfo(P.ControllerRecord, n);
  const b = Object.fromEntries(['label', 'channel', 'cc', 'value', 'value14'].map((n) => [n, bind(rec, F(n), { unregistered: true })]));
  const mode = h('select', { onchange: () => { if (!updating) try { rec().mode = Number(mode.value); } catch (e) { status(e.message); } } });
  const p3d = h('select', { onchange: () => { if (!updating) rec().cc = Number(p3d.value); } });
  for (const [k, v] of Object.entries(P.ENUMS.midi3d_parameter)) p3d.append(h('option', { value: k }, `${k} ${v}`));
  const valLab = h('small', {}, 'VAL'), ccLab = h('small', {}, 'CC');
  const valSlot = h('span'), ccSlot = h('span');
  const card = h('div', { class: 'card' },
    h('h4', {}, item.kind === 'knob' ? `Knob ${index + 1}` : item.label),
    h('div', { class: 'name' }, b.label.el),
    h('small', {}, 'CH'), b.channel.el, h('small', {}, 'TYPE'), mode,
    valLab, valSlot, ccLab, ccSlot);
  binders.push({
    refresh() {
      const c = rec();
      for (const x of Object.values(b)) x.refresh();
      mode.replaceChildren(...modeChoices(c).map(([v, lab]) => h('option', { value: v }, lab)));
      mode.value = String(c.mode);
      mode.disabled = mode.options.length < 2;
      const [vl, cl] = controllerLabels(c.mode);
      valLab.textContent = vl; ccLab.textContent = cl;
      valSlot.replaceChildren(controllerValueField(c) === 'value14' ? b.value14.el : b.value.el);
      if (c.mode === P.ControllerMode.MIDI_3D) { ccSlot.replaceChildren(p3d); p3d.value = String(c.cc); } else ccSlot.replaceChildren(b.cc.el);
      b.cc.el.disabled = c.mode === P.ControllerMode.PITCH_BEND;
      b.channel.el.disabled = !model.activePatch.perControlChannels;
    },
  });
  return card;
}

// ----------------------------------------------------------------------------- build tabs

function form(container, getRecord, Cls, names) {
  for (const n of names) {
    const info = fieldInfo(Cls, n);
    container.append(h('label', {}, info.label), bind(getRecord, info));
  }
}

function buildUI() {
  const cards = $('#cards');
  for (let i = 0; i < 16; i++) cards.append(controllerCard(i));
  for (const key of ['pitch_wheel', 'mod_wheel', 'foot_pedal']) cards.append(controllerCard(P.ControllerRecord.ITEMS.find((it) => it.key === key).index));

  $('#patch-name').append(bind(() => model.activePatch, fieldInfo(P.PatchImage, 'name')));
  const bankName = bind(() => model.state.bank, fieldInfo(P.BankImage, 'name'), { unregistered: true });
  bankName.el.addEventListener('change', () => model.renameBank(bankName.el.value));
  binders.push({ refresh: () => { if (document.activeElement !== bankName.el) bankName.el.value = model.state.bank.name; } });
  $('#bank-name').append(bankName.el);

  form($('#kbd-form'), () => model.activePatch, P.PatchImage, KEYBOARD_FIELDS);
  const curves = $('#curves');
  for (let c = 0; c < 8; c++) {
    const cv = h('canvas', { width: 240, height: 130, 'data-curve': c, onclick: () => { if (!updating) model.activePatch.velocityCurve = c; } });
    curves.append(cv);
  }

  form($('#pgm-master'), () => model.activePatch, P.PatchImage, ['program_send_master']);
  const pgm = $('#pgm-table');
  for (let half = 0; half < 2; half++) {
    pgm.append(h('b', {}, 'Ch'), ...PROGRAM_FIELDS.map((n) => h('b', {}, fieldInfo(P.ProgramRecord, n).label)), h('span'));
  }
  for (let r = 0; r < 8; r++) {
    for (let half = 0; half < 2; half++) {
      const ch = half * 8 + r;
      pgm.append(h('span', {}, ch + 1), ...PROGRAM_FIELDS.map((n) => bind(() => model.activePatch.programs[ch], fieldInfo(P.ProgramRecord, n))), h('span'));
    }
  }

  form($('#zones-global'), () => model.activeZones, P.ZonesImage, ['zones_enable', 'octave_transpose_mode']);
  const zt = $('#zones-table');
  zt.append(h('span'), ...[0, 1, 2, 3].map((z) => h('span', { class: 'zh', style: `color:${ZONE_COLORS[z]}` }, `ZONE ${z + 1}`)));
  for (const f of P.ZoneRecord.FIELDS) {
    zt.append(h('label', {}, f.label), ...[0, 1, 2, 3].map((z) => bind(() => model.activeZones.zones[z], f)));
  }

  for (const it of P.ControllerRecord.ITEMS) $('#sim-ctrl').append(h('option', { value: it.index }, it.label));
}

// ----------------------------------------------------------------------------- drawing

function drawCurves() {
  const sel = model.activePatch.velocityCurve;
  for (const cv of document.querySelectorAll('#curves canvas')) {
    const c = Number(cv.dataset.curve), g = cv.getContext('2d');
    const W = cv.width, H = cv.height - 22;
    g.clearRect(0, 0, cv.width, cv.height);
    g.fillStyle = c === sel ? '#1d3b8a' : '#13244f'; g.fillRect(0, 0, W, H);
    g.strokeStyle = '#3456a8'; g.setLineDash([1, 3]);
    for (let k = 1; k < 4; k++) { g.beginPath(); g.moveTo(W * k / 4, 0); g.lineTo(W * k / 4, H); g.moveTo(0, H * k / 4); g.lineTo(W, H * k / 4); g.stroke(); }
    g.setLineDash([]); g.strokeStyle = c === sel ? '#bfe3ff' : '#7fa8d8'; g.lineWidth = 2; g.beginPath();
    velocityCurvePoints(c).forEach(([x, y], i) => (i ? g.lineTo(x * W, H - y * H) : g.moveTo(x * W, H - y * H)));
    g.stroke();
    g.fillStyle = c === sel ? '#f0b44c' : '#ccc'; g.font = '12px system-ui'; g.textAlign = 'center';
    g.fillText(`${c + 1}  ${P.ENUMS.velocity_curve[c]}`, W / 2, cv.height - 6);
  }
}

function drawZones() {
  const cv = $('#zonemap');
  cv.width = cv.clientWidth || 900;
  const g = cv.getContext('2d'), W = cv.width - 20, sx = (n) => 10 + (n / 128) * W;
  const ident = model.client?.identity;
  const keys = ident?.model?.keys ?? 61, lo = ident?.model?.lowest_note ?? 36;
  g.clearRect(0, 0, cv.width, cv.height);
  const Z = model.activeZones;
  Z.zones.forEach((z, i) => {
    const y = 6 + i * 18, on = z.enable && Z.zonesEnable;
    g.globalAlpha = on ? 1 : 0.3; g.fillStyle = ZONE_COLORS[i]; g.fillRect(sx(z.lowNote), y, sx(z.highNote + 1) - sx(z.lowNote), 14);
    g.globalAlpha = 1; g.fillStyle = on ? '#111' : '#ccc'; g.font = '11px system-ui';
    g.fillText(`Zone ${i + 1}  ch${z.channel + 1}  ${P.noteName(z.lowNote)}-${P.noteName(z.highNote)}  ${z.transpose - 128 >= 0 ? '+' : ''}${z.transpose - 128}`, sx(z.lowNote) + 4, y + 11);
  });
  const ky = 86;
  for (let n = 0; n < 128; n++) {
    const black = [1, 3, 6, 8, 10].includes(n % 12), on = n >= lo && n < lo + keys;
    g.fillStyle = black ? (on ? '#111' : '#444') : (on ? '#f4f4f4' : '#8a8a8a');
    g.fillRect(sx(n), ky, sx(n + 1) - sx(n), black ? 30 : 48); g.strokeStyle = '#555'; g.strokeRect(sx(n), ky, sx(n + 1) - sx(n), black ? 30 : 48);
  }
  g.fillStyle = '#aaa'; for (let n = 0; n < 128; n += 12) g.fillText(P.noteName(n), sx(n), 150);
  g.fillStyle = '#f0b44c'; g.fillText(`${keys} keys`, sx(lo), ky - 4);
}

// ----------------------------------------------------------------------------- refresh

function refreshAll() {
  updating = true;
  try {
    for (const b of binders) b.refresh();
    const list = $('#patches');
    list.replaceChildren(...model.patchNames().map((n, i) => h('li', { class: i + 1 === model.current ? 'sel' : '', 'data-n': i + 1 }, `${String(i + 1).padStart(2)}  ${n}`)));
    $('#lcd').textContent = String(model.current).padStart(2, '0');
    $('#led').classList.toggle('on', model.modified);
    drawCurves();
    drawZones();
  } finally { updating = false; }
}

// ----------------------------------------------------------------------------- devices

function fillDevices() {
  const sel = $('#device');
  devices = [];
  if (midiAccess) for (const p of WebMidiTransport.pairs(midiAccess)) devices.push({ label: p.label + (p.xboard ? '  ★' : ''), kind: 'port', pair: p });
  for (const m of P.MODELS) devices.push({ label: `Simulated ${m.name} (no hardware)`, kind: 'sim', model: m.id });
  sel.replaceChildren(...devices.map((d, i) => h('option', { value: i }, d.label)));
}

async function scan() {
  try {
    midiAccess = await WebMidiTransport.requestAccess();
    midiAccess.onstatechange = () => fillDevices();
    fillDevices();
    status(`MIDI ready: ${midiAccess.inputs.size} inputs, ${midiAccess.outputs.size} outputs`);
  } catch (e) { status(`MIDI unavailable: ${e.message}`); }
}

async function toggleConnect() {
  if (model.connected) { await model.disconnect(); sim = null; return; }
  const d = devices[Number($('#device').value)];
  if (!d) return;
  let transport;
  if (d.kind === 'sim') {
    const [host, dev] = loopbackPair();
    sim = new SimulatedXboard({ model: d.model }).attach(dev);
    transport = host;
  } else transport = new WebMidiTransport(d.pair.input, d.pair.output);
  const client = new XboardClient(transport);
  client.log = (dir, data) => { if ($('#show-sysex').checked) log(`${dir === 'out' ? '->' : '<-'} ${describeMidi(data)}`); };
  await model.connect(client);
}

function log(line) {
  const m = $('#monitor');
  m.textContent += line + '\n';
  if (m.textContent.length > 60000) m.textContent = m.textContent.slice(-40000);
  m.scrollTop = m.scrollHeight;
}

function download(bytes, name, type = 'application/octet-stream') {
  const a = h('a', { href: URL.createObjectURL(new Blob([bytes], { type })), download: name });
  document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}
const safeName = (s) => s.trim().replace(/[^\w .-]+/g, '_') || 'xboard';

// ----------------------------------------------------------------------------- wiring

function wire() {
  for (const ev of ['state', 'active', 'bank']) model.addEventListener(ev, refreshAll);
  model.addEventListener('modified', (e) => $('#led').classList.toggle('on', e.detail));
  model.addEventListener('status', (e) => status(e.detail));
  model.addEventListener('error', (e) => { status('Error: ' + e.detail); log('! ' + e.detail); });
  model.addEventListener('progress', (e) => {
    const pr = $('#progress'); pr.hidden = false; pr.max = e.detail.total; pr.value = e.detail.step; status(e.detail.text);
    if (e.detail.step >= e.detail.total) setTimeout(() => { pr.hidden = true; }, 600);
  });
  model.addEventListener('connected', (e) => {
    $('#connect').textContent = e.detail ? 'Disconnect' : 'Connect';
    $('#simpanel').disabled = !(e.detail && sim);
    const id = e.detail;
    $('#about').textContent = id ? `Connected: ${id.model?.name ?? 'Xboard'}, device id ${id.deviceId}, firmware ${id.firmwareText}. Protocol spec ${P.SPEC_VERSION}.` : '';
    drawZones();
  });
  model.addEventListener('midi', (e) => log('<- ' + describeMidi(e.detail)));

  $('#scan').onclick = scan;
  $('#connect').onclick = () => toggleConnect().catch((e) => status(e.message));
  $('#refresh').onclick = () => model.refresh();
  $('#store').onclick = () => model.store();
  $('#revert').onclick = () => model.revert();
  $('#restore-pw').onclick = () => model.restorePitchWheel();
  $('#autostore').onchange = (e) => { model.autoStore = e.target.checked; };
  $('#patches').onclick = (e) => {
    const li = e.target.closest('li'); if (!li) return;
    const n = Number(li.dataset.n); if (n === model.current) return;
    if (model.modified && !model.autoStore) {
      const r = confirm('The current patch is modified. Store it before switching?\n\nOK = store, Cancel = discard edits');
      if (r) model.store();
    }
    model.selectPatch(n);
  };
  const move = (d) => { const a = model.current, b = a + d; if (b >= 1 && b <= P.NUM_PATCHES) model.swapPatches(a, b); };
  $('#up').onclick = () => move(-1);
  $('#down').onclick = () => move(1);
  for (const btn of document.querySelectorAll('#tabs button')) {
    btn.onclick = () => {
      document.querySelectorAll('#tabs button, .tab').forEach((x) => x.classList.remove('active'));
      btn.classList.add('active'); $(`#tab-${btn.dataset.tab}`).classList.add('active');
      if (btn.dataset.tab === 'zones') drawZones();
    };
  }
  $('#open').onclick = () => $('#file').click();
  $('#file').onchange = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    try {
      const kind = model.loadFileBytes(new Uint8Array(await f.arrayBuffer()), f.name, false);
      if (kind === 'bank' && model.connected && confirm('Write this bank to the Xboard now? This replaces all 16 stored patches.')) model.uploadBank();
    } catch (err) { status(err.message); }
    e.target.value = '';
  };
  $('#save-patch').onclick = () => download(model.patchFileBytes(), safeName(model.activePatch.name) + '.xbp');
  $('#save-bank').onclick = () => download(model.bankFileBytes(), safeName(model.state.bank.name) + '.xbb');
  $('#export-json').onclick = () => download(JSON.stringify(model.toJson('bank'), null, 1), safeName(model.state.bank.name) + '.json', 'application/json');
  $('#clear').onclick = () => { $('#monitor').textContent = ''; };
  $('#sim-slider').oninput = (e) => {
    if (!sim) return;
    const idx = Number($('#sim-ctrl').value), v = Number(e.target.value);
    sim.moveController(idx, P.controllerIs14Bit(sim.activePatch.controllers[idx].mode) ? v * 129 : v);
  };
  $('#sim-note').onclick = () => sim && sim.playNote(60);
  window.addEventListener('resize', drawZones);
}

buildUI();
wire();
fillDevices();
refreshAll();
if (new URLSearchParams(location.search).has('demo')) {
  $('#device').value = String(devices.findIndex((d) => d.kind === 'sim' && d.model === 'xboard61'));
  toggleConnect();
}
window.xboard = { model, P, get sim() { return sim; } };   // handy in the devtools console
