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

    SEG["SegFormer ADE20K + Grounding DINO + SlimSAM<br/>(optional, torch)"]
    SS["Smart select<br/>smartselect.py"]
    ED -- "click" --> R
    R --> SS
    SS -.-> SEG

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
app usable on ordinary laptops and phones and on standard connections. Before
uploading, the browser shrinks large photos to 2000 px JPEGs (a 5 MB phone
photo goes up as about 0.6 MB). After that, the largest transfer is the
1600 px working copy of each photo. The layout adapts to phone screens, and
regions can be selected and dragged by touch.

## User workflow

```mermaid
flowchart TD
    A["1. Upload photos or a walk-around video"] --> B{"Quality checks<br/>resolution · sharpness · exposure · contrast"}
    B -- fail --> A2["Rejected with plain-language tips<br/>(e.g. 'too blurry - hold steady, tap to focus')"] --> A
    B -- pass --> C["Auto-detect structure<br/>walls, windows, doors, slab edges,<br/>parapet, railings, balcony, pillars"]
    C --> D["2. Review structure<br/>fix outlines, set faces,<br/>draw scale reference,<br/>straighten an angled photo"]
    D --> E["3. Design<br/>start from a preset or scratch,<br/>material + colour per surface,<br/>see redesign on own photo, compare designs"]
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
| `detection.py` | Structure detection: SegFormer + SAM silhouette + scene map when available, classical CV otherwise. Both output the same polygon format |
| `smartselect.py` | Segment Anything: click-to-outline for the editor, the building silhouette and box refinement for detection; per-photo embedding cache |
| `grounding.py` | Grounding DINO: finds windows, glass doors, doors, pillars, balconies, railings and gates by name |
| `geometry.py` | Polygon → mask, overlap resolution by priority, perspective correction (aspect and focal length from 4 corners, plane homography, per-pixel area weights), scale resolution, area/length/height measurement |
| `textures.py` | Procedural materials at real-world scale (paint, texture, stone, brick, tiles, wood HPL, ACP, glass and metal railings) |
| `render.py` | Composites materials into regions, re-lit with the photo's own illumination |
| `materials.py` | Catalog: region types, materials (texture, quantity model, parameters, rate keys, durability, maintenance), default rates, design presets with reasoning |
| `estimate.py` | Grouping, quantity models, costing, contingency/tax, uncertainty range, warnings, suitability advice, material guide |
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
   * *Silhouette refinement (Segment Anything):* a hole-filled SegFormer
     mask often swallows things in front of the house (a patio, garden walls,
     a barbecue counter). SlimSAM is prompted with one click at the most
     interior point of the SegFormer mask (the facade itself) and returns
     nested outlines: wall surface / whole house / house plus patio. It keeps
     the most confident one that lies on building pixels. That outline
     replaces SegFormer's only if it is at least as **solid** (area ÷ convex
     hull): SegFormer's outline turns ragged exactly when it swallows its
     surroundings, while on clean scenes SAM can be the jaggier of the two.
     On a real backyard photo, this cut the "wall" from the house + patio +
     garden walls down to the house itself.
   * *Scene map:* every pixel is saved with its role: **wall**, **object in
     front** (plants, furniture, people, cars), **ground / sky**, or
     **glass / door**. Rendering paints wall finishes only on wall pixels.
     Measurement drops ground, sky and glass from wall-type surfaces, but
     keeps wall hidden behind objects, since it still needs finishing. Dark
     rectangles the model sees as furniture, plants or fences are not
     proposed as windows.
   * *Classical fallback (no ML dependencies):* sky = pixels that are
     blue-cast (or near-pure white), smooth, not on a colour edge, and
     connected to the top of the frame. The blue-cast test keeps off-white
     plaster, which is as bright as the sky, from being taken as sky.
     Vegetation is removed by hue, and a full-width ground band at the bottom
     is trimmed.
2. **Elements by name (Grounding DINO + SAM).** Grounding DINO is an
   open-vocabulary detector. It is prompted with "window. glass door. door.
   balcony. pillar. railing. gate." and boxes each element it recognises.
   That catches glass doors and windows that SegFormer calls plain
   "building". Rules applied to its boxes:
   * Boxes mostly outside the house outline are dropped (the neighbour's
     windows).
   * "gate" needs a higher score (0.4), because at low scores it fires on
     cabinets and boards.
   * Merged phrases are resolved in a fixed order ("railing gate" → railing,
     "glass door door" → door).
   * Windows and doors stay rectangles and win the duplicate check against
     the classical openings below.
   * Pillars, balconies, railings and gates are tightened into outlines by
     SAM, prompted with the box, but only when SAM's mask matches the box
     (IoU > 0.75); otherwise the box is kept.
   * A final pass removes duplicates the AI and the rules both found, keeping
     the more confident one.

   It runs at 800 px, about 5–7 s per photo on CPU (tiny model, ~660 MB).
3. **Openings (classical):** pixels darker than their local surroundings
   (`gray < 0.72 × local mean`, robust to sunlight gradients), merged at two
   scales so panes divided by mullions or grills join into one window.
   Rectangular blobs of plausible size and aspect ratio are kept. Tall ones
   touching the ground become doors. Windows or doors the model segments
   itself are merged in, with priority in non-max suppression.
4. **Slab edges / sunshades:** pairs of long, nearly horizontal Hough lines a
   short distance apart. The topmost is labelled the roof slab.
5. **Parapet:** the wall band between the top of the building and the roof
   slab edge, if its height is plausible (2–15 % of the photo).
6. **Railings:** from the AI when it finds them. Otherwise, a strip just
   above a slab edge (about 35 % of the floor height) that is dense with
   full-height vertical edges (balusters or bars). Runs separated by a
   door-sized gap are joined, because bars in front of a dark door lose
   contrast.
7. **Balcony:** the wall behind each railing, up to the slab above it. Any
   "window" box that is really the dark recess of that balcony is dropped.
8. **Pillars:** (a) supporting a balcony: a narrow band with strong edges on
   both sides, near the balcony's ends, from the slab down to the ground;
   (b) free-standing (porch/veranda): pairs of long, parallel, near-vertical
   edges a column-width apart. The strip between them must be uniform and
   brighter than the recess on *both* sides. That rejects dark gaps between
   columns and film or frame borders.

Edge thresholds adapt to the wall's own texture (1.5 × its 90th-percentile
gradient), so subtle pillar edges count on smooth plaster while brick or stone
texture doesn't trigger detections. Detection confidence is shown in the
editor. Rule-based elements carry 0.3–0.45, so users know to check them.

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
| Kerala two-storey house with porch columns, overcast, under construction | **Fails**: "wall" = whole frame; 1 pillar | House outline follows the roofline and excludes the tree; 3 porch pillars correctly found; most windows missed (dark, under construction) |
| Modern two-storey house, backyard with patio, furniture and planters (frames of a 4K walk-around video) | **Fails**: "wall" = whole frame | Outline = the house only (SAM), excluding the patio, planters and barbecue counter. Grounding DINO finds all 3 upper windows, the sliding glass doors, the side door and the porch post. Chairs and plants stay unpainted. One false "window" (dark porch ceiling, from the classical rule) is flagged "check" |

**With Grounding DINO** (same photos): Buffalo gets the upper window, front
door, porch window and a porch column. The Oregon bungalow gets all 3
boarded windows, the front door, both vents, the porch railing and posts.
Kerala gets 4 windows and 3 door openings, with its 3 porch pillars still
found by the pillar rule. Remaining false positives come from the classical
darkness rule (a chimney, a dark ceiling). They score below 0.7, are flagged
"check" in the editor, and take one click to delete.

On the synthetic sample house (a flat-roofed concrete facade with known
layout), every element is found automatically with ≥ 0.7 overlap with the
truth: wall, 3 windows, 2 doors, both slab edges, parapet, railing, balcony
and both pillars ([`tests/test_detection.py`](../tests/test_detection.py)).
None of the rule-based detectors fired falsely on the real photos above or on
a blank wall.

Both are first drafts that the user reviews in the editor. That review step is
what makes the measurements trustworthy.

## Smart select (one-click outlining)

Detection will always miss things on real photos. General scene models label
glass doors as "building", and divided windows are small. Fixing that by
drawing polygons is slow, so the Structure step has **✦ Smart select**:

* Click a surface, and SlimSAM (Segment Anything, ~40 MB) returns up to three
  nested outlines, e.g. one pane / the whole glass door / the whole wall. The
  default is the smallest outline SAM is confident in (score ≥ 0.85), and
  **− Smaller / + Larger** (or `[` / `]`) steps between them. Shift+click
  adds more of the surface; Ctrl+click excludes a part.
* The mask becomes a clean quad when it is four-sided (so perspective
  textures work), otherwise a simplified outline. The user picks the type
  and presses **Add**. The tool stays active for the next click.
* Speed: the photo's embedding is computed once (about 3 s on CPU, cached per
  photo), then each click takes about 0.3 s end to end.
* Safety: adding a window or door that covers more than 8 % of the photo asks
  for confirmation, because openings are cut out of the wall.

## Rendering

For each assigned region, lowest priority first:

1. Generate the texture at the view's scale (ppf), so a 2 × 1 ft tile appears
   at the right size on the house.
2. **Perspective.** If the user has marked the facade plane (Straighten),
   generate the texture in the straightened plane and project it back through
   the plane's homography, so every surface's tiles, brick courses and panel
   joints converge like the real wall. Otherwise, a 4-corner region gets its
   own homography, and any other shape is tiled over its bounding box.
3. **Re-light:** compute a smoothed illumination map of the original surface,
   using mask-aware normalised convolution so dark windows don't bleed in.
   Divide it by the surface's 75th-percentile brightness and multiply the
   texture by the result. Sunlit areas show the chosen colour; shadows under
   slabs, eave shadows and sunlight gradients are preserved. Illumination is
   taken from the max colour channel rather than luma: luma mistakes old paint
   colour for shadow (blue paint has about half the luma of yellow in the same
   light), which would make the old colour boundaries show through the new
   finish.
4. **Leave objects in front alone.** For wall-type surfaces, the paint is
   multiplied by the scene map's wall pixels (edges softened by about 1 px),
   so plants, furniture, people, sky and ground inside a wall outline keep
   their original pixels. This can be switched off per photo ("Keep plants &
   furniture unpainted").
5. Alpha-blend inside the region's mask, with edges feathered by about 1 px.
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
    "plane": {"points": [[120, 210], [1480, 330], [1470, 1010], [130, 1150]]},
    "regions": [{"id": "r_…", "type": "wall", "label": "Main wall",
                 "points": [[x, y], ...], "sides": 1, "include": true,
                 "area_override_sqft": null, "length_override_ft": null}]
  }],
  "designs": [{"id": "d_…", "name": "Modern contemporary", "preset": "modern",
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
| `POST /api/projects/{id}/views/{vid}/smart-select` | `{points, negative}` → up to 3 nested outlines from Segment Anything (503 if the AI isn't installed) |
| `GET /api/projects/{id}/views/{vid}/image` | Working copy of the photo |
| `GET /api/projects/{id}/views/{vid}/render?design=` | Redesigned JPEG (cached) |
| `GET /api/projects/{id}/estimate?design=` | Areas, quantities, costs, warnings, suitability advice |
| `GET /api/projects/{id}/material-guide` | Every material's installed cost per unit at the project's rates, with durability, maintenance and suitable surfaces |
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
| Detection | Generic ADE20K model + rules | Facade-specific segmentation fine-tuned on Indian residential elevations, labelling every element |
| Perspective | User marks 4 wall corners | Automatic vanishing-point detection; one plane per wall for L-shaped houses |
| Rates | Static defaults, per-project overrides | Regional rate tables, supplier price feeds |
