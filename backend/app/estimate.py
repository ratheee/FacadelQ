"""Material quantities and cost estimation.

Pipeline
--------
1. ``geometry.measure_view`` gives each region an area (sq ft) and a
   horizontal run (ft).
2. Regions are grouped by (material, colour). Quantities are computed on the
   *group total*, then rounded up to purchasable units (whole litres, bags,
   boxes, sheets). Rounding each wall separately would over-order.
3. Each quantity is priced with the project's rates (defaults overridable);
   labour is priced on the net surface area or running length.
4. Totals roll up per category, then contingency and tax are added.

Each quantity line records the formula used so the user (and a contractor)
can audit every number.
"""
from __future__ import annotations

import math
from collections import OrderedDict

from .geometry import measure_view
from .materials import CURRENCY, MATERIALS, MATERIALS_BY_ID, REGION_TYPES, merged_rates, suitability_notes

# How much to trust each scale source (+/- fraction on areas).
SCALE_UNCERTAINTY = {"user": 0.10, "auto-door": 0.20, "auto-window": 0.25, "default": 0.50}
DEFAULT_SETTINGS = {"contingency_pct": 5.0, "tax_pct": 18.0}


def _ceil(x, step=1.0):
    return math.ceil(round(x / step, 6)) * step


def _line(name, qty, unit, rates, rate_key, kind, formula):
    rate = rates[rate_key]["value"]
    return {"item": name, "qty": round(qty, 2), "unit": unit, "rate_key": rate_key, "rate": rate,
            "amount": round(qty * rate, 2), "kind": kind, "formula": formula}


