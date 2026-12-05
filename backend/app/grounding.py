"""Open-vocabulary element detection with Grounding DINO (+ SAM refinement).

Grounding DINO finds objects named in a text prompt - here "window. glass
door. door. balcony. pillar. railing. gate." - so it finds glass doors and
windows that a general scene model labels as plain "building". Each box is
then tightened into an outline with Segment Anything when SAM's mask agrees
with the box, else the box itself is used (windows and doors are rectangles
anyway).

Model: IDEA-Research/grounding-dino-tiny (Apache-2.0, ~660 MB), ~5 s per
photo on CPU at 800 px. Override with GDINO_MODEL; disable with
GROUNDING=off. Requires torch + transformers (requirements-ai.txt).
"""
from __future__ import annotations

import importlib.util
import logging
import os
import threading

import cv2
import numpy as np

log = logging.getLogger(__name__)

PROMPT = "window. glass door. door. balcony. pillar. railing. gate."
# Phrase -> region type. Order matters for merged phrases such as
# "railing gate" (a stair railing) or "glass door door".
PHRASES = [("window", "window"), ("railing", "railing"), ("balcony", "balcony"), ("pillar", "pillar"),
           ("column", "pillar"), ("door", "door"), ("gate", "gate")]
MIN_SCORE = {"gate": 0.4}   # "gate" fires on cabinets and boards at low scores
DEFAULT_MIN_SCORE = 0.3
WORK_SIDE = 800

_MODEL = None
_FAILED = False
_LOCK = threading.Lock()


def available() -> bool:
    if _FAILED or os.environ.get("GROUNDING", "on") == "off":
        return False
    return bool(importlib.util.find_spec("torch") and importlib.util.find_spec("transformers"))


def load():
    global _MODEL, _FAILED
    with _LOCK:
        if _MODEL is not None or _FAILED:
            return _MODEL
        try:
            from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
            name = os.environ.get("GDINO_MODEL", "IDEA-Research/grounding-dino-tiny")
            _MODEL = (AutoProcessor.from_pretrained(name),
                      AutoModelForZeroShotObjectDetection.from_pretrained(name).eval())
            log.info("Loaded Grounding DINO %s", name)
        except Exception as exc:
            _FAILED = True
            log.warning("Grounding DINO unavailable (%s)", exc)
        return _MODEL


def region_type(phrase: str) -> str | None:
    phrase = phrase.lower()
    for word, rtype in PHRASES:
        if word in phrase:
            return rtype
    return None


def detect(image_bgr: np.ndarray) -> list[dict]:
    """[{type, box: (x0, y0, x1, y1) in image px, score, phrase}]"""
    if not available() or load() is None:
        return []
    import torch
    from PIL import Image

    proc, model = _MODEL
    h, w = image_bgr.shape[:2]
    s = min(1.0, WORK_SIDE / max(h, w))
    img = cv2.resize(image_bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else image_bgr
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    with _LOCK, torch.no_grad():
        inputs = proc(images=pil, text=PROMPT, return_tensors="pt")
        out = model(**inputs)
        res = proc.post_process_grounded_object_detection(
            out, inputs.input_ids, threshold=DEFAULT_MIN_SCORE, text_threshold=0.25,
            target_sizes=[pil.size[::-1]])[0]
    labels = res.get("text_labels", res.get("labels"))
    found = []
    for box, score, phrase in zip(res["boxes"].tolist(), res["scores"].tolist(), labels):
        rtype = region_type(str(phrase))
        if not rtype or score < MIN_SCORE.get(rtype, DEFAULT_MIN_SCORE):
            continue
        x0, y0, x1, y1 = (v / s for v in box)
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        found.append({"type": rtype, "box": (x0, y0, x1, y1), "score": float(score), "phrase": str(phrase).strip()})
    return found


def refine_with_sam(key: str, image_bgr: np.ndarray, box) -> list | None:
    """Tighten a box into an outline with SAM; None if SAM's mask doesn't
    match the box well (then the caller keeps the box)."""
    from . import smartselect

    if not smartselect.available() or smartselect.load() is None:
        return None
    x0, y0, x1, y1 = box
    best = None
    for m, score in smartselect.masks(key, image_bgr, [((x0 + x1) / 2, (y0 + y1) / 2)], box=box):
        ys, xs = np.nonzero(m)
        if not len(xs):
            continue
        mx0, my0, mx1, my1 = xs.min(), ys.min(), xs.max(), ys.max()
        ix = max(0.0, min(x1, mx1) - max(x0, mx0))
        iy = max(0.0, min(y1, my1) - max(y0, my0))
        inter = ix * iy
        union = (x1 - x0) * (y1 - y0) + (mx1 - mx0) * (my1 - my0) - inter
        iou = inter / max(1.0, union)
        fill = float(m[int(y0):int(y1), int(x0):int(x1)].mean()) if y1 > y0 and x1 > x0 else 0.0
        if iou > 0.75 and fill > 0.6 and (best is None or score > best[1]):
            best = (m, score)
    if best is None:
        return None
    return smartselect.mask_to_polygon(best[0])
