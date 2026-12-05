"""Exterior structure identification.

Output (both back-ends): a list of regions
``{id, type, label, points, confidence, source}`` in full-image pixels.

Pipeline
--------
1. **Building mask** - which pixels belong to the house?
   * AI (default when ``torch`` + ``transformers`` are installed): a SegFormer
     model trained on ADE20K labels every pixel with one of 150 scene classes.
     Building/house/wall pixels form the mask; sky, trees, grass, road,
     people, vehicles and poles are excluded precisely. This is where
     classical CV is weakest (white walls vs. bright sky, trees, ground).
   * Classical fallback: sky by colour/smoothness/edges, vegetation by hue,
     ground trimmed as a full-width bottom band.
2. **Openings** (windows / doors) inside the building mask: pixels darker
   than their local surroundings, kept when they form rectangles of plausible
   size and aspect. Generic scene models label whole facades as "building" and
   rarely segment individual windows at street distance, so this step runs in
   both modes; any windows/doors the model *does* segment are merged in.
3. **Slab edges / sunshades**: pairs of long horizontal Hough lines.
4. **Railings, columns, fences** from the AI model when present.

Set ``DETECTOR=heuristic`` to force the classical path, ``SEG_MODEL`` to use
another Hugging Face SegFormer checkpoint. Detection is a draft: the user
reviews and corrects regions before anything is costed.
"""
from __future__ import annotations

import hashlib
import importlib.util
import logging
import os
import threading
import uuid

import cv2
import numpy as np

from .materials import REGION_TYPES

log = logging.getLogger(__name__)

WORK_SIDE = 640  # detection runs on a downscaled copy; results are rescaled

_SEG = None
_SEG_FAILED = False
_SEG_LOCK = threading.Lock()

# ADE20K class names -> role
BUILDING_CLASSES = {"building", "house", "wall", "edifice", "skyscraper", "tower", "windowpane", "window",
                    "door", "double door", "screen door", "column", "pillar", "railing", "bannister",
                    "balustrade", "awning", "sunshade", "stairs", "steps", "stairway"}
GROUND_SKY_CLASSES = {"sky", "floor", "flooring", "road", "route", "sidewalk", "pavement", "grass", "earth",
                      "ground", "path", "field", "sand", "water", "sea", "river", "lake", "land", "soil",
                      "dirt track", "rug", "carpet", "carpeting", "runway"}
OPENING_CLASSES = {"windowpane", "window", "door", "double door", "screen door"}

# Scene map codes (per pixel, saved with each view; see render.py / geometry.py)
SCENE_FACADE, SCENE_OCCLUDER, SCENE_GROUND_SKY, SCENE_OPENING = 0, 1, 2, 3

AI_REGION_CLASSES = {
    "windowpane": "window", "window": "window",
    "door": "door", "double door": "door", "screen door": "door",
    "railing": "railing", "rail": "railing", "bannister": "railing", "balustrade": "railing",
    "column": "pillar", "pillar": "pillar",
    "fence": "gate", "fencing": "gate", "gate": "gate",
    "awning": "roof_edge", "sunshade": "roof_edge",
}


def _rid() -> str:
    return "r_" + uuid.uuid4().hex[:8]


def _region(rtype, points, confidence, source, label=None):
    return {
        "id": _rid(), "type": rtype, "label": label or REGION_TYPES[rtype]["label"],
        "points": [[round(float(x), 1), round(float(y), 1)] for x, y in points],
        "confidence": round(float(confidence), 2), "source": source, "include": True,
        "sides": REGION_TYPES[rtype]["sides"],
    }


def _rect_points(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def _mask_to_polygons(mask, min_area, eps_frac=0.004, rect_if_boxy=False, max_n=None):
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:max_n]
    polys = []
    for c in contours:
        area = cv2.contourArea(c)
        if area < min_area:
            continue
        x, y, w, h = cv2.boundingRect(c)
        if rect_if_boxy and area / max(1, w * h) > 0.7:
            polys.append(_rect_points(x, y, w, h))
            continue
        approx = cv2.approxPolyDP(c, eps_frac * cv2.arcLength(c, True), True)
        if len(approx) >= 3:
            polys.append([p[0].tolist() for p in approx])
    return polys


