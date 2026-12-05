"""Downloadable PDF report - a discussion document for contractors.

Contents: before/after images per view, selected materials (with durability
and maintenance notes), surface measurements, quantity calculations with the
formula behind each number, cost breakdown by category, rates used, and the
assumptions / limitations of the estimate.
"""
from __future__ import annotations

import io
import time

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor("#1f2933")
MUTED = colors.HexColor("#616e7c")
RULE = colors.HexColor("#d9dee3")
ACCENT = colors.HexColor("#1f5f8b")
ZEBRA = colors.HexColor("#f5f7f9")


def money(x: float, symbol: str = "Rs.") -> str:
    """Indian digit grouping: 12,34,567."""
    neg = x < 0
    n = int(round(abs(x)))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return f"{'-' if neg else ''}{symbol} {s}"


def _styles():
    ss = getSampleStyleSheet()
    base = ParagraphStyle("base", parent=ss["Normal"], fontName="Helvetica", fontSize=9, leading=12, textColor=INK)
    return {
        "title": ParagraphStyle("title", parent=base, fontName="Helvetica-Bold", fontSize=18, leading=22),
        "h2": ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=12.5, leading=16,
                             spaceBefore=10, spaceAfter=6, textColor=ACCENT),
        "h3": ParagraphStyle("h3", parent=base, fontName="Helvetica-Bold", fontSize=10, leading=13, spaceBefore=6, spaceAfter=3),
        "body": base,
        "small": ParagraphStyle("small", parent=base, fontSize=7.5, leading=10, textColor=MUTED),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8, leading=10),
        "cellr": ParagraphStyle("cellr", parent=base, fontSize=8, leading=10, alignment=2),
        "cellb": ParagraphStyle("cellb", parent=base, fontSize=8, leading=10, fontName="Helvetica-Bold"),
    }


def _table(rows, widths, header=True, align_right_from=None, bold_last=False):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("FONT", (0, 0), (-1, -1), "Helvetica", 8),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header:
        style += [("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
                  ("LINEBELOW", (0, 0), (-1, 0), 0.8, INK)]
        for i in range(1, len(rows)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
    if align_right_from is not None:
        style.append(("ALIGN", (align_right_from, 0), (-1, -1), "RIGHT"))
    if bold_last:
        style += [("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9), ("LINEABOVE", (0, -1), (-1, -1), 0.8, INK)]
    t.setStyle(TableStyle(style))
    return t


def _img(path, max_w, max_h):
    from PIL import Image as PILImage
    with PILImage.open(path) as im:
        w, h = im.size
    s = min(max_w / w, max_h / h)
    return Image(str(path), width=w * s, height=h * s)


def _swatch(hex_color):
    t = Table([[""]], colWidths=[8], rowHeights=[8])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(hex_color or "#cccccc")),
                           ("BOX", (0, 0), (-1, -1), 0.3, MUTED)]))
    return t