def _paint_packs(litres: float) -> str:
    packs, rem = [], litres
    for size in (20, 10, 4, 1):
        n = int(rem // size)
        if n:
            packs.append(f"{n} x {size} L")
            rem -= n * size
    return " + ".join(packs) or "0 L"


def quantities(material: dict, area: float, length: float, height: float, runs: int, rates: dict) -> list[dict]:
    """Quantity + cost lines for one (material, colour) group."""
    p = material.get("params", {})
    rk = material["rates"]
    w = p.get("wastage", 0)
    calc = material["calc"]
    lines = []
    if calc == "paint":
        eff = area * (1 + w)
        litres = _ceil(eff * p["coats"] / p["coverage_sqft_per_l"])
        primer = _ceil(eff / p["primer_coverage_sqft_per_l"])
        lines.append(_line("Paint", litres, "L", rates, rk["paint"], "material",
                           f"{area:.0f} sq ft x (1+{w:.0%} wastage) x {p['coats']} coats / {p['coverage_sqft_per_l']} sq ft per L"
                           f" = {litres:.0f} L (buy {_paint_packs(litres)})"))
        lines.append(_line("Primer", primer, "L", rates, rk["primer"], "material",
                           f"{eff:.0f} sq ft / {p['primer_coverage_sqft_per_l']} sq ft per L, 1 coat"))
        lines.append(_line("Labour", area, "sq ft", rates, rk["labour"], "labour", "Net surface area"))
    elif calc == "texture":
        eff = area * (1 + w)
        kg = _ceil(eff * p["kg_per_sqft"])
        primer = _ceil(eff / p["primer_coverage_sqft_per_l"])
        lines.append(_line("Texture coating", kg, "kg", rates, rk["material"], "material",
                           f"{area:.0f} sq ft x (1+{w:.0%}) x {p['kg_per_sqft']} kg/sq ft"))
        lines.append(_line("Primer", primer, "L", rates, rk["primer"], "material",
                           f"{eff:.0f} sq ft / {p['primer_coverage_sqft_per_l']} sq ft per L"))
        lines.append(_line("Labour", area, "sq ft", rates, rk["labour"], "labour", "Net surface area"))
    elif calc == "area":
        sqft = _ceil(area * (1 + w))
        bags = _ceil(area / p["adhesive_sqft_per_bag"])
        lines.append(_line(material["name"], sqft, "sq ft", rates, rk["material"], "material",
                           f"{area:.0f} sq ft x (1+{w:.0%} cutting wastage)"))
        lines.append(_line("Adhesive", bags, "bags", rates, rk["adhesive"], "material",
                           f"{area:.0f} sq ft / {p['adhesive_sqft_per_bag']} sq ft per 20 kg bag"))
        lines.append(_line("Labour", area, "sq ft", rates, rk["labour"], "labour", "Net surface area"))
    elif calc == "tiles":
        tile_area = p["tile_w_ft"] * p["tile_h_ft"]
        count = _ceil(area * (1 + w) / tile_area)
        boxes = _ceil(count / p["tiles_per_box"])
        bought = boxes * p["tiles_per_box"] * tile_area
        bags = _ceil(area / p["adhesive_sqft_per_bag"])
        grout = _ceil(area * p["grout_kg_per_sqft"])
        lines.append(_line(f"Tiles ({count:.0f} pcs, {boxes:.0f} boxes of {p['tiles_per_box']})", bought, "sq ft", rates,
                           rk["material"], "material",
                           f"{area:.0f} sq ft x (1+{w:.0%}) / {tile_area:g} sq ft per tile = {count:.0f} tiles, "
                           f"rounded to full boxes"))
        lines.append(_line("Adhesive", bags, "bags", rates, rk["adhesive"], "material",
                           f"{area:.0f} sq ft / {p['adhesive_sqft_per_bag']} sq ft per bag"))
        lines.append(_line("Grout", grout, "kg", rates, rk["grout"], "material",
                           f"{area:.0f} sq ft x {p['grout_kg_per_sqft']} kg/sq ft"))
        lines.append(_line("Labour", area, "sq ft", rates, rk["labour"], "labour", "Net surface area"))
    elif calc == "sheets":
        sheet_area = p["sheet_w_ft"] * p["sheet_h_ft"]
        sheets = _ceil(area * (1 + w) / sheet_area)
        lines.append(_line(f"Sheets {p['sheet_w_ft']}x{p['sheet_h_ft']} ft", sheets, "sheets", rates, rk["material"],
                           "material", f"{area:.0f} sq ft x (1+{w:.0%}) / {sheet_area:g} sq ft per sheet"))
        lines.append(_line("Sub-frame", area, "sq ft", rates, rk["framing"], "material", "Net surface area"))
        lines.append(_line("Labour", area, "sq ft", rates, rk["labour"], "labour", "Net surface area"))
    elif calc == "railing_glass":
        rail_h = height if 2.5 <= height <= 5.0 else p["height_ft"]
        glass = _ceil(length * rail_h * (1 + w))
        rail = _ceil(length * (1 + w))
        spigots = _ceil(length / p["spigot_spacing_ft"]) + runs
        lines.append(_line("Toughened glass", glass, "sq ft", rates, rk["glass"], "material",
                           f"{length:.1f} rft x {rail_h:.1f} ft high x (1+{w:.0%})"))
        lines.append(_line("SS handrail", rail, "rft", rates, rk["handrail"], "material", f"{length:.1f} rft x (1+{w:.0%})"))
        lines.append(_line("Spigots / clamps", spigots, "pcs", rates, rk["spigot"], "material",
                           f"{length:.1f} rft / {p['spigot_spacing_ft']} ft spacing + 1 per run ({runs} runs)"))
        lines.append(_line("Labour", length, "rft", rates, rk["labour"], "labour", "Running length"))
    elif calc == "railing_linear":
        rft = _ceil(length * (1 + w))
        lines.append(_line(material["name"], rft, "rft", rates, rk["material"], "material",
                           f"{length:.1f} rft x (1+{w:.0%}); standard {p['height_ft']} ft height"))
        lines.append(_line("Labour", length, "rft", rates, rk["labour"], "labour", "Running length"))
    return lines


def estimate(project: dict, design_id: str | None = None, scene_loader=None) -> dict:
    """``scene_loader(view) -> map or None`` supplies each photo's AI scene map
    (see geometry.measure_view). Photos with ``include: false`` (e.g. extra
    frames of the same video) are shown but not counted."""
    designs = project.get("designs") or []
    design = next((d for d in designs if d["id"] == design_id), designs[0] if designs else None)
    rates = merged_rates(project.get("rates"))
    settings = {**DEFAULT_SETTINGS, **(project.get("settings") or {})}
    assignments = (design or {}).get("assignments", {})

    regions_out, warnings = [], []
    advice: "OrderedDict[tuple, dict]" = OrderedDict()
    groups: "OrderedDict[tuple, dict]" = OrderedDict()
    worst_uncertainty = 0.0
    for view in project.get("views") or []:
        meas = measure_view(view, scene_loader(view) if scene_loader else None)
        scale = meas["scale"]
        view_counted = view.get("include", True) is not False
        view_has_costed = False
        for region in view.get("regions") or []:
            m = meas["regions"][region["id"]]
            a = assignments.get(region["id"]) or {}
            material = MATERIALS_BY_ID.get(a.get("material_id"))
            rinfo = REGION_TYPES.get(region.get("type"), REGION_TYPES["other"])
            row = {
                "view_id": view["id"], "view_name": view.get("name"), "region_id": region["id"],
                "label": region.get("label") or rinfo["label"], "type": region.get("type"),
                "area_sqft": m["area_sqft"], "measured_area_sqft": m["measured_area_sqft"], "sides": m["sides"],
                "length_ft": m["length_ft"], "height_ft": m["height_ft"], "overridden": m["overridden"],
                "include": m["include"] and view_counted, "view_counted": view_counted,
                "material_id": material["id"] if material else None,
                "material_name": material["name"] if material else "Keep original",
                "color": a.get("color") or (material["default_color"] if material else None),
            }
            row["advice"] = suitability_notes(material["id"], region.get("type"), row["color"]) if material else []
            regions_out.append(row)
            if not material or not row["include"]:
                continue
            for note in row["advice"]:
                k = (material["id"], note["text"])
                entry = advice.setdefault(k, {"level": note["level"], "text": note["text"],
                                              "material_name": material["name"], "regions": []})
                entry["regions"].append(row["label"])
            key = (material["id"], row["color"])
            g = groups.setdefault(key, {"material": material, "color": row["color"], "area": 0.0,
                                        "length": 0.0, "heights": [], "runs": 0, "regions": []})
            g["area"] += m["area_sqft"]
            g["length"] += m["length_ft"]
            g["heights"].append(m["height_ft"])
            g["runs"] += 1
            g["regions"].append(row["label"])
            view_has_costed = True
        if view_has_costed:
            worst_uncertainty = max(worst_uncertainty, SCALE_UNCERTAINTY.get(scale["source"], 0.5))
            if scale["source"] != "user":
                warnings.append(f"{view.get('name', 'View')}: {scale['note']}")

    items, categories = [], OrderedDict()
    for (mid, color), g in groups.items():
        mat = g["material"]
        height = sorted(g["heights"])[len(g["heights"]) // 2] if g["heights"] else 0
        lines = quantities(mat, g["area"], g["length"], height, g["runs"], rates)
        mcost = sum(l["amount"] for l in lines if l["kind"] == "material")
        lcost = sum(l["amount"] for l in lines if l["kind"] == "labour")
        linear = mat["calc"].startswith("railing")
        items.append({
            "material_id": mid, "material_name": mat["name"], "category": mat["category"], "color": color,
            "basis": {"area_sqft": round(g["area"], 1), "length_ft": round(g["length"], 1), "linear": linear},
            "regions": g["regions"], "lines": lines,
            "material_cost": round(mcost, 2), "labour_cost": round(lcost, 2), "total": round(mcost + lcost, 2),
            "durability": mat["durability"], "maintenance": mat["maintenance"],
        })
        c = categories.setdefault(mat["category"], {"category": mat["category"], "material_cost": 0.0,
                                                    "labour_cost": 0.0, "total": 0.0})
        c["material_cost"] += mcost
        c["labour_cost"] += lcost
        c["total"] += mcost + lcost

    material_total = sum(i["material_cost"] for i in items)
    labour_total = sum(i["labour_cost"] for i in items)
    subtotal = material_total + labour_total
    contingency = subtotal * settings["contingency_pct"] / 100
    tax = (subtotal + contingency) * settings["tax_pct"] / 100
    grand = subtotal + contingency + tax
    return {
        "currency": CURRENCY,
        "design_id": design["id"] if design else None,
        "design_name": design["name"] if design else None,
        "regions": regions_out,
        "items": items,
        "categories": [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in c.items()} for c in categories.values()],
        "summary": {
            "material_total": round(material_total, 2), "labour_total": round(labour_total, 2),
            "subtotal": round(subtotal, 2),
            "contingency_pct": settings["contingency_pct"], "contingency": round(contingency, 2),
            "tax_pct": settings["tax_pct"], "tax": round(tax, 2),
            "grand_total": round(grand, 2),
            "uncertainty_pct": round(worst_uncertainty * 100),
            "range_low": round(grand * (1 - worst_uncertainty), -2),
            "range_high": round(grand * (1 + worst_uncertainty), -2),
        },
        "rates": rates,
        "warnings": warnings,
        "advice": sorted(advice.values(), key=lambda a: a["level"] != "caution"),
    }


def material_guide(rate_overrides: dict | None = None) -> list[dict]:
    """Side-by-side comparison of every material: installed cost per unit
    (material + labour, incl. wastage, from the same quantity models and the
    project's rates), durability, maintenance and where it suits.

    Area materials are priced on 1,000 sq ft and railings on 100 running ft
    (3.5 ft high), so purchasable-unit rounding doesn't distort the unit cost.
    """
    rates = merged_rates(rate_overrides)
    out = []
    for m in MATERIALS:
        linear = m["calc"].startswith("railing")
        if linear:
            lines = quantities(m, 0, 100, 3.5, 1, rates)
            per, unit = 100, "running ft"
        else:
            lines = quantities(m, 1000, 0, 0, 1, rates)
            per, unit = 1000, "sq ft"
        mat = sum(l["amount"] for l in lines if l["kind"] == "material") / per
        lab = sum(l["amount"] for l in lines if l["kind"] == "labour") / per
        out.append({
            "material_id": m["id"], "name": m["name"], "category": m["category"], "unit": unit,
            "material_per_unit": round(mat, 1), "labour_per_unit": round(lab, 1),
            "installed_per_unit": round(mat + lab, 1),
            "durability": m["durability"], "maintenance": m["maintenance"], "notes": m["notes"],
            "applies_to": m["applies_to"],
        })
    return out
