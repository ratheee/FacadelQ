"""HTTP API + static frontend.

Run:  uvicorn backend.app.main:app --port 8000   (from the project root)

Heavy endpoints (upload, detect, render, report) are plain ``def`` so
FastAPI runs them in its worker thread pool; many users can work at once
without blocking the event loop. Project writes are serialised per project
and version-checked (see storage.py).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

import cv2
from fastapi import Body, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import detection, quality, sample, storage
from .estimate import estimate
from .geometry import measure_view
from .materials import REGION_TYPES, catalog
from .render import render_view
from .report import build_report

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("renovate")

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
MAX_IMAGE_BYTES = 40 * 1024 * 1024
MAX_VIDEO_BYTES = 300 * 1024 * 1024

app = FastAPI(title="Exterior Renovation Planner", version="1.0")
storage.init()

if detection.detector_name() == "segformer":
    # Warm the model up in the background so the first upload isn't slow
    # (load ~20 s on CPU; first run also downloads ~110 MB of weights).
    import threading
    threading.Thread(target=detection._load_segformer, daemon=True).start()


# ---------------------------------------------------------------- helpers
def _project(pid: str) -> dict:
    try:
        doc = storage.get(pid)
    except ValueError:
        doc = None
    if not doc:
        raise HTTPException(404, "Project not found")
    return doc


def _view(doc: dict, vid: str) -> dict:
    v = next((v for v in doc.get("views", []) if v["id"] == vid), None)
    if not v:
        raise HTTPException(404, "View not found")
    return v


def _design(doc: dict, did: str | None) -> dict:
    designs = doc.get("designs") or []
    if not designs:
        raise HTTPException(400, "Project has no designs")
    return next((d for d in designs if d["id"] == did), designs[0])


def _image_path(pid: str, vid: str) -> Path:
    return storage.project_dir(pid) / "views" / f"{vid}.jpg"


def _load_image(pid: str, vid: str):
    img = cv2.imread(str(_image_path(pid, vid)))
    if img is None:
        raise HTTPException(404, "Image missing")
    return img


def _render_path(pid: str, view: dict, design: dict) -> Path:
    """Render (or reuse a cached render of) one view under one design."""
    ids = {r["id"] for r in view.get("regions", [])}
    key_src = json.dumps({"regions": view.get("regions"), "scale": view.get("scale"),
                          "a": {k: v for k, v in design.get("assignments", {}).items() if k in ids}, "v": 4},
                         sort_keys=True)
    key = hashlib.sha1(key_src.encode()).hexdigest()[:16]
    out_dir = storage.project_dir(pid) / "renders"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"{view['id']}_{key}.jpg"
    if not path.exists():
        img = _load_image(pid, view["id"])
        result = render_view(img, view, design.get("assignments", {}))
        tmp = path.with_suffix(".tmp.jpg")
        cv2.imwrite(str(tmp), result, [cv2.IMWRITE_JPEG_QUALITY, 90])
        os.replace(tmp, path)
    return path


def _clean_region(r: dict) -> dict:
    rtype = r.get("type") if r.get("type") in REGION_TYPES else "other"
    pts = [[float(p[0]), float(p[1])] for p in (r.get("points") or []) if len(p) == 2]

    def num(v):
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None

    return {
        "id": str(r.get("id") or storage.new_id("r"))[:40], "type": rtype,
        "label": str(r.get("label") or REGION_TYPES[rtype]["label"])[:80], "points": pts,
        "confidence": r.get("confidence"), "source": r.get("source", "user"),
        "include": r.get("include", True) is not False,
        "sides": num(r.get("sides")) or REGION_TYPES[rtype]["sides"],
        "area_override_sqft": num(r.get("area_override_sqft")),
        "length_override_ft": num(r.get("length_override_ft")),
    }


def _attach_scale(doc: dict) -> dict:
    """Add derived scale info (read-only) to each view for the client."""
    for v in doc.get("views", []):
        v["scale_info"] = measure_view(v)["scale"] if v.get("regions") is not None else None
    return doc


def _add_view(doc: dict, img, name: str, q: dict) -> dict:
    vid = storage.new_id("v")
    path = _image_path(doc["id"], vid)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    det = detection.detect(img)
    view = {"id": vid, "name": name, "width": img.shape[1], "height": img.shape[0],
            "quality": q, "detector": det["detector"], "detector_note": det["note"],
            "regions": det["regions"], "scale": None}
    doc["views"].append(view)
    return view


# ---------------------------------------------------------------- routes
@app.get("/api/health")
def health():
    return {"ok": True, "detector": detection.detector_name()}


@app.get("/api/catalog")
def get_catalog():
    return catalog()


@app.get("/api/projects")
def list_projects(ids: str | None = None):
    id_list = [i for i in (ids or "").split(",") if i][:200]
    return storage.list_projects(id_list or None)


@app.post("/api/projects")
def create_project(body: dict = Body(default={})):
    return storage.create(str(body.get("name") or "My house")[:80])


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    return _attach_scale(_project(pid))


@app.put("/api/projects/{pid}")
def save_project(pid: str, body: dict = Body(...)):
    """Save user edits. Image metadata is server-owned; views can be renamed,
    edited or removed but not added (that goes through /media)."""
    with storage.project_lock(pid):
        current = _project(pid)
        if body.get("version") is not None and int(body["version"]) != int(current.get("version", 1)):
            return JSONResponse(status_code=409, content={"detail": "Project was changed elsewhere. Reload to continue.",
                                                          "version": current.get("version")})
        by_id = {v["id"]: v for v in current.get("views", [])}
        views = []
        for v in body.get("views") or []:
            base = by_id.get(v.get("id"))
            if not base:
                continue
            base = dict(base)
            base["name"] = str(v.get("name") or base.get("name"))[:80]
            base["regions"] = [_clean_region(r) for r in (v.get("regions") or [])][:300]
            sc = v.get("scale")
            base["scale"] = ({"p1": sc["p1"], "p2": sc["p2"], "length_ft": float(sc["length_ft"])}
                             if sc and sc.get("p1") and sc.get("p2") and sc.get("length_ft") else None)
            base.pop("scale_info", None)
            views.append(base)
        removed = set(by_id) - {v["id"] for v in views}
        designs = []
        for d in (body.get("designs") or [])[:20]:
            assignments = {}
            for rid, a in (d.get("assignments") or {}).items():
                if isinstance(a, dict) and a.get("material_id"):
                    assignments[str(rid)] = {"material_id": str(a["material_id"]), "color": str(a.get("color") or "")[:9] or None}
            designs.append({"id": str(d.get("id") or storage.new_id("d")), "name": str(d.get("name") or "Design")[:60],
                            "assignments": assignments})
        doc = dict(current)
        doc.update({
            "name": str(body.get("name") or current["name"])[:80], "views": views,
            "designs": designs or current["designs"],
            "rates": {k: float(v) for k, v in (body.get("rates") or {}).items() if isinstance(v, (int, float))},
            "settings": {"contingency_pct": float((body.get("settings") or {}).get("contingency_pct", 5)),
                         "tax_pct": float((body.get("settings") or {}).get("tax_pct", 18))},
        })
        doc = storage.save(doc)
    for vid in removed:
        try:
            _image_path(pid, vid).unlink(missing_ok=True)
        except OSError:
            pass
    return _attach_scale(doc)


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    if not storage.delete(pid):
        raise HTTPException(404, "Project not found")
    return {"deleted": pid}


@app.post("/api/projects/{pid}/media")
def upload_media(pid: str, files: list[UploadFile] = File(...)):
    _project(pid)
    accepted, rejected = [], []
    candidates = []  # (name, image)
    for f in files[:12]:
        name = f.filename or "upload"
        ext = os.path.splitext(name)[1].lower()
        data = f.file.read(MAX_VIDEO_BYTES + 1)
        if ext in quality.VIDEO_EXT or (f.content_type or "").startswith("video/"):
            if len(data) > MAX_VIDEO_BYTES:
                rejected.append({"file": name, "reason": "Video is larger than 300 MB. Trim it to the house walk-around."})
                continue
            frames = quality.extract_video_frames(data, ext or ".mp4")
            if not frames:
                rejected.append({"file": name, "reason": "Could not read frames from this video. Try MP4, or upload photos instead."})
            for i, fr in enumerate(frames, 1):
                candidates.append((f"{os.path.splitext(name)[0]} - frame {i}", fr))
            continue
        if len(data) > MAX_IMAGE_BYTES:
            rejected.append({"file": name, "reason": "Image is larger than 40 MB."})
            continue
        img = quality.decode_image(data)
        if img is None:
            rejected.append({"file": name, "reason": "This file is not a readable image (use JPG, PNG or WEBP)."})
            continue
        candidates.append((os.path.splitext(name)[0], img))

    with storage.project_lock(pid):
        doc = _project(pid)
        for name, img in candidates:
            q = quality.assess(img)  # assess at original resolution
            if not q["usable"]:
                rejected.append({"file": name, "reason": " ".join(c["message"] for c in q["checks"] if c["status"] == "fail"),
                                 "quality": q})
                continue
            view = _add_view(doc, quality.normalise(img), name[:60] or f"View {len(doc['views']) + 1}", q)
            accepted.append({"view_id": view["id"], "name": view["name"], "quality": q,
                             "regions": len(view["regions"]), "detector": view["detector"]})
        doc = storage.save(doc) if accepted else doc
    return {"accepted": accepted, "rejected": rejected, "project": _attach_scale(doc)}


@app.post("/api/projects/{pid}/views/{vid}/detect")
def redetect(pid: str, vid: str):
    img = _load_image(pid, vid)
    det = detection.detect(img)
    with storage.project_lock(pid):
        doc = _project(pid)
        view = _view(doc, vid)
        old_ids = {r["id"] for r in view.get("regions", [])}
        view.update({"regions": det["regions"], "detector": det["detector"], "detector_note": det["note"]})
        for d in doc.get("designs", []):
            d["assignments"] = {k: v for k, v in d.get("assignments", {}).items() if k not in old_ids}
        doc = storage.save(doc)
    return _attach_scale(doc)


@app.get("/api/projects/{pid}/views/{vid}/image")
def view_image(pid: str, vid: str):
    _view(_project(pid), vid)
    path = _image_path(pid, vid)
    if not path.exists():
        raise HTTPException(404, "Image missing")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/projects/{pid}/views/{vid}/render")
def view_render(pid: str, vid: str, design: str | None = Query(None)):
    doc = _project(pid)
    path = _render_path(pid, _view(doc, vid), _design(doc, design))
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/projects/{pid}/estimate")
def project_estimate(pid: str, design: str | None = Query(None)):
    doc = _project(pid)
    return estimate(doc, _design(doc, design)["id"])


@app.get("/api/projects/{pid}/report.pdf")
def project_report(pid: str, design: str | None = Query(None)):
    doc = _project(pid)
    d = _design(doc, design)
    est = estimate(doc, d["id"])
    images = [(v.get("name") or "View", str(_image_path(pid, v["id"])), str(_render_path(pid, v, d)))
              for v in doc.get("views", [])]
    pdf = build_report(doc, est, images)
    safe = "".join(ch for ch in f"{doc['name']}-{d['name']}" if ch.isalnum() or ch in " -_").strip() or "estimate"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.pdf"'})


@app.post("/api/sample")
def create_sample():
    """Demo project: synthetic house with known dimensions and a starter design."""
    doc = storage.create("Sample house")
    img = sample.make_image()
    vid = storage.new_id("v")
    path = _image_path(doc["id"], vid)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    regions = []
    for rtype, label, pts in sample.layout():
        regions.append({"id": storage.new_id("r"), "type": rtype, "label": label, "points": pts,
                        "confidence": 1.0, "source": "sample", "include": True,
                        "sides": REGION_TYPES[rtype]["sides"]})
    door = next(r for r in regions if r["label"] == "Main door")
    x = door["points"][1][0] + 8
    doc["views"].append({"id": vid, "name": "Front elevation", "width": img.shape[1], "height": img.shape[0],
                         "quality": quality.assess(img), "detector": "sample",
                         "detector_note": "Sample project: regions are pre-marked. Use 'Re-detect' to try automatic detection.",
                         "regions": regions,
                         "scale": {"p1": [x, door["points"][1][1]], "p2": [x, door["points"][2][1]], "length_ft": 7.0}})
    by_label = {r["label"]: r["id"] for r in regions}
    doc["designs"] = [
        {"id": storage.new_id("d"), "name": "Modern stone & glass", "assignments": {
            by_label["Main wall"]: {"material_id": "paint_emulsion", "color": "#f2ede4"},
            by_label["Parapet wall"]: {"material_id": "acp_panel", "color": "#2e2f33"},
            by_label["Balcony wall"]: {"material_id": "hpl_wood", "color": "#9b6a43"},
            by_label["Pillar left"]: {"material_id": "stone_cladding", "color": "#8f8172"},
            by_label["Pillar right"]: {"material_id": "stone_cladding", "color": "#8f8172"},
            by_label["Balcony railing"]: {"material_id": "glass_railing", "color": "#cfe3e6"},
            by_label["Roof slab edge"]: {"material_id": "paint_emulsion", "color": "#4a4e57"},
            by_label["First-floor slab edge"]: {"material_id": "paint_emulsion", "color": "#4a4e57"},
        }},
        {"id": storage.new_id("d"), "name": "Classic brick", "assignments": {
            by_label["Main wall"]: {"material_id": "texture_finish", "color": "#e8dcc4"},
            by_label["Parapet wall"]: {"material_id": "brick_cladding", "color": "#a4553a"},
            by_label["Balcony wall"]: {"material_id": "brick_cladding", "color": "#a4553a"},
            by_label["Pillar left"]: {"material_id": "elevation_tile", "color": "#9a9590"},
            by_label["Pillar right"]: {"material_id": "elevation_tile", "color": "#9a9590"},
            by_label["Balcony railing"]: {"material_id": "ms_railing", "color": "#2b2b2b"},
        }},
    ]
    return _attach_scale(storage.save(doc))


app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
