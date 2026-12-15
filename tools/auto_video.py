"""Automated Title/Script -> Full v02-Quality YouTube Video Pipeline.

Works both locally (reads .env) and on GitHub Actions (reads env secrets).
Inputs:
  --script / --script-file  (optional) Paste your own full script; auto-cleans markdown/timestamps/stage directions.
  --title                   (optional if script provided) Generates a high-retention script via Cloudflare Llama 3.3 70B if no script is given.
  --channel                 Channel display name for the glassmorphic Subscribe outro (default: PRACTICAL PSYCHOLOGY).
  --target-minutes          Target length only when generating a script from a title (default: 8).
  --outdir                  Output directory (default: videos/<slug>).
  --dry-run                 Skip TTS/Whisper/HyperFrames render (fast local verification of script + scene JSON + media).

Zero secrets hardcoded. Reads CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN, PIXABAY_API_KEY from env or .env.
"""
from __future__ import annotations

import argparse
import base64
import html as H
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for ln in env_file.read_text(encoding="utf8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:48].rstrip("-") or "video")


def clean_script_for_tts(raw: str) -> str:
    """Strip markdown, [VISUAL: ...], (pause), timestamps like 0:00-0:35, headings so am_michael never reads notes aloud."""
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#") or s.startswith(">"):
            s = re.sub(r"^[#>\s]+", "", s).strip()
            if not s or re.match(r"^(hook|shift|intro|outro|section|part|chapter|timestamp|visual|fact-check|short)\b", s, re.I):
                continue
        # Remove bracketed stage directions like [VISUAL: ...] or [0:00]
        s = re.sub(r"\[[^\]]*\]", " ", s)
        # Remove leading timestamps like "0:00 - 0:35" or "01:23:"
        s = re.sub(r"^\d{1,2}:\d{2}(?:\s*[-–—]\s*\d{1,2}:\d{2})?\s*[:\-–—]?\s*", "", s)
        # Remove markdown emphasis & backticks
        s = re.sub(r"[*_`]+", "", s)
        s = re.sub(r"\s+", " ", s).strip()
        if s:
            lines.append(s)
    text = "\n".join(lines).strip()
    return text


def cf_chat(messages: list[dict], max_tokens: int = 3200, temperature: float = 0.65) -> str:
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not acc or not tok:
        raise RuntimeError("Missing CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN in environment/Secrets.")
    model = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{model}"
    payload = json.dumps({"messages": messages, "max_tokens": max_tokens, "temperature": temperature}).encode("utf8")
    req = urllib.request.Request(url, data=payload, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read().decode("utf8"))
    resp = data.get("result", {}).get("response", "")
    if isinstance(resp, dict):
        return json.dumps(resp)
    return str(resp).strip()


def generate_script_from_title(title: str, target_minutes: int) -> str:
    target_words = max(160, int(target_minutes * 180))
    master_path = ROOT / "brand" / "script_master_prompt.md"
    master_hint = master_path.read_text(encoding="utf8") if master_path.exists() else ""
    system = (
        "You are an elite YouTube scriptwriter for a sleek, faceless Psychology & Self-Improvement channel "
        "targeting working professionals (ages 25-40) in the UK, USA, and Canada. "
        "Blend warm empathetic opening with direct, blunt, tactical fixes. "
        "Zero AI cliches (never say 'let's be real', 'here's the part nobody talks about', 'game-changer', 'unlock', 'dive in', 'in today's world', 'hey guys welcome back', 'in conclusion', 'lastly'). "
        "Use short spoken sentences, '...' before reveals, and '—' for natural pauses. "
        "Open with a strong open loop teasing the final insight so viewers watch to the end; connect shifts with 'but'/'therefore'. "
        "Never invent statistics or fake studies; only mention well-known real psychology concepts/researchers if 100% certain. "
        "Return ONLY the clean spoken narration text — NO headings, NO timestamps, NO [VISUAL] tags, NO markdown, NO intro commentary."
    )
    user = (
        f"Write a spoken YouTube narration script of approximately {target_words} words (~{target_minutes} minutes at 180 WPM) "
        f"for the video title:\n\"{title}\"\n\nFollow these structural notes if helpful:\n{master_hint[:2000]}"
    )
    raw = cf_chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=3600, temperature=0.7)
    return clean_script_for_tts(raw)


def _extract_json_block(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        a = text.find("{")
        b = text.rfind("}")
        if a != -1 and b != -1 and b > a:
            text = text[a:b + 1]
    return json.loads(text)


def generate_scene_plan(title: str, script_text: str, words: list[dict], duration_sec: float, channel: str) -> dict:
    """Use Llama 3.3 70B to design bespoke, non-repetitive, v02-quality scenes synced to exact script anchor phrases."""
    # Aim for ~1 visual beat every 4-6s for short videos, ~6-9s for 8-min videos (fast, dynamic, inside FLUX daily quota!)
    desired_scenes = max(8, min(65, round(duration_sec / (4.5 if duration_sec < 120 else 7.5))))
    sample_anchors = []
    # Provide numbered sentence chunks with exact timestamps so the LLM picks valid verbatim anchors
    sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", script_text.replace("\n", " ")) if s.strip()]
    joined_len = len(script_text)

    system = """You are a top YouTube visual director for a dark minimal Psychology & Self-Improvement channel.
Palette: obsidian charcoal #111216, soft off-white #F4F4F2, electric cyan-blue #38BDF8.
Style rules (STRICT):
- NEVER use coding/terminal metaphors, markdown files, programmer icons, or cheesy smiling stock people.
- Every visual must LITERALLY depict the spoken psychology/workplace concept.
- Vary scene types constantly; NEVER repeat the same type twice in a row.
- Available scene types (exact JSON schema):
  1. {"type":"image","anchor":"verbatim 3-5 words","image_prompt":"DESCRIBE THE SPECIFIC CONCRETE SUBJECT matching this line (e.g. 'closed black laptop resting on a dark desk beside evening window bokeh' or 'translucent glass head silhouette with glowing cyan threads trailing backward') — DO NOT repeat generic style words","stock_query":"2-3 concrete visual words for Pixabay photo"}
  2. {"type":"punch","anchor":"verbatim 3-5 words","line1":"2-3 SHORT CAPS","line2":"1-3 SHORT CAPS","accent":"ONE WORD FROM line1/line2"}
  3. {"type":"strike","anchor":"verbatim 3-5 words","label":"IT ISN'T","wrong":"2-3 WORDS TO CROSS OUT"}
  4. {"type":"journal","anchor":"verbatim 3-5 words","journal":"Exact Real Journal Name","title":"Exact Real Paper Title","highlight":"2-3 word phrase from title","author":"Researcher Name","affiliation":"University","year":"YYYY"}
  5. {"type":"cards3","anchor":"verbatim 3-5 words","heading":"SHORT HEADING","items":[{"icon":"chat|video|doc|clock|bell_off|shield|pen|check|bolt|brain|heart|target","title":"2-3 words","sub":"3-5 words"},{"icon":"...","title":"...","sub":"..."},{"icon":"...","title":"...","sub":"..."}]}
  6. {"type":"compare2","anchor":"verbatim 3-5 words","heading":"SHORT HEADING","bad_label":"OLD WAY","bad_quote":"Short quote","bad_note":"Short consequence","good_label":"BETTER WAY","good_quote":"Short quote","good_note":"Short benefit"}
  7. {"type":"phone","anchor":"verbatim 3-5 words","time":"8:00","app":"Slack · Work","sender":"Team","message":"Short realistic notification text","dnd_text":"Do Not Disturb · ON"}
  8. {"type":"bars","anchor":"verbatim 3-5 words","heading":"SHORT HEADING","left_label":"Focused Energy","left_pct":58,"right_label":"Drained / Distracted","right_pct":42}
  9. {"type":"outro","anchor":"final CTA words","tagline":"Sharp weekly guides for focused professionals.","save_text":"Save for tonight"}

- NEVER repeat the same punch headline twice in one video.
- Only use "journal" if the script actually names a real researcher/study; otherwise use "image" or "cards3".
- Always make the FIRST scene "image" (anchor = first 4 words of the script).
- Always make the LAST scene "outro".
- Include 1 "thumbnail" object: {"kicker":"2 WORDS","line1":"1-2 WORDS","accent_word":"1 WORD","image_prompt":"DESCRIBE ONE SPECIFIC glowing focal object (e.g. 'low glowing battery icon floating on right side of dark desk'), zero text"}.
- Include "shorts": array of 3 objects [{"hook":"1-line hook","start_quote":"verbatim start","end_quote":"verbatim end"}].
- Every "anchor" MUST be copied verbatim from the script in chronological order.
- Return STRICT valid JSON only. No markdown commentary."""

    user = (
        f"TITLE: {title}\n"
        f"DURATION: {duration_sec:.1f}s (aim for ~{desired_scenes} scenes total)\n"
        f"CHANNEL: {channel}\n\n"
        f"SCRIPT (use exact verbatim anchors in chronological order):\n{script_text[:12000]}\n\n"
        'Return JSON: {"thumbnail":{...},"shorts":[...],"scenes":[...]}'
    )
    try:
        raw = cf_chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=4000, temperature=0.45)
        plan = _extract_json_block(raw)
        if not isinstance(plan.get("scenes"), list) or len(plan["scenes"]) < 3:
            raise ValueError("Too few scenes returned")
        return plan
    except Exception as ex:
        print(f"! LLM scene-plan fallback ({ex}) — building clean automatic plan")
        return _fallback_scene_plan(title, script_text, desired_scenes, channel)


