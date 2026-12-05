"""Scene-aware measurement and rendering, and SAM mask -> polygon conversion
(the SAM model itself is exercised in the UI test, not here)."""
import cv2
import numpy as np
import pytest

from backend.app import sample
from backend.app.geometry import measure_view
from backend.app.render import render_view
from backend.app.smartselect import mask_to_polygon

from test_estimation import sample_view

FACADE, OCCLUDER, GROUND_SKY, OPENING = 0, 1, 2, 3


def _scene_with(rect, code):
    scene = np.zeros((sample.H, sample.W), np.uint8)
    x0, y0, x1, y1 = rect
    scene[y0:y1, x0:x1] = code
    return scene


def _wall(view):
    return next(r for r in view["regions"] if r["label"] == "Main wall")


def test_ground_inside_wall_outline_is_not_billed():
    v = sample_view()
    base = measure_view(v)["regions"][_wall(v)["id"]]["area_sqft"]
    # 10 x 2 ft patch of "ground" on plain wall below the left window (e.g. a
    # patio the outline swallowed) - clear of doors/windows, which are cut anyway
    scene = _scene_with((250, 820, 250 + 300, 820 + 60), GROUND_SKY)
    after = measure_view(v, scene)["regions"][_wall(v)["id"]]["area_sqft"]
    assert base - after == pytest.approx(20, rel=0.05)


def test_wall_behind_a_tree_is_still_billed():
    v = sample_view()
    base = measure_view(v)["regions"][_wall(v)["id"]]["area_sqft"]
    scene = _scene_with((400, 700, 700, 880), OCCLUDER)
    assert measure_view(v, scene)["regions"][_wall(v)["id"]]["area_sqft"] == pytest.approx(base, rel=1e-6)


def test_scene_can_be_switched_off_per_photo():
    v = sample_view()
    v["respect_scene"] = False
    scene = _scene_with((400, 800, 700, 890), GROUND_SKY)
    base = measure_view(sample_view())["regions"][_wall(v)["id"]]["area_sqft"]
    assert measure_view(v, scene)["regions"][_wall(v)["id"]]["area_sqft"] == pytest.approx(base, rel=1e-6)


def test_render_leaves_objects_in_front_untouched():
    img = sample.make_image()
    v = sample_view()
    scene = _scene_with((420, 720, 560, 880), OCCLUDER)  # e.g. a plant in front of the wall
    out = render_view(img, v, {_wall(v)["id"]: {"material_id": "paint_emulsion", "color": "#2f3b45"}}, scene)
    inside = np.abs(out[730:870, 430:550].astype(int) - img[730:870, 430:550].astype(int)).mean()
    painted = np.abs(out[830:880, 860:930].astype(int) - img[830:880, 860:930].astype(int)).mean()  # plain wall
    assert inside < 2 and painted > 40


def test_mask_to_polygon_gives_quad_for_rectangles_and_outline_otherwise():
    m = np.zeros((300, 400), np.uint8)
    m[50:200, 100:300] = 1
    quad = mask_to_polygon(m)
    assert len(quad) == 4
    xs, ys = [p[0] for p in quad], [p[1] for p in quad]
    assert min(xs) == pytest.approx(100, abs=3) and max(ys) == pytest.approx(199, abs=3)
    blob = np.zeros((300, 400), np.uint8)
    cv2.circle(blob, (200, 150), 80, 1, -1)
    poly = mask_to_polygon(blob)
    assert 8 <= len(poly) <= 80
    assert mask_to_polygon(np.zeros((50, 50), np.uint8)) is None
