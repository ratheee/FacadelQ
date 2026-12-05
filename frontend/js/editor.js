// Canvas editor for reviewing and correcting detected building regions.
//
// Regions are polygons in *image pixel* coordinates (the same space the
// backend measures in). The editor keeps a screen transform {s, ox, oy} for
// zoom/pan and converts pointer positions back to image space.

const HANDLE = 6;      // vertex handle radius (screen px)
const HIT = 10;        // vertex hit radius (screen px)

export function newRegionId() {
  return 'r_' + Math.random().toString(16).slice(2, 10);
}

function pointInPoly([x, y], pts) {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, yi] = pts[i], [xj, yj] = pts[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

function distToSegment(p, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1];
  const len2 = dx * dx + dy * dy || 1;
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2));
  return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy));
}

export class RegionEditor {
  constructor(canvas, hintEl, { regionTypes, onChange, onSelect, onCalibrate, onPlane, onSmart }) {
    this.c = canvas;
    this.ctx = canvas.getContext('2d');
    this.hintEl = hintEl;
    this.types = regionTypes;
    this.onChange = onChange;
    this.onSelect = onSelect;
    this.onCalibrate = onCalibrate;
    this.onPlane = onPlane;
    this.onSmart = onSmart;
    this.planeDraft = null;   // facade-plane corners being placed
    this.smartPoints = [];    // smart-select clicks: {x, y, neg}
    this.smartPreview = null; // outline polygon proposed by the AI
    this.view = null;
    this.img = null;
    this.t = { s: 1, ox: 0, oy: 0 };
    this.tool = 'select';
    this.newType = 'wall';
    this.selected = null;
    this.hover = null;
    this.drag = null;
    this.draft = null;        // polygon being drawn
    this.calDraft = null;     // [p1, p2] calibration line being drawn/confirmed
    this.cursor = null;

    new ResizeObserver(() => this.resize()).observe(canvas.parentElement);
    canvas.addEventListener('pointerdown', (e) => this.down(e));
    canvas.addEventListener('pointermove', (e) => this.move(e));
    canvas.addEventListener('pointerup', (e) => this.up(e));
    canvas.addEventListener('pointerleave', () => { this.hover = null; this.cursor = null; this.draw(); });
    canvas.addEventListener('dblclick', (e) => this.dbl(e));
    canvas.addEventListener('contextmenu', (e) => this.context(e));
    canvas.addEventListener('wheel', (e) => this.wheel(e), { passive: false });
  }

  // ---------------------------------------------------------------- setup
  setView(view, url) {
    const same = this.view && this.view.id === view.id && this.img;
    this.view = view;
    if (same) { this.draw(); return; }
    this.selected = null;
    this.draft = null;
    this.calDraft = null;
    this.img = null;
    const img = new Image();
    img.onload = () => { this.img = img; this.fit(); };
    img.src = url;
  }

  setTool(tool) {
    this.tool = tool;
    this.draft = null;
    this.planeDraft = null;
    if (tool !== 'smart') this.clearSmart();
    if (tool !== 'calibrate') this.calDraft = null;
    this.c.style.cursor = tool === 'select' ? 'default' : 'crosshair';
    this.updateHint();
    this.draw();
  }

  select(id) {
    this.selected = id;
    this.onSelect?.(id);
    this.draw();
  }

  regions() { return this.view?.regions || []; }
  region(id) { return this.regions().find((r) => r.id === id); }
  priority(r) { return (this.types[r.type] || this.types.other).priority; }

  resize() {
    const r = this.c.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.c.width = Math.max(1, Math.round(r.width * dpr));
    this.c.height = Math.max(1, Math.round(r.height * dpr));
    this.dpr = dpr;
    if (this.img && !this.userZoomed) this.fit(); else this.draw();
  }

  fit() {
    if (!this.img) return;
    const W = this.c.width / this.dpr, H = this.c.height / this.dpr;
    const s = Math.min(W / this.img.width, H / this.img.height) * 0.97;
    this.t = { s, ox: (W - this.img.width * s) / 2, oy: (H - this.img.height * s) / 2 };
    this.userZoomed = false;
    this.draw();
  }

  toImg(e) {
    const r = this.c.getBoundingClientRect();
    return [(e.clientX - r.left - this.t.ox) / this.t.s, (e.clientY - r.top - this.t.oy) / this.t.s];
  }

