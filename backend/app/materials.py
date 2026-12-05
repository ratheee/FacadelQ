"""Material catalog, region types and default rates.

Everything the estimator needs to know about a material lives here, so adding a
material is a data change, not a code change:

* ``texture``   - which procedural renderer draws it (see ``textures.py``)
* ``calc``      - which quantity model sizes it (see ``estimate.py``)
* ``params``    - physical constants used by the quantity model (coverage,
                  unit size, wastage, ...)
* ``rates``     - rate keys (into ``DEFAULT_RATES``) for material and labour

Rates are indicative Indian market rates (INR, late 2025) for mid-range
products. They are defaults only: every project can override any rate.
"""
from __future__ import annotations

from copy import deepcopy

CURRENCY = {"code": "INR", "symbol": "₹"}

# Region types the structure detector produces / the user can draw.
# priority: higher values sit "in front of" lower ones when regions overlap
#           (a window drawn on top of a wall is cut out of the wall's area).
# opening:  true for surfaces that are holes in a wall (never costed unless a
#           material is explicitly assigned).
# sides:    default multiplier for surfaces whose hidden faces are also
#           finished (a free-standing square pillar shows 1 face, has 4).
REGION_TYPES = {
    "wall":      {"label": "Main wall",     "color": "#4e79a7", "priority": 0, "opening": False, "sides": 1, "linear": False},
    "parapet":   {"label": "Parapet wall",  "color": "#59a14f", "priority": 1, "opening": False, "sides": 1, "linear": False},
    "roof_edge": {"label": "Roof edge / fascia", "color": "#9c755f", "priority": 1, "opening": False, "sides": 1, "linear": False},
    "balcony":   {"label": "Balcony",       "color": "#f28e2b", "priority": 2, "opening": False, "sides": 1, "linear": False},
    "pillar":    {"label": "Pillar / column", "color": "#b07aa1", "priority": 3, "opening": False, "sides": 3, "linear": False},
    "gate":      {"label": "Gate / compound", "color": "#76b7b2", "priority": 3, "opening": False, "sides": 2, "linear": True},
    # Railings stand in front of everything (incl. balcony doors/windows).
    "railing":   {"label": "Railing",       "color": "#edc948", "priority": 6, "opening": False, "sides": 1, "linear": True},
    "window":    {"label": "Window",        "color": "#e15759", "priority": 5, "opening": True,  "sides": 1, "linear": False},
    "door":      {"label": "Door",          "color": "#ff9da7", "priority": 5, "opening": True,  "sides": 1, "linear": False},
    "other":     {"label": "Other surface", "color": "#bab0ac", "priority": 1, "opening": False, "sides": 1, "linear": False},
}

# Rate key -> {label, unit, value}. "value" is per unit, in CURRENCY.
DEFAULT_RATES = {
    # Paint systems
    "emulsion_per_l":      {"label": "Exterior emulsion paint", "unit": "litre", "value": 360},
    "primer_per_l":        {"label": "Exterior primer", "unit": "litre", "value": 190},
    "enamel_per_l":        {"label": "Synthetic enamel (metal)", "unit": "litre", "value": 320},
    "texture_per_kg":      {"label": "Texture coating", "unit": "kg", "value": 85},
    "labour_paint_sqft":   {"label": "Painting labour (primer + 2 coats)", "unit": "sq ft", "value": 14},
    "labour_enamel_sqft":  {"label": "Metal painting labour", "unit": "sq ft", "value": 18},
    "labour_texture_sqft": {"label": "Texture application labour", "unit": "sq ft", "value": 28},
    # Cladding & tiles
    "stone_per_sqft":      {"label": "Natural stone cladding", "unit": "sq ft", "value": 165},
    "brick_tile_per_sqft": {"label": "Brick cladding tile", "unit": "sq ft", "value": 95},
    "tile_per_sqft":       {"label": "Elevation / wall tile", "unit": "sq ft", "value": 75},
    "adhesive_per_bag":    {"label": "Tile/stone adhesive (20 kg bag)", "unit": "bag", "value": 480},
    "grout_per_kg":        {"label": "Grout", "unit": "kg", "value": 110},
    "labour_stone_sqft":   {"label": "Stone cladding labour", "unit": "sq ft", "value": 65},
    "labour_tile_sqft":    {"label": "Tiling labour", "unit": "sq ft", "value": 45},
    # Panels
    "hpl_per_sheet":       {"label": "Exterior HPL / wood-look panel (8x4 ft)", "unit": "sheet", "value": 7200},
    "acp_per_sheet":       {"label": "ACP sheet 4 mm (8x4 ft)", "unit": "sheet", "value": 3600},
    "framing_per_sqft":    {"label": "Aluminium / MS sub-frame", "unit": "sq ft", "value": 60},
    "labour_panel_sqft":   {"label": "Panel installation labour", "unit": "sq ft", "value": 75},
    # Railings
    "glass_per_sqft":      {"label": "12 mm toughened glass", "unit": "sq ft", "value": 520},
    "handrail_ss_per_rft": {"label": "SS handrail", "unit": "running ft", "value": 850},
    "spigot_each":         {"label": "SS spigot / clamp", "unit": "piece", "value": 1100},
    "ms_railing_per_rft":  {"label": "MS railing (fabricated, painted)", "unit": "running ft", "value": 900},
    "ss_railing_per_rft":  {"label": "SS 304 railing (fabricated)", "unit": "running ft", "value": 1850},
    "labour_railing_rft":  {"label": "Railing installation labour", "unit": "running ft", "value": 220},
}

