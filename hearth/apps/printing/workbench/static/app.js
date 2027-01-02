import * as THREE from 'three';
import { OrbitControls } from '/lib/OrbitControls.js';
import { STLLoader } from '/lib/STLLoader.js';

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const TOKEN = $('meta[name=workbench-token]').content;
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };

async function api(path, opts = {}) {
  let r;
  try {
    r = await fetch(path, { ...opts, headers: { 'X-Workbench': TOKEN, ...(opts.headers || {}) } });
  } catch { throw new Error('The program has stopped. Close this window and start Workbench again.'); }
  if (opts.raw && r.ok) return r;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.error || 'Something went wrong.'), { exists: data.exists });
  return data;
}
const post = (path, body = {}) => api(path, { method: 'POST', body: JSON.stringify(body) });
function say(id, text, kind = '') { const m = $(id); m.textContent = text; m.className = 'msg ' + kind; }
const mb = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b > 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB';

let setup = null;
let design = null;      // {name, geom, quat, lockQuality}
let result = null;
const job = { material: 'PLA', quality: 'standard', pace: 'careful', strength: 'normal', supports: 'none' };

/* ---------- pages ---------- */
function show(page) {
  $$('.page').forEach((p) => { p.hidden = p.id !== 'page-' + page; });
  $$('.rail [data-page]').forEach((b) => { b.classList.toggle('on', b.dataset.page === page); b.setAttribute('aria-current', b.dataset.page === page ? 'page' : 'false'); });
  if (page === 'manual') { const f = $('.manual iframe'); if (!f.src) f.src = f.dataset.src; }
  if (page === 'control') drawConnection(true);
  if (page === 'print') resize();
  if (page === 'library') drawLibrary();
}
$$('.rail [data-page]').forEach((b) => b.addEventListener('click', () => show(b.dataset.page)));

/* ---------- 3D view, in the printer's own millimetres ---------- */
const view = $('#view');
const scene = new THREE.Scene();
scene.background = new THREE.Color('#d3d8df');
const camera = new THREE.PerspectiveCamera(38, 1, 1, 4000);
camera.up.set(0, 0, 1);
let renderer = null, controls = null;
try {
  renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  view.append(renderer.domElement);
  controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(127, 112, 0);
  controls.maxPolarAngle = Math.PI * 0.495;
  controls.addEventListener('change', render);
} catch { $('#viewEmpty').textContent = 'The 3D view cannot start on this computer, but slicing still works.'; }
camera.position.set(127, -290, 318);
scene.add(new THREE.HemisphereLight('#ffffff', '#8d95a1', 2.1));
const sun = new THREE.DirectionalLight('#ffffff', 1.8); sun.position.set(-150, -260, 420); scene.add(sun);
const bed = new THREE.Group(), models = new THREE.Group(), paths = new THREE.Group();
scene.add(bed, models, paths);
let modelMat = new THREE.MeshStandardMaterial({ color: '#2a66bd', roughness: 0.65, metalness: 0.05, flatShading: true });
function render() { if (renderer) renderer.render(scene, camera); }
function resize() {
  const w = view.clientWidth, h = view.clientHeight;
  if (!renderer || !w || !h) return;
  renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix(); controls.update(); render();
}
new ResizeObserver(resize).observe(view);

function drawBed() {
  bed.clear();
  const [x0, y0, x1, y1] = setup.plate, [a, b, c, d] = setup.area;
  const slab = (x, y, w, h, z, t, col) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, t), new THREE.MeshStandardMaterial({ color: col, roughness: 0.9 }));
    m.position.set(x + w / 2, y + h / 2, z - t / 2); bed.add(m);
  };
  slab(0, 0, 255, 255, -1.2, 4, '#23272d');
  slab(x0, y0, x1 - x0, y1 - y0, -0.05, 1, '#c4964f');
  const pts = [[a, b], [c, b], [c, d], [a, d], [a, b]].map(([x, y]) => new THREE.Vector3(x, y, 0.1));
  bed.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: '#7a5620' })));
  const grid = [];
  for (let x = Math.ceil(x0 / 20) * 20; x < x1; x += 20) grid.push(new THREE.Vector3(x, y0, 0), new THREE.Vector3(x, y1, 0));
  for (let y = Math.ceil(y0 / 20) * 20; y < y1; y += 20) grid.push(new THREE.Vector3(x0, y, 0), new THREE.Vector3(x1, y, 0));
  bed.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(grid), new THREE.LineBasicMaterial({ color: '#b28441' })));
  render();
}

/* ---------- placing a design ---------- */
let placed = [];   // one matrix per copy
let fits = false;
function place() {
  if (!design) return;
  models.clear(); placed = [];
  const s = Math.max(1, Math.min(5000, +$('#scale').value || 100)) / 100;
  const n = Math.max(1, Math.min(50, Math.round(+$('#copies').value || 1)));
  const turn = new THREE.Matrix4().makeRotationFromQuaternion(design.quat).scale(new THREE.Vector3(s, s, s));
  const box = new THREE.Box3(), v = new THREE.Vector3(), p = design.geom.attributes.position;
  for (let i = 0; i < p.count; i++) box.expandByPoint(v.fromBufferAttribute(p, i).applyMatrix4(turn));
  const size = box.getSize(new THREE.Vector3()), mid = box.getCenter(new THREE.Vector3());
  const [a, b, c, d] = setup.area, gap = $('#brim').checked ? 14 : 5, edge = $('#brim').checked ? 6 : 0;
  const W = c - a - edge * 2, D = d - b - edge * 2;
  const perRowMax = Math.max(1, Math.floor((W + gap) / (size.x + gap)));
  let cols = Math.min(perRowMax, Math.max(1, Math.ceil(Math.sqrt(n * (size.y + gap) / (size.x + gap)))));
  while (cols < perRowMax && Math.ceil(n / cols) * (size.y + gap) - gap > D) cols++;
  const rows = Math.ceil(n / cols), usedW = cols * (size.x + gap) - gap, usedD = rows * (size.y + gap) - gap;
  const cx = (a + c) / 2, cy = (b + d) / 2;
  for (let i = 0; i < n; i++) {
    const x = cx - usedW / 2 + size.x / 2 + (i % cols) * (size.x + gap), y = cy - usedD / 2 + size.y / 2 + Math.floor(i / cols) * (size.y + gap);
    const m = new THREE.Matrix4().makeTranslation(x - mid.x, y - mid.y, -box.min.z).multiply(turn);
    placed.push(m);
    const mesh = new THREE.Mesh(design.geom, modelMat); mesh.matrixAutoUpdate = false; mesh.matrix.copy(m); mesh.updateMatrixWorld(true); models.add(mesh);
  }
  fits = usedW <= W + 0.05 && usedD <= D + 0.05 && size.z <= 250;
  modelMat.color.set(fits ? '#2a66bd' : '#b3261e');
  const f = (q) => q.toFixed(q < 10 ? 2 : 1), out = $('#dims');
  let text = `${f(size.x)} × ${f(size.y)} × ${f(size.z)} mm`;
  if (!fits) text += size.z > 250 ? ', too tall' : n > 1 ? ', too many for the plate' : ', too big for the plate';
  else if (Math.max(size.x, size.y, size.z) < 5) text += ', very small. If it was drawn in inches, set the size to 2540%.';
  out.textContent = text; out.className = fits ? '' : 'bad';
  $('#slice').disabled = !fits;
  render();
}
['#scale', '#copies'].forEach((i) => $(i).addEventListener('input', place));
$('#brim').addEventListener('change', place);
$$('[data-rot]').forEach((b) => b.addEventListener('click', () => {
  const axis = { x: [1, 0, 0], y: [0, 1, 0], z: [0, 0, 1] }[b.dataset.rot];
  design.quat.premultiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(...axis), Math.PI / 2)); place();
}));
$('#resetPlace').addEventListener('click', () => { design.quat.identity(); $('#scale').value = 100; $('#copies').value = 1; place(); });