  clamp([x, y]) {
    if (!this.img) return [x, y];
    return [Math.max(0, Math.min(this.img.width, x)), Math.max(0, Math.min(this.img.height, y))];
  }

  // ---------------------------------------------------------------- hit testing
  hitVertex(p, region) {
    if (!region) return -1;
    const r = HIT / this.t.s;
    return region.points.findIndex((q) => Math.hypot(q[0] - p[0], q[1] - p[1]) <= r);
  }

  hitRegion(p) {
    const sorted = [...this.regions()].sort((a, b) => this.priority(b) - this.priority(a));
    // Among regions containing the point, prefer highest priority, then smallest.
    const hits = sorted.filter((r) => r.points.length >= 3 && pointInPoly(p, r.points));
    if (!hits.length) return null;
    const top = this.priority(hits[0]);
    const area = (r) => Math.abs(r.points.reduce((s, q, i) => {
      const n = r.points[(i + 1) % r.points.length];
      return s + q[0] * n[1] - n[0] * q[1];
    }, 0) / 2);
    return hits.filter((r) => this.priority(r) === top).sort((a, b) => area(a) - area(b))[0];
  }

  // ---------------------------------------------------------------- pointer
  down(e) {
    if (!this.img) return;
    if (e.button === 2) return;
    this.c.setPointerCapture(e.pointerId);
    const p = this.toImg(e);
    const screen = [e.clientX, e.clientY];
    if (e.button === 1 || (e.button === 0 && e.altKey)) {
      this.drag = { mode: 'pan', screen, t: { ...this.t } };
      return;
    }
    if (this.tool === 'select') {
      const sel = this.region(this.selected);
      const vi = this.hitVertex(p, sel);
      if (vi >= 0) { this.drag = { mode: 'vertex', idx: vi, moved: false }; return; }
      const pi = this.view.plane ? this.hitVertex(p, this.view.plane) : -1;
      if (pi >= 0) { this.drag = { mode: 'planeVertex', idx: pi, moved: false }; return; }
      const hit = this.hitRegion(p);
      if (hit) {
        if (hit.id !== this.selected) this.select(hit.id);
        this.drag = { mode: 'move', start: p, orig: hit.points.map((q) => [...q]), moved: false };
      } else {
        if (this.selected) this.select(null);
        this.drag = { mode: 'pan', screen, t: { ...this.t } };
      }
    } else if (this.tool === 'polygon') {
      const cp = this.clamp(p);
      if (!this.draft) this.draft = [cp];
      else {
        const first = this.draft[0];
        if (this.draft.length >= 3 && Math.hypot(first[0] - cp[0], first[1] - cp[1]) * this.t.s < HIT) {
          this.finishPolygon();
          return;
        }
        this.draft.push(cp);
      }
      this.draw();
    } else if (this.tool === 'rect') {
      this.drag = { mode: 'rect', start: this.clamp(p), end: this.clamp(p) };
    } else if (this.tool === 'calibrate') {
      this.calDraft = [this.clamp(p), this.clamp(p)];
      this.drag = { mode: 'cal' };
    } else if (this.tool === 'smart') {
      // Click: new selection. Shift+click: add to it. Ctrl/Cmd+click: exclude.
      const neg = e.ctrlKey || e.metaKey;
      if (!e.shiftKey && !neg) this.smartPoints = [];
      const [x, y] = this.clamp(p);
      this.smartPoints.push({ x, y, neg });
      this.smartPreview = null;
      this.draw();
      this.onSmart?.(this.smartPoints);
    } else if (this.tool === 'plane') {
      (this.planeDraft ||= []).push(this.clamp(p));
      if (this.planeDraft.length === 4) {
        this.view.plane = { points: this.planeDraft.map(([x, y]) => [Math.round(x * 10) / 10, Math.round(y * 10) / 10]) };
        this.planeDraft = null;
        this.setTool('select');
        this.onChange?.();
        this.onPlane?.();
      }
      this.draw();
    }
  }

