"""Media intake: decode, normalise and quality-check uploads.

Checks (computed on a 1000 px-wide copy so thresholds are resolution
independent):

* resolution   - shorter side must be >= 480 px
* sharpness    - variance of the Laplacian (focus / motion-blur measure)
* exposure     - mean brightness and clipped highlights / crushed shadows
* contrast     - grey-level standard deviation (fog, glare, flat images)

Each check yields ``ok``, ``warn`` or ``fail``. Any ``fail`` rejects the
image with plain-language guidance; ``warn`` accepts it with advice.

Video uploads are sampled (~2 frames/s); the sharpest, mutually distinct
frames are kept as candidate views.
"""
from __future__ import annotations

import io
import os
import tempfile

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_SIDE = 1600       # stored working resolution
MIN_SHORT_SIDE = 480
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".avi", ".webm", ".mkv", ".m4v"}


def decode_image(data: bytes) -> np.ndarray | None:
    """Decode bytes to BGR, honouring EXIF orientation (phone photos)."""
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img).convert("RGB")
        return cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
    except Exception:
        arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        return arr


def normalise(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    s = MAX_SIDE / max(h, w)
    if s < 1:
        img = cv2.resize(img, (int(round(w * s)), int(round(h * s))), interpolation=cv2.INTER_AREA)
    return img


def assess(img: np.ndarray) -> dict:
    h, w = img.shape[:2]
    checks = []

    def add(name, status, value, message):
        checks.append({"check": name, "status": status, "value": value, "message": message})

    short = min(h, w)
    if short < MIN_SHORT_SIDE:
        add("resolution", "fail", f"{w}x{h}",
            f"Image is too small ({w}x{h}). Use a photo at least {MIN_SHORT_SIDE} px on the shorter side - "
            "most phone cameras at default settings are fine; avoid screenshots or WhatsApp-compressed copies.")
    elif short < 720:
        add("resolution", "warn", f"{w}x{h}", "Low resolution - details like railings may be hard to outline.")
    else:
        add("resolution", "ok", f"{w}x{h}", "Resolution is good.")

    s = 1000.0 / w
    probe = cv2.resize(img, (1000, max(1, int(h * s))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(probe, cv2.COLOR_BGR2GRAY)

    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if sharp < 12:
        add("sharpness", "fail", round(sharp, 1),
            "Photo is too blurry. Hold the phone steady (or lean on something), tap the house to focus, and retake.")
    elif sharp < 50:
        add("sharpness", "warn", round(sharp, 1), "Photo is slightly soft; edges may need manual correction.")
    else:
        add("sharpness", "ok", round(sharp, 1), "Photo is sharp.")

    mean = float(gray.mean())
    clipped_hi = float((gray >= 250).mean())
    clipped_lo = float((gray <= 5).mean())
    if mean < 45 or clipped_lo > 0.4:
        add("exposure", "fail", round(mean, 1),
            "Photo is too dark. Shoot in daylight - ideally morning or late afternoon with the sun behind you.")
    elif mean > 225 or clipped_hi > 0.45:
        add("exposure", "fail", round(mean, 1),
            "Photo is overexposed (washed out). Avoid shooting into the sun; tap the wall to set exposure.")
    elif mean < 70 or mean > 200 or clipped_hi > 0.2:
        add("exposure", "warn", round(mean, 1), "Lighting is not ideal; colours in the preview may be less accurate.")
    else:
        add("exposure", "ok", round(mean, 1), "Exposure is good.")

    contrast = float(gray.std())
    if contrast < 15:
        add("contrast", "fail", round(contrast, 1),
            "Image has almost no contrast (fog, glare or a blank surface). Make sure the whole house front is in frame.")
    elif contrast < 30:
        add("contrast", "warn", round(contrast, 1), "Low contrast - structure detection may miss some elements.")
    else:
        add("contrast", "ok", round(contrast, 1), "Contrast is good.")

    worst = "fail" if any(c["status"] == "fail" for c in checks) else (
        "warn" if any(c["status"] == "warn" for c in checks) else "ok")
    score = 100
    for c in checks:
        score -= {"ok": 0, "warn": 12, "fail": 40}[c["status"]]
    tips = []
    if worst != "fail":
        tips.append("For the best estimate, stand straight in front of the facade so walls look rectangular, "
                    "and include the full height of the building.")
    return {"status": worst, "usable": worst != "fail", "score": max(0, score),
            "sharpness": round(sharp, 1), "checks": checks, "tips": tips}


def extract_video_frames(data: bytes, suffix: str, max_frames: int = 4) -> list[np.ndarray]:
    """Pick the sharpest, mutually distinct frames from a walk-around video."""
    fd, path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        cap = cv2.VideoCapture(path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 25
        step = max(1, int(round(fps / 2)))
        candidates = []
        idx = 0
        while True:
            ok = cap.grab()
            if not ok:
                break
            if idx % step == 0:
                ok, frame = cap.retrieve()
                if ok and frame is not None:
                    small = cv2.resize(frame, (320, max(1, int(frame.shape[0] * 320 / frame.shape[1]))))
                    g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                    sharp = cv2.Laplacian(g, cv2.CV_64F).var()
                    hist = cv2.calcHist([small], [0, 1, 2], None, [8, 8, 8], [0, 256] * 3)
                    cv2.normalize(hist, hist)
                    candidates.append((sharp, idx, frame, hist))
            idx += 1
            if idx > fps * 300:  # cap at 5 minutes of footage
                break
        cap.release()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

    candidates.sort(key=lambda c: c[0], reverse=True)
    chosen = []
    for sharp, idx, frame, hist in candidates:
        if all(cv2.compareHist(hist, c[3], cv2.HISTCMP_CORREL) < 0.9 and abs(idx - c[1]) > step * 2 for c in chosen):
            chosen.append((sharp, idx, frame, hist))
        if len(chosen) >= max_frames:
            break
    chosen.sort(key=lambda c: c[1])
    return [c[2] for c in chosen]
