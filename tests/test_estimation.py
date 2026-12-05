"""Measurement and costing tests against the synthetic sample house, whose
true dimensions are known (drawn at exactly 30 px per foot)."""
import math

import pytest

from backend.app import sample
from backend.app.estimate import estimate, quantities
from backend.app.geometry import measure_view, resolve_scale
from backend.app.materials import MATERIALS_BY_ID, REGION_TYPES, merged_rates


def sample_view(with_scale=True):
    regions = []
    for i, (rtype, label, pts) in enumerate(sample.layout()):
        regions.append({"id": f"r{i}", "type": rtype, "label": label, "points": pts,
                        "sides": REGION_TYPES[rtype]["sides"], "include": True})
    door = next(r for r in regions if r["label"] == "Main door")
    x = door["points"][1][0]
    scale = {"p1": [x, door["points"][1][1]], "p2": [x, door["points"][2][1]], "length_ft": 7.0} if with_scale else None
    return {"id": "v1", "name": "Front", "width": sample.W, "height": sample.H, "regions": regions, "scale": scale}


def by_label(view):
    m = measure_view(view)["regions"]
    return {r["label"]: m[r["id"]] for r in view["regions"]}


def test_user_calibration_gives_exact_scale():
    s = resolve_scale(sample_view())
    assert s["source"] == "user"
    assert s["ppf"] == pytest.approx(sample.PPF, rel=1e-6)


def test_scale_falls_back_to_standard_door_then_default():
    v = sample_view(with_scale=False)
    s = resolve_scale(v)
    assert s["source"] == "auto-door"
    assert s["ppf"] == pytest.approx(sample.PPF, rel=0.01)  # sample doors are 7 ft
    v["regions"] = [r for r in v["regions"] if r["type"] not in ("door", "window")]
    assert resolve_scale(v)["source"] == "default"


@pytest.mark.parametrize("label,true_area", [
    ("GF window left", 20.0),           # 5 x 4 ft
    ("Main door", 24.5),                # 3.5 x 7 ft
    ("Parapet wall", 36 * 3),           # 36 x 3 ft
    ("Pillar left", 1.25 * 9.25 * 3),   # 1.25 x 9.25 ft, 3 faces
    ("Balcony railing", 12 * 3.5),      # 12 x 3.5 ft
])
def test_region_areas_within_2_percent(label, true_area):
    assert by_label(sample_view())[label]["area_sqft"] == pytest.approx(true_area, rel=0.02)


def test_openings_are_subtracted_from_wall():
    m = by_label(sample_view())
    gross = 36 * (20 - 0.75)  # facade below roof slab
    cut = (3 * 20) + 24.5 + 12 * 9.25 + 2 * 1.25 * 9.25 + 36 * 0.75  # windows, door, balcony, pillars, slab
    assert m["Main wall"]["area_sqft"] == pytest.approx(gross - cut, rel=0.02)


def test_railing_length_not_cut_by_door_behind_it():
    assert by_label(sample_view())["Balcony railing"]["length_ft"] == pytest.approx(12.0, abs=0.01)


def test_measured_railing_gets_exact_spigot_count():
    # Regression: rasterised spans include both end pixels; 12.03 ft used to
    # round up to an extra spigot.
    v = sample_view()
    rid = next(r["id"] for r in v["regions"] if r["label"] == "Balcony railing")
    e = estimate({"views": [v], "designs": [{"id": "d", "name": "D", "assignments": {
        rid: {"material_id": "glass_railing"}}}], "rates": {}, "settings": {}}, "d")
    spigots = next(l for l in e["items"][0]["lines"] if "Spigot" in l["item"])
    assert spigots["qty"] == 5  # posts at 0, 3, 6, 9, 12 ft


def test_area_override_and_exclusion():
    v = sample_view()
    wall = next(r for r in v["regions"] if r["label"] == "Main wall")
    wall["area_override_sqft"] = 500
    wall["include"] = False
    m = by_label(v)["Main wall"]
    assert m["area_sqft"] == 500 and m["overridden"] and not m["include"]


def test_paint_quantity_formula():
    rates = merged_rates({})
    lines = quantities(MATERIALS_BY_ID["paint_emulsion"], 1000, 0, 0, 1, rates)
    paint = next(l for l in lines if l["item"] == "Paint")
    # 1000 sq ft * 1.05 * 2 coats / 120 = 17.5 -> 18 L
    assert paint["qty"] == 18
    assert paint["amount"] == 18 * rates["emulsion_per_l"]["value"]
    labour = next(l for l in lines if l["kind"] == "labour")
    assert labour["qty"] == 1000


