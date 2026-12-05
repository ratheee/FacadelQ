# How the estimate works

This document explains, step by step, how the system turns a photo into
surface areas, material quantities and a cost. Every number in the app and in
the PDF report can be traced back through these steps. The report prints the
formula next to each quantity.

```
photo ─► regions (polygons) ─► scale (px per ft) ─► net areas & lengths
      ─► group by material + colour ─► quantities (with wastage, rounded to
         purchasable units) ─► × rates ─► material + labour ─► contingency
      ─► tax ─► grand total (± range)
```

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
| **User reference line** | User draws a line over something of known length (door height, window, floor height) and types the length | ±10 % |
| Standard door | Tallest detected door is assumed to be **7 ft** | ±20 % |
| Standard window | Median detected window height is assumed to be **4 ft** | ±25 % |
| Fallback | Photo width is assumed to span **40 ft** | ±50 % |

`ppf = line length in pixels ÷ real length in feet`

The accuracy figure is shown in the app ("Likely range") and in the report. It
is the main honesty mechanism of the estimate. Because the same `ppf` applies
to both dimensions, a 10 % error in scale is roughly a 20 % error in area. The
quoted bands are deliberately framed as the range on the final cost for a
typical facade.

## 3. Measuring each surface

For each region's **net** mask (after overlaps are cut out):

* **Area (sq ft)** = `net pixels ÷ ppf²`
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
  railing measured as 12.03 ft would otherwise get an extra spigot.
* **Height (ft)** = (median column height − 1) ÷ ppf. Used for railing glass
  height.
* **Overrides:** if the user knows a real area or length (from a drawing or a
  tape), they can type it in and it replaces the photo measurement. This is
  marked with `*` in the report.
* **Include / exclude:** a region can be kept in the design but left out of
  the estimate. Use this, for example, when the same wall appears in two
  photos.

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

The visual side was checked on real photographs as well (see
[ARCHITECTURE.md](ARCHITECTURE.md#structure-detection)). Those photos have no
ground-truth measurements, so they test detection and rendering, not area
accuracy.

## 8. Limitations

**Measurement**

* **Perspective.** A single scale is applied to the whole photo, which
  assumes the facade is roughly parallel to the camera. In a photo taken at an
  angle, far parts of the wall look smaller and are under-measured. The cost
  of this is reduced by guiding users to shoot straight-on, by the per-view
  calibration line, and by area overrides. A full fix would be facade
  rectification (vanishing-point homography) before measuring.
  *Note:* 4-corner regions already get perspective-correct **texture**
  mapping. That affects how they look, not how they are measured.
* **Depth.** Surfaces at different depths (a recessed balcony, a projecting
  slab) share one scale, which slightly misstates the size of recessed
  surfaces.
* **Hidden surfaces** are not measured: sides you did not photograph, surfaces
  behind trees, cars or compound walls, the soffits of slabs and sunshades,
  and the inner sides of balconies. Use the faces multiplier or area
  overrides, or add another photo.
* **Double counting.** If two photos show the same wall, it is counted twice
  unless one region is excluded. The system does not stitch views together.
* **Curved or irregular surfaces** (round columns, arches) are measured by
  their flat projected outline. Use faces/overrides for round pillars
  (π × diameter × height).

**Detection** (see the real-photo results in
[ARCHITECTURE.md](ARCHITECTURE.md#structure-detection))

* The AI model (SegFormer, ADE20K) is a general scene-segmentation model, not
  a facade-specific one. It separates the house from sky, trees, ground,
  people and poles reliably, but at street distance it labels the whole
  facade as "building". It rarely segments individual windows, and it has no
  concept of "parapet" or "balcony". Windows and doors therefore come from a
  classical opening detector. That detector finds clear dark openings, but it
  misses small divided-light windows and boarded or light-coloured openings.
* Without the AI model, the classical building-outline detector fails on
  black-and-white photos, overcast skies and scenes full of trees. On such
  photos the "wall" can cover most of the frame.
* Balconies, pillars, parapets and gates are mostly marked by the user.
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
