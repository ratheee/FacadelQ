# System architecture

## Overview

```mermaid
flowchart LR
    subgraph Browser["Browser (vanilla JS SPA, no build step)"]
        UI["Stepper UI<br/>Photos · Structure · Design · Estimate"]
        ED["Canvas region editor<br/>select / polygon / rectangle / scale line"]
        CMP["Before/after slider<br/>design gallery"]
    end

    subgraph API["FastAPI service (backend/app)"]
        R["REST routes<br/>main.py"]
        Q["Media intake &amp; quality<br/>quality.py"]
        D["Structure detection<br/>detection.py"]
        G["Geometry &amp; measurement<br/>geometry.py"]
        RE["Renderer<br/>render.py + textures.py"]
        E["Quantities &amp; cost<br/>estimate.py + materials.py"]
        P["PDF report<br/>report.py"]
    end

    subgraph Store["Storage"]
        DB[("SQLite (WAL)<br/>project JSON + version")]
        FS[("Files<br/>views/*.jpg, renders/*.jpg")]
    end

    SEG["SegFormer ADE20K<br/>(optional, torch)"]

    UI -- JSON --> R
    ED -- regions --> R
    CMP -- "GET render.jpg" --> R
    R --> Q --> D
    D -. if installed .-> SEG
    R --> G
    R --> RE
    R --> E
    R --> P
    RE --> G
    E --> G
    P --> E
    P --> RE
    R <--> DB
    R <--> FS
```

There is one Python service. It serves the API and the static frontend.
Everything image-related runs server-side with NumPy and OpenCV, so the
browser stays light: it only draws polygons and shows JPEGs. That keeps the
app usable on ordinary laptops and phones and on standard connections. The
largest transfer is the 1600 px working copy of each photo.

## User workflow

```mermaid
flowchart TD
    A["1. Upload photos or a walk-around video"] --> B{"Quality checks<br/>resolution · sharpness · exposure · contrast"}
    B -- fail --> A2["Rejected with plain-language tips<br/>(e.g. 'too blurry - hold steady, tap to focus')"] --> A
    B -- pass --> C["Auto-detect structure<br/>walls, windows, doors, railings, slab edges"]
    C --> D["2. Review structure<br/>fix outlines, add pillars/balcony,<br/>set faces, draw scale reference"]
    D --> E["3. Design<br/>pick material + colour per surface,<br/>see redesign on own photo, compare designs"]
    E --> F["4. Estimate<br/>areas → quantities → costs,<br/>edit rates, contingency, GST"]
    F --> G["Download PDF report<br/>for contractor discussion"]
    F -. tweak .-> E
    E -. fix outline .-> D
```

Every edit autosaves (debounced by 500 ms). A user can close the tab and
reopen the project later from the home screen. Each browser remembers its own
project IDs in localStorage.

## Modules

| Module | Responsibility |
|---|---|
| `main.py` | REST API, request validation and sanitisation, render cache, sample project |
| `quality.py` | Decode (with EXIF rotation), downscale to 1600 px, quality scoring and guidance, video frame selection |
| `detection.py` | Structure detection: SegFormer when available, classical CV otherwise. Both output the same polygon format |
| `geometry.py` | Polygon → mask, overlap resolution by priority, scale resolution, area/length/height measurement, perspective homography |
| `textures.py` | Procedural materials at real-world scale (paint, texture, stone, brick, tiles, wood HPL, ACP, glass and metal railings) |
| `render.py` | Composites materials into regions, re-lit with the photo's own illumination |
| `materials.py` | Catalog: region types, materials (texture, quantity model, parameters, rate keys, durability, maintenance), default rates |
| `estimate.py` | Grouping, quantity models, costing, contingency/tax, uncertainty range, warnings |
| `report.py` | PDF: before/after images, materials, measurements, formulas, cost summary, rates, assumptions |
| `storage.py` | SQLite persistence, per-project locks, optimistic versioning |
| `sample.py` | Synthetic house with known dimensions (demo plus ground truth for tests) |

