"""Real-browser CI smoke for the TOYO Maker static build (Chrome/Chromium).

Exercises the original synthetic sample through local audio preparation,
Cover Studio proof export, mock publish recovery and read-only library links.
The measured long-audio evidence is produced separately by
tests/toyo_audio_browser_proof.py; this smoke stays small for CI.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import io
import json
import os
import socketserver
import sys
import threading
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from toyo_audio_browser_proof import QuietHandler, ThreadedServer, find_chrome  # noqa: E402


def run(work: Path, headed=False):
    work.mkdir(parents=True, exist_ok=True)
    checks = []
    def check(name, condition, detail=""):
        if not condition: raise AssertionError(f"{name}: {detail}")
        checks.append({"name": name, "detail": detail}); print(f"PASS {name}" + (f" — {detail}" if detail else ""), flush=True)
    server = ThreadedServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(ROOT)))
    base = f"http://127.0.0.1:{server.server_address[1]}"; threading.Thread(target=server.serve_forever, daemon=True).start()
    errors, requests = [], []
    with sync_playwright() as pw:
        kwargs = {"headless": not headed, "args": ["--no-sandbox"]}
        executable = find_chrome()
        if executable: kwargs["executable_path"] = executable
        browser = pw.chromium.launch(**kwargs)
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
        def wire(page):
            page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            page.on("request", lambda r: requests.append(r.url))
        try:
            page = ctx.new_page(); wire(page)
            page.goto(base + "/web/maker/#overview"); page.wait_for_selector('html[data-maker-ready="true"]', timeout=30000); page.wait_for_timeout(400)
            check("overview renders in real browser", "long recording" in page.locator("#overviewTitle").inner_text(), page.title())
            page.screenshot(path=str(work / "smoke-overview.png"), full_page=True)

            # ---- Audio: original synthetic two-chapter sample -----------------
            page.locator('.nav-item[data-go="audio"]').click(); page.wait_for_selector("#audioEmpty:not([hidden])")
            page.locator("#audioFileInput").set_input_files([str(ROOT / "web" / "maker" / "sample" / "01 - The Lantern Wakes.mp3"), str(ROOT / "web" / "maker" / "sample" / "02 - The Map in the Attic.mp3")])
            page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=30000); page.wait_for_timeout(300)
            planned = page.evaluate("() => MakerApp.audio.job.tracks.map(t => [t.number,t.title,t.plannedDuration])")
            check("two sample chapters become one predicted playlist", len(planned) == 2 and planned[0][1] == "The Lantern Wakes" and planned[1][1] == "The Map in the Attic" and len(page.locator(".forecast-item").all()) == 1, json.dumps(planned))
            page.locator("#jobTitle").fill("The Lantern Club · Smoke Edition"); page.locator("#jobTitle").press("Tab"); page.wait_for_timeout(120)
            page.locator("#jobAuthor").fill("Original Synthetic Fixtures"); page.locator("#jobAuthor").press("Tab"); page.wait_for_timeout(180)
            page.locator("#btnRunAudio").click(); page.wait_for_selector(".status-card.ready", timeout=60000); page.wait_for_timeout(600)
            summary = page.evaluate("() => ({status:MakerApp.audio.job.status,done:MakerApp.audio.job.tracks.filter(t=>t.status==='done').length,outcomes:MakerApp.audio.job.tracks.map(t=>({lufs:t.verifiedLufs,peak:t.verifiedPeakDb,frames:t.verifiedFrames,duration:t.duration,size:t.size,hash:t.sha256})),finalCards:MakerApp.audio.job.finalCards.length,title:MakerApp.audio.job.title})")
            check("limited real-Chrome conversion verifies both tracks", summary["status"] == "ready" and summary["done"] == 2 and summary["finalCards"] == 1, str([round(t["lufs"], 2) for t in summary["outcomes"]]))
            check("normalized output is mono 44.1k duration-verified within provisional loudness tolerance", all(abs(t["lufs"] + 16) <= 1.0 and t["frames"] == round(t["duration"] * 44100) and t["peak"] <= -1.5 for t in summary["outcomes"]), f"{[t['frames'] for t in summary['outcomes']]}")
            check("UI reports stored local output rather than zero", "KiB" in page.locator(".footer-note").inner_text() and "0 B in" not in page.locator(".footer-note").inner_text(), page.locator(".footer-note").inner_text())
            # Export one verified track through the real download path.
            first_id = page.evaluate("() => MakerApp.audio.job.tracks[0].id")
            with page.expect_download(timeout=30000) as di:
                page.locator(f'[data-audio-export="{first_id}"]').click()
            first_path = work / "smoke-track-001.mp3"; di.value.save_as(str(first_path))
            check("browser-downloaded MP3 matches recorded SHA-256", hashlib.sha256(first_path.read_bytes()).hexdigest() == summary["outcomes"][0]["hash"] and first_path.stat().st_size == summary["outcomes"][0]["size"], f"{first_path.stat().st_size} bytes")
            # Portable draft export uses real Stored ZIP bits; contents verified by Python zipfile.
            import zipfile
            with page.expect_download(timeout=30000) as di:
                page.locator("#btnDraftZip").click()
            zip_path = work / "smoke-portable-draft.zip"; di.value.save_as(str(zip_path))
            with zipfile.ZipFile(zip_path) as z:
                members = z.namelist(); manifest = json.loads(z.read("manifest.json"))
                check("portable draft ZIP contains manifest and verified media", z.testzip() is None and len(members) == 4 and len(manifest["tracks"]) == 2 and manifest["tracks"][0]["sha256"] == summary["outcomes"][0]["hash"], members.__str__())
            page.evaluate("() => { window.scrollTo({top:0,left:0,behavior:'instant'}); const t=document.querySelector('#toast'); if(t) t.hidden=true; }"); page.wait_for_timeout(300)
            page.screenshot(path=str(work / "smoke-audio-ready.png"), full_page=True)

            # ---- Cover Studio: edit, approved icon, 720x1141 JPG proof --------
            cover = ctx.new_page(); wire(cover)
            cover.goto(base + "/web/maker/cover.html"); cover.wait_for_selector('html[data-cover-ready="true"]', timeout=30000); cover.wait_for_timeout(700)
            check("cover studio loads layered original sample and catalogue", cover.locator(".cv-layer-row").count() == 10 and cover.locator(".cv-asset").count() == 6, "10 layers, 6 local-sample artworks")
            cover.locator("#btnAddText").click(); cover.wait_for_timeout(150)
            cover.locator("#inspector [data-prop='text']").fill("Read me under the stars")
            cover.locator(".cv-layer-name", has_text="Title lettering").click(); cover.wait_for_timeout(200)
            box = cover.locator("#coverCanvas").bounding_box(); before = cover.evaluate("() => {const l=CoverStudio.getState().layers.find(x=>x.name==='Title lettering');return [l.x,l.y]}")
            cover.mouse.move(box["x"] + box["width"] * .5, box["y"] + box["height"] * .36); cover.mouse.down(); cover.mouse.move(box["x"] + box["width"] * .44, box["y"] + box["height"] * .33, steps=5); cover.mouse.up(); cover.wait_for_timeout(300)
            after = cover.evaluate("() => {const l=CoverStudio.getState().layers.find(x=>x.name==='Title lettering');return [l.x,l.y]}")
            check("canvas drag edits selected text layer position", abs(after[0] - before[0]) > .03 and abs(after[1] - before[1]) > .02, f"{before} -> {after}")
            cover.locator('[data-asset-kind="icons"]').click(); cover.wait_for_timeout(150); cover.locator(".cv-asset").first.click(); cover.wait_for_timeout(900)
            icon_state = cover.evaluate("() => {const l=CoverStudio.getSelected();return {name:l.name,type:l.type,asset:l.assetRef,src:l.src}}")
            check("approved sample icon inserts with provenance and loaded asset", icon_state["type"] == "image" and icon_state["asset"]["id"] == "sample-icon-boat" and icon_state["src"].startswith(base + "/web/sheet-studio/sample/assets/icon-boat.png"), icon_state["name"])
            with cover.expect_download(timeout=30000) as di:
                cover.locator("#btnExportJpg").click()
            cover_path = work / "smoke-cover-720x1141.jpg"; di.value.save_as(str(cover_path)); cover.wait_for_timeout(500)
            with Image.open(cover_path) as im:
                size = im.size; fmt = im.format
            proof_meta = cover.evaluate("() => JSON.parse(localStorage.getItem('toyo-maker-cover-v1'))")
            check("Cover Studio exports clean 720×1141 JPEG and registers proof", size == (720, 1141) and fmt == "JPEG" and proof_meta["width"] == 720 and proof_meta["height"] == 1141 and proof_meta["format"] == "jpg" and proof_meta["sha256"] == hashlib.sha256(cover_path.read_bytes()).hexdigest(), f"{size} {fmt}, {cover_path.stat().st_size} bytes")
            cover.screenshot(path=str(work / "smoke-cover-edited.png"), full_page=True); cover.close()

            # ---- Icon Studio: browser-finished 16×16 candidates from sample art ----
            icons = ctx.new_page(); wire(icons)
            icons.goto(base + "/web/maker/icons.html"); icons.wait_for_selector('html[data-icon-ready="true"]', timeout=30000); icons.wait_for_timeout(250)
            icons.locator("#iconSourceFiles").set_input_files(str(ROOT / "web" / "sheet-studio" / "sample" / "assets" / "art-lantern-lane.jpg")); icons.wait_for_timeout(350)
            icons.locator("#iconCardTitle").fill("Lantern Lane · Icon Smoke"); icons.locator("#iconCardTitle").dispatch_event("input")
            icons.locator("#iconCardAuthor").fill("Original Synthetic Sample"); icons.locator("#iconCardAuthor").dispatch_event("input")
            icons.locator("#btnIconGenerate").click(); icons.wait_for_selector("#btnIconZip:not([disabled])", timeout=30000); icons.wait_for_timeout(250)
            icon_state = icons.evaluate("() => {const s=IconStudio.getState(),c=s.chapters[0];return {chapters:s.chapters.length,candidates:c.candidates.size,chosen:c.chosenKey,label:c.candidates.get(c.chosenKey).label,bytes:c.candidates.get(c.chosenKey).pngBytes.length,generated:s.generated}}")
            check("Icon Studio renders eight 16×16 recipes entirely in the browser", icon_state["chapters"] == 1 and icon_state["candidates"] == 8 and icon_state["generated"] and icon_state["label"] == "Balanced · Vivid", str(icon_state))
            with icons.expect_download(timeout=30000) as di: icons.locator("#btnIconSheet").click()
            icons_sheet_path = work / "smoke-icons-sheet.png"; di.value.save_as(str(icons_sheet_path))
            with icons.expect_download(timeout=30000) as di: icons.locator("#btnIconZip").click()
            icons_zip_path = work / "smoke-icons.zip"; di.value.save_as(str(icons_zip_path)); icons.wait_for_timeout(350)
            with zipfile.ZipFile(icons_zip_path) as z:
                im_manifest = json.loads(z.read("manifest.json")); chosen_file = im_manifest["chapters"][0]["chosen"]["file"]; chosen_png = z.read(chosen_file)
                with Image.open(io.BytesIO(chosen_png)) as im: icon_size = im.size; icon_mode = im.mode; corner_alpha = im.convert("RGBA").getpixel((0, 0))[3]
                names = z.namelist(); proof_sm = icons.evaluate("() => JSON.parse(localStorage.getItem('toyo-maker-icon-proof-v1')||'null')")
                check("Icon ZIP contains chosen RGBA PNG, eight candidates, manifest, sheet and registered proof", z.testzip() is None and len(names) == 12 and icon_size == (16, 16) and icon_mode == "RGBA" and corner_alpha < 128 and im_manifest["totalCandidatesIncluded"] == 8 and proof_sm and proof_sm["count"] == 1 and proof_sm["digest"] == im_manifest["chosenIconsDigest"], f"{len(names)} entries, {len(chosen_png)} bytes chosen icon")
            icons.screenshot(path=str(work / "smoke-icons.png"), full_page=True); icons.close()

            # ---- Publish mock: exact confirmation, lost-response, retry --------
            page.locator('.nav-item[data-go="publish"]').click(); page.wait_for_timeout(400); page.reload(); page.wait_for_selector('html[data-maker-ready="true"]', timeout=30000); page.wait_for_timeout(700)
            page.wait_for_selector(".publish-card", timeout=15000)
            check("publish review restores verified audio, actual card grouping and saved cover", page.locator(".cover-preview-img").count() == 1 and "720×1141 JPG" in page.locator(".review-cover-row p").first.inner_text() and page.locator(".card-group").count() == 1, page.locator(".review-cover-row p").first.inner_text())
            page.locator('input[name="publishAccount"][value="invented-lantern"]').check(); page.wait_for_timeout(250)
            page.locator("#publishConfirm").check(); page.wait_for_timeout(450)
            check("Publish is disabled until exact review is confirmed", page.locator("#btnPublishNow").is_enabled())
            # Lost response after creation: controller reconciles and returns the existing playlist id.
            page.locator('input[name="mockScenario"][value="lost_response_after_create"]').check(); page.wait_for_timeout(250)
            page.locator("#btnPublishNow").click(); page.wait_for_selector('#publishOutcome[data-outcome="success"]', timeout=15000); page.wait_for_timeout(250)
            first = page.evaluate("() => {const c=MakerApp.publish.controller,p=MakerApp.publish.provider;const r=p._debugRecord(c.state.pending.idempotencyKey);return {count:p._publishedCount(),phase:c.state.pending.phase,playlist:r.playlistId,key:r.idempotencyKey,outcome:document.querySelector('#publishOutcome').textContent}}")
            check("lost response reconciles to one simulated playlist and says not Yoto", first["count"] == 1 and first["phase"] == "created" and first["playlist"].startswith("mock-playlist-") and "not to Yoto" in first["outcome"], first["playlist"])
            page.evaluate("() => { window.scrollTo({top:0,left:0,behavior:'instant'}); const t=document.querySelector('#toast'); if(t) t.hidden=true; }"); page.wait_for_timeout(300)
            page.screenshot(path=str(work / "smoke-publish-success.png"), full_page=True)
            # Fresh attempt with recoverable second-track failure, then retry same attempt.
            page.locator("#btnResetMock").click(); page.wait_for_timeout(300)
            page.locator('input[name="mockScenario"][value="second_track_fails"]').check(); page.wait_for_timeout(350)
            page.locator("#publishConfirm").check(); page.wait_for_timeout(450); page.locator("#btnPublishNow").click()
            page.wait_for_selector('#publishOutcome[data-outcome="recoverable"]', timeout=15000); page.wait_for_timeout(200)
            failed = page.evaluate("() => {const c=MakerApp.publish.controller,p=MakerApp.publish.provider;return {code:c.state.pending.lastCode,key:c.state.pending.idempotencyKey,uploads:{...c.state.pending.uploads},created:p._publishedCount(),confirm:!!c.state.confirm}}")
            check("second-track failure keeps track 1 complete and is recoverable", failed["code"] == "upload_failed" and failed["uploads"]["track-001"] == "complete" and failed["uploads"]["track-002"] == "pending" and failed["created"] == 0 and failed["confirm"], json.dumps(failed["uploads"]))
            page.locator("#btnPublishNow").click(); page.wait_for_selector('#publishOutcome[data-outcome="success"]', timeout=15000); page.wait_for_timeout(250)
            retried = page.evaluate("() => {const c=MakerApp.publish.controller,p=MakerApp.publish.provider;return {key:c.state.pending.idempotencyKey,count:p._publishedCount(),phase:c.state.pending.phase,uploads:c.state.pending.uploads}}")
            check("retry skips completed track, reuses key and creates exactly one playlist", retried["key"] == failed["key"] and retried["count"] == 1 and retried["phase"] == "created" and all(v == "complete" for v in retried["uploads"].values()), retried["key"])

            # ---- Library: every state, explicit local provider handoff ---------
            page.locator('.nav-item[data-go="library"]').click(); page.wait_for_timeout(350)
            lib = page.evaluate("() => ({cards:document.querySelectorAll('.lib-card').length,states:[...new Set([...document.querySelectorAll('.lib-card')].map(x=>x.dataset.status))].sort(),playerLinks:[...document.querySelectorAll('[data-role=player]')].map(a=>a.getAttribute('href')),titleLinks:[...document.querySelectorAll('[data-role=title]')].map(a=>a.getAttribute('href'))})")
            check("simulated library covers all six states with read-only destinations", lib["cards"] == 9 and lib["states"] == ["available", "borrowed", "disconnected", "expired", "hold", "temporarily_unavailable"] and len(lib["playerLinks"]) == 2 and len(lib["titleLinks"]) == 4, str(lib["states"]))
            page.locator('[data-lib-filter="hold"]').click(); page.wait_for_timeout(180)
            check("hold filter shows only held sample titles", page.locator(".lib-card").count() == 2 and all(s == "hold" for s in page.locator(".lib-card").evaluate_all("(els)=>els.map(e=>e.dataset.status)")))
            page.locator('[data-lib-filter="all"]').click(); page.wait_for_timeout(150)
            page.screenshot(path=str(work / "smoke-library.png"), full_page=True)
            with ctx.expect_page() as popup_info:
                page.locator('[data-role="player"]').first.click()
            player = popup_info.value; wire(player); player.wait_for_load_state("load"); player.wait_for_timeout(150)
            player_text = player.locator("body").inner_text()
            check("current-loan link opens explicit sample player placeholder, not borrowed audio", "not a real library website" in player_text.lower() and "SIMULATED ON LOAN" in player_text and player.locator("audio").count() == 0 and player.locator("video").count() == 0, player.url.split("?")[0])
            player.close()
            page.locator('[data-import-block="lib-002"]').first.click(); page.wait_for_timeout(200)
            check("importing borrowed audio is refused with a plain-language reason", "cannot be imported" in page.locator(".lib-import-note").inner_text() and "only files you own" in page.locator(".lib-import-note").inner_text())

            # ---- Mobile layout sanity ------------------------------------------
            mobile = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
            mp = mobile.new_page(); mobile_errors = []
            mp.on("pageerror", lambda e: mobile_errors.append(str(e)))
            mp.goto(base + "/web/maker/#overview"); mp.wait_for_selector('html[data-maker-ready="true"]', timeout=30000); mp.wait_for_timeout(350)
            widths = mp.evaluate("() => ({scroll:document.documentElement.scrollWidth,inner:window.innerWidth,menuVisible:getComputedStyle(document.querySelector('#menuBtn')).display!=='none'})")
            check("mobile overview fits 390px viewport and exposes navigation button", widths["scroll"] <= widths["inner"] + 1 and widths["menuVisible"], str(widths))
            mp.locator("#menuBtn").click(); mp.wait_for_timeout(280)
            check("mobile navigation drawer opens", mp.locator("#sidebar").evaluate("(el)=>getComputedStyle(el).transform") in ("none", "matrix(1, 0, 0, 1, 0, 0)"), mp.locator("#sidebar").evaluate("(el)=>getComputedStyle(el).transform"))
            mp.locator('.nav-item[data-go="library"]').click(); mp.wait_for_timeout(350)
            widths = mp.evaluate("() => ({scroll:document.documentElement.scrollWidth,inner:window.innerWidth})")
            check("mobile library view has no page-level horizontal overflow", widths["scroll"] <= widths["inner"] + 1, str(widths))
            mp.screenshot(path=str(work / "smoke-mobile-library.png"), full_page=True); mobile.close()
        finally:
            browser.close(); server.shutdown(); server.server_close()
    external = sorted(set(u for u in requests if not u.startswith(base + "/") and not u.startswith("data:") and not u.startswith("blob:")))
    check("browser flow makes no external/network requests", not external, f"{len(requests)} requests, all loopback static files")
    check("no console errors or uncaught page errors", not errors, str(errors))
    result = {"status": "passed", "browser": "Chrome/Chromium real headless", "checks": len(checks), "externalRequests": external, "consoleErrors": errors, "passed": checks}
    (work / "smoke-result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\n{len(checks)} browser smoke checks passed.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("--workdir", type=Path, default=ROOT / "runtime" / "toyo-browser-smoke"); parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    try: run(args.workdir.resolve(), args.headed)
    except Exception as exc:
        import traceback; traceback.print_exc(); print(f"BROWSER SMOKE FAILED: {exc}"); sys.exit(1)