def _fallback_scene_plan(title: str, script_text: str, n: int, channel: str) -> dict:
    toks = script_text.split()
    step = max(8, len(toks) // max(4, n))
    scenes = []
    for i in range(0, len(toks), step):
        anchor = " ".join(toks[i:i + 4])
        if i == 0:
            scenes.append({
                "type": "image",
                "anchor": anchor,
                "image_prompt": f"Moody minimalist dark obsidian desk scene evoking {title}, subtle #38BDF8 cyan rim light, zero text, zero faces",
                "stock_query": "dark desk night",
            })
        elif i + step >= len(toks):
            scenes.append({"type": "outro", "anchor": anchor, "tagline": "Sharp weekly guides for focused professionals.", "save_text": "Save for tonight"})
        elif (i // step) % 3 == 1:
            words_chunk = " ".join(toks[i:i + 3]).upper()
            scenes.append({"type": "punch", "anchor": anchor, "line1": "READ THAT", "line2": words_chunk[:18], "accent": words_chunk.split()[-1][:14] if words_chunk.split() else "AGAIN"})
        else:
            scenes.append({
                "type": "image",
                "anchor": anchor,
                "image_prompt": f"Sleek dark minimalist editorial photography for psychology concept: {' '.join(toks[i:i+10])}, #111216 obsidian shadows, #38BDF8 subtle cyan light, zero text",
                "stock_query": "minimalist dark room night",
            })
    if scenes[-1]["type"] != "outro":
        scenes.append({"type": "outro", "anchor": " ".join(toks[-4:]), "tagline": "Sharp weekly guides for focused professionals.", "save_text": "Save for tonight"})
    return {
        "thumbnail": {
            "kicker": "MINDSET SHIFT",
            "line1": "STOP",
            "accent_word": "THIS.",
            "image_prompt": f"Minimal glowing geometric object symbolizing {title} on pure #111216 dark background, #38BDF8 cyan rim light, zero text",
        },
        "shorts": [],
        "scenes": scenes,
    }


def _crop_16x9(src_bytes: bytes, dst: pathlib.Path, size: tuple[int, int] = (1920, 1080), darken: float = 0.88) -> None:
    from io import BytesIO
    im = Image.open(BytesIO(src_bytes)).convert("RGB")
    tw, th = size
    sw, sh = im.size
    target_r = tw / th
    cur_r = sw / sh
    if cur_r > target_r:
        nw = int(sh * target_r)
        left = (sw - nw) // 2
        im = im.crop((left, 0, left + nw, sh))
    elif cur_r < target_r:
        nh = int(sw / target_r)
        top = (sh - nh) // 2
        im = im.crop((0, top, sw, top + nh))
    im = im.resize((tw, th), Image.Resampling.LANCZOS)
    im = ImageEnhance.Brightness(im).enhance(darken)
    im = ImageEnhance.Contrast(im).enhance(1.06)
    im.save(dst, quality=92)


def fetch_cf_image(prompt: str, dst: pathlib.Path, size: tuple[int, int] = (1920, 1080)) -> bool:
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not acc or not tok:
        return False
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    full_prompt = (
        f"{prompt}. Cinematic dark minimalist photography, well-lit subject with soft cyan-blue (#38BDF8) rim highlight, "
        "deep obsidian charcoal (#111216) shadows, sharp editorial composition, ultra-clean lower third, no text, no watermark, no logos."
    )
    body = json.dumps({"prompt": full_prompt, "steps": 6}).encode("utf8")
    req = urllib.request.Request(url, data=body, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.loads(r.read().decode("utf8"))
        b64 = res.get("result", {}).get("image")
        if b64:
            _crop_16x9(base64.b64decode(b64), dst, size=size, darken=0.92)
            return True
    except Exception as ex:
        print(f"  ! CF FLUX failed ({ex})")
    return False


def fetch_pixabay_image(query: str, dst: pathlib.Path, used_ids: set[int], size: tuple[int, int] = (1920, 1080)) -> bool:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key or not query:
        return False
    q = urllib.parse.urlencode({
        "key": key, "q": query[:80], "image_type": "photo",
        "orientation": "horizontal", "safesearch": "true",
        "min_width": 1280, "per_page": 10,
    })
    try:
        req = urllib.request.Request(f"https://pixabay.com/api/?{q}", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf8"))
        for hit in data.get("hits", []):
            hid = hit.get("id")
            if hid in used_ids:
                continue
            img_url = hit.get("largeImageURL") or hit.get("webformatURL")
            if not img_url:
                continue
            with urllib.request.urlopen(urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=25) as ir:
                _crop_16x9(ir.read(), dst, size=size, darken=0.72)
            used_ids.add(hid)
            return True
    except Exception as ex:
        print(f"  ! Pixabay fallback failed ({ex})")
    return False


def download_fonts(fdir: pathlib.Path) -> None:
    fdir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("Montserrat", 900, 0), ("Inter", 500, 0), ("Inter", 600, 0), ("Inter", 700, 0),
        ("JetBrains Mono", 500, 0), ("Playfair Display", 600, 1), ("Playfair Display", 700, 0),
    ]
    for fam, wt, ital in specs:
        name = fam.replace(" ", "_") + (f"_i{wt}.ttf" if ital else f"_{wt}.ttf")
        dst = fdir / name
        if dst.exists() and dst.stat().st_size > 10_000:
            continue
        slug = fam.replace(" ", "+")
        ax = f"ital,wght@{ital},{wt}" if ital else f"wght@{wt}"
        url = f"https://fonts.googleapis.com/css2?family={slug}:{ax}&display=block"
        css = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "curl/7.68.0"}), timeout=15).read().decode("utf8")
        m = re.search(r"url\((https://[^)]+\.ttf)\)", css)
        if m:
            dst.write_bytes(urllib.request.urlopen(m.group(1), timeout=20).read())