## Structure detection

Detection is pluggable. Both back-ends return
`[{id, type, label, points, confidence, source}]`.

Detection is a **hybrid**: AI for the building outline, classical image
analysis for openings. Detection runs on a 640 px working copy, and results
are scaled back to full resolution.

1. **Building mask.**
   * *AI (default when `torch` and `transformers` are installed):* SegFormer-B2
     trained on ADE20K labels every pixel with one of 150 scene classes.
     `building / house / wall` (plus any windowpane, door, railing or column
     pixels) form the building. Sky, trees, grass, road, sidewalk, people,
     vehicles and poles fall outside it precisely. The outline has its holes
     filled, so a tree in front of a wall still counts as wall behind it.
     Openings, however, are only searched where the model actually sees
     building, so dark leaves are never mistaken for windows. The model
     preloads in the background at server start (about 20 s on CPU, then
     about 1.5 s per photo).
   * *Classical fallback (no ML dependencies):* sky = pixels that are
     blue-cast (or near-pure white), smooth, not on a colour edge, and
     connected to the top of the frame. The blue-cast test keeps off-white
     plaster, which is as bright as the sky, from being taken as sky.
     Vegetation is removed by hue, and a full-width ground band at the bottom
     is trimmed.
2. **Openings:** pixels darker than their local surroundings
   (`gray < 0.72 × local mean`, robust to sunlight gradients), merged at two
   scales so panes divided by mullions or grills join into one window.
   Rectangular blobs of plausible size and aspect ratio are kept. Tall ones
   touching the ground become doors. Windows or doors the model segments
   itself are merged in, with priority in non-max suppression.
3. **Slab edges / sunshades:** pairs of long, nearly horizontal Hough lines a
   short distance apart.
4. **Railings, columns, fences** come from the model when it finds them.

**Why hybrid?** On real street photos a general ADE20K model labels an entire
facade as one "building" region. Even at 1024 px input it predicted no
windows or doors on any of the test photos below. It is, however, far better
than hand-written rules at telling the house apart from sky, trees and
ground. Each technique is used where it is strong.

**Results on real photos** (openly licensed Wikimedia Commons photos, not
bundled in the repo):

| Photo | Classical CV only | Hybrid (AI outline + CV openings) |
|---|---|---|
| Goa street, colourful two-storey facades, harsh sun | Outline OK; 4 windows + 2 doors on the near house | Outline follows the rooflines; same 4 windows + 2 doors. Windows on the far houses missed |
| Oregon bungalow, black-and-white archival photo with film border | **Fails**: "wall" = whole frame | Accurate house outline. Boarded-up windows not detected (not darker than the wall) |
| Buffalo brick house, large trees and shrubs | **Fails**: outline spills into trees and sky | Clean house outline that excludes the trees. Small divided-light windows missed |

Both are first drafts that the user reviews in the editor. That review step is
what makes the measurements trustworthy.

## Rendering

For each assigned region, lowest priority first:

1. Generate the texture at the view's scale (ppf), so a 2 × 1 ft tile appears
   at the right size on the house.
2. If the region has 4 corners, warp the texture with a homography so joints
   and courses follow the facade's perspective. Otherwise tile it over the
   region's bounding box.
3. **Re-light:** compute a smoothed illumination map of the original surface,
   using mask-aware normalised convolution so dark windows don't bleed in.
   Divide it by the surface's 75th-percentile brightness and multiply the
   texture by the result. Sunlit areas show the chosen colour; shadows under
   slabs, eave shadows and sunlight gradients are preserved. Illumination is
   taken from the max colour channel rather than luma: luma mistakes old paint
   colour for shadow (blue paint has about half the luma of yellow in the same
   light), which would make the old colour boundaries show through the new
   finish.
4. Alpha-blend inside the region's mask, with edges feathered by about 1 px.
   Railings are see-through: they are not cut out of the surface behind them,
   so a new wall finish shows through a new glass railing.