# --------------------------------------------------------------------------
# Building mask: AI
# --------------------------------------------------------------------------
def detector_name() -> str:
    if os.environ.get("DETECTOR", "auto") == "heuristic" or _SEG_FAILED:
        return "heuristic"
    if importlib.util.find_spec("torch") and importlib.util.find_spec("transformers"):
        return "segformer"
    return "heuristic"


def _load_segformer():
    global _SEG, _SEG_FAILED
    with _SEG_LOCK:
        if _SEG is not None or _SEG_FAILED:
            return _SEG
        try:
            import torch  # noqa: F401
            from transformers import SegformerForSemanticSegmentation, SegformerImageProcessor
            name = os.environ.get("SEG_MODEL", "nvidia/segformer-b2-finetuned-ade-512-512")
            processor = SegformerImageProcessor.from_pretrained(name)
            model = SegformerForSemanticSegmentation.from_pretrained(name).eval()
            _SEG = (processor, model)
            log.info("Loaded segmentation model %s", name)
        except Exception as exc:  # missing deps, no network, ...
            _SEG_FAILED = True
            log.warning("AI detector unavailable (%s); using classical detector", exc)
        return _SEG


def _segment(small_bgr):
    """Per-pixel ADE20K class names for the working image, or None."""
    seg = _load_segformer()
    if seg is None:
        return None
    import torch
    from PIL import Image

    processor, model = seg
    h, w = small_bgr.shape[:2]
    s = 512 / min(h, w)
    size = {"height": int(round(h * s / 32) * 32), "width": int(round(w * s / 32) * 32)}
    pil = Image.fromarray(cv2.cvtColor(small_bgr, cv2.COLOR_BGR2RGB))
    with torch.no_grad():
        inputs = processor(images=pil, return_tensors="pt", size=size)
        logits = model(**inputs).logits
        labels = torch.nn.functional.interpolate(logits, size=(h, w), mode="bilinear",
                                                 align_corners=False).argmax(dim=1)[0].cpu().numpy()
    names = {int(k): str(v).strip().lower() for k, v in model.config.id2label.items()}
    return labels, names


def _class_mask(labels, names, wanted):
    ids = [i for i, n in names.items() if any(part.strip() in wanted for part in n.replace(",", ";").split(";"))]
    return np.isin(labels, ids).astype(np.uint8) * 255


