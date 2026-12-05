"""Perspective correction: photograph the sample facade (known dimensions)
with a synthetic pinhole camera at an angle, then check that marking the
facade plane recovers true areas, and that without it the far side is
under-measured."""
import math

import cv2
import numpy as np
import pytest

from backend.app import sample
from backend.app.geometry import measure_view, order_quad, rectangle_aspect
from backend.app.materials import REGION_TYPES
from backend.app.render import render_view

W, H = 1600, 1200


def _camera(yaw=35.0, pitch=6.0, f=1300.0, dist=48.0):
    """Homography: sample-image pixels -> photo pixels for a camera looking
    at the facade plane (z = 0, units = feet, y down)."""
    y, p = math.radians(yaw), math.radians(pitch)
    Ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
    Rx = np.array([[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]])
    R = Rx @ Ry
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    centre = np.array([18.0, 15.0, 0.0])  # middle of the 36 ft facade, ft
    t = -R @ centre + np.array([0, 0, dist])
    cam = K @ np.c_[R[:, 0], R[:, 1], t]            # facade ft -> photo px
    px_to_ft = np.array([[1 / sample.PPF, 0, -sample.X0 / sample.PPF],
                         [0, 1 / sample.PPF, -sample.PARAPET_TOP / sample.PPF],
                         [0, 0, 1]])
    return cam @ px_to_ft


def _tx(points, M):
    pts = np.c_[np.asarray(points, float), np.ones(len(points))] @ M.T
    return (pts[:, :2] / pts[:, 2:]).tolist()


def angled_view(with_plane=True, **cam):
    M = _camera(**cam)
    regions = []
    for i, (rtype, label, pts) in enumerate(sample.layout()):
        regions.append({"id": f"r{i}", "type": rtype, "label": label, "points": _tx(pts, M),
                        "sides": REGION_TYPES[rtype]["sides"], "include": True})
    door = next(r for r in sample.layout() if r[1] == "Main door")[2]
    x = door[1][0]
    p1, p2 = _tx([[x, door[1][1]], [x, door[2][1]]], M)
    wall = next(r for r in sample.layout() if r[1] == "Main wall")[2]
    view = {"id": "v", "width": W, "height": H, "regions": regions,
            "scale": {"p1": p1, "p2": p2, "length_ft": 7.0},
            "plane": {"points": _tx(wall, M)} if with_plane else None}
    return view, M


def by_label(view):
    m = measure_view(view)["regions"]
    return {r["label"]: m[r["id"]] for r in view["regions"]}


def test_aspect_ratio_recovered_from_angled_photo():
    view, _ = angled_view()
    tl, tr, br, bl = order_quad(view["plane"]["points"])
    aspect, focal = rectangle_aspect(tl, tr, br, bl, W / 2, H / 2)
    assert aspect == pytest.approx(36 / 19.25, rel=0.005)
    assert focal == pytest.approx(1300, rel=0.01)


@pytest.mark.parametrize("label,true_area", [
    ("GF window left", 20.0), ("GF window right", 20.0), ("Parapet wall", 108.0),
    ("Balcony railing", 42.0), ("Main door", 24.5),
])
def test_plane_correction_recovers_true_areas(label, true_area):
    view, _ = angled_view()
    assert by_label(view)[label]["area_sqft"] == pytest.approx(true_area, rel=0.03)


def test_railing_length_in_straightened_plane():
    view, _ = angled_view()
    assert by_label(view)["Balcony railing"]["length_ft"] == pytest.approx(12.0, rel=0.02)


def test_without_correction_angled_photo_is_mismeasured():
    plain, _ = angled_view(with_plane=False)
    m = by_label(plain)
    # Door-calibrated scale in the middle; the far-side window shrinks badly.
    far_err = abs(m["GF window right"]["area_sqft"] / 20.0 - 1)
    near_err = abs(m["GF window left"]["area_sqft"] / 20.0 - 1)
    assert max(far_err, near_err) > 0.15
    fixed = by_label(angled_view()[0])
    assert abs(fixed["GF window right"]["area_sqft"] / 20.0 - 1) < 0.03


def test_noisy_corner_clicks_stay_reasonable():
    view, _ = angled_view()
    rng = np.random.default_rng(1)
    view["plane"]["points"] = (np.asarray(view["plane"]["points"]) + rng.normal(0, 3, (4, 2))).tolist()
    assert by_label(view)["Parapet wall"]["area_sqft"] == pytest.approx(108.0, rel=0.08)


def test_render_with_plane():
    view, M = angled_view()
    img = cv2.warpPerspective(sample.make_image(), M, (W, H))
    wall = next(r for r in view["regions"] if r["label"] == "Main wall")
    out = render_view(img, view, {wall["id"]: {"material_id": "elevation_tile", "color": "#9a9590"}})
    assert out.shape == img.shape
    assert np.abs(out.astype(int) - img.astype(int)).mean() > 1  # something was drawn