let picking = false, down = null;
function setPicking(on) { picking = on; $('#layFlat').classList.toggle('on', on); $('#layFlat').textContent = on ? 'Now click a side' : 'Lay on a side'; view.classList.toggle('pick', on); }
$('#layFlat').addEventListener('click', () => setPicking(!picking));
view.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; });
view.addEventListener('pointerup', (e) => {
  if (!picking || !design || !down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;
  const r = view.getBoundingClientRect(), ray = new THREE.Raycaster();
  ray.setFromCamera(new THREE.Vector2((e.clientX - r.left) / r.width * 2 - 1, 1 - (e.clientY - r.top) / r.height * 2), camera);
  const hit = ray.intersectObjects(models.children)[0];
  if (!hit) return;
  const n = hit.face.normal.clone().transformDirection(hit.object.matrixWorld);
  design.quat.premultiply(new THREE.Quaternion().setFromUnitVectors(n, new THREE.Vector3(0, 0, -1)));
  setPicking(false); place();
});

/* One binary STL of everything on the plate, exactly as shown */
function bake() {
  const p = design.geom.attributes.position, tris = p.count / 3, buf = new ArrayBuffer(84 + 50 * tris * placed.length), dv = new DataView(buf), v = new THREE.Vector3();
  dv.setUint32(80, tris * placed.length, true);
  let o = 84;
  for (const m of placed) for (let i = 0; i < p.count; i += 3) {
    o += 12;
    for (let k = 0; k < 3; k++) { v.fromBufferAttribute(p, i + k).applyMatrix4(m); dv.setFloat32(o, v.x, true); dv.setFloat32(o + 4, v.y, true); dv.setFloat32(o + 8, v.z, true); o += 12; }
    o += 2;
  }
  return buf;
}

/* ---------- opening designs ---------- */
async function openDesign(name, url, extra = {}) {
  say('#sliceMsg', 'Opening ' + name + '…');
  const r = await api(url, { raw: true });
  const raw = await r.arrayBuffer();
  let g = new STLLoader().parse(raw);
  if (g.index) g = g.toNonIndexed();
  if (!g.attributes.position?.count) throw new Error('That design has no shape in it.');
  design = { name, geom: g, raw, quat: new THREE.Quaternion() };
  if (extra.quality) choose('quality', extra.quality);
  if (extra.first) { choose('supports', 'none'); $('#brim').checked = false; }
  $('#scale').value = 100; $('#copies').value = 1;
  $('#designName').textContent = name.replace(/\.[^.]+$/, '');
  $('#viewEmpty').hidden = true;
  showResult(null); setPicking(false); place(); say('#sliceMsg', '');
  $$('#designList button, #testList button').forEach((b) => b.classList.toggle('on', (b.dataset.name || b.dataset.test) === (extra.key || name)));
}
const guard = (id, fn) => async (...a) => { try { await fn(...a); } catch (e) { say(id, e.message, 'bad'); } };

function drawDesigns(list) {
  const ul = $('#designList'); ul.replaceChildren();
  if (!list.length) ul.append(el('li', { className: 'none', textContent: 'Files you open are kept here.' }));
  for (const d of list) {
    const b = el('button', {}, d.name, el('small', { textContent: mb(d.size) })); b.dataset.name = d.name;
    b.addEventListener('click', guard('#sliceMsg', () => openDesign(d.name, '/api/design/' + encodeURIComponent(d.name))));
    ul.append(el('li', {}, b));
  }
}
const TESTS = { 'first-layer': ['First-layer test', { quality: 'standard', first: true }], cube: ['20mm cube', {}], steps: ['Step block', {}], heart: ['Heart', {}], celtic: ['Celtic heart', {}] };
$$('#testList button').forEach((b) => b.addEventListener('click', guard('#sliceMsg', () => {
  const [n, x] = TESTS[b.dataset.test]; return openDesign(n, '/api/test/' + b.dataset.test, { ...x, key: b.dataset.test });
})));
const importFile = guard('#sliceMsg', async (file) => {
  if (!file) return;
  if (!$('#resultPane').hidden) showResult(null);
  say('#sliceMsg', 'Reading ' + file.name + '…');
  const r = await api('/api/import', { method: 'POST', body: file, headers: { 'X-Filename': encodeURIComponent(file.name) } });
  if (r.kind === 'gcode') { design = null; models.clear(); $$('#designList button, #testList button').forEach((b) => b.classList.remove('on')); $('#viewEmpty').hidden = true; say('#sliceMsg', ''); await showResult(r); return; }
  if (r.kind === 'zip') {
    await refreshSetup(); await openDesign(r.names[0], '/api/design/' + encodeURIComponent(r.names[0]));
    if (r.names.length > 1) say('#sliceMsg', `${r.names.length} designs were in that ZIP. This is the first. The rest are in the list on the left.`);
    return;
  }
  await refreshSetup(); await openDesign(r.name, '/api/design/' + encodeURIComponent(r.name));
});
$('#file').addEventListener('change', (e) => { importFile(e.target.files[0]); e.target.value = ''; });
addEventListener('dragover', (e) => { e.preventDefault(); $('#drop').classList.add('over'); });
addEventListener('dragleave', (e) => { if (!e.relatedTarget) $('#drop').classList.remove('over'); });
addEventListener('drop', (e) => { e.preventDefault(); $('#drop').classList.remove('over'); show('print'); importFile(e.dataTransfer.files[0]); });

/* ---------- print settings ---------- */
function choose(key, v) {
  job[key] = v;
  $$(`#${key} button`).forEach((b) => { b.classList.toggle('on', b.dataset.v === v); b.setAttribute('aria-pressed', b.dataset.v === v); });
  if (key === 'material') { const m = setup.materials[v]; $('#matNote').textContent = `Nozzle ${m.first} °C, bed ${m.bed} °C. ${m.note}`; }
  if (key === 'pace') $('#paceNote').textContent = setup.pace[v].note;
  if (key === 'strength') { const s = setup.strength[v]; $('#strNote').textContent = `${s.walls} walls, ${s.infill}% filled inside.`; }
}
function drawChoices() {
  const fill = (key, items) => { $('#' + key).replaceChildren(...items.map(([v, label, sub]) => { const b = el('button', { type: 'button' }, label, ...(sub ? [el('small', { textContent: sub })] : [])); b.dataset.v = v; return b; })); };
  fill('material', Object.keys(setup.materials).map((k) => [k, k]));
  fill('quality', Object.entries(setup.quality).map(([k, q]) => [k, q.name, q.layer.toFixed(2) + ' mm']));
  fill('pace', Object.entries(setup.pace).map(([k, q]) => [k, q.name]));
  fill('strength', Object.entries(setup.strength).map(([k, q]) => [k, q.name]));
  for (const k of ['material', 'quality', 'pace', 'strength', 'supports']) {
    $('#' + k).addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) choose(k, b.dataset.v); });
    choose(k, job[k]);
  }
}
$('#slice').addEventListener('click', guard('#sliceMsg', async () => {
  const b = $('#slice'); b.disabled = true; b.textContent = 'Preparing…'; say('#sliceMsg', 'Working out every layer. Big or detailed models can take a few minutes.');
  try {
    const j = { ...job, brim: $('#brim').checked, nozzle_shift: +$('#shift').value || 0, name: design.name };
    const r = await api('/api/slice', { method: 'POST', body: bake(), headers: { 'X-Job': btoa(unescape(encodeURIComponent(JSON.stringify(j)))) } });
    r.keep = { name: design.name.replace(/\.[^.]+$/, ''), settings: { ...job, brim: j.brim, nozzle_shift: j.nozzle_shift }, placement: { quat: design.quat.toArray(), scale: +$('#scale').value, copies: +$('#copies').value }, raw: design.raw, picture: await snapshot() };
    say('#sliceMsg', ''); await showResult(r, true);
  } finally { b.textContent = 'Prepare print'; b.disabled = !fits; }
}));

