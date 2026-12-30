"""Build the comprehensive, shareable TOYO Maker master handoff (DOCX -> PDF).

Run with the bundled Python (python-docx/Pillow), then convert with the office
document_convert tool:
  <bundled python> tests/build_toyo_master_report.py
  document_convert(input=...docx, format="pdf")
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from PIL import Image, ImageOps
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deliverables" / "toyo-maker"
DOCX = OUT / "TOYO-Maker-Master-Handoff-2026-12-30.docx"
PDF = DOCX.with_suffix(".pdf")
ASSETS = ROOT / "runtime" / "master-report-assets"

INK = "13212D"; SOFT = "405564"; MUTED = "617381"; PAPER = "F4F1E9"; WHITE = "FFFFFF"
GOLD = "FFC857"; MINT = "72D6B7"; BLUE = "8FD4EE"; CORAL = "FFB19C"
NAVY_LINE = "D9E0DE"; LIGHT_ROW = "F4F7F4"; WARM_ROW = "FFF8E6"; RED_ROW = "FFF0ED"; GREEN_ROW = "EAF6EF"
SANS = "Segoe UI"; SERIF = "Georgia"; MONO = "Consolas"


def rgb(hexvalue):
    return RGBColor.from_string(hexvalue)


def set_cell_shading(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    for old in tcPr.findall(qn("w:shd")):
        tcPr.remove(old)
    shd = OxmlElement("w:shd"); shd.set(qn("w:fill"), fill); shd.set(qn("w:val"), "clear"); tcPr.append(shd)


def set_cell_margins(cell, top=80, start=100, bottom=80, end=100):
    tc = cell._tc; tcPr = tc.get_or_add_tcPr()
    mar = tcPr.find(qn("w:tcMar"))
    if mar is None:
        mar = OxmlElement("w:tcMar"); tcPr.append(mar)
    for tag, val in (("w:top", top), ("w:start", start), ("w:bottom", bottom), ("w:end", end)):
        el = OxmlElement(tag); el.set(qn("w:w"), str(val)); el.set(qn("w:type"), "dxa"); mar.append(el)


def set_cell_borders(cell, color="D8E1DE", left=None, size=6):
    tcPr = cell._tc.get_or_add_tcPr()
    borders = tcPr.find(qn("w:tcBorders"))
    if borders is None:
        borders = OxmlElement("w:tcBorders"); tcPr.append(borders)
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}")
        if side == "left" and left:
            el.set(qn("w:val"), "single"); el.set(qn("w:sz"), str(left.get("sz", 24))); el.set(qn("w:color"), left.get("color", color))
        else:
            el.set(qn("w:val"), "single"); el.set(qn("w:sz"), str(size)); el.set(qn("w:color"), color)
        borders.append(el)


def set_table_borders(table, color="D8E1DE", size=4):
    tblPr = table._tbl.tblPr
    old = tblPr.find(qn("w:tblBorders"))
    if old is not None: tblPr.remove(old)
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}"); el.set(qn("w:val"), "single"); el.set(qn("w:sz"), str(size)); el.set(qn("w:space"), "0"); el.set(qn("w:color"), color); borders.append(el)
    tblPr.append(borders)


def repeat_header(row):
    trPr = row._tr.get_or_add_trPr(); el = OxmlElement("w:tblHeader"); el.set(qn("w:val"), "true"); trPr.append(el)


def no_split(row):
    trPr = row._tr.get_or_add_trPr(); el = OxmlElement("w:cantSplit"); el.set(qn("w:val"), "true"); trPr.append(el)


def cell_width(cell, inches):
    cell.width = Inches(inches)
    tcPr = cell._tc.get_or_add_tcPr(); tcW = tcPr.find(qn("w:tcW"))
    if tcW is not None: tcW.set(qn("w:w"), str(int(inches * 1440))); tcW.set(qn("w:type"), "dxa")


def format_runs(paragraph, size=9.5, color=INK, font=SANS, bold=False, italic=False):
    for run in paragraph.runs:
        run.font.name = font; run._element.rPr.rFonts.set(qn("w:eastAsia"), font)
        run.font.size = Pt(size); run.font.color.rgb = rgb(color); run.bold = bold; run.italic = italic
    paragraph.paragraph_format.space_after = Pt(2); paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.line_spacing = 1.04


def para(doc, text="", size=9.6, color=INK, bold=False, italic=False, before=0, after=5, align=None, font=SANS, keep=False, line=1.13):
    p = doc.add_paragraph()
    if align is not None: p.alignment = align
    p.paragraph_format.space_before = Pt(before); p.paragraph_format.space_after = Pt(after); p.paragraph_format.line_spacing = line
    if keep: p.paragraph_format.keep_with_next = True
    if text:
        run = p.add_run(text); run.font.name = font; run._element.rPr.rFonts.set(qn("w:eastAsia"), font); run.font.size = Pt(size); run.font.color.rgb = rgb(color); run.bold = bold; run.italic = italic
    return p


def rich(doc, parts, size=9.6, before=0, after=5, line=1.13, left_indent=None):
    """parts = [(text, bold, color)]"""
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(before); p.paragraph_format.space_after = Pt(after); p.paragraph_format.line_spacing = line
    if left_indent is not None: p.paragraph_format.left_indent = Inches(left_indent)
    for text, bold, color in parts:
        r = p.add_run(text); r.font.name = SANS; r._element.rPr.rFonts.set(qn("w:eastAsia"), SANS); r.font.size = Pt(size); r.font.color.rgb = rgb(color); r.bold = bold
    return p


def bottom_border(p, color=GOLD, sz=14):
    pPr = p._p.get_or_add_pPr(); pb = OxmlElement("w:pBdr"); bottom = OxmlElement("w:bottom"); bottom.set(qn("w:val"), "single"); bottom.set(qn("w:sz"), str(sz)); bottom.set(qn("w:space"), "5"); bottom.set(qn("w:color"), color); pb.append(bottom); pPr.append(pb)


def h1(doc, number, title, kicker=None):
    doc.add_page_break()
    if kicker:
        p = para(doc, kicker.upper(), size=8.3, color="176B5B", bold=True, after=2, keep=True); p.paragraph_format.space_before = Pt(2)
    p = doc.add_paragraph(); p.paragraph_format.space_before = Pt(0); p.paragraph_format.space_after = Pt(8); p.paragraph_format.keep_with_next = True
    r = p.add_run(f"{number}   "); r.font.name = SANS; r.font.size = Pt(12); r.font.color.rgb = rgb("B58425"); r.bold = True
    r = p.add_run(title); r.font.name = SERIF; r.font.size = Pt(24); r.font.color.rgb = rgb(INK)
    bottom_border(p, GOLD, 12)
    return p


def h2(doc, title, before=9):
    p = para(doc, title, size=13.2, color=INK, bold=True, font=SERIF, before=before, after=4, keep=True)
    return p


def bullets(doc, items, size=9.4, after=2.3, indent=0.18):
    for item in items:
        if isinstance(item, tuple):
            lead, rest = item
            p = doc.add_paragraph(); p.paragraph_format.left_indent = Inches(indent); p.paragraph_format.first_line_indent = Inches(-.14); p.paragraph_format.space_before = Pt(0); p.paragraph_format.space_after = Pt(after); p.paragraph_format.line_spacing = 1.11
            r = p.add_run("•  "); r.font.name = SANS; r.font.size = Pt(size); r.font.color.rgb = rgb("B58425"); r.bold = True
            r = p.add_run(lead); r.font.name = SANS; r.font.size = Pt(size); r.font.color.rgb = rgb(INK); r.bold = True
            r = p.add_run(rest); r.font.name = SANS; r.font.size = Pt(size); r.font.color.rgb = rgb(SOFT)
        else:
            p = doc.add_paragraph(); p.paragraph_format.left_indent = Inches(indent); p.paragraph_format.first_line_indent = Inches(-.14); p.paragraph_format.space_before = Pt(0); p.paragraph_format.space_after = Pt(after); p.paragraph_format.line_spacing = 1.11
            r = p.add_run("•  "); r.font.name = SANS; r.font.size = Pt(size); r.font.color.rgb = rgb("B58425"); r.bold = True
            r = p.add_run(item); r.font.name = SANS; r.font.size = Pt(size); r.font.color.rgb = rgb(SOFT)


def callout(doc, title, body, fill="EAF4F0", accent="176B5B", title_color=None):
    table = doc.add_table(rows=1, cols=1); table.alignment = WD_TABLE_ALIGNMENT.CENTER; table.autofit = False
    cell = table.cell(0, 0); cell_width(cell, 6.82); set_cell_shading(cell, fill); set_cell_borders(cell, fill, left={"sz": 28, "color": accent}, size=2); set_cell_margins(cell, 110, 150, 110, 150)
    p = cell.paragraphs[0]; p.paragraph_format.space_after = Pt(2)
    if title:
        r = p.add_run(title + "  "); r.font.name = SANS; r.font.size = Pt(9.3); r.bold = True; r.font.color.rgb = rgb(title_color or accent)
    r = p.add_run(body); r.font.name = SANS; r.font.size = Pt(9.3); r.font.color.rgb = rgb(SOFT)
    p.paragraph_format.line_spacing = 1.12
    para(doc, "", after=2, size=2)
    return table


def add_table(doc, headers, rows, widths, size=8.4, header_fill=INK, header_color=WHITE, alt=True, row_fills=None, bold_first=False, align_center_cols=()):
    table = doc.add_table(rows=1, cols=len(headers)); table.alignment = WD_TABLE_ALIGNMENT.CENTER; table.autofit = False
    set_table_borders(table)
    header = table.rows[0]; repeat_header(header)
    for i, text in enumerate(headers):
        c = header.cells[i]; cell_width(c, widths[i]); set_cell_shading(c, header_fill); set_cell_margins(c, 75, 80, 75, 80)
        c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = c.paragraphs[0]; p.paragraph_format.space_after = Pt(0); p.paragraph_format.line_spacing = 1.0
        r = p.add_run(str(text)); r.font.name = SANS; r.font.size = Pt(size); r.font.color.rgb = rgb(header_color); r.bold = True
    for ri, row in enumerate(rows):
        cells = table.add_row().cells; no_split(table.rows[-1])
        fill = None
        if row_fills and ri < len(row_fills) and row_fills[ri]: fill = row_fills[ri]
        elif alt and ri % 2 == 1: fill = LIGHT_ROW
        for ci, text in enumerate(row):
            c = cells[ci]; cell_width(c, widths[ci]); set_cell_margins(c, 64, 80, 64, 80); c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if fill: set_cell_shading(c, fill)
            p = c.paragraphs[0]; p.paragraph_format.space_after = Pt(0); p.paragraph_format.space_before = Pt(0); p.paragraph_format.line_spacing = 1.03
            if ci in align_center_cols: p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(str(text)); r.font.name = SANS; r.font.size = Pt(size); r.font.color.rgb = rgb(INK if ci == 0 else SOFT); r.bold = bool(bold_first and ci == 0)
    para(doc, "", after=3, size=2)
    return table


def figure(doc, path, width, caption, max_height=None):
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER; p.paragraph_format.space_before = Pt(3); p.paragraph_format.space_after = Pt(2); p.paragraph_format.keep_with_next = True
    run = p.add_run(); run.add_picture(str(path), width=Inches(width))
    cap = para(doc, caption, size=8.1, color=MUTED, italic=True, after=7, align=WD_ALIGN_PARAGRAPH.CENTER, line=1.05)
    return p


def add_field(paragraph, field):
    run = paragraph.add_run(); fldChar = OxmlElement("w:fldChar"); fldChar.set(qn("w:fldCharType"), "begin"); instr = OxmlElement("w:instrText"); instr.set(qn("xml:space"), "preserve"); instr.text = field; fldEnd = OxmlElement("w:fldChar"); fldEnd.set(qn("w:fldCharType"), "end"); run._r.append(fldChar); run._r.append(instr); run._r.append(fldEnd); run.font.name = SANS; run.font.size = Pt(7.5); run.font.color.rgb = rgb(MUTED)


def make_asset(src, dst, max_width=1500, quality=88):
    with Image.open(src) as im:
        im = im.convert("RGB")
        if im.width > max_width:
            im = im.resize((max_width, round(im.height * max_width / im.width)), Image.Resampling.LANCZOS)
        im.save(dst, "JPEG", quality=quality, optimize=True, progressive=True)
    return dst


def main():
    ASSETS.mkdir(parents=True, exist_ok=True); OUT.mkdir(parents=True, exist_ok=True)
    package = json.loads((OUT / "TOYO-Maker-browser-proof-manifest.json").read_text(encoding="utf-8"))
    real = json.loads((ROOT / "deliverables/toyo-maker-real-cards/real-card-results.json").read_text(encoding="utf-8"))
    covers = json.loads((ROOT / "runtime/toyo-real-cards/real-cover-results.json").read_text(encoding="utf-8"))
    smoke = json.loads((ROOT / "web/maker-evidence/browser-smoke-result.json").read_text(encoding="utf-8"))
    bfg = real["cards"]["bfg"]; blues = real["cards"]["blues"]; bfa = bfg["audio"]; bla = blues["audio"]; bfi = bfg["icons"]; bli = blues["icons"]
    assert real["liveCardSnapshotUnchanged"] and bfg["status"] == "needs-review" and blues["status"] == "passed"
    static = package["artifacts"]["staticZip"]; review = package["artifacts"]["reviewZip"]
    fig = {
        "overview": make_asset(ROOT / "web/maker-evidence/overview.png", ASSETS / "overview.jpg", 1250),
        "audio": make_asset(ROOT / "web/maker-evidence/audio-prepared.png", ASSETS / "audio.jpg", 1250),
        "bfg_icons": make_asset(ROOT / "deliverables/toyo-maker-real-cards/bfg-browser-icons-sheet.png", ASSETS / "bfg-icons.jpg", 1450, 90),
        "blues_icons": make_asset(ROOT / "deliverables/toyo-maker-real-cards/blues-browser-icons-sheet.png", ASSETS / "blues-icons.jpg", 1450, 90),
        "bfg_review": make_asset(ROOT / "deliverables/toyo-maker-real-cards/bfg-mock-review.png", ASSETS / "bfg-review.jpg", 1000),
        "blues_cover": make_asset(ROOT / "deliverables/toyo-maker-real-cards/blues-browser-cover-proof.jpg", ASSETS / "blues-cover.jpg", 720, 90),
    }

    doc = Document()
    sec = doc.sections[0]; sec.top_margin = Inches(.58); sec.bottom_margin = Inches(.58); sec.left_margin = Inches(.72); sec.right_margin = Inches(.72); sec.header_distance = Inches(.25); sec.footer_distance = Inches(.28)
    sec.different_first_page_header_footer = True
    styles = doc.styles
    normal = styles["Normal"]; normal.font.name = SANS; normal._element.rPr.rFonts.set(qn("w:eastAsia"), SANS); normal.font.size = Pt(9.5); normal.font.color.rgb = rgb(INK)
    normal.paragraph_format.space_after = Pt(5); normal.paragraph_format.line_spacing = 1.1
    props = doc.core_properties; props.title = "TOYO Maker — Master handoff and validation report"; props.author = "Michael Yoto Maker"; props.subject = "Browser-only audiobook preparation, artwork, pixel icons, publishing review and library links"; props.keywords = "TOYO, Yoto, browser-only, validation, handoff"; props.comments = "Version 1.0, 30 December 2026"
    # Header/footer (not on cover)
    hdr = sec.header.paragraphs[0]; hdr.text = ""
    rr = hdr.add_run("TOYO MAKER  /  MASTER HANDOFF"); rr.font.name = SANS; rr.font.size = Pt(7.6); rr.bold = True; rr.font.color.rgb = rgb("176B5B")
    hdr.add_run("\t\t"); rr = hdr.add_run("30 DECEMBER 2026  ·  VERSION 1.0"); rr.font.name = SANS; rr.font.size = Pt(7.4); rr.font.color.rgb = rgb(MUTED)
    ft = sec.footer.paragraphs[0]; ft.text = ""; ft.alignment = WD_ALIGN_PARAGRAPH.LEFT
    rr = ft.add_run("Prepared for the TOYO developer (Optimistic Yack Order)  ·  local review artifacts, no live account data"); rr.font.name = SANS; rr.font.size = Pt(7.2); rr.font.color.rgb = rgb(MUTED)
    ft.add_run("\t\t"); rr = ft.add_run("Page "); rr.font.name = SANS; rr.font.size = Pt(7.5); rr.font.color.rgb = rgb(MUTED); add_field(ft, "PAGE"); rr = ft.add_run(" of "); rr.font.size = Pt(7.5); rr.font.color.rgb = rgb(MUTED); add_field(ft, "NUMPAGES")

    # ---------------- COVER ----------------
    spacer = para(doc, "", size=1, after=6)
    cover = doc.add_table(rows=1, cols=1); cover.alignment = WD_TABLE_ALIGNMENT.CENTER; cover.autofit = False
    c = cover.cell(0, 0); cell_width(c, 6.84); set_cell_shading(c, INK); set_cell_borders(c, INK, size=2); set_cell_margins(c, 440, 380, 420, 380)
    p = c.paragraphs[0]; p.paragraph_format.space_after = Pt(36); r = p.add_run("MICHAEL YOTO MAKER   /   TOYO COLLABORATION"); r.font.name = SANS; r.font.size = Pt(9); r.bold = True; r.font.color.rgb = rgb(GOLD)
    p = c.add_paragraph(); p.paragraph_format.space_after = Pt(0); r = p.add_run("TOYO Maker"); r.font.name = SERIF; r.font.size = Pt(47); r.font.color.rgb = rgb("FFFDF6")
    p = c.add_paragraph(); p.paragraph_format.space_after = Pt(24); r = p.add_run("Master handoff &\nvalidation report"); r.font.name = SERIF; r.font.size = Pt(28); r.font.color.rgb = rgb("FFFDF6")
    p = c.add_paragraph(); p.paragraph_format.space_after = Pt(25); r = p.add_run("Browser-only audiobook preparation, artwork, pixel icons, publishing review and library links"); r.font.name = SANS; r.font.size = Pt(13); r.font.color.rgb = rgb("C5D8DE")
    p = c.add_paragraph(); p.paragraph_format.space_after = Pt(3); r = p.add_run("Prepared for the TOYO developer and the Optimistic Yack Order"); r.font.name = SANS; r.font.size = Pt(10); r.font.color.rgb = rgb("E5EEF1")
    p = c.add_paragraph(); p.paragraph_format.space_after = Pt(32); r = p.add_run("Version 1.0   ·   30 December 2026   ·   Local review build"); r.font.name = SANS; r.font.size = Pt(9); r.font.color.rgb = rgb(GOLD); r.bold = True
    p = c.add_paragraph(); p.paragraph_format.space_after = Pt(1); r = p.add_run("STATUS"); r.font.name = SANS; r.font.size = Pt(8); r.bold = True; r.font.color.rgb = rgb("90AAB5")
    p = c.add_paragraph(); p.paragraph_format.space_after = Pt(0); r = p.add_run("Built and tested locally  ·  live services intentionally not connected  ·  real BFG audio needs review"); r.font.name = SANS; r.font.size = Pt(9); r.font.color.rgb = rgb("FFF2C9")
    para(doc, "", after=10, size=2)
    badges = doc.add_table(rows=1, cols=3); badges.alignment = WD_TABLE_ALIGNMENT.CENTER; badges.autofit = False
    for i, (title, sub, fill, col) in enumerate([("LOCAL BUILD", "Working browser proof", "E8F4EE", "176B5B"), ("REAL-CARD TEST", "Blues passed · BFG needs review", "FFF1D5", "805A12"), ("TOYO-OWNED", "Live OAuth, APIs, hosting, pilot", "EAF1F8", "245B84")]):
        cc = badges.cell(0, i); cell_width(cc, 2.24); set_cell_shading(cc, fill); set_cell_borders(cc, "FFFFFF", size=18); set_cell_margins(cc, 110, 100, 110, 100)
        p = cc.paragraphs[0]; p.paragraph_format.space_after = Pt(2); r = p.add_run(title); r.font.name = SANS; r.font.size = Pt(8.2); r.bold = True; r.font.color.rgb = rgb(col)
        p = cc.add_paragraph(); p.paragraph_format.space_after = Pt(0); r = p.add_run(sub); r.font.name = SANS; r.font.size = Pt(8.2); r.font.color.rgb = rgb(SOFT)
    para(doc, "This report describes a local review build and measured test results. It is not a claim of production deployment, TOYO approval, or live Yoto/library integration. Package/media handling is described inside.", size=8.1, color=MUTED, italic=True, before=10, align=WD_ALIGN_PARAGRAPH.CENTER)

    # ---------------- EXEC SUMMARY ----------------
    doc.add_page_break()
    p = para(doc, "EXECUTIVE SUMMARY", size=8.4, color="176B5B", bold=True, after=2)
    p = para(doc, "What is ready, what passed, and what needs a decision", size=24, color=INK, font=SERIF, after=5); bottom_border(p, GOLD, 12)
    para(doc, "TOYO asked for a version of Michael Yoto Maker that opens from a normal website and lets a member prepare a chaptered audiobook in their own browser, make matching artwork and icons, publish to Yoto, and use read-only connected-library information. This handoff answers that request with a working static browser proof, measured results, and a precise list of work that belongs to TOYO.", size=10.1, after=8)
    callout(doc, "BOTTOM LINE", "The browser-only approach is technically credible on the tested desktop Chrome profile. Sheet Studio, audio preparation, cover design, pixel-icon finishing, confirmation/idempotency logic and simulated library states are built and tested. Live publishing and real library access are not connected. Real narration exposed audio tuning work that must be completed before production acceptance.", "EAF4F0", "176B5B")
    h2(doc, "Status at a glance")
    add_table(doc, ["Area", "Status", "Evidence in one line"], [
        ["Standalone Sheet Studio (M1)", "BUILT · AWAITING REVIEW", "Unchanged static build, original two-sheet sample, automated exports pass; physical 100% print/CR80 check still needs a person with a printer."],
        ["Synthetic browser audio", "PASS ON NAMED PROFILE", "Nine measured scenarios; eight-hour synthetic book →16×1800 s tracks in 183.83 s; outputs independently verified."],
        ["Real BFG audiobook", "COMPLETED · NEEDS REVIEW", "24 real chapters re-encoded in 303.67 s; all durations/hashes/tags valid; 2 tracks exceeded provisional −1.5 dBFS true-peak margin; limiter heavy."],
        ["Real Blues soundtrack", "PASS", "18 real tracks in 20.80 s; 2 preserved byte-identical, 16 re-encoded; all measured loudness/peak checks passed."],
        ["Browser pixel icons", "BUILT · TESTED", "New Icon Studio rendered 42 chosen icons from 336 candidates using real chapter illustrations; live icons untouched."],
        ["Publish / account flow", "LOCAL MOCK ONLY", "Confirmation, idempotency, retry/reconcile and account-switch protection tested; no real Yoto OAuth, upload or publish call exists."],
        ["Connected libraries", "SIMULATED ONLY", "All six requested states and explicit placeholder links implemented; no real availability, provider token or borrowed audio."],
        ["CI / deployment / pilot", "DEFINED · NOT DEPLOYED", "Software-only GitHub Actions workflow and static/review packages built locally; no remote CI dispatch, Cloudflare deployment or member pilot performed."],
    ], [1.48, 1.42, 3.92], size=8.15, row_fills=[LIGHT_ROW, GREEN_ROW, WARM_ROW, GREEN_ROW, GREEN_ROW, LIGHT_ROW, LIGHT_ROW, LIGHT_ROW])
    h2(doc, "The three things TOYO should take from this report")
    bullets(doc, [("The browser is a viable compute boundary. ", "No member recording went to GitHub Actions or a server. Workers decoded/encoded locally; output was written to browser-private OPFS; exported songs and icons were verified against recorded hashes."), ("Real content is essential. ", "Pure tones passed an eight-hour stress test, but the real BFG narration revealed two true-peak-margin overshoots and much heavier limiting. That is exactly why the real-card test matters; synthetic success is not production audio acceptance."), ("The remaining work is integration and judgment, not a missing local demo. ", "TOYO owns live accounts/OAuth, upload relay, provider APIs, hosting, budgets, privacy/retention and acceptance. The static build and provider contract are ready for that review.")])
    h2(doc, "Contents")
    contents = [("1", "Brief and response at a glance"), ("2", "What to open and how the pieces fit"), ("3", "Synthetic browser-audio proof"), ("4", "Real-card validation: The BFG and Blues soundtrack"), ("5", "Browser-only pixel icons"), ("6", "Artwork and print outputs"), ("7", "Publishing, accounts and connected libraries"), ("8", "Limits, findings and what is not claimed"), ("9", "Decisions and access TOYO owns"), ("10", "Reproducibility, package integrity and evidence index"), ("A", "Per-track measured results — real cards")]
    for num, title in contents:
        rich(doc, [(f"{num}   ", True, "B58425"), (title, False, INK)], size=9.4, after=2.5)

    # ---------------- 1 BRIEF ----------------
    h1(doc, "1", "Brief and response at a glance", "The ask, mapped to delivered evidence")
    para(doc, "The inbound brief had a deliberately small first request and a larger product goal. The table below keeps those separate and states exactly where each stands.", after=6)
    add_table(doc, ["What TOYO asked for", "What is delivered now", "What remains open"], [
        ["Standalone Sheet Studio served from a folder, with a sample two-sheet .mym project and a print test", "Unchanged M1 static build is included. Original two-sheet sample and automated Letter/A4 PDF/PNG measurements are documented in the M1 report and review bundle.", "TOYO review/acceptance and a physical 100% paper/CR80 measurement by a person with a printer."],
        ["A version that opens from a normal website with only a browser installed", "Static maker/ folder: local audio workspace, Cover Studio, Icon Studio, explicit mocks, relative URLs, no Python/FFmpeg install or extension. Package has no server dependency.", "TOYO chooses mount path/iframe and owns Cloudflare hosting. Only desktop Chrome was measured for long audio."],
        ["Turn a chaptered recording into a Yoto playlist", "Real browser MP3 decode → measure/loudness → gain/limiter → LAME WASM encode → decode-back verification → OPFS/download/ZIP. Eight-hour synthetic plus real BFG and Blues results below.", "BFG audio tuning/listening before production. MP3 input only in this proof; M4A/M4B/WAV/FLAC are not supported yet. TOYO must confirm limits."],
        ["Create matching artwork and icons", "Layered cover editor exports 720×1141 JPEG/PNG. New local pixel finisher generated 336 candidates / 42 chosen 16×16 icons from real chapter illustrations. Print-sheet editor remains available.", "Actual production artwork approval, physical print check, TOYO's permitted artwork/icon catalogue and final Yoto artwork/icon dimensions."],
        ["Publish to Yoto with review and recovery", "Local mock with invented accounts, confirmation bound to a digest, idempotent key, capability refresh, skip-completed retry, lost-response reconciliation and account-switch protection. All tested.", "Real OAuth, server-side tokens, upload route/relay, Yoto test account, live upload/publish spike and live failure/recovery verification."],
        ["Connected libraries: availability, loans, holds, provider links", "Read-only simulated view covers available, borrowed, hold, expired, disconnected and temporarily unavailable. Current sample loan opens a local player placeholder; hold opens title placeholder; borrowed audio import refused.", "Approved Hoopla/OverDrive (or other) API agreement/access, real data adapter, provider link policy and credentials owned by TOYO."],
        ["Compute guidance: Actions vs browser", "Actions workflow is software test/build/package only on synthetic fixtures; audio remains in browser.", "TOYO confirms paid/funded compute for any server-side or generative-GPU work."],
    ], [1.48, 3.16, 2.18], size=8.0)
    h2(doc, "Where extraction is easy — and where browser limits are real")
    bullets(doc, [("Easiest to extract: ", "static UI, sheet/print export, local image compositing, deterministic pixel finishing from illustrations, confirmation/idempotency state machine. They need no desktop filesystem or account secret."), ("Harder: ", "real-speech audio quality, non-MP3 decoders, long-running mobile/battery behavior, and anything needing TOYO/Yoto authentication. Only prepared MP3 was proven for long audio."), ("Not extractable as local-first code: ", "real OAuth/upload and approved library APIs. They require TOYO-owned server routes, credentials, privacy ownership and live test accounts; mock code makes that boundary explicit.")])

    # ---------------- 2 WHAT TO OPEN ----------------
    h1(doc, "2", "What to open and how the pieces fit", "Static review package and architecture boundary")
    h2(doc, "Two files to review")
    add_table(doc, ["Artifact", "Purpose", "Size", "SHA-256"], [
        [static["path"], "Self-contained browser proof. Unzip and serve the folder over HTTP(S); root index.html links to maker/ and sheet-studio/.", f"{static['bytes']:,} B", static["sha256"]],
        [review["path"], "Handoff docs, synthetic evidence gallery, source snapshot, icon/audio tests and packaging script. Contains no real-card media.", f"{review['bytes']:,} B", review["sha256"]],
    ], [1.85, 2.4, .72, 1.85], size=7.5)
    para(doc, "Suggested local check: unzip the static package and serve its parent folder, for example python -m http.server 8787 --directory <folder>, then open /toyo-maker/. No Python/FFmpeg/install is needed by the member using the app; Python is only a convenient static-file server for review. The packaged layout was extracted and opened during the build cycle: its sample converted, Cover Studio's catalogue loaded, and Sheet Studio returned HTTP 200.", size=8.8, after=7)
    figure(doc, fig["overview"], 5.15, "Figure 1. Browser workspace overview — local-first status and the explicit boundary between browser compute, software CI and TOYO-owned live services.", )
    h2(doc, "What is inside the static build")
    add_table(doc, ["Area", "Member-facing capability", "Boundary / truth label"], [
        ["Prepare audio", "Local MP3 selection, plan forecast, chapter titles/order, progress, cancel, verified output, track downloads, portable draft ZIP, resume after tab close.", "Provisional limits; MP3 only; local outputs; no upload."],
        ["Cover Studio", "Original sample, local raster upload, approved sample catalogue seam, text/shapes, drag/crop/zoom, layers, autosave, 720×1141 JPEG/PNG proof, hash registration.", "Provisional master size; own/allowed artwork responsibility; no live artwork write."],
        ["Pixel icons", "Owned illustrations + optional saved desktop recipe suggestions → eight looks per chapter → 16×16 RGBA PNGs, contact sheet, ZIP/manifest/hashes, registered digest.", "Finishes supplied art; not text-to-image generation; new candidates only; no live icon write."],
        ["Print sheets", "Unchanged reviewed M1 Sheet Studio: original sample, editing, print PDF/PNG/JPG export.", "Physical print check pending."],
        ["Publish review", "Invented accounts, versioned review digest, confirmation, progress, recoverable retry/reconcile scenarios.", "Purple SIMULATED PROVIDER notice; mock IDs; never calls Yoto."],
        ["Connected libraries", "Invented records, filters/counts, sample player/title-page placeholders, refusal to import loan audio.", "INVENTED RECORDS notice; no real availability, login, token or audio."],
    ], [1.05, 3.2, 2.57], size=8.05)
    h2(doc, "Architecture / data boundary")
    add_table(doc, ["In the member's browser", "GitHub Actions — software only", "TOYO-owned live services"], [
        ["MP3 decode, loudness, gain/limiting, LAME encoding, decode-back verification, ID3 tags, SHA-256 identity, OPFS media, cover rendering, pixel finishing, mock review.", "Offline unit/structural suites, real-Chrome synthetic smoke, static/review packaging. No member audio, artwork, recordings, secrets or tokens.", "Website/static mount, member sign-in, Yoto OAuth and server-side tokens, controlled upload relay/destination, playlists, D1/R2 records, approved library APIs, budgets/privacy/pilot."],
    ], [2.28, 2.15, 2.39], size=8.1)
    callout(doc, "GOOD NEWS FOR PRIVACY", "The member-facing page made zero external network requests in the automated browser runs. Recordings and real card audio were read locally and written to local browser storage/downloads. The only network server involved in testing was loopback static hosting; no member-derived media went to Actions.", "EAF4F0", "176B5B")

    # ---------------- 3 SYNTHETIC ----------------
    h1(doc, "3", "Synthetic browser-audio proof", "Reproducible stress matrix before real-card testing")
    para(doc, "Original synthetic tones/bursts generated on demand by tests/toyo_audio_fixture.py were used to isolate compute, timing, normalization, ordering and join behavior. They are deterministic and copyright-clean, but they are not speech. Large fixture/output media was later deleted on request; the small JSON reports and this summary remain.", size=9.5, after=6)
    add_table(doc, ["Test case", "Result", "Scale / outcome", "Measured time", "Peak Chrome working set", "What it establishes"], [
        ["10-minute reference", "PASS", "600 s →1×600 s", "15.50 s · 38.7×", "656.5 MiB", "Basic decode/resample/gain/encode/verify path."],
        ["High-crest limiter", "PASS", "32 s →1×32 s; quiet carrier + loud bursts", "3.25 s · 9.8×", "611.7 MiB", "Limiter engaged max 19.86 dB; output app −16.477 LUFS, ffmpeg true peak −2.4."],
        ["One-hour input", "PASS", "3600 s →2×1800 s", "67.61 s · 53.2×", "713.4 MiB", "Long single input crosses desktop 98%-of-hour split rule."],
        ["65-minute unmarked", "PASS", "3900 s →2×1950 s contiguous", "74.44 s · 52.4×", "721.9 MiB", "Automatic split; join phase error 0.001°, amplitude ratio 1.0000."],
        ["Eight-hour synthetic book", "PASS", "8×3600 s →16×1800 s; one card", "183.83 s · 156.7×", "1,694.8 MiB", "Headline compute/memory/responsiveness case; outputs all independently verified."],
        ["Already-compliant pass-through", "PASS", "32 s-like 10-min prepared output → same bytes", "3.70 s · 8.6×", "636.9 MiB", "Byte-identical SHA-256; zero re-encoding; gain 0."],
        ["Resume after tab close", "PASS", "8 s retained + 10 min pending", "resume 10.454 s", "669.2 MiB", "Reopened paused; SHA-256 matched reselected source; completed track not redone."],
        ["Cancel + cleanup", "PASS", "partial 523,352 B present before cancel", "~242 ms to cancelled state", "—", "Zero workers/running false; partial files cleaned to 0 B."],
        ["Low reported storage", "PASS · advisory guard", "test-injected 4 MB reported quota", "UI guard", "—", "Meaningful warning shown and Start disabled; not a physically full-disk test."],
    ], [1.16, .69, 1.49, 1.01, .93, 1.54], size=7.65)
    h2(doc, "Headline eight-hour synthetic result")
    bullets(doc, [("Profile: ", "Windows 11 build 26300, AMD Ryzen 7 2700X (8 cores/16 logical), 31.9 GiB RAM, installed Chrome 159.0.8154.113 automated headlessly; local SSD; up to six module workers."), ("Input/output: ", "460,806,777 bytes of synthetic 48 kHz stereo MP3 →16 mono 44.1 kHz CBR 128 kbps MP3s of exactly 1800.0 s each; actual output 460,822,905 bytes ≈439.48 MiB; grouped as one provisional card."), ("Performance: ", "183.828 s Start→Ready including measurement/encoding/decode-back verification; aggregate 156.7× realtime. Import/probing was a separate 93.72 s. Peak sampled Chrome working-set proxy 1,694.8 MiB across 8 processes; main-thread 50 ms timer max gap 71.4 ms; maximum status poll round trip 18.7 ms."), ("Loudness/peaks: ", "ffmpeg EBU showed −16.5 LUFS on all 22 synthetic encoded outputs (0.1 LU display resolution); app decoded values −16.477 to −16.445. ffmpeg true peaks −13.0 to −12.5 dBFS on ordinary fixtures; high-crest −2.4."), ("Order/verification: ", "Every output hash/size matched after browser download; ID3 title/album/artist/track matched; FFT of decoded audio confirmed chapter frequency order (220,277.18,329.63,392,440,523.25,659.25,783.99 Hz each repeated for two parts).")])
    callout(doc, "IMPORTANT INTERPRETATION", "These tones establish that long-audio computation, buffer discipline, browser storage, ordering and basic DSP can work in the browser. They do not establish speech quality or production acceptance. The later real BFG test deliberately tested that gap and found tuning work.", "FFF6DE", "9A6B10")
    figure(doc, fig["audio"], 5.95, "Figure 2. Synthetic two-chapter sample prepared in the workspace. Actual decoded LUFS/size and verification are shown; nothing was uploaded.")

    # ---------------- 4 REAL CARDS ----------------
    h1(doc, "4", "Real-card validation: The BFG and Blues soundtrack", "Real user audio in the browser-only workspace")
    callout(doc, "SAFETY RESULT", "Existing published-job metadata and all 42 current icon files were snapshotted before/after (46 files total: job.json, manifest.json and icon PNGs). Both jobs were identical afterward. No server.py/Yoto API/OAuth token was used; mock published count stayed 0; zero external browser requests or console errors. All outputs are new local files only.", "EAF4F0", "176B5B")
    h2(doc, "Side-by-side measured results", before=7)
    add_table(doc, ["Measurement", "The BFG — real narration", "Blue’s Big Musical Movie Soundtrack"], [
        ["Verdict", "COMPLETED · NEEDS REVIEW", "PASS"],
        ["Input used locally", "24 existing raw chapter MP3s from the published job; genuine audiobook narration; stereo 44.1 kHz 64 kbps source.", "18 prepared real soundtrack tracks from the published job; mono 44.1 kHz ~128 kbps MP3."],
        ["Plan", "24 tracks ·15,737.652 s (4 h 22 m 17.65 s) · predicted 256,838,461 B ·1 card", "18 tracks ·2,378.590 s (39 m 38.59 s) · predicted 38,818,579 B ·1 card"],
        ["Import/probing", "46.765 s", "7.985 s"],
        ["Start→Ready wall / speed", "303.672 s (5.061 min) ·51.8× realtime", "20.796 s ·114.4× realtime"],
        ["Peak sampled Chrome working set", "1,809.4 MiB (1.77 GiB)", "1,098.7 MiB"],
        ["Main-thread 50 ms timer max gap", "107.2 ms", "88.8 ms"],
        ["Max status-poll round trip", "72.7 ms", "51.4 ms"],
        ["Output / verification", "24 re-encoded, 24 verified ·251,832,069 B actual", "2 preserved byte-identical +16 re-encoded ·38,418,042 B actual"],
        ["App decoded loudness", "−16.677 to −16.533 LUFS", "−16.498 to −15.564 LUFS"],
        ["ffmpeg EBU integrated loudness", "−16.7 to −16.5 LUFS (inside ±1 LU target)", "−16.5 to −15.6 LUFS (inside ±1 LU target)"],
        ["App decoded sample peaks", "−2.29 to −2.011 dBFS", "−2.895 to −1.59 dBFS"],
        ["ffmpeg true peak", "−2.1 to −1.2 dBFS", "−2.9 to −1.5 dBFS"],
        ["Gain / limiter activity", "Gain +6.965 to +14.385 dB; limiter on all 24; max attenuation 16.061 dB", "Gain −0.969 to +1.084 dB; limiter on 13 lightly; max attenuation 1.235 dB"],
        ["Findings", "#18 The Palace true peak −1.2 dBFS and #22 Capture! −1.4 dBFS exceed our provisional −1.5 margin (still below 0 dBFS). Heavy limiting needs listening/tuning.", "None flagged. Real music exercised both preserved and re-encoded paths with small gains and light limiting."],
    ], [1.5, 2.68, 2.64], size=7.85, row_fills=[RED_ROW, None, None, None, None, None, None, None, None, GREEN_ROW, None, None, None, WARM_ROW, None])
    h2(doc, "What to do about the BFG audio findings")
    bullets(doc, [("True peak: ", "Lower the internal encoder/limiter ceiling or add oversampled true-peak control, then rerun on the same 24 chapters. Confirm ffmpeg true peak meets the agreed ceiling. −1.2/−1.4 dBFS are below clipping, but do not claim the provisional −1.5 target passed."), ("Quality: ", "The limiter reached 16.06 dB attenuation on one chapter and every chapter engaged it. Have a listener review headphones/speakers for pumping or softened consonants. Compare against the desktop's verified reference outputs."), ("Do not ship BFG browser renders as replacements yet. ", "The user's live card and desktop icons/audio remain untouched. These are test outputs under ignored runtime storage.")])
    para(doc, "Full per-track values are in Appendix A. Raw machine-readable records with hashes are in deliverables/toyo-maker-real-cards/real-card-results.json on this computer (not in the public/review package).", size=8.4, color=MUTED, italic=True, after=5)
    figure(doc, fig["bfg_review"], 4.35, "Figure 3. Local mock review after real BFG processing: all 24 real tracks and 24 browser-made icon proofs are bound to the review. The cover thumbnail remains the clearly labelled placeholder; provider count stayed 0. No publish was clicked.")

    # ---------------- 5 ICONS ----------------
    h1(doc, "5", "Browser-only pixel icons", "New Icon Studio, real raw illustrations, new local candidates")
    para(doc, "Icon Studio accepts owned PNG/JPEG/WebP illustrations and optional same-folder suggestion metadata. For the real-card test, the selected raw illustration for each saved MYM Icon Lab chapter (512×512) was supplied, with the saved desktop winner's sharpness/palette as a migration suggestion. The browser generated all eight recipes from the pixels; the desktop candidate was used only afterward for comparison.", size=9.4, after=6)
    add_table(doc, ["Card", "Chapters", "Candidates rendered", "Chosen PNGs", "Render time", "ZIP contents / size", "Registered chosen-set digest (prefix)"], [
        ["The BFG", "24", "192 (8 per chapter)", "24 ×16×16 RGBA", "6.687 s", "24 chosen +192 candidate PNGs + README + manifest + contact sheet; 1,626,462 B", bfi["digest"][:24] + "…"],
        ["Blue’s Big Musical Movie Soundtrack", "18", "144 (8 per chapter)", "18 ×16×16 RGBA", "5.188 s", "18 chosen +144 candidate PNGs + README + manifest + contact sheet; 1,323,331 B", bli["digest"][:24] + "…"],
    ], [1.25, .58, .85, .85, .7, 1.72, 1.15], size=7.8)
    h2(doc, "Verification and meaning")
    bullets(doc, [("Validated: ", "For every chapter, ZIP CRC was valid; chosen PNG was mode RGBA 16×16 with transparent rounded corners; exactly eight candidate files existed; manifest SHA-256 matched bytes for chosen and candidate files; chosen-set digest registered in the browser and shown in mock Publish review."), ("Recipes: ", "Soft (32 px palette map →2×2 majority), Balanced (48 px →3×3 majority), Crisp (source-resolution 16-colour block majority), Crisp+ (dark-edge ink reinforcement) × Classic and Vivid palettes. Vivid uses saturation/warmth-weighted median cut plus colour/contrast lift."), ("Honest scope: ", "This is local pixel finishing of supplied art, not a generative illustration model. The JS implementation is an independent approximation, not a bit-exact Python port. It creates candidates for visual review and never writes a live card."), ("Parity comparison: ", "BFG: 0/24 exact RGBA arrays vs the saved desktop winners, mean absolute channel difference 14.41/255 (range 6.15–21.56). Blues: 0/18 exact, mean difference 10.04/255 (range 4.33–25.84). Contact sheets are visually close in motif, palette and clarity, but new outputs.")])
    para(doc, "These real illustrations/icons are user-owned local material. They are displayed here for the requested review report but are NOT part of the public static/review ZIP packages.", size=8.3, color=MUTED, italic=True)
    figure(doc, fig["bfg_icons"], 6.55, "Figure 4. The BFG — 24 chosen icons newly rendered in the browser from the real chapter illustrations. Separate full-resolution PNG/ZIP artifacts are in the local real-card deliverables folder.")
    figure(doc, fig["blues_icons"], 6.55, "Figure 5. Blue’s Big Musical Movie Soundtrack — 18 chosen icons newly rendered in the browser. All 144 candidates and the full manifest/hashes are in the local icons ZIP.")

    # ---------------- 6 ARTWORK PRINT ----------------
    h1(doc, "6", "Artwork and print outputs", "Cover Studio, real-cover finding, unchanged Sheet Studio")
    h2(doc, "Cover Studio")
    para(doc, "The cover editor is a new companion layered canvas tool, not a refactor of the M1 print engine. It supports local raster art, approved sample catalogue placement, text, shapes, drag/crop/zoom, layers, local autosave and clean JPEG/PNG proof export. Synthetic smoke verified a clean 720×1141 JPEG and hash registration.", size=9.4)
    bullets(doc, [("Blue’s soundtrack — clean real proof: ", "Existing local upgraded portrait master already 720×1141 filled the proof. New JPEG 277,874 B; registered hash matched download. See small proof at right/below."), ("The BFG — diagnostic, not an approval proof: ", "The published local job cover.jpg is square 1000×1000 and its lettering is already cut at the edges. Full-bleed portrait crop loses more; fitting whole at zoom 0.631 leaves dark bars and cannot restore missing art. Get a known-good portrait source before printing. Diagnostic saved separately under deliverables/toyo-maker-real-cards/diagnostics/."), ("TOYO decision: ", "Confirm actual final Yoto cover/icon sizes. 720×1141 mirrors MYM desktop proposals, not a TOYO-approved current Yoto spec. The artwork/icon catalogue defaults to original synthetic samples; TOYO supplies its permitted catalogue/CORS/rights.")])
    # small clean proof figure
    figure(doc, fig["blues_cover"], 1.86, "Figure 6. Clean 720×1141 local proof from the existing Blues portrait master. Not uploaded or installed.")
    h2(doc, "Unchanged M1 Sheet Studio")
    bullets(doc, [("Already built: ", "Standalone offline editor with original two-sheet sample, safe untrusted .mym validation, autosave and PDF/PNG/JPG exports. The new maker links beside it; M1 source was not edited by this work."), ("Automated evidence: ", "Existing validator/export tests pass; M1 report and earlier review bundle remain available. PDF geometry/raster sizes were measured automatically."), ("Physical check still outstanding: ", "A reviewer must print Letter/A4 PDFs at 100% / Actual size and compare a physical CR80 card. Automation cannot certify the printer/paper result.")])

    # ---------------- 7 MOCKS ----------------
    h1(doc, "7", "Publishing, accounts and connected libraries", "What is real code, what is only a local simulation")
    callout(doc, "NOT A LIVE YOTO INTEGRATION", "The Publish screen is labelled SIMULATED PROVIDER throughout. Accounts “Lantern House” and “Moss & Maple” are invented. Playlist IDs start mock-; records live only in local storage. No live Yoto OAuth, access token, account, artwork upload, audio upload or playlist was used or changed.", "F1EBFF", "543B94", "543B94")
    h2(doc, "What the publishing state machine actually does")
    bullets(doc, [("Confirmation is explicit and bound: ", "SHA-256 review digest covers destination account, title/author, cover proof name/hash, chapter icon-set digest/count, every track hash/order and card groups. Changing account, artwork/icons, title or content invalidates confirmation."), ("Idempotency: ", "One stable key per reviewed attempt survives failures/reloads. Concurrent Publish calls share one flight. After success, re-confirming identical review returns the same mock playlist."), ("Recovery paths tested: ", "expired capability refreshed and upload resumes; second-track failure keeps track 1 complete and retries only missing tracks; connection drop survives controller reload; lost response after create reconciles by key with no second create; unknown outcome when reconcile is unavailable stays unknown and retries reconcile first; provider unavailable recovers on retry."), ("Account/content changes: ", "Switching accounts revokes confirmation and abandons pending uploads from the old account. Changing reviewed content requires new confirmation and fresh key. No completed track from the old account is reused."), ("Evidence: ", "14 publish/provider offline checks, plus browser smoke through real UI including lost-response and second-track retry. Full detail: docs/TOYO-MAKER-PROVIDER-CONTRACT.md.")])
    h2(doc, "What TOYO must implement on its side")
    add_table(doc, ["Suggested same-origin TOYO route", "Maps to", "Non-negotiable server responsibility"], [
        ["GET /api/toyo-maker/session", "getSession", "Authenticate member; return account status/labels only. Never send long-lived Yoto tokens to browser."],
        ["POST /api/toyo-maker/publishes", "preparePublish", "Validate session/account ownership/review bounds; persist member+key → digest/publish; conflict on mismatched reuse."],
        ["POST …/{key}/uploads/{trackId}", "uploadTrack", "Short-lived capability bound to member/key/account/track/hash; enforce size/hash/quota. Direct browser upload or relay is TOYO's design decision after live spike."],
        ["POST …/{key}/uploads/{trackId}/refresh", "refreshUpload", "Renew only that expired capability for same member/key/track."],
        ["POST …/{key}/commit", "commitPublish", "Verify all uploads complete; create/publish idempotently; persist provider playlist id before responding so lost responses reconcile."],
        ["GET /api/toyo-maker/publishes/{key}", "reconcile", "Look up existing record for member+key; never create a second playlist."],
    ], [1.98, .95, 3.89], size=7.8)
    para(doc, "The current build supplies the client interface, mock and reference state machine, not the live HTTP adapter. A live test account/upload spike must verify Yoto's actual capabilities, scopes, upload acceptance/idempotency and limits before production claims.", size=8.8)
    h2(doc, "Connected libraries — invented data only")
    para(doc, "Nine invented records cover all requested states: 2 available, 2 on loan, 2 holds, and 3 attention states (expired, disconnected, temporarily unavailable). Current sample loans open a local sample-player placeholder; holds/available open a local title placeholder; error/terminal states expose no link. Borrowed audio is never played, captured, proxied or imported; the UI explains refusal. Real Hoopla/Libby/OverDrive access, API terms and live links require TOYO agreement.", size=9.1)

    # ---------------- 8 LIMITS ----------------
    h1(doc, "8", "Limits, findings and what is not claimed", "Read before deciding production readiness")
    add_table(doc, ["Limit / finding", "Measured evidence / detail", "Implication / next owner"], [
        ["BFG true-peak margin", "2/24 encoded tracks: −1.2 and −1.4 dBFS ffmpeg true peak, above provisional −1.5; below 0 dBFS. All 24 app sample peaks ~−2.01 to −2.29.", "MYM/TOYO audio owner: lower internal ceiling/add true-peak control, rerun before production."],
        ["BFG heavy limiting / real-speech quality", "Limiter on 24/24; pre-gain +6.965 to +14.385 dB; max attenuation 16.061 dB on #18.", "Human listening review required; synthetic tones could not reveal this. Tune or use a more faithful loudness/normalization approach."],
        ["Only one long-audio profile measured", "Chrome 159.0.8154.113 on Windows 11, Ryzen 7 2700X/32 GiB, headless automation; one machine.", "No claim for Safari/Firefox/Edge/mobile, battery/headed, other CPUs. TOYO must approve browser/hardware matrix; retest on it."],
        ["Synthetic eight-hour evidence is tone-based", "Deterministic pure tones/bursts, not a speech/listening corpus. Real BFG test added later and exposed findings.", "Retain synthetic compute proof, but use real authorized recordings for quality acceptance."],
        ["Input coverage", "Prepared MP3 only, constant stream format in audio workspace. M4A/M4B/WAV/FLAC not implemented; UI refuses non-MP3.", "If TOYO requires M4A/M4B or mixed-rate inputs, scope and implement decoder/coverage before promising."],
        ["Loudness / DSP are provisional", "Target −16 LUFS ±1 LU provisional. App values about −16.45 on synthetic; encoder trim observed. Streaming BS.1770-style gating + sample-peak look-ahead limiter, not certified true-peak nor bit-exact ffmpeg dynamic loudnorm. Cubic Hermite resampler ~91.7 dB SNR at 997 Hz unit test.", "Confirm target/tolerance/approach. Upgrade true-peak/SRC if production mastering quality required."],
        ["No automatic generative illustration generation in browser", "Icon Studio finishes supplied illustrations via Canvas/typed arrays; no model call or new source painting. Independent JS approximation, not bit-exact Python.", "Member supplies owned raw art; review candidates. If browser generative art is required, that is separate GPU/model/budget scope."],
        ["Real cover source defects", "BFG saved square cover already crops lettering; fit gives bars; diagnosis saved. Blues portrait master makes clean proof.", "Obtain proper BFG artwork; confirm target dimensions/approved catalogue."],
        ["Portable draft export is one-way", "ZIP contains records + uncompressed finished MP3s; automatic re-import not implemented.", "Resume within same browser/OPFS works; restoring from ZIP is future work if promised."],
        ["No physical print/disk/live claims", "Physical printer/CR80 check pending. Low-storage guard tested by injected reported quota, not physical disk exhaustion. No real OAuth/upload/library/pilot/deployment.", "TOYO reviewer/owners decide/run these tests. Do not describe mock as live."],
        ["CI not dispatched / nothing pushed by agent", "Workflow defined, full-SHA actions, read-only token; tests/commands and package script ran locally, synthetic fixture only.", "TOYO or Michael runs workflow on repo/fork; review packages were built locally with hashes recorded."],
    ], [1.42, 3.18, 2.22], size=7.65)

    # ---------------- 9 DECISIONS ----------------
    h1(doc, "9", "Decisions and access TOYO owns", "What is needed to move from reviewed proof to live pilot")
    add_table(doc, ["#", "Decision / input from TOYO", "Why it is needed", "Suggested owner"], [
        ["1", "Accept M1 / request changes; record physical print result.", "M1 was built before this work and awaits formal review.", "TOYO reviewer + Michael"],
        ["2", "Approve overall scope, mount path/iframe, named browser/device/hardware matrix and storage expectations.", "Current evidence is a named proof profile, not a hosted support contract.", "TOYO product/engineering"],
        ["3", "Confirm current Yoto limits: accepted formats, per-track/card duration/bytes/counts, bitrate/loudness, artwork/icon dimensions/formats.", "Current values mirror MYM desktop but are explicitly provisional until confirmed.", "TOYO with Yoto test account"],
        ["4", "Name live integration owner and supply TOYO-owned OAuth/backend, upload relay/direct-upload decision, test account and affordable budgets.", "Browser bundle cannot safely own long-lived tokens; mock proves client logic only.", "TOYO engineering/security"],
        ["5", "Supply permitted artwork/icon catalogue (IDs, metadata, same-origin/CORS-enabled HTTPS assets) and confirm rights.", "Default catalogue is original synthetic sample, not official approved art.", "TOYO content/rights"],
        ["6", "Set privacy, retention/deletion, quotas, telemetry policy, incident/backups, pilot members and final acceptance criteria.", "Local proof only; production member data hosting is TOYO's responsibility.", "TOYO operations/privacy/product"],
        ["7", "Agree audio-quality hold: resolve BFG true-peak/heavy-limiting findings and perform listening QA; decide whether Icon Studio candidates are sufficient or generative illustration is separate paid scope.", "Real test surfaced work synthetic success could not settle.", "MYM + TOYO audio/design reviewers"],
    ], [.28, 2.48, 2.42, 1.4], size=7.85)
    h2(doc, "Recommended sequence")
    steps = [("1", "Review static proof", "TOYO opens the static ZIP, checks Sheet Studio/audio/cover/icons/mock flows and confirms the baseline limits."), ("2", "Resolve audio findings", "Tune true-peak/limiter for real narration; rerun BFG and Blues; conduct listening QA with authorized samples."), ("3", "Approve design/assets", "Confirm cover/icon specs and permitted catalogue; review browser-made icon candidates without installing anything yet."), ("4", "Implement live adapter", "TOYO builds the server boundary from the provider contract using its own OAuth, storage and secrets; run live test-account upload/publish spike."), ("5", "Controlled pilot", "Deploy static assets on TOYO-owned Cloudflare under approved mount; test real members under privacy/retention/support; then acceptance/release.")]
    for num, title, body in steps:
        rich(doc, [(num + "  ", True, "B58425"), (title + " — ", True, INK), (body, False, SOFT)], size=9.1, after=4)

    # ---------------- 10 REPRO EVIDENCE ----------------
    h1(doc, "10", "Reproducibility, package integrity and evidence index", "What was run locally and where the proof lives")
    h2(doc, "Test summary actually run")
    add_table(doc, ["Suite", "Checks", "Coverage"], [
        ["JavaScript offline", "61 checks", "11 shared rules/desktop parity; 10 DSP/hash; 1 ZIP; 6 browser icon recipes; 14 publish/provider state machine; 6 library; plus existing M1 validator/export 13."],
        ["Python offline", "16 checks", "10 Maker structural/security/vendor/licence; 3 desktop audio reference; 3 Yoto chapter-order."],
        ["Real-browser smoke", "27 checks", "Synthetic two-chapter audio convert/download/ZIP; Cover Studio edit/proof; Icon Studio eight recipes/PNG/ZIP/proof; publish lost-response & retry; all library states/links/import refusal; mobile; no external requests/errors."],
        ["Measured browser audio", "9 scenarios", "Ten-minute, high-crest limiter, one-hour, unmarked65min split/join, eight-hour book, pass-through, resume, cancellation cleanup, low-storage guard."],
        ["Real-card local run", "2 cards", "The BFG 24 chapters +24 icons; Blues18 tracks +18 icons; local covers; per-track hashes/LUFS/peaks + per-icon hashes/stats. BFG status needs-review as reported."],
    ], [1.3, .8, 4.72], size=8.25)
    para(doc, "The real-card fixtures depend on the user's private local files and are deliberately not CI inputs. All CI/shared tests use original synthetic data only.", size=8.5, color=MUTED, italic=True)
    h2(doc, "Reproduction entry points (local review checkout)")
    for text in [
        "python tests/toyo_audio_fixture.py full --workdir runtime/toyo-proof",
        "python tests/toyo_audio_browser_proof.py --scenarios all --output runtime/toyo-proof/browser-proof-results.json",
        "python tests/test_toyo_browser_smoke.py --workdir runtime/toyo-browser-smoke",
        "node tests/test_toyo_rules.mjs  ·  test_toyo_dsp.mjs  ·  test_toyo_zip.mjs  ·  test_toyo_icons.mjs  ·  test_toyo_publish.mjs  ·  test_toyo_library.mjs",
        "python tests/test_toyo_maker.py  ·  python tests/package_toyo_maker.py --output deliverables/toyo-maker",
        "Local real cards only: python tests/toyo_real_cards_local.py --cards bfg,blues --workdir runtime/toyo-real-cards",
        "python tests/toyo_real_covers_local.py --workdir runtime/toyo-real-cards",
    ]:
        p = para(doc, text, size=8.2, color=SOFT, font=MONO, after=2.2); p.paragraph_format.left_indent = Inches(.12)
    h2(doc, "Package integrity (final build)")
    add_table(doc, ["Artifact", "Size", "SHA-256"], [
        [static["path"], f"{static['bytes']:,} B", static["sha256"]],
        [review["path"], f"{review['bytes']:,} B", review["sha256"]],
        ["TOYO-Maker-browser-proof-manifest.json", f"{(OUT/'TOYO-Maker-browser-proof-manifest.json').stat().st_size:,} B", __import__("hashlib").sha256((OUT/'TOYO-Maker-browser-proof-manifest.json').read_bytes()).hexdigest()],
    ], [2.18, .72, 3.92], size=7.55)
    para(doc, "SHA256SUMS.txt carries matching values. Static ZIP: 76 entries, 1,311,717 B, largest file 518,744 B (well below 25 MiB), ~2.1 MiB uncompressed. The package excludes runtime media, real-card outputs, private credentials and unrelated desktop data. Review ZIP includes the real-card test report text but no real audio/artwork/ZIPs.", size=8.5)
    h2(doc, "Local real-card artifacts for the user (not in the share packages)")
    add_table(doc, ["Local artifact", "Purpose"], [
        ["deliverables/toyo-maker-real-cards/bfg-browser-icons-sheet.png / .zip", "BFG chosen 24 + all192 candidates manifest/hashes/contact sheet."],
        ["deliverables/toyo-maker-real-cards/blues-browser-icons-sheet.png / .zip", "Blues chosen18 + all144 candidates manifest/hashes/contact sheet."],
        ["…/real-card-results.json, real-cover-results.json, staging-report.json", "Full per-track/icon metrics, hashes, source provenance and snapshot evidence."],
        ["runtime/toyo-real-cards/outputs/bfg/ (24 MP3), outputs/blues/ (18 MP3)", "New browser-produced audio outputs for local verification only; no replacements applied."],
        ["deliverables/toyo-maker-real-cards/blues-browser-cover-proof.jpg", "Clean real portrait-master proof; BFG diagnostic kept separately under diagnostics/."],
    ], [3.25, 3.57], size=8.1)
    h2(doc, "Cleanup / final state")
    bullets(doc, [("Deleted by request: ", "runtime/toyo-proof/eight-hour-book/ (8 synthetic input chapters) and runtime/toyo-proof/outputs/eight-hour-book/ (16 outputs), total 921,629,682 bytes(~879 MiB). Both absent; small JSON measurement reports retained."), ("Live state: ", "No Yoto card/icon/playlist changed; published-job snapshots unchanged; mock published count0. No commit/push/deployment performed by this agent; unrelated pre-existing working-tree edits were left alone.")])
    h2(doc, "Supporting documents")
    add_table(doc, ["Document", "Contents"], [
        ["docs/TOYO-MAKER-STATUS.md", "Plain-language phase status and what is proven/not proven."],
        ["docs/TOYO-MAKER-M2-AUDIO-PROOF.md", "Full synthetic matrix, method, memory/DSP caveats and measurement details."],
        ["docs/TOYO-MAKER-REAL-CARD-TEST.md", "Full local real-card report including BFG findings, icon parity and cover diagnostic."],
        ["docs/TOYO-MAKER-PROVIDER-CONTRACT.md", "Interface, digest schema, state machine, server responsibilities/security."],
        ["docs/TOYO-MAKER-DECISIONS.md", "Working provisional decisions separated from TOYO-owned approvals."],
        ["web/maker/README.md", "Serve/package guide, local data, input/output support and limits."],
        ["web/maker-evidence/", "Synthetic evidence gallery + machine-readable proof/smoke JSON."],
    ], [2.18, 4.64], size=8.15)

    # ---------------- APPENDIX A TRACK TABLES ----------------
    h1(doc, "A", "Appendix A — per-track measured results", "Real-card audio values used for the verdicts")
    h2(doc, "The BFG — 24 real narration chapters", before=3)
    rows = []
    for t in bfa["tracks"]:
        rows.append([str(t["number"]), t["title"], f"{t['size']/1048576:.2f}", f"{t['appLufs']:.3f}", f"{t['ffmpegLufs']:.1f}", f"{t['appPeakDbfs']:.2f}", f"{t['ffmpegTruePeakDbfs']:.1f}", f"{t['maxAttenuationDb']:.2f}"])
    add_table(doc, ["#", "Chapter title", "MiB", "App LUFS", "ffmpeg LUFS", "App peak dBFS", "ffmpeg TP dBFS", "Max limit dB"], rows, [.28, 2.23, .55, .74, .8, .78, .78, .66], size=7.15, align_center_cols=(0,2,3,4,5,6,7), row_fills=[RED_ROW if t["number"] in (18,22) else None for t in bfa["tracks"]])
    para(doc, "Amber/red rows #18 and #22 are the two provisional true-peak-margin findings. All 24 were re-encoded with gain +6.965 to +14.385 dB; limiter active on all. App loudness range −16.677 to −16.533; ffmpeg −16.7 to −16.5. Output total 251,832,069 B.", size=8.0, color=MUTED)
    doc.add_page_break()
    h2(doc, "Blue’s Big Musical Movie Soundtrack — 18 real tracks", before=3)
    rows = []
    for t in bla["tracks"]:
        rows.append([str(t["number"]), t["title"], "Preserved" if t["preserved"] else "Re-encoded", f"{t['appLufs']:.3f}", f"{t['ffmpegLufs']:.1f}", f"{t['appPeakDbfs']:.2f}", f"{t['ffmpegTruePeakDbfs']:.1f}", f"{t['gainDb']:+.2f}" if t["gainDb"] is not None else "—", f"{t['maxAttenuationDb']:.2f}"])
    add_table(doc, ["#", "Track title", "Path", "App LUFS", "ffmpeg LUFS", "App peak", "ffmpeg TP", "Gain dB", "Limit dB"], rows, [.25, 1.87, .72, .68, .72, .62, .68, .61, .67], size=7.05, align_center_cols=(0,2,3,4,5,6,7,8), row_fills=[GREEN_ROW if t["preserved"] else None for t in bla["tracks"]])
    para(doc, "Preserved rows copied byte-for-byte (source SHA-256 equals output). 13 tracks engaged limiter lightly; maximum attenuation 1.235 dB. App loudness range −16.498 to −15.564; ffmpeg −16.5 to −15.6. Output total 38,418,042 B.", size=8.0, color=MUTED)
    para(doc, "End of report  ·  TOYO Maker Master Handoff v1.0  ·  30 December 2026", size=8.0, color=MUTED, italic=True, before=12, align=WD_ALIGN_PARAGRAPH.CENTER)

    # settings / save
    settings = doc.settings._element
    compat = OxmlElement("w:compat"); settings.append(compat)
    doc.save(str(DOCX))
    # remove accidental double dash artifact if present
    print(f"WROTE {DOCX} ({DOCX.stat().st_size} bytes)")
    print("NEXT document_convert to PDF; target", PDF)


if __name__ == "__main__":
    main()
