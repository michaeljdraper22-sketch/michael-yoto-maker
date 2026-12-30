"""Local-only real-card walkthrough for the TOYO Maker browser workspace.

This script reads the user's existing local MYM job/project data to stage
original raw illustrations and real MP3 inputs under ignored runtime storage.
It NEVER writes to the MYM job directories, config, Yoto API or any account.
The only browser automation is local loopback against the static web/maker app.

Usage: python tests/toyo_real_cards_local.py [--cards bfg,blues] [--skip-audio] [--skip-icons]
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import math
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from service import config  # noqa: E402
from toyo_audio_browser_proof import QuietHandler, ThreadedServer, MemorySampler, find_chrome, job_summary, click_run_and_measure, export_tracks, ffprobe, ffmpeg_ebur128, sha256_file  # noqa: E402

WORK = ROOT / "runtime" / "toyo-real-cards"
DELIVER = ROOT / "deliverables" / "toyo-maker-real-cards"
JOBS = Path(config.jobs_root())
PROJECTS = Path.home() / ".yoto-maker" / "iconlab" / "projects"
STAGE_KEYS = {1: "soft", 2: "balanced", 3: "crisp", 4: "crisp_plus"}

class LocalQuietServer(ThreadedServer):
    def handle_error(self, request, client_address):
        # Chromium often aborts cover/background prefetches when navigating on;
        # those are loopback static-file aborts, not app or server failures.
        pass


def safe_name(value: str) -> str:
    out = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value).strip().rstrip(".")
    return out or "Untitled"


def snapshot_live(jobdir: Path) -> dict:
    """Read-only representation of published job metadata and icon files."""
    out = {"jobDir": str(jobdir), "files": {}}
    for name in ("job.json", "manifest.json"):
        p = jobdir / name
        if p.is_file():
            st = p.stat(); out["files"][name] = {"size": st.st_size, "mtimeNs": st.st_mtime_ns, "sha256": sha256_file(p)}
    icons = jobdir / "icons"
    if icons.is_dir():
        for p in sorted(icons.glob("*.png")):
            st = p.stat(); out["files"][f"icons/{p.name}"] = {"size": st.st_size, "mtimeNs": st.st_mtime_ns, "sha256": sha256_file(p)}
    return out


def stage_inputs(work: Path) -> dict:
    specs = [
        {"id": "bfg", "title": "The BFG", "author": "Roald Dahl", "jobDir": JOBS / "the-bfg", "projectPrefix": "bfg-lean-", "audioSubdir": "raw"},
        {"id": "blues", "title": "Blue's Big Musical Movie Soundtrack", "author": "Blue's Clues", "jobDir": JOBS / "blues-big-musical-complete-soundtrack", "projectPrefix": "bigmusical-", "audioSubdir": "audio"},
    ]
    result = {}
    for spec in specs:
        jobdir = spec["jobDir"]; job = json.loads((jobdir / "job.json").read_text(encoding="utf-8")); tracks = job["tracks"]
        projects = sorted(p for p in PROJECTS.iterdir() if p.is_dir() and p.name.startswith(spec["projectPrefix"]))
        if len(projects) != len(tracks): raise RuntimeError(f"{spec['id']}: {len(projects)} saved icon projects vs {len(tracks)} tracks")
        iconsdir = work / "icon-inputs" / spec["id"]
        if iconsdir.exists(): shutil.rmtree(iconsdir)
        iconsdir.mkdir(parents=True)
        suggestions = []
        for i, (proj, track) in enumerate(zip(projects, tracks), start=1):
            pj = json.loads((proj / "project.json").read_text(encoding="utf-8")); winner = pj.get("winner") or {}; rawid = winner.get("rawId"); cid = winner.get("candidateId") or ""
            raw = proj / "raws" / f"{rawid}.png"
            m = re.search(r"--s([1-4])-(classic|vivid)$", cid)
            if not raw.is_file() or not m: raise RuntimeError(f"{spec['id']} chapter {i}: missing winner raw/recipe ({raw}, {cid})")
            stage = int(m.group(1)); palette = m.group(2); recipe = f"{palette}-{STAGE_KEYS[stage]}"
            title = track["title"]; fileName = f"{i:02d} - {safe_name(title)}.png"; dest = iconsdir / fileName
            shutil.copyfile(raw, dest)
            candidate = proj / "candidates" / f"{cid}.png"
            suggestions.append({"fileName": fileName, "title": title, "recipe": recipe, "label": f"Stage {stage} · {palette.title()}"})
            result.setdefault(spec["id"], {})["iconInputs"] = result.get(spec["id"], {}).get("iconInputs", []) + [{"number": i, "title": title, "fileName": fileName, "rawSource": str(raw), "rawSourceSha256": sha256_file(raw), "stagedPngSha256": sha256_file(dest), "suggestedRecipe": recipe, "winnerCandidateId": cid, "desktopCandidate": str(candidate), "desktopCandidateSha256": sha256_file(candidate) if candidate.is_file() else None}]
        meta = {"schema": "toyo-icon-suggestions/1", "title": spec["title"], "author": spec["author"], "note": "Saved desktop winner raw/recipe used only as a migration suggestion. The web app renders fresh PNGs locally.", "suggestions": suggestions}
        (iconsdir / "toyo-icon-suggestions.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        audio_dir = jobdir / spec["audioSubdir"]; audio = sorted(audio_dir.glob("*.mp3"))
        if len(audio) != len(tracks): raise RuntimeError(f"{spec['id']}: {len(audio)} audio inputs vs {len(tracks)} tracks")
        result[spec["id"]].update({"id": spec["id"], "title": spec["title"], "author": spec["author"], "jobJsonTitle": job.get("title"), "jobStatus": job.get("status"), "jobDir": str(jobdir), "audioInputDir": str(audio_dir), "audioInputs": [str(p) for p in audio], "titles": [t["title"] for t in tracks], "expectedDesktopTracks": len(tracks), "iconStagingDir": str(iconsdir)})
    return result


def analyse_audio(summary, outdir, titles, source_paths, kind):
    issues = []; rows = []; preserved = 0; reencoded = 0
    for i, t in enumerate(summary["tracks"]):
        path = outdir / t["outputName"]
        if not path.is_file(): issues.append(f"track {t['number']}: download missing"); continue
        p = ffprobe(path); stream = next(s for s in p["streams"] if s["codec_type"] == "audio"); fmt = p["format"]; tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}; ebu = ffmpeg_ebur128(path)
        size = path.stat().st_size; digest = sha256_file(path); src = Path(source_paths[i]); src_hash = sha256_file(src)
        def r3(v): return round(v, 3) if isinstance(v, (int, float)) and math.isfinite(v) else None
        row = {"number": t["number"], "title": t["title"], "fileName": t["outputName"], "sourceTitle": titles[i], "sourceFile": src.name, "sourceSha256": src_hash, "size": size, "sha256": digest, "codec": stream.get("codec_name"), "sampleRate": int(stream.get("sample_rate", 0)), "channels": int(stream.get("channels", 0)), "bitrate": int(stream.get("bit_rate") or 0), "ffprobeDuration": float(fmt.get("duration", 0)), "appDuration": round(t["duration"], 6), "verifiedFrames": t["verifiedFrames"], "plannedFrames": t["plannedOutputFrames"], "appLufs": r3(t["verifiedLufs"]), "ffmpegLufs": ebu["integratedLufs"], "appPeakDbfs": r3(t["verifiedPeakDb"]), "ffmpegTruePeakDbfs": ebu["truePeakDbfs"], "preserved": bool(t["preserved"]), "gainDb": r3(t.get("gainDb", 0)), "useLimiter": bool(t.get("useLimiter") or False), "maxAttenuationDb": r3(t.get("maxAttenuationDb", 0)), "originalLufs": r3(t.get("originalLufs")), "originalPeakDb": r3(t.get("originalPeakDb")), "tags": {k: tags.get(k) for k in ("title", "album", "artist", "album_artist", "track", "comment")}}
        if digest != t["sha256"] or size != t["size"]: issues.append(f"track {t['number']}: exported file differs from browser-verified hash/size")
        if row["codec"] != "mp3" or row["sampleRate"] != 44100 or row["channels"] != 1: issues.append(f"track {t['number']}: not mono 44.1 kHz MP3")
        if row["bitrate"] != 128000: issues.append(f"track {t['number']}: bitrate {row['bitrate']} != 128000")
        if t["verifiedFrames"] != t["plannedOutputFrames"]: issues.append(f"track {t['number']}: frame count mismatch")
        if abs(row["ffprobeDuration"] - t["verifiedFrames"] / 44100) > .07: issues.append(f"track {t['number']}: ffprobe duration differs from verified frames")
        if abs(row["appLufs"] + 16) > 1.0: issues.append(f"track {t['number']}: app loudness {row['appLufs']} outside target ±1 LU")
        if abs(row["ffmpegLufs"] + 16) > 1.0: issues.append(f"track {t['number']}: ffmpeg loudness {row['ffmpegLufs']} outside target ±1 LU")
        if row["ffmpegTruePeakDbfs"] > -1.5 + .051: issues.append(f"track {t['number']}: ffmpeg true peak {row['ffmpegTruePeakDbfs']} above provisional -1.5 dBFS ceiling")
        if t["preserved"]:
            preserved += 1
            if digest != src_hash or size != src.stat().st_size: issues.append(f"track {t['number']}: pass-through bytes differ from source")
        else:
            reencoded += 1
            if tags.get("title") != titles[i]: issues.append(f"track {t['number']}: encoded title tag {tags.get('title')!r} != {titles[i]!r}")
            if tags.get("artist") != summary["author"]: issues.append(f"track {t['number']}: encoded artist tag {tags.get('artist')!r} != {summary['author']!r}")
            if tags.get("album") != summary["title"]: issues.append(f"track {t['number']}: encoded album tag {tags.get('album')!r} != {summary['title']!r}")
        rows.append(row)
    vals = lambda key: [r[key] for r in rows if r.get(key) is not None and math.isfinite(r[key])]
    result = {"tracks": rows, "count": len(rows), "preservedByteIdentical": preserved, "reencoded": reencoded, "totalFrames": sum(r["verifiedFrames"] for r in rows), "totalDurationSeconds": round(sum(r["verifiedFrames"] for r in rows) / 44100, 3), "issues": issues,
              "ranges": {"appLufs": [min(vals("appLufs")), max(vals("appLufs"))] if rows else None, "ffmpegLufs": sorted(set(vals("ffmpegLufs"))), "appPeak": [min(vals("appPeakDbfs")), max(vals("appPeakDbfs"))] if rows else None, "ffmpegTruePeak": [min(vals("ffmpegTruePeakDbfs")), max(vals("ffmpegTruePeakDbfs"))] if rows else None, "gainDb": [min(vals("gainDb")), max(vals("gainDb"))] if rows else None, "limiterTracks": sum(r["useLimiter"] for r in rows), "maxLimiterAttenuationDb": max([r["maxAttenuationDb"] for r in rows] + [0])}}
    return result


def verify_icons(zip_path: Path, sheet_path: Path, staged: dict, expected_title: str) -> dict:
    issues = []; exact = 0; compared = 0; diffs = []
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        if bad: issues.append(f"ZIP CRC failed: {bad}")
        names = set(z.namelist()); manifest = json.loads(z.read("manifest.json")); sheet = z.read("contact-sheet.png")
        if hashlib.sha256(sheet).hexdigest() != sha256_file(sheet_path): issues.append("downloaded contact sheet differs from ZIP sheet")
        if manifest.get("title") != expected_title: issues.append(f"manifest title {manifest.get('title')!r} != {expected_title!r}")
        rows = []
        for i, ch in enumerate(manifest["chapters"]):
            n = i + 1; chosen = ch["chosen"]; png = z.read(chosen["file"]); digest = hashlib.sha256(png).hexdigest(); expected_stage = staged["iconInputs"][i]
            if digest != chosen["sha256"]: issues.append(f"chapter {n}: manifest chosen hash mismatch")
            if chosen["recipe"] != expected_stage["suggestedRecipe"]: issues.append(f"chapter {n}: chosen recipe {chosen['recipe']} != suggested {expected_stage['suggestedRecipe']}")
            from io import BytesIO
            with Image.open(BytesIO(png)) as im:
                rgba = list(im.convert("RGBA").getdata())
                if im.mode != "RGBA" or im.size != (16, 16): issues.append(f"chapter {n}: {im.mode} {im.size}, expected RGBA 16x16")
                if rgba[0][3] >= 128 or rgba[255][3] >= 128: issues.append(f"chapter {n}: rounded corners are not transparent")
            if len(ch["candidates"]) != 8: issues.append(f"chapter {n}: {len(ch['candidates'])} candidates, expected 8")
            for cand in ch["candidates"]:
                if cand["file"] not in names or hashlib.sha256(z.read(cand["file"])).hexdigest() != cand["sha256"]: issues.append(f"chapter {n} candidate {cand['recipe']}: missing/hash mismatch")
            # Compare pixels (not compressed bytes) with the desktop winner candidate from the same raw illustration.
            desktop = Path(expected_stage["desktopCandidate"])
            if desktop.is_file():
                compared += 1
                with Image.open(desktop) as d, Image.open(BytesIO(png)) as w:
                    dd = list(d.convert("RGBA").getdata()); ww = list(w.convert("RGBA").getdata())
                    if dd == ww: exact += 1
                    else:
                        delta = sum(abs(a[i] - b[i]) for a, b in zip(dd, ww) for i in range(4)) / (256 * 4)
                        diffs.append({"chapter": n, "title": ch["title"], "meanAbsoluteChannelDelta": round(delta, 3)})
            rows.append({"number": n, "title": ch["title"], "recipe": chosen["recipe"], "label": chosen["label"], "sha256": digest, "bytes": len(png), "paletteUsed": chosen["stats"]["paletteUsed"], "opaqueColours": chosen["stats"]["opaqueColours"], "candidateCount": len(ch["candidates"]), "pixelMatchDesktopWinner": (rows and None) or (exact >= n if desktop.is_file() else None)})
        if len(names) != 3 + len(rows) + len(rows) * 8: issues.append(f"ZIP entry count {len(names)} unexpected")
    return {"issues": issues, "chapterCount": len(rows), "candidateCount": manifest.get("totalCandidatesIncluded"), "zipEntries": len(names), "zipBytes": zip_path.stat().st_size, "sheetBytes": sheet_path.stat().st_size, "digest": manifest.get("chosenIconsDigest"), "rows": rows, "desktopPixelComparisons": compared, "desktopExactPixelMatches": exact, "pixelDifferences": diffs}


def run_card(browser, base, work, card, sampler, snapshots):
    cid = card["id"]; report = {"id": cid, "title": card["title"], "author": card["author"], "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True); errors = []; requests = []
    def wire(page):
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None); page.on("pageerror", lambda e: errors.append(f"pageerror: {e}")); page.on("request", lambda r: requests.append(r.url))
    page = ctx.new_page(); wire(page); page.goto(base + "/web/maker/#audio"); page.wait_for_selector('html[data-maker-ready="true"]', timeout=30000); page.wait_for_timeout(400)
    # ---------------- real audio in the browser audio workspace ----------------
    sampler.reset(); imp0 = time.monotonic(); page.locator("#audioFileInput").set_input_files(card["audioInputs"]); page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=max(120000, len(card["audioInputs"]) * 10000)); import_s = time.monotonic() - imp0
    # Wait until the asynchronously rendered import has settled, then report a
    # precise diagnostic if a file was refused instead of a bare count error.
    for _ in range(100):
        import_state = page.evaluate("() => ({busy:MakerApp.audio.runtime.busy, ids:MakerApp.audio.job?.sourceOrder||[], tracks:MakerApp.audio.job?.tracks?.length||0, note:MakerApp.audio.runtime.note||''})")
        if not import_state["busy"] and len(import_state["ids"]) == len(card["titles"]) and import_state["tracks"] == len(card["titles"]): break
        time.sleep(.15)
    if len(import_state["ids"]) != len(card["titles"]):
        raise RuntimeError(f"{cid}: browser accepted {len(import_state['ids'])} of {len(card['titles'])} audio sources; note={import_state['note']!r}; ids={import_state['ids']}")
    page.evaluate("""async ({titles,meta}) => { const c=MakerApp.audio; const ids=c.job.sourceOrder; if(ids.length!==titles.length) throw new Error('source/title count mismatch: '+ids.length+' vs '+titles.length); for(let i=0;i<ids.length;i++) await c.renameSource(ids[i],titles[i]); await c.updateMeta(meta); }""", {"titles": card["titles"], "meta": {"title": card["title"], "author": card["author"]}})
    planned = job_summary(page); report["planned"] = {"tracks": len(planned["tracks"]), "duration": planned["totalDuration"], "estimatedBytes": planned["estimatedBytes"], "cards": len(planned["forecast"]), "titles": [t["title"] for t in planned["tracks"]], "sourceFiles": len(planned["sources"])}
    print(f"[{cid}] audio import/probe {import_s:.1f}s · planned {len(planned['tracks'])} tracks / {planned['totalDuration']:.1f}s", flush=True)
    page.evaluate("""() => { window.__makerHeartbeat={last:performance.now(),maxGap:0,ticks:0}; window.__makerHeartbeatTimer=setInterval(()=>{const now=performance.now(),hb=window.__makerHeartbeat;hb.maxGap=Math.max(hb.maxGap,now-hb.last);hb.last=now;hb.ticks+=1;},50); }""")
    perf = click_run_and_measure(page, sampler, 1200 if cid == "bfg" else 300); summary = job_summary(page)
    report["audioPerformance"] = {k: perf[k] for k in ("wallSeconds", "appElapsedSeconds", "peakChromeWorkingSetMiB", "peakReportedJsHeapMiB", "eventLoopMaxGapMs", "eventLoopTimerTicks", "maxStatusPollRoundTripMs", "startedAt")}; report["audioPerformance"]["importSeconds"] = round(import_s, 3); report["audioPerformance"]["progressSamples"] = perf["progressSamples"]
    outdir = work / "outputs" / cid
    if outdir.exists(): shutil.rmtree(outdir)
    export_tracks(page, summary, outdir)
    analysis = analyse_audio(summary, outdir, card["titles"], card["audioInputs"], cid); report["audio"] = analysis
    page.evaluate("() => { window.scrollTo({top:0,left:0,behavior:'instant'}); const t=document.querySelector('#toast'); if(t) t.hidden=true; }"); page.wait_for_timeout(250)
    shots = work / "screenshots"; shots.mkdir(exist_ok=True); page.screenshot(path=str(shots / f"{cid}-audio-ready.png"), full_page=True)
    print(f"[{cid}] audio PASS? {not analysis['issues']} · wall {perf['wallSeconds']}s · {analysis['count']} outputs · preserved {analysis['preservedByteIdentical']} / reencoded {analysis['reencoded']} · app LUFS {analysis['ranges']['appLufs']} · issues {len(analysis['issues'])}", flush=True)
    if analysis["issues"]: print("  issues:", analysis["issues"][:10], flush=True)
    # ---------------- browser-only icons from real saved raw illustrations ----------------
    page.goto(base + "/web/maker/icons.html"); page.wait_for_selector('html[data-icon-ready="true"]', timeout=30000); page.wait_for_timeout(250)
    staged = card["iconStaging"]
    inputs = [str(Path(staged["iconStagingDir"]) / "toyo-icon-suggestions.json")] + [str(Path(staged["iconStagingDir"]) / x["fileName"]) for x in staged["iconInputs"]]
    page.locator("#iconSourceFiles").set_input_files(inputs); page.wait_for_timeout(500)
    if not page.locator("#btnIconGenerate").is_enabled(): raise RuntimeError(f"{cid}: icon generation button not enabled after real inputs")
    if page.locator("#iconCardTitle").input_value() != card["title"]: page.locator("#iconCardTitle").fill(card["title"]); page.locator("#iconCardTitle").dispatch_event("input")
    if page.locator("#iconCardAuthor").input_value() != card["author"]: page.locator("#iconCardAuthor").fill(card["author"]); page.locator("#iconCardAuthor").dispatch_event("input")
    gen0 = time.monotonic(); page.locator("#btnIconGenerate").click(); page.wait_for_selector("#btnIconZip:not([disabled])", timeout=180000); icon_seconds = time.monotonic() - gen0; page.wait_for_timeout(300)
    ist = page.evaluate("""() => {const s=IconStudio.getState();return {title:s.title,author:s.author,generating:s.generating,generated:s.generated,chapters:s.chapters.map(c=>({title:c.title,fileName:c.fileName,sourceSha256:c.sourceSha256,normalized:c.normalizedSide,suggested:c.suggestedRecipe,chosen:c.chosenKey,candidates:[...c.candidates.keys()],used:c.candidates.size,picked:c.chosenKey?{label:c.candidates.get(c.chosenKey).label,sha256:c.candidates.get(c.chosenKey).sha256,bytes:c.candidates.get(c.chosenKey).pngBytes.length,info:c.candidates.get(c.chosenKey).info}:null}))}}""")
    dl = work / "downloads"; dl.mkdir(exist_ok=True)
    sheet = dl / f"{cid}-browser-icons-sheet.png"; zip_path = dl / f"{cid}-browser-icons.zip"
    with page.expect_download(timeout=30000) as d: page.locator("#btnIconSheet").click()
    d.value.save_as(str(sheet))
    with page.expect_download(timeout=30000) as d: page.locator("#btnIconZip").click()
    d.value.save_as(str(zip_path)); page.wait_for_timeout(500)
    proof = page.evaluate("() => JSON.parse(localStorage.getItem('toyo-maker-icon-proof-v1')||'null')")
    icons = verify_icons(zip_path, sheet, staged, card["title"]); icons.update({"generationSeconds": round(icon_seconds, 3), "ui": {k: ist[k] for k in ("title", "author", "generated", "generating")}, "chapters": ist["chapters"], "proof": {"title": proof.get("title"), "count": proof.get("count"), "digest": proof.get("digest"), "candidates": proof.get("candidates")} if proof else None})
    report["icons"] = icons
    page.evaluate("() => { window.scrollTo({top:0,left:0,behavior:'instant'}); const t=document.querySelector('#iconToast'); if(t) t.hidden=true; }"); page.wait_for_timeout(250); page.screenshot(path=str(shots / f"{cid}-icons.png"), full_page=True)
    print(f"[{cid}] icons rendered {len(ist['chapters'])}×8={sum(x['used'] for x in ist['chapters'])} in {icon_seconds:.2f}s · chosen {sum(1 for x in ist['chapters'] if x['picked'])} · exact desktop pixel matches {icons['desktopExactPixelMatches']}/{icons['desktopPixelComparisons']} · issues {len(icons['issues'])}", flush=True)
    if icons["issues"]: print("  icon issues:", icons["issues"][:10], flush=True)
    # ---------------- mock publish review now binds real audio + browser-made icons ----------------
    page.goto(base + "/web/maker/#publish"); page.wait_for_selector('html[data-maker-ready="true"]', timeout=30000); page.wait_for_selector(".publish-card", timeout=15000); page.wait_for_timeout(700)
    review = page.evaluate("""() => ({jobStatus:MakerApp.audio.job?.status,doneTracks:MakerApp.audio.job?.tracks.filter(t=>t.status==='done').length,title:MakerApp.audio.job?.title,groups:document.querySelectorAll('.card-group').length,iconStrip:document.querySelectorAll('.icon-proof-strip img').length,iconLine:[...document.querySelectorAll('.review-cover-row p')].map(x=>x.textContent).find(x=>x.includes('Chapter icons'))||'',published:MakerApp.publish.provider._publishedCount(),confirmDisabled:document.querySelector('#publishConfirm').disabled})""")
    report["mockReview"] = review; page.screenshot(path=str(shots / f"{cid}-publish-review.png"), full_page=True)
    report["network"] = {"requestCount": len(requests), "external": sorted(set(u for u in requests if not (u.startswith(base + "/") or u.startswith("blob:") or u.startswith("data:")))), "consoleErrors": errors}
    report["completedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()); report["status"] = "passed" if not analysis["issues"] and not icons["issues"] and not errors and not report["network"]["external"] and review["jobStatus"] == "ready" and review["doneTracks"] == len(card["titles"]) and review["iconStrip"] > 0 and review["published"] == 0 else "needs-review"
    ctx.close(); return report


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--cards", default="bfg,blues"); ap.add_argument("--workdir", type=Path, default=WORK); ap.add_argument("--skip-audio", action="store_true"); ap.add_argument("--skip-icons", action="store_true"); ap.add_argument("--stage-only", action="store_true"); args = ap.parse_args()
    work = args.workdir.resolve(); work.mkdir(parents=True, exist_ok=True)
    staged = stage_inputs(work); (work / "staging-report.json").write_text(json.dumps(staged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"); print("Staged local real-card inputs under", work, flush=True)
    if args.stage_only: return 0
    before = {cid: snapshot_live(Path(staged[cid]["jobDir"])) for cid in ("bfg", "blues")}
    (work / "live-before.json").write_text(json.dumps(before, indent=2) + "\n", encoding="utf-8")
    result = {"status": "running", "realUserContent": True, "synthetic": False, "note": "Local-only real-card walkthrough. No Yoto API/server.py call, no credential use, no live card writes.", "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "cards": {}, "deletedSyntheticEightHour": {"inputDirDeleted": not (ROOT / "runtime/toyo-proof/eight-hour-book").exists(), "outputDirDeleted": not (ROOT / "runtime/toyo-proof/outputs/eight-hour-book").exists(), "freedBytes": 460806777 + 460822905, "detail": "Deleted runtime/toyo-proof/eight-hour-book (8 synthetic inputs) and runtime/toyo-proof/outputs/eight-hour-book (16 synthetic outputs). Small JSON test reports were retained as evidence."}}
    handler = functools.partial(QuietHandler, directory=str(ROOT)); server = LocalQuietServer(("127.0.0.1", 0), handler); base = f"http://127.0.0.1:{server.server_address[1]}"; threading.Thread(target=server.serve_forever, daemon=True).start(); sampler = MemorySampler(); sampler.start()
    try:
        with sync_playwright() as pw:
            kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-background-timer-throttling"]}
            if find_chrome(): kwargs["executable_path"] = find_chrome()
            browser = pw.chromium.launch(**kwargs); result["browserVersion"] = browser.version; result["browserExecutable"] = find_chrome() or "Playwright Chromium"
            try:
                for cid in [x.strip() for x in args.cards.split(",") if x.strip()]:
                    card = dict(staged[cid]); card["iconStaging"] = staged[cid]; result["cards"][cid] = run_card(browser, base, work, card, sampler, before)
                    (work / "real-card-results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            finally: browser.close()
    finally: sampler.stop(); server.shutdown(); server.server_close()
    after = {cid: snapshot_live(Path(staged[cid]["jobDir"])) for cid in ("bfg", "blues")}; result["liveCardSnapshotUnchanged"] = before == after; result["liveBeforeFileCount"] = sum(len(v["files"]) for v in before.values()); result["liveAfterMatchesBefore"] = {cid: before[cid] == after[cid] for cid in before}
    result["status"] = "passed" if all(v.get("status") == "passed" for v in result["cards"].values()) and result["liveCardSnapshotUnchanged"] else "needs-review"; result["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()); (work / "real-card-results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # Small user-facing local deliverables (ignored by git; never added to TOYO review packages).
    DELIVER.mkdir(parents=True, exist_ok=True)
    for cid in ("bfg", "blues"):
        if cid in result["cards"]:
            for src, name in [(work / "downloads" / f"{cid}-browser-icons-sheet.png", f"{cid}-browser-icons-sheet.png"), (work / "downloads" / f"{cid}-browser-icons.zip", f"{cid}-browser-icons.zip"), (work / "screenshots" / f"{cid}-icons.png", f"{cid}-icon-studio.png"), (work / "screenshots" / f"{cid}-publish-review.png", f"{cid}-mock-review.png")]:
                if src.is_file(): shutil.copyfile(src, DELIVER / name)
    shutil.copyfile(work / "real-card-results.json", DELIVER / "real-card-results.json"); (DELIVER / "staging-report.json").write_text(json.dumps(staged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"RESULT {result['status']} · live snapshot unchanged: {result['liveCardSnapshotUnchanged']} · {work / 'real-card-results.json'}", flush=True)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
