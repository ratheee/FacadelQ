"""Click-to-select with Segment Anything (SAM).

The user clicks once on a surface (a glass door, a wall face, a pillar) and
SAM returns its outline. That is far faster and more precise than drawing
polygons, and it is what makes correcting detection practical on real photos.

* Model: SlimSAM (a 50%-pruned SAM ViT-B, ~40 MB) by default. Set
  ``SAM_MODEL=facebook/sam-vit-base`` for the full model (~375 MB, a little
  sharper). Requires ``torch`` + ``transformers`` (requirements-ai.txt).
* The image embedding (the expensive part, ~3 s on CPU) is computed once per
  photo and cached, so every following click takes ~0.1 s.
* SAM returns three nested masks (part / object / whole). All three are sent
  back so the user can step between "smaller" and "larger".

Also used by detection to get a clean building outline from a few seed
points inside the SegFormer building mask.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import threading
from collections import OrderedDict

import cv2
import numpy as np

log = logging.getLogger(__name__)

_MODEL = None
_FAILED = False
_LOAD_LOCK = threading.Lock()
_RUN_LOCK = threading.Lock()     # torch inference: one at a time
_EMB: "OrderedDict[str, tuple]" = OrderedDict()
_EMB_MAX = 4


def available() -> bool:
    if _FAILED or os.environ.get("SMART_SELECT", "on") == "off":
        return False
    return bool(importlib.util.find_spec("torch") and importlib.util.find_spec("transformers"))


def load():
    global _MODEL, _FAILED
    with _LOAD_LOCK:
        if _MODEL is not None or _FAILED:
            return _MODEL
        try:
            from transformers import SamModel, SamProcessor
            name = os.environ.get("SAM_MODEL", "nielsr/slimsam-50-uniform")
            _MODEL = (SamModel.from_pretrained(name).eval(), SamProcessor.from_pretrained(name))
            log.info("Loaded Segment Anything model %s", name)
        except Exception as exc:
            _FAILED = True
            log.warning("Smart select unavailable (%s)", exc)
        return _MODEL


def _embedding(key: str, image_bgr: np.ndarray):
    from PIL import Image
    import torch

    if key in _EMB:
        _EMB.move_to_end(key)
        return _EMB[key]
    model, proc = load()
    pil = Image.fromarray(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))
    inputs = proc(pil, return_tensors="pt")
    with torch.no_grad():
        emb = model.get_image_embeddings(inputs["pixel_values"])
    entry = (emb, pil)
    _EMB[key] = entry
    while len(_EMB) > _EMB_MAX:
        _EMB.popitem(last=False)
    return entry


def masks(key: str, image_bgr: np.ndarray, points, negative=None, box=None):
    """SAM masks for positive (and optional negative) clicks, optionally with
    a box prompt (x0, y0, x1, y1). Returns [(mask uint8 HxW, score)] ordered
    small -> large."""
    import torch

    if load() is None:
        raise RuntimeError("Smart select model is not available")
    model, proc = _MODEL
    with _RUN_LOCK:
        emb, pil = _embedding(key, image_bgr)
        pts = [[float(x), float(y)] for x, y in points] + [[float(x), float(y)] for x, y in (negative or [])]
        lbl = [1] * len(points) + [0] * len(negative or [])
        extra = {"input_boxes": [[[float(v) for v in box]]]} if box is not None else {}
        inp = proc(pil, input_points=[[pts]], input_labels=[[lbl]], return_tensors="pt", **extra)
        inp.pop("pixel_values", None)
        with torch.no_grad():
            out = model(image_embeddings=emb, **inp, multimask_output=True)
        ms = proc.image_processor.post_process_masks(out.pred_masks, inp["original_sizes"],
                                                     inp["reshaped_input_sizes"])[0][0].numpy()
        scores = out.iou_scores[0, 0].numpy()
    result = [(m.astype(np.uint8), float(s)) for m, s in zip(ms, scores) if m.any()]
    result.sort(key=lambda r: int(r[0].sum()))
    return result


def mask_to_polygon(mask: np.ndarray):
    """Largest outer contour as a polygon: a clean quad when the shape is
    (nearly) four-sided, else a simplified outline (<= ~80 points)."""
    m = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    c = max(cnts, key=cv2.contourArea)
    area = cv2.contourArea(c)
    if area < 20:
        return None
    peri = cv2.arcLength(c, True)
    quad = cv2.approxPolyDP(c, 0.02 * peri, True)
    if len(quad) == 4 and cv2.isContourConvex(quad) and cv2.contourArea(quad) / area > 0.92:
        return quad.reshape(-1, 2).tolist()
    eps = 0.002 * peri
    poly = cv2.approxPolyDP(c, eps, True)
    while len(poly) > 80:
        eps *= 1.6
        poly = cv2.approxPolyDP(c, eps, True)
    return poly.reshape(-1, 2).tolist() if len(poly) >= 3 else None


def select(key: str, image_bgr: np.ndarray, points, negative=None):
    """Candidate outlines for a click, small -> large:
    [{points, area_frac, score}] (duplicates removed)."""
    h, w = image_bgr.shape[:2]
    out, seen = [], []
    for m, score in masks(key, image_bgr, points, negative):
        frac = float(m.mean())
        if any(abs(frac - s) < 0.002 for s in seen):
            continue
        poly = mask_to_polygon(m)
        if poly:
            seen.append(frac)
            out.append({"points": [[round(x, 1), round(y, 1)] for x, y in poly], "area_frac": round(frac, 4),
                        "score": round(score, 3)})
    return out


def building_outline(key: str, image_bgr: np.ndarray, building_mask: np.ndarray):
    """Clean building outline from SAM, seeded with ONE point at the most
    interior pixel of the (coarse) SegFormer building mask - the facade
    itself, not a garden wall or barbecue at the mask's edges.

    SAM returns three nested masks for that click, typically: the wall
    surface with the openings as holes / the whole house / house + patio.
    We take the one SAM is most confident in among those that lie on
    building pixels and cover a fair part of them. Returns a mask or None.
    """
    if not available() or load() is None:
        return None
    bm = (building_mask > 0).astype(np.uint8)
    dist = cv2.distanceTransform(bm, cv2.DIST_L2, 5)
    y, x = np.unravel_index(np.argmax(dist), dist.shape)
    if dist[y, x] < 8:
        return None
    bm_area = float(bm.sum())
    cands = []
    for m, score in masks(key, image_bgr, [(int(x), int(y))]):
        inter = float(((m > 0) & (bm > 0)).sum())
        precision = inter / max(1.0, float(m.sum()))   # lies on building pixels
        coverage = inter / bm_area                      # covers a fair part of them
        cands.append((m, score, precision, coverage))
    good = [c for c in cands if c[2] > 0.85 and c[3] > 0.3]
    return max(good, key=lambda c: c[1])[0] if good else None