/* ---------- result, layer preview ---------- */
const TYPES = { outer: ['#143c78', 'Outer wall'], inner: ['#4f86d1', 'Inner wall'], fill: ['#c2491d', 'Infill'], solid: ['#1c6b43', 'Solid layer'], support: ['#7b3fa0', 'Support'], other: ['#33383f', 'Brim and start line'] };
const typeOf = (t) => /external|overhang|outer/i.test(t) ? 'outer' : /perimeter|wall|gap/i.test(t) ? 'inner' : /support/i.test(t) ? 'support' : /solid|bridge|top|skin|ironing/i.test(t) ? 'solid' : /infill|fill/i.test(t) ? 'fill' : 'other';
let layerEnds = [], pathLine = null;
function drawPaths(text) {
  const pos = [], col = [], used = new Set(), C = Object.fromEntries(Object.entries(TYPES).map(([k, v]) => [k, new THREE.Color(v[0])]));
  let x = 0, y = 0, z = 0, e = 0, rel = false, erel = false, type = 'other', lastZ = null;
  layerEnds = [];
  const marked = text.includes('\n;LAYER:');
  const cut = () => { if (lastZ !== null && pos.length / 3 > (layerEnds.at(-1)?.end || 0)) layerEnds.push({ end: pos.length / 3, z: lastZ }); };
  let started = false;
  for (const raw of text.split('\n')) {
    if (raw[0] === ';') { if (raw.startsWith(';LAYER:')) { if (started) cut(); started = true; } const m = /^;\s*TYPE:(.*)/.exec(raw); if (m) type = typeOf(m[1]); continue; }
    const c = raw.split(/[\s;]/, 1)[0];
    if (c === 'G1' || c === 'G0') {
      let nx = x, ny = y, nz = z, ne = e;
      for (const w of raw.split(';')[0].split(/\s+/)) { const v = parseFloat(w.slice(1)); if (Number.isNaN(v)) continue;
        if (w[0] === 'X') nx = rel ? x + v : v; else if (w[0] === 'Y') ny = rel ? y + v : v; else if (w[0] === 'Z') nz = rel ? z + v : v; else if (w[0] === 'E') ne = rel || erel ? e + v : v; }
      if (ne > e + 1e-6 && (nx !== x || ny !== y)) {
        if (lastZ === null || Math.abs(nz - lastZ) > 1e-3) { if (!marked) cut(); lastZ = nz; }
        const k = C[type]; pos.push(x, y, z, nx, ny, nz); col.push(k.r, k.g, k.b, k.r, k.g, k.b); used.add(type);
      }
      x = nx; y = ny; z = nz; e = ne;
    } else if (c.startsWith('G28')) { x = y = z = 0; } else if (c.startsWith('G92')) { const m = /E(-?[\d.]+)/.exec(raw); if (m) e = +m[1]; }
    else if (c === 'G90') rel = false; else if (c === 'G91') rel = true; else if (c === 'M82') erel = false; else if (c === 'M83') erel = true;
  }
  cut();
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  pathLine = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true }));
  paths.clear(); paths.add(pathLine);
  $('#legend').replaceChildren(...Object.entries(TYPES).filter(([k]) => used.has(k)).map(([, v]) => { const i = el('i'); i.style.background = v[0]; return el('span', {}, i, v[1]); }));
  $('#layer').max = Math.max(1, layerEnds.length); $('#layer').value = layerEnds.length; setLayer();
}
function setLayer() {
  const n = +$('#layer').value, l = layerEnds[n - 1];
  if (!l || !pathLine) return;
  pathLine.geometry.setDrawRange(0, l.end); $('#layerOut').textContent = `${n} of ${layerEnds.length}, ${l.z.toFixed(2)} mm`; render();
}
$('#layer').addEventListener('input', setLayer);

