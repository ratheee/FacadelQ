"""Procedural material textures.

Each generator draws a texture of ``h x w`` pixels at a physical scale of
``ppf`` pixels per foot, so a 2 x 1 ft tile is drawn 2*ppf x 1*ppf pixels and
stays to scale with the house in the photo. Generators return float32 RGB in
[0, 1] and an alpha channel (1.0 for opaque finishes; partial for railings).

Procedural textures keep the prototype self-contained (no licensed texture
assets) and let colour be any value the user picks.
"""
from __future__ import annotations

import cv2
import numpy as np


def hex_to_rgb(value: str) -> np.ndarray:
    value = (value or "#cccccc").lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    try:
        return np.array([int(value[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32) / 255.0
    except ValueError:
        return np.array([0.8, 0.8, 0.8], dtype=np.float32)


def _noise(h: int, w: int, cell: float, rng: np.random.Generator) -> np.ndarray:
    """Smooth value noise in [-1, 1] with feature size ~``cell`` pixels."""
    cell = max(1.0, float(cell))
    gh, gw = int(h / cell) + 3, int(w / cell) + 3
    grid = rng.random((gh, gw), dtype=np.float32)
    big = cv2.resize(grid, (int(gw * cell), int(gh * cell)), interpolation=cv2.INTER_CUBIC)
    big = big[:h, :w]
    if big.shape != (h, w):
        big = cv2.resize(grid, (w, h), interpolation=cv2.INTER_CUBIC)
    return np.clip(big * 2 - 1, -1, 1)


def _vary(rgb: np.ndarray, rng, amount: float) -> np.ndarray:
    """Per-unit variation: mostly brightness, a little warm/cool shift (no
    per-channel noise, which produces unnatural pink/green units)."""
    tone = rng.uniform(1 - amount, 1 + amount)
    warm = rng.uniform(-amount / 6, amount / 6)
    return np.clip(rgb * tone + np.array([warm, warm * 0.3, -warm], np.float32), 0, 1)


def _opaque(img: np.ndarray):
    return np.clip(img, 0, 1).astype(np.float32), np.ones(img.shape[:2], np.float32)


def paint(h, w, ppf, rgb, params, rng):
    img = np.empty((h, w, 3), np.float32)
    img[:] = rgb
    n = _noise(h, w, max(2, ppf * 0.04), rng) * 0.012 + _noise(h, w, max(4, ppf * 2), rng) * 0.01
    return _opaque(img * (1 + n[..., None]))


def texture_finish(h, w, ppf, rgb, params, rng):
    img = np.empty((h, w, 3), np.float32)
    img[:] = rgb
    fine = _noise(h, w, max(1.5, ppf * 0.025), rng) * 0.07
    mid = _noise(h, w, max(3, ppf * 0.25), rng) * 0.03
    # Trowel strokes: noise stretched horizontally.
    strokes = cv2.resize(_noise(max(4, h // 3), max(4, w // 12), 2, rng), (w, h)) * 0.025
    return _opaque(img * (1 + (fine + mid + strokes)[..., None]))


def _courses(h, w, ppf, unit_h_ft, unit_w_ft, rgb, joint_rgb, joint_ft, rng,
             h_jitter, w_jitter, tone_var, bond_offset=None):
    """Shared generator for stone and brick: rows of units with joints."""
    img = np.empty((h, w, 3), np.float32)
    img[:] = joint_rgb
    shade = np.zeros((h, w), np.float32)
    j = max(1, int(round(joint_ft * ppf)))
    unit_h = max(3.0, unit_h_ft * ppf)
    unit_w = max(4.0, unit_w_ft * ppf)
    y, row = 0.0, 0
    while y < h:
        ch = unit_h * (rng.uniform(1 - h_jitter, 1 + h_jitter) if h_jitter else 1)
        if bond_offset is not None:
            x = -(unit_w * bond_offset if row % 2 else 0.0)
        else:
            x = -rng.uniform(0, unit_w)
        while x < w:
            cw = unit_w * (rng.uniform(1 - w_jitter, 1 + w_jitter) if w_jitter else 1)
            y0, y1 = int(y) + j // 2 + (j % 2), min(h, int(y + ch) - j // 2)
            x0, x1 = max(0, int(x) + j // 2 + (j % 2)), min(w, int(x + cw) - j // 2)
            if y1 > y0 and x1 > x0:
                img[y0:y1, x0:x1] = _vary(rgb, rng, tone_var)
                # light from above: top of each unit slightly brighter
                grad = np.linspace(0.06, -0.06, y1 - y0, dtype=np.float32)[:, None]
                shade[y0:y1, x0:x1] = grad
            x += cw
        y += ch
        row += 1
    return img, shade


def stone(h, w, ppf, rgb, params, rng):
    joint = rgb * 0.38
    img, shade = _courses(h, w, ppf, params.get("stone_h_ft", 0.45), params.get("stone_w_ft", 1.1),
                          rgb, joint, 0.04, rng, h_jitter=0.35, w_jitter=0.5, tone_var=0.18)
    rough = _noise(h, w, max(1.5, ppf * 0.03), rng) * 0.10 + _noise(h, w, max(2, ppf * 0.12), rng) * 0.08
    return _opaque(img * (1 + (rough + shade)[..., None]))


def brick(h, w, ppf, rgb, params, rng):
    mortar = np.array([0.78, 0.76, 0.72], np.float32)
    img, shade = _courses(h, w, ppf, params.get("brick_h_ft", 0.25), params.get("brick_w_ft", 0.75),
                          rgb, mortar, 0.035, rng, h_jitter=0, w_jitter=0, tone_var=0.12, bond_offset=0.5)
    rough = _noise(h, w, max(1.5, ppf * 0.02), rng) * 0.06
    return _opaque(img * (1 + (rough + shade * 0.5)[..., None]))


def tiles(h, w, ppf, rgb, params, rng):
    tw = max(4.0, params.get("tile_w_ft", 2.0) * ppf)
    th = max(3.0, params.get("tile_h_ft", 1.0) * ppf)
    lum = float(rgb.mean())
    grout = rgb * 0.55 if lum > 0.5 else np.clip(rgb * 1.6 + 0.1, 0, 1)
    j = max(1, int(round(0.01 * ppf)))
    img = np.empty((h, w, 3), np.float32)
    img[:] = grout
    ny, nx = int(h / th) + 2, int(w / tw) + 2
    for r in range(ny):
        for c in range(nx):
            y0, y1 = int(r * th) + j, int((r + 1) * th)
            x0, x1 = int(c * tw) + j, int((c + 1) * tw)
            if y0 < h and x0 < w:
                img[y0:min(y1, h), x0:min(x1, w)] = _vary(rgb, rng, 0.04)
    vein = cv2.resize(_noise(max(4, h // 6), max(4, w // 2), 2, rng), (w, h)) * 0.04
    return _opaque(img * (1 + vein[..., None]))


def wood(h, w, ppf, rgb, params, rng):
    pw = max(4.0, params.get("plank_ft", 0.5) * ppf)
    grain = cv2.resize(rng.random((max(4, h // 25), max(8, w // 2)), dtype=np.float32), (w, h),
                       interpolation=cv2.INTER_CUBIC) * 2 - 1
    fine = cv2.resize(rng.random((max(4, h // 6), w), dtype=np.float32), (w, h), interpolation=cv2.INTER_LINEAR) * 2 - 1
    img = np.empty((h, w, 3), np.float32)
    n_planks = int(w / pw) + 2
    for i in range(n_planks):
        x0, x1 = int(i * pw), min(w, int((i + 1) * pw))
        if x0 >= w:
            break
        img[:, x0:x1] = _vary(rgb, rng, 0.1)
        img[:, x0:min(w, x0 + max(1, int(ppf * 0.012)))] = rgb * 0.35
    return _opaque(img * (1 + (grain * 0.10 + fine * 0.05)[..., None]))


def acp(h, w, ppf, rgb, params, rng):
    pw = max(6.0, params.get("panel_w_ft", 4) * ppf)
    ph = max(4.0, params.get("panel_h_ft", 2) * ppf)
    j = max(1, int(round(0.03 * ppf)))
    img = np.empty((h, w, 3), np.float32)
    img[:] = rgb * 0.3
    sheen = np.linspace(0.05, -0.05, h, dtype=np.float32)[:, None]
    for r in range(int(h / ph) + 2):
        for c in range(int(w / pw) + 2):
            y0, y1 = int(r * ph) + j, int((r + 1) * ph)
            x0, x1 = int(c * pw) + j, int((c + 1) * pw)
            if y0 < h and x0 < w:
                img[y0:min(y1, h), x0:min(x1, w)] = _vary(rgb, rng, 0.015)
    return _opaque(img * (1 + sheen[..., None]))


def glass_railing(h, w, ppf, rgb, params, rng):
    img = np.empty((h, w, 3), np.float32)
    img[:] = rgb
    alpha = np.full((h, w), 0.32, np.float32)
    # Diagonal reflection streaks
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    streak = (np.sin((xx + yy * 0.6) / max(4.0, ppf * 1.2)) > 0.97).astype(np.float32)
    streak = cv2.GaussianBlur(streak, (0, 0), max(1.0, ppf * 0.05))
    img = img + streak[..., None] * 0.15
    alpha += streak * 0.08
    steel = np.array([0.78, 0.79, 0.81], np.float32)
    rail = max(2, int(0.15 * ppf))
    img[:rail] = steel
    img[rail // 2:rail] *= 0.85
    alpha[:rail] = 1.0
    # Panel joints every 4 ft and spigots every ~3 ft along the bottom.
    joint_w = max(1, int(0.02 * ppf))
    for x in np.arange(4 * ppf, w, 4 * ppf):
        xi = int(x)
        img[rail:, xi:xi + joint_w] = rgb * 0.6
        alpha[rail:, xi:xi + joint_w] = 0.7
    sp = max(3, int(params.get("spigot_spacing_ft", 3) * ppf))
    sw, sh = max(2, int(0.12 * ppf)), max(2, int(0.3 * ppf))
    for x in range(sp // 2, w, sp):
        img[h - sh:, x:x + sw] = steel * 0.9
        alpha[h - sh:, x:x + sw] = 1.0
    return np.clip(img, 0, 1), np.clip(alpha, 0, 1)


def metal_railing(h, w, ppf, rgb, params, rng):
    img = np.empty((h, w, 3), np.float32)
    img[:] = rgb
    alpha = np.zeros((h, w), np.float32)
    top = max(2, int(0.15 * ppf))
    bottom = max(2, int(0.1 * ppf))
    alpha[:top] = 1
    alpha[h - bottom:] = 1
    spacing = max(3.0, params.get("baluster_spacing_ft", 0.4) * ppf)
    bw = max(1, int(round(0.06 * ppf)))
    hi = np.clip(rgb + 0.18, 0, 1)
    for x in np.arange(spacing / 2, w, spacing):
        xi = int(x)
        alpha[:, xi:xi + bw] = 1
        img[:, xi:xi + 1] = hi  # highlight on one edge
    img[:max(1, top // 3)] = hi
    return img, alpha


GENERATORS = {
    "paint": paint,
    "texture_finish": texture_finish,
    "stone": stone,
    "brick": brick,
    "tiles": tiles,
    "wood": wood,
    "acp": acp,
    "glass_railing": glass_railing,
    "metal_railing": metal_railing,
}

# Textures that are drawn without re-using the photo's lighting (they are
# objects placed in front of the wall, not finishes on it).
UNSHADED = {"glass_railing", "metal_railing"}


def generate(kind: str, h: int, w: int, ppf: float, color: str, params: dict, seed: int):
    gen = GENERATORS.get(kind, paint)
    rng = np.random.default_rng(seed)
    return gen(max(1, h), max(1, w), max(2.0, float(ppf)), hex_to_rgb(color), params or {}, rng)