def build_report(project: dict, est: dict, view_images: list[tuple[str, str, str]],
                 designs: list[dict] | None = None) -> bytes:
    st = _styles()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"Renovation estimate - {project.get('name')}")
    W = A4[0] - 32 * mm
    s = est["summary"]
    story = []

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(16 * mm, 9 * mm, f"FacadeIQ  |  {project.get('name')} - {est.get('design_name')}  |  "
                                           "Advisory estimate, not a quotation")
        canvas.drawRightString(A4[0] - 16 * mm, 9 * mm, f"Page {d.page}")
        canvas.restoreState()

    story.append(Paragraph("Exterior Renovation Plan &amp; Cost Estimate", st["title"]))
    story.append(Spacer(1, 3))
    story.append(Paragraph(f"Project: <b>{project.get('name')}</b> &nbsp;&nbsp; Design: <b>{est.get('design_name')}</b> "
                           f"&nbsp;&nbsp; Date: {time.strftime('%d %b %Y')}", st["body"]))
    story.append(Spacer(1, 8))

    # Headline numbers
    head = [["Estimated total (incl. contingency & tax)", "Likely range", "Materials", "Labour"],
            [money(s["grand_total"]),
             f"{money(s['range_low'])} - {money(s['range_high'])}",
             money(s["material_total"]), money(s["labour_total"])]]
    t = Table(head, colWidths=[W * 0.30, W * 0.34, W * 0.18, W * 0.18])
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, 0), "Helvetica", 7.5), ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
        ("FONT", (0, 1), (-1, 1), "Helvetica-Bold", 12), ("TEXTCOLOR", (0, 1), (0, 1), ACCENT),
        ("FONT", (1, 1), (1, 1), "Helvetica-Bold", 10),
        ("BOX", (0, 0), (-1, -1), 0.6, RULE), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(t)
    story.append(Paragraph(f"Range reflects measurement uncertainty of about +/-{s['uncertainty_pct']}% "
                           "(depends on how each photo was calibrated).", st["small"]))

    # Before / after
    story.append(Paragraph("Before and after", st["h2"]))
    for name, original, render in view_images:
        half = (W - 6 * mm) / 2
        row = Table([[_img(original, half, 95 * mm), _img(render, half, 95 * mm)],
                     [Paragraph(f"{name} - original", st["small"]), Paragraph(f"{name} - redesigned", st["small"])]],
                    colWidths=[half + 3 * mm, half + 3 * mm])
        row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        story.append(KeepTogether([row, Spacer(1, 6)]))

    # Selected materials
    story.append(Paragraph("Selected materials", st["h2"]))
    rows = [["", "Material", "Applied to", "Durability", "Maintenance"]]
    for it in est["items"]:
        rows.append([_swatch(it["color"]), Paragraph(f"<b>{it['material_name']}</b><br/>{it['color']}", st["cell"]),
                     Paragraph(", ".join(it["regions"]), st["cell"]), Paragraph(it["durability"], st["cell"]),
                     Paragraph(it["maintenance"], st["cell"])])
    if len(rows) == 1:
        rows.append(["", "No materials selected", "", "", ""])
    story.append(_table(rows, [12, W * 0.24, W * 0.26, W * 0.16, W * 0.34 - 12]))

    # Surfaces
    story.append(Paragraph("Surface measurements", st["h2"]))
    rows = [["View", "Surface", "Type", "Area (sq ft)", "Area (m²)", "Run (ft)", "Sides", "Finish"]]
    for r in est["regions"]:
        if r["type"] in ("window", "door") and not r["material_id"]:
            continue
        area = f"{r['area_sqft']:,.1f}" + (" *" if r["overridden"] else "")
        rows.append([Paragraph(r["view_name"] or "", st["cell"]), Paragraph(r["label"], st["cell"]), r["type"], area,
                     f"{r['area_sqft'] * 0.092903:,.1f}", f"{r['length_ft']:,.1f}", f"{r['sides']:g}",
                     Paragraph(r["material_name"] + ("" if r["include"] else " (excluded)"), st["cell"])])
    story.append(_table(rows, [W * 0.13, W * 0.18, W * 0.09, W * 0.11, W * 0.1, W * 0.09, W * 0.06, W * 0.24],
                        align_right_from=3))
    story.append(Paragraph("Areas are net of windows, doors and railings in front of them. * = area entered manually. "
                           "Sides = number of faces finished (e.g. 3 for a pillar attached to a wall).", st["small"]))

    # Quantities and costs per material
    story.append(Paragraph("Quantity calculation and cost by material", st["h2"]))
    for it in est["items"]:
        b = it["basis"]
        basis = f"{b['length_ft']:,.1f} running ft" if b["linear"] else f"{b['area_sqft']:,.1f} sq ft net area"
        rows = [["Item", "Calculation", "Qty", "Rate", "Amount"]]
        for l in it["lines"]:
            rows.append([Paragraph(l["item"], st["cell"]), Paragraph(l["formula"], st["cell"]),
                         f"{l['qty']:,.1f} {l['unit']}", money(l["rate"]), money(l["amount"])])
        rows.append(["Subtotal", "", "", "", money(it["total"])])
        story.append(KeepTogether([
            Paragraph(f"{it['material_name']} <font color='#616e7c'>({it['color']}) - {basis}</font>", st["h3"]),
            _table(rows, [W * 0.2, W * 0.42, W * 0.13, W * 0.11, W * 0.14], align_right_from=2, bold_last=True),
        ]))

    # Category summary
    rows = [["Category", "Material", "Labour", "Total"]]
    for c in est["categories"]:
        rows.append([c["category"], money(c["material_cost"]), money(c["labour_cost"]), money(c["total"])])
    rows.append(["Subtotal", money(s["material_total"]), money(s["labour_total"]), money(s["subtotal"])])
    rows.append([f"Contingency ({s['contingency_pct']:g}%)", "", "", money(s["contingency"])])
    rows.append([f"GST / taxes ({s['tax_pct']:g}%)", "", "", money(s["tax"])])
    rows.append(["Grand total", "", "", money(s["grand_total"])])
    story.append(KeepTogether([Paragraph("Cost summary", st["h2"]),
                               _table(rows, [W * 0.4, W * 0.2, W * 0.2, W * 0.2], align_right_from=1, bold_last=True)]))

    # Other designs the homeowner considered - useful when discussing options
    if designs and len(designs) > 1:
        rows = [["Design", "Materials", "Labour", "Grand total", "Likely range"]]
        for dsg in designs:
            name = dsg["name"] + ("  (this report)" if dsg.get("selected") else "")
            rows.append([Paragraph(f"<b>{name}</b>" if dsg.get("selected") else name, st["cell"]),
                         money(dsg["material_total"]), money(dsg["labour_total"]), money(dsg["grand_total"]),
                         f"{money(dsg['range_low'])} - {money(dsg['range_high'])}"])
        story.append(KeepTogether([
            Paragraph("Designs considered", st["h2"]),
            _table(rows, [W * 0.28, W * 0.15, W * 0.15, W * 0.16, W * 0.26], align_right_from=1),
        ]))

    # Suitability advice: does each material suit where it is used?
    if est.get("advice"):
        rows = [["", "Material", "Where", "Advice"]]
        for a in est["advice"]:
            rows.append([Paragraph("<b>!</b>" if a["level"] == "caution" else "i", st["cell"]),
                         Paragraph(a["material_name"], st["cell"]),
                         Paragraph(", ".join(a["regions"]), st["cell"]), Paragraph(a["text"], st["cell"])])
        story.append(KeepTogether([
            Paragraph("Suitability advice", st["h2"]),
            _table(rows, [W * 0.04, W * 0.22, W * 0.22, W * 0.52]),
            Paragraph("! = check before you build, i = good practice to discuss with your contractor.", st["small"]),
        ]))

    # Rates used
    used = sorted({l["rate_key"] for it in est["items"] for l in it["lines"]})
    if used:
        story.append(Paragraph("Rates used", st["h2"]))
        rows = [["Item", "Unit", "Rate"]]
        for k in used:
            r = est["rates"][k]
            rows.append([r["label"], r["unit"], money(r["value"])])
        story.append(_table(rows, [W * 0.55, W * 0.2, W * 0.25], align_right_from=2))

    # Notes
    story.append(Paragraph("Assumptions and limitations", st["h2"]))
    notes = [
        "This is an advisory pre-construction estimate generated from photographs. It is not a quotation and not legally binding.",
        "Areas are measured from the photo using a reference length; surfaces not visible in any photo are not included.",
        ("Perspective was corrected using the marked wall corners, so surfaces are measured as if seen straight-on."
         if all(v.get("plane") for v in project.get("views", [])) else
         "Photos without marked wall corners are measured as if taken straight-on; for angled photos, far "
         "surfaces are under-measured and near ones over-measured."),
        "Wastage, coverage and labour norms are typical values; site conditions (plaster repair, scaffolding height, access) can change cost.",
        "Scaffolding, debris removal, surface repair and structural work are excluded unless added as separate items.",
    ] + est.get("warnings", [])
    for n in notes:
        story.append(Paragraph(f"- {n}", st["body"]))

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
