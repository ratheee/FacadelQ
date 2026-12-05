"""Renovation visualisation: composite selected materials onto the photo.

For each region with a material assigned (lowest priority first):

1. Generate the material texture at real-world scale (pixels per foot from
   the view's calibration).
2. Perspective: if the view has a facade plane (perspective correction), the
   texture is generated in the straightened plane and projected back through
   the plane homography. Otherwise, a 4-point region gets its own homography,
   and any other shape is tiled over its bounding box.
3. Re-light the texture with the photo's own illumination: a smoothed
   luminance map of the original surface (computed with mask-aware
   normalised convolution so dark windows do not bleed into the wall)
   divided by the surface's typical brightness. Sunlit parts show the true
   colour; shadows, soffit shade and gradients survive. This is what keeps
   the redesign looking like *this* house rather than a flat colour fill.
4. Alpha-blend inside the region's effective mask (edges feathered by ~1px).

The original pixels outside assigned regions are untouched, so the building
structure is preserved exactly.
"""
from __future__ import annotations

import hashlib

import cv2
import numpy as np

from .geometry import (SCENE_AWARE_TYPES, effective_masks, plane_rectification, quad_homography, quad_rect_size,
                       resolve_scale, transform_points)
from .materials import MATERIALS_BY_ID, REGION_TYPES
from .textures import UNSHADED, generate


def _seed(text: str) -> int:
    return int(hashlib.sha1(text.encode()).hexdigest()[:8], 16)


