"""End-to-end API tests: upload quality gating, detection, save/version
conflicts, rendering, estimate and PDF report."""
import os
import tempfile
import warnings

import cv2
import numpy as np
import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)
from fastapi.testclient import TestClient  # noqa: E402

from backend.app import sample  # noqa: E402
from backend.app.main import app  # noqa: E402

client = TestClient(app)


def jpeg(img, q=92):
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()


@pytest.fixture()
def project():
    return client.post("/api/projects", json={"name": "Test"}).json()


def upload(pid, *files):
    return client.post(f"/api/projects/{pid}/media",
                       files=[("files", (name, data, mime)) for name, data, mime in files]).json()


def test_upload_accepts_good_photo_and_detects_regions(project):
    res = upload(project["id"], ("house.jpg", jpeg(sample.make_image()), "image/jpeg"))
    assert len(res["accepted"]) == 1 and not res["rejected"]
    view = res["project"]["views"][0]
    types = {r["type"] for r in view["regions"]}
    assert {"wall", "window", "door"} <= types
    assert view["quality"]["usable"]


@pytest.mark.parametrize("name,make,expect", [
    ("tiny.jpg", lambda: cv2.resize(sample.make_image(), (300, 214)), "too small"),
    ("blurry.jpg", lambda: cv2.GaussianBlur(sample.make_image(), (0, 0), 12), "blurry"),
    ("dark.jpg", lambda: (sample.make_image() * 0.1).astype(np.uint8), "too dark"),
])
def test_upload_rejects_unusable_photos_with_guidance(project, name, make, expect):
    res = upload(project["id"], (name, jpeg(make()), "image/jpeg"))
    assert not res["accepted"]
    assert expect in res["rejected"][0]["reason"].lower()


def test_upload_rejects_non_image(project):
    res = upload(project["id"], ("notes.txt", b"hello", "text/plain"))
    assert "not a readable image" in res["rejected"][0]["reason"]


def test_video_upload_extracts_sharp_frames(project):
    img = sample.make_image()
    path = os.path.join(tempfile.mkdtemp(), "walk.mp4")
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 10, (img.shape[1], img.shape[0]))
    if not w.isOpened():
        pytest.skip("No MP4 encoder available")
    for i in range(30):  # 3 s pan with blur in the middle
        frame = np.roll(img, i * 12, axis=1)
        if 10 <= i < 20:
            frame = cv2.GaussianBlur(frame, (0, 0), 6)
        w.write(frame)
    w.release()
    with open(path, "rb") as f:
        res = upload(project["id"], ("walk.mp4", f.read(), "video/mp4"))
    assert 1 <= len(res["accepted"]) <= 4
    assert all("frame" in a["name"] for a in res["accepted"])


def test_sample_render_estimate_and_report():
    p = client.post("/api/sample").json()
    pid, vid = p["id"], p["views"][0]["id"]
    for d in p["designs"]:
        r = client.get(f"/api/projects/{pid}/views/{vid}/render", params={"design": d["id"]})
        assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
        e = client.get(f"/api/projects/{pid}/estimate", params={"design": d["id"]}).json()
        assert e["summary"]["grand_total"] > 0 and e["items"]
    r = client.get(f"/api/projects/{pid}/report.pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


def test_render_preserves_unassigned_pixels():
    p = client.post("/api/sample").json()
    pid, vid = p["id"], p["views"][0]["id"]
    original = cv2.imdecode(np.frombuffer(client.get(f"/api/projects/{pid}/views/{vid}/image").content, np.uint8), 1)
    rendered = cv2.imdecode(np.frombuffer(client.get(f"/api/projects/{pid}/views/{vid}/render").content, np.uint8), 1)
    # Sky (top strip) is never assigned a material: must be unchanged up to JPEG noise.
    diff = np.abs(original[:150].astype(int) - rendered[:150].astype(int)).mean()
    assert diff < 2.0


def test_save_round_trip_and_version_conflict():
    p = client.post("/api/sample").json()
    p["rates"] = {"emulsion_per_l": 400}
    p["views"][0]["regions"][0]["label"] = "Front wall"
    saved = client.put(f"/api/projects/{p['id']}", json=p)
    assert saved.status_code == 200
    s = saved.json()
    assert s["version"] == p["version"] + 1
    assert s["rates"]["emulsion_per_l"] == 400
    assert s["views"][0]["regions"][0]["label"] == "Front wall"
    stale = client.put(f"/api/projects/{p['id']}", json=p)  # old version number
    assert stale.status_code == 409


def test_client_cannot_inject_views_or_bad_region_types():
    p = client.post("/api/sample").json()
    p["views"].append({"id": "v_fake", "name": "x", "regions": []})
    p["views"][0]["regions"][0]["type"] = "spaceship"
    s = client.put(f"/api/projects/{p['id']}", json=p).json()
    assert [v["id"] for v in s["views"]] == [p["views"][0]["id"]]
    assert s["views"][0]["regions"][0]["type"] == "other"


def test_unknown_project_404():
    assert client.get("/api/projects/p_doesnotexist").status_code == 404
