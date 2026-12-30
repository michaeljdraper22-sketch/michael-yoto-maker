"""Real-Chrome acceptance + measured audio proof for TOYO Maker.

This is a software test. It uses original synthetic tones only, runs the
member-facing static app on a local loopback server, and exports results for
ffprobe/ffmpeg verification on the test side. It never sends media to GitHub
Actions, Cloudflare or any third party.

Install test extras: pip install playwright psutil ; ffmpeg/ffprobe on PATH.
Generate fixtures: python tests/toyo_audio_fixture.py full --workdir runtime/toyo-proof
Run: python tests/toyo_audio_browser_proof.py --scenarios all
Quick smoke: python tests/toyo_audio_browser_proof.py --scenarios ten-minute,high-crest
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import json
import math
import os
import platform
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
from playwright.sync_api import sync_playwright

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORK = ROOT / "runtime" / "toyo-proof"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
CHROME_CANDIDATES = [
    os.environ.get("TOYO_CHROME"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class MemorySampler(threading.Thread):
    """Closest reliable cross-process memory proxy: sum Chrome working sets."""
    def __init__(self, interval=0.2):
        super().__init__(daemon=True)
        self.interval = interval
        self.lock = threading.Lock()
        self.peak = 0
        self.peak_count = 0
        self.current = 0
        self._stop = threading.Event()
        self.root = psutil.Process() if psutil else None

    def reset(self):
        with self.lock:
            self.peak = 0
            self.peak_count = 0
            self.current = 0

    def run(self):
        while not self._stop.is_set():
            if self.root:
                total = 0; count = 0
                try:
                    for p in self.root.children(recursive=True):
                        try:
                            if "chrome" not in p.name().lower() and "msedge" not in p.name().lower():
                                continue
                            total += p.memory_info().rss; count += 1
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass
                except Exception:
                    pass
                with self.lock:
                    self.current = total
                    if total > self.peak:
                        self.peak = total; self.peak_count = count
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()


def find_chrome():
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def wait_python(page, expression, timeout, interval=0.08):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = page.evaluate(expression)
            if last:
                return last
        except Exception as exc:
            last = f"evaluate error: {exc}"
        time.sleep(interval)
    raise TimeoutError(f"Condition not reached: {expression!r}; last={last!r}")


def job_summary(page):
    return page.evaluate("""() => {
      const c = MakerApp.audio, j = c.job;
      if (!j) return null;
      return { id:j.id, status:j.status, title:j.title, author:j.author, createdAt:j.createdAt, updatedAt:j.updatedAt,
        lastError:j.lastError||'', sourceOrder:j.sourceOrder,
        sources:j.sourceOrder.map(id=>{const s=j.sources[id];return {id:s.id,fileName:s.fileName,duration:s.duration,sha256:s.sha256,fileSize:s.fileSize,originalChannels:s.originalChannels,decodedSampleRate:s.decodedSampleRate};}),
        totalDuration:j.totalDuration,totalFrames:j.totalFrames,estimatedBytes:j.estimatedBytes,
        forecast:j.forecast,finalCards:j.finalCards||null,
        tracks:j.tracks.map(t=>({id:t.id,number:t.number,title:t.title,sourceId:t.sourceId,outputName:t.outputName,plannedDuration:t.plannedDuration,plannedOutputFrames:t.plannedOutputFrames,status:t.status,size:t.size,sha256:t.sha256,verifiedFrames:t.verifiedFrames,verifiedSampleRate:t.verifiedSampleRate,duration:t.duration,verifiedLufs:t.verifiedLufs,verifiedPeakDb:t.verifiedPeakDb,framesMatch:t.framesMatch,preserved:t.preserved||false,originalLufs:t.originalLufs,originalPeakDb:t.originalPeakDb,gainDb:t.gainDb,useLimiter:t.useLimiter||false,maxAttenuationDb:t.maxAttenuationDb||0,limitedSamples:t.limitedSamples||0,preEncodeLufs:t.preEncodeLufs,reason:t.reason||''})),
        runtime:{running:c.runtime.running,startedAt:c.runtime.startedAt,elapsedMs:c.runtime.startedAt?(performance.now()-c.runtime.startedAt):0,activeSourceIds:[...c.runtime.sourceStats.keys()],fileMapSize:c.files.size}
      };
    }""")


def launch_browser(pw):
    executable = find_chrome()
    kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-background-timer-throttling"]}
    if executable:
        kwargs["executable_path"] = executable
    return pw.chromium.launch(**kwargs)


def new_page(ctx, base_url, errors, requests):
    page = ctx.new_page()
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("request", lambda r: requests.append(r.url))
    page.goto(base_url + "/web/maker/#audio", wait_until="load")
    page.wait_for_selector('html[data-maker-ready="true"]', timeout=30000)
    page.evaluate("""() => {
      window.__makerHeartbeat = {last: performance.now(), maxGap: 0, ticks: 0};
      window.__makerHeartbeatTimer = setInterval(() => {
        const now = performance.now(), hb = window.__makerHeartbeat;
        hb.maxGap = Math.max(hb.maxGap, now - hb.last); hb.last = now; hb.ticks += 1;
      }, 50);
    }""")
    return page


def click_run_and_measure(page, sampler, timeout_seconds):
    sampler.reset()
    wall0 = time.monotonic()
    snaps = []
    max_poll_ms = 0.0
    page.locator("#btnRunAudio").click()
    deadline = time.monotonic() + timeout_seconds
    last_state = None
    while time.monotonic() < deadline:
        t0 = time.perf_counter()
        last_state = page.evaluate("""() => {
          const c=MakerApp.audio, j=c.job, p=c._progressObject();
          return {status:j.status,lastError:j.lastError||'',running:c.runtime.running,phase:p.phase,processedFrames:p.processedFrames,totalFrames:p.totalFrames,doneTracks:p.doneTracks,speed:p.speed,elapsedSeconds:p.elapsedSeconds,completedBytes:p.completedBytes,activeSources:p.activeSources.map(s=>({stage:s.stage,detail:s.detail,processed:s.processed,total:s.total,state:s.state})),jsHeap:performance.memory?performance.memory.usedJSHeapSize:null};
        }""")
        elapsed_ms = (time.perf_counter() - t0) * 1000
        max_poll_ms = max(max_poll_ms, elapsed_ms)
        if len(snaps) == 0 or time.monotonic() - wall0 - (snaps[-1]["_at"] if snaps else 0) >= 2.0:
            snaps.append({**last_state, "_at": round(time.monotonic() - wall0, 3)})
        if last_state["status"] in ("ready", "error", "cancelled"):
            break
        time.sleep(0.45)
    wall = time.monotonic() - wall0
    if not last_state or last_state["status"] not in ("ready", "error", "cancelled"):
        raise TimeoutError(f"Conversion did not finish within {timeout_seconds}s; last={last_state}")
    if last_state["status"] != "ready":
        raise RuntimeError(f"Conversion ended {last_state['status']}: {last_state['lastError']}")
    hb = page.evaluate("() => ({...window.__makerHeartbeat, interval: 50})")
    with sampler.lock:
        peak_bytes, peak_count = sampler.peak, sampler.peak_count
    return {
        "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - wall)),
        "wallSeconds": round(wall, 3), "appElapsedSeconds": round(last_state["elapsedSeconds"], 3),
        "peakChromeWorkingSetMiB": round(peak_bytes / 1048576, 1), "peakChromeProcessCount": peak_count,
        "peakReportedJsHeapMiB": round(max([(s["jsHeap"] or 0) for s in snaps] + [0]) / 1048576, 1),
        "eventLoopMaxGapMs": round(hb["maxGap"], 1), "eventLoopTimerTicks": hb["ticks"],
        "maxStatusPollRoundTripMs": round(max_poll_ms, 1),
        "progressSamples": snaps,
    }


def export_tracks(page, summary, outdir):
    outdir.mkdir(parents=True, exist_ok=True)
    exported = []
    for t in summary["tracks"]:
        dest = outdir / t["outputName"]
        if dest.exists():
            dest.unlink()
        with page.expect_download(timeout=180000) as download_event:
            page.evaluate("(id) => MakerApp.audio.exportTrack(id)", t["id"])
        download = download_event.value
        download.save_as(str(dest))
        exported.append(str(dest))
    return exported


def ffprobe(path):
    proc = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], capture_output=True, check=True)
    return json.loads(proc.stdout.decode("utf-8", "replace"))


_SUMMARY_CACHE = {}
def ffmpeg_ebur128(path, cache={}):
    key = (str(path), os.path.getmtime(path), os.path.getsize(path))
    if key in cache:
        return cache[key]
    proc = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", str(path), "-filter_complex", "ebur128=peak=true", "-f", "null", "-"], capture_output=True)
    text = proc.stderr.decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg ebur128 failed for {path}: {text[-500:]}")
    marker = text.rfind("Summary:")
    tail = text[marker:] if marker >= 0 else text
    import re
    m = re.search(r"Integrated loudness:\s*\n\s*I:\s*(-?[\d.]+)\s*LUFS", tail)
    p = re.search(r"True peak:\s*\n\s*Peak:\s*(-?[\d.]+)\s*dBFS", tail)
    lra = re.search(r"LRA:\s*(-?[\d.]+)\s*LU", tail)
    if not m or not p:
        raise RuntimeError(f"Could not parse ffmpeg EBU summary for {path}: {tail[-400:]}")
    value = {"integratedLufs": float(m.group(1)), "truePeakDbfs": float(p.group(1)), "lraLu": float(lra.group(1)) if lra else None}
    cache[key] = value
    return value


def decode_window(path, start_seconds=60.0, duration=2.0, sr=44100):
    proc = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", str(start_seconds), "-i", str(path), "-t", str(duration), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(proc.stdout, dtype="<f4").astype(np.float64)


def detect_tone(path, duration_seconds=None, sr=44100):
    start = 60.0 if (duration_seconds is None or duration_seconds > 90) else min(2.0, duration_seconds * .25)
    data = decode_window(path, start, 2.0, sr)
    if len(data) < sr // 2:
        raise RuntimeError(f"Too few decoded samples for frequency probe: {path}")
    data = data - data.mean()
    spectrum = np.abs(np.fft.rfft(data * np.hanning(len(data))))
    freqs = np.fft.rfftfreq(len(data), 1.0 / sr)
    mask = (freqs >= 60) & (freqs <= 1800)
    idx = np.argmax(spectrum[mask])
    peak = float(freqs[mask][idx])
    # Purity = energy in a +-4 Hz band around the strongest tone / all audio energy.
    band = (freqs >= peak - 4) & (freqs <= peak + 4)
    purity = float(np.sum(spectrum[band] ** 2) / np.sum(spectrum[mask] ** 2))
    return {"detectedHz": peak, "purity": round(purity, 3), "rmsDbfs": round(20 * math.log10(max(1e-12, math.sqrt(float(np.mean(data * data))))), 2)}


def analyze_book(summary, outdir, expected_frequencies, meta, check_peak=True, loudness_tolerance=1.0):
    issues = []
    rows = []
    total_frames = 0
    for i, t in enumerate(summary["tracks"]):
        path = outdir / t["outputName"]
        if not path.is_file():
            issues.append(f"missing exported output {path}"); continue
        row = {"number": t["number"], "title": t["title"], "file": path.name}
        try:
            probe = ffprobe(path)
            stream = next(s for s in probe["streams"] if s["codec_type"] == "audio")
            fmt = probe["format"]; tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
            size = path.stat().st_size; digest = sha256_file(path)
            ebu = ffmpeg_ebur128(path)
            row.update({"size": size, "sha256": digest, "ffprobeDuration": float(fmt.get("duration", 0)), "ffprobeBitRate": int(stream.get("bit_rate") or fmt.get("bit_rate") or 0), "ffprobeCodec": stream.get("codec_name"), "ffprobeSampleRate": int(stream.get("sample_rate", 0)), "ffprobeChannels": int(stream.get("channels", 0)), "ffmpegLufs": ebu["integratedLufs"], "ffmpegTruePeakDbfs": ebu["truePeakDbfs"], "appLufs": round(t["verifiedLufs"], 3), "appSamplePeakDbfs": round(t["verifiedPeakDb"], 3), "appVerifiedFrames": t["verifiedFrames"], "preserved": t["preserved"], "gainDb": round(t["gainDb"], 3), "useLimiter": t["useLimiter"]})
            total_frames += t["verifiedFrames"]
            if digest != t["sha256"]: issues.append(f"track {t['number']}: browser SHA-256 differs from exported file")
            if size != t["size"]: issues.append(f"track {t['number']}: size differs")
            if stream.get("codec_name") != "mp3": issues.append(f"track {t['number']}: codec {stream.get('codec_name')}")
            if int(stream.get("sample_rate", 0)) != 44100 or int(stream.get("channels", 0)) != 1: issues.append(f"track {t['number']}: not mono 44.1 kHz")
            if int(stream.get("bit_rate") or 0) != 128000: issues.append(f"track {t['number']}: stream bitrate {stream.get('bit_rate')} expected 128000")
            if t["verifiedFrames"] != t["plannedOutputFrames"]: issues.append(f"track {t['number']}: verified frames {t['verifiedFrames']} != planned {t['plannedOutputFrames']}")
            if abs(float(fmt.get("duration", 0)) - t["verifiedFrames"] / 44100) > 0.06: issues.append(f"track {t['number']}: ffprobe duration differs from frame count")
            if tags.get("title") != t["title"]: issues.append(f"track {t['number']}: ID3 title {tags.get('title')!r} != {t['title']!r}")
            if tags.get("album") != meta["title"]: issues.append(f"track {t['number']}: album tag {tags.get('album')!r} != {meta['title']!r}")
            if tags.get("artist") != meta["author"]: issues.append(f"track {t['number']}: artist tag {tags.get('artist')!r} != {meta['author']!r}")
            if tags.get("track") != f"{t['number']}/{len(summary['tracks'])}": issues.append(f"track {t['number']}: track tag {tags.get('track')!r}")
            if abs(t["verifiedLufs"] - (-16.0)) > loudness_tolerance: issues.append(f"track {t['number']}: app loudness {t['verifiedLufs']:.3f} outside target ±{loudness_tolerance} LU")
            if abs(ebu["integratedLufs"] - (-16.0)) > loudness_tolerance: issues.append(f"track {t['number']}: ffmpeg loudness {ebu['integratedLufs']} outside target ±{loudness_tolerance} LU")
            if abs(ebu["integratedLufs"] - t["verifiedLufs"]) > 0.22: issues.append(f"track {t['number']}: app/ffmpeg loudness differ by >0.22 LU")
            if check_peak and ebu["truePeakDbfs"] > -1.5 + 0.051: issues.append(f"track {t['number']}: ffmpeg true peak {ebu['truePeakDbfs']} exceeds -1.5 dBFS provisional ceiling")
            if check_peak and t["verifiedPeakDb"] > -1.5: issues.append(f"track {t['number']}: decoded sample peak {t['verifiedPeakDb']:.2f} exceeds -1.5 dBFS")
            if expected_frequencies is not None:
                expected = expected_frequencies[i]
                tone = detect_tone(path, t["duration"])
                row["tone"] = tone; row["expectedFrequencyHz"] = expected
                if abs(tone["detectedHz"] - expected) > 3.0: issues.append(f"track {t['number']}: audio tone {tone['detectedHz']} Hz does not match expected order frequency {expected} Hz")
                if tone["purity"] < 0.8: issues.append(f"track {t['number']}: tone purity unexpectedly low {tone['purity']}")
        except Exception as exc:
            issues.append(f"track {t['number']}: analysis exception {exc}")
        rows.append(row)
    return {"tracks": rows, "totalFrames": total_frames, "totalDurationSeconds": round(total_frames / 44100, 6), "issues": issues}


def decode_tail_f32(path, n_samples, sr=44100):
    proc = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    buf = bytearray(); need = n_samples * 4
    while True:
        chunk = proc.stdout.read(4 * 32768)
        if not chunk: break
        buf.extend(chunk)
        if len(buf) > need: del buf[:len(buf) - need]
    stderr = proc.stderr.read(); proc.wait()
    if proc.returncode != 0 or len(buf) < need: raise RuntimeError(f"decode_tail failed: {stderr[-300:]!r}")
    return np.frombuffer(buf[-need:], dtype="<f4").astype(np.float64)


def decode_head_f32(path, n_samples, sr=44100):
    proc = subprocess.Popen([FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    need = n_samples * 4; buf = bytearray()
    while len(buf) < need:
        chunk = proc.stdout.read(need - len(buf))
        if not chunk: break
        buf.extend(chunk)
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
    if len(buf) < need: raise RuntimeError("decode_head returned too few samples")
    return np.frombuffer(buf[:need], dtype="<f4").astype(np.float64)


def analyze_join(track_a, track_b, boundary_frames, frequency):
    sr = 44100; n = 22050; omega = 2 * math.pi * frequency / sr
    tail = decode_tail_f32(track_a, n, sr); head = decode_head_f32(track_b, n, sr)
    k_tail = np.arange(-n, 0, dtype=np.float64); k_head = np.arange(0, n, dtype=np.float64)
    c_tail = np.mean(tail * np.exp(-1j * omega * k_tail)); c_head = np.mean(head * np.exp(-1j * omega * k_head))
    phase_deg = float(np.angle(c_head * np.conj(c_tail)) * 180 / math.pi)
    amp_ratio = float(abs(c_head) / abs(c_tail))
    rms_tail = math.sqrt(float(np.mean(tail * tail))); rms_head = math.sqrt(float(np.mean(head * head)))
    result = {"boundaryFrame": boundary_frames, "windowSamplesPerSide": n, "frequencyHz": frequency, "phaseErrorDegrees": round(phase_deg, 3), "amplitudeRatioAfterBefore": round(amp_ratio, 4), "rmsRatioDb": round(20 * math.log10(rms_head / rms_tail), 3), "rmsTailDbfs": round(20 * math.log10(rms_tail), 2), "rmsHeadDbfs": round(20 * math.log10(rms_head), 2)}
    result["pass"] = abs(phase_deg) < 12 and abs(20 * math.log10(amp_ratio)) < 0.7
    return result


def external_requests(requests, base_url):
    allowed = base_url.rstrip("/")
    return sorted(set(u for u in requests if not (u.startswith(allowed + "/") or u.startswith("data:") or u.startswith("blob:"))))


def scenario_book(browser, base_url, work, manifest, name, files, expected_frequencies, meta, sampler, timeout_s=900):
    print(f"[{name}] starting: {len(files)} source(s)", flush=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
    errors, requests = [], []
    page = new_page(ctx, base_url, errors, requests)
    sampler.reset(); import_start = time.monotonic()
    page.locator("#audioFileInput").set_input_files([str(f) for f in files])
    page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=max(120000, len(files) * 45000))
    import_seconds = time.monotonic() - import_start
    with sampler.lock: import_peak = sampler.peak
    page.evaluate("(m) => MakerApp.audio.updateMeta(m)", meta)
    planned = job_summary(page)
    if planned["status"] != "planned": raise RuntimeError(f"expected planned, got {planned['status']}: {planned['lastError']}")
    if len(planned["tracks"]) != len(expected_frequencies):
        raise RuntimeError(f"planned {len(planned['tracks'])} tracks, expected {len(expected_frequencies)}")
    print(f"[{name}] import/probe {import_seconds:.1f}s; planned {len(planned['tracks'])} track(s), {planned['totalDuration']:.1f}s, {planned['estimatedBytes']/1048576:.1f} MiB, {len(planned['forecast'])} card(s)", flush=True)
    perf = click_run_and_measure(page, sampler, timeout_s)
    summary = job_summary(page)
    print(f"[{name}] conversion wall {perf['wallSeconds']}s; peak Chrome WS {perf['peakChromeWorkingSetMiB']} MiB; event-loop max gap {perf['eventLoopMaxGapMs']} ms; downloading {len(summary['tracks'])} tracks", flush=True)
    outdir = work / "outputs" / name
    if outdir.exists(): shutil.rmtree(outdir)
    exported = export_tracks(page, summary, outdir)
    analysis = analyze_book(summary, outdir, expected_frequencies, meta)
    join = None
    if name == "unmarked-65min":
        join = analyze_join(str(outdir / summary["tracks"][0]["outputName"]), str(outdir / summary["tracks"][1]["outputName"]), summary["tracks"][0]["verifiedFrames"], expected_frequencies[0])
        if not join["pass"]: analysis["issues"].append(f"join continuity outside tolerance: {join}")
    perf["progressSamples"] = perf["progressSamples"]  # already compact snapshots; actual detailed snapshots kept below
    result = {"name": name, "fixture": [str(Path(f).name) for f in files], "expectedFrequencyOrderHz": expected_frequencies,
              "importSeconds": round(import_seconds, 3), "importPeakChromeWorkingSetMiB": round(import_peak / 1048576, 1),
              "inputBytes": sum(Path(f).stat().st_size for f in files), "performance": perf, "planned": {"tracks": len(planned["tracks"]), "duration": planned["totalDuration"], "estimatedBytes": planned["estimatedBytes"], "forecastCards": len(planned["forecast"])},
              "job": summary, "exported": exported, "analysis": analysis, "join": join, "httpRequests": len(requests), "externalRequests": external_requests(requests, base_url), "consoleErrors": errors}
    if analysis["issues"]: raise AssertionError(f"{name}: verification issues: {analysis['issues']}")
    if errors: raise AssertionError(f"{name}: browser errors: {errors}")
    if result["externalRequests"]: raise AssertionError(f"{name}: external requests: {result['externalRequests']}")
    print(f"[{name}] PASS: {len(summary['tracks'])} verified/exported tracks; LUFS range {min(r['ffmpegLufs'] for r in analysis['tracks'])}..{max(r['ffmpegLufs'] for r in analysis['tracks'])}; total {analysis['totalDurationSeconds']}s", flush=True)
    ctx.close()
    result.pop("job", None)  # avoid duplicating the large raw summary in the report; keep a compact copy under summary
    result["summary"] = {"title": summary["title"], "author": summary["author"], "totalDuration": summary["totalDuration"], "finalCards": summary["finalCards"], "tracks": [{k: t[k] for k in ("number", "title", "duration", "size", "sha256", "verifiedLufs", "verifiedPeakDb", "preserved", "useLimiter")} for t in summary["tracks"]]}
    return result


def scenario_high_crest(browser, base_url, work, sampler):
    name = "high-crest-limiter"; print(f"[{name}] starting", flush=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True); errors, requests = [], []
    page = new_page(ctx, base_url, errors, requests); file = work / "high-crest-32s.mp3"
    page.locator("#audioFileInput").set_input_files(str(file)); page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=30000)
    meta = {"title": "TOYO Maker limiter proof", "author": "Original Synthetic Fixtures"}; page.evaluate("(m) => MakerApp.audio.updateMeta(m)", meta)
    perf = click_run_and_measure(page, sampler, 120); summary = job_summary(page)
    outdir = work / "outputs" / name
    if outdir.exists(): shutil.rmtree(outdir)
    export_tracks(page, summary, outdir)
    # Freeze app-side limiter metrics before summarize() strips the job below.
    raw_tracks = {t["number"]: t for t in summary["tracks"]}
    analysis = analyze_book(summary, outdir, None, meta)
    t = raw_tracks[1]
    if not t["useLimiter"]: analysis["issues"].append("limiter was not engaged on high-crest fixture")
    if t["limitedSamples"] <= 0 or t["maxAttenuationDb"] <= 0: analysis["issues"].append("limiter reported no attenuation")
    if analysis["issues"]: raise AssertionError(analysis["issues"])
    if errors: raise AssertionError(errors)
    ctx.close()
    result = {"name": name, "performance": perf, "analysis": analysis, "limiter": {"originalLufs": t["originalLufs"], "originalPeakDb": t["originalPeakDb"], "gainDb": t["gainDb"], "preEncodeLufs": t["preEncodeLufs"], "maxAttenuationDb": t["maxAttenuationDb"], "limitedSamples": t["limitedSamples"], "reason": t["reason"]}, "externalRequests": external_requests(requests, base_url), "consoleErrors": errors}
    print(f"[{name}] PASS: input {t['originalLufs']:.2f} LUFS; limiter max attenuation {t['maxAttenuationDb']:.2f} dB; output {t['verifiedLufs']:.2f} LUFS", flush=True)
    return result


def scenario_pass_through(browser, base_url, work, sampler):
    name = "pass-through"; print(f"[{name}] starting", flush=True)
    source = work / "outputs" / "ten-minute" / next((work / "outputs" / "ten-minute").glob("*.mp3")).name if (work / "outputs" / "ten-minute").exists() and list((work / "outputs" / "ten-minute").glob("*.mp3")) else None
    if not source or not source.is_file(): raise RuntimeError("pass-through scenario needs ten-minute exported output first")
    # Feed the already-compliant output back under a neutral chapter filename.
    feed = work / "already-compliant-10min.mp3"; shutil.copyfile(source, feed)
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True); errors, requests = [], []
    page = new_page(ctx, base_url, errors, requests)
    page.locator("#audioFileInput").set_input_files(str(feed)); page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=30000)
    meta = {"title": "Pass-through proof", "author": "Original Synthetic Fixtures"}; page.evaluate("(m) => MakerApp.audio.updateMeta(m)", meta)
    perf = click_run_and_measure(page, sampler, 120); summary = job_summary(page); t = summary["tracks"][0]
    outdir = work / "outputs" / name
    if outdir.exists(): shutil.rmtree(outdir)
    export_tracks(page, summary, outdir)
    out_file = outdir / t["outputName"]; source_hash = sha256_file(feed); out_hash = sha256_file(out_file)
    issues = []
    if not t["preserved"]: issues.append("already-compliant input was not marked preserved")
    if source_hash != out_hash or source_hash != t["sha256"]: issues.append("preserved output bytes differ from input")
    if t["gainDb"] != 0: issues.append("preserved track was assigned non-zero gain")
    if errors: issues.extend(errors)
    if issues: raise AssertionError(issues)
    ctx.close()
    result = {"name": name, "performance": perf, "inputSha256": source_hash, "outputSha256": out_hash, "preserved": t["preserved"], "reason": t["reason"], "measuredLufs": t["verifiedLufs"], "measuredPeakDb": t["verifiedPeakDb"], "bytesReencoded": 0, "consoleErrors": errors}
    print(f"[{name}] PASS: byte-identical preserved output ({t['reason']})", flush=True)
    return result


def scenario_resume(browser, base_url, work, sampler):
    name = "resume-after-tab-close"; print(f"[{name}] starting", flush=True)
    small = ROOT / "web" / "maker" / "sample" / "01 - The Lantern Wakes.mp3"; large = work / "ten-minute-48k-stereo.mp3"
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True); errors, requests = [], []
    page = new_page(ctx, base_url, errors, requests)
    page.locator("#audioFileInput").set_input_files([str(small), str(large)]); page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=60000)
    page.evaluate("(m) => MakerApp.audio.updateMeta(m)", {"title": "Resume proof", "author": "Original Synthetic Fixtures"})
    planned = job_summary(page); assert len(planned["tracks"]) == 2
    page.locator("#btnRunAudio").click()
    first_done = wait_python(page, "() => {const j=MakerApp.audio.job; return j.tracks[0].status==='done' && j.tracks[1].status!=='done' && MakerApp.audio.runtime.running}", 30000, .05)
    # Let the metadata transaction finish, then close the tab without calling cancel.
    time.sleep(.8)
    before = job_summary(page); first = before["tracks"][0]
    if first["status"] != "done" or before["tracks"][1]["status"] == "done": raise RuntimeError("Resume setup did not catch one completed + one unfinished track")
    page.close(run_before_unload=True); time.sleep(1.2)
    errors2, requests2 = [], []
    page = new_page(ctx, base_url, errors2, requests2)
    paused = job_summary(page)
    issues = []
    if paused["status"] != "paused": issues.append(f"expected paused after reload, got {paused['status']}")
    if paused["tracks"][0]["status"] != "done": issues.append("completed track was not kept")
    if paused["tracks"][1]["status"] == "done": issues.append("unfinished track unexpectedly done")
    if paused["runtime"]["fileMapSize"] != 0: issues.append("source files should not persist after tab close")
    if paused["tracks"][0]["sha256"] != first["sha256"]: issues.append("completed output changed across reload")
    reselect_visible = page.locator("[data-reselect]").count() > 0
    if not reselect_visible: issues.append("reselect UI not shown")
    # Reselect only the unfinished source; full SHA-256 identity must match.
    page.locator("#audioFileInput").set_input_files(str(large))
    wait_python(page, "() => MakerApp.audio.files.size===1 && !MakerApp.audio.runtime.busy", 30000, .1)
    bound = page.evaluate("() => ({note:MakerApp.audio.runtime.note, files:MakerApp.audio.files.size, keys:[...MakerApp.audio.files.keys()]})")
    if bound["files"] != 1 or "matched" not in bound["note"].lower(): issues.append(f"identity match note missing: {bound}")
    perf = click_run_and_measure(page, sampler, 180); after = job_summary(page)
    if after["tracks"][0]["sha256"] != first["sha256"] or after["tracks"][0]["verifiedFrames"] != first["verifiedFrames"]: issues.append("already completed track was rewritten")
    if any(t["status"] != "done" for t in after["tracks"]): issues.append("not all tracks done after resume")
    if len(perf["progressSamples"][0]["activeSources"]) > 1: issues.append("resume unexpectedly launched multiple source workers")
    if perf["progressSamples"][0]["doneTracks"] < 1: issues.append("resume progress did not start from the retained completed-track count")
    if errors or errors2: issues.extend(errors + errors2)
    if issues: raise AssertionError(issues)
    ctx.close()
    result = {"name": name, "beforeClose": {"jobStatus": before["status"], "trackStatuses": [t["status"] for t in before["tracks"]], "completedSha256": first["sha256"], "completedVerifiedFrames": first["verifiedFrames"]}, "afterReopen": {"jobStatus": paused["status"], "trackStatuses": [t["status"] for t in paused["tracks"]], "boundFiles": paused["runtime"]["fileMapSize"], "reselectUiVisible": reselect_visible}, "identityMatchNote": bound["note"], "resume": perf, "afterResume": {"jobStatus": after["status"], "trackStatuses": [t["status"] for t in after["tracks"]], "completedSha256Unchanged": after["tracks"][0]["sha256"] == first["sha256"], "verifiedFrames": [t["verifiedFrames"] for t in after["tracks"]]}, "sourceIdsActiveOnResume": perf["progressSamples"][0]["activeSources"], "consoleErrors": errors + errors2}
    print(f"[{name}] PASS: reopened paused with 1 retained verified track; SHA-256 matched reselected source; resumed only unfinished work in {perf['wallSeconds']}s", flush=True)
    return result


def scenario_cancel(browser, base_url, work, sampler):
    name = "cancel-and-cleanup"; print(f"[{name}] starting", flush=True)
    large = work / "ten-minute-48k-stereo.mp3"; ctx = browser.new_context(viewport={"width": 1440, "height": 1000}); errors, requests = [], []
    page = new_page(ctx, base_url, errors, requests); page.locator("#audioFileInput").set_input_files(str(large)); page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=30000)
    page.locator("#btnRunAudio").click()
    wait_python(page, "() => {const c=MakerApp.audio,s=[...c.runtime.sourceStats.values()][0];return c.runtime.running && s && s.stage==='Encoding' && (s.processed||0)>0}", 60000, .05)
    before = page.evaluate("async()=>({running:MakerApp.audio.runtime.running,temp:await MakerApp.audio.temporaryUsage(),status:MakerApp.audio.job.status})")
    t0 = time.perf_counter(); page.locator("#btnCancelAudio").click(); clicked_ms = (time.perf_counter() - t0) * 1000
    wait_python(page, "() => MakerApp.audio.job.status==='cancelled' && !MakerApp.audio.runtime.running", 5000, .02)
    cancelled_ms = (time.perf_counter() - t0) * 1000
    final = page.evaluate("async()=>({temp:await MakerApp.audio.temporaryUsage(),status:MakerApp.audio.job.status,statuses:MakerApp.audio.job.tracks.map(t=>t.status),running:MakerApp.audio.runtime.running,workers:MakerApp.audio.workers.size})")
    # allow async partial cleanup loop to finish
    for _ in range(80):
        final = page.evaluate("async()=>({temp:await MakerApp.audio.temporaryUsage(),status:MakerApp.audio.job.status,statuses:MakerApp.audio.job.tracks.map(t=>t.status),running:MakerApp.audio.runtime.running,workers:MakerApp.audio.workers.size})")
        if final["temp"]["files"] == 0: break
        time.sleep(.1)
    issues = []
    if before["temp"]["files"] < 1: issues.append("no partial output was present before cancel; cancellation happened too early")
    if final["temp"]["files"] != 0 or final["temp"]["bytes"] != 0: issues.append(f"partial files remain after cleanup: {final['temp']}")
    if final["status"] != "cancelled" or final["running"] or final["workers"]: issues.append("runtime not cleanly stopped")
    if errors: issues.extend(errors)
    if issues: raise AssertionError(issues)
    ctx.close()
    result = {"name": name, "beforeCancel": before, "cancelDispatchedMs": round(clicked_ms, 2), "cancelledStateObservedMs": round(cancelled_ms, 2), "afterCleanup": final, "consoleErrors": errors}
    print(f"[{name}] PASS: partial {before['temp']['bytes']} bytes present before cancel; state cancelled in {cancelled_ms:.1f} ms; partial files cleaned to {final['temp']['bytes']} bytes", flush=True)
    return result


def scenario_low_storage(browser, base_url, work):
    name = "low-storage-advisory"; print(f"[{name}] starting", flush=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000}); errors, requests = [], []
    ctx.add_init_script("StorageManager.prototype.estimate = async function(){ return {quota: 4000000, usage: 0}; };")
    page = new_page(ctx, base_url, errors, requests)
    page.set_default_timeout(15000)
    page.locator("#audioFileInput").set_input_files(str(work / "ten-minute-48k-stereo.mp3")); page.wait_for_selector("#audioWorkspace:not([hidden])", timeout=30000)
    wait_python(page, "() => {const el=document.querySelector('#storageNote');return el && el.textContent.includes('Not enough reported headroom')}", 12000, .15)
    note = page.locator("#storageNote").inner_text(); disabled = page.locator("#btnRunAudio").is_disabled(); status = page.locator(".status-copy small").inner_text()
    if not disabled: raise AssertionError("Start button was not disabled under reported low headroom")
    if errors: raise AssertionError(errors)
    ctx.close()
    print(f"[{name}] PASS: UI refused to start with simulated 4 MB quota; showed meaningful storage guidance", flush=True)
    return {"name": name, "method": "test-injected navigator.storage.estimate returning 4,000,000-byte quota; advisory UI guard only, not physical disk exhaustion", "storageNote": note, "runButtonDisabled": disabled, "statusDetail": status, "errors": errors}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--scenarios", default="all", help="comma list or all; available ten-minute,high-crest,one-hour,unmarked-65min,eight-hour-book,pass-through,resume,cancel,low-storage")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    work = args.workdir.resolve(); work.mkdir(parents=True, exist_ok=True)
    output = args.output or work / "browser-proof-results.json"
    manifest = json.loads((work / "fixture-manifest.json").read_text(encoding="utf-8")) if (work / "fixture-manifest.json").exists() else {}
    handler = functools.partial(QuietHandler, directory=str(ROOT))
    server = ThreadedServer(("127.0.0.1", args.port), handler)
    port = server.server_address[1]; base_url = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    results = {"startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "syntheticOnly": True, "memberMediaSentToServer": False, "server": base_url, "environment": {"platform": platform.platform(), "python": platform.python_version(), "logicalCpu": os.cpu_count(), "ramGiB": round(psutil.virtual_memory().total / 1073741824, 1) if psutil else None, "ffmpeg": subprocess.run([FFMPEG, "-version"], capture_output=True, text=True).stdout.splitlines()[0]}, "scenarios": {}}
    sampler = MemorySampler(); sampler.start()
    only = None if args.scenarios == "all" else set(args.scenarios.split(","))
    def wanted(key): return only is None or key in only
    try:
        with sync_playwright() as pw:
            browser = launch_browser(pw)
            results["environment"]["browserVersion"] = browser.version
            results["environment"]["browserExecutable"] = find_chrome() or "Playwright Chromium"
            try:
                def save():
                    output.parent.mkdir(parents=True, exist_ok=True); output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
                scenarios = []
                ten = work / "ten-minute-48k-stereo.mp3"
                if wanted("ten-minute"):
                    scenarios.append(lambda: scenario_book(browser, base_url, work, manifest, "ten-minute", [ten], [293.66], {"title": "The Lantern Club: Ten Minute Proof", "author": "Original Synthetic Fixtures"}, sampler, 300))
                if wanted("high-crest"):
                    scenarios.append(lambda: scenario_high_crest(browser, base_url, work, sampler))
                if wanted("one-hour"):
                    scenarios.append(lambda: scenario_book(browser, base_url, work, manifest, "one-hour", [work / "one-hour-48k-stereo.mp3"], [349.23, 349.23], {"title": "The Lantern Club: One Hour Proof", "author": "Original Synthetic Fixtures"}, sampler, 600))
                if wanted("unmarked-65min"):
                    scenarios.append(lambda: scenario_book(browser, base_url, work, manifest, "unmarked-65min", [work / "unmarked-65min-48k-stereo.mp3"], [440.0, 440.0], {"title": "The Lantern Club: Unmarked Split Proof", "author": "Original Synthetic Fixtures"}, sampler, 600))
                if wanted("eight-hour-book"):
                    book = sorted((work / "eight-hour-book").glob("*.mp3"))
                    freqs = [220.0, 220.0, 277.18, 277.18, 329.63, 329.63, 392.0, 392.0, 440.0, 440.0, 523.25, 523.25, 659.25, 659.25, 783.99, 783.99]
                    scenarios.append(lambda: scenario_book(browser, base_url, work, manifest, "eight-hour-book", book, freqs, {"title": "The Lantern Club: Eight-Hour Proof", "author": "Original Synthetic Fixtures"}, sampler, 1200))
                if wanted("pass-through"):
                    scenarios.append(lambda: scenario_pass_through(browser, base_url, work, sampler))
                if wanted("resume"):
                    scenarios.append(lambda: scenario_resume(browser, base_url, work, sampler))
                if wanted("cancel"):
                    scenarios.append(lambda: scenario_cancel(browser, base_url, work, sampler))
                if wanted("low-storage"):
                    scenarios.append(lambda: scenario_low_storage(browser, base_url, work))
                for fn in scenarios:
                    try:
                        result = fn()
                        results["scenarios"][result["name"]] = result
                        results["status"] = "running"; save()
                    except Exception as exc:
                        import traceback
                        results["status"] = "failed"; results.setdefault("failures", []).append({"error": str(exc), "traceback": traceback.format_exc()}); save(); raise
                results["status"] = "passed"; results["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()); save()
                print(f"RESULT {results['status']} -> {output}", flush=True)
            finally:
                browser.close()
    finally:
        sampler.stop(); server.shutdown(); server.server_close()
    return 0 if results.get("status") == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