def _plane_texture(kind, params, color, ppf, seed, bbox, H):
    """Texture generated in the straightened facade plane, projected back
    onto the photo, so joints and courses converge like the real wall."""
    x, y, bw, bh = bbox
    corners = transform_points([[x, y], [x + bw, y], [x + bw, y + bh], [x, y + bh]], H)
    if not np.all(np.isfinite(corners)):
        return None
    rx0, ry0 = np.floor(corners.min(axis=0))
    rx1, ry1 = np.ceil(corners.max(axis=0))
    rw, rh = int(rx1 - rx0), int(ry1 - ry0)
    if rw < 2 or rh < 2 or rw * rh > 8 * bw * bh + 4_000_000:
        return None  # region reaches too close to the vanishing line
    tex, alpha = generate(kind, rh, rw, ppf, color, params, seed)
    to_rect = np.array([[1, 0, rx0], [0, 1, ry0], [0, 0, 1]], dtype=np.float64)
    from_img = np.array([[1, 0, -x], [0, 1, -y], [0, 0, 1]], dtype=np.float64)
    M = from_img @ np.linalg.inv(H) @ to_rect
    tex = cv2.warpPerspective(tex, M, (bw, bh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    alpha = cv2.warpPerspective(alpha, M, (bw, bh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return tex, alpha


def _region_texture(region, material, color, ppf, bbox, H=None):
    x, y, bw, bh = bbox
    kind = material["texture"]
    params = material.get("params", {})
    seed = _seed(region["id"] + material["id"])
    if H is not None:
        out = _plane_texture(kind, params, color, ppf, seed, bbox, H)
        if out is not None:
            return out
    pts = region.get("points") or []
    if len(pts) == 4:
        rw, rh = quad_rect_size(pts)
        if rw > 4 and rh > 4:
            # Texture rectangle in "facade space", same ppf as the image at the
            # reference depth, then projected onto the quad.
            tex, alpha = generate(kind, int(rh), int(rw), ppf, color, params, seed)
            H = quad_homography(pts, rw, rh)
            if H is not None:
                T = np.array([[1, 0, -x], [0, 1, -y], [0, 0, 1]], dtype=np.float64) @ H
                tex = cv2.warpPerspective(tex, T, (bw, bh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
                alpha = cv2.warpPerspective(alpha, T, (bw, bh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
                return tex, alpha
    return generate(kind, bh, bw, ppf, color, params, seed)


def _lighting(gray_sub: np.ndarray, mask_sub: np.ndarray, ppf: float) -> np.ndarray:
    m = (mask_sub > 0).astype(np.float32)
    sigma = max(2.0, ppf * 0.5)
    num = cv2.GaussianBlur(gray_sub * m, (0, 0), sigma)
    den = cv2.GaussianBlur(m, (0, 0), sigma)
    low = num / np.maximum(den, 1e-4)
    # Keep a little of the fine detail (surface relief, soft shadow edges).
    light = 0.82 * low + 0.18 * gray_sub
    vals = light[m > 0]
    ref = float(np.percentile(vals, 75)) if vals.size else 0.5
    ref = max(ref, 0.05)
    return np.clip(light / ref, 0.35, 1.25)


def render_view(image_bgr: np.ndarray, view: dict, assignments: dict, scene=None) -> np.ndarray:
    """Return the redesigned image (BGR uint8).

    ``scene`` (optional full-resolution map from detection): wall-type
    finishes are only painted on pixels the AI sees as building wall, so
    plants, furniture, people, glass, sky and ground in front of the house
    stay exactly as photographed. The user can switch this off per photo.
    """
    h, w = image_bgr.shape[:2]
    regions = view.get("regions") or []
    if not regions or not assignments:
        return image_bgr.copy()
    paintable = None
    if scene is not None and view.get("respect_scene", True) is not False and scene.shape[:2] == (h, w):
        paintable = cv2.GaussianBlur((scene == 0).astype(np.float32), (0, 0), 1.2)
    rect = plane_rectification(view)
    H = rect["H"] if rect else None
    ppf = resolve_scale(view, rect)["ppf"]
    rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    # Illumination proxy: the max colour channel (HSV "value"), not luma.
    # Luma confuses old paint colour with shadow (blue paint has ~half the
    # luma of yellow under the same light, so the old colour boundary would
    # ghost through the new finish); max-channel is nearly equal for
    # saturated paints yet still drops proportionally in shadow.
    gray = image_bgr.max(axis=2).astype(np.float32) / 255.0
    out = rgb.copy()
    masks = effective_masks(regions, (h, w), for_render=True)

    order = sorted(regions, key=lambda r: REGION_TYPES.get(r.get("type"), REGION_TYPES["other"])["priority"])
    for region in order:
        a = assignments.get(region["id"])
        if not a or not a.get("material_id") or a["material_id"] == "original":
            continue
        material = MATERIALS_BY_ID.get(a["material_id"])
        if not material:
            continue
        mask = masks[region["id"]]
        if not mask.any():
            continue
        x, y, bw, bh = cv2.boundingRect(mask)
        color = a.get("color") or material["default_color"]
        tex, alpha = _region_texture(region, material, color, ppf, (x, y, bw, bh), H)
        mask_sub = mask[y:y + bh, x:x + bw]
        soft = cv2.GaussianBlur(mask_sub.astype(np.float32) / 255.0, (0, 0), 0.8) * (mask_sub > 0)
        light_mask = mask_sub
        if paintable is not None and region.get("type") in SCENE_AWARE_TYPES:
            p = paintable[y:y + bh, x:x + bw]
            soft = soft * p
            light_mask = (mask_sub > 0) & (p > 0.5)
            if not light_mask.any():
                continue
            light_mask = light_mask.astype(np.uint8) * 255
        if material["texture"] not in UNSHADED:
            tex = tex * _lighting(gray[y:y + bh, x:x + bw], light_mask, ppf)[..., None]
        a_total = (alpha * soft)[..., None]
        sub = out[y:y + bh, x:x + bw]
        out[y:y + bh, x:x + bw] = sub * (1 - a_total) + np.clip(tex, 0, 1) * a_total

    return cv2.cvtColor((np.clip(out, 0, 1) * 255).round().astype(np.uint8), cv2.COLOR_RGB2BGR)