def test_tiles_round_up_to_full_boxes():
    lines = quantities(MATERIALS_BY_ID["elevation_tile"], 100, 0, 0, 1, merged_rates({}))
    tiles = lines[0]
    # 100 * 1.1 / 2 sq ft = 55 tiles -> 10 boxes of 6 = 60 tiles = 120 sq ft
    assert tiles["qty"] == 120
    assert "55 tiles" in tiles["formula"]


def test_glass_railing_spigots_per_run():
    lines = quantities(MATERIALS_BY_ID["glass_railing"], 0, 12, 3.5, 1, merged_rates({}))
    spigots = next(l for l in lines if "Spigot" in l["item"])
    assert spigots["qty"] == 4 + 1  # 12 ft / 3 ft spacing + 1 end post


def _project(assignments, rates=None, settings=None):
    return {"views": [sample_view()], "designs": [{"id": "d1", "name": "D", "assignments": assignments}],
            "rates": rates or {}, "settings": settings or {"contingency_pct": 5, "tax_pct": 18}}


def test_estimate_totals_add_up_and_rates_override():
    v = sample_view()
    wall_id = next(r["id"] for r in v["regions"] if r["label"] == "Main wall")
    a = {wall_id: {"material_id": "paint_emulsion", "color": "#ffffff"}}
    base = estimate(_project(a), "d1")["summary"]
    assert base["subtotal"] == pytest.approx(base["material_total"] + base["labour_total"], abs=0.01)
    assert base["grand_total"] == pytest.approx(base["subtotal"] * 1.05 * 1.18, abs=0.05)
    dearer = estimate(_project(a, rates={"labour_paint_sqft": 28}), "d1")["summary"]
    assert dearer["labour_total"] == pytest.approx(base["labour_total"] * 2, rel=1e-6)
    assert dearer["material_total"] == base["material_total"]


def test_same_material_regions_are_grouped_before_rounding():
    v = sample_view()
    ids = [r["id"] for r in v["regions"] if r["type"] == "pillar"]
    a = {i: {"material_id": "stone_cladding", "color": "#8f8172"} for i in ids}
    e = estimate(_project(a), "d1")
    assert len(e["items"]) == 1
    assert e["items"][0]["basis"]["area_sqft"] == pytest.approx(2 * 1.25 * 9.25 * 3, rel=0.02)


def test_suitability_advice_for_heavy_stone_on_parapet():
    v = sample_view()
    pid = next(r["id"] for r in v["regions"] if r["label"] == "Parapet wall")
    e = estimate(_project({pid: {"material_id": "stone_cladding", "color": "#8f8172"}}), "d1")
    row = next(r for r in e["regions"] if r["region_id"] == pid)
    assert any(n["level"] == "caution" and "heavy" in n["text"] for n in row["advice"])
    assert any("Parapet wall" in a["regions"] for a in e["advice"])


def test_advice_flags_material_on_wrong_surface_and_dark_walls():
    from backend.app.materials import suitability_notes
    assert any(n["level"] == "caution" for n in suitability_notes("glass_railing", "wall", None))
    assert any("Dark colours" in n["text"] for n in suitability_notes("paint_emulsion", "wall", "#2f3b45"))
    assert not any("Dark colours" in n["text"] for n in suitability_notes("paint_emulsion", "wall", "#f2ede4"))


def test_material_guide_prices_every_material_consistently():
    from backend.app.estimate import material_guide
    guide = {g["material_id"]: g for g in material_guide()}
    assert len(guide) == len(MATERIALS_BY_ID)
    paint = guide["paint_emulsion"]
    # 1000 sq ft: 18 L paint + 7 L primer + labour, per sq ft
    expected = (18 * 360 + 7 * 190) / 1000 + 14
    assert paint["installed_per_unit"] == pytest.approx(expected, abs=0.1)
    assert guide["glass_railing"]["unit"] == "running ft"
    assert guide["stone_cladding"]["installed_per_unit"] > paint["installed_per_unit"]
    # project rate overrides flow through
    dearer = {g["material_id"]: g for g in material_guide({"labour_paint_sqft": 30})}
    assert dearer["paint_emulsion"]["labour_per_unit"] == pytest.approx(30, abs=0.01)


def test_uncertainty_reflects_scale_source():
    v = sample_view()
    wall_id = next(r["id"] for r in v["regions"] if r["label"] == "Main wall")
    p = _project({wall_id: {"material_id": "paint_emulsion"}})
    assert estimate(p, "d1")["summary"]["uncertainty_pct"] == 10
    p["views"][0]["scale"] = None
    e = estimate(p, "d1")
    assert e["summary"]["uncertainty_pct"] == 20
    assert any("door" in w for w in e["warnings"])
