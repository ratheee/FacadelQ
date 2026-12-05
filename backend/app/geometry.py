"""Region masks, scale calibration, perspective correction and measurement.

Measurement model
-----------------
1. Every region is a polygon in image pixels. It is rasterised to a mask.
2. Overlaps are resolved by region priority (see ``REGION_TYPES``): a window
   drawn over a wall belongs to the window, so the wall's *effective* mask has
   the window cut out. Railings are see-through and are not cut out of what is
   behind them when rendering, but are still excluded from the area of the
   surface behind them for costing.
3. Optional **perspective correction**: the user marks the four corners of
   any rectangle lying on the facade (the wall itself, a big window). From
   that quad we estimate the camera focal length and the rectangle's true
   aspect ratio (Zhang & He, "Whiteboard scanning and image enhancement",
   2007), and build a homography H that maps the photo onto a fronto-parallel
   ("straightened") facade plane. Every pixel then counts with its true area
   in that plane: |det H| / w^3, the Jacobian of the homography. Mask logic is
   unchanged, so overlaps still work.
4. Pixel areas are converted to real units with the view's scale (pixels per
   foot, measured in the straightened plane when one is set), derived from a
   reference length the user marks, or from a standard-size object (door /
   window) when the user has not.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from .materials import REGION_TYPES

# Standard sizes used when the user has not calibrated the view.
STANDARD_DOOR_HEIGHT_FT = 7.0
STANDARD_WINDOW_HEIGHT_FT = 4.0
FALLBACK_IMAGE_WIDTH_FT = 40.0  # last resort: assume the frame is ~40 ft wide


def polygon_mask(points, shape) -> np.ndarray:
    mask = np.zeros(shape[:2], dtype=np.uint8)
    if points and len(points) >= 3:
        pts = np.round(np.asarray(points, dtype=np.float64)).astype(np.int32)
        cv2.fillPoly(mask, [pts], 255)
    return mask


def _priority(region) -> int:
    return REGION_TYPES.get(region.get("type"), REGION_TYPES["other"])["priority"]


def effective_masks(regions, shape, *, for_render: bool = False) -> dict[str, np.ndarray]:
    """Per-region masks with higher-priority regions cut out.

    For rendering, see-through regions (railings) are *not* cut out of what
    lies behind them, so a balcony re-cladding still shows through a new glass
    railing. For measurement they are cut out.
    """
    raw = {r["id"]: polygon_mask(r.get("points"), shape) for r in regions}
    out = {}
    for r in regions:
        m = raw[r["id"]].copy()
        p = _priority(r)
        for other in regions:
            if other["id"] == r["id"]:
                continue
            op = _priority(other)
            if for_render and other.get("type") == "railing":
                continue
            # Strictly-higher priority cuts; equal priority: later region wins.
            if op > p or (op == p and regions.index(other) > regions.index(r)):
                m[raw[other["id"]] > 0] = 0
        out[r["id"]] = m
    return out


# --------------------------------------------------------------------------
# Perspective
# --------------------------------------------------------------------------
def order_quad(points):
    """Order 4 points as TL, TR, BR, BL (works for roughly upright quads)."""
    pts = np.asarray(points, dtype=np.float64)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]])


def rectangle_aspect(tl, tr, br, bl, cx, cy):
    """True width/height of a rectangle seen as quad (tl, tr, br, bl).

    Zhang & He (2007): with square pixels and the principal point at the image
    centre (cx, cy), the focal length follows from the quad's vanishing
    geometry, and with it the real aspect ratio. Falls back to the affine
    estimate (ratio of mean side lengths) when the view is nearly
    fronto-parallel and the focal length is ill-conditioned.
    Returns (aspect, focal_px or None).
    """
    m1 = np.array([tl[0] - cx, tl[1] - cy, 1.0])
    m2 = np.array([tr[0] - cx, tr[1] - cy, 1.0])
    m3 = np.array([bl[0] - cx, bl[1] - cy, 1.0])
    m4 = np.array([br[0] - cx, br[1] - cy, 1.0])
    affine = (np.linalg.norm(m2[:2] - m1[:2]) + np.linalg.norm(m4[:2] - m3[:2])) / max(
        1e-9, np.linalg.norm(m3[:2] - m1[:2]) + np.linalg.norm(m4[:2] - m2[:2]))
    with np.errstate(all="ignore"):
        k2 = np.dot(np.cross(m1, m4), m3) / np.dot(np.cross(m2, m4), m3)
        k3 = np.dot(np.cross(m1, m4), m2) / np.dot(np.cross(m3, m4), m2)
        n2 = k2 * m2 - m1
        n3 = k3 * m3 - m1
        denom = n2[2] * n3[2]
        f2 = -(n2[0] * n3[0] + n2[1] * n3[1]) / denom if abs(denom) > 1e-12 else float("nan")
    if not (np.isfinite(f2) and f2 > 0):
        return float(affine), None
    f = math.sqrt(f2)
    a_inv = np.diag([1 / f, 1 / f, 1.0])
    num = n2 @ a_inv.T @ a_inv @ n2
    den = n3 @ a_inv.T @ a_inv @ n3
    if not (num > 0 and den > 0):
        return float(affine), None
    aspect = math.sqrt(num / den)
    # Guard against degenerate solutions (noisy clicks on a near-frontal view).
    if not (affine / 3 < aspect < affine * 3):
        return float(affine), None
    return float(aspect), float(f)


def plane_rectification(view):
    """Homography from the photo to the straightened facade plane, or None.

    view["plane"]["points"] = 4 corners of a rectangle on the facade.
    The rectangle maps to an axis-aligned rectangle with its true aspect
    ratio, about as tall (in px) as it appears in the photo.
    """
    plane = view.get("plane") or {}
    pts = plane.get("points")
    if not pts or len(pts) != 4:
        return None
    tl, tr, br, bl = order_quad(pts)
    if len({tuple(np.round(p, 3)) for p in (tl, tr, br, bl)}) < 4:
        return None
    w, h = float(view.get("width") or 0), float(view.get("height") or 0)
    aspect, focal = rectangle_aspect(tl, tr, br, bl, w / 2, h / 2)
    rh = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if rh < 4:
        return None
    rw = aspect * rh
    src = np.float32([tl, tr, br, bl])
    dst = np.float32([[0, 0], [rw, 0], [rw, rh], [0, rh]])
    H = cv2.getPerspectiveTransform(src, dst).astype(np.float64)
    return {"H": H, "aspect": aspect, "focal": focal}


def transform_points(points, H):
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    if H is None:
        return pts
    hom = np.c_[pts, np.ones(len(pts))] @ H.T
    w = hom[:, 2:3]
    w[np.abs(w) < 1e-12] = 1e-12
    return hom[:, :2] / w


def pixel_area_weights(H, shape):
    """Area of each photo pixel in the straightened plane: |det H| / w^3."""
    h, w = shape[:2]
    xs = np.arange(w, dtype=np.float64) + 0.5
    ys = np.arange(h, dtype=np.float64) + 0.5
    denom = H[2, 0] * xs[None, :] + H[2, 1] * ys[:, None] + H[2, 2]
    det = abs(np.linalg.det(H))
    with np.errstate(divide="ignore", invalid="ignore"):
        wts = det / np.abs(denom) ** 3
    wts[~np.isfinite(wts) | (denom <= 0)] = 0  # beyond the vanishing line
    return wts.astype(np.float32)


# --------------------------------------------------------------------------
# Scale
# --------------------------------------------------------------------------
def resolve_scale(view, rect=None) -> dict:
    """Return {ppf, source, note, perspective} for a view.

    ppf = pixels per foot (in the straightened plane when perspective
    correction is set). Priority: explicit user calibration line, then a door
    (7 ft), then the median window (4 ft), then a whole-frame fallback.
    """
    if rect is None:
        rect = plane_rectification(view)
    H = rect["H"] if rect else None
    persp = ({"aspect": round(rect["aspect"], 3), "focal_px": round(rect["focal"], 1) if rect["focal"] else None}
             if rect else None)
    scale = view.get("scale") or {}
    p1, p2, length = scale.get("p1"), scale.get("p2"), scale.get("length_ft")
    if p1 and p2 and length and float(length) > 0:
        a, b = transform_points([p1, p2], H)
        dist = float(np.linalg.norm(a - b))
        if dist > 2:
            return {"ppf": dist / float(length), "source": "user", "perspective": persp,
                    "note": f"Calibrated from a {float(length):g} ft reference line."}

    regions = view.get("regions") or []

    def heights(kind):
        hs = []
        for r in regions:
            if r.get("type") == kind and r.get("points") and len(r["points"]) >= 3:
                ys = transform_points(r["points"], H)[:, 1]
                hs.append(float(ys.max() - ys.min()))
        return [x for x in hs if x > 5]

    doors = heights("door")
    if doors:
        return {"ppf": max(doors) / STANDARD_DOOR_HEIGHT_FT, "source": "auto-door", "perspective": persp,
                "note": f"Estimated assuming the door is {STANDARD_DOOR_HEIGHT_FT:g} ft tall. Calibrate for better accuracy."}
    windows = heights("window")
    if windows:
        return {"ppf": float(np.median(windows)) / STANDARD_WINDOW_HEIGHT_FT, "source": "auto-window",
                "perspective": persp,
                "note": f"Estimated assuming windows are {STANDARD_WINDOW_HEIGHT_FT:g} ft tall. Calibrate for better accuracy."}
    width = view.get("width") or 1000
    if H is not None:
        xs = transform_points([[0, view.get("height", 0) / 2], [width, view.get("height", 0) / 2]], H)[:, 0]
        width = float(abs(xs[1] - xs[0])) or width
    return {"ppf": width / FALLBACK_IMAGE_WIDTH_FT, "source": "default", "perspective": persp,
            "note": f"No reference found - assumed the photo spans {FALLBACK_IMAGE_WIDTH_FT:g} ft. Please calibrate."}


# --------------------------------------------------------------------------
# Measurement
# --------------------------------------------------------------------------
# Region types whose measured area skips ground/sky/glass pixels of the scene
# map (a coarse outline that swallowed the patio shouldn't bill it as wall).
SCENE_AWARE_TYPES = {"wall", "parapet", "roof_edge", "balcony", "pillar", "other"}
_NOT_SURFACE = (2, 3)  # detection.SCENE_GROUND_SKY, SCENE_OPENING


def measure_view(view, scene=None) -> dict:
    """Measure every region in a view. Returns {scale, regions: {id: m}}.

    ``scene`` (optional, full-resolution uint8 map from detection): pixels of
    wall-type regions that the AI saw as ground, sky or glass/doors are not
    counted. Pixels hidden behind trees or furniture *are* counted - the wall
    behind them still needs finishing.

    m = {area_sqft, measured_area_sqft, length_ft, height_ft, sides,
         overridden, include}
    * area_sqft is what the estimator uses: override if given, else
      measured area x sides.
    * length_ft is the horizontal run (railings, gates, roof edges).
    """
    shape = (int(view["height"]), int(view["width"]))
    regions = view.get("regions") or []
    rect = plane_rectification(view)
    H = rect["H"] if rect else None
    scale = resolve_scale(view, rect)
    ppf = scale["ppf"]
    weights = pixel_area_weights(H, shape) if H is not None else None
    masks = effective_masks(regions, shape)
    not_surface = None
    if scene is not None and view.get("respect_scene", True) is not False and scene.shape[:2] == shape:
        not_surface = np.isin(scene, _NOT_SURFACE)
    result = {}
    for r in regions:
        m = masks[r["id"]] > 0
        if not_surface is not None and r.get("type") in SCENE_AWARE_TYPES:
            m = m & ~not_surface
        pts = r.get("points") or []
        raw = polygon_mask(pts, shape) > 0
        # Rasterising includes boundary pixels, inflating small shapes (a
        # 1.25 ft pillar gains ~1 px per side). Rescale by exact polygon area
        # / raw mask pixels.
        raw_px = int(raw.sum())
        corr = 1.0
        if raw_px and len(pts) >= 3:
            corr = min(1.0, max(0.75, abs(cv2.contourArea(np.asarray(pts, dtype=np.float32))) / raw_px))
        if weights is None:
            px_area = float(m.sum()) * corr
        else:
            px_area = float(weights[m].sum()) * corr
        rtype = REGION_TYPES.get(r.get("type"), REGION_TYPES["other"])
        sides = float(r.get("sides") or rtype["sides"])
        area = px_area / (ppf * ppf)

        if H is None:
            # A span from x0 to x1 rasterises to x1-x0+1 columns; drop the
            # extra boundary pixel (it matters when lengths are rounded up).
            cols = m.any(axis=0)
            length = max(0.0, float(cols.sum()) - 1) / ppf
            if cols.any():
                height = max(0.0, float(np.median(m.sum(axis=0)[cols])) - 1) / ppf
            else:
                height = 0.0
        else:
            # Straightened plane: horizontal run of the region's outline, and
            # mean height = area / run.
            if len(pts) >= 3 and m.any():
                xs = transform_points(pts, H)[:, 0]
                length = float(xs.max() - xs.min()) / ppf
            else:
                length = 0.0
            height = (area / length) if length > 0 else 0.0

        override = r.get("area_override_sqft")
        has_override = override not in (None, "") and float(override) > 0
        length_override = r.get("length_override_ft")
        if length_override not in (None, "") and float(length_override) > 0:
            length = float(length_override)
        result[r["id"]] = {
            "measured_area_sqft": round(area, 2),
            "sides": sides,
            "area_sqft": round(float(override) if has_override else area * sides, 2),
            "length_ft": round(length, 2),
            "height_ft": round(height, 2),
            "overridden": bool(has_override),
            "include": r.get("include", True) is not False,
        }
    return {"scale": scale, "regions": result}


def quad_homography(points, rect_w: float, rect_h: float):
    """Homography mapping a rect_w x rect_h texture rectangle onto a 4-point
    polygon. Used to warp textures so joints follow the quad's perspective."""
    if len(points) != 4:
        return None
    ordered = order_quad(points).astype(np.float32)
    if len({tuple(p) for p in ordered.tolist()}) < 4:
        return None
    src = np.array([[0, 0], [rect_w, 0], [rect_w, rect_h], [0, rect_h]], dtype=np.float32)
    return cv2.getPerspectiveTransform(src, ordered)


def quad_rect_size(points) -> tuple[float, float]:
    """Approximate rectified width/height (px) of a quad: mean of opposite sides."""
    tl, tr, br, bl = order_quad(points)
    w = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    h = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    return float(w), float(h)
