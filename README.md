# FacadelQ: AI exterior renovation planner and cost estimator

A pre-construction planning assistant for homeowners. Upload a photo of your
house and the system finds the walls, windows, railings and other surfaces.
You then try materials (paint, texture, stone, tiles, panels, glass or metal
railings) **on your own house** and get a quantity and cost estimate with
every formula shown. You can download it as a PDF to discuss with
contractors.

![Design step: original vs redesigned with the material panel](docs/screenshots/design.png)

| Review structure | Compare designs | Estimate |
|---|---|---|
| ![](docs/screenshots/structure.png) | ![](docs/screenshots/compare.png) | ![](docs/screenshots/estimate.png) |

## Quick start

Requires Python 3.10+ (tested on 3.13).

```powershell
# Windows
./run.ps1
```
```sh
# macOS / Linux
./run.sh
```

Then open **http://127.0.0.1:8000** and click **Try the sample house** for a
ready-made project with two designs. Or upload your own photo.

**AI detection (recommended):**
`.venv\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cpu`
and then `.venv\Scripts\pip install -r requirements-ai.txt`. On first start
this downloads a SegFormer model (about 110 MB) used to find the house outline
in the photo. Without it, the app falls back to a classical computer-vision
detector, which is much weaker on real photos (see
[structure detection](docs/ARCHITECTURE.md#structure-detection)).

Run the tests: `.venv\Scripts\python -m pytest tests` (28 tests: measurement
accuracy against ground truth, quantity formulas, costing, upload quality
gating, video frames, save conflicts, render, PDF).

## How it works (user workflow)

| Step | What the user does | What the system does |
|---|---|---|
| **1. Photos** | Uploads photos or a short walk-around video | Checks resolution, sharpness, exposure and contrast. Rejects unusable images with specific advice ("too blurry: hold steady and tap to focus"). Picks the sharpest distinct frames from video. Auto-detects the building structure |
| **2. Structure** | Reviews the coloured regions, fixes outlines, adds pillars or a balcony, draws one reference line (e.g. over a 7 ft door) | Measures each surface's net area (openings subtracted automatically), running length and height |
| **3. Design** | Picks a material and colour for each surface. Creates and duplicates designs and compares them side by side | Renders the redesign on the actual photo, at real-world scale and with the photo's own lighting. Before/after slider |
| **4. Estimate** | Reviews quantities and costs, edits any rate, contingency or GST | Calculates quantities (wastage, coverage, rounding to cans, boxes and sheets) and material + labour cost per category with a ± accuracy range. Produces a PDF report |

## Requirement coverage

| Requirement | Where |
|---|---|
| 5.1 Media upload: extract usable views, reject poor input, guide user | [`quality.py`](backend/app/quality.py): images + video, 4 checks with pass/warn/fail and tips |
| 5.2 Structure identification: walls, windows, balconies, pillars, parapets, gates, roof edges; review and correct | [`detection.py`](backend/app/detection.py) (AI outline + CV openings) + [`editor.js`](frontend/js/editor.js) (drag corners, add/remove points, draw polygon/rectangle, change type) |
| 5.3 Material catalog: per-section materials, multiple combinations, switching | [`materials.py`](backend/app/materials.py): 11 materials with durability and maintenance notes. Unlimited designs per project; duplicate, compare gallery |
| 5.4 Visualisation: preserve structure, realistic materials, compare | [`render.py`](backend/app/render.py), [`textures.py`](backend/app/textures.py): re-lit with the photo's illumination, perspective-warped on 4-corner regions, before/after slider |
| 5.5 Surface area: walls, balconies, pillars, railings, cladding | [`geometry.py`](backend/app/geometry.py): reference line / standard door / window scale, overlap-aware net areas, faces, overrides |
| 5.6 Quantities: material, wastage, coverage | [`estimate.py`](backend/app/estimate.py): paint litres and cans, tiles and boxes, sheets, adhesive bags, glass sq ft, spigots, running ft |
| 5.7 Cost: material, labour, per category, grand total; editable rates | Estimate step: live rate editing, contingency, GST, ± range |
| 5.8 Report: images, materials, quantities, costs | [`report.py`](backend/app/report.py): PDF with formulas, rates used, assumptions |
| NFR: non-technical users, standard connections, re-edit and save, multiple users | Guided 4-step UI with autosave; 1600 px working images; SQLite + per-project locks + version conflict detection |

## Documentation

* [docs/ESTIMATION.md](docs/ESTIMATION.md): **how the estimation works** (scale,
  measurement, quantity formulas, costing, worked example, validation results)
  **and its limitations**
* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): system architecture, user
  workflow diagram, detection and rendering pipelines, data model, API,
  concurrency, scaling path

## Repository layout

```
backend/app/     FastAPI service: quality, detection, geometry, rendering, estimate, report, storage
frontend/        Single-page app (HTML/CSS/ES modules, no build step)
tests/           pytest suite
docs/            Architecture and estimation docs
run.ps1, run.sh  One-command setup and start
data/            Created at runtime: projects.db and project images (git-ignored)
```

## Notes

* Default rates are indicative mid-range Indian market rates (INR, late 2025)
  and are meant to be replaced with local quotes in the Estimate step.
* Estimates are advisory, not quotations. See
  [limitations](docs/ESTIMATION.md#8-limitations) for what is excluded
  (scaffolding, surface repair, hidden surfaces, and so on).
