"""Local-only: put each real card's existing cover art through browser Cover Studio.

Reads cover.jpg from the user's MYM job read-only, clears the built-in sample
layers in the browser, places that local raster, and exports a new local
720×1141 JPEG proof. Never uploads or edits a Yoto card/icon.
"""
from __future__ import annotations

import argparse, functools, hashlib, json, shutil, sys, threading, time
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).resolve().parent))
from service import config  # noqa: E402
from toyo_audio_browser_proof import QuietHandler, ThreadedServer, find_chrome  # noqa: E402
from toyo_real_cards_local import LocalQuietServer, WORK, DELIVER  # noqa: E402


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--workdir", type=Path, default=WORK); args = ap.parse_args(); work = args.workdir.resolve()
    jobs = Path(config.jobs_root())
    # BFG's published job has a square 1000×1000 cover. A default full-bleed
    # portrait crop cuts its edge-to-edge title, so zoom out to fit the square
    # completely (letterboxed by the portrait canvas). Blues already has a
    # local upgraded 720×1141 master, which can fill the proof as-is.
    specs = [("bfg", "The BFG", "Roald Dahl", jobs / "the-bfg" / "cover.jpg", round(720 / 1141, 4), "Square 1000×1000 card cover fitted whole; portrait canvas leaves bars above/below instead of cutting title lettering."), ("blues", "Blue's Big Musical Movie Soundtrack", "Blue's Clues", ROOT / "deliverables" / "cards-covers-upgraded-20261229" / "masters" / "02 - Blues Big Musical Movie.jpg", 1.0, "Existing local 720×1141 upgraded master fills the proof.")]
    server = LocalQuietServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(ROOT))); base = f"http://127.0.0.1:{server.server_address[1]}"; threading.Thread(target=server.serve_forever, daemon=True).start()
    report = {"status": "running", "realUserContent": True, "note": "Local-only browser artwork proof from existing local covers. No live card writes.", "cards": {}}
    dl = work / "downloads"; dl.mkdir(parents=True, exist_ok=True); shots = work / "screenshots"; shots.mkdir(exist_ok=True)
    try:
        with sync_playwright() as pw:
            kw = {"headless": True, "args": ["--no-sandbox"]};
            if find_chrome(): kw["executable_path"] = find_chrome()
            browser = pw.chromium.launch(**kw)
            try:
                for cid, title, author, src, zoom, artwork_note in specs:
                    started = time.monotonic(); ctx = browser.new_context(viewport={"width": 1440, "height": 980}, accept_downloads=True); page = ctx.new_page(); errors = []; requests = []
                    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None); page.on("pageerror", lambda e: errors.append(str(e))); page.on("request", lambda r: requests.append(r.url))
                    page.goto(base + "/web/maker/cover.html"); page.wait_for_selector('html[data-cover-ready="true"]', timeout=30000); page.wait_for_timeout(350)
                    removed = 0
                    while page.locator(".cv-layer-row").count() > 0:
                        page.locator(".cv-layer-name").first.click(); page.wait_for_timeout(30); page.locator("#btnLayerDelete").click(); page.wait_for_timeout(40); removed += 1
                    page.locator("#coverProjectName").fill(title); page.locator("#coverProjectName").dispatch_event("input")
                    page.locator("#coverFileInput").set_input_files(str(src)); page.wait_for_timeout(1100)
                    if abs(zoom - 1.0) > .0001:
                        page.locator('#inspector [data-prop="zoom"]').evaluate("(el, z) => { el.value=String(z); el.dispatchEvent(new Event('input',{bubbles:true})); }", zoom); page.wait_for_timeout(500)
                    state = page.evaluate("() => {const s=CoverStudio.getState();return {title:s.title,layers:s.layers.map(l=>({type:l.type,name:l.name,fit:l.fit,visible:l.visible})),selected:CoverStudio.getSelected()?.name||null}}")
                    dest = dl / f"{cid}-browser-cover-proof.jpg"
                    with page.expect_download(timeout=30000) as d: page.locator("#btnExportJpg").click()
                    d.value.save_as(str(dest)); page.wait_for_timeout(600)
                    proof = page.evaluate("() => JSON.parse(localStorage.getItem('toyo-maker-cover-v1')||'null')"); page.screenshot(path=str(shots / f"{cid}-real-cover-studio.png"), full_page=False)
                    with Image.open(dest) as im: size = list(im.size); fmt = im.format
                    digest = hashlib.sha256(dest.read_bytes()).hexdigest(); issues = []
                    if removed != 10: issues.append(f"expected to clear 10 sample layers, removed {removed}")
                    if len(state["layers"]) != 1 or state["layers"][0]["type"] != "image" or state["layers"][0]["fit"] != "cover": issues.append(f"unexpected final layer set {state['layers']}")
                    if size != [720, 1141] or fmt != "JPEG": issues.append(f"unexpected exported format {fmt} {size}")
                    if proof.get("sha256") != digest or proof.get("width") != 720 or proof.get("height") != 1141 or proof.get("format") != "jpg": issues.append("registered proof metadata does not match file")
                    external = [u for u in requests if not (u.startswith(base + "/") or u.startswith("blob:") or u.startswith("data:"))]
                    if errors or external: issues.append(f"browser errors/external requests: {errors} {external}")
                    report["cards"][cid] = {"status": "passed" if not issues else "needs-review", "title": state["title"], "sourceCover": str(src), "sourceBytes": src.stat().st_size, "artworkZoom": zoom, "artworkNote": artwork_note, "sampleLayersCleared": removed, "finalLayers": state["layers"], "exportFileName": proof.get("fileName"), "format": fmt, "dimensions": size, "bytes": dest.stat().st_size, "sha256": digest, "registeredProject": proof.get("project"), "wallSeconds": round(time.monotonic() - started, 2), "issues": issues, "consoleErrors": errors, "externalRequests": external}
                    print(f"[{cid}] cover proof {fmt} {size} {dest.stat().st_size} bytes · layers {state['layers']} · issues {issues}", flush=True); ctx.close()
            finally: browser.close()
    finally: server.shutdown(); server.server_close()
    report["status"] = "passed" if all(v["status"] == "passed" for v in report["cards"].values()) else "needs-review"; report["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()); (work / "real-cover-results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    DELIVER.mkdir(parents=True, exist_ok=True)
    for cid, v in report["cards"].items():
        shutil.copyfile(work / "downloads" / f"{cid}-browser-cover-proof.jpg", DELIVER / f"{cid}-browser-cover-proof.jpg"); shutil.copyfile(work / "screenshots" / f"{cid}-real-cover-studio.png", DELIVER / f"{cid}-cover-studio.png")
    shutil.copyfile(work / "real-cover-results.json", DELIVER / "real-cover-results.json")
    print(f"RESULT {report['status']}", flush=True); return 0 if report["status"] == "passed" else 1


if __name__ == "__main__": sys.exit(main())