Pixels outside assigned regions are never touched, which preserves the
original structure. A test checks that the sky is unchanged. Renders are
cached on disk, keyed by a hash of the regions, scale and assignments, so
switching between designs is instant after the first render. A 1400 × 1000
render takes about 0.3 s on a laptop CPU.

## Data model

A project is a single JSON document, stored as one row in SQLite:

```json
{
  "id": "p_…", "name": "My house", "version": 7,
  "views": [{
    "id": "v_…", "name": "Front", "width": 1600, "height": 1200,
    "quality": {"score": 88, "checks": [...]},
    "detector": "segformer",
    "scale": {"p1": [812, 640], "p2": [812, 850], "length_ft": 7},
    "regions": [{"id": "r_…", "type": "wall", "label": "Main wall",
                 "points": [[x, y], ...], "sides": 1, "include": true,
                 "area_override_sqft": null, "length_override_ft": null}]
  }],
  "designs": [{"id": "d_…", "name": "Modern",
               "assignments": {"r_…": {"material_id": "stone_cladding", "color": "#8f8172"}}}],
  "rates": {"emulsion_per_l": 400},
  "settings": {"contingency_pct": 5, "tax_pct": 18}
}
```

Designs only reference region IDs, so one structure can carry any number of
designs, and switching between them is just a lookup. Measurements and
estimates are always *derived* on request and never stored, so they cannot
go stale.

## API

| Method & path | Purpose |
|---|---|
| `GET /api/catalog` | Region types, materials, default rates |
| `POST /api/projects` · `GET /api/projects?ids=` · `GET/PUT/DELETE /api/projects/{id}` | Project CRUD. `PUT` carries `version` (409 on conflict) |
| `POST /api/projects/{id}/media` | Multipart upload (images and/or video). Returns accepted views and rejected files with reasons |
| `POST /api/projects/{id}/views/{vid}/detect` | Re-run detection on a photo |
| `GET /api/projects/{id}/views/{vid}/image` | Working copy of the photo |
| `GET /api/projects/{id}/views/{vid}/render?design=` | Redesigned JPEG (cached) |
| `GET /api/projects/{id}/estimate?design=` | Areas, quantities, costs, warnings |
| `GET /api/projects/{id}/report.pdf?design=` | Downloadable report |
| `POST /api/sample` | Demo project |

## Multiple users and reliability

* **Concurrency:** CPU-heavy endpoints (upload, detect, render, report) are
  synchronous handlers, so FastAPI runs them in its thread pool. Most of the
  work happens inside OpenCV and NumPy calls, which release the GIL, so
  renders for different users largely run in parallel. The event loop stays
  free for light requests. For heavy load, run several worker processes
  (`uvicorn --workers N`). All state lives in SQLite and on disk, so the
  workers share it safely.
* **Consistency:** writes to a project are serialised by a per-project lock
  and versioned. A save carrying a stale version gets a 409, and the client
  reloads instead of silently overwriting another tab's edits. SQLite runs in
  WAL mode, so reads never block writes.
* **Input safety:** the server owns image metadata. Clients can edit regions,
  designs and rates, but cannot add views or point at files. Region types,
  sizes and counts are validated. Upload size is capped (40 MB per image,
  300 MB per video).

## Scaling beyond the prototype

| Concern | Prototype | Production path |
|---|---|---|
| Storage | SQLite + local disk | PostgreSQL (JSONB) + object storage (S3/GCS) + CDN for images |
| Heavy work | In-process thread pool | Job queue (Celery/RQ) with GPU workers for segmentation |
| Identity | Project IDs remembered per browser | Accounts and sharing links (homeowner → contractor) |
| Detection | Generic ADE20K model / CV | Facade-specific segmentation fine-tuned on Indian residential elevations, plus facade rectification for measurement |
| Rates | Static defaults, per-project overrides | Regional rate tables, supplier price feeds |