_WALL_LIKE = ["wall", "parapet", "roof_edge", "balcony", "pillar", "other"]

PAINT_COLOURS = ["#f2ede4", "#e8dcc4", "#d9c7a7", "#c9a27e", "#a8b5a2", "#8ea3b0",
                 "#c8d3da", "#b85c38", "#7a6a5a", "#4a4e57", "#2f3b45", "#ffffff"]

MATERIALS = [
    {
        "id": "paint_emulsion", "category": "Paint", "name": "Exterior emulsion paint",
        "texture": "paint", "calc": "paint", "applies_to": _WALL_LIKE,
        "colors": PAINT_COLOURS, "default_color": "#e8dcc4",
        "params": {"coverage_sqft_per_l": 120, "coats": 2, "primer_coverage_sqft_per_l": 150, "wastage": 0.05},
        "rates": {"paint": "emulsion_per_l", "primer": "primer_per_l", "labour": "labour_paint_sqft"},
        "durability": "Medium (5-7 years)", "maintenance": "Repaint every 5-7 years; washable acrylic resists dirt.",
        "notes": "Cheapest refresh. Needs sound, crack-free plaster.",
    },
    {
        "id": "texture_finish", "category": "Texture finish", "name": "Textured coating (rustic / sand)",
        "texture": "texture_finish", "calc": "texture", "applies_to": _WALL_LIKE,
        "colors": PAINT_COLOURS, "default_color": "#d9c7a7",
        "params": {"kg_per_sqft": 0.18, "primer_coverage_sqft_per_l": 150, "wastage": 0.08},
        "rates": {"material": "texture_per_kg", "primer": "primer_per_l", "labour": "labour_texture_sqft"},
        "durability": "High (8-10 years)", "maintenance": "Hides hairline cracks; repaint top coat every 7-8 years.",
        "notes": "Good for feature walls and to hide uneven plaster.",
    },
    {
        "id": "stone_cladding", "category": "Stone cladding", "name": "Natural stone cladding (split-face)",
        "texture": "stone", "calc": "area", "applies_to": _WALL_LIKE,
        "colors": ["#b9a58c", "#8f8172", "#c7b9a3", "#6e6458", "#a2805e"], "default_color": "#b9a58c",
        "params": {"wastage": 0.12, "adhesive_sqft_per_bag": 25, "stone_h_ft": 0.45, "stone_w_ft": 1.1},
        "rates": {"material": "stone_per_sqft", "adhesive": "adhesive_per_bag", "labour": "labour_stone_sqft"},
        "durability": "Very high (20+ years)", "maintenance": "Seal every 2-3 years to prevent moss and staining.",
        "notes": "Heavy (25-40 kg/m2); suits ground floor, pillars and feature walls.",
    },
    {
        "id": "brick_cladding", "category": "Stone cladding", "name": "Brick cladding tile",
        "texture": "brick", "calc": "area", "applies_to": _WALL_LIKE,
        "colors": ["#a4553a", "#b8693f", "#8c4a36", "#c98d6b", "#6f3b2c"], "default_color": "#a4553a",
        "params": {"wastage": 0.10, "adhesive_sqft_per_bag": 40, "brick_w_ft": 0.75, "brick_h_ft": 0.25},
        "rates": {"material": "brick_tile_per_sqft", "adhesive": "adhesive_per_bag", "labour": "labour_tile_sqft"},
        "durability": "Very high (20+ years)", "maintenance": "Wash yearly; reseal every 3 years.",
        "notes": "Exposed-brick look without load on the structure.",
    },
    {
        "id": "elevation_tile", "category": "Tiles", "name": "Elevation tile 2x1 ft",
        "texture": "tiles", "calc": "tiles", "applies_to": _WALL_LIKE,
        "colors": ["#d8d4cc", "#9a9590", "#5d5b58", "#c4b59d", "#e9e4da", "#3d3b39"], "default_color": "#9a9590",
        "params": {"tile_w_ft": 2.0, "tile_h_ft": 1.0, "tiles_per_box": 6, "wastage": 0.10,
                   "adhesive_sqft_per_bag": 40, "grout_kg_per_sqft": 0.02},
        "rates": {"material": "tile_per_sqft", "adhesive": "adhesive_per_bag", "grout": "grout_per_kg", "labour": "labour_tile_sqft"},
        "durability": "High (15+ years)", "maintenance": "Low; check grout joints for water ingress.",
        "notes": "Use dry-cladding clips above 10 ft height for safety.",
    },
    {
        "id": "hpl_wood", "category": "Panels", "name": "Wood-look HPL panels",
        "texture": "wood", "calc": "sheets", "applies_to": _WALL_LIKE,
        "colors": ["#9b6a43", "#7a4e2d", "#b88a5a", "#5a3a22", "#c9a77c"], "default_color": "#9b6a43",
        "params": {"sheet_w_ft": 8, "sheet_h_ft": 4, "wastage": 0.10, "plank_ft": 0.5},
        "rates": {"material": "hpl_per_sheet", "framing": "framing_per_sqft", "labour": "labour_panel_sqft"},
        "durability": "High (15 years)", "maintenance": "UV-stable; wipe clean, no polishing needed.",
        "notes": "Fixed on a ventilated sub-frame; adds warmth to modern elevations.",
    },
    {
        "id": "acp_panel", "category": "Panels", "name": "ACP (aluminium composite) panels",
        "texture": "acp", "calc": "sheets", "applies_to": _WALL_LIKE + ["gate"],
        "colors": ["#c0c4c8", "#2e2f33", "#8a8f95", "#b0896b", "#e5e5e0", "#1f3a52"], "default_color": "#c0c4c8",
        "params": {"sheet_w_ft": 8, "sheet_h_ft": 4, "wastage": 0.15, "panel_w_ft": 4, "panel_h_ft": 2},
        "rates": {"material": "acp_per_sheet", "framing": "framing_per_sqft", "labour": "labour_panel_sqft"},
        "durability": "High (15 years, fire-rated core recommended)", "maintenance": "Wash yearly; joints need re-sealing ~10 years.",
        "notes": "Use FR-grade core for residential buildings.",
    },
    {
        "id": "glass_railing", "category": "Railings", "name": "Frameless glass railing (SS handrail)",
        "texture": "glass_railing", "calc": "railing_glass", "applies_to": ["railing", "balcony", "parapet"],
        "colors": ["#cfe3e6", "#b8cfd3", "#9fb3a8"], "default_color": "#cfe3e6",
        "params": {"height_ft": 3.5, "spigot_spacing_ft": 3.0, "wastage": 0.05},
        "rates": {"glass": "glass_per_sqft", "handrail": "handrail_ss_per_rft", "spigot": "spigot_each", "labour": "labour_railing_rft"},
        "durability": "High (20 years)", "maintenance": "Clean glass monthly; check spigot bolts yearly.",
        "notes": "Toughened + laminated glass recommended above first floor.",
    },
    {
        "id": "ms_railing", "category": "Railings", "name": "MS vertical-bar railing (painted)",
        "texture": "metal_railing", "calc": "railing_linear", "applies_to": ["railing", "balcony", "parapet", "gate"],
        "colors": ["#2b2b2b", "#4a4e57", "#7a6a5a", "#ffffff", "#1f3a52"], "default_color": "#2b2b2b",
        "params": {"height_ft": 3.5, "baluster_spacing_ft": 0.4, "wastage": 0.03},
        "rates": {"material": "ms_railing_per_rft", "labour": "labour_railing_rft"},
        "durability": "Medium (10 years, repaint every 3)", "maintenance": "Repaint every 2-3 years to prevent rust.",
        "notes": "Most economical railing; baluster gap kept under 4 in for child safety.",
    },
    {
        "id": "ss_railing", "category": "Railings", "name": "Stainless steel railing (SS 304)",
        "texture": "metal_railing", "calc": "railing_linear", "applies_to": ["railing", "balcony", "parapet", "gate"],
        "colors": ["#c9ccce", "#a9adb0"], "default_color": "#c9ccce",
        "params": {"height_ft": 3.5, "baluster_spacing_ft": 0.4, "wastage": 0.03},
        "rates": {"material": "ss_railing_per_rft", "labour": "labour_railing_rft"},
        "durability": "Very high (25 years)", "maintenance": "Wipe periodically; use 304 grade near the coast.",
        "notes": "No painting needed.",
    },
    {
        "id": "enamel_metal", "category": "Paint", "name": "Enamel paint for gates / grills",
        "texture": "paint", "calc": "paint", "applies_to": ["gate", "railing", "door", "window"],
        "colors": ["#2b2b2b", "#4a4e57", "#5a3a22", "#1f3a52", "#ffffff", "#7a2e2e"], "default_color": "#2b2b2b",
        "params": {"coverage_sqft_per_l": 90, "coats": 2, "primer_coverage_sqft_per_l": 120, "wastage": 0.05},
        "rates": {"paint": "enamel_per_l", "primer": "primer_per_l", "labour": "labour_enamel_sqft"},
        "durability": "Medium (3-5 years)", "maintenance": "Touch-up yearly where rust appears.",
        "notes": "Use red-oxide / zinc primer on bare steel.",
    },
]