  move(e) {
    if (!this.img) return;
    const p = this.toImg(e);
    this.cursor = p;
    const d = this.drag;
    if (!d) {
      if (this.tool === 'select') {
        const sel = this.region(this.selected);
        const overVertex = this.hitVertex(p, sel) >= 0 || (this.view.plane && this.hitVertex(p, this.view.plane) >= 0);
        const hit = this.hitRegion(p);
        this.hover = hit?.id || null;
        this.c.style.cursor = overVertex ? 'pointer' : hit ? 'move' : 'grab';
      }
      this.draw();
      return;
    }
    if (d.mode === 'pan') {
      this.t.ox = d.t.ox + (e.clientX - d.screen[0]);
      this.t.oy = d.t.oy + (e.clientY - d.screen[1]);
      this.userZoomed = true;
    } else if (d.mode === 'vertex') {
      this.region(this.selected).points[d.idx] = this.clamp(p);
      d.moved = true;
    } else if (d.mode === 'planeVertex') {
      this.view.plane.points[d.idx] = this.clamp(p);
      d.moved = true;
    } else if (d.mode === 'move') {
      const dx = p[0] - d.start[0], dy = p[1] - d.start[1];
      this.region(this.selected).points = d.orig.map(([x, y]) => this.clamp([x + dx, y + dy]));
      d.moved = d.moved || Math.hypot(dx, dy) * this.t.s > 2;
    } else if (d.mode === 'rect') {
      d.end = this.clamp(p);
    } else if (d.mode === 'cal') {
      this.calDraft[1] = this.clamp(p);
    }
    this.draw();
  }

  up(e) {
    const d = this.drag;
    this.drag = null;
    if (!d) return;
    if (d.mode === 'vertex' || d.mode === 'move' || d.mode === 'planeVertex') {
      if (d.moved) this.onChange?.();
    } else if (d.mode === 'rect') {
      const [x0, y0] = d.start, [x1, y1] = d.end;
      if (Math.abs(x1 - x0) * this.t.s > 6 && Math.abs(y1 - y0) * this.t.s > 6) {
        const xa = Math.min(x0, x1), xb = Math.max(x0, x1), ya = Math.min(y0, y1), yb = Math.max(y0, y1);
        this.addRegion([[xa, ya], [xb, ya], [xb, yb], [xa, yb]]);
      }
    } else if (d.mode === 'cal') {
      const [a, b] = this.calDraft;
      if (Math.hypot(a[0] - b[0], a[1] - b[1]) * this.t.s > 8) this.onCalibrate?.(a, b);
      else this.calDraft = null;
    }
    this.draw();
  }

  dbl(e) {
    const p = this.toImg(e);
    if (this.tool === 'polygon' && this.draft) {
      // the second click of the double-click already added a point
      if (this.draft.length > 3) this.draft.pop();
      this.finishPolygon();
      return;
    }
    if (this.tool !== 'select') return;
    const sel = this.region(this.selected);
    if (!sel) return;
    let best = -1, bestD = HIT / this.t.s;
    sel.points.forEach((a, i) => {
      const dist = distToSegment(p, a, sel.points[(i + 1) % sel.points.length]);
      if (dist < bestD) { bestD = dist; best = i; }
    });
    if (best >= 0) {
      sel.points.splice(best + 1, 0, this.clamp(p));
      this.onChange?.();
      this.draw();
    }
  }

  context(e) {
    e.preventDefault();
    const sel = this.region(this.selected);
    const vi = this.hitVertex(this.toImg(e), sel);
    if (vi >= 0 && sel.points.length > 3) {
      sel.points.splice(vi, 1);
      this.onChange?.();
      this.draw();
    }
  }

  wheel(e) {
    if (!this.img) return;
    e.preventDefault();
    const r = this.c.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    const f = Math.exp(-e.deltaY * 0.0015);
    const s = Math.max(0.05, Math.min(20, this.t.s * f));
    this.t.ox = mx - ((mx - this.t.ox) * s) / this.t.s;
    this.t.oy = my - ((my - this.t.oy) * s) / this.t.s;
    this.t.s = s;
    this.userZoomed = true;
    this.draw();
  }

  key(e) {
    if (e.key === 'Escape') {
      this.draft = null; this.calDraft = null; this.planeDraft = null;
      if (this.smartPreview || this.smartPoints.length) { this.clearSmart(); this.onSmart?.(null); this.draw(); return true; }
      if (this.tool !== 'select') this.setTool('select');
      this.draw();
      return true;
    }
    if (e.key === 'Enter' && this.draft) { this.finishPolygon(); return true; }
    if ((e.key === 'Delete' || e.key === 'Backspace') && this.selected) { this.deleteSelected(); return true; }
    return false;
  }

  // ---------------------------------------------------------------- smart select
  setSmartPreview(points) {
    this.smartPreview = points;
    this.draw();
  }

