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

    if seg is not None:
        labels, names = seg
        source = "segformer"
        raw = _class_mask(labels, names, BUILDING_CLASSES)
        raw = cv2.morphologyEx(raw, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        raw = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
        bmask = _fill(raw)          # wall outline: trees in front count as wall behind them
        open_mask = raw             # openings: only where the model sees building (not trees)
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

    for pts in _mask_to_polygons(bmask, 0.04 * h * w, eps_frac=0.006, max_n=3):
        regions.insert(0, _region("wall", np.asarray(pts, float) / s, 0.7 if seg is not None else 0.5, source))
    for x, y, bw, bh, kind, conf in _nms(ai_boxes + _openings(gray, open_mask))[:30]:
        regions.append(_region(kind, np.asarray(_rect_points(x, y, bw, bh), float) / s, conf, source))
    for x, y, bw, bh in _slab_edges(gray, bmask):
        regions.append(_region("roof_edge", np.asarray(_rect_points(x, y, bw, bh), float) / s, 0.35, source,
                               "Slab edge / sunshade"))
    return {"detector": source, "regions": regions, "note": note}
