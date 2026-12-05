# FacadeIQ

**See your renovated home, and what it costs, before you build.**

FacadeIQ is an AI-assisted exterior renovation planner and cost estimator, a
pre-construction planning assistant for homeowners. Upload a photo of your
house and the system finds the walls, windows, railings and other surfaces.
You then try materials (paint, texture, stone, tiles, panels, glass or metal
railings) **on your own house** and get a quantity and cost estimate with
every formula shown. You can download it as a PDF to discuss with
contractors.

![Design step: original vs redesigned with the material panel](docs/screenshots/design.png)

| Review structure | Material guide | Compare designs | Estimate |
|---|---|---|---|
| ![](docs/screenshots/structure.png) | ![](docs/screenshots/guide.png) | ![](docs/screenshots/compare.png) | ![](docs/screenshots/estimate.png) |

## Quick start

Requires Python 3.10+ (tested on 3.13) and git.

```sh
git clone https://github.com/ratheee/FacadelQ.git
cd FacadelQ
```

**Windows (PowerShell)**

```powershell
powershell -ExecutionPolicy Bypass -File run.ps1
```

(`-ExecutionPolicy Bypass` is needed because Windows blocks local scripts by
default. It applies to this one run only.)

**macOS / Linux**

```sh
sh run.sh
```

Then open **http://127.0.0.1:8000** and click **Try the sample house** for a
ready-made project with two designs. Or upload your own photo.

The first run creates a virtual environment and installs everything,
**including the AI**: CPU-only PyTorch plus three open models (SegFormer
for scene segmentation, SlimSAM for outlines and click-to-select, Grounding
DINO to find windows, doors, pillars and balconies by name). That's about
1.7 GB in total, so allow several minutes. The models download on first
start; later runs start in seconds. Detection then takes about 10–15 s per
photo on a laptop CPU.