async function showResult(r, sliced = false) {
  result = r;
  $('#setupPane').hidden = !!r; $('#resultPane').hidden = !r;
  $('#placeBar').hidden = !!r || !design; $('#layerBar').hidden = !r;
  models.visible = !r; paths.visible = !!r;
  if (!r) { resize(); return; }
  $('#resName').textContent = r.name; $('#openSlicer').hidden = !sliced;
  const facts = [['Time', r.time || 'Not stated'], ['Filament', r.grams ? `${(+r.grams).toFixed(0)} g` : `${r.filament_m} m`], ['Height', `${r.height} mm`], ['Layers', r.layers]];
  if (r.cost && +r.cost) facts.push(['Filament cost', '£' + (+r.cost).toFixed(2)]);
  $('#facts').replaceChildren(...facts.map(([a, b]) => el('div', {}, el('dt', { textContent: a }), el('dd', { textContent: b }))));
  const items = r.checks.map((c) => el('li', { className: c.level === 'stop' ? 'stop-i' : c.level, textContent: c.text }));
  (r.warnings || []).forEach((w) => items.push(el('li', { className: 'warn', textContent: w })));
  $('#checks').replaceChildren(...items);
  say('#cardMsg', ''); say('#keepMsg', ''); $('#keepPart').hidden = !!r.part; cardSig = ''; pollCards();
  const g = await api('/api/gcode/' + r.job, { raw: true }); drawPaths(await g.text()); resize();
}
$('#back').addEventListener('click', () => { showResult(null); if (!design) { $('#viewEmpty').hidden = false; } });
$('#openSlicer').addEventListener('click', guard('#cardMsg', () => post('/api/slicer/open')));

/* ---------- parts library ---------- */
function snapshot() {
  if (!renderer) return null;
  render();   // the picture has to be read in the same moment as it is drawn
  const from = renderer.domElement, c = el('canvas', { width: 480, height: 360 }), k = Math.max(480 / from.width, 360 / from.height);
  c.getContext('2d').drawImage(from, (480 - from.width * k) / 2, (360 - from.height * k) / 2, from.width * k, from.height * k);
  return new Promise((ok) => c.toBlob(ok, 'image/png'));
}
async function keep() {
  const r = result;
  if (!r || r.part) return;
  const k = r.keep || { name: r.name.replace(/\.[^.]+$/, ''), settings: {}, placement: {}, raw: new ArrayBuffer(0) };
  const meta = { job: r.job, name: k.name, settings: k.settings, placement: k.placement };
  const got = await api('/api/library/save', { method: 'POST', body: k.raw, headers: { 'X-Part': btoa(unescape(encodeURIComponent(JSON.stringify(meta)))) } });
  r.part = got.id; $('#keepPart').hidden = true;
  if (k.picture) await api('/api/library/picture/' + got.id, { method: 'POST', body: k.picture }).catch(() => {});
}
$('#keepPart').addEventListener('click', guard('#keepMsg', async () => { await keep(); say('#keepMsg', 'Saved in your library.', 'good'); }));

