"""Browser acceptance tests for the standalone MYM Sheet Studio.

This is an optional integration test: it needs Python Playwright plus a local
Chrome/Edge executable, and starts its own static server. It never contacts the
desktop MYM service. Run:

    python tests/test_sheet_studio_browser.py

Outputs are written to web/sheet-studio-evidence/ for review.
"""
from __future__ import annotations

import argparse
import base64
import functools
import hashlib
import io
import json
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
STUDIO = ROOT / "web" / "sheet-studio"
PNG_1X1 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2pYQAAAAASUVORK5CYII="


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def browser_executable():
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def wait_ready(page):
    page.wait_for_function("window.MYMStudio && window.MYMStudio.getState().ready === true", timeout=20000)
    page.wait_for_timeout(450)


def wait_toasts_clear(page, timeout=7000):
    page.wait_for_function("() => !document.querySelector('#toasts .toast')", timeout=timeout)
    page.wait_for_timeout(80)


def app_state(page, expression):
    return page.evaluate(expression)


def canvas_point_for_layer(page, card_index, predicate):
    return page.evaluate(
        """([ci, pred]) => {
          const S = YM.App.S, project = S.project, c = document.getElementById('stage');
          const r = YM.cardRect(project, ci);
          const layer = project.cards[ci].layers.find((l) => {
            if (pred.type && l.type !== pred.type) return false;
            if (pred.assetKind && (!l.assetRef || l.assetRef.kind !== pred.assetKind)) return false;
            return true;
          });
          if (!layer) return null;
          const b = YM.Render.mediaBox(layer);
          const cr = c.getBoundingClientRect();
          return { x: cr.left + S.view.offsetX + (r.x + b.x + b.w / 2) * S.view.ppmm,
                   y: cr.top + S.view.offsetY + (r.y + b.y + b.h / 2) * S.view.ppmm,
                   layerId: layer.id, x0: layer.x, y0: layer.y, w: layer.w, h: layer.h };
        }""",
        [card_index, predicate],
    )


def canvas_point_for_card(page, card_index, fx=0.5, fy=0.5):
    return page.evaluate(
        """([ci, fx, fy]) => {
          const S = YM.App.S, project = S.project, c = document.getElementById('stage');
          const r = YM.cardRect(project, ci);
          const cr = c.getBoundingClientRect();
          return { x: cr.left + S.view.offsetX + (r.x + r.w * fx) * S.view.ppmm,
                   y: cr.top + S.view.offsetY + (r.y + r.h * fy) * S.view.ppmm };
        }""",
        [card_index, fx, fy],
    )


def pdf_info(path: Path):
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        box = [float(v) for v in page.mediabox]
        pages.append({
            "mediaBoxPt": box,
            "mediaBoxMm": [round(box[2] * 25.4 / 72, 4), round(box[3] * 25.4 / 72, 4)],
            "images": len(page.images),
        })
    return {"bytes": path.stat().st_size, "sha256": sha256(path), "pageCount": len(pages), "pages": pages}