def make_ambient(dst: pathlib.Path, duration_sec: float) -> None:
    dur = max(12.0, duration_sec + 4.0)
    sr = 48000
    t = np.linspace(0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
    chords = [
        [65.41, 130.81, 155.56, 196.00, 293.66],
        [51.91, 103.83, 155.56, 196.00, 261.63],
        [43.65, 130.81, 174.61, 207.65, 261.63],
        [77.78, 116.54, 155.56, 196.00, 233.08],
    ]
    cycle = 16.5
    sig = np.zeros_like(t)
    rng = np.random.default_rng(42)
    n_segs = max(1, int(math.ceil(dur / cycle)))
    for i in range(n_segs):
        freqs = chords[i % len(chords)]
        center = (i + 0.5) * cycle
        w = np.clip(1.0 - np.abs(t - center) / (cycle * 0.72), 0.0, 1.0)
        env = 0.5 * (1.0 - np.cos(np.pi * w))
        pad = np.zeros_like(t)
        for fi, f in enumerate(freqs):
            g = 0.35 if fi == 0 else (0.19 if fi == 1 else 0.12)
            det = 0.0028 * (fi - 2)
            p1, p2 = rng.uniform(0, 6.28), rng.uniform(0, 6.28)
            lfo = 0.85 + 0.15 * np.sin(2 * np.pi * (0.07 + 0.02 * fi) * t + p1)
            pad += g * lfo * (np.sin(2 * np.pi * f * (1 - det) * t + p1) + 0.4 * np.sin(2 * np.pi * f * (1 + det) * t + p2))
        sig += env * pad
    fi_n, fo_n = int(1.5 * sr), int(3.0 * sr)
    sig[:fi_n] *= np.linspace(0, 1, fi_n, dtype=np.float32)
    sig[-fo_n:] *= np.linspace(1, 0, fo_n, dtype=np.float32)
    left = (sig / (float(np.max(np.abs(sig))) + 1e-9) * 0.7).astype(np.float32)
    right = np.roll(left, int(0.014 * sr))
    pcm = np.clip(np.stack([left, right], axis=1) * 32767.0, -32767, 32767).astype(np.int16)
    tmp = dst.with_name("_amb_raw.wav")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes(pcm.tobytes())
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", str(tmp),
        "-af", "lowpass=f=680,highpass=f=45,loudnorm=I=-18:TP=-3:LRA=7",
        "-ar", "48000", str(dst),
    ], check=True)
    tmp.unlink(missing_ok=True)


def make_thumbnail(thumb_spec: dict, img_path: pathlib.Path | None, fdir: pathlib.Path, dst: pathlib.Path) -> None:
    W, H_ = 1280, 720
    canvas = Image.new("RGBA", (W, H_), (11, 12, 16, 255))
    if img_path and img_path.exists():
        bg = Image.open(img_path).convert("RGBA").resize((W, H_), Image.Resampling.LANCZOS)
        # Shift moody image subtly right & darken left side for razor-sharp text legibility
        canvas = Image.alpha_composite(canvas, bg)
        scrim = Image.new("RGBA", (W, H_), (0, 0, 0, 0))
        sd = ImageDraw.Draw(scrim)
        for x in range(W):
            a = int(max(0, min(230, 230 * (1 - x / (W * 0.85)))))
            sd.line([(x, 0), (x, H_)], fill=(11, 12, 16, a))
        canvas = Image.alpha_composite(canvas, scrim)
    else:
        gl = Image.new("RGBA", (W, H_), (0, 0, 0, 0))
        ImageDraw.Draw(gl).ellipse([720, 120, 1200, 600], fill=(56, 189, 248, 85))
        canvas = Image.alpha_composite(canvas, gl.filter(ImageFilter.GaussianBlur(70)))

    f_big = ImageFont.truetype(str(fdir / "Montserrat_900.ttf"), 118)
    f_mono = ImageFont.truetype(str(fdir / "JetBrains_Mono_500.ttf"), 28)
    dr = ImageDraw.Draw(canvas)
    kicker = str(thumb_spec.get("kicker", "PSYCHOLOGY")).upper()[:22]
    l1 = str(thumb_spec.get("line1", "STOP")).upper()[:14]
    acc = str(thumb_spec.get("accent_word", "THIS.")).upper()[:14]
    dr.text((76, 188), kicker, fill=(148, 163, 184), font=f_mono)
    dr.text((72, 244), l1, fill=(244, 244, 242), font=f_big)
    glow = Image.new("RGBA", (W, H_), (0, 0, 0, 0))
    ImageDraw.Draw(glow).text((72, 372), acc, fill=(56, 189, 248, 200), font=f_big)
    canvas = Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(18)))
    ImageDraw.Draw(canvas).text((72, 372), acc, fill=(56, 189, 248), font=f_big)
    canvas.convert("RGB").save(dst)


ICON_SVGS = {
    "chat": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    "video": '<rect x="2" y="6" width="14" height="12" rx="3"/><path d="M16 10l6-3v10l-6-3z"/>',
    "doc": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 3"/>',
    "bell_off": '<path d="M13.73 21a2 2 0 0 1-3.46 0M18.63 13A17.89 17.89 0 0 1 18 8M6.26 6.26A5.86 5.86 0 0 0 6 8c0 7-3 9-3 9h14M18 8a6 6 0 0 0-9.33-5M1 1l22 22"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
    "pen": '<path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    "check": '<path d="M20 6L9 17l-5-5"/>',
    "bolt": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    "brain": '<circle cx="12" cy="12" r="9"/><path d="M9 9h.01M15 9h.01M8 15c1.5 1.5 6.5 1.5 8 0"/>',
    "heart": '<path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/>',
    "target": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
}


