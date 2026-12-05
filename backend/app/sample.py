"""Synthetic sample house with known dimensions.

Used for the one-click demo and as a ground-truth fixture in tests: the
house is drawn at exactly ``PPF`` pixels per foot, so measured areas can be
checked against true areas.

Facade: 36 ft wide, ground + first floor (10 ft each) and a 3 ft parapet,
two ground-floor windows, a main door, a first-floor window, a balcony with
a railing and two pillars.
"""
from __future__ import annotations

import cv2
import numpy as np

PPF = 30.0          # pixels per foot
W, H = 1400, 1000
X0, X1 = 160, 1240  # facade 36 ft
GROUND = 900
FF = GROUND - 10 * PPF          # 600: first-floor level
ROOF = FF - 10 * PPF            # 300: roof slab
PARAPET_TOP = ROOF - 3 * PPF    # 210


def _ft(v):
    return v * PPF


def _rect(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def layout():
    """Ground-truth regions (pixel polygons) for the sample house."""
    slab = 0.75 * PPF
    win_w, win_h, sill = _ft(5), _ft(4), _ft(3)
    door_w, door_h = _ft(3.5), _ft(7)
    bal_x0, bal_x1 = X0 + _ft(22), X0 + _ft(34)
    regions = [
        ("wall", "Main wall", _rect(X0, ROOF + slab, X1 - X0, GROUND - ROOF - slab)),
        ("parapet", "Parapet wall", _rect(X0, PARAPET_TOP, X1 - X0, ROOF - PARAPET_TOP)),
        ("roof_edge", "Roof slab edge", _rect(X0 - 12, ROOF, X1 - X0 + 24, slab)),
        ("roof_edge", "First-floor slab edge", _rect(X0 - 12, FF, X1 - X0 + 24, slab)),
        ("window", "GF window left", _rect(X0 + _ft(3), GROUND - sill - win_h, win_w, win_h)),
        ("window", "GF window right", _rect(X0 + _ft(26), GROUND - sill - win_h, win_w, win_h)),
        ("door", "Main door", _rect(X0 + _ft(16), GROUND - door_h, door_w, door_h)),
        ("window", "FF window", _rect(X0 + _ft(5), FF - sill - win_h, win_w, win_h)),
        ("balcony", "Balcony wall", _rect(bal_x0, ROOF + slab, bal_x1 - bal_x0, FF - ROOF - slab)),
        ("door", "Balcony door", _rect(bal_x0 + _ft(4), FF - door_h, door_w + _ft(1), door_h)),
        ("railing", "Balcony railing", _rect(bal_x0, FF - _ft(3.5), bal_x1 - bal_x0, _ft(3.5))),
        ("pillar", "Pillar left", _rect(bal_x0 - _ft(1.25), FF + slab, _ft(1.25), GROUND - FF - slab)),
        ("pillar", "Pillar right", _rect(bal_x1, FF + slab, _ft(1.25), GROUND - FF - slab)),
    ]
    return regions


def make_image(seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.zeros((H, W, 3), np.float32)
    # Sky gradient (RGB)
    t = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    img[:] = (np.array([0.45, 0.65, 0.92]) * (1 - t) + np.array([0.80, 0.88, 0.97]) * t)[:, :, None].transpose(0, 2, 1)
    # Ground
    img[GROUND:] = np.array([0.42, 0.40, 0.36])
    img[GROUND:] *= (1 + rng.normal(0, 0.05, (H - GROUND, W, 1))).astype(np.float32)
    img[GROUND + 20:, :, :] *= 0.95

    def fill(poly, color, noise=0.02):
        m = np.zeros((H, W), np.uint8)
        cv2.fillPoly(m, [np.int32(poly)], 1)
        n = rng.normal(0, noise, (H, W, 1)).astype(np.float32)
        img[m > 0] = (np.array(color, np.float32) * (1 + n))[m > 0]
        return m

    plaster = [0.86, 0.80, 0.70]
    for rtype, label, pts in layout():
        if rtype in ("wall", "parapet"):
            fill(pts, plaster, 0.03)
    for rtype, label, pts in layout():
        if rtype == "balcony":
            fill(pts, [0.80, 0.70, 0.58], 0.03)
    for rtype, label, pts in layout():
        if rtype == "pillar":
            fill(pts, [0.88, 0.84, 0.76], 0.02)
        if rtype == "roof_edge":
            fill(pts, [0.93, 0.92, 0.88], 0.015)
    # Shadows below slab edges (soft)
    for y in (ROOF + 0.75 * PPF, FF + 0.75 * PPF):
        y = int(y)
        for k in range(40):
            img[y + k, X0:X1] *= 0.78 + 0.22 * (k / 40)
    for rtype, label, pts in layout():
        if rtype == "window":
            p = np.int32(pts)
            fill(pts, [0.35, 0.32, 0.30], 0.01)  # frame
            x0, y0, x1, y1 = p[0][0] + 6, p[0][1] + 6, p[2][0] - 6, p[2][1] - 6
            glass = np.linspace(0.25, 0.45, x1 - x0, dtype=np.float32)[None, :, None]
            img[y0:y1, x0:x1] = np.array([0.30, 0.40, 0.48]) * (0.8 + glass)
            img[y0:y1, (x0 + x1) // 2 - 3:(x0 + x1) // 2 + 3] = [0.35, 0.32, 0.30]
        if rtype == "door":
            p = np.int32(pts)
            fill(pts, [0.42, 0.26, 0.15], 0.04)
            for yy in range(p[0][1] + 20, p[2][1] - 10, 50):
                img[yy:yy + 3, p[0][0] + 12:p[1][0] - 12] *= 0.75
    for rtype, label, pts in layout():
        if rtype == "railing":
            p = np.int32(pts)
            x0, y0, x1, y1 = p[0][0], p[0][1], p[2][0], p[2][1]
            img[y0:y0 + 6, x0:x1] = [0.15, 0.15, 0.16]
            for x in range(x0 + 6, x1, 14):
                img[y0:y1, x:x + 3] = [0.15, 0.15, 0.16]
    # Sunlight falloff left -> right and slight vignette
    xs = np.linspace(1.04, 0.9, W, dtype=np.float32)[None, :, None]
    img[:GROUND] *= xs
    img = np.clip(img, 0, 1)
    out = cv2.cvtColor((img * 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    return cv2.GaussianBlur(out, (3, 3), 0.6)
