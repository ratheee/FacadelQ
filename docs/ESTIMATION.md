# How the estimate works

This document explains, step by step, how the system turns a photo into
surface areas, material quantities and a cost. Every number in the app and in
the PDF report can be traced back through these steps. The report prints the
formula next to each quantity.

```
photo ─► regions (polygons) ─► [perspective correction] ─► scale (px per ft)
      ─► net areas & lengths ─► group by material + colour ─► quantities
         (with wastage, rounded to purchasable units) ─► × rates
      ─► material + labour ─► contingency ─► tax ─► grand total (± range)
```

## Assumptions and constraints

These follow sections 7 and 8 of the brief, and the method relies on them.

| Assumption | How the system depends on it |
|---|---|
| Residential, low-rise building (independent house, bungalow, small apartment) | Standard reference sizes (7 ft door, 4 ft window, 10 ft floor height) and the parapet/railing/balcony detectors are tuned for 1–3 storey homes. Labour rates assume work from normal scaffolding |
| Exterior renovation only | Only facade surfaces are modelled; interiors are out of scope |
| No structural engineering | Heavy finishes (stone on parapets or projections) raise a *check with your contractor* advisory instead of a load calculation |
| Advisory, not binding | Every estimate shows a ± range, and every PDF page is marked "Advisory estimate, not a quotation" |

| Constraint | How it is met |
|---|---|
| No architectural drawings needed | Areas come from the photo plus one reference length (or a standard door or window size) |
| No special measuring equipment | A phone photo is enough; optional tape measurements can override any area or length |
| Primarily visual input | Photos or a short video. Everything else (scale, perspective corners, corrections) is clicked on the photo |

## 1. Regions