const day = (t) => new Date(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
const describe = (s) => [s.material, s.quality && setup.quality[s.quality]?.name + ' layers', s.pace && setup.pace[s.pace]?.name, s.strength && setup.strength[s.strength]?.name + ' strength', s.supports && s.supports !== 'none' && 'supports', s.brim && 'brim', s.nozzle_shift && `nozzle ${s.nozzle_shift > 0 ? '+' : ''}${s.nozzle_shift} °C`].filter(Boolean).join(', ') || 'Ready-made print file';
async function printAgain(id, v) {
  if (v === undefined) return openPart(id);   // only downloaded so far: there is no print file to use
  const r = await post('/api/library/load', { id, v });
  r.part = id; design = null; models.clear(); $('#viewEmpty').hidden = true; show('print'); await showResult(r);
}
async function openPart(id, v) {
  const p = (await api('/api/library')).find((x) => x.id === id), ver = p?.versions.find((x) => x.v === v) || p?.versions.at(-1);
  if (!p) throw new Error('That part is no longer in the library.');
  if (!p.model) return printAgain(id, ver.v);
  show('print'); await openDesign(p.name, `/api/library/${id}/model`);
  if (!ver) return;
  for (const k of ['material', 'quality', 'pace', 'strength', 'supports']) if (ver.settings[k]) choose(k, ver.settings[k]);
  $('#brim').checked = !!ver.settings.brim; $('#shift').value = ver.settings.nozzle_shift || 0;
  if (ver.placement.quat) design.quat.fromArray(ver.placement.quat);
  $('#scale').value = ver.placement.scale || 100; $('#copies').value = ver.placement.copies || 1; place();
}
let opened = null;
async function drawLibrary() {
  const all = await api('/api/library').catch((e) => { say('#libMsg', e.message, 'bad'); return []; }), want = $('#libFind').value.trim().toLowerCase();
  const list = all.filter((p) => (p.name + ' ' + p.notes).toLowerCase().includes(want)), box = $('#libGrid'); box.replaceChildren();
  if (!list.length) box.append(el('p', { className: 'hint', textContent: all.length ? 'Nothing matches that.' : 'Nothing here yet. Prepare a print and copy it to a card, or press Save to library.' }));
  for (const p of list) {
    const prints = p.versions.flatMap((x) => x.prints.map((q) => ({ ...q, v: x.v }))).sort((a, b) => b.when.localeCompare(a.when)), last = p.versions.find((x) => x.v === prints[0]?.v) || p.versions.at(-1);
    const act = (fn) => guard('#libMsg', async () => { say('#libMsg', ''); await fn(); });
    const pic = el('img', { alt: '', loading: 'lazy' }); pic.onerror = () => { pic.style.visibility = 'hidden'; };
    api(`/api/library/${p.id}/picture`, { raw: true }).then((r) => r.blob()).then((b) => { pic.src = URL.createObjectURL(b); }).catch(() => pic.onerror());
    const again = el('button', { className: 'primary', textContent: prints.length ? 'Print again' : last ? 'Print' : 'Get ready to print' }), change = el('button', { textContent: 'Open and change', hidden: !p.model || !last });
    again.onclick = act(() => printAgain(p.id, last?.v)); change.onclick = act(() => openPart(p.id, last.v));
    const f = last?.facts || {}, card = el('article', { className: 'panel part' }, pic, el('h2', { textContent: p.name }),
      el('p', { className: 'hint', textContent: prints.length ? `Printed ${prints.length === 1 ? 'once' : prints.length + ' times'}, last on ${day(prints[0].when)}` : last ? 'Not printed yet' : 'Downloaded, not prepared yet' }),
      el('p', { className: 'hint', textContent: [last ? describe(last.settings) : 'Choose the size and settings first', f.time, f.grams && `${(+f.grams).toFixed(0)} g`].filter(Boolean).join(' · ') }), el('div', { className: 'btns' }, again, change));
    const more = el('details', { open: opened === p.id }, el('summary', { textContent: 'History and notes' })); more.addEventListener('toggle', () => { if (more.open) opened = p.id; else if (opened === p.id) opened = null; });
    for (const x of [...p.versions].reverse()) {
      const mark = (r, label) => { const b = el('button', { textContent: label, className: x.result === r ? 'on' : '' }); b.onclick = act(async () => { await post('/api/library/update', { id: p.id, v: x.v, result: x.result === r ? '' : r }); drawLibrary(); }); return b; };
      const use = el('button', { textContent: 'Print this one' }); use.onclick = act(() => printAgain(p.id, x.v));
      more.append(el('div', { className: 'ver' }, el('b', { textContent: describe(x.settings) }), el('small', { textContent: [x.facts?.time, x.facts?.grams && `${(+x.facts.grams).toFixed(1)} g`, x.placement.scale && x.placement.scale !== 100 && `${x.placement.scale}% size`, x.placement.copies > 1 && `${x.placement.copies} copies`].filter(Boolean).join(' · ') }),
        el('small', { textContent: x.prints.length ? 'Put on the card ' + x.prints.map((q) => day(q.when)).join(', ') : 'Not printed yet' }), el('div', { className: 'btns verb' }, el('span', { textContent: 'How did it come out?' }), mark('good', 'Good'), mark('bad', 'Not right'), ...(p.versions.length > 1 ? [use] : []))));
    }
    const name = el('input', { value: p.name, maxLength: 80 }), notes = el('textarea', { value: p.notes, rows: 3, placeholder: 'What it is for, what to change next time' }), link = el('input', { value: p.source || '', placeholder: 'https://' });
    const saveB = el('button', { textContent: 'Save notes' }), rem = el('button', { textContent: 'Remove from library' });
    saveB.onclick = act(async () => { await post('/api/library/update', { id: p.id, name: name.value, notes: notes.value, source: link.value }); await drawLibrary(); say('#libMsg', 'Saved.', 'good'); });
    rem.onclick = () => { if (rem.dataset.sure) act(async () => { await post('/api/library/remove', { id: p.id }); await drawLibrary(); say('#libMsg', `${p.name} was moved to the Removed folder inside Library. Nothing is deleted.`, 'good'); })(); else { rem.dataset.sure = 1; rem.textContent = 'Press again to remove'; } };
    more.append(el('label', {}, 'Name', name), el('label', {}, 'Notes', notes), el('label', {}, 'Where it came from', link), el('div', { className: 'btns' }, saveB, rem)); card.append(more); box.append(card);
  }
}
$('#libFind').addEventListener('input', drawLibrary);
$('#libFolder').addEventListener('click', guard('#libMsg', () => post('/api/folder', { which: 'library' })));
/* Opened from Hearth at a particular part */
async function followLink() {
  const [what, id] = location.hash.slice(1).split('='); history.replaceState(null, '', '/');
  if (what === 'library') show('library');
  else if (id && (what === 'part' || what === 'again')) { show('library'); await guard('#libMsg', async () => { const p = (await api('/api/library')).find((x) => x.id === id); if (!p) throw new Error('That part is no longer in the library.'); const v = (p.versions.filter((x) => x.prints.length).sort((a, b) => b.prints.at(-1).when.localeCompare(a.prints.at(-1).when))[0] || p.versions.at(-1))?.v; await (what === 'part' ? openPart(id, v) : printAgain(id, v)); })(); }
}

/* ---------- memory card ---------- */
let cardSig = '';
async function pollCards() {
  if (!result || $('#page-print').hidden) return;
  const list = await api('/api/cards').catch(() => null);
  if (!list || !result) return;
  const sig = JSON.stringify(list.map((c) => [c.root, c.free, c.files.length])) + result.job;
  if (sig === cardSig) return;
  cardSig = sig;
  const box = $('#cardBox'); box.replaceChildren();
  if (!list.length) { box.append(el('p', { className: 'hint', textContent: "Put the printer's memory card in the laptop. It shows up here by itself." })); return; }
  for (const c of list) {
    const name = el('input', { value: result.card_name.replace(/\.gcode$/, ''), maxLength: 28 }); name.setAttribute('aria-label', 'File name on the card');
    const go = el('button', { className: 'primary', textContent: 'Copy to card', disabled: !result.ok }), out = el('button', { textContent: 'Eject' });
    const copy = async (replace) => {
      go.disabled = true; say('#cardMsg', 'Copying and checking…');
      try { await keep(); const r = await post('/api/cards/copy', { job: result.job, root: c.root, name: name.value, replace }); say('#cardMsg', `${r.name} is on the card and checked. Press Eject before pulling it out.`, 'good'); go.textContent = 'Copy to card'; go.onclick = () => copy(false); }
      catch (e) { if (e.exists) { say('#cardMsg', e.message + ' Press again to replace it.', 'bad'); go.textContent = 'Replace it'; go.onclick = () => copy(true); } else say('#cardMsg', e.message, 'bad'); }
      go.disabled = !result.ok;
    };
    go.onclick = () => copy(false);
    name.addEventListener('input', () => { go.textContent = 'Copy to card'; go.onclick = () => copy(false); });
    out.onclick = guard('#cardMsg', async () => { await post('/api/cards/eject', { root: c.root }); say('#cardMsg', 'Safe to take the card out.', 'good'); cardSig = ''; pollCards(); });
    const row = el('div', { className: 'cardrow' }, el('b', { textContent: `${c.label} (${c.root.replace(/\\$/, '')})` }), el('small', { textContent: `${mb(c.free)} free, ${c.files.length} print file${c.files.length === 1 ? '' : 's'} on it` }));
    if (!c.fs_ok) row.append(el('small', { className: 'msg bad', textContent: `This card is formatted as ${c.fs}. The printer needs FAT32. See "Memory card" in the manual.` }));
    const self = el('button', { textContent: 'Copy as self-starting (home, level, print)', disabled: !result.ok, title: 'For use without the touchscreen: starts when the printer is switched on with the card in' });
    self.onclick = guard('#cardMsg', async () => {
      self.disabled = true; say('#cardMsg', 'Copying and checking…');
      try { await keep(); await post('/api/cards/copy', { job: result.job, root: c.root, self: true }); say('#cardMsg', 'Ready. Eject the card, put it in the printer while it is off, then switch on. It beeps, waits 10 seconds, warms the bed, homes, levels at 16 points, beeps twice, then prints.', 'good'); } finally { self.disabled = !result.ok; }
    });
    row.append(name, el('div', { className: 'btns' }, go, self, out)); box.append(row);
  }
}
setInterval(pollCards, 2500);

/* Running the printer from the card alone, with no screen or USB */
let selfRoot = null;
async function pollSelf() {
  if ($('#page-control').hidden || !$('#selfBox').open) return;
  const list = await api('/api/cards').catch(() => null);
  if (!list) return;
  const c = list[0]; selfRoot = c ? c.root : null;
  $('#selfCard').textContent = !c ? 'Put the memory card in the laptop.' : `${c.label} (${c.root.replace(/\\$/, '')}) is in the laptop. ${c.self ? 'It has a self-start file on it.' : 'It has no self-start file.'}${c.fs_ok ? '' : ` It is formatted as ${c.fs}, but the printer needs FAT32.`}`;
  $$('[data-self]').forEach((b) => { b.disabled = !c || (b.dataset.self === 'remove' ? !c.self : !c.fs_ok); }); $('#selfEject').disabled = !c;
}
setInterval(pollSelf, 2000);
$('#selfBox').addEventListener('toggle', pollSelf);
const SELF_DONE = { test: 'Movement test is on the card.', measure: 'Plate measuring job is on the card.', full: 'Full self-test is on the card.', load: 'Filament change is on the card.', remove: 'Self-start file removed.' };
$$('[data-self]').forEach((b) => b.addEventListener('click', guard('#selfMsg', async () => {
  const kind = b.dataset.self; await post('/api/cards/self', { root: selfRoot, kind, material: b.dataset.mat });
  say('#selfMsg', SELF_DONE[kind] + (kind === 'remove' ? '' : ' Press Eject, put it in the printer while it is off, then switch on.'), 'good'); pollSelf();
})));
$('#selfEject').addEventListener('click', guard('#selfMsg', async () => { await post('/api/cards/eject', { root: selfRoot }); say('#selfMsg', 'Safe to take the card out.', 'good'); pollSelf(); }));
$('#selfPrint').addEventListener('click', () => $('[data-page=print]').click());

/* ---------- control ---------- */
let wasSilent = false;
let portSig = '', auto = true, autoTries = 0, autoAt = 0;
let P = {}, lastLog = 0, step = 10, connSig = '';
async function drawConnection(force) {
  const sig = P.connected + '|' + P.reconnecting + '|' + P.estopped;
  if (!force && sig === connSig) return;
  connSig = sig;
  const box = $('#connBox');
  if (P.connected) {
    const b = el('button', { textContent: 'Disconnect' });
    b.onclick = guard('#ctlMsg', async () => { auto = false; b.disabled = true; b.textContent = 'Heaters off, then disconnecting…'; const r = await post('/api/printer/disconnect'); say('#ctlMsg', r.safe ? 'Disconnected.' : 'The printer did not confirm its heaters are off. Switch it off at its power switch.', r.safe ? '' : 'bad'); connSig = ''; });
    box.replaceChildren(el('span', { textContent: P.reconnecting ? 'USB dropped, retrying…' : 'Connected on ' + P.port }), b); return;
  }
  const found = await api('/api/ports').catch(() => ({ ports: [], problem: '' })), ports = found.ports;
  portSig = JSON.stringify(found);
  const sel = el('select', {}, ...ports.map((p) => el('option', { value: p.port, textContent: p.name }))); sel.setAttribute('aria-label', 'USB port');
  const go = el('button', { className: 'primary', textContent: 'Connect' }), again = el('button', { textContent: 'Look again' });
  again.onclick = () => drawConnection(true);
  go.onclick = guard('#ctlMsg', async () => { go.disabled = true; say('#ctlMsg', 'Connecting…'); try { await post('/api/printer/connect', { port: sel.value }); say('#ctlMsg', ''); } finally { go.disabled = false; } });
  box.replaceChildren(...(ports.length ? [sel, go] : [el('span', { textContent: found.problem || 'Looking for the printer on USB…' })]), again);
}
/* Finds the printer by itself: looks every 3 seconds and connects to a CH340 port when one turns up */
setInterval(async () => {
  if (!P.log || P.connected) { if (P.connected) autoTries = 0; return; }
  const found = await api('/api/ports').catch(() => null);
  if (!found || P.connected) return;
  const sig = JSON.stringify(found);
  if (sig !== portSig) { autoTries = 0; autoAt = 0; if (!$('#page-control').hidden) await drawConnection(true); portSig = sig; if (found.ports.length) auto = true; }
  const port = found.ports.find((p) => p.likely);
  if (!port || !auto || autoTries >= 6 || Date.now() < autoAt) return;
  autoTries++; autoAt = Date.now() + 8000;
  say('#ctlMsg', `Found the printer on ${port.port}. Connecting…`);
  try { await post('/api/printer/connect', { port: port.port }); say('#ctlMsg', ''); }
  catch (e) { if (!/Already connected/.test(e.message)) say('#ctlMsg', e.message + (autoTries < 6 ? ' Trying again by itself.' : ''), 'bad'); }
}, 3000);
function onState(s) {
  P = s; const live = s.connected && !s.estopped && !s.reconnecting;
  $('#ctlGrid').classList.toggle('off', !live);
  $$('#ctlGrid button, #ctlGrid input').forEach((b) => { b.disabled = !live; });
  $('#railStop').hidden = !s.connected || s.estopped;
  const t = s.temps, d = (v) => t && s.connected && !s.silent ? Math.round(v) + '°' : '--';
  $('#tNozzle').textContent = d(t?.nozzle); $('#tBed').textContent = d(t?.bed);
  const goal = (v, now) => !v ? 'off' : t && now >= v - 3 ? 'holding ' + v + '°' : 'heating to ' + v + '°';
  $('#tNozzleT').textContent = goal(s.want.nozzle, t?.nozzle); $('#tBedT').textContent = goal(s.want.bed, t?.bed);
  $('#railState').textContent = s.estopped ? 'Stopped. Switch the printer off.' : !s.connected ? 'Printer not connected' : s.silent ? 'PRINTER NOT ANSWERING' : t ? `Nozzle ${d(t.nozzle)}, bed ${d(t.bed)}` : 'Waiting for printer';
  $('#pos').textContent = s.homed && s.pos ? `X ${s.pos.X.toFixed(1)}   Y ${s.pos.Y.toFixed(1)}   Z ${s.pos.Z.toFixed(1)} mm` : 'Position unknown. Press Home first.';
  if (s.silent) { say('#ctlMsg', 'The printer has stopped answering. If the nozzle or bed may be hot, switch the printer off now at its power switch. Otherwise unplug the USB cable, count to 5 and plug it back in. Workbench reconnects by itself.', 'bad'); wasSilent = true; }
  else if (wasSilent && s.connected) { wasSilent = false; say('#ctlMsg', 'The printer is answering again.', 'good'); }
  if (s.heat_state === 'unconfirmed') say('#ctlMsg', 'The printer did not confirm its heaters are off. Switch it off at its power switch.', 'bad');
  if (s.estopped) say('#ctlMsg', 'Emergency stop sent. Switch the printer off, check it, then switch on and reconnect.', 'bad');
  drawJob(s, live);
  const log = $('#log'), fresh = s.log.filter((l) => l.n > lastLog);
  if (fresh.length) { const stick = log.scrollTop + log.clientHeight > log.scrollHeight - 30; for (const l of fresh) log.append(el('div', { className: l.kind, textContent: l.text })); lastLog = s.log.at(-1).n; while (log.childElementCount > 200) log.firstChild.remove(); if (stick) log.scrollTop = log.scrollHeight; }
  if (!$('#page-control').hidden) drawConnection(false);
}
let filesSig = '', gridSig = '';
function drawJob(s, live) {
  const j = s.job, run = s.connected && j.printing;
  $('#jobIdle').hidden = run; $('#jobRun').hidden = !run;
  if (run) {
    const pct = j.total ? Math.min(100, j.done / j.total * 100) : 0;
    $('#jobName').textContent = (j.paused ? 'Paused: ' : 'Printing: ') + (j.file || 'file on the card');
    $('#jobBar').value = pct; $('#jobPct').textContent = j.done < 2000 ? 'Heating and homing first' : `${pct.toFixed(0)}% of the file`;
    $('#jobPause').textContent = j.paused ? 'Carry on' : 'Pause';
    $$('#ctlGrid button, #ctlGrid input').forEach((b) => { if (!b.closest('#jobRun')) b.disabled = true; });
  }
  const sig = JSON.stringify(s.files) + live + run;
  if (sig !== filesSig) {
    filesSig = sig;
    $('#cardFiles').replaceChildren(...(s.files || []).map((f) => {
      const b = el('button', { disabled: !live }, f.name, el('small', { textContent: 'Print this, ' + mb(f.size) }));
      b.onclick = () => { if (confirm(`Print ${f.name} now?\n\nIs the plate clear and firmly held, and are you staying nearby?`)) cmd('print', { id: f.id }); };
      return el('li', {}, b);
    }), ...(s.files && !s.files.length ? [el('li', { className: 'none', textContent: 'No print files on the card.' })] : []));
  }
  const g = JSON.stringify(s.grid);
  if (g !== gridSig) {
    gridSig = g; const box = $('#grid'); box.replaceChildren();
    if (s.grid.length) {
      const all = s.grid.flat(), range = Math.max(...all) - Math.min(...all);
      box.append(el('table', {}, ...[...s.grid].reverse().map((r) => el('tr', {}, ...r.map((v) => el('td', { textContent: v.toFixed(2) }))))),
        el('p', { className: 'hint', textContent: `Seen from the front. Highest to lowest: ${range.toFixed(2)} mm. ${range > 0.8 ? 'Over 0.8 mm: turn the corner knobs and level again.' : 'Within the 0.8 mm limit.'}` }));
    }
  }
  $('#hNow').textContent = s.offset === null ? '' : `Height setting: ${s.offset.toFixed(2)} mm`;
}
const cmd = (what, body) => guard('#ctlMsg', async () => { await post('/api/printer/' + what, body); if (!P.estopped) say('#ctlMsg', ''); })();
$('#railStop').addEventListener('click', () => cmd('stop'));
$('#cool').addEventListener('click', () => cmd('cool'));
$('#readCard').addEventListener('click', () => { say('#ctlMsg', 'Reading the card…'); cmd('card'); });
$('#jobPause').addEventListener('click', () => cmd(P.job.paused ? 'resume' : 'pause'));
$('#jobStop').addEventListener('click', () => { if (confirm('Stop this print? It cannot be picked up again.')) cmd('stopprint'); });
$('#level').addEventListener('click', () => cmd('level'));
$('#hGo').addEventListener('click', () => cmd('height'));
const setHeight = (how) => guard('#ctlMsg', async () => { const r = await post('/api/printer/setheight', { how }); say('#ctlMsg', `Height setting changed from ${r.old.toFixed(2)} to ${r.new.toFixed(2)} mm and saved. Press Go to the middle to check it.`, 'good'); });
$('#hSave').addEventListener('click', setHeight('paper')); $('#hLower').addEventListener('click', setHeight('lower'));
$('#home').addEventListener('click', () => cmd('home'));
$('#motors').addEventListener('click', () => cmd('motors'));
$$('[data-heat]').forEach((f) => f.addEventListener('submit', (e) => { e.preventDefault(); cmd('temp', { [f.dataset.heat]: +f.querySelector('input').value }); }));
$$('[data-feed]').forEach((b) => b.addEventListener('click', () => cmd('feed', { mm: +b.dataset.feed })));
$$('[data-fan]').forEach((b) => b.addEventListener('click', () => cmd('fan', { percent: +b.dataset.fan })));
$$('[data-jog]').forEach((b) => b.addEventListener('click', () => cmd('jog', { axis: b.dataset.jog[0], mm: b.dataset.jog[1] === '+' ? step : -step })));
function drawPresets() {
  $('#presets').replaceChildren(...Object.entries(setup.materials).map(([k, m]) => {
    const b = el('button', { textContent: k, title: `Nozzle ${m.other} °C, bed ${m.bed} °C`, disabled: true });
    b.onclick = () => cmd('temp', { nozzle: m.other, bed: m.bed }); return b;
  }));
}
$('#step').addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; step = +b.dataset.v; $$('#step button').forEach((x) => x.classList.toggle('on', x === b)); });
new EventSource('/api/events').onmessage = (e) => onState(JSON.parse(e.data));