MATERIALS_BY_ID = {m["id"]: m for m in MATERIALS}

# Design presets: a suitable material + colour for each surface type, with the
# reasoning a homeowner needs ("which material suits where, and why").
# Openings (windows, doors) are left as they are.
PRESETS = [
    {
        "id": "modern", "name": "Modern contemporary",
        "summary": "Crisp light walls, dark accents, warm wood and glass.",
        "why": [
            "Light walls keep the house cool and make dark ACP and wood accents stand out.",
            "Glass railings keep balconies open and bright; toughened glass is durable.",
            "Stone on pillars adds texture at eye level where it is seen and touched most.",
        ],
        "assign": {
            "wall": ("paint_emulsion", "#f2ede4"), "parapet": ("acp_panel", "#2e2f33"),
            "roof_edge": ("paint_emulsion", "#4a4e57"), "balcony": ("hpl_wood", "#9b6a43"),
            "pillar": ("stone_cladding", "#8f8172"), "railing": ("glass_railing", "#cfe3e6"),
            "gate": ("acp_panel", "#2e2f33"), "other": ("paint_emulsion", "#c8d3da"),
        },
    },
    {
        "id": "classic", "name": "Classic warm",
        "summary": "Sand-texture walls with exposed-brick accents and black metalwork.",
        "why": [
            "Textured coating hides hairline cracks and lasts 8-10 years.",
            "Brick cladding on parapet and balcony gives a traditional look without adding load.",
            "Painted MS railings are the most economical and suit a classic style.",
        ],
        "assign": {
            "wall": ("texture_finish", "#e8dcc4"), "parapet": ("brick_cladding", "#a4553a"),
            "roof_edge": ("paint_emulsion", "#f2ede4"), "balcony": ("brick_cladding", "#a4553a"),
            "pillar": ("elevation_tile", "#c4b59d"), "railing": ("ms_railing", "#2b2b2b"),
            "gate": ("enamel_metal", "#2b2b2b"), "other": ("texture_finish", "#d9c7a7"),
        },
    },
    {
        "id": "low_maintenance", "name": "Low maintenance",
        "summary": "Finishes that need the least repainting and cleaning.",
        "why": [
            "Mid-tone textured walls hide dust and rain streaks far better than white paint.",
            "Tiles and stone on the most exposed parts (parapet, pillars) need only washing.",
            "Stainless steel railings and ACP gate panels never need repainting.",
        ],
        "assign": {
            "wall": ("texture_finish", "#d9c7a7"), "parapet": ("elevation_tile", "#9a9590"),
            "roof_edge": ("texture_finish", "#7a6a5a"), "balcony": ("elevation_tile", "#5d5b58"),
            "pillar": ("stone_cladding", "#6e6458"), "railing": ("ss_railing", "#c9ccce"),
            "gate": ("acp_panel", "#8a8f95"), "other": ("texture_finish", "#c9a27e"),
        },
    },
    {
        "id": "budget", "name": "Budget refresh",
        "summary": "A fresh look using paint only - the lowest-cost option.",
        "why": [
            "Exterior emulsion is the cheapest way to transform a facade (repaint every 5-7 years).",
            "A darker band on slab edges and pillars adds definition at no extra cost.",
            "Existing railings and gates are simply repainted with enamel.",
        ],
        "assign": {
            "wall": ("paint_emulsion", "#e8dcc4"), "parapet": ("paint_emulsion", "#c9a27e"),
            "roof_edge": ("paint_emulsion", "#7a6a5a"), "balcony": ("paint_emulsion", "#c9a27e"),
            "pillar": ("paint_emulsion", "#7a6a5a"), "railing": ("enamel_metal", "#2b2b2b"),
            "gate": ("enamel_metal", "#2b2b2b"), "other": ("paint_emulsion", "#d9c7a7"),
        },
    },
]