def norm(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


def resolve_scene_times(scenes: list[dict], words: list[dict], end_sec: float) -> list[dict]:
    toks = [norm(w["w"]) for w in words]
    pos = 0
    resolved = []
    for idx, sc in enumerate(scenes):
        if idx == 0:
            t_start = 0.0
        else:
            anchor = str(sc.get("anchor", ""))
            want = [norm(x) for x in anchor.split() if norm(x)]
            found = None
            if want:
                target = "".join(want[:4])
                for i in range(pos, len(toks)):
                    got = ""
                    for j in range(i, min(i + 8, len(toks))):
                        got += toks[j]
                        if got == target or (len(target) >= 8 and got.startswith(target)):
                            found = i; break
                        if not target.startswith(got):
                            break
                    if found is not None:
                        break
            if found is not None:
                t_start = words[found]["s"]
                pos = found + 1
            else:
                # Even chronological fallback
                frac = idx / max(1, len(scenes))
                t_start = round(frac * end_sec, 2)
        item = dict(sc)
        item["t"] = round(max(0.0, t_start), 3)
        resolved.append(item)

    # Ensure strictly increasing with minimum 1.4s duration
    for i in range(1, len(resolved)):
        if resolved[i]["t"] < resolved[i - 1]["t"] + 1.4:
            resolved[i]["t"] = round(resolved[i - 1]["t"] + 1.4, 3)
    # Clamp tail cleanly
    if resolved and resolved[-1]["t"] > end_sec - 2.0:
        resolved[-1]["t"] = round(max(0.0, end_sec - 4.0), 3)
    for i, sc in enumerate(resolved):
        sc["e"] = round(resolved[i + 1]["t"] if i + 1 < len(resolved) else end_sec, 3)
    return resolved


def build_hyperframes_project(
    proj: pathlib.Path, scenes: list[dict], words: list[dict],
    voice_end: float, end_sec: float, channel: str
) -> None:
    comps = proj / "compositions"
    comps.mkdir(parents=True, exist_ok=True)
    # Hide captions during punch, strike, and outro scenes (never duplicate text!)
    hide_ranges = [(s["t"] - 0.04, s["e"] + 0.04) for s in scenes if s.get("type") in ("punch", "strike", "outro")]

    # Merge hyphen tokens cleanly
    merged = []
    for w in words:
        if w["w"].startswith("-") and merged:
            merged[-1] = {"w": merged[-1]["w"] + w["w"], "s": merged[-1]["s"], "e": w["e"]}
        else:
            merged.append(dict(w))

    # Group visible words into 5-6 word chunks with ZERO overlap
    runs, cur = [], []
    for w in merged:
        mid = (w["s"] + w["e"]) / 2
        if any(a <= mid <= b for a, b in hide_ranges):
            if cur:
                runs.append(cur); cur = []
        else:
            cur.append(w)
    if cur:
        runs.append(cur)

    chunks = []
    for run in runs:
        buf = []
        for i, w in enumerate(run):
            buf.append(w)
            rem = len(run) - (i + 1)
            if len(buf) >= 6:
                chunks.append(buf); buf = []
            elif len(buf) == 5 and (w["w"][-1] in ".?!" or rem >= 5 or rem == 0):
                chunks.append(buf); buf = []
        if buf:
            if chunks and chunks[-1][-1]["e"] > run[0]["s"] - 0.8 and len(buf) < 4:
                m2 = chunks[-1] + buf
                if len(m2) <= 7:
                    chunks[-1] = m2
                else:
                    sp = (len(m2) + 1) // 2
                    chunks[-1] = m2[:sp]; chunks.append(m2[sp:])
            else:
                chunks.append(buf)

    cap_html, cap_js = [], []
    for ci, ch in enumerate(chunks):
        c_start = max(0.0, ch[0]["s"] - 0.03)
        c_end = ch[-1]["e"] + 0.18
        if ci + 1 < len(chunks) and chunks[ci + 1][0]["s"] - 0.03 < c_end + 0.5:
            c_end = chunks[ci + 1][0]["s"] - 0.03
        for a, b in hide_ranges:
            if c_start < a < c_end:
                c_end = a
        spans = []
        for wi, w in enumerate(ch):
            wid = f"cw_{ci}_{wi}"
            txt = re.sub(r"[^\w'’\-.,?!]", "", w["w"]).upper()
            spans.append(f'<span class="cw" id="{wid}">{H.escape(txt)}</span>')
            w_on = max(c_start, w["s"] - 0.01)
            cap_js.append(f'tl.set("#{wid}",{{color:"#38BDF8",textShadow:"0 0 22px rgba(56,189,248,0.85), 0 0 6px rgba(56,189,248,0.5)"}},{w_on:.3f});')
            if wi + 1 < len(ch):
                w_off = max(w_on + 0.04, ch[wi + 1]["s"] - 0.01)
                cap_js.append(f'tl.set("#{wid}",{{color:"#F4F4F2",textShadow:"0 4px 18px rgba(0,0,0,0.92)"}},{w_off:.3f});')
        cid = f"cg_{ci}"
        llen = len(" ".join(x["w"] for x in ch))
        fs = 42 if llen > 42 else (46 if llen > 36 else 50)
        cap_html.append(f'<div class="cg" id="{cid}" style="font-size:{fs}px">{" ".join(spans)}</div>')
        cap_js.append(f'tl.set("#{cid}",{{opacity:0}},0);tl.set("#{cid}",{{opacity:1}},{c_start:.3f});tl.set("#{cid}",{{opacity:0}},{c_end:.3f});')

    (comps / "captions.html").write_text(f'''<template id="captions-template">
<div id="root" data-composition-id="captions" data-width="1920" data-height="1080" data-start="0" data-duration="{end_sec:.3f}">
<style>
#root {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: transparent; pointer-events: none; }}
.cap-wrap {{ position: absolute; left: 80px; right: 80px; top: 676px; height: 76px; display: flex; align-items: center; justify-content: center; }}
.cg {{ position: absolute; left: 0; right: 0; text-align: center; font-family: "Montserrat", sans-serif; font-weight: 900; line-height: 1.08; letter-spacing: -0.015em; text-transform: uppercase; white-space: nowrap; color: #F4F4F2; opacity: 0; }}
.cw {{ display: inline-block; margin: 0 0.13em; color: #F4F4F2; text-shadow: 0 4px 18px rgba(0,0,0,0.92), 0 0 2px rgba(0,0,0,0.9); }}
</style>
<div class="cap-wrap" data-layout-allow-overlap="true">{chr(10).join(cap_html)}</div>
<script>(function(){{const tl=gsap.timeline({{paused:true}});{"".join(cap_js)}window.__timelines=window.__timelines||{{}};window.__timelines["captions"]=tl;}})();</script>
</div>
</template>''', encoding="utf8")

    # Scenes HTML + JS
    sc_blocks, sc_js = [], []
    for k, s in enumerate(scenes):
        sid = f"s{k}"
        t, e = s["t"], s["e"]
        dur = max(0.6, e - t)
        typ = s.get("type", "image")
        sc_js.append(f'tl.set("#{sid}",{{opacity:0}},0);tl.fromTo("#{sid}",{{opacity:0}},{{opacity:1,duration:0.22,ease:"power2.out"}},{t:.3f});')
        if k + 1 < len(scenes):
            sc_js.append(f'tl.to("#{sid}",{{opacity:0,duration:0.15,ease:"power1.in"}},{max(t + 0.25, e - 0.14):.3f});')

        if typ == "image" and s.get("_img"):
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><img class="fullimg" id="{sid}_i" src="assets/img/{s["_img"]}" alt=""/>'
                f'<div class="vignette"></div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.0}},{{scale:1.07,duration:{dur:.2f},ease:"none"}},{t:.3f});')
        elif typ == "punch":
            l1 = H.escape(str(s.get("line1", "")).upper())
            l2 = H.escape(str(s.get("line2", "")).upper())
            acc = str(s.get("accent", "")).upper()
            def hl(txt):
                if acc and acc in txt:
                    return txt.replace(acc, f'<span class="cyan-glow">{acc}</span>', 1)
                return txt
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div>'
                f'<div class="k-center"><div class="k-big" id="{sid}_a">{hl(l1)}</div>'
                f'<div class="k-big" id="{sid}_b" style="margin-top:10px">{hl(l2)}</div></div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_a",{{y:36,opacity:0}},{{y:0,opacity:1,duration:0.32,ease:"expo.out"}},{t + 0.04:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_b",{{y:40,opacity:0}},{{y:0,opacity:1,duration:0.34,ease:"expo.out"}},{t + 0.34:.3f});')
        elif typ == "strike":
            st_lbl = H.escape(str(s.get("label", "IT ISN'T")).upper())
            st_wrg = H.escape(str(s.get("wrong", "")).upper())
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div>'
                f'<div class="k-center"><div class="k-sub mono">{st_lbl}</div>'
                f'<div class="k-big"><span class="k-line" id="{sid}_w">{st_wrg}'
                f'<i class="k-slash" id="{sid}_sl"></i></span></div></div></div>'
            )
            sc_js.append(f'gsap.set("#{sid}_sl",{{scaleX:0}});tl.fromTo("#{sid}_w",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.3,ease:"expo.out"}},{t + 0.04:.3f});tl.to("#{sid}_sl",{{scaleX:1,duration:0.34,ease:"power2.inOut"}},{t + 0.65:.3f});tl.to("#{sid}_w",{{opacity:0.46,duration:0.25}},{t + 1.0:.3f});')
        elif typ == "journal":
            jt = H.escape(str(s.get("title", "")))
            h_phrase = H.escape(str(s.get("highlight", "")))
            if h_phrase and h_phrase.lower() in jt.lower():
                jt = re.sub(re.escape(h_phrase), lambda m: f'<span class="hl-wrap"><i class="hl-bar" id="{sid}_hl"></i>{m.group(0)}</span>', jt, count=1, flags=re.I)
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="paper-stage"><div class="paper-card" id="{sid}_c">'
                f'<div class="paper-top mono"><span>{H.escape(str(s.get("journal", "PSYCHOLOGY RESEARCH")))}</span><span>{H.escape(str(s.get("year", "")))}</span></div>'
                f'<div class="paper-title">“{jt}”</div>'
                f'<div class="paper-meta"><div><div class="paper-author">{H.escape(str(s.get("author", "")))}</div>'
                f'<div class="paper-affil">{H.escape(str(s.get("affiliation", "")))}</div></div>'
                f'<div class="paper-year mono">{H.escape(str(s.get("year", "")))}</div></div></div></div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_c",{{y:42,scale:0.96,opacity:0}},{{y:0,scale:1,opacity:1,duration:0.42,ease:"expo.out"}},{t + 0.04:.3f});')
            if f'id="{sid}_hl"' in sc_blocks[-1]:
                sc_js.append(f'gsap.set("#{sid}_hl",{{scaleX:0}});tl.to("#{sid}_hl",{{scaleX:1,duration:0.55,ease:"power2.out"}},{t + 0.55:.3f});')
        elif typ == "cards3":
            items = (s.get("items") or [])[:3]
            cards_h = []
            for ci, it in enumerate(items):
                svg = ICON_SVGS.get(it.get("icon", "check"), ICON_SVGS["check"])
                cards_h.append(
                    f'<div class="s3card" id="{sid}_c{ci}"><div class="s3num mono">0{ci + 1}</div>'
                    f'<svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="#38BDF8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{svg}</svg>'
                    f'<div class="s3title">{H.escape(str(it.get("title", "")))}</div>'
                    f'<div class="s3sub">{H.escape(str(it.get("sub", "")))}</div></div>'
                )
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="step3-stage">'
                f'<div class="step3-head mono">{H.escape(str(s.get("heading", "")).upper())}</div>'
                f'<div class="step3-row">{"".join(cards_h)}</div></div></div>'
            )
            for ci in range(len(items)):
                sc_js.append(f'tl.fromTo("#{sid}_c{ci}",{{y:34,opacity:0}},{{y:0,opacity:1,duration:0.34,ease:"expo.out"}},{t + 0.08 + ci * min(0.65, dur / 5):.3f});')
        elif typ == "compare2":
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="em-stage">'
                f'<div class="em-step mono">{H.escape(str(s.get("heading", "")).upper())}</div>'
                f'<div class="em-row">'
                f'<div class="em-card bad" id="{sid}_l"><div class="em-hd"><span>Old response</span><span class="em-badge red">{H.escape(str(s.get("bad_label", "OLD WAY")))}</span></div>'
                f'<div class="em-quote">“{H.escape(str(s.get("bad_quote", "")))}”</div>'
                f'<div class="em-foot" style="color:#FCA5A5">✕ {H.escape(str(s.get("bad_note", "")))}</div></div>'
                f'<div class="em-card good" id="{sid}_r"><div class="em-hd"><span>Better response</span><span class="em-badge cyan">{H.escape(str(s.get("good_label", "BETTER")))}</span></div>'
                f'<div class="em-quote">“{H.escape(str(s.get("good_quote", "")))}”</div>'
                f'<div class="em-foot" style="color:#38BDF8">✓ {H.escape(str(s.get("good_note", "")))}</div></div>'
                f'</div></div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_l",{{x:-36,opacity:0}},{{x:0,opacity:1,duration:0.36,ease:"expo.out"}},{t + 0.1:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_r",{{x:36,opacity:0}},{{x:0,opacity:1,duration:0.38,ease:"expo.out"}},{t + min(1.2, dur * 0.4):.3f});')
            sc_js.append(f'tl.to("#{sid}_l",{{opacity:0.46,duration:0.3}},{t + min(1.7, dur * 0.55):.3f});')
        elif typ == "phone":
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="ph-stage">'
                f'<div class="ph-copy"><div class="ph-step mono">EVENING BOUNDARY</div>'
                f'<div class="ph-h">SILENCE<br/>AFTER <span class="cyan-glow">HOURS.</span></div>'
                f'<div class="ph-toggle"><div class="tg-pill" id="{sid}_tgp"><i class="tg-knob" id="{sid}_tgk"></i></div>'
                f'<div style="font-size:19px;font-weight:700;color:#F4F4F2">Work Notifications</div></div></div>'
                f'<div class="iphone" id="{sid}_ph"><div class="iphone-scr"><div class="notch"></div>'
                f'<div class="ph-date">Evening</div><div class="ph-clock">{H.escape(str(s.get("time", "8:00")))}</div>'
                f'<div class="ph-notif" id="{sid}_nt"><div class="ph-n-hd"><span class="ph-n-app"><i class="ph-n-dot"></i>{H.escape(str(s.get("app", "Work")))}</span><span>now</span></div>'
                f'<div class="ph-n-title">{H.escape(str(s.get("sender", "Team")))}</div>'
                f'<div class="ph-n-body">{H.escape(str(s.get("message", "")))}</div></div>'
                f'<div class="ph-dnd" id="{sid}_dnd">{H.escape(str(s.get("dnd_text", "Do Not Disturb · ON")))}</div>'
                f'</div></div></div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_ph",{{y:46,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out"}},{t + 0.05:.3f});')
            sc_js.append(f'gsap.set(["#{sid}_nt","#{sid}_dnd"],{{opacity:0}});tl.fromTo("#{sid}_nt",{{y:-40,opacity:0}},{{y:0,opacity:1,duration:0.35,ease:"back.out(1.7)"}},{t + 0.55:.3f});')
            sc_js.append(f'tl.to("#{sid}_tgk",{{x:32,duration:0.25,ease:"power2.out"}},{t + min(2.0, dur * 0.58):.3f});tl.to("#{sid}_tgp",{{backgroundColor:"#38BDF8",duration:0.25}},{t + min(2.0, dur * 0.58):.3f});tl.fromTo("#{sid}_dnd",{{y:16,opacity:0}},{{y:0,opacity:1,duration:0.3}},{t + min(2.0, dur * 0.58):.3f});')
        elif typ == "bars":
            lp = max(10, min(90, int(s.get("left_pct", 55))))
            rp = 100 - lp
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="s8-overlay">'
                f'<div class="s8-pill mono">{H.escape(str(s.get("heading", "FOCUS SPLIT")).upper())}</div>'
                f'<div class="s8-bar-card"><div class="s8-lbls"><span style="color:#38BDF8">{H.escape(str(s.get("left_label", "Available Focus")))} · {lp}%</span>'
                f'<span style="color:#FCA5A5">{H.escape(str(s.get("right_label", "Drained")))} · {rp}%</span></div>'
                f'<div class="s8-track"><div class="s8-now" id="{sid}_n"></div><div class="s8-stuck" id="{sid}_st" style="width:{rp}%"></div></div></div></div></div>'
            )
            sc_js.append(f'gsap.set("#{sid}_st",{{opacity:0}});tl.to("#{sid}_n",{{scaleX:{lp/100:.2f},duration:0.75,ease:"power2.inOut"}},{t + 0.35:.3f});tl.to("#{sid}_st",{{opacity:1,duration:0.4}},{t + 0.55:.3f});')
        elif typ == "outro":
            parts = channel.upper().split()
            ch_html = (H.escape(" ".join(parts[:-1])) + ' <span class="cyan-glow">' + H.escape(parts[-1]) + '</span>') if len(parts) > 1 else f'<span class="cyan-glow">{H.escape(channel.upper())}</span>'
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="outro-stage">'
                f'<div class="outro-ring" id="{sid}_r1"></div><div class="outro-ring" id="{sid}_r2"></div>'
                f'<div class="outro-card" id="{sid}_card">'
                f'<div class="outro-emblem"><svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="#0B111A" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 3"/></svg></div>'
                f'<div><div class="outro-title">{ch_html}</div><div class="outro-sub">{H.escape(str(s.get("tagline", "Sharp weekly guides for focused professionals.")))}</div></div>'
                f'<div class="outro-actions">'
                f'<div class="icon-pill" id="{sid}_sv"><svg id="{sid}_bm" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#38BDF8" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg><span>{H.escape(str(s.get("save_text", "Save for tonight")))}</span></div>'
                f'<div class="sub-btn" id="{sid}_sb"><span>SUBSCRIBE</span><div class="sub-btn-done" id="{sid}_dn"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#0B111A" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5L20 7"/></svg><span>SUBSCRIBED</span></div></div>'
                f'<div class="bell-circle" id="{sid}_bl"><svg id="{sid}_bs" width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="#F4F4F2" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg></div>'
                f'</div></div></div></div>'
            )
            at_sub = t + min(1.5, dur * 0.35)
            sc_js.append(
                f'tl.fromTo("#{sid}_card",{{scale:0.92,y:32,opacity:0}},{{scale:1,y:0,opacity:1,duration:0.46,ease:"expo.out"}},{t + 0.05:.3f});'
                f'tl.to("#{sid}_sv",{{borderColor:"#38BDF8",backgroundColor:"rgba(56,189,248,0.16)",duration:0.25}},{t + 0.4:.3f});'
                f'tl.to("#{sid}_bm",{{attr:{{fill:"#38BDF8"}},duration:0.2}},{t + 0.4:.3f});'
                f'tl.to("#{sid}_sb",{{scale:0.94,duration:0.1}},{at_sub - 0.1:.3f});'
                f'tl.to("#{sid}_sb",{{scale:1.04,duration:0.2,ease:"back.out(2)"}},{at_sub:.3f});'
                f'tl.to("#{sid}_dn",{{opacity:1,duration:0.18}},{at_sub:.3f});'
                f'tl.to("#{sid}_sb",{{scale:1.0,duration:0.2}},{at_sub + 0.25:.3f});'
                f'tl.fromTo("#{sid}_r1",{{scale:0.7,opacity:0.7}},{{scale:2.35,opacity:0,duration:1.25,ease:"power2.out"}},{at_sub:.3f});'
                f'tl.fromTo("#{sid}_r2",{{scale:0.7,opacity:0.5}},{{scale:2.8,opacity:0,duration:1.55,ease:"power2.out"}},{at_sub + 0.2:.3f});'
                f'tl.to("#{sid}_bl",{{borderColor:"#38BDF8",backgroundColor:"rgba(56,189,248,0.18)",duration:0.25}},{at_sub + 0.3:.3f});'
                f'tl.to("#{sid}_bs",{{stroke:"#38BDF8",duration:0.2}},{at_sub + 0.3:.3f});'
                f'tl.fromTo("#{sid}_bs",{{rotation:0,transformOrigin:"50% 10%"}},{{rotation:18,duration:0.12,yoyo:true,repeat:5,ease:"sine.inOut"}},{at_sub + 0.35:.3f});'
            )
        else:
            # Sleek dark ambient fallback card
            sc_blocks.append(f'<div class="sc" id="{sid}"><div class="bg-base"></div></div>')

    # CSS matches v02 exactly!
    css = '''
#root { position: relative; width: 1920px; height: 1080px; overflow: hidden; background: #111216; color: #F4F4F2; font-family: "Inter", sans-serif; }
.sc { position: absolute; inset: 0; opacity: 0; overflow: hidden; }
.bg-base { position: absolute; inset: 0; background: repeating-radial-gradient(circle at 50% 42%, transparent 0 115px, rgba(56,189,248,0.035) 115px 116.5px), radial-gradient(ellipse 66% 54% at 82% 16%, rgba(56,189,248,0.16), transparent 62%), radial-gradient(ellipse 52% 46% at 18% 82%, rgba(56,189,248,0.07), transparent 64%), #111216; }
.fullimg { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
.vignette { position: absolute; inset: 0; background: linear-gradient(180deg, rgba(17,18,22,0.22) 0%, rgba(17,18,22,0.06) 40%, rgba(17,18,22,0.68) 72%, rgba(17,18,22,0.94) 100%); }
.cyan-glow { color: #38BDF8; text-shadow: 0 0 32px rgba(56,189,248,0.62), 0 0 10px rgba(56,189,248,0.42); }
.mono { font-family: "JetBrains Mono", monospace; }
.k-center { position: absolute; left: 100px; right: 100px; top: 0; bottom: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }
.k-big { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 112px; line-height: 1.02; letter-spacing: -0.03em; text-transform: uppercase; color: #F4F4F2; }
.k-line { position: relative; display: inline-block; }
.k-slash { position: absolute; left: -3%; right: -3%; top: 52%; height: 14px; border-radius: 7px; background: #EF4444; box-shadow: 0 0 26px rgba(239,68,68,0.7); transform-origin: 0% 50%; }
.k-sub { margin-bottom: 20px; font-size: 28px; color: #64748B; font-weight: 600; letter-spacing: 0.1em; }
.paper-stage { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; padding-bottom: 240px; }
.paper-card { width: 1160px; padding: 54px 68px; border-radius: 18px; background: linear-gradient(180deg, #F9F8F4 0%, #EFECE3 100%); color: #16171B; box-shadow: 0 50px 120px rgba(0,0,0,0.72), 0 0 80px rgba(56,189,248,0.12); }
.paper-top { display: flex; justify-content: space-between; align-items: center; padding-bottom: 18px; border-bottom: 2px solid #D5D0C3; font-size: 16px; letter-spacing: 0.1em; text-transform: uppercase; color: #5B5952; font-weight: 600; }
.paper-title { margin-top: 26px; font-family: "Playfair Display", Georgia, serif; font-weight: 700; font-size: 46px; line-height: 1.22; color: #16171B; }
.hl-wrap { position: relative; display: inline-block; z-index: 1; padding: 0 6px; }
.hl-bar { position: absolute; left: 0; right: 0; bottom: 4px; height: 82%; background: rgba(56,189,248,0.34); border-radius: 5px; z-index: -1; transform-origin: 0% 50%; }
.paper-meta { margin-top: 28px; display: flex; align-items: center; justify-content: space-between; padding-top: 18px; border-top: 1px solid #DDD8CC; }
.paper-author { font-size: 26px; font-weight: 700; color: #16171B; }
.paper-affil { font-size: 18px; color: #5B5952; margin-top: 4px; }
.paper-year { padding: 10px 22px; border-radius: 999px; background: #111216; color: #38BDF8; font-weight: 700; font-size: 20px; }
.step3-stage { position: absolute; left: 100px; right: 100px; top: 165px; display: flex; flex-direction: column; align-items: center; }
.step3-head { font-size: 22px; letter-spacing: 0.16em; text-transform: uppercase; color: #38BDF8; font-weight: 600; margin-bottom: 34px; }
.step3-row { display: flex; gap: 34px; width: 100%; justify-content: center; }
.s3card { width: 490px; padding: 42px 36px; border-radius: 24px; background: rgba(24,26,33,0.94); border: 1.5px solid #2F3646; border-top: 3px solid #38BDF8; box-shadow: 0 32px 76px rgba(0,0,0,0.62); display: flex; flex-direction: column; gap: 18px; }
.s3num { font-size: 22px; color: #38BDF8; font-weight: 700; letter-spacing: 0.08em; }
.s3title { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 38px; color: #F4F4F2; line-height: 1.08; }
.s3sub { font-size: 22px; color: #94A3B8; line-height: 1.35; }
.em-stage { position: absolute; left: 90px; right: 90px; top: 118px; display: flex; flex-direction: column; align-items: center; }
.em-step { font-size: 20px; letter-spacing: 0.16em; text-transform: uppercase; color: #38BDF8; font-weight: 700; margin-bottom: 26px; }
.em-row { display: flex; gap: 40px; width: 100%; justify-content: center; align-items: stretch; }
.em-card { width: 760px; padding: 40px 44px; border-radius: 24px; box-sizing: border-box; background: rgba(24,26,33,0.95); border: 2px solid #2F3646; box-shadow: 0 32px 80px rgba(0,0,0,0.65); display: flex; flex-direction: column; justify-content: space-between; min-height: 360px; }
.em-card.bad { border-color: rgba(239,68,68,0.55); }
.em-card.good { border-color: #38BDF8; box-shadow: 0 32px 80px rgba(0,0,0,0.65), 0 0 54px rgba(56,189,248,0.22); }
.em-hd { display: flex; align-items: center; justify-content: space-between; font-size: 17px; color: #94A3B8; padding-bottom: 18px; border-bottom: 1px solid #262C3B; }
.em-badge { padding: 7px 16px; border-radius: 999px; font-size: 14px; font-weight: 800; letter-spacing: 0.06em; text-transform: uppercase; }
.em-badge.red { background: rgba(239,68,68,0.16); color: #FCA5A5; border: 1px solid rgba(239,68,68,0.45); }
.em-badge.cyan { background: rgba(56,189,248,0.18); color: #38BDF8; border: 1px solid rgba(56,189,248,0.55); }
.em-quote { font-family: "Playfair Display", Georgia, serif; font-size: 34px; line-height: 1.32; color: #F4F4F2; margin: 28px 0; }
.em-foot { font-size: 19px; font-weight: 600; color: #94A3B8; }
.ph-stage { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 100px; padding-bottom: 340px; }
.ph-copy { width: 540px; }
.ph-step { font-size: 20px; letter-spacing: 0.16em; text-transform: uppercase; color: #38BDF8; font-weight: 700; margin-bottom: 14px; }
.ph-h { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 60px; line-height: 1.02; color: #F4F4F2; text-transform: uppercase; }
.ph-toggle { margin-top: 30px; display: inline-flex; align-items: center; gap: 18px; padding: 16px 26px; border-radius: 18px; background: #181A21; border: 1.5px solid #2F3646; }
.tg-pill { width: 70px; height: 38px; border-radius: 999px; background: #334155; position: relative; padding: 4px; box-sizing: border-box; }
.tg-knob { width: 30px; height: 30px; border-radius: 50%; background: #F4F4F2; display: block; }
.iphone { width: 308px; height: 548px; border-radius: 44px; padding: 12px; box-sizing: border-box; background: linear-gradient(180deg, #2B3140 0%, #141720 100%); box-shadow: 0 44px 100px rgba(0,0,0,0.82), 0 0 60px rgba(56,189,248,0.16); }
.iphone-scr { position: relative; width: 100%; height: 100%; border-radius: 34px; overflow: hidden; background: radial-gradient(circle at 50% 25%, rgba(56,189,248,0.22), #0A0C12 68%); display: flex; flex-direction: column; align-items: center; padding: 20px 16px; box-sizing: border-box; }
.notch { width: 84px; height: 20px; border-radius: 12px; background: #000; margin-bottom: 20px; }
.ph-date { font-size: 15px; color: #94A3B8; font-weight: 500; }
.ph-clock { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 62px; line-height: 1; color: #F4F4F2; margin-top: 6px; }
.ph-notif { margin-top: 30px; width: 100%; padding: 16px; border-radius: 18px; box-sizing: border-box; background: rgba(30,36,48,0.94); border: 1px solid rgba(255,255,255,0.14); }
.ph-n-hd { display: flex; justify-content: space-between; align-items: center; font-size: 13px; color: #94A3B8; margin-bottom: 8px; }
.ph-n-app { display: inline-flex; align-items: center; gap: 7px; font-weight: 700; color: #F4F4F2; }
.ph-n-dot { width: 8px; height: 8px; border-radius: 50%; background: #EF4444; box-shadow: 0 0 10px #EF4444; }
.ph-n-title { font-size: 16px; font-weight: 700; color: #F4F4F2; }
.ph-n-body { font-size: 15px; color: #CBD5E1; margin-top: 4px; line-height: 1.35; }
.ph-dnd { margin-top: auto; margin-bottom: 18px; padding: 10px 20px; border-radius: 999px; background: rgba(56,189,248,0.18); border: 1px solid rgba(56,189,248,0.55); color: #38BDF8; font-size: 15px; font-weight: 700; }
.s8-overlay { position: absolute; left: 100px; right: 100px; top: 190px; display: flex; flex-direction: column; align-items: center; }
.s8-pill { padding: 10px 24px; border-radius: 999px; background: rgba(17,18,22,0.72); border: 1px solid rgba(56,189,248,0.5); font-size: 18px; letter-spacing: 0.14em; color: #38BDF8; font-weight: 600; text-transform: uppercase; }
.s8-bar-card { margin-top: 38px; width: 1040px; padding: 38px 46px; border-radius: 22px; background: rgba(24,26,33,0.92); border: 1.5px solid #2F3646; }
.s8-lbls { display: flex; justify-content: space-between; font-size: 24px; font-weight: 700; margin-bottom: 18px; }
.s8-track { position: relative; width: 100%; height: 44px; border-radius: 22px; background: #222733; overflow: hidden; }
.s8-now { height: 100%; width: 100%; background: linear-gradient(90deg, #0EA5E9, #38BDF8); transform-origin: 0% 50%; }
.s8-stuck { position: absolute; right: 0; top: 0; bottom: 0; background: repeating-linear-gradient(45deg, rgba(239,68,68,0.45), rgba(239,68,68,0.45) 12px, rgba(239,68,68,0.22) 12px, rgba(239,68,68,0.22) 24px); border-left: 3px solid #EF4444; }
.outro-stage { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }
.outro-ring { position: absolute; width: 420px; height: 420px; border-radius: 50%; border: 2px solid rgba(56,189,248,0.55); opacity: 0; pointer-events: none; }
.outro-card { position: relative; width: 920px; padding: 56px 64px; border-radius: 34px; box-sizing: border-box; background: linear-gradient(160deg, rgba(28,33,46,0.92) 0%, rgba(16,18,24,0.96) 100%); border: 1.5px solid rgba(56,189,248,0.38); box-shadow: 0 50px 140px rgba(0,0,0,0.82), 0 0 90px rgba(56,189,248,0.16); display: flex; flex-direction: column; align-items: center; text-align: center; gap: 26px; }
.outro-emblem { width: 96px; height: 96px; border-radius: 26px; background: linear-gradient(135deg, #0EA5E9 0%, #38BDF8 100%); display: flex; align-items: center; justify-content: center; box-shadow: 0 18px 44px rgba(56,189,248,0.45); }
.outro-title { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 50px; letter-spacing: -0.025em; color: #F4F4F2; line-height: 1.05; }
.outro-sub { font-size: 23px; color: #94A3B8; font-weight: 500; }
.outro-actions { margin-top: 10px; display: flex; align-items: center; gap: 22px; }
.sub-btn { position: relative; width: 320px; height: 82px; border-radius: 999px; overflow: hidden; background: linear-gradient(90deg, #0EA5E9 0%, #38BDF8 100%); color: #0B111A; font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 26px; letter-spacing: 0.04em; display: flex; align-items: center; justify-content: center; box-shadow: 0 16px 44px rgba(56,189,248,0.45); }
.sub-btn-done { position: absolute; inset: 0; border-radius: 999px; background: #F4F4F2; color: #111216; display: flex; align-items: center; justify-content: center; gap: 12px; opacity: 0; }
.icon-pill { height: 82px; padding: 0 30px; border-radius: 999px; background: rgba(255,255,255,0.06); border: 1.5px solid rgba(255,255,255,0.16); color: #F4F4F2; font-size: 22px; font-weight: 700; display: flex; align-items: center; gap: 12px; }
.bell-circle { width: 82px; height: 82px; border-radius: 50%; background: rgba(255,255,255,0.06); border: 1.5px solid rgba(255,255,255,0.16); display: flex; align-items: center; justify-content: center; }
'''
    (comps / "scenes.html").write_text(f'''<template id="scenes-template">
<div id="root" data-composition-id="scenes" data-width="1920" data-height="1080" data-start="0" data-duration="{end_sec:.3f}">
<style>{css}</style>
{chr(10).join(sc_blocks)}
<script>(function(){{const tl=gsap.timeline({{paused:true}});{chr(10).join(sc_js)}window.__timelines=window.__timelines||{{}};window.__timelines["scenes"]=tl;}})();</script>
</div>
</template>''', encoding="utf8")

    for fn in ("hyperframes.json", "package.json"):
        src = ROOT / "tools" / "edit_kit" / "project_template" / fn
        if src.exists():
            shutil.copy2(src, proj / fn)

    (proj / "index.html").write_text(f'''<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=1920, height=1080" />
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
    <style>
      @font-face {{ font-family: "Montserrat"; src: url("assets/fonts/Montserrat_900.ttf") format("truetype"); font-weight: 900; font-style: normal; font-display: block; }}
      @font-face {{ font-family: "Inter"; src: url("assets/fonts/Inter_500.ttf") format("truetype"); font-weight: 500; font-style: normal; font-display: block; }}
      @font-face {{ font-family: "Inter"; src: url("assets/fonts/Inter_600.ttf") format("truetype"); font-weight: 600; font-style: normal; font-display: block; }}
      @font-face {{ font-family: "Inter"; src: url("assets/fonts/Inter_700.ttf") format("truetype"); font-weight: 700; font-style: normal; font-display: block; }}
      @font-face {{ font-family: "JetBrains Mono"; src: url("assets/fonts/JetBrains_Mono_500.ttf") format("truetype"); font-weight: 500; font-style: normal; font-display: block; }}
      @font-face {{ font-family: "Playfair Display"; src: url("assets/fonts/Playfair_Display_i600.ttf") format("truetype"); font-weight: 600; font-style: italic; font-display: block; }}
      @font-face {{ font-family: "Playfair Display"; src: url("assets/fonts/Playfair_Display_700.ttf") format("truetype"); font-weight: 700; font-style: normal; font-display: block; }}
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ margin: 0; width: 1920px; height: 1080px; overflow: hidden; background: #111216; }}
    </style>
  </head>
  <body>
    <div id="main" data-composition-id="main" data-start="0" data-duration="{end_sec:.3f}" data-width="1920" data-height="1080">
      <div id="scenes-host" class="clip" data-composition-src="compositions/scenes.html" data-composition-id="scenes" data-start="0" data-duration="{end_sec:.3f}" data-track-index="1" data-track-kind="graphics" style="z-index:1"></div>
      <div id="captions-host" class="clip" data-composition-src="compositions/captions.html" data-composition-id="captions" data-start="0" data-duration="{end_sec:.3f}" data-track-index="2" data-track-kind="captions" style="z-index:10"></div>
      <audio id="vo" class="clip" src="assets/voice_tight.wav" data-start="0" data-duration="{voice_end:.2f}" data-track-index="20" data-volume="0.88"></audio>
      <audio id="bgm" class="clip" src="assets/ambient.wav" data-start="0" data-duration="{end_sec:.3f}" data-track-index="22" data-volume="0.04" data-fade-in="1.2" data-fade-out="2.6"></audio>
    </div>
    <script>window.__timelines=window.__timelines||{{}};window.__timelines["main"]=gsap.timeline({{paused:true}});</script>
  </body>
</html>''', encoding="utf8")