  clearSmart() {
    this.smartPoints = [];
    this.smartPreview = null;
  }

  acceptSmart(type) {
    if (!this.smartPreview) return;
    const prevType = this.newType;
    if (type) this.newType = type;
    this.addRegion(this.smartPreview, { keepTool: true });
    this.newType = prevType;
    this.clearSmart();
    this.draw();
  }

  // ---------------------------------------------------------------- edits
  finishPolygon() {
    if (this.draft && this.draft.length >= 3) this.addRegion(this.draft);
    this.draft = null;
    this.draw();
  }

  addRegion(points, { keepTool = false } = {}) {
    const info = this.types[this.newType] || this.types.other;
    const sameType = this.regions().filter((r) => r.type === this.newType).length;
    const region = {
      id: newRegionId(), type: this.newType, label: `${info.label} ${sameType + 1}`,
      points: points.map(([x, y]) => [Math.round(x * 10) / 10, Math.round(y * 10) / 10]),
      source: keepTool ? 'smart-select' : 'user', include: true, sides: info.sides,
    };
    this.view.regions.push(region);
    if (!keepTool) this.setTool('select');
    this.select(region.id);
    this.onChange?.();
  }

  deleteSelected() {
    if (!this.selected) return;
    this.view.regions = this.view.regions.filter((r) => r.id !== this.selected);
    this.select(null);
    this.onChange?.();
  }

  // ---------------------------------------------------------------- drawing
  updateHint() {
    const hints = {
      select: 'Click a region to select it. Drag to move, drag corners to reshape, double-click an edge to add a corner, right-click a corner to remove it. Scroll to zoom, drag empty space to pan.',
      polygon: 'Click to place corners. Click the first corner, double-click or press Enter to finish. Esc cancels.',
      rect: 'Drag to draw a rectangle - quickest for windows, doors and wall panels.',
      calibrate: 'Draw a line along something whose real length you know - a door height (usually 7 ft) works well.',
      smart: 'Click a surface - a glass door, a wall, a pillar - and the AI outlines it. Shift+click adds more of it, Ctrl+click excludes a part. Then choose its type and press Add (or Enter).',
      plane: 'Photo taken at an angle? Click the 4 corners of something rectangular and flat on the wall - the wall itself, or a large window. Areas are then measured as if you stood straight in front.',
    };
    this.hintEl.textContent = hints[this.tool] || '';
  }

  draw() {
    const ctx = this.ctx;
    const dpr = this.dpr || 1;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.c.width, this.c.height);
    if (!this.img) return;
    const { s, ox, oy } = this.t;
    ctx.setTransform(dpr * s, 0, 0, dpr * s, dpr * ox, dpr * oy);
    ctx.drawImage(this.img, 0, 0);
    const px = 1 / s; // one screen pixel in image units

