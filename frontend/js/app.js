import { api } from './api.js';
import { RegionEditor } from './editor.js';

// ------------------------------------------------------------------ state
const S = {
  catalog: null,
  project: null,
  step: 'photos',
  viewId: null,
  designId: null,
  estimate: null,
  calDraft: null,
  dirty: false,
  saving: null,          // in-flight save promise
  saveTimer: null,
  galleryOpen: false,
};
const STORE_KEY = 'facade.projects';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
const fmt = (n, d = 1) => Number(n).toLocaleString('en-IN', { maximumFractionDigits: d });
const fmtMoney = (n) => money.format(n || 0);
const shortMoney = (n) => (n >= 1e7 ? `₹${(n / 1e7).toFixed(2)} Cr` : n >= 1e5 ? `₹${(n / 1e5).toFixed(2)} L` : fmtMoney(n));

function toast(msg, ms = 2600) {
  const t = $('toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove('show'), ms);
}

function rememberProject(id) {
  const ids = JSON.parse(localStorage.getItem(STORE_KEY) || '[]').filter((x) => x !== id);
  ids.unshift(id);
  localStorage.setItem(STORE_KEY, JSON.stringify(ids.slice(0, 50)));
}
function forgetProject(id) {
  const ids = JSON.parse(localStorage.getItem(STORE_KEY) || '[]').filter((x) => x !== id);
  localStorage.setItem(STORE_KEY, JSON.stringify(ids));
}

const view = () => S.project?.views.find((v) => v.id === S.viewId) || S.project?.views[0] || null;
const design = () => S.project?.designs.find((d) => d.id === S.designId) || S.project?.designs[0] || null;
const rtype = (t) => S.catalog.region_types[t] || S.catalog.region_types.other;
const matById = (id) => S.catalog.materials.find((m) => m.id === id);

// ------------------------------------------------------------------ saving
function setSaveState(text) { $('saveState').textContent = text; }

function markDirty({ rerender = true } = {}) {
  S.dirty = true;
  setSaveState('Unsaved');
  clearTimeout(S.saveTimer);
  S.saveTimer = setTimeout(() => save().then(() => rerender && afterSave()), 500);
}

async function save() {
  clearTimeout(S.saveTimer);
  if (S.saving) await S.saving;
  if (!S.dirty || !S.project) return;
  S.dirty = false;
  setSaveState('Saving…');
  const payload = JSON.parse(JSON.stringify(S.project));
  S.saving = api.saveProject(payload).then((res) => {
    S.project.version = res.version;
    // Server-derived fields (scale_info) refresh without clobbering edits made meanwhile.
    for (const v of res.views) {
      const local = S.project.views.find((x) => x.id === v.id);
      if (local) local.scale_info = v.scale_info;
    }
    setSaveState(S.dirty ? 'Unsaved' : 'Saved');
  }).catch((err) => {
    if (err.status === 409) {
      toast('This project was changed in another tab. Reloading the latest version.');
      S.dirty = false;
      // Deferred: openProject() awaits S.saving, which is this very promise.
      setTimeout(() => openProject(S.project.id, S.step), 0);
    } else {
      S.dirty = true;
      setSaveState('Save failed');
      toast(`Could not save: ${err.message}`);
    }
  }).finally(() => { S.saving = null; });
  return S.saving;
}

async function afterSave() {
  await refreshEstimate();
  if (S.step === 'structure') renderStructurePanel();
  if (S.step === 'design') { updateRender(); renderAssignments(); }
  if (S.step === 'estimate') renderEstimate();
}

async function refreshEstimate() {
  const d = design();
  if (!S.project || !d) { S.estimate = null; return; }
  try { S.estimate = await api.estimate(S.project.id, d.id); } catch { S.estimate = null; }
}

// ------------------------------------------------------------------ routing
function setHash() {
  // The active design is part of the URL so reloads and shared links keep it.
  const h = S.project ? `#/p/${S.project.id}/${S.step}${S.designId ? `/${S.designId}` : ''}` : '#/';
  if (location.hash !== h) history.replaceState(null, '', h);
}

function showScreen(name) {
  for (const s of document.querySelectorAll('.screen')) s.hidden = s.id !== name;
  const inProject = name !== 'home';
  $('steps').hidden = !inProject;
  $('projectTitle').hidden = !inProject;
  for (const b of document.querySelectorAll('.steps button')) b.classList.toggle('on', b.dataset.step === name);
}

async function goto(step) {
  if (!S.project) return goHome();
  if (step !== 'photos' && !S.project.views.length) {
    toast('Add at least one usable photo first.');
    step = 'photos';
  }
  await save();
  S.step = step;
  showScreen(step);
  setHash();
  if (step === 'photos') renderPhotos();
  if (step === 'structure') { renderStructure(); await refreshEstimate(); renderStructurePanel(); }
  if (step === 'design') { await refreshEstimate(); renderDesign(); }
  if (step === 'estimate') { await refreshEstimate(); renderEstimate(); }
}

async function goHome() {
  await save();
  S.project = null;
  showScreen('home');
  setHash();
  renderHome();
}

async function openProject(id, step, designId) {
  try {
    S.project = await api.getProject(id);
  } catch {
    forgetProject(id);
    toast('That project no longer exists.');
    return goHome();
  }
  rememberProject(id);
  S.dirty = false;
  S.viewId = S.project.views[0]?.id || null;
  const keep = designId || S.designId;
  S.designId = (S.project.designs.find((d) => d.id === keep) || S.project.designs[0])?.id || null;
  $('projectName').value = S.project.name;
  setSaveState('Saved');
  await goto(step || (S.project.views.length ? 'structure' : 'photos'));
}

// ------------------------------------------------------------------ home
async function renderHome() {
  const ids = JSON.parse(localStorage.getItem(STORE_KEY) || '[]');
  if (!ids.length) { $('recentWrap').hidden = true; return; }
  let list = [];
  try { list = await api.listProjects(ids); } catch { /* offline */ }
  $('recentWrap').hidden = !list.length;
  $('recentList').innerHTML = list.map((p) => `
    <button class="project-card" data-id="${esc(p.id)}">
      <div class="thumb" style="${p.thumb_view ? `background-image:url('${api.imageUrl(p.id, p.thumb_view)}')` : ''}"></div>
      <div class="meta"><strong>${esc(p.name)}</strong>
        <span>${p.views} photo${p.views === 1 ? '' : 's'} · ${p.designs} design${p.designs === 1 ? '' : 's'} · ${new Date(p.updated_at * 1000).toLocaleDateString()}</span>
      </div>
    </button>`).join('');
}

async function startWithFiles(files) {
  if (!files.length) return;
  const name = files[0].name.replace(/\.[^.]+$/, '').slice(0, 40) || 'My house';
  const p = await api.createProject(name);
  rememberProject(p.id);
  S.project = p;
  S.viewId = null;
  S.designId = p.designs[0].id;
  $('projectName').value = p.name;
  setSaveState('Saved');
  S.step = 'photos';
  showScreen('photos');
  setHash();
  renderPhotos();
  await uploadFiles(files);
}

// ------------------------------------------------------------------ photos
async function uploadFiles(files) {
  if (!files.length) return;
  await save();
  const status = $('uploadStatus');
  status.innerHTML = `<div class="notice">Checking ${files.length} file${files.length > 1 ? 's' : ''} and detecting structure…</div>`;
  try {
    const res = await api.upload(S.project.id, files);
    S.project = res.project;
    if (!S.viewId && S.project.views.length) S.viewId = S.project.views[0].id;
    let html = '';
    if (res.accepted.length) {
      html += `<div class="notice ok">Added ${res.accepted.length} photo${res.accepted.length > 1 ? 's' : ''}. `
        + `Found ${res.accepted.reduce((n, a) => n + a.regions, 0)} building regions to review.</div>`;
    }
    if (res.rejected.length) {
      html += `<div class="notice bad"><strong>Some files could not be used:</strong><ul>${res.rejected
        .map((r) => `<li><strong>${esc(r.file)}</strong>: ${esc(r.reason)}</li>`).join('')}</ul></div>`;
    }
    status.innerHTML = html;
    renderPhotos();
    if (res.accepted.length && S.project.views.length === res.accepted.length) {
      setTimeout(() => goto('structure'), 900);
    }
  } catch (err) {
    status.innerHTML = `<div class="notice bad">Upload failed: ${esc(err.message)}</div>`;
  }
}

function renderPhotos() {
  const views = S.project.views;
  $('viewGrid').innerHTML = views.length ? views.map((v) => {
    const q = v.quality || { checks: [], score: 0 };
    return `<div class="view-card" data-id="${v.id}">
      <img src="${api.imageUrl(S.project.id, v.id)}" alt="${esc(v.name)}" loading="lazy">
      <div class="body">
        <div class="row"><input value="${esc(v.name)}" data-rename="${v.id}" aria-label="Photo name">
          <button class="btn small danger" data-remove="${v.id}">Remove</button></div>
        <div class="checks">
          <span class="pill ${q.status}">Quality ${q.score}/100</span>
          ${q.checks.map((c) => `<span class="pill ${c.status}" title="${esc(c.message)}">${esc(c.check)}</span>`).join('')}
        </div>
        ${q.checks.filter((c) => c.status !== 'ok').map((c) => `<div class="small muted">${esc(c.message)}</div>`).join('')}
        <div class="small muted">${v.regions.length} regions · ${v.width}×${v.height}px · ${esc(v.detector)}</div>
      </div></div>`;
  }).join('') : '';
}

// ------------------------------------------------------------------ structure
let editor = null;

function ensureEditor() {
  if (editor) return editor;
  editor = new RegionEditor($('editor'), $('canvasHint'), {
    regionTypes: S.catalog.region_types,
    onChange: () => { renderRegionList(); markDirty(); },
    onSelect: () => { renderRegionList(); renderRegionProps(); },
    onCalibrate: (p1, p2) => { S.calDraft = { p1, p2 }; renderScaleCard(); $('calLen')?.focus(); },
  });
  editor.updateHint();
  return editor;
}

function fillViewSelect(sel) {
  sel.innerHTML = S.project.views.map((v) => `<option value="${v.id}">${esc(v.name)}</option>`).join('');
  sel.value = view()?.id || '';
  sel.hidden = S.project.views.length < 2;
}

function renderStructure() {
  const v = view();
  if (!v) return;
  S.viewId = v.id;
  fillViewSelect($('structView'));
  ensureEditor().setView(v, api.imageUrl(S.project.id, v.id));
  $('detectorNote').textContent = v.detector_note || '';
  renderStructurePanel();
}

function renderStructurePanel() {
  renderScaleCard();
  renderRegionList();
  // Don't rebuild the properties form under the user's cursor while they type.
  if (!$('regionProps').contains(document.activeElement)) renderRegionProps();
}

function areaMap() {
  const m = {};
  for (const r of S.estimate?.regions || []) m[r.region_id] = r;
  return m;
}

function renderRegionList() {
  const v = view();
  if (!v) return;
  const areas = areaMap();
  const order = Object.keys(S.catalog.region_types);
  const regions = [...v.regions].sort((a, b) => order.indexOf(a.type) - order.indexOf(b.type));
  $('regionList').innerHTML = regions.length ? regions.map((r) => {
    const a = areas[r.id];
    const t = rtype(r.type);
    const meas = !a ? '' : t.linear && r.type === 'railing' ? `${fmt(a.length_ft)} ft` : `${fmt(a.area_sqft, 0)} sq ft`;
    return `<li data-id="${r.id}" class="${r.id === editor?.selected ? 'sel' : ''} ${r.include === false ? 'excluded' : ''}">
      <span class="dot" style="background:${t.color}"></span>
      <span>${esc(r.label)}</span><span class="area">${meas}</span></li>`;
  }).join('') : '<li class="empty">No regions yet. Use Polygon or Rectangle to mark walls, windows and railings.</li>';
}

function renderRegionProps() {
  const v = view();
  const r = v?.regions.find((x) => x.id === editor?.selected);
  const box = $('regionProps');
  if (!r) { box.hidden = true; return; }
  box.hidden = false;
  const a = areaMap()[r.id];
  const t = rtype(r.type);
  const typeOpts = Object.entries(S.catalog.region_types)
    .map(([k, info]) => `<option value="${k}" ${k === r.type ? 'selected' : ''}>${esc(info.label)}</option>`).join('');
  box.innerHTML = `
    <div class="card-head"><h3>Selected region</h3>
      <button class="btn small danger" id="rpDelete">Delete</button></div>
    <div class="form">
      <label for="rpLabel">Name</label><input id="rpLabel" value="${esc(r.label)}">
      <label for="rpType">Type</label><select id="rpType">${typeOpts}</select>
      <label for="rpSides" title="How many faces get finished, e.g. 3 for a pillar against a wall, 4 if free-standing">Faces</label>
      <input id="rpSides" type="number" min="1" max="4" step="1" value="${r.sides ?? t.sides}">
      <label for="rpArea" title="If you know the real area, enter it - it overrides the photo measurement">Area override</label>
      <input id="rpArea" type="number" min="0" step="1" placeholder="sq ft (optional)" value="${r.area_override_sqft ?? ''}">
      ${t.linear ? `<label for="rpLen">Length override</label>
      <input id="rpLen" type="number" min="0" step="0.5" placeholder="running ft (optional)" value="${r.length_override_ft ?? ''}">` : ''}
      <label class="full"><input type="checkbox" id="rpInclude" ${r.include === false ? '' : 'checked'}> Include in estimate</label>
    </div>
    ${a ? `<p class="small muted" style="margin:8px 0 0">Measured: ${fmt(a.measured_area_sqft)} sq ft visible · ${fmt(a.length_ft)} ft wide · ${fmt(a.height_ft)} ft high${r.source === 'user' ? '' : ` · detected (${esc(r.source)}${r.confidence != null ? `, ${Math.round(r.confidence * 100)}%` : ''})`}</p>` : ''}`;
  const upd = (fn) => (e) => { fn(e.target); editor.draw(); renderRegionList(); markDirty(); };
  $('rpLabel').oninput = upd((el) => { r.label = el.value; });
  $('rpType').onchange = upd((el) => { r.type = el.value; r.sides = rtype(el.value).sides; renderRegionProps(); });
  $('rpSides').onchange = upd((el) => { r.sides = Math.max(1, Math.min(4, Number(el.value) || 1)); });
  $('rpArea').onchange = upd((el) => { r.area_override_sqft = el.value === '' ? null : Number(el.value); });
  if ($('rpLen')) $('rpLen').onchange = upd((el) => { r.length_override_ft = el.value === '' ? null : Number(el.value); });
  $('rpInclude').onchange = upd((el) => { r.include = el.checked; });
  $('rpDelete').onclick = () => editor.deleteSelected();
}

function renderScaleCard() {
  const v = view();
  const box = $('scaleCard');
  if (!v) return;
  if (S.calDraft) {
    box.innerHTML = `<h3>How long is the yellow line?</h3>
      <div class="presets">
        <button class="btn small" data-len="7">Door height (7 ft)</button>
        <button class="btn small" data-len="4">Window height (4 ft)</button>
        <button class="btn small" data-len="10">Floor to floor (10 ft)</button>
      </div>
      <div class="form"><label for="calLen">Length (ft)</label>
        <input id="calLen" type="number" min="0.5" step="0.1" placeholder="e.g. 7"></div>
      <div style="display:flex;gap:8px;margin-top:10px">
        <button class="btn primary small" id="calApply">Apply scale</button>
        <button class="btn small" id="calCancel">Cancel</button></div>`;
    const apply = (len) => {
      if (!(len > 0)) { toast('Enter the real length in feet.'); return; }
      v.scale = { p1: S.calDraft.p1, p2: S.calDraft.p2, length_ft: len };
      S.calDraft = null;
      editor.calDraft = null;
      editor.setTool('select');
      setToolButtons('select');
      renderScaleCard();
      markDirty();
      toast('Scale set. Areas will update.');
    };
    box.querySelectorAll('[data-len]').forEach((b) => { b.onclick = () => apply(Number(b.dataset.len)); });
    $('calApply').onclick = () => apply(Number($('calLen').value));
    $('calLen').onkeydown = (e) => { if (e.key === 'Enter') apply(Number(e.target.value)); };
    $('calCancel').onclick = () => { S.calDraft = null; editor.calDraft = null; editor.draw(); renderScaleCard(); };
    return;
  }
  const info = v.scale_info || {};
  const src = v.scale ? 'user' : info.source;
  const label = { user: ['Calibrated', 'ok'], 'auto-door': ['Estimated from door', 'warn'],
    'auto-window': ['Estimated from windows', 'warn'], default: ['Not calibrated', 'fail'] }[src] || ['Unknown', 'warn'];
  const note = v.scale ? `Reference line = ${v.scale.length_ft} ft.` : (info.note || '');
  box.innerHTML = `<div class="card-head"><h3>Scale</h3><span class="pill ${label[1]}">${label[0]}</span></div>
    <p class="small muted" style="margin:4px 0 8px">${esc(note)} Accurate scale is the biggest factor in cost accuracy.</p>
    <div style="display:flex;gap:8px">
      <button class="btn small" id="calStart">${v.scale ? 'Redraw reference' : 'Set reference length'}</button>
      ${v.scale ? '<button class="btn small" id="calClear">Clear</button>' : ''}</div>`;
  $('calStart').onclick = () => { editor.setTool('calibrate'); setToolButtons('calibrate'); };
  if ($('calClear')) $('calClear').onclick = () => { v.scale = null; editor.draw(); renderScaleCard(); markDirty(); };
}

function setToolButtons(tool) {
  document.querySelectorAll('[data-tool]').forEach((b) => b.classList.toggle('on', b.dataset.tool === tool));
}

// ------------------------------------------------------------------ design
function renderDesign() {
  const v = view();
  if (!v) return;
  S.viewId = v.id;
  if (!design()) return;
  S.designId = design().id;
  setHash();
  fillViewSelect($('designView'));
  renderDesignTabs();
  $('imgBefore').src = api.imageUrl(S.project.id, v.id);
  updateRender();
  renderAssignments();
  setGallery(false);
}

function renderDesignTabs() {
  const tabs = S.project.designs.map((d) =>
    `<button data-design="${d.id}" class="${d.id === S.designId ? 'on' : ''}">${esc(d.name)}</button>`).join('');
  $('designTabs').innerHTML = `${tabs}
    <button data-dact="new" title="Start a new design from scratch">+ New</button>
    <button data-dact="dup" title="Copy this design to try variations">Duplicate</button>
    <button data-dact="rename">Rename</button>
    ${S.project.designs.length > 1 ? '<button data-dact="del">Delete</button>' : ''}`;
}

function updateRender() {
  const v = view(), d = design();
  if (!v || !d) return;
  const url = api.renderUrl(S.project.id, v.id, d.id, `${S.project.version}`);
  const img = $('imgAfter');
  if (img.dataset.url === url) return;
  img.dataset.url = url;
  $('renderLoading').hidden = false;
  const pre = new Image();
  pre.onload = () => { if (img.dataset.url === url) { img.src = url; $('renderLoading').hidden = true; } };
  pre.onerror = () => { $('renderLoading').hidden = true; toast('Rendering failed.'); };
  pre.src = url;
}

function materialOptions(regionType, selected) {
  const recommended = [], other = [];
  for (const m of S.catalog.materials) (m.applies_to.includes(regionType) ? recommended : other).push(m);
  const group = (list) => {
    const cats = {};
    for (const m of list) (cats[m.category] ||= []).push(m);
    return Object.entries(cats).map(([c, ms]) => `<optgroup label="${esc(c)}">${ms.map((m) =>
      `<option value="${m.id}" ${m.id === selected ? 'selected' : ''}>${esc(m.name)}</option>`).join('')}</optgroup>`).join('');
  };
  return `<option value="">Keep original</option>${group(recommended)}${other.length
    ? `<optgroup label="── Not typical for this surface ──"></optgroup>${group(other)}` : ''}`;
}

function renderAssignments() {
  const v = view(), d = design();
  if (!v || !d) return;
  const areas = areaMap();
  const order = Object.keys(S.catalog.region_types);
  const regions = [...v.regions].sort((a, b) => {
    const oa = rtype(a.type).opening, ob = rtype(b.type).opening;
    return oa - ob || order.indexOf(a.type) - order.indexOf(b.type);
  });
  const groups = {};
  for (const r of regions) (groups[r.type] ||= []).push(r);
  let html = '';
  for (const [type, rs] of Object.entries(groups)) {
    const t = rtype(type);
    if (rs.length > 1) {
      html += `<div class="group-head"><h4>${esc(t.label)} (${rs.length})</h4><div class="bulk">
        <select data-bulk="${type}" aria-label="Set all ${esc(t.label)}">
        <option value="__">Apply one material to all ${rs.length}…</option>${materialOptions(type, null)}</select></div></div>`;
    }
    for (const r of rs) {
      const a = d.assignments[r.id];
      const m = a && matById(a.material_id);
      const meas = areas[r.id];
      const qty = meas ? (m?.calc.startsWith('railing') ? `${fmt(meas.length_ft)} ft` : `${fmt(meas.area_sqft, 0)} sq ft`) : '';
      html += `<div class="assign ${r.id === S.selAssign ? 'sel' : ''}" data-rid="${r.id}">
        <div class="name"><span class="dot" style="background:${t.color}"></span>${esc(r.label)}<span class="area">${qty}</span></div>
        <select data-mat="${r.id}" aria-label="Material for ${esc(r.label)}">${materialOptions(r.type, a?.material_id)}</select>
        ${m ? `<div class="swatches">${m.colors.map((c) =>
          `<button class="swatch ${c === (a.color || m.default_color) ? 'on' : ''}" style="background:${c}" data-color="${c}" data-for="${r.id}" title="${c}"></button>`).join('')}
          <input type="color" value="${a.color || m.default_color}" data-custom="${r.id}" title="Custom colour"></div>` : ''}
      </div>`;
    }
  }
  $('assignList').innerHTML = html || '<p class="empty">No regions. Go back to Structure to mark surfaces.</p>';
  const tot = S.estimate?.summary?.grand_total;
  $('designTotal').textContent = tot ? `Est. ${shortMoney(tot)}` : '';
  renderMaterialInfo();
}

function assign(rid, materialId, color) {
  const d = design();
  if (!materialId) delete d.assignments[rid];
  else {
    const m = matById(materialId);
    const prev = d.assignments[rid];
    const keepColor = prev && prev.material_id === materialId ? prev.color : null;
    d.assignments[rid] = { material_id: materialId, color: color || keepColor || m.default_color };
  }
}

function renderMaterialInfo() {
  const d = design();
  const a = S.selAssign && d.assignments[S.selAssign];
  const m = a && matById(a.material_id);
  const box = $('materialInfo');
  if (!m) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `<h3>${esc(m.name)}</h3><dl class="info-grid">
    <dt>Durability</dt><dd>${esc(m.durability)}</dd>
    <dt>Maintenance</dt><dd>${esc(m.maintenance)}</dd>
    <dt>Good to know</dt><dd>${esc(m.notes)}</dd></dl>`;
}

async function setGallery(open) {
  S.galleryOpen = open;
  $('gallery').hidden = !open;
  $('compare').hidden = open;
  $('compareAllBtn').textContent = open ? 'Back to editor' : 'Compare designs';
  if (!open) return;
  await save();
  const v = view();
  $('gallery').innerHTML = S.project.designs.map((d) => `<figure data-design="${d.id}">
      <img src="${api.renderUrl(S.project.id, v.id, d.id, S.project.version)}" alt="${esc(d.name)}">
      <figcaption><strong>${esc(d.name)}</strong><span class="muted" data-total="${d.id}">…</span></figcaption></figure>`).join('');
  for (const d of S.project.designs) {
    api.estimate(S.project.id, d.id).then((e) => {
      const el = document.querySelector(`[data-total="${d.id}"]`);
      if (el) el.textContent = shortMoney(e.summary.grand_total);
    }).catch(() => {});
  }
}

// ------------------------------------------------------------------ estimate
function renderEstimate() {
  const e = S.estimate;
  const d = design();
  $('estDesign').innerHTML = S.project.designs.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join('');
  $('estDesign').value = d.id;
  $('estDesignName').textContent = '';
  $('reportBtn').href = api.reportUrl(S.project.id, d.id);
  $('contPct').value = S.project.settings?.contingency_pct ?? 5;
  $('taxPct').value = S.project.settings?.tax_pct ?? 18;
  if (!e) { $('kpis').innerHTML = '<div class="empty">Could not compute the estimate.</div>'; return; }
  const s = e.summary;
  $('kpis').innerHTML = `
    <div class="kpi main"><div class="label">Estimated total</div><div class="value">${fmtMoney(s.grand_total)}</div>
      <div class="sub">incl. ${s.contingency_pct}% contingency + ${s.tax_pct}% tax</div></div>
    <div class="kpi"><div class="label">Likely range (±${s.uncertainty_pct}%)</div>
      <div class="value" style="font-size:17px">${shortMoney(s.range_low)} – ${shortMoney(s.range_high)}</div>
      <div class="sub">from measurement accuracy</div></div>
    <div class="kpi"><div class="label">Materials</div><div class="value">${fmtMoney(s.material_total)}</div></div>
    <div class="kpi"><div class="label">Labour</div><div class="value">${fmtMoney(s.labour_total)}</div></div>`;
  $('warnings').innerHTML = e.warnings.map((w) => `<div class="notice warn small">${esc(w)}</div>`).join('');

  $('catTable').innerHTML = e.categories.length ? `<table><thead><tr><th>Category</th><th class="num">Material</th>
    <th class="num">Labour</th><th class="num">Total</th></tr></thead><tbody>
    ${e.categories.map((c) => `<tr><td>${esc(c.category)}</td><td class="num">${fmtMoney(c.material_cost)}</td>
      <td class="num">${fmtMoney(c.labour_cost)}</td><td class="num">${fmtMoney(c.total)}</td></tr>`).join('')}
    <tr><td>Subtotal</td><td class="num">${fmtMoney(s.material_total)}</td><td class="num">${fmtMoney(s.labour_total)}</td><td class="num">${fmtMoney(s.subtotal)}</td></tr>
    <tr><td>Contingency (${s.contingency_pct}%)</td><td></td><td></td><td class="num">${fmtMoney(s.contingency)}</td></tr>
    <tr><td>GST / tax (${s.tax_pct}%)</td><td></td><td></td><td class="num">${fmtMoney(s.tax)}</td></tr>
    <tr class="total"><td>Grand total</td><td></td><td></td><td class="num">${fmtMoney(s.grand_total)}</td></tr>
    </tbody></table>` : '<p class="empty">No materials selected yet. Choose materials in the Design step.</p>';

  $('itemTables').innerHTML = e.items.map((it) => {
    const b = it.basis;
    return `<div class="item-block"><h4><span class="dot" style="background:${it.color}"></span>${esc(it.material_name)}
      <span class="muted small">${b.linear ? `${fmt(b.length_ft)} running ft` : `${fmt(b.area_sqft)} sq ft`} · ${esc(it.regions.join(', '))}</span></h4>
      <table><thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">Amount</th></tr></thead><tbody>
      ${it.lines.map((l) => `<tr><td>${esc(l.item)}<div class="formula">${esc(l.formula)}</div></td>
        <td class="num">${fmt(l.qty)} ${esc(l.unit)}</td><td class="num">${fmtMoney(l.rate)}</td><td class="num">${fmtMoney(l.amount)}</td></tr>`).join('')}
      <tr class="total"><td>Subtotal</td><td></td><td></td><td class="num">${fmtMoney(it.total)}</td></tr></tbody></table></div>`;
  }).join('') || '<p class="empty">Nothing to quantify yet.</p>';

  const rows = e.regions.filter((r) => !(rtype(r.type).opening && !r.material_id));
  $('surfaceTable').innerHTML = `<table><thead><tr><th>Surface</th><th class="num">Area (sq ft)</th><th class="num">Width (ft)</th>
    <th class="num">Faces</th><th>Finish</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td>${esc(r.label)}${S.project.views.length > 1 ? `<div class="formula">${esc(r.view_name)}</div>` : ''}</td>
      <td class="num">${fmt(r.area_sqft)}${r.overridden ? ' *' : ''}</td><td class="num">${fmt(r.length_ft)}</td>
      <td class="num">${r.sides}</td><td>${esc(r.material_name)}${r.include ? '' : ' <span class="muted">(excluded)</span>'}</td></tr>`).join('')}
    </tbody></table><p class="small muted">Net of windows, doors and railings in front. * = entered manually.</p>`;

  renderRates(e);
}

function renderRates(e) {
  const used = new Set(e.items.flatMap((it) => it.lines.map((l) => l.rate_key)));
  const defaults = S.catalog.rates;
  const row = (k) => {
    const r = e.rates[k];
    const changed = Math.abs(r.value - defaults[k].value) > 1e-9;
    return `<tr><td>${esc(r.label)}<div class="formula">per ${esc(r.unit)}</div></td>
      <td class="num"><input class="rate-input ${changed ? 'changed' : ''}" type="number" min="0" step="1" value="${r.value}" data-rate="${k}" aria-label="${esc(r.label)} rate"></td></tr>`;
  };
  const usedKeys = Object.keys(e.rates).filter((k) => used.has(k));
  const otherKeys = Object.keys(e.rates).filter((k) => !used.has(k));
  const focused = document.activeElement?.dataset?.rate;
  const otherOpen = $('rateTable').querySelector('details')?.open;
  $('rateTable').innerHTML = `
    ${usedKeys.length ? `<table><thead><tr><th>Used in this design</th><th class="num">Rate (₹)</th></tr></thead><tbody>${usedKeys.map(row).join('')}</tbody></table>` : ''}
    <details style="margin:10px 0" ${otherOpen ? 'open' : ''}><summary class="small">Other rates (${otherKeys.length})</summary>
      <table><tbody>${otherKeys.map(row).join('')}</tbody></table></details>`;
  if (focused) $('rateTable').querySelector(`[data-rate="${focused}"]`)?.focus();
}

// ------------------------------------------------------------------ events
function bindEvents() {
  $('homeLink').onclick = (e) => { e.preventDefault(); goHome(); };
  $('sampleBtn').onclick = async () => {
    $('sampleBtn').disabled = true;
    try {
      const p = await api.createSample();
      await openProject(p.id, 'design');
    } catch (err) { toast(`Could not create sample: ${err.message}`); }
    $('sampleBtn').disabled = false;
  };
  $('homeUpload').onchange = (e) => startWithFiles([...e.target.files]).catch((err) => toast(err.message));
  $('recentList').onclick = (e) => {
    const card = e.target.closest('[data-id]');
    if (card) openProject(card.dataset.id);
  };
  document.querySelectorAll('.steps button').forEach((b) => { b.onclick = () => goto(b.dataset.step); });
  document.querySelectorAll('[data-goto]').forEach((b) => { b.onclick = () => goto(b.dataset.goto); });
  $('projectName').oninput = (e) => { if (S.project) { S.project.name = e.target.value || 'My house'; markDirty({ rerender: false }); } };

  // Photos
  $('photoUpload').onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ''; };
  const dz = $('dropzone');
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('over'); };
  dz.ondragleave = () => dz.classList.remove('over');
  dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove('over'); uploadFiles([...e.dataTransfer.files]); };
  $('viewGrid').oninput = (e) => {
    const id = e.target.dataset.rename;
    if (id) { S.project.views.find((v) => v.id === id).name = e.target.value; markDirty({ rerender: false }); }
  };
  $('viewGrid').onclick = (e) => {
    const id = e.target.dataset.remove;
    if (!id || !confirm('Remove this photo and its regions?')) return;
    S.project.views = S.project.views.filter((v) => v.id !== id);
    if (S.viewId === id) S.viewId = S.project.views[0]?.id || null;
    renderPhotos();
    markDirty();
  };

  // Structure
  document.querySelectorAll('[data-tool]').forEach((b) => {
    b.onclick = () => { setToolButtons(b.dataset.tool); editor.setTool(b.dataset.tool); };
  });
  $('newType').innerHTML = Object.entries(S.catalog.region_types)
    .map(([k, t]) => `<option value="${k}">${esc(t.label)}</option>`).join('');
  $('newType').onchange = (e) => { if (editor) editor.newType = e.target.value; };
  $('structView').onchange = (e) => { S.viewId = e.target.value; S.calDraft = null; renderStructure(); };
  $('zoomFit').onclick = () => editor?.fit();
  $('regionList').onclick = (e) => {
    const li = e.target.closest('[data-id]');
    if (li) { setToolButtons('select'); editor.setTool('select'); editor.select(li.dataset.id); }
  };
  $('redetectBtn').onclick = async () => {
    if (!confirm('Run automatic detection again? This replaces all regions on this photo and clears their materials.')) return;
    await save();
    $('redetectBtn').disabled = true;
    try {
      const p = await api.redetect(S.project.id, view().id);
      S.project = p;
      editor.view = null;
      editor.img = null;
      await refreshEstimate();
      renderStructure();
      toast(`Detected ${view().regions.length} regions.`);
    } catch (err) { toast(`Detection failed: ${err.message}`); }
    $('redetectBtn').disabled = false;
  };
  document.addEventListener('keydown', (e) => {
    if (S.step !== 'structure' || !editor || ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement?.tagName)) return;
    if (editor.key(e)) { e.preventDefault(); setToolButtons(editor.tool); return; }
    const tools = { v: 'select', p: 'polygon', r: 'rect', c: 'calibrate' };
    const t = tools[e.key.toLowerCase()];
    if (t && !e.ctrlKey && !e.metaKey) { setToolButtons(t); editor.setTool(t); }
  });

  // Design
  $('designView').onchange = (e) => { S.viewId = e.target.value; renderDesign(); };
  $('compareSlider').oninput = (e) => {
    $('afterWrap').style.clipPath = `inset(0 0 0 ${e.target.value}%)`;
    $('compare').style.setProperty('--split', `${e.target.value}%`);
  };
  $('designTabs').onclick = async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.design) { S.designId = b.dataset.design; await refreshEstimate(); renderDesign(); return; }
    const act = b.dataset.dact, d = design();
    if (act === 'new' || act === 'dup') {
      const n = S.project.designs.length;
      const nd = { id: 'd_' + Math.random().toString(16).slice(2, 14),
        name: act === 'dup' ? `${d.name} (copy)` : `Design ${String.fromCharCode(65 + (n % 26))}`,
        assignments: act === 'dup' ? JSON.parse(JSON.stringify(d.assignments)) : {} };
      S.project.designs.push(nd);
      S.designId = nd.id;
      renderDesign();
      markDirty();
    } else if (act === 'rename') {
      const name = prompt('Design name', d.name);
      if (name) { d.name = name.slice(0, 60); renderDesignTabs(); markDirty({ rerender: false }); }
    } else if (act === 'del') {
      if (!confirm(`Delete "${d.name}"?`)) return;
      S.project.designs = S.project.designs.filter((x) => x.id !== d.id);
      S.designId = S.project.designs[0].id;
      renderDesign();
      markDirty();
    }
  };
  $('assignList').onchange = (e) => {
    const t = e.target;
    if (t.dataset.mat) { S.selAssign = t.dataset.mat; assign(t.dataset.mat, t.value); }
    else if (t.dataset.bulk) {
      if (t.value === '__') return;
      for (const r of view().regions.filter((x) => x.type === t.dataset.bulk)) assign(r.id, t.value);
    } else if (t.dataset.custom) { S.selAssign = t.dataset.custom; assign(t.dataset.custom, design().assignments[t.dataset.custom].material_id, t.value); }
    else return;
    renderAssignments();
    markDirty();
  };
  $('assignList').onclick = (e) => {
    const sw = e.target.closest('[data-color]');
    if (sw) {
      const rid = sw.dataset.for;
      S.selAssign = rid;
      assign(rid, design().assignments[rid].material_id, sw.dataset.color);
      renderAssignments();
      markDirty();
      return;
    }
    const row = e.target.closest('[data-rid]');
    if (row && row.dataset.rid !== S.selAssign) {
      S.selAssign = row.dataset.rid;
      document.querySelectorAll('.assign').forEach((x) => x.classList.toggle('sel', x.dataset.rid === S.selAssign));
      renderMaterialInfo();
    }
  };
  $('compareAllBtn').onclick = () => setGallery(!S.galleryOpen);
  $('gallery').onclick = async (e) => {
    const f = e.target.closest('[data-design]');
    if (!f) return;
    S.designId = f.dataset.design;
    await refreshEstimate();
    renderDesign();
  };

  // Estimate
  $('estDesign').onchange = async (e) => { S.designId = e.target.value; setHash(); await refreshEstimate(); renderEstimate(); };
  $('rateTable').onchange = (e) => {
    const k = e.target.dataset.rate;
    if (!k) return;
    S.project.rates ||= {};
    const val = Number(e.target.value);
    if (e.target.value === '' || !(val >= 0)) delete S.project.rates[k];
    else S.project.rates[k] = val;
    markDirty();
  };
  $('resetRates').onclick = () => { S.project.rates = {}; markDirty(); };
  const setPct = (key) => (e) => {
    S.project.settings ||= {};
    S.project.settings[key] = Math.max(0, Number(e.target.value) || 0);
    markDirty();
  };
  $('contPct').onchange = setPct('contingency_pct');
  $('taxPct').onchange = setPct('tax_pct');
  $('reportBtn').onclick = async (e) => {
    e.preventDefault();
    await save();
    window.location.href = api.reportUrl(S.project.id, design().id);
  };
  window.addEventListener('beforeunload', (e) => { if (S.dirty) { save(); e.preventDefault(); } });
}

// ------------------------------------------------------------------ boot
async function boot() {
  try {
    S.catalog = await api.catalog();
  } catch {
    document.body.innerHTML = '<p class="empty">Cannot reach the server. Is it running?</p>';
    return;
  }
  bindEvents();
  const m = location.hash.match(/^#\/p\/(\w+)(?:\/(\w+))?(?:\/(\w+))?/);
  if (m) await openProject(m[1], m[2], m[3]);
  else goHome();
}

boot();