def main() -> None:
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", default="")
    ap.add_argument("--script", default="")
    ap.add_argument("--script-file", default="")
    ap.add_argument("--channel", default="PRACTICAL PSYCHOLOGY")
    ap.add_argument("--target-minutes", type=int, default=8)
    ap.add_argument("--outdir", default="")
    ap.add_argument("--parts", type=int, default=6)
    ap.add_argument("--prepare-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    raw_script = args.script.strip()
    if args.script_file and pathlib.Path(args.script_file).exists():
        raw_script = pathlib.Path(args.script_file).read_text(encoding="utf8").strip()

    title = args.title.strip()
    if not raw_script and not title:
        sys.exit("Error: provide either --script (your own script) or --title.")
    if not title:
        # Derive a clean short title from the first sentence of the script
        first_sent = re.split(r"[.?!\n]", raw_script)[0].strip()
        title = " ".join(first_sent.split()[:8]) or "Psychology Video"

    slug = slugify(title)
    out = pathlib.Path(args.outdir or (ROOT / "videos" / slug)).resolve()
    audio_dir = out / "audio"
    proj_dir = out / "project"
    img_dir = proj_dir / "assets" / "img"
    fdir = proj_dir / "assets" / "fonts"
    renders_dir = out / "renders"
    for d in (audio_dir, img_dir, fdir, renders_dir):
        d.mkdir(parents=True, exist_ok=True)

    # 1. Script check / generate
    if raw_script:
        print("=== Using user's own script (cleaning notes/timestamps for voiceover) ===")
        script_text = clean_script_for_tts(raw_script)
    else:
        print(f"=== Generating ~{args.target_minutes}-min script via Cloudflare Llama 3.3 70B ===")
        script_text = generate_script_from_title(title, args.target_minutes)

    wc = len(script_text.split())
    est_min = round(wc / 180.0, 1)
    print(f"Script ready: {wc} words (~{est_min} min at 180 WPM)")
    (out / "script.txt").write_text(script_text, encoding="utf8")

    if args.dry_run:
        fake_words = [{"w": w, "s": round(i * 0.33, 2), "e": round((i + 1) * 0.33, 2)} for i, w in enumerate(script_text.split())]
        plan = generate_scene_plan(title, script_text, fake_words, max(30.0, wc * 0.33), args.channel)
        (out / "scenes.json").write_text(json.dumps(plan, indent=2), encoding="utf8")
        print(f"DRY RUN OK: {len(plan.get('scenes', []))} scenes saved to {out / 'scenes.json'}")
        return

    # 2. Voiceover (locked: Kokoro-82M am_michael, speed 1.0)
    print("=== Step 2: Generating voiceover (Kokoro-82M am_michael) ===")
    hf_bin = shutil.which("hyperframes") or "hyperframes"
    raw_wav = audio_dir / "voice_raw.wav"
    mp3 = audio_dir / "voice.mp3"
    subprocess.run([hf_bin, "tts", "--text-file", str(out / "script.txt"), "--voice", "am_michael", "--speed", "1.0", "-o", str(raw_wav)], check=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw_wav), "-b:a", "192k", str(mp3)], check=True)

    # 3. Transcribe + Tighten pauses (-14 LUFS)
    print("=== Step 3: Transcribing (faster-whisper small.en) & tightening audio ===")
    subprocess.run([sys.executable, str(ROOT / "tools" / "transcribe.py"), "voice.mp3", str(out / "script.txt")], cwd=str(audio_dir), check=True)
    subprocess.run([sys.executable, str(ROOT / "tools" / "tighten.py")], cwd=str(audio_dir), check=True)

    words_data = json.loads((audio_dir / "words_tight.json").read_text(encoding="utf8"))
    words = [w for seg in words_data for w in seg["words"]]
    voice_end = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio_dir / "voice_tight.wav")],
        capture_output=True, text=True, check=True
    ).stdout.strip())
    end_sec = round(voice_end + 1.6, 2)
    print(f"Audio finalized: {voice_end:.2f}s voice ({len(words)} words) -> {end_sec:.2f}s video")

    # 4. Scene plan from Llama 3.3 70B
    print("=== Step 4: Planning visual scenes ===")
    plan = generate_scene_plan(title, script_text, words, end_sec, args.channel)
    (out / "scenes.json").write_text(json.dumps(plan, indent=2), encoding="utf8")
    scenes = resolve_scene_times(plan["scenes"], words, end_sec)

    # Save Shorts guide
    shorts_md = [f"# Shorts Guide — {title}", ""]
    for i, sh in enumerate(plan.get("shorts", [])[:3], 1):
        shorts_md += [f"## Short {i}", f"- **Hook:** {sh.get('hook', '')}", f"- **Start:** {sh.get('start_quote', '')}", f"- **End:** {sh.get('end_quote', '')}", ""]
    (out / "shorts.md").write_text("\n".join(shorts_md), encoding="utf8")

    # 5. Assets: Fonts + Ambient + Cloudflare FLUX / Pixabay fallback + Thumbnail
    print("=== Step 5: Fetching fonts, ambient bed, and visuals ===")
    download_fonts(fdir)
    shutil.copy2(audio_dir / "voice_tight.wav", proj_dir / "assets" / "voice_tight.wav")
    make_ambient(proj_dir / "assets" / "ambient.wav", end_sec)

    used_px: set[int] = set()
    first_img_path = None
    for idx, s in enumerate(scenes):
        if s.get("type") == "image":
            dst = img_dir / f"scene_{idx:02d}.jpg"
            ok = fetch_cf_image(s.get("image_prompt", title), dst)
            if not ok:
                ok = fetch_pixabay_image(s.get("stock_query", "dark moody desk night"), dst, used_px)
            if ok:
                s["_img"] = dst.name
                if first_img_path is None:
                    first_img_path = dst

    thumb_bg = img_dir / "thumb_bg.jpg"
    th_spec = plan.get("thumbnail", {})
    if not fetch_cf_image(th_spec.get("image_prompt", title), thumb_bg, size=(1280, 720)):
        thumb_bg = first_img_path
    make_thumbnail(th_spec, thumb_bg, fdir, renders_dir / "thumbnail.png")

    # 6. Build HyperFrames composition
    print("=== Step 6: Building HyperFrames composition ===")
    build_hyperframes_project(proj_dir, scenes, words, round(voice_end, 2), end_sec, args.channel)
    mp4_path = renders_dir / f"{slug}.mp4"

    # Compute frame-aligned parallel render slices (default 6 parts for fast CI matrix!)
    n_parts = 1 if end_sec < 24 else max(1, min(6, int(args.parts)))
    total_frames = int(round(end_sec * 30))
    parts = []
    for pi in range(n_parts):
        f0 = int(round(pi * total_frames / n_parts))
        f1 = int(round((pi + 1) * total_frames / n_parts))
        parts.append({
            "index": pi,
            "start": round(f0 / 30.0, 3),
            "end": round(end_sec if pi == n_parts - 1 else (f1 / 30.0), 3),
        })

    meta = {
        "title": title, "slug": slug, "words": wc, "duration_sec": end_sec,
        "scenes": len(scenes), "mp4": str(mp4_path), "mp4_name": mp4_path.name,
        "thumbnail": str(renders_dir / "thumbnail.png"),
        "parts": parts, "voice_end": round(voice_end, 2),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf8")

    if args.prepare_only:
        print(f"PREPARE ONLY DONE: {len(scenes)} scenes, {end_sec:.2f}s, {n_parts} parallel parts -> {out / 'meta.json'}")
        return

    print("=== Step 6b: Rendering MP4 locally ===")
    subprocess.run([hf_bin, "render", str(proj_dir), "-o", str(mp4_path)], check=True)

    # 7. Final check
    print("=== Step 7: Running final_check.py ===")
    chk = subprocess.run([sys.executable, str(ROOT / "tools" / "edit_kit" / "final_check.py"), str(out), str(mp4_path)], capture_output=True, text=True)
    print(chk.stdout)
    meta["final_check"] = chk.stdout.strip()
    (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf8")
    print(f"DONE: {mp4_path}")


if __name__ == "__main__":
    main()