To skip the AI part, set `SKIP_AI=1` before the first run
(`$env:SKIP_AI = "1"` in PowerShell, `SKIP_AI=1 sh run.sh` on macOS/Linux).
The app then falls back to a classical computer-vision detector, which is
much weaker on real photos (see
[structure detection](docs/ARCHITECTURE.md#structure-detection)).

**Run the tests**

```sh
.venv\Scripts\python -m pytest tests      # Windows
.venv/bin/python -m pytest tests          # macOS / Linux
```

71 tests cover measurement accuracy against ground truth, perspective
correction on angled photos, element detection, scene-aware measurement and
rendering, quantity formulas, costing, the material guide, suitability
advice, upload quality gating, video frames, save conflicts, rendering and
the PDF.

## How it works (user workflow)

| Step | What the user does | What the system does |
|---|---|---|
| **1. Photos** | Uploads photos or a short walk-around video | Checks resolution, sharpness, exposure and contrast. Rejects unusable images with specific advice (e.g. for a blurry photo: hold the phone steady, tap the house to focus, and retake). Picks the sharpest distinct frames from video. Auto-detects the building structure |
| **2. Structure** | Reviews the coloured regions (low-confidence ones are flagged "check"). Adds anything missed with **✦ Smart select**: one click on a glass door, window or pillar and the AI outlines it. Draws one reference line over something of known size, in feet or metres (e.g. a door, 7 ft / 2.1 m, or floor height, 10 ft / 3 m). For an angled photo, clicks **Straighten** and marks the 4 corners of the wall | Measures each surface's net area (openings subtracted automatically, ground and sky never counted as wall), running length and height, corrected for perspective when the wall is marked |
| **3. Design** | Starts from a preset (Modern, Classic, Low maintenance, Budget) or from scratch, then picks a material and colour for each surface, using the **Material guide** to compare cost, durability and maintenance. Creates and duplicates designs and compares them side by side | Fills in suitable materials and explains why, and flags poor fits (e.g. heavy stone on a parapet). Renders the redesign on the actual photo, at real-world scale, in perspective and with the photo's own lighting. Plants, furniture, people and sky in front of the house stay untouched. With several photos, a finish chosen for "Main wall" applies to the main wall in every photo. Before/after slider |
| **4. Estimate** | Reviews quantities and costs, edits any rate, contingency or GST | Calculates quantities (wastage, coverage, rounding to cans, boxes and sheets) and material + labour cost per category with a ± accuracy range. Produces a PDF report |

## Requirement coverage

| Requirement | Where |
|---|---|
| 5.1 Media upload: extract usable views, reject poor input, guide user | [`quality.py`](backend/app/quality.py): images + video, 4 checks with pass/warn/fail and tips. Video: sharpest distinct frames, with only the first counted in the estimate by default, so the same wall isn't priced several times |
| 5.2 Structure identification: walls, windows, balconies, pillars, parapets, gates, roof edges; review and correct | [`detection.py`](backend/app/detection.py) + [`grounding.py`](backend/app/grounding.py): building silhouette from SegFormer + Segment Anything, a per-pixel scene map (wall / objects in front / ground and sky / glass), **Grounding DINO + SAM** finding windows, glass doors, doors, pillars, balconies, railings and gates by name, plus rules for slab edges, parapets and balconies. Low-confidence finds are flagged "check". [`smartselect.py`](backend/app/smartselect.py) + [`editor.js`](frontend/js/editor.js): **one-click AI outlining** (Segment Anything), plus drag corners, add/remove points, draw polygon/rectangle, change type |
| 5.3 Material catalog: per-section materials, multiple combinations, switching | [`materials.py`](backend/app/materials.py): 11 materials, unlimited designs per project, duplicate, compare gallery |
| Problem B: which material suits the building and where; maintenance; durability | **Material guide** comparing every material's installed cost per sq ft (at the project's rates), durability and maintenance, cheapest-suitable first. **Suitability advice** per surface (e.g. heavy stone on a parapet, tiles at height, laminated glass upstairs). **4 presets** with reasoning |
| 5.4 Visualisation: preserve structure, realistic materials, compare | [`render.py`](backend/app/render.py), [`textures.py`](backend/app/textures.py): re-lit with the photo's illumination, drawn in the wall's perspective, before/after slider |
| 5.5 Surface area: walls, balconies, pillars, railings, cladding; reference sizes, **perspective estimation**, user measurements | [`geometry.py`](backend/app/geometry.py): reference line / standard door / window scale, perspective correction from 4 wall corners (within 1% on a 35° angled test photo, vs up to 56% error uncorrected), overlap-aware net areas, faces, overrides |
| 5.6 Quantities: material, wastage, coverage | [`estimate.py`](backend/app/estimate.py): paint litres and cans, tiles and boxes, sheets, adhesive bags, glass sq ft, spigots, running ft |
| 5.7 Cost: material, labour, per category, grand total; editable rates | Estimate step: live rate editing, contingency, GST, ± range; areas shown in sq ft or m² |
| 5.8 Report: images, materials, quantities, costs | [`report.py`](backend/app/report.py): PDF with formulas, rates used, all designs considered, suitability advice, assumptions |
| NFR: non-technical users, standard connections, reasonable time, re-edit and save, multiple users | Guided 4-step UI with autosave, works on phones (touch editing). Photos shrunk in the browser before upload (5 MB → 0.6 MB). Detection ~1.5 s, render ~0.3 s. SQLite + per-project locks + version conflict detection |
| 7–8 Assumptions and constraints | Stated with how the method depends on them: [docs/ESTIMATION.md](docs/ESTIMATION.md#assumptions-and-constraints) |

## Known limitations

The full list, with measured numbers, is in
[docs/ESTIMATION.md](docs/ESTIMATION.md#8-limitations). The most important:

* **Detection is a starting point.** On the real photos tested, the AI
  outlined the house and found most windows, glass doors, doors and porch
  pillars by name. But it can miss small or partly hidden elements, and an
  older darkness-based rule adds a few false "windows" (dark ceilings,
  chimneys). Those carry a low confidence and are flagged "check". Missed
  items take one Smart-select click each.
* **Accuracy depends on calibration.** Measurements assume one reference
  length and, for angled photos, the 4 marked wall corners. Expect about
  ±10% when calibrated, ±20–25% when estimated from a standard door or window.
* **Not a quotation.** Rates are indicative defaults. Scaffolding, surface
  repair, hidden surfaces and structural work are excluded.

## Tech stack

Python · FastAPI · OpenCV · NumPy · PyTorch + Hugging Face Transformers
(SegFormer scene segmentation, Grounding DINO, SlimSAM / Segment Anything) · ReportLab (PDF)
· SQLite · plain HTML/CSS/JavaScript (no build step) · pytest.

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
