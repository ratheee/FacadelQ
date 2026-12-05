"""Structure detection on the sample house (classical path; the AI path needs
a model download and is evaluated separately on real photos)."""
import numpy as np
import pytest

from backend.app import detection, sample


def _box(points):
    p = np.asarray(points, float)
    return p[:, 0].min(), p[:, 1].min(), p[:, 0].max(), p[:, 1].max()


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union


@pytest.fixture(scope="module")
def detected():
    return detection.detect(sample.make_image())["regions"]


@pytest.mark.parametrize("label", ["Parapet wall", "Balcony railing", "Balcony wall", "Pillar left",
                                   "Pillar right", "GF window left", "GF window right", "FF window", "Main door"])
def test_element_found_where_it_is(detected, label):
    rtype, _, pts = next(t for t in sample.layout() if t[1] == label)
    truth = _box(pts)
    best = max((_iou(truth, _box(r["points"])) for r in detected if r["type"] == rtype), default=0)
    assert best > 0.7, f"{label}: best IoU {best:.2f}"


def test_no_window_duplicates_the_balcony(detected):
    bal = _box(next(t for t in sample.layout() if t[1] == "Balcony wall")[2])
    assert not any(r["type"] == "window" and _iou(bal, _box(r["points"])) > 0.5 for r in detected)


@pytest.mark.parametrize("phrase,rtype", [
    ("window", "window"), ("glass door", "door"), ("glass door door", "door"), ("railing gate", "railing"),
    ("balcony", "balcony"), ("pillar", "pillar"), ("gate", "gate"), ("tree", None),
])
def test_grounding_phrases_map_to_region_types(phrase, rtype):
    from backend.app.grounding import region_type
    assert region_type(phrase) == rtype


def test_blank_wall_has_no_railings_or_pillars():
    img = np.full((800, 1200, 3), (205, 215, 225), np.uint8)  # plain light wall, sky-blue cast removed
    img[:, :, :] = (190, 200, 215)
    regions = detection.detect(img)["regions"]
    assert not [r for r in regions if r["type"] in ("railing", "pillar", "balcony", "parapet")]