def make_print_comparison(artifacts: Path, letter_pdf: Path, a4_pdf: Path, measure: dict):
    import fitz

    def render(path):
        with fitz.open(path) as doc:
            pix = doc[0].get_pixmap(dpi=100, alpha=False)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            imgs = doc[0].get_images(full=True)
            dims = [(int(x[2]), int(x[3])) for x in imgs]
            return image, dims

    letter_img, letter_imgs = render(letter_pdf)
    a4_img, a4_imgs = render(a4_pdf)
    margin, gap, header, footer = 34, 34, 120, 62
    width = margin * 2 + letter_img.width + gap + a4_img.width
    height = header + max(letter_img.height, a4_img.height) + footer
    board = Image.new("RGB", (width, height), "#181b21")
    d = ImageDraw.Draw(board)
    try:
        title_font = ImageFont.truetype(r"C:\Windows\Fonts\segoeuib.ttf", 26)
        label_font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 15)
        small_font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 12)
    except OSError:
        title_font = label_font = small_font = ImageFont.load_default()
    d.text((margin, 18), "MYM Sheet Studio · Letter vs A4 print comparison", fill="#fff1d4", font=title_font)
    d.text((margin, 54), "Both PDFs exported from the original two-sheet sample at 300 DPI. Card size 53.98 × 85.60 mm (CR80).", fill="#aab5c5", font=label_font)
    lx, ax = margin, margin + letter_img.width + gap
    board.paste(letter_img, (lx, header))
    board.paste(a4_img, (ax, header))
    d.text((lx, 88), "US Letter · 215.9 × 279.4 mm  —  red box = one CR80 card", fill="#ffc766", font=label_font)
    d.text((ax, 88), "A4 · 210.0 × 297.0 mm  —  red box = one CR80 card", fill="#ffc766", font=label_font)

    # Outline the first CR80 card on each proof so its size is easy to compare.
    for key, ox, page_mm_w in (("letter", lx, 215.9), ("a4", ax, 210.0)):
        page = measure[key]
        page_px_w = letter_img.width if key == "letter" else a4_img.width
        scale = page_px_w / page_mm_w
        layout = page["layout"]
        x = ox + layout["originX"] * scale
        y = header + layout["originY"] * scale
        w = 53.98 * scale
        h = 85.6 * scale
        d.rectangle((x - 2, y - 2, x + w + 2, y + h + 2), outline="#ff5f57", width=2)
    d.text((margin, height - 42), "Print the original PDFs at 100% / Actual size (turn OFF Fit to page). Physical 100% paper ruler check is listed separately.", fill="#aab5c5", font=small_font)
    out = artifacts / "print-comparison-letter-vs-a4.png"
    board.save(out, "PNG", optimize=True)
    return {"file": out.name, "bytes": out.stat().st_size, "dimensions": list(board.size),
            "letterEmbeddedImages": letter_imgs, "a4EmbeddedImages": a4_imgs}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts", default=str(ROOT / "web" / "sheet-studio-evidence"))
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    artifacts = Path(args.artifacts).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    webroot = Path(tempfile.mkdtemp(prefix="mym-studio-web-"))
    mount = webroot / "tools" / "maker"
    shutil.copytree(STUDIO, mount, ignore=shutil.ignore_patterns("test-artifacts", "sample-source"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(webroot)))
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}/tools/maker/"
    sample_path = mount / "sample" / "two-sheet-sample.mym"
    remote_url = "https://remote.example.test/art-moon-garden.jpg"
    remote_doc_path = webroot / "remote-untrusted.mym"
    invalid_doc_path = webroot / "unsupported-version.mym"
    corrupt_doc_path = webroot / "unreadable-artwork.mym"
    oversized_doc_path = webroot / "over-the-file-limit.mym"
    oversized_doc_path.write_bytes(b'{"padding":"' + b"a" * (25 * 1024 * 1024) + b'"}')
    report = {"startedAt": now(), "baseUrl": base, "checks": {}, "errors": []}
    browser = None
    from playwright.sync_api import sync_playwright

    raw_sample = json.loads((STUDIO / "sample" / "two-sheet-sample.mym").read_text(encoding="utf-8"))
    remote_doc = json.loads(json.dumps(raw_sample))
    remote_doc["name"] = "Remote artwork review"
    remote_doc["sheets"] = remote_doc["sheets"][:1]
    remote_doc["sheets"][0]["cards"] = remote_doc["sheets"][0]["cards"][:1]
    remote_layers = remote_doc["sheets"][0]["cards"][0]["layers"]
    for layer in remote_layers:
        if layer["type"] == "image":
            layer["src"] = remote_url
            layer.pop("assetRef", None)
    remote_doc_path.write_text(json.dumps(remote_doc), encoding="utf-8")
    invalid_doc_path.write_text(json.dumps({"app": "michael-yoto-maker", "version": 99}), encoding="utf-8")
    corrupt_doc = json.loads(json.dumps(raw_sample))
    corrupt_doc["name"] = "Unreadable artwork review"
    corrupt_doc["sheets"] = corrupt_doc["sheets"][:1]
    corrupt_doc["sheets"][0]["cards"] = corrupt_doc["sheets"][0]["cards"][:1]
    # A real PNG signature and IHDR, deliberately cut off before its image data.
    corrupt_png = (STUDIO / "sample" / "assets" / "icon-boat.png").read_bytes()[:33]
    for layer in corrupt_doc["sheets"][0]["cards"][0]["layers"]:
        if layer["type"] == "image":
            layer["src"] = "data:image/png;base64," + base64.b64encode(corrupt_png).decode("ascii")
            layer["imgW"] = 1
            layer["imgH"] = 1
            layer.pop("assetRef", None)
    corrupt_doc_path.write_text(json.dumps(corrupt_doc), encoding="utf-8")

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=browser_executable(), headless=not args.headed, args=["--no-sandbox"])
            # ------------------------------ desktop flow ------------------------------
            context = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = context.new_page()
            page_errors, console_errors, requests = [], [], []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("request", lambda r: requests.append(r.url))
            response = page.goto(base, wait_until="networkidle", timeout=30000)
            assert response.status == 200
            wait_ready(page)
            wait_toasts_clear(page)
            state = app_state(page, "({name:YM.App.S.project.name, sheets:YM.App.S.sheets.length, designs:YM.App.S.sheets.map(s=>YM.Sheets.countDesigns(s)), page:YM.App.S.project.page.preset, assets:MYMStudio.getAssets().source, viewport:{w:innerWidth,h:innerHeight,sw:document.documentElement.scrollWidth}})")
            assert state == {"name": "Lantern Tales · Sample", "sheets": 2, "designs": [6, 6], "page": "letter", "assets": "local-sample",
                             "viewport": {"w": 1440, "h": 1000, "sw": 1440}}, state
            page.screenshot(path=str(artifacts / "desktop-sample-sheet1.png"))
            report["checks"]["initialNestedPathSample"] = state

            # Clean sample exports: these are the original fixture's expected
            # print outputs, captured before any review edits are made.
            page.locator("#btnExport").click()
            page.wait_for_selector(".modal-backdrop")
            page.locator('.modal-backdrop [data-ex-select="active"]').click()
            page.locator('.modal-backdrop #exFormat [data-format="png"]').click()
            with page.expect_download(timeout=30000) as dl:
                page.locator(".modal-backdrop #exGo").click()
            png_path = artifacts / "sheet1-letter-300dpi.png"
            dl.value.save_as(str(png_path))
            page.wait_for_timeout(350)
            with Image.open(png_path) as im:
                png_size, png_mode = im.size, im.mode
                assert png_size == (2550, 3300), png_size
            report["checks"]["exportPng"] = {"file": png_path.name, "bytes": png_path.stat().st_size, "dimensions": list(png_size), "mode": png_mode}

            page.locator("#btnExport").click()
            page.wait_for_selector(".modal-backdrop")
            page.locator('.modal-backdrop [data-ex-select="active"]').click()
            with page.expect_download(timeout=30000) as dl:
                page.locator(".modal-backdrop #exGo").click()
            letter_pdf = artifacts / "sheet1-letter-300dpi.pdf"
            dl.value.save_as(str(letter_pdf))
            page.wait_for_timeout(400)
            letter_info = pdf_info(letter_pdf)
            assert letter_info["pageCount"] == 1
            assert all(abs(a - b) < 0.02 for a, b in zip(letter_info["pages"][0]["mediaBoxMm"], [215.9, 279.4])), letter_info
            report["checks"]["exportPdfLetter"] = letter_info

            page.locator(".sheet-tab").nth(1).click()
            page.wait_for_timeout(450)
            assert app_state(page, "YM.App.S.activeSheet") == 1
            page.locator("#btnExport").click()
            page.wait_for_selector(".modal-backdrop")
            page.locator('.modal-backdrop [data-ex-select="active"]').click()
            with page.expect_download(timeout=30000) as dl:
                page.locator(".modal-backdrop #exGo").click()
            a4_pdf = artifacts / "sheet2-a4-300dpi.pdf"
            dl.value.save_as(str(a4_pdf))
            page.wait_for_timeout(400)
            a4_info = pdf_info(a4_pdf)
            assert a4_info["pageCount"] == 1
            assert all(abs(a - b) < 0.02 for a, b in zip(a4_info["pages"][0]["mediaBoxMm"], [210.0, 297.0])), a4_info
            report["checks"]["exportPdfA4"] = a4_info

            page.locator("#btnExport").click()
            page.wait_for_selector(".modal-backdrop")
            with page.expect_download(timeout=45000) as dl:
                page.locator(".modal-backdrop #exGo").click()
            combined_pdf = artifacts / "two-sheet-combined-300dpi.pdf"
            dl.value.save_as(str(combined_pdf))
            page.wait_for_timeout(450)
            combined_info = pdf_info(combined_pdf)
            assert combined_info["pageCount"] == 2
            assert all(abs(a - b) < 0.02 for a, b in zip(combined_info["pages"][0]["mediaBoxMm"], [215.9, 279.4]))
            assert all(abs(a - b) < 0.02 for a, b in zip(combined_info["pages"][1]["mediaBoxMm"], [210.0, 297.0]))
            report["checks"]["exportPdfCombined"] = combined_info
            page.locator(".sheet-tab").nth(0).click()
            page.wait_for_timeout(450)

            # JPG is offered alongside PDF/PNG; export a smaller single-sheet JPG.
            page.locator("#btnExport").click()
            page.wait_for_selector(".modal-backdrop")
            page.locator('.modal-backdrop [data-ex-select="active"]').click()
            page.locator('.modal-backdrop #exFormat [data-format="jpg"]').click()
            page.locator('.modal-backdrop #exDpi [data-dpi="150"]').click()
            with page.expect_download(timeout=30000) as dl:
                page.locator(".modal-backdrop #exGo").click()
            jpg_path = artifacts / "sheet1-letter-150dpi.jpg"
            dl.value.save_as(str(jpg_path))
            page.wait_for_timeout(350)
            with Image.open(jpg_path) as im:
                assert im.format == "JPEG" and im.size == (1275, 1650), (im.format, im.size)
                jpg_info = {"file": jpg_path.name, "bytes": jpg_path.stat().st_size, "format": im.format, "dimensions": list(im.size)}
            report["checks"]["exportJpg"] = jpg_info

            # Open an existing two-sheet project using the real file input.
            page.set_input_files("#fileProject", str(sample_path))
            page.wait_for_timeout(300)
            wait_ready(page)
            assert app_state(page, "YM.App.S.sheets.length") == 2
            report["checks"]["openedExistingTwoSheetMym"] = True

            # Rename the document and add a text layer through the toolbar/canvas/text editor.
            new_name = "Review Edit · Sheet Studio"
            page.locator("#projectName").fill(new_name)
            page.locator("#projectName").press("Enter")
            page.wait_for_timeout(150)
            p8 = canvas_point_for_card(page, 8)
            page.mouse.click(p8["x"], p8["y"])
            page.wait_for_timeout(200)
            assert app_state(page, "YM.App.S.selectedCard") == 8
            page.locator('#toolbar [data-tool="text"]').click()
            page.mouse.click(p8["x"], p8["y"])
            page.wait_for_selector("#textEditor:not(.hidden)")
            page.locator("#textEditor").fill("Edited in review")
            page.locator("#textEditor").press("Escape")
            page.wait_for_timeout(350)
            edited = app_state(page, "(() => {const S=YM.App.S; const ls=S.project.cards[8].layers.filter(l=>l.type==='text'); return {name:S.project.name, texts:ls.map(l=>l.text), selected:S.selectedLayerId};})()")
            assert edited["name"] == new_name and "Edited in review" in edited["texts"], edited
            page.wait_for_timeout(1700)
            wait_for_autosave = page.evaluate("(async()=>{const a=await YM.Storage.load('autosave'); return {name:a&&a.name, hasEdit:a&&JSON.stringify(a).includes('Edited in review'), sheets:a&&a.sheets&&a.sheets.length};})()")
            assert wait_for_autosave["hasEdit"] and wait_for_autosave["sheets"] == 2, wait_for_autosave
            page.screenshot(path=str(artifacts / "desktop-edited-sheet1.png"))
            report["checks"]["editTextAndAutosave"] = {"documentName": edited["name"], "addedText": "Edited in review", "autosaved": True}

            # Create a third sheet through the real Add sheet control, give it a
            # design, and switch back to Sheet 1. The backup below must carry it.
            page.locator("#btnAddSheet").click()
            page.wait_for_function("YM.App.S.sheets.length === 3 && YM.App.S.activeSheet === 2")
            page.wait_for_timeout(300)
            added_sheet = app_state(page, "(() => {const S=YM.App.S, s=S.sheets[2], t=S.sheets[0]; return {count:S.sheets.length, active:S.activeSheet, designs:YM.Sheets.countDesigns(s), page:s.page.preset, cards:s.cards.length, samePage:s.page.width===t.page.width&&s.page.height===t.page.height, sameCard:s.card.width===t.card.width&&s.card.height===t.card.height};})()")
            assert added_sheet == {"count": 3, "active": 2, "designs": 0, "page": "letter", "cards": 9, "samePage": True, "sameCard": True}, added_sheet
            third_point = canvas_point_for_card(page, 0)
            page.locator('#toolbar [data-tool="text"]').click()
            page.mouse.click(third_point["x"], third_point["y"])
            page.wait_for_selector("#textEditor:not(.hidden)")
            page.locator("#textEditor").fill("Third sheet note in review")
            page.locator("#textEditor").press("Escape")
            page.wait_for_timeout(350)
            page.wait_for_timeout(1400)
            page.screenshot(path=str(artifacts / "desktop-added-third-sheet.png"))
            third_autosave = page.evaluate("(async()=>{const a=await YM.Storage.load('autosave'); return {sheets:a&&a.sheets&&a.sheets.length, third:a&&a.sheets&&a.sheets[2]&&JSON.stringify(a.sheets[2]).includes('Third sheet note in review')};})()")
            assert third_autosave == {"sheets": 3, "third": True}, third_autosave
            report["checks"]["addedThirdSheet"] = {**added_sheet, "addedText": "Third sheet note in review", "autosaved": True}
            page.locator(".sheet-tab").nth(0).click()
            page.wait_for_function("YM.App.S.activeSheet === 0")
            page.locator('#toolbar [data-tool="select"]').click()
            page.wait_for_timeout(300)

            # Backup .mym through the UI.
            with page.expect_download(timeout=15000) as dl:
                page.locator("#btnSave").click()
            download = dl.value
            saved_mym = artifacts / "edited-two-sheet-sample.mym"
            download.save_as(str(saved_mym))
            saved_payload = json.loads(saved_mym.read_text(encoding="utf-8"))
            assert saved_payload["app"] == "michael-yoto-maker" and saved_payload["version"] == 2
            assert saved_payload["name"] == new_name and len(saved_payload["sheets"]) == 3
            assert "Edited in review" in json.dumps(saved_payload, ensure_ascii=False)
            assert "Third sheet note in review" in json.dumps(saved_payload, ensure_ascii=False)
            report["checks"]["backupMym"] = {"file": saved_mym.name, "bytes": saved_mym.stat().st_size, "sheets": 3, "containsEdit": True, "containsThirdSheet": True}

            # Reload: local autosave restores the edited two-sheet document.
            page.reload(wait_until="networkidle")
            wait_ready(page)
            restored = app_state(page, "({name:YM.App.S.project.name, sheets:YM.App.S.sheets.length, hasEdit:JSON.stringify(YM.App.S.sheets).includes('Edited in review')})")
            assert restored == {"name": new_name, "sheets": 3, "hasEdit": True}, restored
            assert app_state(page, "JSON.stringify(YM.App.S.sheets[2]).includes('Third sheet note in review')")
            report["checks"]["reloadRestoresEdit"] = restored

            # Reopen the downloaded .mym through the file input.
            page.set_input_files("#fileProject", str(saved_mym))
            page.wait_for_timeout(350)
            assert app_state(page, "YM.App.S.project.name") == new_name
            assert "Edited in review" in app_state(page, "JSON.stringify(YM.App.S.sheets)")
            assert "Third sheet note in review" in app_state(page, "JSON.stringify(YM.App.S.sheets[2])")
            report["checks"]["reopenSavedMym"] = True

            # Export the edited current Sheet 1 as a second PNG, proving export
            # reflects the restored/reopened edit as well as the clean fixture.
            page.locator("#btnExport").click()
            page.wait_for_selector(".modal-backdrop")
            page.locator('.modal-backdrop [data-ex-select="active"]').click()
            page.locator('.modal-backdrop #exFormat [data-format="png"]').click()
            with page.expect_download(timeout=30000) as dl:
                page.locator(".modal-backdrop #exGo").click()
            edited_png = artifacts / "edited-sheet1-letter-300dpi.png"
            dl.value.save_as(str(edited_png))
            page.wait_for_timeout(350)
            with Image.open(edited_png) as im:
                assert im.size == (2550, 3300), im.size
            assert edited_png.stat().st_size != png_path.stat().st_size
            report["checks"]["exportEditedPng"] = {"file": edited_png.name, "bytes": edited_png.stat().st_size, "dimensions": [2550, 3300]}

            # Artwork / icon seam + bundled local sample picker.
            page.locator(".sheet-tab").nth(0).click()
            page.wait_for_timeout(350)
            wait_toasts_clear(page)
            card7 = canvas_point_for_card(page, 7)
            page.mouse.click(card7["x"], card7["y"])
            page.wait_for_timeout(120)
            page.locator("#btnArtwork").click()
            page.wait_for_selector(".modal-backdrop .asset-picker")
            page.wait_for_timeout(260)
            tile_count = page.locator(".modal-backdrop .asset-tile").count()
            assert tile_count == 10, tile_count
            page.screenshot(path=str(artifacts / "artwork-icon-picker-local-sample.png"))
            page.locator('.modal-backdrop .asset-tile[data-kind="artwork"][data-asset-id="sample-lantern-lane"]').click()
            page.wait_for_selector(".modal-backdrop", state="detached", timeout=15000)
            page.wait_for_timeout(450)
            art = app_state(page, "YM.App.S.project.cards[7].layers.find(l=>l.type==='image'&&l.assetRef)")
            assert art and art["assetRef"]["kind"] == "artwork" and art["assetRef"]["id"] == "sample-lantern-lane", art
            art_geometry = app_state(page, "(() => {const c=YM.App.S.project.cards[7],l=c.layers.find(x=>x.type==='image'&&x.assetRef); return {x:l.x,y:l.y,w:l.w,h:l.h,cw:c._layout?c._layout.w:YM.CARD_PRESETS.yoto.w,ch:c._layout?c._layout.h:YM.CARD_PRESETS.yoto.h,cardW:YM.App.S.project.card.width,cardH:YM.App.S.project.card.height};})()")
            assert abs(art_geometry["x"]) < 0.001 and abs(art_geometry["y"]) < 0.001, art_geometry
            assert abs(art_geometry["w"] - art_geometry["cardW"]) < 0.001 and abs(art_geometry["h"] - art_geometry["cardH"]) < 0.001, art_geometry

            card6 = canvas_point_for_card(page, 6)
            page.mouse.click(card6["x"], card6["y"])
            page.wait_for_timeout(120)
            page.locator("#btnArtwork").click()
            page.wait_for_selector(".modal-backdrop .asset-picker")
            page.wait_for_timeout(260)
            page.locator('.modal-backdrop .asset-tile[data-kind="icon"][data-asset-id="sample-icon-star"]').click()
            page.wait_for_selector(".modal-backdrop", state="detached", timeout=15000)
            page.wait_for_timeout(450)
            icon = app_state(page, "YM.App.S.project.cards[6].layers.find(l=>l.type==='image'&&l.assetRef)")
            assert icon and icon["assetRef"]["kind"] == "icon" and icon["assetRef"]["id"] == "sample-icon-star" and icon["w"] < 25, icon
            assert abs(icon["w"] - icon["h"]) < 0.001 and abs((icon["x"] + icon["w"] / 2) - app_state(page, "YM.App.S.project.card.width") / 2) < 0.001, icon
            page.screenshot(path=str(artifacts / "desktop-artwork-and-icon-added.png"))
            report["checks"]["localAssetPickerAndInsert"] = {"tiles": tile_count, "artworkCard": 7, "iconCard": 6,
                                                               "artworkFillsCard": True, "iconIsSmallCentredBadge": True}

            # Host seam: replace the asset list in memory with host-supplied images.
            host_result = page.evaluate(
                """async (dataUrl) => {
                  const assets = MYMStudio.setAssets({
                    artwork: [{ id: 'host-art', label: 'Host artwork', src: dataUrl, preview: dataUrl }],
                    icons: [{ id: 'host-icon', label: 'Host icon', src: dataUrl, preview: dataUrl }],
                  });
                  const inserted = await MYMStudio.insertAsset('icon', 'host-icon', 8);
                  return { assets: MYMStudio.getAssets(), inserted };
                }""",
                "data:image/png;base64," + PNG_1X1,
            )
            assert host_result["assets"]["source"] == "host"
            assert len(host_result["assets"]["artwork"]) == 1 and len(host_result["assets"]["icons"]) == 1
            assert host_result["inserted"]["kind"] == "icon" and host_result["inserted"]["id"] == "host-icon", host_result
            # A host MIME label is not trusted on its own: PNG-labelled SVG
            # bytes must be rejected before insertion and leave the card intact.
            invalid_host = page.evaluate(
                """async () => {
                  const card = YM.App.S.project.cards[8];
                  const before = { layers: card.layers.length, selected: YM.App.S.selectedLayerId };
                  const disguised = 'data:image/png;base64,' + btoa('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>');
                  MYMStudio.setAssets({
                    artwork: [{ id: 'bad-art', label: 'Disguised SVG', src: disguised, preview: disguised }],
                    icons: [],
                  });
                  let error = '';
                  try { await MYMStudio.insertAsset('artwork', 'bad-art', 8); } catch (e) { error = e.message || String(e); }
                  return { before, after: { layers: card.layers.length, selected: YM.App.S.selectedLayerId }, error };
                }"""
            )
            assert invalid_host["before"] == invalid_host["after"], invalid_host
            assert "not accepted" in invalid_host["error"].lower(), invalid_host
            report["checks"]["hostAssetSeam"] = {"source": "host", "artwork": 1, "icons": 1, "inserted": True,
                                                "invalidDisguisedRasterRejected": True}

            # Clear the local draft, then reload: the fresh original sample returns.
            page.once("dialog", lambda d: d.accept())
            page.locator("#btnClearDraft").click()
            page.wait_for_timeout(300)
            cleared = page.evaluate("(async()=>({auto:await YM.Storage.load('autosave'), disabled:YM.App.S.autosaveDisabled, saveState:document.getElementById('saveState').textContent}))()")
            assert cleared["auto"] is None and cleared["disabled"] is True and "cleared" in cleared["saveState"].lower(), cleared
            page.reload(wait_until="networkidle")
            wait_ready(page)
            fresh = app_state(page, "({name:YM.App.S.project.name, sheets:YM.App.S.sheets.length, hasEdit:JSON.stringify(YM.App.S.sheets).includes('Edited in review'), designs:YM.App.S.sheets.map(s=>YM.Sheets.countDesigns(s))})")
            assert fresh == {"name": "Lantern Tales · Sample", "sheets": 2, "hasEdit": False, "designs": [6, 6]}, fresh
            page.screenshot(path=str(artifacts / "desktop-after-clear-reload.png"))
            report["checks"]["clearAutosaveAndFreshReload"] = fresh

            # Network audit for the entire normal desktop flow.
            base_parts = urlsplit(base)
            unexpected = []
            for url in requests:
                p = urlsplit(url)
                if p.scheme in ("data", "blob", "about"):
                    continue
                if p.scheme != "http" or p.netloc != base_parts.netloc or not p.path.startswith("/tools/maker/"):
                    unexpected.append(url)
            assert not unexpected, unexpected[:5]
            assert not page_errors, page_errors
            assert not console_errors, console_errors[:5]
            report["checks"]["network"] = {"requestCount": len(requests), "hosts": sorted({urlsplit(u).netloc for u in requests if u.startswith("http")}),
                                           "paths": sorted({urlsplit(u).path for u in requests if u.startswith("http")}),
                                           "unexpectedExternalRequests": unexpected}
            report["checks"]["desktopConsoleAndPageErrors"] = {"pageErrors": page_errors, "consoleErrors": console_errors}
            context.close()

            # ------------------------- untrusted / remote flow -------------------------
            remote_context = browser.new_context(viewport={"width": 1300, "height": 900})
            rp = remote_context.new_page()
            remote_errors, remote_hits, remote_downloads = [], [], []
            rp.on("pageerror", lambda e: remote_errors.append(str(e)))
            rp.on("download", lambda d: remote_downloads.append(d.suggested_filename))
            art_bytes = (STUDIO / "sample" / "assets" / "art-moon-garden.jpg").read_bytes()

            def remote_route(route):
                remote_hits.append(route.request.url)
                route.fulfill(status=200, content_type="image/jpeg", body=art_bytes, headers={"Access-Control-Allow-Origin": "*"})

            rp.route("https://remote.example.test/**", remote_route)
            rp.goto(base, wait_until="networkidle")
            wait_ready(rp)
            wait_toasts_clear(rp)
            rp.set_input_files("#fileProject", str(remote_doc_path))
            rp.wait_for_selector(".modal-backdrop h2")
            wait_toasts_clear(rp)
            title = rp.locator(".modal-backdrop h2").inner_text()
            assert title == "Load remote images?", title
            assert remote_hits == [], remote_hits
            assert rp.evaluate("YM.StudioValidation.findMissingImages(YM.App.S.sheets).length") == 1
            rp.screenshot(path=str(artifacts / "remote-image-consent.png"))
            rp.locator("#remoteKeep").click()
            rp.wait_for_selector(".modal-backdrop", state="detached")
            rp.wait_for_timeout(450)
            assert remote_hits == []
            assert rp.evaluate("YM.StudioValidation.findMissingImages(YM.App.S.sheets).length") == 1
            rp.screenshot(path=str(artifacts / "remote-denied-missing-artwork.png"))

            # Exporting with that missing artwork must warn first. Dismissing
            # the warning cancels the export instead of producing a blank card.
            rp.locator("#btnExport").click()
            rp.wait_for_selector(".modal-backdrop")
            rp.locator('.modal-backdrop #exFormat [data-format="png"]').click()
            rp.locator('.modal-backdrop #exDpi [data-dpi="150"]').click()
            warning_messages = []

            def dismiss_warning(dialog):
                warning_messages.append(dialog.message)
                dialog.dismiss()

            rp.once("dialog", dismiss_warning)
            rp.locator(".modal-backdrop #exGo").click(timeout=6000)
            assert len(warning_messages) == 1, warning_messages
            warning_message = warning_messages[0]
            assert "1 missing image" in warning_message and "print blank" in warning_message, warning_message
            rp.wait_for_timeout(350)
            assert remote_downloads == [], remote_downloads
            assert rp.locator(".modal-backdrop #exGo").is_enabled()
            rp.locator(".modal-backdrop .modal-foot [data-close]").click()
            rp.wait_for_selector(".modal-backdrop", state="detached")
            report["checks"]["missingArtworkExportWarning"] = {"promptShown": True, "message": warning_message,
                                                                 "dismissCancelledExport": True}

            rp.set_input_files("#fileProject", str(remote_doc_path))
            rp.wait_for_selector(".modal-backdrop h2")
            rp.wait_for_timeout(260)
            rp.locator("#remoteLoad").click()
            rp.wait_for_timeout(900)
            assert remote_hits == [remote_url], remote_hits
            remote_embedded = rp.evaluate("(() => {const l=YM.App.S.sheets[0].cards[0].layers.find(x=>x.type==='image'); return {src:l.src.slice(0,32),remoteUrl:l.remoteUrl||'',ready:YM.imageReady(l.src),missing:YM.StudioValidation.findMissingImages(YM.App.S.sheets).length};})()")
            assert remote_embedded["src"].startswith("data:image/jpeg;base64,"), remote_embedded
            assert remote_embedded["remoteUrl"] == "" and remote_embedded["ready"] is True and remote_embedded["missing"] == 0, remote_embedded
            rp.screenshot(path=str(artifacts / "remote-image-loaded-after-consent.png"))
            # An approved remote image is embedded safely and can now be exported.
            rp.locator("#btnExport").click()
            rp.wait_for_selector(".modal-backdrop")
            rp.locator('.modal-backdrop #exFormat [data-format="png"]').click()
            rp.locator('.modal-backdrop #exDpi [data-dpi="150"]').click()
            with rp.expect_download(timeout=30000) as dl:
                rp.locator(".modal-backdrop #exGo").click()
            remote_png = artifacts / "remote-loaded-still-exportable.png"
            dl.value.save_as(str(remote_png))
            rp.wait_for_timeout(350)
            with Image.open(remote_png) as im:
                assert im.size == (1275, 1650), im.size
            # Invalid file is refused and leaves the current document intact.
            rp.set_input_files("#fileProject", str(invalid_doc_path))
            rp.wait_for_timeout(450)
            toast_text = rp.locator("#toasts").inner_text()
            assert "not supported" in toast_text.lower(), toast_text
            assert rp.evaluate("YM.App.S.sheets.length") == 1

            # A server can label bad bytes as an image. It is refused and stays
            # as a clearly missing placeholder; nothing is embedded or exported.
            rp.unroute("https://remote.example.test/**")
            mismatch_hits = []

            def mismatched_remote_route(route):
                mismatch_hits.append(route.request.url)
                route.fulfill(status=200, content_type="image/png", headers={"Access-Control-Allow-Origin": "*"},
                              body=b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')

            rp.route("https://remote.example.test/**", mismatched_remote_route)
            rp.set_input_files("#fileProject", str(remote_doc_path))
            rp.wait_for_selector(".modal-backdrop h2")
            rp.wait_for_timeout(260)
            rp.locator("#remoteLoad").click()
            rp.wait_for_function("() => document.querySelector('#toasts').innerText.includes('could not be fetched safely')", timeout=8000)
            assert mismatch_hits == [remote_url], mismatch_hits
            rejected_remote = rp.evaluate("(() => {const l=YM.App.S.sheets[0].cards[0].layers.find(x=>x.type==='image'); return {src:l.src,remoteUrl:l.remoteUrl,reason:l.missingReason,missing:YM.StudioValidation.findMissingImages(YM.App.S.sheets).length};})()")
            assert rejected_remote["src"] == "" and rejected_remote["remoteUrl"] == remote_url and rejected_remote["missing"] == 1, rejected_remote
            assert "permission" in rejected_remote["reason"].lower(), rejected_remote
            rp.screenshot(path=str(artifacts / "remote-invalid-content-still-missing.png"))
            report["checks"]["untrustedRemoteContentRefused"] = {"fetched": len(mismatch_hits), "leftMissing": True, "embedded": False}

            # If a new document is opened while an old consent prompt is still
            # waiting, that stale prompt is dismissed and can never fetch or
            # alter the newly loaded document. Also exercises the public API.
            rp.set_input_files("#fileProject", str(remote_doc_path))
            rp.wait_for_selector(".modal-backdrop h2")
            hits_before_stale_cancel = len(mismatch_hits)
            assert rp.evaluate("(doc) => MYMStudio.loadDocument(doc)", raw_sample) is True
            rp.wait_for_selector(".modal-backdrop", state="detached")
            rp.wait_for_timeout(450)
            assert len(mismatch_hits) == hits_before_stale_cancel
            assert rp.evaluate("YM.App.S.sheets.length") == 2
            report["checks"]["staleRemotePromptCancelled"] = {"newDocumentKept": True, "extraRequests": 0}
            assert not remote_errors, remote_errors
            report["checks"]["remoteImageConsent"] = {"requestsBeforeConsent": 0, "requestsAfterLoad": len(remote_hits),
                                                       "declineLeftMissing": True, "loadEmbeddedAsRaster": True, "exportAfterConsent": True}
            report["checks"]["invalidProjectRefused"] = {"messageShown": toast_text.strip(), "currentDocumentPreserved": True}
            remote_context.close()

            # --------------------- unreadable embedded artwork ---------------------
            corrupt_context = browser.new_context(viewport={"width": 1300, "height": 900})
            cp = corrupt_context.new_page()
            corrupt_errors = []
            cp.on("pageerror", lambda e: corrupt_errors.append(str(e)))
            cp.goto(base, wait_until="networkidle")
            wait_ready(cp)
            wait_toasts_clear(cp)
            cp.set_input_files("#fileProject", str(corrupt_doc_path))
            cp.wait_for_function("() => { const l=YM.App.S.sheets[0].cards[0].layers.find(x=>x.type==='image'); const rec=YM.peekImage(l.src); return !!(rec && rec.failed); }", timeout=10000)
            corrupt_state = cp.evaluate("(() => {const l=YM.App.S.sheets[0].cards[0].layers.find(x=>x.type==='image'); const m=YM.StudioValidation.findMissingImages(YM.App.S.sheets); return {embedded:l.src.startsWith('data:image/png;base64,'),failed:YM.peekImage(l.src).failed,missing:m.length,reason:m[0]&&m[0].reason};})()")
            assert corrupt_state["embedded"] and corrupt_state["failed"] and corrupt_state["missing"] == 1, corrupt_state
            assert "could not be loaded" in corrupt_state["reason"].lower(), corrupt_state
            cp.wait_for_timeout(250)
            cp.screenshot(path=str(artifacts / "unreadable-artwork-placeholder.png"))
            cp.locator("#btnExport").click()
            cp.wait_for_selector(".modal-backdrop")
            corrupt_messages = []

            def dismiss_corrupt_warning(dialog):
                corrupt_messages.append(dialog.message)
                dialog.dismiss()

            cp.once("dialog", dismiss_corrupt_warning)
            cp.locator(".modal-backdrop #exGo").click(timeout=6000)
            assert len(corrupt_messages) == 1, corrupt_messages
            corrupt_message = corrupt_messages[0]
            assert "1 missing image" in corrupt_message, corrupt_message
            cp.wait_for_timeout(250)
            assert cp.locator(".modal-backdrop #exGo").is_enabled()
            cp.locator(".modal-backdrop .modal-foot [data-close]").click()
            cp.wait_for_selector(".modal-backdrop", state="detached")
            wait_toasts_clear(cp)
            # Files above 25 MiB are refused by size before being read or parsed.
            cp.set_input_files("#fileProject", str(oversized_doc_path))
            cp.wait_for_function("() => document.querySelector('#toasts').innerText.includes('larger than 25 MiB')", timeout=5000)
            oversized_toast = cp.locator("#toasts").inner_text()
            assert "larger than 25 MiB" in oversized_toast, oversized_toast
            assert cp.evaluate("({name:YM.App.S.project.name,sheets:YM.App.S.sheets.length})") == {"name": "Unreadable artwork review", "sheets": 1}
            assert not corrupt_errors, corrupt_errors
            report["checks"]["unreadableArtworkHandled"] = {"placeholderShown": True, "reason": corrupt_state["reason"],
                                                           "exportWarning": corrupt_message}
            report["checks"]["oversizedProjectRefused"] = {"message": "That project file is larger than 25 MiB.", "currentDocumentPreserved": True}
            corrupt_context.close()

            # ------------------------------ mobile touch flow ------------------------------
            mobile_context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
            mp = mobile_context.new_page()
            mobile_errors, mobile_requests = [], []
            mp.on("pageerror", lambda e: mobile_errors.append(str(e)))
            mp.on("request", lambda r: mobile_requests.append(r.url))
            mp.goto(base, wait_until="networkidle")
            wait_ready(mp)
            wait_toasts_clear(mp)
            layout = mp.evaluate("(() => {const q=(s)=>document.querySelector(s).getBoundingClientRect(); const t=q('#topbar'), st=q('#stagewrap'), d=q('#sheetDock'), save=q('#btnExport'); return {inner:[innerWidth,innerHeight], scroll:[document.documentElement.scrollWidth,document.documentElement.scrollHeight], topbar:[t.x,t.y,t.width,t.height,t.bottom], stage:[st.x,st.y,st.width,st.height,st.bottom], dock:[d.x,d.y,d.width,d.height], save:[save.x,save.y,save.width,save.height,save.right]};})()")
            assert layout["scroll"][0] <= layout["inner"][0] and layout["scroll"][1] <= layout["inner"][1], layout
            assert layout["stage"][2] > 250 and layout["stage"][3] > 250, layout
            assert layout["save"][0] >= 0 and layout["save"][4] <= 390, layout
            mp.screenshot(path=str(artifacts / "mobile-sample-390.png"))
            mp.locator(".sheet-tab").nth(1).tap()
            mp.wait_for_timeout(450)
            assert mp.evaluate("YM.App.S.activeSheet") == 1
            # Touch-drag the icon layer on Sheet 2 via real CDP touch events.
            point = canvas_point_for_layer(mp, 0, {"type": "image", "assetKind": "icon"})
            assert point is not None
            cdp = mobile_context.new_cdp_session(mp)
            dx, dy = 16, 11
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": point["x"], "y": point["y"], "id": 1}]})
            for k in (1, 2, 3):
                mp.wait_for_timeout(45)
                cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": point["x"] + dx * k / 3, "y": point["y"] + dy * k / 3, "id": 1}]})
            mp.wait_for_timeout(50)
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
            mp.wait_for_timeout(500)
            moved = mp.evaluate("(id)=>{const f=YM.findLayer(YM.App.S.project,id); return {x:f.layer.x,y:f.layer.y,selected:YM.App.S.selectedLayerId};}", point["layerId"])
            assert abs(moved["x"] - point["x0"]) > 0.5 or abs(moved["y"] - point["y0"]) > 0.5, (point, moved)
            assert moved["selected"] == point["layerId"], moved
            mp.screenshot(path=str(artifacts / "mobile-sheet2-after-touch-drag.png"))
            # Inspector drawer opens, fits, and closes via its touch-sized button.
            mp.locator("#btnMobileInspector").tap()
            mp.wait_for_timeout(350)
            assert mp.evaluate("document.getElementById('mymStudio').classList.contains('inspector-open')")
            drawer = mp.locator("#sidebar").bounding_box()
            assert drawer["x"] >= 0 and drawer["x"] + drawer["width"] <= 391, drawer
            flip_before = mp.evaluate("(id)=>!!YM.findLayer(YM.App.S.project,id).layer.flipH", point["layerId"])
            mp.locator('#sidebar [data-act="flip-h"]').tap()
            mp.wait_for_timeout(300)
            flip_after = mp.evaluate("(id)=>!!YM.findLayer(YM.App.S.project,id).layer.flipH", point["layerId"])
            assert flip_after != flip_before, (flip_before, flip_after)
            mp.screenshot(path=str(artifacts / "mobile-inspector-open.png"))
            mp.locator("#btnInspectorClose").tap()
            mp.wait_for_timeout(300)
            assert not mp.evaluate("document.getElementById('mymStudio').classList.contains('inspector-open')")
            # Artwork picker and modal close are usable through touch.
            mp.locator("#btnArtwork").tap()
            mp.wait_for_selector(".modal-backdrop .asset-picker")
            mp.wait_for_timeout(260)
            assert mp.locator(".modal-backdrop .asset-tile").count() == 10
            mp.screenshot(path=str(artifacts / "mobile-artwork-picker.png"))
            mp.locator('.modal-backdrop .asset-tile[data-kind="icon"][data-asset-id="sample-icon-moon"]').tap()
            mp.wait_for_selector(".modal-backdrop", state="detached", timeout=15000)
            mp.wait_for_timeout(500)
            inserted_mobile = mp.evaluate("YM.App.S.project.cards[0].layers.some(l=>l.assetRef&&l.assetRef.kind==='icon'&&l.assetRef.id==='sample-icon-moon')")
            assert inserted_mobile is True
            mp.screenshot(path=str(artifacts / "mobile-artwork-picker-inserted.png"))
            # Touch export of the active A4 sheet as PNG at 150 DPI.
            mp.locator("#btnExport").tap()
            mp.wait_for_selector(".modal-backdrop")
            mp.locator('.modal-backdrop [data-ex-select="active"]').tap()
            mp.locator('.modal-backdrop #exFormat [data-format="png"]').tap()
            mp.locator('.modal-backdrop #exDpi [data-dpi="150"]').tap()
            with mp.expect_download(timeout=30000) as dl:
                mp.locator(".modal-backdrop #exGo").tap()
            mobile_png = artifacts / "mobile-sheet2-a4-150dpi.png"
            dl.value.save_as(str(mobile_png))
            mp.wait_for_timeout(350)
            with Image.open(mobile_png) as im:
                assert im.size == (1240, 1754), im.size
            assert not mobile_errors, mobile_errors
            report["checks"]["mobileTouch"] = {"viewport": [390, 844], "noPageOverflow": True, "touchDraggedLayer": {"id": point["layerId"], "from": [point["x0"], point["y0"]], "to": [moved["x"], moved["y"]]},
                                               "inspectorDrawerOpened": True, "inspectorFlipChanged": True, "artworkPickerUsable": True, "artworkPickerInserted": True,
                                               "touchExportPng": {"file": mobile_png.name, "dimensions": [1240, 1754]}}
            report["checks"]["mobileErrors"] = mobile_errors
            mobile_context.close()
            browser.close()
            browser = None
    finally:
        if browser is not None:
            try: browser.close()
            except Exception: pass
        server.shutdown()
        shutil.rmtree(webroot, ignore_errors=True)

    # ------------------------------ print measurements ------------------------------
    measure = {
        "letter": {**report["checks"]["exportPdfLetter"], "layout": {"originX": (215.9 - (3 * 53.98 + 2 * 3)) / 2, "originY": (279.4 - (3 * 85.6 + 2 * 3)) / 2}},
        "a4": {**report["checks"]["exportPdfA4"], "layout": {"originX": (210 - (3 * 53.98 + 2 * 3)) / 2, "originY": (297 - (3 * 85.6 + 2 * 3)) / 2}},
    }
    comparison = make_print_comparison(artifacts, artifacts / "sheet1-letter-300dpi.pdf", artifacts / "sheet2-a4-300dpi.pdf", measure)
    print_measure = {
        "generatedAt": now(),
        "targets": {"cardMm": [53.98, 85.6], "cornerRadiusMm": 3.18, "letterMm": [215.9, 279.4], "a4Mm": [210.0, 297.0], "dpi": 300},
        "pdfMeasurements": measure,
        "printComparison": comparison,
        "physicalCheck": {
            "status": "not-performed-in-automation",
            "reason": "The build environment has no hardware printer (only Microsoft Print to PDF), so a paper caliper measurement cannot be made here.",
            "reviewerSteps": "Print sheet1-letter-300dpi.pdf and sheet2-a4-300dpi.pdf at 100% / Actual size with Fit to page off. Measure the first card horizontally and vertically and place a physical CR80 card over it. Record the two measurements and printer/browser details.",
        },
    }
    (artifacts / "print-measurement.json").write_text(json.dumps(print_measure, indent=2) + "\n", encoding="utf-8")
    report["printMeasurements"] = print_measure
    report["artifacts"] = sorted(({"name": p.name, "bytes": p.stat().st_size, "sha256": sha256(p)} for p in artifacts.iterdir() if p.is_file() and p.name != "browser-report.json"),
                                 key=lambda row: row["name"])
    report["finishedAt"] = now()
    report["result"] = "passed"
    (artifacts / "browser-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "artifacts": str(artifacts), "checks": list(report["checks"]), "files": len(report["artifacts"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