Each building surface is a polygon in image pixels. Polygons come from
automatic detection (see [ARCHITECTURE.md](ARCHITECTURE.md#structure-detection)),
and the user can correct or redraw them. Every region has a **type**:

| Type | Priority | Notes |
|---|---|---|
| Main wall | 0 | Usually one polygon for the whole facade |
| Parapet, roof edge / fascia, other | 1 | |
| Balcony | 2 | |
| Pillar / column, gate | 3 | Pillar defaults to 3 finished faces; gate to 2 |
| Window, door | 5 | Openings. Not costed unless a material is assigned |
| Railing | 6 | Stands in front of everything, including balcony doors |

**Overlaps are resolved by priority.** Each polygon is rasterised to a mask,
and any higher-priority region on top is cut out of it. So you can draw the
main wall as one big outline and then draw windows, doors, pillars and the
balcony on top: the wall's *net* area excludes all of them automatically. When
two regions have the same priority, the one drawn later wins.

## 2. Scale: pixels per foot

A photo has no inherent size, so a reference length is needed. The scale
comes from the first available source in this order:

| Source | How | Assumed accuracy |
|---|---|---|
| **User reference line** | User draws a line over something of known length (door height 7 ft / 2.1 m, window 4 ft / 1.2 m, floor-to-floor 10 ft / 3 m) and picks a preset or types the length in feet or metres | ±10 % |
| Standard door | Tallest detected door is assumed to be **7 ft** | ±20 % |
| Standard window | Median detected window height is assumed to be **4 ft** | ±25 % |
| Fallback | Photo width is assumed to span **40 ft** | ±50 % |

`ppf = line length in pixels ÷ real length in feet`

Everything is computed in feet (Indian quotes are in sq ft and running ft),
and metres are converted on entry (1 m = 3.281 ft). The Estimate step can
show areas and lengths in m² / m instead, and the PDF lists both sq ft and
m². Purchasable quantities (litres, bags, sheets, tiles) don't depend on
the unit.

The accuracy figure is shown in the app ("Likely range") and in the report. It
is the main honesty mechanism of the estimate. Because the same `ppf` applies
to both dimensions, a 10 % error in scale is roughly a 20 % error in area. The
quoted bands are deliberately framed as the range on the final cost for a
typical facade.

When perspective correction is on (next section), the reference line, door and
window heights are all measured in the straightened plane, so `ppf` is valid
across the whole wall rather than only near the reference object.

## 2a. Perspective correction

A single scale is only correct if the wall faces the camera. In a photo taken
at an angle, the far end of the wall looks smaller and is under-measured, and
the near end is over-measured. Clicking **Straighten** and marking the four
corners of anything rectangular and flat on the facade (the wall itself, or a
large window) removes this:

1. **True shape of the marked rectangle.** Its width-to-height ratio is
   unknown, since the corners only show it in perspective. Assuming square
   pixels and the optical centre at the middle of the photo (true for
   uncropped phone photos), the camera's focal length and the rectangle's real
   aspect ratio can be solved from the four corners alone (Zhang & He,
   *Whiteboard scanning and image enhancement*, 2007). On near-frontal photos,
   where the focal length cannot be determined, it falls back to the ratio of
   the mean side lengths.
2. **Straightened plane.** A homography `H` maps the marked quad onto an
   upright rectangle with that aspect ratio, giving a "straight-on" view of
   the wall.
3. **Per-pixel area.** Each photo pixel covers `|det H| ÷ w³` pixels of the
   straightened plane, where `w` is the homography's projective denominator
   at that pixel (the Jacobian of `H`). Areas are the sums of these weights
   over each region's net mask, so overlap handling is unchanged. Running
   lengths are taken from the region outlines in the straightened plane.

All surfaces in the photo are assumed to lie roughly in the marked plane.
Projections such as balcony slabs are a few feet off it, which adds a small
error.

## 3. Measuring each surface

For each region's **net** mask (after overlaps are cut out):

* **Area (sq ft)** = `net pixels ÷ ppf²` (with perspective correction,
  `Σ per-pixel plane area ÷ ppf²`)
  * *Boundary correction:* rasterising a polygon also fills its boundary
    pixels, which inflates thin shapes (a 1.25 ft pillar is ~38 px wide and
    gains ~1 px per side). Pixel counts are therefore scaled by
    `exact polygon area ÷ rasterised pixels`.
* **Faces:** area × number of finished faces. A pillar against a wall shows
  1 face but has 3 to clad. A free-standing one has 4. A gate is painted on
  both sides. The user can edit this.
* **Running length (ft)** = (number of pixel columns the region covers − 1)
  ÷ ppf (horizontal run). Used for railings, gates and fascias. The −1 removes
  the extra boundary column, which matters when lengths are rounded up: a 12 ft
  railing measured as 12.03 ft would otherwise get an extra spigot. With
  perspective correction, the length is the region's width in the
  straightened plane.
* **Height (ft)** = (median column height − 1) ÷ ppf, or area ÷ length with
  perspective correction. Used for railing glass height.
* **Overrides:** if the user knows a real area or length (from a drawing or a
  tape), they can type it in and it replaces the photo measurement. This is
  marked with `*` in the report.
* **Ground, sky and glass are never billed as wall.** When the AI scene map
  is available, pixels of wall-type surfaces (wall, parapet, roof edge,
  balcony, pillar, other) that the model sees as ground, sky or glass/door
  are dropped, e.g. a patio that a coarse outline swallowed. Wall hidden
  behind a tree, a chair or a person **is** counted, because it still needs
  finishing. This can be switched off per photo.
* **Include / exclude:** a region can be kept in the design but left out of
  the estimate.
* **Several photos of one house.** Each photo has a *Count in estimate*
  switch. Frames extracted from one walk-around video usually show the same
  walls, so only the first frame is counted by default and the others are
  previews. Tick another frame if the video goes round to a different side.
  In the Design step, a finish chosen for a surface is applied to the
  matching surface (same type and name, e.g. "Main wall") in every photo, so
  all views stay consistent.

## 4. Quantities

Regions that share the **same material and colour** are grouped first, and
quantities are calculated on the group total. Rounding each wall up to whole
litres or boxes separately would over-order.

| Material | Calculation | Default parameters |
|---|---|---|
| Exterior emulsion / enamel | paint L = ⌈area × (1+w) × coats ÷ coverage⌉; primer L = ⌈area × (1+w) ÷ primer coverage⌉; labour on net area. Paint is also shown as can sizes (20/10/4/1 L) | emulsion 120 sq ft/L/coat, 2 coats, primer 150 sq ft/L, w = 5 %; enamel 90 sq ft/L |
| Texture coating | kg = ⌈area × (1+w) × kg/sq ft⌉ + primer | 0.18 kg/sq ft, w = 8 % |
| Stone / brick cladding | sq ft = ⌈area × (1+w)⌉; adhesive bags = ⌈area ÷ coverage per bag⌉ | stone w = 12 %, 25 sq ft/bag; brick w = 10 %, 40 sq ft/bag |
| Elevation tiles | tiles = ⌈area × (1+w) ÷ tile area⌉ → whole boxes; adhesive; grout | 2×1 ft tile, 6 per box, w = 10 %, 0.02 kg grout/sq ft |
| Panels (HPL, ACP) | sheets = ⌈area × (1+w) ÷ 32 sq ft⌉; sub-frame on net area | 8×4 ft sheets, w = 10 % (HPL) / 15 % (ACP) |
| Glass railing | glass sq ft = ⌈length × height × (1+w)⌉; handrail = ⌈length × (1+w)⌉; spigots = ⌈length ÷ 3 ft⌉ + 1 per run | height = measured if 2.5–5 ft, else 3.5 ft; w = 5 % |
| MS / SS railing | running ft = ⌈length × (1+w)⌉ | w = 3 % |

`w` = wastage. All parameters live in
[`backend/app/materials.py`](../backend/app/materials.py), so adding or
retuning a material is a data change, not a code change.

## 5. Cost

* **Material cost** = Σ quantity × material rate.
* **Labour cost** = net area (or running length) × labour rate. Labour is
  priced on the *net* area, not the wasted extra.
* **Category totals** (Paint, Texture finish, Stone cladding, Tiles, Panels,
  Railings) = sums of the material groups in that category.
* **Contingency** = subtotal × contingency % (default 5 %).
* **Tax** = (subtotal + contingency) × GST % (default 18 %).
* **Grand total** = subtotal + contingency + tax.
* **Likely range** = grand total ± the scale accuracy of the least accurately
  calibrated photo that contributes to the estimate.

Default rates are indicative mid-range Indian market rates (INR, late 2025).
Every rate, plus the contingency and tax percentages, can be edited per
project in the Estimate step. Totals recalculate immediately, and edited
rates are highlighted.

## 5a. Choosing materials: guide, presets and suitability advice

The same quantity models answer the question "which material should I use,
and where?":

* **Material guide** (Design step). Every material is priced *installed*, per
  sq ft (or per running ft for railings), using the project's own rates:
  material + labour including wastage, worked out on 1,000 sq ft (100 running
  ft) so rounding up to whole cans or sheets doesn't distort the unit price.
  The guide sits next to durability, maintenance and the surfaces each
  material suits. With a surface selected, the options that suit it are
  listed cheapest first, with a **Use** button.
* **Presets** (Modern, Classic, Low maintenance, Budget) assign a suitable
  material and colour to every surface type, with the reasoning shown.
* **Suitability advice** is checked for every surface that has a material,
  shown next to it in the Design step, and listed in the estimate and the
  report. It covers both cautions and good-practice notes, for example:
  * heavy natural stone on a parapet or projection: confirm the load and use
    mechanical anchors
  * tiles above about 10 ft: need dry-cladding clips
  * glass railings above the ground floor: should be laminated
  * ACP: needs a fire-retardant core
  * exposed panel tops: need a capping
  * dark colours on large walls: absorb more heat
  * MS railings: need an anti-rust primer
  * any material placed on a surface it isn't meant for

## 6. Worked example (sample house, "Modern stone & glass")

The bundled sample house is drawn at exactly 30 px/ft, so its true dimensions
are known. The facade is 36 ft wide, with two 10 ft floors and a 3 ft parapet.

| Step | Value |
|---|---|
| Reference line over the 7 ft main door = 210 px | ppf = 30.0 |
| Main wall gross: 36 × 19.25 ft | 693 sq ft |
| minus 3 windows (60), main door (24.5), balcony (111), pillars (23.1), first-floor slab band (27) | |
| **Net main wall** (true 447.4) | **444.1 sq ft** measured |
| Paint: 444.1 × 1.05 × 2 ÷ 120 = 7.77 → | 8 L (2 × 4 L cans) × ₹360 = ₹2,880 |
| Primer: 466 ÷ 150 = 3.1 → | 4 L × ₹190 = ₹760 |
| Labour: 444.1 sq ft × ₹14 | ₹6,217 |
| **Main-wall subtotal** | **₹9,857** |
| Glass railing: 12.0 ft run × 3.5 ft high × 1.05 → 45 sq ft glass, 13 ft handrail, 12 ÷ 3 + 1 = 5 spigots | ₹42,590 |
| Whole design subtotal (6 material groups) | ₹1,22,964 |
| + 5 % contingency + 18 % GST | **₹1,52,353** (range ₹1.37 L – ₹1.68 L) |

## 7. Validation

[`tests/test_estimation.py`](../tests/test_estimation.py) measures the sample
house and compares the results with its true dimensions:

| Surface | True | Measured |
|---|---|---|
| Window (5 × 4 ft) | 20.0 sq ft | 20.0 |
| Main door (3.5 × 7 ft) | 24.5 sq ft | 24.5 |
| Parapet (36 × 3 ft) | 108 sq ft | 106.8 (−1.1 %) |
| Pillar, 3 faces | 34.7 sq ft | 34.7 |
| Railing | 12 ft / 42 sq ft | 12.00 ft / 42.0 |
| Main wall (net) | 447.4 sq ft | 444.1 (−0.7 %) |

So when the outlines and scale are right, the measurement step adds under 2 %
error. On real photos the dominant error sources are those listed below. The
formula tests also pin the quantity models (paint litres, box rounding,
spigot counts), the grouping, the totals arithmetic and the rate overrides.

**Angled photo.** [`tests/test_perspective.py`](../tests/test_perspective.py)
photographs the same house with a synthetic camera turned 35° to the side and
tilted 6°, calibrated on the door as before:

| Surface | True | Without correction | With 4-corner correction |
|---|---|---|---|
| Ground-floor window (far side) | 20.0 sq ft | 10.8 (−46 %) | 20.0 (−0.1 %) |
| Ground-floor window (near side) | 20.0 sq ft | 24.2 (+21 %) | 20.0 (−0.1 %) |
| Main door | 24.5 sq ft | 19.5 (−20 %) | 24.5 (0.0 %) |
| Railing | 42.0 sq ft | 52.9 (+26 %) | 42.0 (0.0 %) |
| Pillar, 3 faces | 34.7 sq ft | 54.0 (+56 %) | 34.7 (−0.1 %) |
| Main wall (net) | 447.4 sq ft | 371.3 (−17 %) | 443.6 (−0.8 %) |

The recovered aspect ratio of the wall rectangle is within 0.5 % and the focal
length within 1 %. With ±3 px noise on the corner clicks, the parapet area
stays within 8 %.

The visual side was checked on real photographs as well (see
[ARCHITECTURE.md](ARCHITECTURE.md#structure-detection)). Those photos have no
ground-truth measurements, so they test detection and rendering, not area
accuracy.

## 8. Limitations

**Measurement**

* **Perspective** is corrected only when the user marks the wall's 4 corners
  (**Straighten**). Without that, a single scale is applied to the whole
  photo, and angled shots are mis-measured by 20–50 % (see the table above).
  The correction assumes an **uncropped** photo: cropping moves the optical
  centre away from the middle of the image, which biases the recovered aspect
  ratio. It also assumes the marked shape really is a rectangle.
* **One plane per photo.** All surfaces are measured in the marked wall
  plane. Surfaces at other depths (a recessed balcony, a projecting slab) or
  on a different wall (the side of an L-shaped house) are slightly misstated.
  Use one photo per wall.
* **Hidden surfaces** are not measured: sides you did not photograph, surfaces
  behind trees, cars or compound walls, the soffits of slabs and sunshades,
  and the inner sides of balconies. Use the faces multiplier or area
  overrides, or add another photo.
* **Double counting.** If two photos show the same wall, it is counted twice
  unless one photo (or one region) is excluded. Video frames are excluded
  automatically except the first. Separately uploaded photos are not
  compared, because the system does not stitch views together.
* **Curved or irregular surfaces** (round columns, arches) are measured by
  their flat projected outline. Use faces/overrides for round pillars
  (π × diameter × height).

**Detection** (see the real-photo results in
[ARCHITECTURE.md](ARCHITECTURE.md#structure-detection))

* The AI models (SegFormer for the scene, Segment Anything for outlines,
  Grounding DINO for elements by name) are general-purpose, not trained on
  facades specifically. On the real photos tested they outlined the house
  and found most windows, glass doors, doors and porch pillars, but they can
  miss small, distant or partly hidden elements. Parapets and slab edges come
  only from rules, which work on flat-roofed concrete houses. The older
  darkness-based opening rule adds a few false "windows" (dark ceilings,
  chimneys). These are flagged "check", and anything missed takes one
  Smart-select click.
* The AI adds about 1.7 GB of models and about 10–15 s of detection per
  photo on a laptop CPU. Without it, the classical fallback is much weaker.
* Without the AI model, the classical building-outline detector fails on
  black-and-white photos, overcast skies and scenes full of trees. On such
  photos the "wall" can cover most of the frame.
* Parapets, railings and balconies are found automatically on flat-roofed
  concrete houses with visible slab edges, the typical Indian independent
  house. They are not found on pitched-roof houses or when slab edges aren't
  visible. Free-standing pillars are found when they are lit against a darker
  recess (porches, verandas). Pillars flush with a wall of the same colour,
  and gates, are usually marked by the user.
* For both detectors, the user review step is part of the design, not a
  workaround: costs are only as good as the outlines. The next step would be a
  facade-specific segmentation model fine-tuned on Indian residential
  elevations, with labels for each element.

**Visualisation**

* Textures are procedural. They match real-world scale and the photo's
  lighting, but they are not photographs of specific products.
* Relighting separates light from old paint colour using the max colour
  channel, which handles saturated paints well (a blue wall next to a yellow
  one comes out evenly lit). Very dark old finishes, stains and dark undetected
  windows still show through as darker patches.
* An old railing, grill or window bars stay visible through a new glass
  railing unless the surface behind is also given a new material. The system
  does not remove (inpaint) existing objects.

**Cost**

* Rates are indicative defaults and vary by city, brand and season. Treat
  them as placeholders until replaced with local quotes.
* The estimate **excludes** scaffolding, surface preparation (crack repair,
  re-plastering, waterproofing), removal of existing cladding, debris
  disposal, electrical/plumbing changes and structural work.
* Labour norms assume normal access. Work at height above about 2 storeys
  typically costs more.
* The estimate is advisory, not a quotation, and is not legally binding.
  The PDF report says so on every page.