# --------------------------------------------------------------------------
# Building mask: classical
# --------------------------------------------------------------------------
def _cv_building_mask(small, gray):
    h, w = gray.shape
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    # Sky: blue-cast (or near-pure white overcast), smooth, not on a colour
    # edge, connected to the top. The blue-cast test keeps warm off-white
    # plaster - as bright as the sky - out of it.
    grad = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    smooth = cv2.GaussianBlur(grad, (0, 0), 3) < 25
    b, r = small[..., 0].astype(np.int16), small[..., 2].astype(np.int16)
    skyish = (((b - r) > 8) & (val > 90)) | ((val > 215) & (sat < 20))
    edges = cv2.dilate(np.max([cv2.Canny(small[..., i], 30, 90) for i in range(3)], axis=0), np.ones((3, 3), np.uint8))
    skyish = cv2.morphologyEx((skyish & smooth & (edges == 0)).astype(np.uint8) * 255, cv2.MORPH_OPEN,
                              np.ones((5, 5), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(skyish)
    sky = np.zeros((h, w), np.uint8)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_TOP] <= 2 and stats[i, cv2.CC_STAT_AREA] > 0.01 * h * w:
            sky[lab == i] = 255
    veg = ((hue >= 35) & (hue <= 85) & (sat > 70) & (val > 40)).astype(np.uint8) * 255
    veg = cv2.morphologyEx(veg, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    building = cv2.morphologyEx(((sky == 0) & (veg == 0)).astype(np.uint8) * 255, cv2.MORPH_OPEN,
                                np.ones((9, 9), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(building)
    out = np.zeros((h, w), np.uint8)
    if n > 1:
        out[lab == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))] = 255
    out = _fill(cv2.morphologyEx(out, cv2.MORPH_CLOSE, np.ones((21, 21), np.uint8)))
    # Ground: a bottom band spanning the full frame width, under rows where
    # sky is visible beside the house.
    coverage = (out > 0).mean(axis=1)
    y = h - 1
    while y > 0 and coverage[y] > 0.97:
        y -= 1
    if 0 < h - 1 - y < 0.35 * h and coverage[max(0, y - 5):y + 1].mean() < 0.9:
        out[y + 1:] = 0
    return out


def _fill(mask):
    """Fill holes (windows etc.) so a building mask is its outline."""
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = np.zeros_like(mask)
    cv2.drawContours(out, cnts, -1, 255, thickness=cv2.FILLED)
    return out


# --------------------------------------------------------------------------
# Openings and slab edges (both modes)
# --------------------------------------------------------------------------
def _openings(gray, bmask):
    """Dark rectangular blobs inside the building -> (x, y, w, h, kind, conf)."""
    h, w = gray.shape
    inside = bmask > 0
    if not inside.any():
        return []
    g = gray.astype(np.float32)
    local = cv2.GaussianBlur(g, (0, 0), max(4.0, 0.04 * w))
    dark0 = ((g < local * 0.72) & inside).astype(np.uint8) * 255
    b_bottom = np.nonzero(inside)[0].max()
    cnts = []
    # Two merge scales: fine (plain openings) and coarse (panes split by
    # mullions/grills merge into one window). NMS later removes duplicates.
    for k in (5, 11):
        dark = cv2.morphologyEx(dark0, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
        dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        cnts += cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    boxes = []
    for c in cnts:
        x, y, bw, bh = cv2.boundingRect(c)
        frac = bw * bh / float(h * w)
        if not (0.0015 <= frac <= 0.08):
            continue
        rect = cv2.contourArea(c) / max(1.0, bw * bh)
        aspect = bh / max(1.0, bw)
        if rect < 0.6 or not (0.3 <= aspect <= 3.5):
            continue
        kind = "door" if aspect >= 1.6 and (y + bh) >= b_bottom - 0.15 * h and bh > 0.1 * h else "window"
        boxes.append((x, y, bw, bh, kind, min(0.9, 0.3 + rect / 2)))
    return boxes


def _nms(boxes, overlap=0.3):
    """Keep the most confident, then largest, boxes; drop ones mostly covered."""
    boxes = sorted(boxes, key=lambda b: (b[5], b[2] * b[3]), reverse=True)
    kept = []
    for b in boxes:
        x, y, w, h = b[:4]
        ok = True
        for k in kept:
            kx, ky, kw, kh = k[:4]
            ix = max(0, min(x + w, kx + kw) - max(x, kx))
            iy = max(0, min(y + h, ky + kh) - max(y, ky))
            if ix * iy / float(min(w * h, kw * kh)) > overlap:
                ok = False
                break
        if ok:
            kept.append(b)
    return kept


def _slab_edges(gray, bmask):
    h, w = gray.shape
    inside = bmask > 0
    if not inside.any():
        return []
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    edges[~inside] = 0
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=80, minLineLength=int(0.3 * w), maxLineGap=12)
    ys = []
    if lines is not None:
        for x1, y1, x2, y2 in lines.reshape(-1, 4):
            if abs(y2 - y1) <= 0.03 * abs(x2 - x1) and y1 < 0.9 * h:
                ys.append(((y1 + y2) / 2, min(x1, x2), max(x1, x2)))
    ys.sort()
    used, bands = set(), []
    for i, (ya, xa0, xa1) in enumerate(ys):
        for j in range(i + 1, len(ys)):
            yb, xb0, xb1 = ys[j]
            gap = yb - ya
            if gap < 0.012 * h:
                continue
            if gap > 0.05 * h:
                break
            if i in used or j in used:
                continue
            x0, x1 = max(xa0, xb0), min(xa1, xb1)
            if x1 - x0 > 0.25 * w:
                used.update((i, j))
                bands.append((x0, ya, x1 - x0, gap))
                break
    return bands


def _solidity(mask) -> float:
    """Area of the largest blob / area of its convex hull (1 = convex)."""
    cnts, _ = cv2.findContours((mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return 0.0
    c = max(cnts, key=cv2.contourArea)
    return cv2.contourArea(c) / max(1.0, cv2.contourArea(cv2.convexHull(c)))


def _runs(flags, min_gap=0):
    """[start, end) runs of True in a 1-D bool array, bridging small gaps."""
    runs, start, gap = [], None, 0
    for i, f in enumerate(flags):
        if f:
            if start is None:
                start = i
            gap = 0
            end = i + 1
        elif start is not None:
            gap += 1
            if gap > min_gap:
                runs.append((start, end))
                start = None
    if start is not None:
        runs.append((start, end))
    return runs


def _parapet(bmask, bands):
    """Wall band between the top of the building and the topmost slab edge."""
    if not bands:
        return None
    h, w = bmask.shape
    bx, by, bw, _ = min(bands, key=lambda b: b[1])
    x0, x1, y1 = int(bx), int(bx + bw), int(by)
    rows = np.nonzero(bmask[:y1, x0:x1].mean(axis=1) > 0.6)[0]
    if not len(rows):
        return None
    top = int(rows.min())
    if not (0.02 * h <= y1 - top <= 0.15 * h):
        return None
    sub = bmask[top:y1, x0:x1]
    if (sub > 0).mean() < 0.6:
        return None
    cols = np.nonzero((sub > 0).mean(axis=0) > 0.5)[0]  # trim to the building, not the slab overhang
    x0, x1 = x0 + int(cols.min()), x0 + int(cols.max()) + 1
    return _rect_points(x0, top, x1 - x0, y1 - top)


def _vertical_edge_columns(gray, bmask, y0, y1, x0, x1):
    """Per-column fraction of rows in [y0, y1) with a strong vertical edge."""
    g = gray[y0:y1, x0:x1].astype(np.float32)
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
    inside = bmask[y0:y1, x0:x1] > 0
    if not inside.any():
        return np.zeros(x1 - x0, np.float32)
    # Relative to the wall's own texture: plain plaster gives a low threshold
    # (subtle pillar edges count), brick or stone a high one.
    thr = max(20.0, 1.5 * float(np.percentile(gx[inside], 90)))
    return ((gx > thr) & inside).mean(axis=0)


def _railings(gray, bmask, bands):
    """Balustrades: strips just above slab edges dense with full-height
    vertical edges (balusters / bars)."""
    h, w = gray.shape
    if not bands:
        return []
    ys = sorted(b[1] for b in bands)
    floor_h = float(np.median(np.diff(ys))) if len(ys) >= 2 else 0.25 * h
    strip_h = int(max(8, 0.35 * floor_h))
    win = max(9, int(0.04 * w))
    found = []
    for bx, by, bw, _ in bands:
        y1 = int(by)
        y0 = max(0, y1 - strip_h)
        x0, x1 = int(bx), int(bx + bw)
        if y1 - y0 < 6 or x1 - x0 < win:
            continue
        cols = _vertical_edge_columns(gray, bmask, y0, y1, x0, x1) > 0.5
        density = cv2.blur(cols.astype(np.float32).reshape(1, -1), (win, 1)).ravel()
        spans = []
        for s, e in _runs(density >= 0.2, min_gap=int(0.01 * w)):
            edge_idx = np.nonzero(cols[s:e])[0]
            if len(edge_idx) >= 4:
                spans.append([s + int(edge_idx.min()), s + int(edge_idx.max()) + 1])
        # Bars in front of a dark balcony door lose contrast: bridge
        # door-sized gaps between runs on the same slab.
        merged = []
        for sp in spans:
            if merged and sp[0] - merged[-1][1] < 0.15 * w:
                merged[-1][1] = sp[1]
            else:
                merged.append(sp)
        for s2, e2 in merged:
            if e2 - s2 >= 0.06 * w:
                found.append((x0 + s2, y0, e2 - s2, y1 - y0))
    return found


def _balcony_behind(railing, bands):
    """Wall behind a railing, up to the slab edge above it."""
    x, y, rw, rh = railing
    above = [b for b in bands if b[1] + b[3] <= y - 2]
    top = max(b[1] + b[3] for b in above) if above else max(0, y - 2 * rh)
    return (x, top, rw, y + rh - top)


def _pillars_under(balcony, bands, bmask, gray):
    """Columns supporting a balcony: narrow vertical bands with strong edges on
    both sides, near the balcony's ends, from the slab below it to the ground."""
    h, w = gray.shape
    x, y, bw, bh = balcony
    slab = [b for b in bands if abs(b[1] - (y + bh)) < 0.03 * h]
    y0 = int(slab[0][1] + slab[0][3]) if slab else int(y + bh)
    rows = np.nonzero(bmask[:, max(0, x):min(w, x + bw)].any(axis=1))[0]
    y1 = int(rows.max()) if len(rows) else h
    if y1 - y0 < 0.08 * h:
        return []
    out = []
    reach = int(0.05 * w)
    for end in (x, x + bw):
        xa, xb = max(0, end - reach), min(w, end + reach)
        cols = _vertical_edge_columns(gray, bmask, y0, y1, xa, xb) > 0.6
        idx = np.nonzero(cols)[0]
        best = None
        for i in range(len(idx)):
            for j in range(i + 1, len(idx)):
                width = idx[j] - idx[i]
                if 0.008 * w <= width <= 0.05 * w and not cols[idx[i] + 2:idx[j] - 1].any():
                    cand = (xa + idx[i], width)
                    if best is None or abs(cand[0] + width / 2 - end) < abs(best[0] + best[1] / 2 - end):
                        best = cand
        if best:
            out.append((best[0], y0, best[1], y1 - y0))
    return out


def _free_pillars(gray, bmask, avoid_boxes):
    """Free-standing columns anywhere on the building: pairs of long, nearly
    vertical, parallel edges a column-width apart, with a uniform strip
    between them that contrasts with its surroundings."""
    h, w = gray.shape
    rows = np.nonzero(bmask.any(axis=1))[0]
    if not len(rows):
        return []
    b_h = rows.max() - rows.min()
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 40, 120)
    edges[bmask == 0] = 0
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=int(0.15 * b_h),
                            minLineLength=int(0.25 * b_h), maxLineGap=6)
    if lines is None:
        return []
    vert = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        if abs(x2 - x1) <= 0.06 * abs(y2 - y1):
            if y1 > y2:
                x1, y1, x2, y2 = x2, y2, x1, y1
            vert.append((x1, y1, x2, y2))
    cands = []
    for i in range(len(vert)):
        for j in range(len(vert)):
            a, b = vert[i], vert[j]
            ma, mb = (a[0] + a[2]) / 2, (b[0] + b[2]) / 2
            gap = mb - ma
            if not (0.012 * w <= gap <= 0.06 * w):
                continue
            top, bot = max(a[1], b[1]), min(a[3], b[3])
            if bot - top < 0.7 * min(a[3] - a[1], b[3] - b[1]) or bot - top < 0.25 * b_h:
                continue
            x0, x1 = int(ma) + 2, int(mb) - 1
            inner = gray[top:bot, x0:x1].astype(np.float32)
            left = gray[top:bot, max(0, int(ma) - (x1 - x0)):int(ma) - 1].astype(np.float32)
            right = gray[top:bot, int(mb) + 2:min(w, int(mb) + 2 + (x1 - x0))].astype(np.float32)
            if inner.size == 0 or left.size == 0 or right.size == 0:
                continue
            if inner.std() > 28:  # a column face is fairly uniform
                continue
            # A porch/veranda column catches the light and stands out brighter
            # than the shaded recess on *both* sides; a dark gap between two
            # columns is the opposite pattern and is rejected.
            if min(inner.mean() - left.mean(), inner.mean() - right.mean()) < 12:
                continue
            if ma < 0.02 * w or mb > 0.98 * w:  # frame / film borders are not columns
                continue
            box = (int(ma), int(top), int(mb - ma), int(bot - top))
            if any(_overlap_frac(box, ob) > 0.3 for ob in avoid_boxes):
                continue
            cands.append((box, float(bot - top)))
    out = []
    for box, length in sorted(cands, key=lambda c: -c[1]):
        if all(_overlap_frac(box, k) < 0.2 and _overlap_frac(k, box) < 0.2 for k in out):
            out.append(box)
    return out[:8]


def _overlap_frac(a, b):
    """Fraction of box a (x, y, w, h) covered by box b."""
    ix = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return ix * iy / max(1, a[2] * a[3])


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def detect(image_bgr: np.ndarray) -> dict:
    """Detect structural regions. Returns {detector, regions, note}."""
    H, W = image_bgr.shape[:2]
    s = min(1.0, WORK_SIDE / max(H, W))
    small = cv2.resize(image_bgr, (int(W * s), int(H * s)), interpolation=cv2.INTER_AREA) if s < 1 else image_bgr.copy()
    s = small.shape[1] / W
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    regions = []
    ai_boxes = []
    seg = None
    if detector_name() == "segformer":
        try:
            seg = _segment(small)
        except Exception as exc:  # pragma: no cover - optional dependency path
            log.warning("AI segmentation failed, using classical detector: %s", exc)

    scene = None
    grounding_used = False
    if seg is not None:
        labels, names = seg
        source = "segformer"
        raw = _class_mask(labels, names, BUILDING_CLASSES)
        raw = cv2.morphologyEx(raw, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        raw = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
        bmask = _fill(raw)          # wall outline: trees in front count as wall behind them
        open_mask = raw             # openings: only where the model sees building (not trees)
        # Scene map: what each pixel is, so rendering can leave plants,
        # furniture, sky and ground untouched and measurement can skip
        # ground/sky that a coarse outline swallowed.
        scene = np.full((h, w), SCENE_OCCLUDER, np.uint8)
        scene[_class_mask(labels, names, BUILDING_CLASSES) > 0] = SCENE_FACADE
        scene[_class_mask(labels, names, GROUND_SKY_CLASSES) > 0] = SCENE_GROUND_SKY
        scene[_class_mask(labels, names, OPENING_CLASSES) > 0] = SCENE_OPENING
        # Segment Anything, seeded inside the building mask, follows the
        # house's real silhouette (SegFormer's mask often swallows the
        # patio or garden walls in front of the house).
        key = "detect:" + hashlib.md5(small.tobytes()).hexdigest()  # content hash, never stale
        try:
            from . import smartselect
            sam = smartselect.building_outline(key, small, raw)
        except Exception as exc:  # pragma: no cover - optional dependency path
            log.warning("SAM outline failed: %s", exc)
            sam = None
        # Use SAM's silhouette only when it is at least as solid as
        # SegFormer's: a hole-filled SegFormer mask turns ragged exactly when
        # it swallows patios and garden walls (SAM fixes that), while on
        # clean scenes SAM can be the jaggier of the two.
        if sam is not None and _solidity(sam) >= _solidity(bmask) - 0.02:
            bmask = _fill(sam.astype(np.uint8) * 255)
            open_mask = cv2.bitwise_and(raw, cv2.dilate(bmask, np.ones((7, 7), np.uint8)))
        # Grounding DINO: open-vocabulary detection of the elements by name -
        # finds glass doors and windows that SegFormer calls "building".
        try:
            from . import grounding
            found = grounding.detect(image_bgr)
        except Exception as exc:  # pragma: no cover - optional dependency path
            log.warning("Grounding DINO failed: %s", exc)
            found = []
        grounding_used = bool(found)
        house = cv2.dilate(bmask, np.ones((9, 9), np.uint8))
        for g in found:
            x0, y0, x1, y1 = (v * s for v in g["box"])
            box = (x0, y0, x1 - x0, y1 - y0)
            if g["type"] != "gate" and _inside_frac(box, house) < 0.6:
                continue  # e.g. the neighbour's windows
            conf = min(0.95, 0.55 + g["score"])
            if g["type"] in ("window", "door"):
                ai_boxes.append((x0, y0, x1 - x0, y1 - y0, g["type"], conf))
                continue
            pts = None
            try:
                pts = grounding.refine_with_sam(key, small, (x0, y0, x1, y1))
            except Exception as exc:  # pragma: no cover
                log.warning("SAM refinement failed: %s", exc)
            regions.append(_region(g["type"], np.asarray(pts or _rect_points(*box), float) / s, conf, "grounding-dino"))
        # Elements the model segments on its own
        k = np.ones((3, 3), np.uint8)
        for cls, rtype in AI_REGION_CLASSES.items():
            m = _class_mask(labels, names, {cls})
            if not m.any():
                continue
            m = cv2.morphologyEx(m, cv2.MORPH_OPEN, k)
            if rtype in ("window", "door"):
                for pts in _mask_to_polygons(m, 0.0015 * h * w, rect_if_boxy=True):
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    ai_boxes.append((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys), rtype, 0.85))
            else:
                for pts in _mask_to_polygons(m, 0.003 * h * w, eps_frac=0.006, max_n=6):
                    regions.append(_region(rtype, np.asarray(pts, float) / s, 0.75, source))
        note = ("Building outline from AI scene segmentation (SegFormer, ADE20K); windows and doors from "
                "opening detection inside it. Review outlines before costing.")
    else:
        source = "heuristic"
        bmask = open_mask = _cv_building_mask(small, gray)
        note = ("Detected with classical image analysis (no AI model installed). Expect to adjust outlines; "
                "install requirements-ai.txt for AI segmentation.")

    def add(rtype, pts, conf, label=None):
        regions.append(_region(rtype, np.asarray(pts, float) / s, conf, source, label))

    for pts in _mask_to_polygons(bmask, 0.04 * h * w, eps_frac=0.004, max_n=3):
        regions.insert(0, _region("wall", np.asarray(pts, float) / s, 0.7 if seg is not None else 0.5, source))
    candidates = _openings(gray, open_mask)
    if scene is not None:
        # Dark rectangles that the model sees as furniture, plants, fences or
        # ground are not windows (chairs and barbecues fooled the old rule).
        def mostly_not_building(b):
            x, y, bw, bh = (int(v) for v in b[:4])
            patch = scene[y:y + bh, x:x + bw]
            return patch.size and (np.isin(patch, (SCENE_OCCLUDER, SCENE_GROUND_SKY))).mean() > 0.4
        candidates = [b for b in candidates if not mostly_not_building(b)]
    for x, y, bw, bh, kind, conf in _nms(ai_boxes + candidates)[:30]:
        add(kind, _rect_points(x, y, bw, bh), conf)

    bands = _slab_edges(gray, bmask)
    for i, (x, y, bw, bh) in enumerate(sorted(bands, key=lambda b: b[1])):
        add("roof_edge", _rect_points(x, y, bw, bh), 0.35, "Roof slab edge" if i == 0 else "Slab edge / sunshade")
    parapet = _parapet(bmask, bands)
    if parapet:
        add("parapet", parapet, 0.4)

    # Railings: from the AI model when it found them, else from baluster
    # patterns above slab edges. Each railing implies a balcony behind it,
    # and possibly pillars carrying that balcony.
    ai_rails = [r for r in regions if r["type"] == "railing"]
    rail_boxes = []
    for r in ai_rails:
        p = np.asarray(r["points"]) * s
        rail_boxes.append((int(p[:, 0].min()), int(p[:, 1].min()), int(np.ptp(p[:, 0])), int(np.ptp(p[:, 1]))))
    for box in _railings(gray, bmask, bands):
        if not any(box[0] < b[0] + b[2] and b[0] < box[0] + box[2] and box[1] < b[1] + b[3] and b[1] < box[1] + box[3]
                   for b in rail_boxes):
            rail_boxes.append(box)
            add("railing", _rect_points(*box), 0.45)
    for i, rail in enumerate(rail_boxes, 1):
        bal = _balcony_behind(rail, bands)
        add("balcony", _rect_points(*bal), 0.4, f"Balcony {i}" if len(rail_boxes) > 1 else "Balcony")
        bx, by, bw2, bh2 = (v / s for v in bal)
        # A recessed balcony is dark, so the opening detector may have boxed
        # the whole thing as a "window": drop such boxes.
        regions[:] = [r for r in regions if not (r["type"] == "window" and _covers(r["points"], (bx, by, bw2, bh2)))]
        for j, (px, py, pw, ph) in enumerate(_pillars_under(bal, bands, bmask, gray), 1):
            add("pillar", _rect_points(px, py, pw, ph), 0.35)

    # Free-standing columns elsewhere (porches, verandas), avoiding openings
    # and pillars already found.
    def box_of(r):
        p = np.asarray(r["points"]) * s
        return (p[:, 0].min(), p[:, 1].min(), np.ptp(p[:, 0]), np.ptp(p[:, 1]))

    avoid = [box_of(r) for r in regions if r["type"] in ("window", "door", "pillar", "railing")]
    for px, py, pw, ph in _free_pillars(gray, open_mask, avoid):
        add("pillar", _rect_points(px, py, pw, ph), 0.3)
    if scene is not None:
        note += (" Plants, furniture, sky and ground in front of the house are left unpainted."
                 " Missed a window or glass door? Use Smart select and click it.")
    if grounding_used:
        note = note.replace("windows and doors from opening detection inside it",
                            "windows, doors, pillars and balconies found by name (Grounding DINO) "
                            "and by opening detection")
    return {"detector": source, "regions": _dedupe(regions), "note": note, "scene": scene}


def _inside_frac(box, mask) -> float:
    x, y, w, h = (int(round(v)) for v in box)
    patch = mask[max(0, y):max(0, y + h), max(0, x):max(0, x + w)]
    return float((patch > 0).mean()) if patch.size else 0.0


def _dedupe(regions):
    """Drop a region mostly covered by an earlier-kept, more confident region
    of the same type (the AI and the rules can find the same pillar)."""
    def box(r):
        p = np.asarray(r["points"], float)
        return p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()

    kept = []
    for r in sorted(regions, key=lambda r: -(r.get("confidence") or 0)):
        if r["type"] != "wall":
            b = box(r)
            area = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
            dup = False
            for k in kept:
                if k["type"] != r["type"]:
                    continue
                kb = box(k)
                ix = max(0.0, min(b[2], kb[2]) - max(b[0], kb[0]))
                iy = max(0.0, min(b[3], kb[3]) - max(b[1], kb[1]))
                if ix * iy / min(area, max(1e-6, (kb[2] - kb[0]) * (kb[3] - kb[1]))) > 0.6:
                    dup = True
                    break
            if dup:
                continue
        kept.append(r)
    order = {id(r): i for i, r in enumerate(regions)}
    return sorted(kept, key=lambda r: order[id(r)])  # keep the original ordering


def _covers(points, box):
    """True if a region's box mostly coincides with ``box`` (x, y, w, h)."""
    p = np.asarray(points, float)
    x0, y0, x1, y1 = p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()
    bx, by, bw, bh = box
    ix = max(0.0, min(x1, bx + bw) - max(x0, bx))
    iy = max(0.0, min(y1, by + bh) - max(y0, by))
    inter = ix * iy
    area = max(1e-6, (x1 - x0) * (y1 - y0))
    return inter / area > 0.7 and area > 0.4 * bw * bh
