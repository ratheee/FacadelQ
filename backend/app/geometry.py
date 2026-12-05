"""Region masks, scale calibration and surface measurement.

Measurement model
-----------------
1. Every region is a polygon in image pixels. It is rasterised to a mask.
2. Overlaps are resolved by region priority (see ``REGION_TYPES``): a window
   drawn over a wall belongs to the window, so the wall's *effective* mask has
   the window cut out. Railings are see-through and are not cut out of what is
   behind them when rendering, but are still excluded from the area of the
   surface behind them for costing (you do not paint behind a railing twice).
3. Pixel counts are converted to real units with the view's scale
   (pixels per foot), derived from a reference length the user marks, or
   from a standard-size object (door / window) when the user has not.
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


def resolve_scale(view) -> dict:
    """Return {ppf, source, note} for a view.

    ppf = pixels per foot. Priority: explicit user calibration line, then a
    door (7 ft), then the median window (4 ft), then a whole-frame fallback.
    """
    scale = view.get("scale") or {}
    p1, p2, length = scale.get("p1"), scale.get("p2"), scale.get("length_ft")
    if p1 and p2 and length and float(length) > 0:
        dist = math.dist(p1, p2)
        if dist > 2:
            return {"ppf": dist / float(length), "source": "user",
                    "note": f"Calibrated from a {float(length):g} ft reference line."}

    regions = view.get("regions") or []

    def heights(kind):
        hs = []
        for r in regions:
            if r.get("type") == kind and r.get("points") and len(r["points"]) >= 3:
                ys = [p[1] for p in r["points"]]
                hs.append(max(ys) - min(ys))
        return [h for h in hs if h > 5]

    doors = heights("door")
    if doors:
        return {"ppf": max(doors) / STANDARD_DOOR_HEIGHT_FT, "source": "auto-door",
                "note": f"Estimated assuming the door is {STANDARD_DOOR_HEIGHT_FT:g} ft tall. Calibrate for better accuracy."}
    windows = heights("window")
    if windows:
        return {"ppf": float(np.median(windows)) / STANDARD_WINDOW_HEIGHT_FT, "source": "auto-window",
                "note": f"Estimated assuming windows are {STANDARD_WINDOW_HEIGHT_FT:g} ft tall. Calibrate for better accuracy."}
    width = view.get("width") or 1000
    return {"ppf": width / FALLBACK_IMAGE_WIDTH_FT, "source": "default",
            "note": f"No reference found - assumed the photo spans {FALLBACK_IMAGE_WIDTH_FT:g} ft. Please calibrate."}


def measure_view(view) -> dict:
    """Measure every region in a view. Returns {region_id: measurement}.

    measurement = {area_sqft, length_ft, height_ft, sides, measured_area_sqft,
                   overridden, include}
    * area_sqft is what the estimator uses: override if given, else
      measured area x sides.
    * length_ft is the horizontal run (railings, gates, roof edges).
    """
    shape = (int(view["height"]), int(view["width"]))
    regions = view.get("regions") or []
    scale = resolve_scale(view)
    ppf = scale["ppf"]
    masks = effective_masks(regions, shape)
    result = {}
    for r in regions:
        m = masks[r["id"]] > 0
        px = int(m.sum())
        # Rasterising includes boundary pixels, inflating small shapes (a
        # 1.25 ft pillar gains ~1 px per side). Rescale pixel counts by the
        # exact polygon area / raw mask pixels.
        raw_px = int((polygon_mask(r.get("points"), shape) > 0).sum())
        if raw_px and r.get("points") and len(r["points"]) >= 3:
            poly_area = abs(cv2.contourArea(np.asarray(r["points"], dtype=np.float32)))
            px = px * min(1.0, max(0.75, poly_area / raw_px))
        rtype = REGION_TYPES.get(r.get("type"), REGION_TYPES["other"])
        sides = float(r.get("sides") or rtype["sides"])
        area = px / (ppf * ppf)
        # A span from x0 to x1 rasterises to x1-x0+1 columns; drop the extra
        # boundary pixel (it matters when lengths are rounded up, e.g. a 12 ft
        # railing measured as 12.03 ft would get an extra spigot).
        cols = m.any(axis=0)
        length = max(0.0, float(cols.sum()) - 1) / ppf
        if cols.any():
            col_heights = m.sum(axis=0)[cols]
            height = max(0.0, float(np.median(col_heights)) - 1) / ppf
        else:
            height = 0.0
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
    polygon (ordered TL, TR, BR, BL after sorting). Used to warp textures so
    that courses and tile joints follow the facade's perspective."""
    pts = np.asarray(points, dtype=np.float32)
    if pts.shape != (4, 2):
        return None
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    ordered = np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype=np.float32)
    if len({tuple(p) for p in ordered.tolist()}) < 4:
        return None
    src = np.array([[0, 0], [rect_w, 0], [rect_w, rect_h], [0, rect_h]], dtype=np.float32)
    return cv2.getPerspectiveTransform(src, ordered)


def quad_rect_size(points) -> tuple[float, float]:
    """Approximate rectified width/height (px) of a quad: mean of opposite sides."""
    pts = np.asarray(points, dtype=np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    tl, tr, br, bl = pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]
    w = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    h = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    return float(w), float(h)