    const sorted = [...this.regions()].sort((a, b) => this.priority(a) - this.priority(b));
    for (const r of sorted) {
      if (r.points.length < 3) continue;
      const color = (this.types[r.type] || this.types.other).color;
      const isSel = r.id === this.selected, isHover = r.id === this.hover;
      ctx.beginPath();
      r.points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.globalAlpha = r.include === false ? 0.08 : isSel ? 0.35 : isHover ? 0.28 : 0.18;
      ctx.fillStyle = color;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.lineWidth = (isSel ? 2.5 : 1.5) * px;
      ctx.strokeStyle = color;
      ctx.setLineDash(r.include === false ? [6 * px, 4 * px] : []);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // Selected region: handles + label
    const sel = this.region(this.selected);
    if (sel) {
      for (const [x, y] of sel.points) {
        ctx.beginPath();
        ctx.arc(x, y, HANDLE * px, 0, Math.PI * 2);
        ctx.fillStyle = '#fff';
        ctx.fill();
        ctx.lineWidth = 2 * px;
        ctx.strokeStyle = (this.types[sel.type] || this.types.other).color;
        ctx.stroke();
      }
    }
    const labelFor = sel || this.region(this.hover);
    if (labelFor && labelFor.points.length) {
      const xs = labelFor.points.map((p) => p[0]), ys = labelFor.points.map((p) => p[1]);
      this.label(labelFor.label, (Math.min(...xs) + Math.max(...xs)) / 2, Math.min(...ys), px);
    }

    // Smart-select proposal and its clicks
    if (this.smartPreview?.length) {
      const color = (this.types[this.newType] || this.types.other).color;
      ctx.beginPath();
      this.smartPreview.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.globalAlpha = 0.35;
      ctx.fillStyle = color;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.lineWidth = 2.5 * px;
      ctx.strokeStyle = '#fff';
      ctx.setLineDash([7 * px, 5 * px]);
      ctx.stroke();
      ctx.setLineDash([]);
    }
    for (const sp of this.smartPoints) {
      ctx.beginPath();
      ctx.arc(sp.x, sp.y, 7 * px, 0, Math.PI * 2);
      ctx.fillStyle = sp.neg ? '#e15759' : '#2ca02c';
      ctx.fill();
      ctx.lineWidth = 2 * px;
      ctx.strokeStyle = '#fff';
      ctx.stroke();
      ctx.fillStyle = '#fff';
      ctx.fillRect(sp.x - 4 * px, sp.y - 1 * px, 8 * px, 2 * px);
      if (!sp.neg) ctx.fillRect(sp.x - 1 * px, sp.y - 4 * px, 2 * px, 8 * px);
    }

    // Facade plane (perspective correction) - placed or being placed
    const planePts = this.planeDraft || this.view?.plane?.points;
    if (planePts?.length) {
      const pts = this.planeDraft && this.cursor ? [...planePts, this.clamp(this.cursor)] : planePts;
      ctx.beginPath();
      pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      if (!this.planeDraft) ctx.closePath();
      ctx.lineWidth = 2 * px;
      ctx.strokeStyle = '#22d3ee';
      ctx.setLineDash([10 * px, 6 * px]);
      ctx.stroke();
      ctx.setLineDash([]);
      for (const [x, y] of planePts) {
        ctx.fillStyle = '#22d3ee';
        ctx.fillRect(x - 5 * px, y - 5 * px, 10 * px, 10 * px);
      }
      if (!this.planeDraft) {
        const top = planePts.reduce((a, b) => (b[1] < a[1] ? b : a));
        this.label('facade plane', top[0], top[1], px, '#22d3ee', '#000');
      }
    }

    // Calibration line (confirmed or being drawn)
    const sc = this.view?.scale;
    const line = this.calDraft || (sc?.p1 && sc?.p2 ? [sc.p1, sc.p2] : null);
    if (line) {
      const [a, b] = line;
      ctx.lineWidth = 3 * px;
      ctx.strokeStyle = '#ffd400';
      ctx.setLineDash([8 * px, 5 * px]);
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
      ctx.setLineDash([]);
      for (const q of [a, b]) {
        ctx.beginPath(); ctx.arc(q[0], q[1], 4 * px, 0, Math.PI * 2); ctx.fillStyle = '#ffd400'; ctx.fill();
      }
      const txt = this.calDraft ? 'reference line' : `${sc.length_ft} ft`;
      this.label(txt, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, px, '#ffd400', '#000');
    }

    // Drafts
    if (this.draft) {
      const pts = this.cursor ? [...this.draft, this.clamp(this.cursor)] : this.draft;
      ctx.beginPath();
      pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.lineWidth = 2 * px;
      ctx.strokeStyle = (this.types[this.newType] || this.types.other).color;
      ctx.stroke();
      for (const [x, y] of this.draft) {
        ctx.beginPath(); ctx.arc(x, y, 4 * px, 0, Math.PI * 2); ctx.fillStyle = '#fff'; ctx.fill();
      }
    }
    if (this.drag?.mode === 'rect') {
      const [x0, y0] = this.drag.start, [x1, y1] = this.drag.end;
      ctx.lineWidth = 2 * px;
      ctx.strokeStyle = (this.types[this.newType] || this.types.other).color;
      ctx.strokeRect(Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0), Math.abs(y1 - y0));
    }
  }

  label(text, x, y, px, bg = 'rgba(0,0,0,.75)', fg = '#fff') {
    const ctx = this.ctx;
    ctx.font = `${12 * px}px system-ui, sans-serif`;
    const w = ctx.measureText(text).width + 12 * px, h = 18 * px;
    const lx = x - w / 2, ly = y - h - 6 * px;
    ctx.fillStyle = bg;
    ctx.beginPath();
    ctx.roundRect ? ctx.roundRect(lx, ly, w, h, 4 * px) : ctx.rect(lx, ly, w, h);
    ctx.fill();
    ctx.fillStyle = fg;
    ctx.textBaseline = 'middle';
    ctx.fillText(text, lx + 6 * px, ly + h / 2);
  }
}
