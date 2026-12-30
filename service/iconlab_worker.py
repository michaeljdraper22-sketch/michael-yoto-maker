"""Managed local Icon Lab GPU worker (runs in its own process).

Only this process talks to the headless ComfyUI child.  It is spawned by an
explicit enqueue/resume request, claims queued jobs in creation order, writes
each finished raw immediately, and stops ComfyUI before reporting the final
job ready.  With no queued work it exits — default warm grace is zero seconds.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import requests

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from service import iconlab
else:
    from . import iconlab


class JobError(Exception):
    pass


class Cancelled(Exception):
    pass


_PARENT_PID = 0


def _parent_gone() -> bool:
    return bool(_PARENT_PID and _PARENT_PID != os.getpid() and not iconlab._pid_alive(_PARENT_PID))


class ParentGone(Exception):
    """The web service closed or crashed; this process must clean up now."""


def log(message: str) -> None:
    print("[iconlab-worker %s] %s" % (time.strftime("%H:%M:%S"), message), flush=True)


def _now() -> str:
    return iconlab.utcnow()


def lifecycle(event: str, **fields) -> None:
    """Append a UTC, machine-readable lifecycle event beside the text log.

    The plain worker log is for people and only has local HH:MM:SS.  Duration
    accounting uses these immutable UTC timestamps instead of parsing prose.
    Telemetry failures must never stop a generation job.
    """
    try:
        path = iconlab.data_root() / "logs" / "lifecycle.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": _now(), "event": event, "pid": os.getpid(), **fields}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    except Exception:
        pass


def _cancel_requested(jid: str) -> bool:
    return iconlab._cancel_path(jid).is_file()


def _next_queued(exclude: str = "") -> dict | None:
    rows = [j for j in iconlab._all_jobs() if j.get("status") == "queued" and j.get("id") != exclude]
    if not rows:
        return None
    return sorted(rows, key=lambda j: str(j.get("createdAt") or ""))[0]


def _job_update(jid: str, fn) -> dict:
    job = iconlab._read_json(iconlab._job_path(jid), {})
    if not isinstance(job, dict):
        raise JobError("Job record disappeared: %s" % jid)
    fn(job)
    job["updatedAt"] = _now()
    iconlab._write_json(iconlab._job_path(jid), job)
    return job


def _engine(state: str, label: str, active_job: str = "", message: str = "") -> None:
    defaults = {
        "loading_model": "Local icon engine: loading model — warming the local worker",
        "running": "Local icon engine: running — generating for your explicit Icon Lab job",
        "finishing": "Local icon engine: finishing — unloading the model and releasing GPU",
        "queued": "Local icon engine: queued — a job is waiting for this worker",
        "error": "Local icon engine: error — inspect the job message",
        "idle_stopped": "Local icon engine: idle — stopped (no GPU in use)",
        "warming": "Local icon engine: warming — loading the model because Keep model warm is checked",
        "idle_warm": "Local icon engine: warm — model kept running because Keep model warm is checked",
    }
    iconlab._update_engine(state=state, label=label, activeJob=active_job or "",
                           message=message or defaults.get(state, label), workerPid=os.getpid())


# ---------------------------------------------------------------------------
# prompts — four genuinely different compositions from the same fixed identity
# ---------------------------------------------------------------------------


def _is_h3_image(options_or_job: dict | None) -> bool:
    """Old queued jobs have no engine field and are the Qwen workflow."""
    value = options_or_job or {}
    if isinstance(value.get("options"), dict):
        value = value.get("options") or {}
    raw = str(value.get("engine") or "").strip().lower().replace("-", "_")
    if raw in (iconlab.MINIMAX_IMAGE_ENGINE, "minimax", "minimax_h3", "h3_image", "h3"):
        return True
    if raw in (iconlab.QWEN_IMAGE_ENGINE, "qwen", "qwen_image_edit_2511"):
        return False
    # Compatibility for queued/archived jobs: only an explicit MiniMax model
    # name selects the new graph; everything pre-existing stays on Qwen.
    return "minimax" in str(value.get("model") or "").lower()


def _picture_ref(index: int, h3: bool) -> str:
    # MiniMax-H3-Image's prompt convention names references <Picture N>; Qwen
    # Image Edit's prompts use the plain form.
    return ("<Picture %d>" % index) if h3 else ("Picture %d" % index)


def _reference_sentence(index: int, ref: dict, h3: bool = False) -> str:
    importance = ref.get("importance") or "inspiration_only"
    role = ref.get("role") or "character_likeness"
    label = iconlab.ROLES.get(role, role).lower()
    note = str(ref.get("note") or "").strip()
    filename = str(ref.get("filename") or "reference")
    picture = _picture_ref(index, h3)
    if importance == "must_use":
        text = "%s is a MUST USE %s reference (%s)" % (picture, label, filename)
        if note:
            text += ": " + note
        return text + ". Preserve the cue(s) it contributes."
    text = "%s is INSPIRATION ONLY for %s (%s)" % (picture, label, filename)
    if note:
        text += ": " + note
    return text + ". Use it loosely for that quality; do not copy unrelated content or layout literally."


def _reference_block(refs: list[dict], first_index: int = 1, h3: bool = False) -> str:
    if not refs:
        return ""
    return " ".join(_reference_sentence(i, r, h3) for i, r in enumerate(refs, first_index))


STARTER_TEMPLATES = {
    "A": {
        "name": "Hero portrait · close-up",
        "direction": (
            "COMPOSITION A — HERO PORTRAIT: one strong centred upper-body close-up, facing the viewer, "
            "shoulders square, a warm confident expression. The chosen hero fills most of the frame; "
            "the must-show cue is prominently presented without crowding. Clean simple background with one bold colour field."
        ),
    },
    "B": {
        "name": "Dynamic action · diagonal pose",
        "direction": (
            "COMPOSITION B — DYNAMIC ACTION: a lively three-quarter view caught mid-gesture or mid-step, "
            "with a clear diagonal line of movement from lower left to upper right and an excited, expressive face or body language. "
            "Show the hero and must-show cue from a noticeably different angle and pose than a front portrait; keep generous breathing room."
        ),
    },
    "C": {
        "name": "Storybook emblem · graphic symmetry",
        "direction": (
            "COMPOSITION C — GRAPHIC STORYBOOK EMBLEM: a deliberate, balanced, almost symmetrical badge-like arrangement "
            "with the hero framed by simple rounded shapes and a quiet playful or curious expression. "
            "Flat graphic treatment, minimal shading, strong simple silhouette; the must-show cue sits in a clear supporting position."
        ),
    },
    "D": {
        "name": "Storybook vignette · low-angle/environment",
        "direction": (
            "COMPOSITION D — STORYBOOK VIGNETTE: a gentle low-angle or side-on storytelling moment with the hero immersed in a simple "
            "coloured environment or framed by a couple of the must-show props, with a wide-eyed, wondering or mischievous expression. "
            "Richer hand-painted gouache-like texture and a slightly more scenic treatment than the other starters, still with chunky shapes."
        ),
    },
}

# Enriched books often have an ensemble story beat (Scrooge + a spirit + Tiny
# Tim). Forcing these into the old lone "hero portrait" prompt contradicts the
# brief and made Qwen draw a random cover man. Keep the same four-way variety,
# but compose it as illustrated story scenes instead.
STORY_STARTER_TEMPLATES = {
    "A": {"name": "Story tableau · the key moment", "direction": (
        "COMPOSITION A — STORY TABLEAU: a clear staged illustration of the exact moment, with every named character in their proper size relationship "
        "(for example a giant spirit beside a small child on a shoulder). Show the main action and key prop clearly. No lone portrait, no generic man.")},
    "B": {"name": "Expressive two-shot · reaction", "direction": (
        "COMPOSITION B — EXPRESSIVE TWO-SHOT: the main character and the story partner face each other or react to the key wonder, large expressive faces in three-quarter view, "
        "clear diagonal energy and a strong readable emotional contrast. Still show the essential key cue and story action.")},
    "C": {"name": "Storybook emblem · symbolic scene", "direction": (
        "COMPOSITION C — GRAPHIC STORYBOOK SCENE: a bold balanced emblem-like illustration of the story beat using the characters and props as the main shapes, "
        "not lettering or a logo. Strong simple silhouettes, flat rich colours, one clear central interaction. Absolutely no text, badge caption or publisher mark.")},
    "D": {"name": "Storybook vignette · full festive scene", "direction": (
        "COMPOSITION D — STORYBOOK VIGNETTE: a warm scenic storybook moment with the characters acting inside the setting and key props around them, "
        "gouache-like texture, clear foreground focus and a readable joyful or dramatic story beat. Still simple enough for a children's audio card icon.")},
}


def _is_story_ensemble(job: dict) -> bool:
    b = job.get("brief") or {}
    return b.get("layout") == "story_scene" or "exact story beat" in str(b.get("extra") or "").lower()


def _fixed_brief(job: dict) -> str:
    b = job.get("brief") or {}
    style = b.get("style") or "Bold charming hand-drawn storybook cartoon, simplified into chunky flat shapes with a thick dark ink outline, saturated colours, minimal detail."
    if _is_story_ensemble(job):
        return (
            "STORY BEAT: %s. MUST SHOW: %s. PALETTE / COLOUR FEEL: %s. EXTRA NOTES: %s. "
            "STYLE: %s Show the whole named cast and the exact story action; multiple named characters, their different sizes and the key prop are necessary. "
            "Do not replace this with a lone hero, a generic portrait, a random man or the real actor from an audiobook cover. "
            "Ignore any real-person likeness or printed title text on the supplied cover; use only its colour mood and costume cues where they fit this story beat. "
            "Make the characters and action readable at tiny size. No text, letters, words, logos, signatures, watermarks or panels."
            % (b.get("hero") or "", b.get("mustShow") or "", b.get("palette") or "",
               (b.get("extra") or "") + ((" Context: " + b.get("notes")) if b.get("notes") else ""), style)
        )
    return (
        "HERO: %s. MUST SHOW: %s. PALETTE / COLOUR FEEL: %s. EXTRA IDENTITY OR PROP NOTES: %s. "
        "STYLE: %s Keep the same identity, costume, colours and must-show cue across every starter. "
        "One clear hero only; no unrelated characters or scenery. Make the silhouette and key cue readable at tiny size. "
        "Do not paint any text, letters, words, numbers, speech bubbles, logos, signatures, watermarks or multiple panels."
        % (b.get("hero") or "", b.get("mustShow") or "", b.get("palette") or "",
           (b.get("extra") or "") + ((" Context: " + b.get("notes")) if b.get("notes") else ""), style)
    )


def _h3_avoid_items(job: dict) -> list[str]:
    """Turn Qwen's unused negative prompt into a short positive-prompt guardrail.

    H3-Image is CFG-free and has no negative-prompt input.  Do not carry a
    character's name into an avoid-list if it leaked into the editable brief's
    negative text (some older auto-briefs did); that used to be harmless at
    CFG 1 with Qwen but would actively suppress H3's subject.
    """
    b = job.get("brief") or {}
    positive = " ".join(str(b.get(k) or "") for k in ("hero", "mustShow", "layout", "notes")).lower()
    title = str(job.get("title") or "").lower()
    items: list[str] = []
    for raw in str(b.get("negative") or "").split(","):
        item = raw.strip(" .;")
        if not item:
            continue
        low = item.lower()
        if _is_story_ensemble(job) and low == "extra characters":
            continue
        if low and (low in positive or low in title):
            continue
        if low not in [x.lower() for x in items]:
            items.append(item)
    return items[:16]


def _fixed_brief_h3(job: dict) -> str:
    """A dense all-positive art direction for the H3-Image 6-step model."""
    b = job.get("brief") or {}
    style = b.get("style") or "Bold charming hand-drawn storybook cartoon, simplified into chunky flat shapes with a thick dark ink outline, saturated colours, minimal detail."
    palette = str(b.get("palette") or "").strip()
    layout = str(b.get("layout") or "").strip()
    story = _is_story_ensemble(job)
    text = (
        "Create one finished, richly coloured storybook illustration for a child's Yoto audio-card icon. "
        "Picture the exact story beat: %s. The moment that must read clearly is: %s. "
        % (str(b.get("hero") or "").strip(), str(b.get("mustShow") or "").strip())
    )
    if layout:
        text += "Composition: %s. " % layout
    if palette:
        text += "Colour direction: %s. " % palette
    extra = str(b.get("extra") or "").strip()
    notes = str(b.get("notes") or "").strip()
    if extra:
        text += "Story and identity notes: %s. " % extra
    if notes:
        text += "Chapter context: %s. " % notes[:1800]
    text += "Art direction: %s " % style
    if story:
        text += (
            "Show the whole named cast at the correct relative sizes and in the middle of the stated action; "
            "each child, adult, spirit and key prop must be recognisable and necessary. Do not replace the scene "
            "with a lone hero, a generic portrait, a random man, an unrelated child or the real actor from an audiobook cover. "
            "Use any supplied cover only for its colour mood and costume cues; ignore its printed title, performer name and cover lettering. "
        )
    else:
        text += (
            "Keep the hero's identity, face, costume, colours and must-show prop consistent with the supplied visual cues. "
            "Use one clear hero or group only; do not turn the picture into an unrelated cast or scenery. "
        )
    text += (
        "Make the silhouette, faces and key action large, bold and readable when reduced to a 16 by 16 pixel icon. "
        "Use chunky shapes, clean edges, strong local contrast and a simple uncluttered background, not tiny fussy detail. "
        "No lettering, words, numbers, titles, captions, logos, emblems, signatures, watermarks, speech bubbles, frames, borders or multiple panels."
    )
    avoid = _h3_avoid_items(job)
    if avoid:
        text += " Avoid: " + ", ".join(avoid) + "."
    return text


def build_starter_prompts(job: dict) -> list[dict]:
    """Different composition/pose/expression/treatment prompt records.

    The normal contract is four slots.  An explicitly queued lean starter job
    may have two (A-B); the count always comes from the frozen job slots.
    """
    refs = job.get("references") or []
    h3 = _is_h3_image(job)
    ref_text = _reference_block(refs, 1, h3)
    guidance = str(job.get("guidance") or "").strip()
    out = []
    total = len(job.get("slots") or [])
    for index, slot in enumerate(job.get("slots") or []):
        letter = str(slot.get("slot") or "ABCD"[index])
        story = _is_story_ensemble(job)
        templates = STORY_STARTER_TEMPLATES if story else STARTER_TEMPLATES
        template = templates.get(letter, templates["A"])
        lead = ("Use the supplied reference picture(s) for this new starter illustration. " if refs else "")
        if h3:
            prompt = (
                lead + ref_text + " " + _fixed_brief_h3(job) + " " + template["direction"] + " "
                "This is starter %s in a set of %d genuinely different raw illustrations: vary framing, pose, expression and environment treatment from the other letters, "
                "while keeping the named characters, their relative sizes, the palette cues and the exact must-show story beat fixed." % (letter, total or 4)
            )
        else:
            prompt = (
                lead + ref_text + " Create a brand-new finished storybook illustration for a children's audio card icon. "
                + _fixed_brief(job) + " " + template["direction"] + " "
                "This is starter %s in a set of %d genuinely different raw illustrations: vary composition, pose, expression and treatment from the other letters, "
                "while keeping the named characters, palette cues and must-show story beat fixed." % (letter, total or 4)
            )
        if guidance:
            prompt += " USER GUIDANCE / FEEDBACK FOR THIS ROUND (follow it closely): " + guidance
        negative = ("" if h3 else (
            str((job.get("brief") or {}).get("negative") or "").replace("extra characters, ", "")
            if story else str((job.get("brief") or {}).get("negative") or "")
        ))
        out.append({
            "slot": letter, "version": slot.get("version"), "template": template["name"],
            "prompt": prompt, "negativePrompt": negative,
            "seed": int(job.get("seedBase") or 1) + index * 101,
        })
    return out


def build_refine_prompt(job: dict) -> dict:
    b = job.get("brief") or {}
    refs = job.get("references") or []
    parent = job.get("parentRaw") or {}
    h3 = _is_h3_image(job)
    ref_text = _reference_block(refs, 2, h3)
    feedback = str(job.get("feedback") or "").strip()
    guidance = str(job.get("guidance") or "").strip()
    if h3:
        prompt = (
            "Refine <Picture 1>, the chosen raw illustration labelled %s (round %s, version %s). "
            "Keep its recognisable hero identity, pose strengths, costume and colour family unless the reviewer explicitly asks to change them. "
            "This is an image-design revision before pixelisation: return ONE finished full-detail illustration, not pixel art. "
            "REVIEWER FEEDBACK TO APPLY (highest priority): %s. "
            % (parent.get("slot") or "A", parent.get("round") or 1, parent.get("version") or 1, feedback)
            + _fixed_brief_h3(job) + " "
        )
    else:
        prompt = (
            "Refine Picture 1, the chosen raw illustration labelled %s (round %s, version %s). "
            "Keep its recognisable hero identity, pose strengths, costume and colour family unless the reviewer explicitly asks to change them. "
            "This is an image-design revision before pixelisation: return ONE finished full-detail illustration, not pixel art. "
            "HERO: %s. MUST SHOW: %s. PALETTE: %s. STYLE: %s "
            "REVIEWER FEEDBACK TO APPLY (highest priority): %s "
            % (parent.get("slot") or "A", parent.get("round") or 1, parent.get("version") or 1,
               b.get("hero") or "", b.get("mustShow") or "", b.get("palette") or "", b.get("style") or "", feedback)
        )
    if guidance:
        prompt += "ADDITIONAL REFINEMENT GUIDANCE: " + guidance + " "
    if ref_text:
        prompt += ("ADDITIONAL REFERENCES: " if h3 else "ADDITIONAL REFERENCES — ") + ref_text + " "
    if h3:
        prompt += "Preserve the original's likeness cues and the must-show beat. Return one single clean storybook illustration with no lettering or panels."
        negative = ""
    else:
        prompt += ("Preserve the original's likeness cues and the must-show beat. Do not add unrelated characters, text, letters, "
                   "logos, watermarks, frames or multiple panels.")
        negative = str(b.get("negative") or "").replace("extra characters, ", "") if _is_story_ensemble(job) else str(b.get("negative") or "")
    return {
        "slot": parent.get("slot") or "A", "version": job["slots"][0].get("version"), "template": "Feedback-driven refinement",
        "prompt": prompt, "negativePrompt": negative, "seed": int(job.get("seedBase") or 1),
    }


# ---------------------------------------------------------------------------
# ComfyUI client and workflow
# ---------------------------------------------------------------------------


def _prepare_input(src: Path, dest: Path, focus: dict | None = None) -> tuple[int, int]:
    from PIL import Image
    image = Image.open(src)
    image.load()
    image = image.convert("RGB")
    if isinstance(focus, dict):
        try:
            fx, fy, size = float(focus.get("x", .5)), float(focus.get("y", .5)), float(focus.get("size", 1.0))
            if size < 0.999 or fx != 0.5 or fy != 0.5:
                size = max(0.1, min(1.0, size))
                w, h = image.size
                side = max(16, int(round(min(w, h) * size)))
                cx, cy = fx * w, fy * h
                left = max(0, min(w - side, int(round(cx - side / 2))))
                top = max(0, min(h - side, int(round(cy - side / 2))))
                image = image.crop((left, top, left + side, top + side))
        except Exception:
            pass
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.save(dest, "PNG")
    return image.size


def _build_minimax_h3_workflow(ref_files: list[str], prompt: str, seed: int, out_prefix: str, opts: dict) -> dict:
    """ComfyUI API graph for MiniMax-H3-Image (text-to-image or multi-ref edit).

    H3-Image is a CFG-free, 6-step distilled 33B DiT.  It has no LoRA, no
    negative-prompt branch and no input-image VAEEncode: its conditioning node
    packs the prompt and up to 16 references and returns the empty 24-channel
    image latent.  We deliberately call the distilled sampler directly instead
    of running the optional prompt-expander (which needs another 6.8GB text
    model and made the official graph much larger).
    """
    if len(ref_files) > iconlab.MAX_INPUT_REFS:
        raise JobError("MiniMax-H3-Image accepts at most %d reference pictures; got %d." % (
            iconlab.MAX_INPUT_REFS, len(ref_files)))
    size = max(256, min(4096, int(opts.get("size") or 512)))
    size = (size + 31) // 32 * 32
    steps = int(opts.get("steps") or 6)
    cfg = float(opts.get("cfg") if opts.get("cfg") is not None else 1.0)
    sampler_name = str(opts.get("sampler") or "euler")
    scheduler = str(opts.get("scheduler") or "simple")
    denoise = float(opts.get("denoise") if opts.get("denoise") is not None else 1.0)
    unet_name = str(opts.get("model") or "minimax_h3_image_pruned-UD-Q2_K_XL.gguf")
    clip_name = str(opts.get("textEncoder") or "qwen3vl_32b_minimax_h3-Q2_K_M.gguf")
    vae_name = str(opts.get("vae") or "minimax_h3_image_vae_fp16.safetensors")
    g: dict[str, Any] = {}

    def add(key: str, cls: str, inputs: dict, title: str | None = None):
        node = {"class_type": cls, "inputs": inputs}
        if title:
            node["_meta"] = {"title": title}
        g[key] = node
        return [key, 0]

    model = add("unet", "UnetLoaderGGUF", {"unet_name": unet_name})
    clip = add("clip", "CLIPLoader", {"clip_name": clip_name, "type": "minimax",
                                      "device": str(opts.get("clipDevice") or "default")})
    vae = add("vae", "VAELoader", {"vae_name": vae_name})
    cond_inputs: dict[str, Any] = {
        "clip": clip, "vae": vae, "prompt": prompt, "width": size, "height": size,
    }
    for index, rel in enumerate(ref_files, 1):
        image = add("load%d" % index, "LoadImage", {"image": rel})
        # ComfyUI's Autogrow API key is the dotted path under the "images"
        # input.  It numbers slots from image_1 in the official template.
        cond_inputs["images.image_%d" % index] = image
    positive = add("positive", "MiniMaxH3ImageConditioning", cond_inputs,
                   "MiniMax H3 Image Conditioning")
    negative = add("negative", "ConditioningZeroOut", {"conditioning": positive})
    sampled = add("sampler", "KSampler", {
        "model": model, "seed": int(seed), "steps": steps, "cfg": cfg,
        "sampler_name": sampler_name, "scheduler": scheduler,
        "positive": positive, "negative": negative, "latent_image": [positive[0], 1],
        "denoise": denoise,
    })
    decoded = add("decode", "VAEDecode", {"samples": sampled, "vae": vae})
    add("save", "SaveImage", {"images": decoded, "filename_prefix": out_prefix})
    return g


def build_workflow(ref_files: list[str], prompt: str, negative: str, seed: int, out_prefix: str,
                   options: dict | None = None) -> dict:
    opts = options or {}
    if _is_h3_image(opts):
        return _build_minimax_h3_workflow(ref_files, prompt, seed, out_prefix, opts)
    size = int(opts.get("size") or 384)
    # Qwen-Image-Edit-2511 also accepts rectangular latents. Cover Art Lab
    # requests a tall portrait canvas explicitly; existing Icon Lab jobs omit
    # width/height and keep the exact square behaviour below.
    width = max(64, int(opts.get("width") or size) // 16 * 16)
    height = max(64, int(opts.get("height") or size) // 16 * 16)
    steps = int(opts.get("steps") or 4)
    cfg = float(opts.get("cfg") if opts.get("cfg") is not None else 1.0)
    unet = str(opts.get("model") or "qwen-image-edit-2511-Q2_K.gguf")
    lora = str(opts.get("lora") or "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors")
    lora_strength = float(opts.get("loraStrength") if opts.get("loraStrength") is not None else 1.0)
    sampler_name = str(opts.get("sampler") or "euler")
    scheduler = str(opts.get("scheduler") or "simple")
    denoise = float(opts.get("denoise") if opts.get("denoise") is not None else 1.0)
    if not 1 <= len(ref_files) <= 3:
        raise JobError("Qwen-Image-Edit needs 1–3 reference pictures; got %d." % len(ref_files))
    g: dict[str, Any] = {}

    def add(key: str, cls: str, inputs: dict, title: str | None = None):
        node = {"class_type": cls, "inputs": inputs}
        if title:
            node["_meta"] = {"title": title}
        g[key] = node
        return [key, 0]

    model = add("unet", "UnetLoaderGGUFDynamicVRAM", {"unet_name": unet})
    model = add("sampling", "ModelSamplingAuraFlow", {"model": model, "shift": 3.1})
    model = add("cfgnorm", "CFGNorm", {"model": model, "strength": 1.0})
    if lora:
        model = add("lora", "LoraLoaderModelOnly", {"model": model, "lora_name": lora,
                                                   "strength_model": lora_strength})
    clip = add("clip", "CLIPLoader", {"clip_name": "qwen_2_5_vl_7b_fp8_scaled.safetensors",
                                      "type": "qwen_image", "device": "default"})
    vae = add("vae", "VAELoader", {"vae_name": "qwen_image_vae.safetensors"})
    refs = []
    for i, rel in enumerate(ref_files, 1):
        img = add("load%d" % i, "LoadImage", {"image": rel})
        img = add("scale%d" % i, "ImageScale", {"image": img, "upscale_method": "lanczos",
                                                "width": width, "height": height, "crop": "center"})
        refs.append(img)
    pos_inputs = {"clip": clip, "vae": vae, "prompt": prompt}
    neg_inputs = {"clip": clip, "vae": vae, "prompt": negative}
    for i, ref in enumerate(refs, 1):
        pos_inputs["image%d" % i] = ref
        neg_inputs["image%d" % i] = ref
    pos = add("positive", "TextEncodeQwenImageEditPlus", pos_inputs,
              "TextEncodeQwenImageEditPlus (Positive)")
    # Archive-proven fast path: reuse the zeroed positive conditioning as the
    # negative branch instead of a second text encode.
    neg = add("negative", "ConditioningZeroOut", {"conditioning": pos})
    pos = add("refmethod_pos", "FluxKontextMultiReferenceLatentMethod",
              {"conditioning": pos, "reference_latents_method": "index_timestep_zero"})
    latent = add("latent", "VAEEncode", {"pixels": refs[0], "vae": vae})
    sampled = add("sampler", "KSampler", {"model": model, "seed": int(seed), "steps": steps, "cfg": cfg,
                                          "sampler_name": sampler_name, "scheduler": scheduler,
                                          "positive": pos, "negative": neg, "latent_image": latent,
                                          "denoise": denoise})
    decoded = add("decode", "VAEDecode", {"samples": sampled, "vae": vae})
    add("save", "SaveImage", {"images": decoded, "filename_prefix": out_prefix})
    return g


class ComfyManager:
    """One headless ComfyUI child owned by this worker; started only on demand."""

    def __init__(self):
        self.rt = iconlab._managed_runtime()
        self.root = iconlab.data_root() / "runtime" / "comfy"
        self.input_dir = self.root / "input"
        self.output_dir = self.root / "output"
        self.temp_dir = self.root / "temp"
        for directory in (self.input_dir, self.output_dir, self.temp_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self.port = self._free_port()
        self.base = "http://127.0.0.1:%d" % self.port
        self.proc: subprocess.Popen | None = None
        self.log_path = iconlab.data_root() / "logs" / "comfyui-worker.log"
        self.log_handle = None
        self.session = requests.Session()
        self.session.trust_env = False
        self.started_at = 0.0
        self.last_prompt_id = ""

    @staticmethod
    def _free_port() -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        return int(port)

    def start(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        ready, missing = iconlab._runtime_ready()
        if not ready:
            raise JobError("Local engine requirements are missing: " + "; ".join(missing))
        main_py = Path(os.environ.get("ICONLAB_COMFY_MAIN") or (self.rt["comfyRoot"] / "main.py"))
        if not main_py.is_file():
            raise JobError("ComfyUI main.py was not found at %s" % main_py)
        python = Path(self.rt["python"])
        # Keep ComfyUI's default node/model caching *while this explicit job is
        # active* so later starters in the same job reuse the warm model (~30–42 s
        # per raw on the tested RTX 3070).  It is never an idle warm server: this
        # worker calls /free and terminates the whole ComfyUI process tree before
        # the last job is reported ready.  Starting with --cache-none reloaded
        # every node for each starter and made cold batches unnecessarily slow.
        cmd = [str(python), str(main_py), "--listen", "127.0.0.1", "--port", str(self.port),
               "--disable-auto-launch",
               # ComfyUI 0.49 / aimdo 0.6.2 on this Windows RTX 3070 fails
               # mid-text-encode with GetOverlappedResult 1450 when pinned host
               # memory is exhausted (the 32B H3 encoder streams ~15GB).
               # Disabling pinned memory is the documented workaround and has
               # no effect on model choice or image quality.
               "--disable-pinned-memory",
               "--output-directory", str(self.output_dir), "--input-directory", str(self.input_dir),
               "--temp-directory", str(self.temp_dir)]
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = self.log_path.open("ab")
        creation = 0
        if os.name == "nt":
            creation = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                        | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        log("starting headless ComfyUI on loopback port %d" % self.port)
        self.started_at = time.time()
        self.proc = subprocess.Popen(cmd, cwd=str(self.rt["comfyRoot"]), stdin=subprocess.DEVNULL,
                                     stdout=self.log_handle, stderr=subprocess.STDOUT,
                                     creationflags=creation, start_new_session=(os.name != "nt"), close_fds=True)
        deadline = time.time() + 420
        while time.time() < deadline:
            if _parent_gone():
                raise ParentGone("Yoto Maker closed while the worker was warming up")
            if self.proc.poll() is not None:
                raise JobError("ComfyUI exited during startup (code %s). See %s. %s" % (
                    self.proc.returncode, self.log_path, self._log_tail()))
            try:
                response = self.session.get(self.base + "/system_stats", timeout=2)
                if response.ok:
                    log("ComfyUI ready after %.1fs" % (time.time() - self.started_at))
                    return
            except requests.RequestException:
                pass
            time.sleep(1.0)
        raise JobError("Timed out waiting for the local ComfyUI worker to warm up. See %s." % self.log_path)

    def _log_tail(self) -> str:
        try:
            with self.log_path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 1200))
                return "\\n".join(fh.read().decode("utf-8", "replace").splitlines()[-6:])
        except OSError:
            return ""

    def stop(self) -> None:
        if self.proc is None:
            return
        proc = self.proc
        self.proc = None
        log("stopping ComfyUI pid %s and releasing GPU" % proc.pid)
        try:
            self.session.post(self.base + "/free", json={"unload_models": True, "free_memory": True}, timeout=3)
        except requests.RequestException:
            pass
        time.sleep(0.15)
        iconlab._terminate_pid_tree(proc.pid)
        deadline = time.time() + 20
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.15)
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        if self.log_handle is not None:
            try:
                self.log_handle.close()
            except OSError:
                pass
            self.log_handle = None
        log("ComfyUI stopped")

    def stage(self, job: dict, spec: dict) -> tuple[list[str], list[dict]]:
        jid = job["id"]
        folder = self.input_dir / "iconlab" / jid
        folder.mkdir(parents=True, exist_ok=True)
        rels: list[str] = []
        used: list[dict] = []
        index = 1
        if job.get("kind") == "refine":
            parent = job.get("parentRaw") or {}
            src = Path(parent["path"])
            if not src.is_file():
                raise JobError("Parent raw starter file is missing: " + src.name)
            dest = folder / ("pic-%02d.png" % index)
            dims = _prepare_input(src, dest)
            rels.append("iconlab/%s/%s" % (jid, dest.name))
            used.append({"picture": index, "kind": "parent-raw", "id": parent.get("id"),
                         "filename": Path(src).name, "sha256": parent.get("sha256"),
                         "dimensions": list(dims)})
            index += 1
        for ref in job.get("references") or []:
            src = Path(ref["path"])
            if not src.is_file():
                raise JobError("Reference “%s” (%s) is missing from the frozen job snapshot. Nothing was silently skipped." % (
                    ref.get("filename"), ref.get("id")))
            # The frozen SHA is part of provenance; refuse if the immutable copy changed.
            if ref.get("sha256") and iconlab._file_sha(src) != ref["sha256"]:
                raise JobError("Reference “%s” no longer matches its recorded SHA-256. Restore the original upload before generating." % ref.get("filename"))
            dest = folder / ("pic-%02d.png" % index)
            dims = _prepare_input(src, dest, ref.get("focus"))
            rels.append("iconlab/%s/%s" % (jid, dest.name))
            used.append({"picture": index, "kind": ref.get("origin") or "user-upload", "id": ref.get("id"),
                         "filename": ref.get("filename"), "sha256": ref.get("sha256"),
                         "role": ref.get("role"), "roleLabel": ref.get("roleLabel"),
                         "importance": ref.get("importance"), "note": ref.get("note") or "",
                         "focus": ref.get("focus"), "dimensions": list(dims)})
            index += 1
        return rels, used

    def generate(self, job: dict, spec: dict, rels: list[str]) -> dict:
        jid = job["id"]
        slot = spec["slot"]
        opts = job.get("options") or {}
        prefix = "iconlab/%s-%s" % (jid, slot)
        workflow = build_workflow(rels, spec["prompt"], spec.get("negativePrompt") or "", int(spec["seed"]), prefix, opts)
        payload = {"prompt": workflow, "client_id": uuid.uuid4().hex,
                   "extra_data": {"extra_pnginfo": {"workflow": {"name": "iconlab-%s-%s" % (jid, slot)}}}}
        started = time.time()
        try:
            response = self.session.post(self.base + "/prompt", json=payload, timeout=60)
        except requests.RequestException as exc:
            raise JobError("Could not reach the local ComfyUI worker: %s" % exc)
        if not response.ok:
            detail = response.text[:1600]
            try:
                body = response.json()
                detail = str(body.get("error") or detail) + " " + str(body.get("node_errors") or "")
            except Exception:
                pass
            raise JobError("ComfyUI rejected the prompt: " + detail[:2200])
        prompt_id = str(response.json().get("prompt_id") or "")
        if not prompt_id:
            raise JobError("ComfyUI did not return a prompt id.")
        self.last_prompt_id = prompt_id
        deadline = started + 2400
        history = None
        while time.time() < deadline:
            if _parent_gone():
                raise ParentGone("Yoto Maker closed while this job was running")
            if _cancel_requested(jid):
                try:
                    self.session.post(self.base + "/interrupt", json={}, timeout=2)
                except requests.RequestException:
                    pass
                raise Cancelled("Cancel requested")
            if self.proc is not None and self.proc.poll() is not None:
                raise JobError("The local ComfyUI process exited while generating (code %s). %s" % (
                    self.proc.returncode, self._log_tail()))
            try:
                r = self.session.get(self.base + "/history/" + prompt_id, timeout=15)
                h = r.json() if r.ok else {}
            except (requests.RequestException, ValueError):
                h = {}
            if prompt_id in h:
                history = h[prompt_id]
                status = history.get("status") or {}
                if status.get("completed") or status.get("status_str") in ("success", "error"):
                    break
            time.sleep(0.8)
        if history is None:
            raise JobError("The local image model timed out after %.0f seconds. Completed starters were checkpointed; resume to retry only what is missing." % (time.time() - started))
        status = history.get("status") or {}
        if status.get("status_str") == "error" or not status.get("completed"):
            raise JobError("The local image model failed: " + json.dumps(status, ensure_ascii=False)[:1800])
        found = None
        for node_id, output in (history.get("outputs") or {}).items():
            for image in output.get("images") or []:
                if image.get("type") not in (None, "output"):
                    continue
                candidate = self.output_dir / str(image.get("subfolder") or "") / str(image.get("filename") or "")
                if candidate.is_file():
                    found = candidate
                    break
            if found:
                break
        if found is None:
            raise JobError("ComfyUI reported success but produced no image file. Check %s." % self.log_path)
        return {"path": found, "promptId": prompt_id, "elapsedSeconds": round(time.time() - started, 2),
                "workflow": workflow}


H3_IMAGE_SIGMAS = [1.0, 0.9675236940383911, 0.8875485062599182, 0.75,
                   0.5327739119529724, 0.23200887441635132, 0.0]


def build_sdcpp_payload(prompt: str, seed: int, options: dict, ref_images: list[str] | None = None) -> dict:
    """Native sd-server request for MiniMax-H3-Image (six-step PDD schedule)."""
    opts = options or {}
    size = max(256, min(4096, int(opts.get("size") or 512)))
    size = (size + 31) // 32 * 32
    return {
        "prompt": prompt, "width": size, "height": size, "seed": int(seed), "batch_count": 1,
        # Every reference is data:<mime>;base64,... in Picture order.  The text
        # encoder prepends its own "<Picture N>:" label to each one.
        "ref_images": list(ref_images or []), "embed_image_metadata": False, "output_format": "png",
        "sample_params": {
            "scheduler": "discrete", "sample_method": str(opts.get("sampler") or "euler"),
            "sample_steps": int(opts.get("steps") or 6), "custom_sigmas": list(H3_IMAGE_SIGMAS),
            "guidance": {"txt_cfg": float(opts.get("cfg") if opts.get("cfg") is not None else 1.0),
                         "img_cfg": float(opts.get("cfg") if opts.get("cfg") is not None else 1.0)},
        },
    }


class SdCppManager:
    """Persistent local stable-diffusion.cpp server for MiniMax-H3-Image.

    sd.cpp's CUDA offload path is the measured fast path on this RTX 3070:
    ComfyUI's H3 graph needed ~3.5 min *per sampling step* at 512px, while this
    server produced a warm text-to-image at ~13s and a reference edit at ~66s.
    It is one loopback child owned by this worker and is terminated to unload its
    12GB text encoder and 8GB DiT from RAM/VRAM before a job reports done.
    """

    kind = "sdcpp"

    def __init__(self):
        self.rt = iconlab._managed_runtime()
        spec = self.rt["engines"][iconlab.MINIMAX_IMAGE_ENGINE]
        self.models = spec["models"]
        self.server = Path(spec["binary"])
        self.root = iconlab.data_root() / "runtime" / "sdcpp"
        self.input_dir = self.root / "input"
        self.output_dir = self.root / "output"
        self.temp_dir = self.root / "temp"
        for directory in (self.input_dir, self.output_dir, self.temp_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self.port = ComfyManager._free_port()
        self.base = "http://127.0.0.1:%d" % self.port
        self.proc: subprocess.Popen | None = None
        self.log_path = iconlab.data_root() / "logs" / "sdcpp-worker.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = None
        self.session = requests.Session()
        self.session.trust_env = False
        self.started_at = 0.0
        self.last_prompt_id = ""

    def _log_tail(self) -> str:
        try:
            with self.log_path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 1600))
                lines = fh.read().decode("utf-8", "replace").splitlines()
                return "\n".join(lines[-8:])
        except OSError:
            return ""

    def start(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        for label, path in self.models.items():
            if not Path(path).is_file():
                raise JobError("MiniMax-H3-Image requirement missing (%s): %s" % (label, path))
        if not self.server.is_file():
            raise JobError("MiniMax-H3-Image sd.cpp server was not found: %s" % self.server)
        args = [
            "--listen-ip", "127.0.0.1", "--listen-port", str(self.port),
            "--diffusion-model", str(self.models["image"]), "--vae", str(self.models["vae"]),
            "--llm", str(self.models["textEncoder"]), "--offload-to-cpu",
            "--max-vram", str(os.environ.get("ICONLAB_SDCPP_MAX_VRAM") or "7.0"),
            "--vae-tiling", "--rng", "cpu", "--eager-load",
        ]
        # Test fixtures may supply a Python fake server; production uses the
        # self-contained CUDA sd-server.exe next to its runtime DLLs.
        cmd = ([sys.executable, str(self.server)] if self.server.suffix.lower() == ".py"
               else [str(self.server)]) + args
        self.log_handle = self.log_path.open("ab")
        creation = 0
        if os.name == "nt":
            creation = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                        | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        log("starting local stable-diffusion.cpp server for MiniMax-H3-Image on loopback port %d" % self.port)
        self.started_at = time.time()
        self.proc = subprocess.Popen(cmd, cwd=str(self.server.parent), stdin=subprocess.DEVNULL,
                                     stdout=self.log_handle, stderr=subprocess.STDOUT,
                                     creationflags=creation, start_new_session=(os.name != "nt"), close_fds=True)
        deadline = time.time() + 480
        while time.time() < deadline:
            if _parent_gone():
                raise ParentGone("Yoto Maker closed while the local H3 server was loading")
            if self.proc.poll() is not None:
                raise JobError("stable-diffusion.cpp exited during startup (code %s). See %s. %s" % (
                    self.proc.returncode, self.log_path, self._log_tail()))
            try:
                response = self.session.get(self.base + "/sdcpp/v1/capabilities", timeout=3)
                if response.status_code == 200:
                    log("MiniMax-H3-Image sd.cpp ready after %.1fs" % (time.time() - self.started_at))
                    return
            except requests.RequestException:
                pass
            time.sleep(0.5)
        raise JobError("Timed out waiting for the local MiniMax-H3-Image server. See %s." % self.log_path)

    def stop(self) -> None:
        if self.proc is None:
            return
        proc = self.proc
        self.proc = None
        log("stopping sd.cpp MiniMax-H3-Image pid %s and releasing RAM/VRAM" % proc.pid)
        iconlab._terminate_pid_tree(proc.pid)
        deadline = time.time() + 20
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.15)
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        if self.log_handle is not None:
            try:
                self.log_handle.close()
            except OSError:
                pass
            self.log_handle = None
        log("sd.cpp MiniMax-H3-Image stopped")

    def stage(self, job: dict, spec: dict) -> tuple[list[str], list[dict]]:
        jid = job["id"]
        folder = self.input_dir / "iconlab" / jid
        folder.mkdir(parents=True, exist_ok=True)
        paths: list[str] = []
        used: list[dict] = []
        index = 1
        if job.get("kind") == "refine":
            parent = job.get("parentRaw") or {}
            src = Path(parent["path"])
            if not src.is_file():
                raise JobError("Parent raw starter file is missing: " + src.name)
            dest = folder / ("pic-%02d.png" % index)
            dims = _prepare_input(src, dest)
            paths.append(str(dest))
            used.append({"picture": index, "kind": "parent-raw", "id": parent.get("id"),
                         "filename": Path(src).name, "sha256": parent.get("sha256"),
                         "dimensions": list(dims)})
            index += 1
        for ref in job.get("references") or []:
            src = Path(ref["path"])
            if not src.is_file():
                raise JobError("Reference “%s” (%s) is missing from the frozen job snapshot. Nothing was silently skipped." % (
                    ref.get("filename"), ref.get("id")))
            if ref.get("sha256") and iconlab._file_sha(src) != ref["sha256"]:
                raise JobError("Reference “%s” no longer matches its recorded SHA-256. Restore the original upload before generating." % ref.get("filename"))
            dest = folder / ("pic-%02d.png" % index)
            dims = _prepare_input(src, dest, ref.get("focus"))
            paths.append(str(dest))
            used.append({"picture": index, "kind": ref.get("origin") or "user-upload", "id": ref.get("id"),
                         "filename": ref.get("filename"), "sha256": ref.get("sha256"),
                         "role": ref.get("role"), "roleLabel": ref.get("roleLabel"),
                         "importance": ref.get("importance"), "note": ref.get("note") or "",
                         "focus": ref.get("focus"), "dimensions": list(dims)})
            index += 1
        return paths, used

    def generate(self, job: dict, spec: dict, rels: list[str]) -> dict:
        jid = job["id"]
        slot = str(spec["slot"])
        opts = job.get("options") or {}
        ref_images: list[str] = []
        for path in rels:
            data = Path(path).read_bytes()
            ref_images.append("data:image/png;base64," + base64.b64encode(data).decode("ascii"))
        payload = build_sdcpp_payload(spec["prompt"], int(spec["seed"]), opts, ref_images)
        started = time.time()
        try:
            response = self.session.post(self.base + "/sdcpp/v1/img_gen", json=payload, timeout=60)
        except requests.RequestException as exc:
            raise JobError("Could not reach the local MiniMax-H3-Image server: %s" % exc)
        if response.status_code not in (200, 202):
            detail = response.text[:1800]
            try:
                body = response.json()
                detail = str(body.get("error") or detail)
            except Exception:
                pass
            raise JobError("MiniMax-H3-Image rejected the request: " + detail[:2200])
        submission = response.json()
        prompt_id = str(submission.get("id") or "")
        if not prompt_id:
            raise JobError("MiniMax-H3-Image server did not return a job id.")
        poll_url = str(submission.get("poll_url") or ("/sdcpp/v1/jobs/" + prompt_id))
        if poll_url.startswith("/"):
            poll_url = self.base + poll_url
        self.last_prompt_id = prompt_id
        deadline = started + 2400
        terminal = None
        while time.time() < deadline:
            if _parent_gone():
                raise ParentGone("Yoto Maker closed while this H3-Image job was running")
            if _cancel_requested(jid):
                try:
                    self.session.post(self.base + "/sdcpp/v1/jobs/" + prompt_id + "/cancel", timeout=3)
                except requests.RequestException:
                    pass
                raise Cancelled("Cancel requested")
            if self.proc is not None and self.proc.poll() is not None:
                raise JobError("The local MiniMax-H3-Image process exited while generating (code %s). %s" % (
                    self.proc.returncode, self._log_tail()))
            try:
                r = self.session.get(poll_url, timeout=20)
                data = r.json() if r.ok else {}
            except (requests.RequestException, ValueError):
                data = {}
            status = str(data.get("status") or "")
            if status in ("completed", "failed", "cancelled", "canceled"):
                terminal = data
                break
            time.sleep(0.75)
        if terminal is None:
            raise JobError("MiniMax-H3-Image timed out after %.0f seconds. Completed starters were checkpointed; resume to retry only what is missing." % (time.time() - started))
        if terminal.get("status") in ("cancelled", "canceled"):
            raise Cancelled("Cancel requested")
        if terminal.get("status") != "completed":
            raise JobError("MiniMax-H3-Image failed: " + json.dumps(terminal.get("error") or terminal, ensure_ascii=False)[:1800])
        images = (terminal.get("result") or {}).get("images") or []
        if not images:
            raise JobError("MiniMax-H3-Image reported success but returned no image. See %s." % self.log_path)
        encoded = images[0].get("b64_json") or images[0].get("data")
        if not encoded:
            raise JobError("MiniMax-H3-Image returned no image bytes. See %s." % self.log_path)
        try:
            data = base64.b64decode(encoded)
        except Exception as exc:
            raise JobError("MiniMax-H3-Image returned invalid base64 image data: %s" % exc)
        out = self.output_dir / ("%s-%s.png" % (jid, re.sub(r"[^A-Za-z0-9_-]", "_", slot)))
        out.write_bytes(data)
        return {"path": out, "promptId": prompt_id, "elapsedSeconds": round(time.time() - started, 2),
                "workflow": {"backend": "sdcpp", "sigmas": list(H3_IMAGE_SIGMAS),
                             "steps": payload["sample_params"]["sample_steps"]}}


def _raw_id(jid: str, slot: str) -> str:
    short = re.sub(r"[^A-Za-z0-9]", "", jid)[-8:]
    return "raw-%s-%s" % (short, slot)


def _save_generated_raw(job: dict, spec: dict, result: dict, used: list[dict]) -> dict:
    from PIL import Image

    jid = job["id"]
    pid = job["projectId"]
    slot = spec["slot"]
    raw_id = _raw_id(jid, slot)
    output_path: Path = result["path"]
    try:
        data = output_path.read_bytes()
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            dims = [int(im.width), int(im.height)]
            fmt = im.format
        if fmt != "PNG" or dims[0] < 16 or dims[1] < 16:
            raise ValueError("unexpected output %s %s" % (fmt, dims))
    except Exception as exc:
        raise JobError("The model output was not a readable PNG illustration: %s" % exc)
    opts = job.get("options") or {}
    with iconlab._project_lock(pid):
        project = iconlab._load_project(pid)
        is_refine = job.get("kind") == "refine"
        existing = next((r for r in project.get("raws") or [] if r.get("id") == raw_id), None)
        now = _now()
        if existing is None:
            rel = "raws/%s.png" % raw_id
            dest = iconlab._resolve_inside(iconlab._project_dir(pid), rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            parent = job.get("parentRaw") or {}
            label = ("%s · Refined v%s" % (slot, spec.get("version"))) if is_refine else (
                "%s · Round %s · v%s" % (slot, job.get("round"), spec.get("version")))
            is_h3 = _is_h3_image(job)
            h3_backend = str(opts.get("backend") or "comfyui") if is_h3 else "comfyui"
            generation = {
                "source": ("Local MiniMax-H3-Image (Q2_K) via managed ComfyUI worker" if is_h3 else
                           "Local Qwen-Image-Edit 2511 via managed ComfyUI worker"),
                "engine": (iconlab.MINIMAX_IMAGE_ENGINE if is_h3 else iconlab.QWEN_IMAGE_ENGINE),
                "prompt": spec.get("prompt"), "negativePrompt": spec.get("negativePrompt") or "",
                "template": spec.get("template"), "seed": spec.get("seed"), "steps": opts.get("steps"),
                "cfg": opts.get("cfg"), "sampler": opts.get("sampler"), "scheduler": opts.get("scheduler"),
                "denoise": opts.get("denoise"), "model": opts.get("model"), "lora": opts.get("lora"),
                "loraStrength": opts.get("loraStrength"), "elapsedSeconds": result.get("elapsedSeconds"),
                "promptId": result.get("promptId"), "timestamp": now, "rawSize": dims,
                "loader": ("stable-diffusion.cpp sd-server" if is_h3 and h3_backend == "sdcpp"
                           else ("UnetLoaderGGUF" if is_h3 else "UnetLoaderGGUFDynamicVRAM")),
                "referenceMethod": ("minimax_refs" if is_h3 else "index_timestep_zero"),
                "workflowFile": None,
            }
            if is_h3:
                generation.update({"textEncoder": opts.get("textEncoder"), "vae": opts.get("vae"),
                                   "backend": h3_backend})
            entry = {
                "id": raw_id, "slot": slot, "round": job.get("round"), "version": spec.get("version"),
                "label": label, "origin": "refined-raw" if is_refine else ("generated-starter" if job.get("regenerate") else "generated-starter"),
                "jobId": jid, "file": rel, "sha256": iconlab._sha(data), "bytes": len(data),
                "width": dims[0], "height": dims[1], "createdAt": now,
                "shortlisted": False, "mark": "", "feedback": "", "feedbackHistory": [], "comments": [],
                "parentRawId": parent.get("id") if is_refine else None,
                "feedbackUsed": str(job.get("feedback") or "") if is_refine else "",
                "roundGuidance": str(job.get("guidance") or ""),
                "briefSnapshot": dict(job.get("brief") or {}),
                "generation": generation,
                "referencesUsed": used,
                "jobId": jid,
            }
            project["raws"].append(entry)
            iconlab._asset_add(project, raw_id, rel, "image/png")
            lookup = {r["id"]: r for r in project.get("references") or []}
            for u in used:
                if u.get("kind") in ("parent-raw",):
                    continue
                ref = lookup.get(u.get("id"))
                if ref is not None:
                    ids = ref.setdefault("usedByRawIds", [])
                    if raw_id not in ids:
                        ids.append(raw_id)
                    # Also keep the role at the exact time it was used in the
                    # raw's frozen referencesUsed snapshot.
            if is_refine:
                parent_row = next((r for r in project["raws"] if r.get("id") == parent.get("id")), None)
                if parent_row is not None:
                    parent_row.setdefault("children", [])
                    if raw_id not in parent_row["children"]:
                        parent_row["children"].append(raw_id)
            iconlab._event(project, "raw-refinement-ready" if is_refine else "raw-starter-ready",
                           rawId=raw_id, jobId=jid, slot=slot, version=spec.get("version"),
                           round=job.get("round"), parentRawId=entry.get("parentRawId"),
                           feedback=(job.get("feedback") or "") if is_refine else "",
                           seed=spec.get("seed"), sha256=entry["sha256"],
                           referenceSetDigest=job.get("referenceSetDigest"),
                           referencesUsed=used)
            quick = iconlab._ensure_quick(project)
            quick["step"] = "sources"
            quick["round"] = int(job.get("round") or 1)
            quick["sourceWinnerId"] = raw_id if is_refine else ""
            project["updatedAt"] = now
            iconlab._write_json(iconlab._project_path(pid), project)
            existing = entry
        else:
            # Artifact already checkpointed (resume). Do not overwrite it.
            log("slot %s already checkpointed as %s; keeping existing bytes" % (slot, raw_id))
            quick = iconlab._ensure_quick(project)
            quick["step"] = "sources"
            quick["round"] = int(job.get("round") or 1)
            quick["sourceWinnerId"] = raw_id if is_refine else ""
            project["updatedAt"] = _now()
            iconlab._write_json(iconlab._project_path(pid), project)
        return {"rawId": raw_id, "sha256": existing.get("sha256"), "label": existing.get("label")}
    _ = output_path


def _load_job(jid: str) -> dict:
    job = iconlab._read_json(iconlab._job_path(jid), {})
    if not isinstance(job, dict) or not job.get("id"):
        raise JobError("Job record is missing or unreadable: %s" % jid)
    return job


def process_job(job: dict, manager: ComfyManager) -> dict:
    jid = job["id"]
    pid = job["projectId"]
    if not iconlab._project_path(pid).is_file():
        raise JobError("The project for this job no longer exists: %s" % pid)
    if job.get("kind") == "refine":
        specs = [build_refine_prompt(job)]
    else:
        specs = build_starter_prompts(job)
    _job_update(jid, lambda j: j.update(status="running", startedAt=_now()) or j.update(
        progress=dict(j.get("progress") or {}, phase="running", label="Preparing local worker and references")))
    _engine("loading_model", "loading model", jid)
    manager.start()
    _engine("running", "running", jid)
    rels, used = manager.stage(job, specs[0])
    completed: list[str] = []
    results: list[dict] = []
    for index, spec in enumerate(specs, 1):
        if _cancel_requested(jid):
            raise Cancelled("Cancel requested")
        slot = str(spec["slot"])
        raw_id = _raw_id(jid, slot)
        # Resume: skip slots whose raw artifact was already saved in project.
        project = iconlab._load_project(pid)
        existing = next((r for r in project.get("raws") or [] if r.get("id") == raw_id), None)
        label = ("Generating %s (%d of %d)" % (spec.get("template") or ("starter " + slot), index, len(specs)))
        def mark_generating(j, label=label, slot=slot):
            p = dict(j.get("progress") or {})
            # Count only slots that are actually checkpointed.  A previous
            # "slot N is generating" label must not be mistaken for progress.
            done_slots = list(p.get("completedSlots") or [])
            p.update(completed=len(done_slots), total=len(specs), label=label,
                     phase="running", currentSlot=slot)
            j.update(status="running", progress=p)
            j.pop("currentSlot", None)
        _job_update(jid, mark_generating)
        _engine("running", label, jid)
        if existing is not None and existing.get("jobId") == jid:
            raw_id = existing["id"]
            log("skipping completed slot %s (%s)" % (slot, raw_id))
        else:
            log("generating %s slot %s seed %s" % (jid, slot, spec.get("seed")))
            result = manager.generate(job, spec, rels)
            saved = _save_generated_raw(job, spec, result, used)
            raw_id = saved["rawId"]
        completed.append(slot)
        results.append({"slot": slot, "rawId": raw_id})
        def update_progress(j, completed=completed, label=label):
            p = dict(j.get("progress") or {})
            list_slots = list(p.get("completedSlots") or [])
            if slot not in list_slots:
                list_slots.append(slot)
            p.update(completed=len(list_slots), total=len(specs), completedSlots=list_slots,
                     label="%s complete" % slot, lastCompleted=slot)
            j["progress"] = p
            j["results"] = list(results)
        _job_update(jid, update_progress)
    return {"results": results}


def _finalize_job(jid: str, status: str, *, error: str = "", warm: bool = False) -> dict:
    auto_result = None
    auto_error = ""
    pid = None
    try:
        existing_job = iconlab._read_json(iconlab._job_path(jid), {}) or {}
        pid = existing_job.get("projectId")
        # Do the CPU-only icon finishing while the job is still active so the
        # UI never observes BOTH "job done" and an older Sources-only project.
        if (status == "done" and existing_job.get("kind") == "starters"
                and existing_job.get("autoIcons") and pid and iconlab._project_path(pid).is_file()):
            try:
                auto_result = iconlab.auto_make_icon_options(pid, job_id=jid)
            except Exception as exc:
                auto_error = "%s: %s" % (type(exc).__name__, exc)
                log("automatic icon options failed for %s: %s" % (jid, auto_error))
    except Exception as exc:
        auto_error = "%s: %s" % (type(exc).__name__, exc)
        log("could not inspect job %s for automatic icon options: %s" % (jid, auto_error))

    def apply(j):
        j["status"] = status
        if auto_result is not None:
            j["autoIconsResult"] = auto_result
        if auto_error:
            j["autoIconsError"] = auto_error
        if status == "done":
            j["finishedAt"] = _now()
            j["resumable"] = False
            j["error"] = ""
            p = dict(j.get("progress") or {})
            p["phase"] = "done"
            label = "Ready — model kept warm" if warm else "Ready — model unloaded and local GPU worker stopped"
            if auto_result is not None:
                label += (" · pixel icon options ready" if auto_result.get("made")
                          else " · icon options were already present")
            if auto_error:
                label += " · automatic icon options need attention"
            p["label"] = label
            j["progress"] = p
            j["workerWarm"] = bool(warm)
        elif status == "error":
            j["error"] = error
            j["resumable"] = True
            j["finishedAt"] = _now()
            p = dict(j.get("progress") or {})
            p["phase"] = "error"
            p["label"] = "Needs attention — completed artifacts kept; resume to retry missing slots"
            j["progress"] = p
        elif status == "canceled":
            j["canceledAt"] = _now()
            j["resumable"] = True
            p = dict(j.get("progress") or {})
            p["phase"] = "canceled"
            p["label"] = "Canceled — completed artifacts kept; resume to finish missing slots"
            j["progress"] = p
        elif status == "interrupted":
            j["resumable"] = True
            j["error"] = error or "App closed while this job was active. Completed artifacts were kept; resume to continue."
            j["finishedAt"] = _now()
            p = dict(j.get("progress") or {})
            p["phase"] = "interrupted"
            p["label"] = "Interrupted — app closed; completed artifacts kept for resume"
            j["progress"] = p
    job = _job_update(jid, apply)
    pid = job.get("projectId")
    if pid and iconlab._project_path(pid).is_file():
        with iconlab._project_lock(pid):
            project = iconlab._load_project(pid)
            if status == "done":
                project.pop("regenerateRequested", None)
                iconlab._event(project, "generation-complete", jobId=jid,
                               raws=(job.get("progress") or {}).get("completedSlots") or [],
                               workerStopped=not warm, keepWarm=bool(warm), warmGraceSeconds=0,
                               autoIcons=bool(job.get("autoIcons")),
                               autoIconsMade=(auto_result or {}).get("made", False),
                               autoIconsCandidates=(auto_result or {}).get("candidatesAdded", 0))
                if auto_error:
                    iconlab._event(project, "auto-icon-options-error", jobId=jid, error=auto_error)
                project["updatedAt"] = _now()
                iconlab._write_json(iconlab._project_path(pid), project)
            elif status == "error":
                iconlab._event(project, "generation-error", jobId=jid, error=error,
                               completedSlots=(job.get("progress") or {}).get("completedSlots") or [])
                project["updatedAt"] = _now()
                iconlab._write_json(iconlab._project_path(pid), project)
            elif status == "interrupted":
                iconlab._event(project, "generation-interrupted", jobId=jid, error=error,
                               completedSlots=(job.get("progress") or {}).get("completedSlots") or [])
                project["updatedAt"] = _now()
                iconlab._write_json(iconlab._project_path(pid), project)
    return job


def _claim_next() -> dict | None:
    while True:
        job = _next_queued()
        if job is None:
            return None
        if _cancel_requested(job["id"]):
            def cancel_fn(j):
                j["status"] = "canceled"
                j["resumable"] = True
                j["error"] = ""
                j["updatedAt"] = _now()
            _job_update(job["id"], cancel_fn)
            continue
        return job


def _manager_backend(job: dict | None = None) -> str:
    opts = ((job or {}).get("options") or {}) if job is not None else iconlab._default_image_options()
    if _is_h3_image({"options": opts}) and str(opts.get("backend") or "comfyui") == "sdcpp":
        return "sdcpp"
    return "comfyui"


def _manager_for_job(job: dict | None = None) -> ComfyManager | SdCppManager:
    return SdCppManager() if _manager_backend(job) == "sdcpp" else ComfyManager()


def _warm_model(manager: ComfyManager) -> bool:
    """Load the real model cache once after an explicit Keep warm switch-on.

    Starting ComfyUI's HTTP server alone does not populate its model cache.
    One tiny local generation (never saved as a project artifact) loads the
    same UNET/text encoder/VAE/LoRA that job prompts use.  The resulting warm
    caches stay in this worker until the switch is unchecked, the app exits,
    or the parent process disappears.
    """
    from PIL import Image, ImageDraw
    if _parent_gone():
        raise ParentGone("Yoto Maker closed while warming the model")
    _engine("warming", "warming model", "")
    log("warming model cache because Keep model warm is checked")
    manager.start()
    if not iconlab.keep_warm_enabled() or _cancel_requested("warmup"):
        return False
    _engine("warming", "warming model", "")
    folder = manager.input_dir / "iconlab" / "warmup"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "warmup.png"
    opts = iconlab._default_image_options()
    is_h3 = _is_h3_image(opts)
    warm_size = int(opts.get("size") or 512)
    margin = max(24, warm_size * 24 // 100)
    im = Image.new("RGB", (warm_size, warm_size), (231, 185, 109))
    ImageDraw.Draw(im).rounded_rectangle(
        (margin, margin, warm_size - margin, warm_size - margin), radius=max(12, warm_size // 9),
        fill=(65, 137, 162),
    )
    im.save(path, "PNG")
    if not is_h3:
        opts = dict(opts, steps=1)
    job = {"id": "warmup", "kind": "warmup", "options": opts}
    spec = {"slot": "warmup", "prompt": "Warm the local image model cache. A simple flat teal rounded square on a warm ochre background.",
            "negativePrompt": "", "seed": 7}
    started = time.time()
    try:
        manager.generate(job, spec, ([str(path)] if isinstance(manager, SdCppManager)
                                     else ["iconlab/warmup/warmup.png"]))
    except Cancelled:
        return False
    if not iconlab.keep_warm_enabled():
        return False
    log("model cache warm after %.1fs" % (time.time() - started))
    return True


def _wait_warm_tick() -> str:
    """Event-lite wait only while the user explicitly keeps the model warm."""
    while True:
        if _parent_gone():
            return "parent"
        if not iconlab.keep_warm_enabled() or _cancel_requested("warmup"):
            return "off"
        if _next_queued() is not None:
            return "job"
        time.sleep(0.25)


def run_worker() -> int:
    root = iconlab.data_root()
    root.mkdir(parents=True, exist_ok=True)
    my_pid = os.getpid()
    # Own the pid file, replacing any dead marker left by the web process.
    iconlab._write_json(iconlab._pid_path(), {"pid": my_pid, "startedAt": _now(),
                                              "managedBy": "iconlab_worker", "token": secrets.token_hex(6)})
    manager: ComfyManager | SdCppManager | None = None
    lifecycle("worker_start", root=str(root))
    log("worker pid %d started; root %s" % (my_pid, root))
    try:
        while True:
            if _parent_gone():
                log("parent web service is gone; stopping managed worker tree")
                break
            job = _claim_next()
            if job is None:
                if not iconlab.keep_warm_enabled() or _parent_gone():
                    break
                # Explicit Keep model warm: load once (if idle-started) and wait
                # for another queued job or the switch to be unchecked.
                if manager is None or manager.proc is None or manager.proc.poll() is not None:
                    if manager is not None:
                        try:
                            manager.stop()
                        except Exception:
                            pass
                    manager = _manager_for_job()
                    try:
                        warmed = _warm_model(manager)
                    except ParentGone as exc:
                        log("warm-up interrupted because parent closed: %s" % exc)
                        warmed = False
                    if not warmed:
                        try:
                            manager.stop()
                        except Exception:
                            pass
                        manager = None
                        break
                _engine("idle_warm", "warm — kept running", "")
                reason = _wait_warm_tick()
                if reason == "job":
                    continue
                break
            jid = job["id"]
            _job_update(jid, lambda j: (j.update(status="loading_model", attempts=int(j.get("attempts") or 0) + 1),
                                        j.update(progress=dict(j.get("progress") or {}, phase="loading_model", label="Loading local model only for this job"))))
            _engine("loading_model", "loading model", jid)
            status, error = "done", ""
            try:
                wanted_manager = _manager_backend(job)
                if manager is not None and getattr(manager, "kind", "comfyui") != wanted_manager:
                    manager.stop()
                    manager = None
                if manager is None:
                    manager = _manager_for_job(job)
                process_job(job, manager)
            except Cancelled:
                status, error = "canceled", ""
                log("job %s canceled" % jid)
            except ParentGone as exc:
                status, error = "interrupted", str(exc)
                log("job %s interrupted because parent closed: %s" % (jid, exc))
            except Exception as exc:
                status, error = "error", "%s: %s" % (type(exc).__name__, exc)
                log("job %s failed: %s" % (jid, error))
            if status == "interrupted":
                _engine("finishing", "finishing — releasing GPU", jid)
                if manager is not None:
                    manager.stop()
                    manager = None
                _finalize_job(jid, "interrupted", error=error)
                break
            nxt = _next_queued(exclude=jid)
            if nxt is None:
                # The explicit opt-in switch overrides the normal zero-grace
                # drain: keep this exact loaded model/worker until unchecked.
                if iconlab.keep_warm_enabled() and manager is not None and manager.proc is not None and manager.proc.poll() is None:
                    _finalize_job(jid, status, error=error, warm=True)
                    _engine("idle_warm", "warm — kept running", "")
                    continue
                # Drain contract: unload + terminate BEFORE marking the final
                # job ready, so "ready" cannot be observed with a live worker.
                _engine("finishing", "finishing — releasing GPU", jid)
                _job_update(jid, lambda j: j.update(status="finishing") or j.update(
                    progress=dict(j.get("progress") or {}, phase="finishing", label="Unloading model and stopping the local GPU worker")))
                if manager is not None:
                    manager.stop()
                # Publish idle/removed-worker state before the final job becomes
                # observable as done, so "done" can never be seen with a live
                # model worker or a stale pid marker.
                _engine("idle_stopped", "idle — stopped")
                try:
                    iconlab._pid_path().unlink(missing_ok=True)
                except OSError:
                    pass
                _finalize_job(jid, status, error=error)
                break
            else:
                _finalize_job(jid, status, error=error)
                _engine("queued", "queued", nxt["id"])
    except Exception as exc:
        log("FATAL worker error: %s: %s" % (type(exc).__name__, exc))
        try:
            if manager is not None:
                manager.stop()
        except Exception:
            pass
        for job in iconlab._all_jobs():
            if job.get("status") in ("running", "loading_model", "finishing", "queued"):
                try:
                    _finalize_job(job["id"], "error", error="Worker error: %s" % exc)
                except Exception:
                    pass
        _engine("idle_stopped", "idle — stopped")
        return 1
    finally:
        try:
            if manager is not None:
                manager.stop()
        except Exception:
            pass
        info = iconlab._read_pid()
        if isinstance(info, dict) and int(info.get("pid") or 0) == my_pid:
            try:
                iconlab._pid_path().unlink(missing_ok=True)
            except OSError:
                pass
        _engine("idle_stopped", "idle — stopped")
        lifecycle("worker_exit")
        log("worker pid %d exiting; engine idle — stopped" % my_pid)
    return 0


def main(argv=None) -> int:
    global _PARENT_PID
    parser = argparse.ArgumentParser(description="Managed local Icon Lab worker")
    parser.add_argument("--root", default="")
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args(argv)
    _PARENT_PID = int(args.parent_pid or 0)
    if args.root:
        os.environ["ICONLAB_DATA"] = str(Path(args.root).resolve())
    return run_worker()


if __name__ == "__main__":
    raise SystemExit(main())