/* ---------- settings ---------- */
function drawPlateSvg() {
  $('#maxPrint').textContent = `Largest print: ${+$('#pw').value - 8} × ${+$('#pd').value - 12} × 250 mm`;
  const [w, d, x, y] = ['#pw', '#pd', '#px', '#py'].map((i) => +$(i).value || 0);
  $('#plateSvg').innerHTML = `<rect width="255" height="255" fill="#23272d"/><rect x="${x}" y="${255 - y - d}" width="${w}" height="${d}" fill="#c4964f"/><text x="127" y="135" text-anchor="middle" font-size="17" fill="#16191d">${w} × ${d} mm</text><text x="127" y="266" text-anchor="middle" font-size="12" fill="#5a6370">front</text>`;
}
['#pw', '#pd', '#px', '#py'].forEach((i) => $(i).addEventListener('input', drawPlateSvg));
$('#workOut').addEventListener('click', guard('#setMsg', async () => {
  const [l, r, f, b] = ['#mL', '#mR', '#mF', '#mB'].map((i) => parseFloat($(i).value));
  if (![l, r, f, b].every((v) => v >= 20 && v <= 200)) throw new Error('Fill in all four measurements from the nozzle, each between 20 and 200 mm.');
  const span = (near, far) => { const lo = Math.max(0, 127.5 - near), hi = Math.min(255, 127.5 + far); return [lo, hi - lo]; };
  const [x, w] = span(l, r), [y, d] = span(f, b);
  $('#px').value = x; $('#pw').value = w; $('#py').value = y; $('#pd').value = d; drawPlateSvg();
  say('#setMsg', 'Worked out. Check the picture, then press Save settings.', 'good');
}));
async function refreshSetup() { setup = await api('/api/setup'); drawDesigns(setup.designs); return setup; }
function drawSettings() {
  const s = setup.settings;
  $('#pw').value = s.plate_w; $('#pd').value = s.plate_d; $('#px').value = s.plate_x; $('#py').value = s.plate_y; $('#price').value = s.price_per_kg; $('#slicerPath').value = s.slicer_path;
  $('#slicerState').textContent = setup.slicer ? 'Installed and ready: ' + setup.slicer : 'Not found. This free program works out the layers, so Workbench needs it to prepare prints.';
  $('#installSlicer').hidden = !!setup.slicer; $('#homePath').textContent = setup.home; drawPlateSvg(); drawNotice();
}
function drawNotice() {
  const n = $('#notice'); n.replaceChildren();
  if (!setup.slicer) {
    const b = el('button', { className: 'primary', textContent: 'Install it' }); b.onclick = installSlicer;
    n.append(el('span', { textContent: 'One thing to add: PrusaSlicer, the free program that turns designs into layers.' }), b);
  } else if (!setup.settings.plate_checked) {
    const b = el('button', { textContent: 'Set plate size' }); b.onclick = () => show('settings');
    n.append(el('span', { textContent: `Measure your gold plate before the first print. ${setup.settings.plate_w} × ${setup.settings.plate_d} mm is only a stand-in.` }), b);
  }
  n.hidden = !n.childElementCount;
}
const recheck = async () => { await refreshSetup(); drawSettings(); drawBed(); if (design) place(); };
async function installSlicer() {
  try {
    await post('/api/slicer/install'); show('settings'); say('#setMsg', 'The installer has opened in its own window. This page notices when it has finished.');
    const t = setInterval(async () => { await recheck().catch(() => {}); if (setup.slicer) { clearInterval(t); say('#setMsg', 'PrusaSlicer is installed.', 'good'); } }, 5000);
  } catch (e) { show('settings'); say('#setMsg', e.message, 'bad'); }
}
$('#installSlicer').addEventListener('click', installSlicer);
$('#recheck').addEventListener('click', guard('#setMsg', async () => { await recheck(); say('#setMsg', setup.slicer ? 'PrusaSlicer is ready.' : 'Still not found.', setup.slicer ? 'good' : 'bad'); }));
$('#saveSettings').addEventListener('click', guard('#setMsg', async () => {
  await post('/api/settings', { plate_w: +$('#pw').value, plate_d: +$('#pd').value, plate_x: +$('#px').value, plate_y: +$('#py').value, price_per_kg: +$('#price').value, slicer_path: $('#slicerPath').value, plate_checked: true });
  await recheck(); if (result) showResult(null); say('#setMsg', 'Saved.', 'good');
}));
$$('[data-folder]').forEach((b) => b.addEventListener('click', guard('#setMsg', () => post('/api/folder', { which: b.dataset.folder }))));

(async () => {
  try { await refreshSetup(); drawChoices(); drawPresets(); drawSettings(); drawBed(); resize(); await followLink(); } catch (e) { say('#sliceMsg', e.message, 'bad'); }
})();
window.workbench = { get design() { return design; }, get result() { return result; }, scene, camera, controls };