def _luminance(hex_color: str | None) -> float:
    h = (hex_color or "#cccccc").lstrip("#")
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return 0.5
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


UPPER_LEVEL = {"parapet", "balcony", "roof_edge"}


def suitability_notes(material_id: str, region_type: str, color: str | None) -> list[dict]:
    """Structure-aware advice for one material on one kind of surface.

    Answers "does this material suit this part of my building?" with the
    practical caveats a contractor would raise. level: caution | info.
    """
    notes = []

    def add(level, text):
        notes.append({"level": level, "text": text})

    m = MATERIALS_BY_ID.get(material_id)
    if not m:
        return notes
    if region_type not in m["applies_to"]:
        add("caution", f"{m['name']} is not usually applied to {REGION_TYPES.get(region_type, {}).get('label', region_type).lower()} surfaces.")
    upper = region_type in UPPER_LEVEL
    if material_id == "stone_cladding" and upper:
        add("caution", "Natural stone is heavy (25-40 kg/m2). On a parapet, balcony or slab projection, confirm the "
                       "structure can carry it and fix it with mechanical anchors, not adhesive alone.")
    if material_id == "brick_cladding" and upper:
        add("info", "Seal brick tiles on exposed parapets and balconies so they don't absorb rain and grow moss.")
    if material_id == "elevation_tile" and (upper or region_type in ("wall", "pillar")):
        add("info", "Tiles fixed above about 10 ft need stainless dry-cladding clips as well as adhesive - ask the "
                    "contractor to include them (adds roughly 10-15% to tiling labour).")
    if material_id == "glass_railing":
        add("info", "Use toughened + laminated glass above the ground floor so a broken panel stays in place.")
    if material_id == "acp_panel":
        add("info", "Specify a fire-retardant (FR) core; plain polyethylene-core ACP is not recommended on homes.")
    if material_id == "hpl_wood" and region_type in ("parapet", "roof_edge"):
        add("caution", "Top edges take direct rain: add a metal capping or drip edge to protect the panels.")
    # 0.35 on the sRGB-weighted scale: catches charcoal / slate / near-black,
    # not mid browns or greys (~0.42+).
    if material_id in ("paint_emulsion", "texture_finish") and region_type == "wall" and _luminance(color) < 0.35:
        add("info", "Dark colours on large walls absorb more heat and fade faster in strong sun; lighter shades "
                    "keep the house cooler.")
    if material_id in ("ms_railing", "enamel_metal") and region_type in ("railing", "gate"):
        add("info", "Ask for a zinc or red-oxide primer under the paint to delay rust; repaint every 2-3 years.")
    if material_id == "paint_emulsion" and region_type in ("pillar", "parapet") :
        add("info", "Parapet tops and pillar bases get the most water and splashback; a waterproof coating "
                    "under the paint lasts longer.")
    return notes


def merged_rates(overrides: dict | None) -> dict:
    """Default rates with project-specific values applied on top."""
    rates = deepcopy(DEFAULT_RATES)
    for key, value in (overrides or {}).items():
        if key in rates:
            try:
                rates[key]["value"] = max(0.0, float(value))
            except (TypeError, ValueError):
                pass
    return rates


def catalog() -> dict:
    return {
        "currency": CURRENCY,
        "region_types": REGION_TYPES,
        "materials": MATERIALS,
        "rates": DEFAULT_RATES,
        "presets": [{**p, "assign": {k: {"material_id": m, "color": c} for k, (m, c) in p["assign"].items()}}
                    for p in PRESETS],
    }
