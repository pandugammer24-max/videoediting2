"""Cloud-ready bespoke HyperFrames builder for:
'Why One Bad Comment Ruins Your Day' (Dr tahira Rubab · Everyday Psychology).

Runs 100% on GitHub Actions Ubuntu runners (ZERO load on creator's PC):
  1. Synthesizes voiceover via locked Kokoro-82M `am_michael` (hyperframes tts)
  2. Transcribes word-level timings with faster-whisper (small.en)
  3. Tightens pauses & normalizes voice (-14 LUFS) via tools/tighten.py
  4. Generates 20 fresh HD 16:9 photos + 1 thumbnail BG via FREE Cloudflare Workers AI FLUX
     (with strict Pixabay fallback if any call transiently fails)
  5. Renders high-contrast 1280x720 thumbnail.png ("STILL STUCK", amber/cyan split style)
  6. Builds 100% bespoke HyperFrames project (11 custom interactive UI/motion scenes + 20 FLUX shots,
     zero recycled layouts, PIL-verified lower bold captions <=5w <=32c <=1600px,
     premiere WHITE YouTube Subscribe post-hook card & outro, white Baumeister 2001 research paper)
  7. Mixes broadcast audio: voice + fresh "Blue Paint" music (-19 dB ducked) + SFX (>=0.35s gap)
  8. Exports meta.json (6 parallel render slices), shorts.md, and YOUTUBE_UPLOAD.txt
"""
from __future__ import annotations

import base64
import html as H
import io
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

V = pathlib.Path(__file__).resolve().parent
ROOT = V.parent.parent
ASSETS = V / "assets"
SCRIPT_P = V / "script.txt"
PROMPTS_P = V / "prompts.json"
AD = V / "audio"
AB = V / "audio_build"
PROJ = V / "project"
COMP = PROJ / "compositions"
RENDERS = V / "renders"

SR = 48000
MAX_HOLD = 4.45


def esc(s: str) -> str:
    return H.escape(str(s), quote=True)


_NUM_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirty": "30",
}


def norm_tok(s: str) -> str:
    t = re.sub(r"[^a-z0-9]+", "", s.lower())
    return _NUM_WORDS.get(t, t)


def probe_dur(p: pathlib.Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
        text=True,
    ).strip()
    return float(out or 0.0)


def run_cmd(cmd: list[str], cwd: pathlib.Path | None = None) -> None:
    print("  $", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=True)


# ---------------------------------------------------------------------------
# 1. VOICEOVER (Kokoro-82M am_michael — locked in brand/design.md)
# ---------------------------------------------------------------------------
def prepare_tts_text(text: str) -> str:
    """Convert numeric years into natural spoken English strictly for Kokoro TTS
    (e.g., '2001' -> 'two thousand one', never '2000 and 01')."""
    ones = {
        "0": "", "1": "one", "2": "two", "3": "three", "4": "four",
        "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
    }
    teens = {
        "10": "ten", "11": "eleven", "12": "twelve", "13": "thirteen", "14": "fourteen",
        "15": "fifteen", "16": "sixteen", "17": "seventeen", "18": "eighteen", "19": "nineteen",
    }
    tens = {
        "2": "twenty", "3": "thirty", "4": "forty", "5": "fifty",
        "6": "sixty", "7": "seventy", "8": "eighty", "9": "ninety",
    }

    def _yr(m: re.Match[str]) -> str:
        y = m.group(0)
        hi, lo = y[:2], y[2:]
        if hi == "20":
            if lo == "00":
                return "two thousand"
            if lo.startswith("0"):
                return f"two thousand {ones[lo[1]]}"
            if lo in teens:
                return f"twenty {teens[lo]}"
            t = tens.get(lo[0], "")
            o = ones.get(lo[1], "")
            return f"twenty {t}" + (f" {o}" if o else "")
        if hi == "19":
            if lo == "00":
                return "nineteen hundred"
            if lo.startswith("0"):
                return f"nineteen oh {ones[lo[1]]}"
            if lo in teens:
                return f"nineteen {teens[lo]}"
            t = tens.get(lo[0], "")
            o = ones.get(lo[1], "")
            return f"nineteen {t}" + (f" {o}" if o else "")
        return y

    return re.sub(r"\b(?:19|20)\d{2}\b", _yr, text)


def chunk_script(text: str, max_words: int = 105) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n+", text.strip()) if p.strip()]
    chunks: list[str] = []
    cur: list[str] = []
    cur_wc = 0
    for p in paras:
        pw = len(p.split())
        if cur and cur_wc + pw > max_words:
            chunks.append("\n\n".join(cur))
            cur, cur_wc = [p], pw
        else:
            cur.append(p)
            cur_wc += pw
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks


def build_voice(script_text: str) -> float:
    AD.mkdir(parents=True, exist_ok=True)
    cdir = AD / "chunks"
    cdir.mkdir(parents=True, exist_ok=True)
    hf_bin = find_hf_bin()

    script_chunks = chunk_script(script_text, max_words=102)
    chunks = [prepare_tts_text(sc) for sc in script_chunks]
    print(f"=== Step 1: Kokoro am_michael TTS ({len(script_text.split())} words -> {len(chunks)} chunks) ===", flush=True)
    norm_wavs: list[pathlib.Path] = []
    for i, ch in enumerate(chunks):
        tp = cdir / f"c_{i:02d}.txt"
        rp = cdir / f"c_{i:02d}.wav"
        np_w = cdir / f"n_{i:02d}.wav"
        tp.write_text(ch, encoding="utf-8")
        c_wc = len(ch.split())
        min_exp = max(1.0, (c_wc / 290.0) * 60.0)
        dur = 0.0
        for attempt in range(3):
            run_cmd([hf_bin, "tts", "--text-file", str(tp), "--voice", "am_michael", "--speed", "1.0", "-o", str(rp)])
            dur = probe_dur(rp)
            if dur >= min_exp:
                break
            print(f"  ! Chunk {i+1} short ({dur:.1f}s < {min_exp:.1f}s), retry {attempt+1}", flush=True)
            time.sleep(2)
        if dur < min_exp:
            raise RuntimeError(f"TTS chunk {i+1} truncated: {dur:.1f}s for {c_wc} words")
        run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(rp), "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(np_w)])
        # Append short 0.28s breathing gap between chunks so joins never clip
        gap_w = cdir / f"g_{i:02d}.wav"
        if i < len(chunks) - 1:
            run_cmd(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", "0.28", "-c:a", "pcm_s16le", str(gap_w)])
            norm_wavs.extend([np_w, gap_w])
        else:
            norm_wavs.append(np_w)
        print(f"  [{i+1:02d}/{len(chunks):02d}] {c_wc:3d}w -> {dur:5.1f}s", flush=True)

    concat_txt = cdir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in norm_wavs) + "\n", encoding="utf-8")
    raw_wav = AD / "voice_raw.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(raw_wav)])
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(raw_wav), "-c:a", "libmp3lame", "-b:a", "192k", str(AD / "voice.mp3")])

    # Transcribe per-chunk (ZERO skipped spans, exact 0.00s alignment!) & tighten
    print("=== Step 2: Bulletproof Whisper align + silence tighten ===", flush=True)
    import difflib
    from faster_whisper import WhisperModel
    wm = WhisperModel("small.en", device="cpu", compute_type="int8")

    def _align_to_script(raw_words: list[dict], expected_text: str, t_start: float, t_end: float) -> list[dict]:
        """Force-align real script tokens onto Whisper timestamps so 0 words can ever be skipped or hallucinated."""
        exp_tokens = [tok for tok in expected_text.split() if tok.strip()]
        n_exp = len(exp_tokens)
        dur = max(0.2, t_end - t_start)
        if not raw_words:
            # Uniform proportional fallback by character length inside exact chunk WAV bounds
            weights = [max(2, len(norm_tok(x))) for x in exp_tokens]
            tot_w = sum(weights)
            acc = t_start
            res = []
            for tok, wt in zip(exp_tokens, weights):
                wd = dur * (wt / tot_w)
                res.append({"w": tok, "s": round(acc, 3), "e": round(acc + wd, 3)})
                acc += wd
            return res
        exp_n = [norm_tok(x) for x in exp_tokens]
        raw_n = [norm_tok(x["w"]) for x in raw_words]
        sm = difflib.SequenceMatcher(None, exp_n, raw_n, autojunk=False)
        mapped: list[tuple[float, float] | None] = [None] * n_exp
        for a, b, size in sm.get_matching_blocks():
            for k in range(size):
                mapped[a + k] = (float(raw_words[b + k]["s"]), float(raw_words[b + k]["e"]))
        # Interpolate any unmatched tokens smoothly between neighboring matched anchors!
        i = 0
        while i < n_exp:
            if mapped[i] is not None:
                i += 1
                continue
            j = i
            while j < n_exp and mapped[j] is None:
                j += 1
            left_t = mapped[i - 1][1] if i > 0 and mapped[i - 1] is not None else t_start
            right_t = mapped[j][0] if j < n_exp and mapped[j] is not None else t_end
            if right_t <= left_t:
                right_t = min(t_end, left_t + 0.08 * (j - i))
            span = max(0.05, right_t - left_t)
            weights = [max(2, len(norm_tok(exp_tokens[m]))) for m in range(i, j)]
            tw = sum(weights)
            cur_t = left_t
            for m, wt in zip(range(i, j), weights):
                wd = span * (wt / tw)
                mapped[m] = (cur_t, cur_t + wd)
                cur_t += wd
            i = j
        out = []
        for tok, (s0, e0) in zip(exp_tokens, mapped):  # type: ignore[misc]
            s_cl = max(t_start, min(t_end - 0.02, float(s0)))
            e_cl = max(s_cl + 0.04, min(t_end, float(e0)))
            out.append({"w": tok, "s": round(s_cl, 3), "e": round(e_cl, 3)})
        return out

    tight_segs: list[dict] = []
    norm_final: list[pathlib.Path] = []
    cursor = 0.0
    for i, (ch_txt, disp_txt) in enumerate(zip(chunks, script_chunks)):
        np_w = cdir / f"n_{i:02d}.wav"
        tr_w = cdir / f"t_{i:02d}.wav"
        run_cmd([
            "ffmpeg", "-y", "-v", "error", "-i", str(np_w),
            "-af", "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.08,areverse",
            "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(tr_w),
        ])
        cdur = probe_dur(tr_w)
        if cdur < 0.5:
            shutil.copy2(np_w, tr_w)
            cdur = probe_dur(tr_w)
        pcm = np.frombuffer(
            subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(tr_w), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]),
            np.float32,
        )
        # NO initial_prompt (stops Whisper skipping opening lines or hallucinating!)
        raw_words: list[dict] = []
        exp_wc = len(disp_txt.split())
        for attempt_cfg in (
            {"beam_size": 5, "temperature": 0.0},
            {"beam_size": 1, "temperature": 0.0},
        ):
            segs_iter, _ = wm.transcribe(
                pcm,
                word_timestamps=True,
                vad_filter=False,
                condition_on_previous_text=True,
                **attempt_cfg,
            )
            cand: list[dict] = []
            for sg in segs_iter:
                for w in (sg.words or []):
                    wt = w.word.strip()
                    if wt:
                        cand.append({"w": wt, "s": cursor + float(w.start), "e": cursor + float(w.end)})
            if len(cand) > len(raw_words):
                raw_words = cand
            if len(raw_words) >= int(exp_wc * 0.78):
                break
        ch_words = _align_to_script(raw_words, disp_txt, cursor, cursor + cdur)
        tight_segs.append({
            "start": round(cursor, 3),
            "end": round(cursor + cdur, 3),
            "text": " ".join(x["w"] for x in ch_words),
            "words": ch_words,
        })
        norm_final.append(tr_w)
        pct = 100.0 * len(raw_words) / max(1, exp_wc)
        print(f"  [Align {i+1:02d}/{len(chunks):02d}] raw={len(raw_words):3d}/{exp_wc:3d} ({pct:4.0f}%) | {cursor:6.2f}s -> {cursor+cdur:6.2f}s | first={ch_words[0]['w']!r}@{ch_words[0]['s']-cursor:.2f}s", flush=True)
        cursor += cdur
        if i < len(chunks) - 1:
            gap_dur = 0.28
            gw = cdir / f"fg_{i:02d}.wav"
            run_cmd(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", str(gap_dur), "-c:a", "pcm_s16le", str(gw)])
            norm_final.append(gw)
            cursor += gap_dur

    c2 = cdir / "concat_tight.txt"
    c2.write_text("\n".join(f"file '{p.resolve()}'" for p in norm_final) + "\n", encoding="utf-8")
    tight_wav = AD / "voice_tight.wav"
    tmp_join = AD / "voice_join.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(c2), "-c:a", "pcm_s16le", str(tmp_join)])
    run_cmd([
        "ffmpeg", "-y", "-v", "error", "-i", str(tmp_join),
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=8",
        "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(tight_wav),
    ])
    tmp_join.unlink(missing_ok=True)
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(tight_wav), "-c:a", "libmp3lame", "-b:a", "192k", str(AD / "voice.mp3")])
    (AD / "words_tight.json").write_text(json.dumps(tight_segs, indent=1), encoding="utf-8")
    (AD / "words.json").write_text(json.dumps(tight_segs, indent=1), encoding="utf-8")

    flat = [w for sg in tight_segs for w in sg["words"]]
    if flat[0]["s"] > 1.5:
        raise RuntimeError(f"Opening words skipped! First word starts at {flat[0]['s']:.2f}s")
    max_gap = max((flat[j]["s"] - flat[j-1]["e"] for j in range(1, len(flat))), default=0.0)
    print(f"  Aligned OK: {len(flat)} words | first={flat[0]['w']!r}@{flat[0]['s']:.2f}s | last={flat[-1]['w']!r}@{flat[-1]['e']:.2f}s | max_gap={max_gap:.2f}s", flush=True)

    dur = probe_dur(tight_wav)
    wc = len(script_text.split())
    wpm = wc / max(0.1, dur / 60.0)
    print(f"  Tightened: {dur:.2f}s ({dur/60:.2f} min) | {wpm:.1f} WPM", flush=True)
    return dur


# ---------------------------------------------------------------------------
# 2. FREE HD IMAGES (Cloudflare FLUX + strict Pixabay fallback) + THUMBNAIL
# ---------------------------------------------------------------------------
def crop_grade(raw_bytes: bytes, dst: pathlib.Path, size: tuple[int, int] = (1920, 1080), contrast: float = 1.06, color: float = 0.92) -> None:
    im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    tw, th = size
    sw, sh = im.size
    target_r = tw / th
    cur_r = sw / sh
    if cur_r > target_r:
        nw = int(sh * target_r)
        left = (sw - nw) // 2
        im = im.crop((left, 0, left + nw, sh))
    else:
        nh = int(sw / target_r)
        top = (sh - nh) // 2
        im = im.crop((0, top, sw, top + nh))
    im = im.resize((tw, th), Image.Resampling.LANCZOS)
    im = ImageEnhance.Contrast(im).enhance(contrast)
    im = ImageEnhance.Color(im).enhance(color)
    im.save(dst, "JPEG", quality=92, optimize=True)


def cf_flux(prompt: str, dst: pathlib.Path, size: tuple[int, int] = (1920, 1080)) -> bool:
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not acc or not tok:
        return False
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    full_prompt = (
        f"{prompt}. Cinematic editorial dark-studio photography, clear visible focal subject with soft directional key light "
        "and subtle electric cyan (#38BDF8) rim highlight, deep slate-obsidian (#111216) shadows (not pitch black), "
        "35mm shallow depth of field, clean open lower third for subtitles. Strictly no text, no letters, no words, "
        "no numbers, no readable screens, no logos, no watermarks, no close-up faces, no smiling people."
    )
    body = json.dumps({"prompt": full_prompt, "steps": 4}).encode("utf-8")
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=body, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=75) as r:
                res = json.loads(r.read().decode("utf-8"))
            b64 = res.get("result", {}).get("image")
            if b64:
                crop_grade(base64.b64decode(b64), dst, size=size)
                return True
        except Exception as exc:
            print(f"    ! FLUX attempt {attempt+1} failed: {exc}", flush=True)
            time.sleep(2.0 * (attempt + 1))
    return False


BAD_TAGS = (
    "cartoon", "illustration", "vector", "drawing", "clipart", "smile", "smiling",
    "happy", "laugh", "logo", "watermark", "meme", "anime", "selfie", "party",
    "wedding", "food", "fruit", "dog", "cat", "flower", "rainbow", "comic",
)


def pixabay_fetch(query: str, dst: pathlib.Path, used_ids: set[str], size: tuple[int, int] = (1920, 1080)) -> bool:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return False
    params = urllib.parse.urlencode({
        "key": key, "q": query, "image_type": "photo", "orientation": "horizontal",
        "safesearch": "true", "per_page": 20, "min_width": 1280,
    })
    try:
        with urllib.request.urlopen(f"https://pixabay.com/api/?{params}", timeout=30) as r:
            hits = json.loads(r.read().decode("utf-8")).get("hits", [])
        for h in hits:
            hid = str(h.get("id", ""))
            if hid in used_ids:
                continue
            tags = str(h.get("tags", "")).lower()
            if any(b in tags for b in BAD_TAGS):
                continue
            img_url = h.get("largeImageURL") or h.get("webformatURL")
            if not img_url:
                continue
            req = urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as ir:
                raw = ir.read()
            crop_grade(raw, dst, size=size, contrast=1.08, color=0.80)
            used_ids.add(hid)
            return True
    except Exception as exc:
        print(f"    ! Pixabay fallback failed ({query}): {exc}", flush=True)
    return False


def make_fallback_gradient(dst: pathlib.Path, idx: int, size: tuple[int, int] = (1920, 1080)) -> None:
    w, h = size
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    cx, cy = 0.25 + (idx % 5) * 0.13, 0.35 + (idx % 3) * 0.12
    glow = np.exp(-((x - cx) ** 2 + (y - cy) ** 2) * 5.2)
    r = np.clip(16 + glow * 26, 0, 255)
    g = np.clip(18 + glow * 52, 0, 255)
    b = np.clip(24 + glow * 78, 0, 255)
    arr = np.stack([r, g, b], axis=-1).astype(np.uint8)
    Image.fromarray(arr).save(dst, "JPEG", quality=92)


def load_env() -> None:
    env_p = ROOT / ".env"
    if not env_p.exists():
        return
    for ln in env_p.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def find_hf_bin() -> str:
    for cand in (
        shutil.which("hyperframes"),
        shutil.which("hyperframes.cmd"),
        str(pathlib.Path(os.environ.get("APPDATA", "")) / "npm" / "hyperframes.cmd"),
    ):
        if cand and pathlib.Path(cand).exists():
            return cand
    return "hyperframes"


def generate_images(manifest: dict) -> dict[str, pathlib.Path]:
    img_dir = PROJ / "assets" / "img"
    img_dir.mkdir(parents=True, exist_ok=True)
    RENDERS.mkdir(parents=True, exist_ok=True)
    print(f"=== Step 3: Checking/generating {len(manifest['images']) + 1} free HD visuals ===", flush=True)
    out: dict[str, pathlib.Path] = {}
    used_pb: set[str] = set()
    for idx, item in enumerate(manifest["images"]):
        iid = item["id"]
        dst = img_dir / f"{iid}.jpg"
        if dst.exists() and dst.stat().st_size > 15_000:
            out[iid] = dst
            print(f"  [{idx+1:02d}/{len(manifest['images']):02d}] {iid}.jpg <- REUSED (local)", flush=True)
            continue
        ok = cf_flux(item["prompt"], dst, size=(1920, 1080))
        src = "FLUX"
        if not ok:
            ok = pixabay_fetch(item["query"], dst, used_pb, size=(1920, 1080))
            src = "Pixabay"
        if not ok:
            make_fallback_gradient(dst, idx, size=(1920, 1080))
            src = "Gradient"
        out[iid] = dst
        print(f"  [{idx+1:02d}/{len(manifest['images']):02d}] {iid}.jpg <- {src}", flush=True)

    thumb_bg = img_dir / "thumb_bg.jpg"
    th_info = manifest["thumbnail"]
    if not (thumb_bg.exists() and thumb_bg.stat().st_size > 15_000):
        ok = cf_flux(th_info["prompt"], thumb_bg, size=(1280, 720))
        if not ok:
            ok = pixabay_fetch("smartphone desk dark night glow", thumb_bg, used_pb, size=(1280, 720))
        if not ok:
            make_fallback_gradient(thumb_bg, 2, size=(1280, 720))
    build_thumbnail(thumb_bg, th_info["text_line1"], th_info["text_line2"], RENDERS / "thumbnail.png")
    return out


def build_thumbnail(bg_path: pathlib.Path, line1: str, line2: str, dst: pathlib.Path) -> None:
    """Distinct high-contrast split-glow thumbnail: 2 bold words ('STILL STUCK'), zero overlap with title."""
    bg = Image.open(bg_path).convert("RGBA").resize((1280, 720), Image.Resampling.LANCZOS)
    # Subtle warm-amber left edge vs electric-cyan right edge tint for strong YouTube Dark Mode pop
    ov = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for x in range(1280):
        t = x / 1279.0
        # Dark readable band near top-left & crisp diagonal lighting split
        if t < 0.55:
            a = int(175 * (1.0 - t / 0.72))
            od.line([(x, 0), (x, 720)], fill=(12, 13, 18, max(55, a)))
        else:
            od.line([(x, 0), (x, 720)], fill=(8, 22, 34, int(35 + 40 * (t - 0.55))))
    # Thin glowing vertical amber-to-cyan top accent bar
    od.rectangle([0, 0, 640, 8], fill=(245, 158, 11, 240))
    od.rectangle([640, 0, 1280, 8], fill=(56, 189, 248, 240))
    comp = Image.alpha_composite(bg, ov)

    font_big = ImageFont.truetype(str(ASSETS / "fonts" / "Montserrat_900.ttf"), 148)
    font_tag = ImageFont.truetype(str(ASSETS / "fonts" / "JetBrains_Mono_500.ttf"), 28)

    # Glow layer for line 2 (electric cyan #38BDF8)
    glow = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.text((76, 302), line2, font=font_big, fill=(56, 189, 248, 210))
    glow = glow.filter(ImageFilter.GaussianBlur(24))
    comp = Image.alpha_composite(comp, glow)

    d = ImageDraw.Draw(comp)
    # Minimal badge pill ("9 GOOD · 1 BAD") — zero words repeated from title
    d.rounded_rectangle([78, 88, 368, 136], radius=24, fill=(239, 68, 68, 230))
    d.text((104, 98), "9 GOOD · 1 BAD", font=font_tag, fill=(255, 255, 255, 255))

    # Crisp dark shadows
    d.text((84, 162), line1, font=font_big, fill=(0, 0, 0, 220))
    d.text((84, 310), line2, font=font_big, fill=(0, 0, 0, 220))
    # Main crisp text
    d.text((76, 154), line1, font=font_big, fill=(244, 244, 242, 255))
    d.text((76, 302), line2, font=font_big, fill=(56, 189, 248, 255))

    comp.convert("RGB").save(dst, "PNG", optimize=True)
    print(f"  Thumbnail rendered: {dst.name} (1280x720)", flush=True)


# ---------------------------------------------------------------------------
# 3. WORD TIMING UTILITIES
# ---------------------------------------------------------------------------
def load_words() -> list[dict]:
    wf = AD / "words_tight.json"
    if not wf.exists():
        wf = AD / "words.json"
    segs = json.loads(wf.read_text(encoding="utf-8"))
    raw: list[dict] = []
    for s in segs:
        for w in s.get("words", []):
            tok = str(w.get("w", "")).strip()
            if tok:
                raw.append({"w": tok, "s": float(w["s"]), "e": float(w["e"])})
    # Normalize spoken year forms back to crisp numerals ('2001') for captions/UI
    words: list[dict] = []
    i = 0
    while i < len(raw):
        lows = [norm_tok(x["w"]) for x in raw[i:i + 4]]
        if lows[:3] == ["two", "thousand", "one"]:
            punct = "," if raw[i + 2]["w"].endswith(",") else ("." if raw[i + 2]["w"].endswith(".") else "")
            words.append({"w": f"2001{punct}", "s": raw[i]["s"], "e": raw[i + 2]["e"]})
            i += 3
            continue
        if lows[:4] == ["two", "thousand", "and", "one"]:
            punct = "," if raw[i + 3]["w"].endswith(",") else ("." if raw[i + 3]["w"].endswith(".") else "")
            words.append({"w": f"2001{punct}", "s": raw[i]["s"], "e": raw[i + 3]["e"]})
            i += 4
            continue
        if lows[:2] == ["2000", "one"] or lows[:2] == ["2000", "1"] or lows[:2] == ["2000", "01"]:
            punct = "," if raw[i + 1]["w"].endswith(",") else ("." if raw[i + 1]["w"].endswith(".") else "")
            words.append({"w": f"2001{punct}", "s": raw[i]["s"], "e": raw[i + 1]["e"]})
            i += 2
            continue
        if len(lows) >= 2 and raw[i]["w"].lower() in ("a", "p") and raw[i + 1]["w"].lower().startswith(".m"):
            merged = f"{raw[i]['w']}{raw[i+1]['w']}"
            words.append({"w": merged, "s": raw[i]["s"], "e": raw[i + 1]["e"]})
            i += 2
            continue
        if len(lows) >= 2 and raw[i]["w"].isdigit() and raw[i + 1]["w"].lower() in ("a.m.", "a.m", "p.m.", "p.m"):
            words.append({"w": f"{raw[i]['w']} {raw[i+1]['w']}", "s": raw[i]["s"], "e": raw[i + 1]["e"]})
            i += 2
            continue
        words.append(raw[i])
        i += 1
    return words


def find_anchor(words: list[dict], phrase: str, after_t: float = 0.0, fallback: float | None = None, max_jump: float = 48.0) -> float:
    toks = [norm_tok(x) for x in phrase.split() if norm_tok(x)]
    if not toks:
        return after_t if fallback is None else fallback
    normed = [norm_tok(w["w"]) for w in words]
    for n_req in (len(toks), min(3, len(toks)), min(2, len(toks))):
        if n_req < 2:
            continue
        for i in range(len(normed) - n_req + 1):
            if words[i]["s"] + 0.05 < after_t:
                continue
            if words[i]["s"] - after_t > max_jump:
                break
            if normed[i:i + n_req] == toks[:n_req]:
                return words[i]["s"]
    for n_req in (len(toks), min(3, len(toks)), min(2, len(toks))):
        if n_req < 2:
            continue
        for i in range(len(normed) - n_req + 1):
            if words[i]["s"] + 0.05 < after_t:
                continue
            if normed[i:i + n_req] == toks[:n_req]:
                print(f"  ! WARN anchor {phrase!r} matched late at {words[i]['s']:.2f}s (after {after_t:.2f}s)", flush=True)
                return words[i]["s"]
    raise RuntimeError(f"Anchor NOT found safely for {phrase!r} after {after_t:.2f}s! Check transcript alignment.")


def find_anchor_end(words: list[dict], phrase: str, after_t: float = 0.0, fallback: float | None = None) -> float:
    toks = [norm_tok(x) for x in phrase.split() if norm_tok(x)]
    if not toks:
        return after_t if fallback is None else fallback
    normed = [norm_tok(w["w"]) for w in words]
    for i in range(len(normed) - len(toks) + 1):
        if words[i]["s"] + 0.05 < after_t:
            continue
        if normed[i:i + len(toks)] == toks:
            return words[i + len(toks) - 1]["e"]
    t0 = find_anchor(words, phrase, after_t=after_t, fallback=fallback)
    return (t0 + 1.2) if fallback is None else fallback


# ---------------------------------------------------------------------------
# 4. SHARED HELPERS FOR SVG & YOUTUBE SUBSCRIBE CARDS
# ---------------------------------------------------------------------------
def build_white_yt_card_html(prefix: str, next_card: bool = False) -> str:
    """Premiere WHITE YouTube Light Mode Subscribe card (locked 2026-12-19)."""
    watch_next = ""
    if next_card:
        watch_next = f"""
        <div id="{prefix}-next-wrap" style="margin-top:46px;display:flex;gap:30px;justify-content:center;opacity:0;">
          <div style="width:430px;border-radius:18px;overflow:hidden;border:1px solid #E5E7EB;background:#F9FAFB;box-shadow:0 16px 38px rgba(15,23,42,0.08);">
            <div style="height:220px;background:linear-gradient(135deg,#0F172A,#1E293B);display:flex;flex-direction:column;align-items:center;justify-content:center;position:relative;padding:24px;">
              <div style="position:absolute;top:14px;left:16px;font-family:'JetBrains Mono',monospace;font-size:14px;letter-spacing:0.12em;color:#38BDF8;background:rgba(56,189,248,0.14);padding:5px 12px;border-radius:999px;">NEXT VIDEO</div>
              <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:44px;color:#F4F4F2;letter-spacing:-0.02em;text-align:center;line-height:1.05;">SAY YES<br/><span style="color:#38BDF8;">TOO MUCH?</span></div>
            </div>
            <div style="padding:16px 20px;text-align:left;">
              <div style="font-family:Inter,sans-serif;font-weight:700;font-size:20px;color:#0F0F0F;">Why You Say Yes When You Mean No</div>
              <div style="font-family:Inter,sans-serif;font-weight:500;font-size:15px;color:#606060;margin-top:4px;">Dr tahira Rubab · Coming next week</div>
            </div>
          </div>
          <div style="width:430px;border-radius:18px;overflow:hidden;border:1px solid #E5E7EB;background:#F9FAFB;box-shadow:0 16px 38px rgba(15,23,42,0.08);">
            <div style="height:220px;background:linear-gradient(135deg,#111216,#0C4A6E);display:flex;flex-direction:column;align-items:center;justify-content:center;position:relative;padding:24px;">
              <div style="position:absolute;top:14px;left:16px;font-family:'JetBrains Mono',monospace;font-size:14px;letter-spacing:0.12em;color:#FBBF24;background:rgba(251,191,36,0.14);padding:5px 12px;border-radius:999px;">WATCH NOW</div>
              <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:44px;color:#F4F4F2;letter-spacing:-0.02em;text-align:center;line-height:1.05;">STILL<br/><span style="color:#38BDF8;">REPLAYING?</span></div>
            </div>
            <div style="padding:16px 20px;text-align:left;">
              <div style="font-family:Inter,sans-serif;font-weight:700;font-size:20px;color:#0F0F0F;">Why You Overthink Small Things</div>
              <div style="font-family:Inter,sans-serif;font-weight:500;font-size:15px;color:#606060;margin-top:4px;">Dr tahira Rubab · Everyday Psychology</div>
            </div>
          </div>
        </div>"""
    sparks = "".join(
        f'<div id="{prefix}-sp-{k}" style="position:absolute;width:12px;height:12px;border-radius:999px;background:{("#38BDF8" if k % 2 == 0 else "#0F0F0F")};left:50%;top:50%;margin-left:-6px;margin-top:-6px;opacity:0;"></div>'
        for k in range(10)
    )
    return f"""
    <div style="width:1920px;height:1080px;background:#FFFFFF;display:flex;flex-direction:column;align-items:center;justify-content:center;position:relative;overflow:hidden;">
      <div style="position:absolute;inset:0;background:radial-gradient(circle at 50% 42%, rgba(56,189,248,0.09) 0%, rgba(255,255,255,0) 62%);"></div>
      <div id="{prefix}-card" style="position:relative;width:1100px;background:#FFFFFF;border:1px solid #E5E7EB;border-radius:28px;padding:48px 56px;box-shadow:0 28px 80px rgba(15,23,42,0.12);display:flex;align-items:center;justify-content:space-between;opacity:0;">
        <div style="display:flex;align-items:center;gap:30px;">
          <img src="assets/img/channel_avatar.png" style="width:126px;height:126px;border-radius:999px;object-fit:cover;border:3px solid #E5E7EB;" />
          <div>
            <div style="font-family:Inter,sans-serif;font-weight:700;font-size:40px;color:#0F0F0F;letter-spacing:-0.02em;">Dr tahira Rubab</div>
            <div style="font-family:Inter,sans-serif;font-weight:500;font-size:21px;color:#606060;margin-top:6px;">@Psychology-dr-tahira · Everyday Psychology</div>
            <div style="font-family:'JetBrains Mono',monospace;font-weight:500;font-size:16px;color:#0284C7;margin-top:10px;letter-spacing:0.06em;">1 NEW GUIDE EVERY WEEK · UK · US · CA</div>
          </div>
        </div>
        <div style="position:relative;display:flex;align-items:center;gap:14px;">
          <div style="position:relative;width:236px;height:68px;">
            {sparks}
            <div id="{prefix}-btn-sub" style="position:absolute;inset:0;border-radius:999px;background:#0F0F0F;color:#FFFFFF;font-family:Inter,sans-serif;font-weight:700;font-size:24px;display:flex;align-items:center;justify-content:center;letter-spacing:-0.01em;">Subscribe</div>
            <div id="{prefix}-btn-done" style="position:absolute;inset:0;border-radius:999px;background:#F2F2F2;color:#0F0F0F;border:1px solid #D4D4D8;font-family:Inter,sans-serif;font-weight:700;font-size:23px;display:flex;align-items:center;justify-content:center;gap:10px;opacity:0;">
              <span style="color:#0284C7;">✓</span> Subscribed
            </div>
          </div>
          <div id="{prefix}-bell" style="width:62px;height:62px;border-radius:999px;background:#F2F2F2;display:flex;align-items:center;justify-content:center;transform-origin:50% 18%;opacity:0;">
            <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#0F0F0F" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
          </div>
          <svg id="{prefix}-cursor" width="42" height="42" viewBox="0 0 24 24" style="position:absolute;left:180px;top:92px;filter:drop-shadow(0 6px 10px rgba(0,0,0,0.28));opacity:0;"><path d="M4 2l16 10-7 2-3 8L4 2z" fill="#111216" stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round"/></svg>
        </div>
      </div>
      {watch_next}
    </div>"""


def add_white_yt_tweens(tl_lines: list[str], prefix: str, t0: float, dur: float, has_next: bool = False) -> None:
    t_click = t0 + min(2.05, dur * 0.42)
    tl_lines.append(f'tl.fromTo("#{prefix}-card",{{y:36,scale:0.96,opacity:0}},{{y:0,scale:1,opacity:1,duration:0.55,ease:"expo.out",immediateRender:false}},{t0+0.08:.3f});')
    tl_lines.append(f'tl.fromTo("#{prefix}-cursor",{{x:120,y:95,opacity:0}},{{x:-64,y:-58,opacity:1,duration:0.85,ease:"power3.out",immediateRender:false}},{t_click-0.95:.3f});')
    tl_lines.append(f'tl.to("#{prefix}-cursor",{{scale:0.82,duration:0.10,ease:"power2.in"}},{t_click:.3f});')
    tl_lines.append(f'tl.to("#{prefix}-cursor",{{scale:1,duration:0.16,ease:"power2.out"}},{t_click+0.10:.3f});')
    tl_lines.append(f'tl.to("#{prefix}-btn-sub",{{opacity:0,scale:0.92,duration:0.16}},{t_click+0.08:.3f});')
    tl_lines.append(f'tl.fromTo("#{prefix}-btn-done",{{opacity:0,scale:0.90}},{{opacity:1,scale:1,duration:0.28,ease:"back.out(1.7)",immediateRender:false}},{t_click+0.10:.3f});')
    tl_lines.append(f'tl.fromTo("#{prefix}-bell",{{opacity:0,scale:0.7}},{{opacity:1,scale:1,duration:0.25,ease:"back.out(1.7)",immediateRender:false}},{t_click+0.18:.3f});')
    tl_lines.append(f'tl.to("#{prefix}-bell",{{rotation:16,duration:0.10,repeat:5,yoyo:true,ease:"sine.inOut"}},{t_click+0.28:.3f});')
    for k in range(10):
        ang = (k / 10.0) * math.pi * 2.0
        dx = math.cos(ang) * (105 + (k % 2) * 32)
        dy = math.sin(ang) * (72 + (k % 2) * 24)
        tl_lines.append(f'tl.fromTo("#{prefix}-sp-{k}",{{x:0,y:0,scale:0.4,opacity:1}},{{x:{dx:.1f},y:{dy:.1f},scale:0,opacity:0,duration:0.55,ease:"power2.out",immediateRender:false}},{t_click+0.10:.3f});')
    tl_lines.append(f'tl.to("#{prefix}-cursor",{{opacity:0,x:80,y:70,duration:0.45}},{t_click+0.85:.3f});')
    if has_next:
        tl_lines.append(f'tl.fromTo("#{prefix}-next-wrap",{{y:38,opacity:0}},{{y:0,opacity:1,duration:0.65,ease:"expo.out",immediateRender:false}},{t0+0.75:.3f});')


# ---------------------------------------------------------------------------
# 5. BUILD BESPOKE SCENES + CAPTIONS (100% FRESH, ZERO RECYCLED LAYOUTS)
# ---------------------------------------------------------------------------
def build_project(manifest: dict, words: list[dict], voice_dur: float) -> tuple[float, list[dict]]:
    COMP.mkdir(parents=True, exist_ok=True)
    # Copy static assets into project/assets
    for sub in ("fonts", "sfx"):
        shutil.copytree(ASSETS / sub, PROJ / "assets" / sub, dirs_exist_ok=True)
    shutil.copy2(ASSETS / "gsap.min.js", PROJ / "assets" / "gsap.min.js")
    (PROJ / "assets" / "img").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ASSETS / "img" / "channel_avatar.png", PROJ / "assets" / "img" / "channel_avatar.png")

    # Anchor timestamps dynamically to REAL spoken words!
    t_tuesday = find_anchor(words, "Then on Tuesday afternoon", 2.0)
    t_vanish = find_anchor(words, "all nine good messages vanish", t_tuesday)
    t_read4 = find_anchor(words, "You read that line four times", t_vanish)
    t_car = find_anchor(words, "in the car", t_read4)
    t_dinner = find_anchor(words, "to dinner", t_car)
    t_11pm = find_anchor(words, "At eleven at night", t_dinner)
    t_notweak = find_anchor(words, "If that sounds familiar", t_11pm)
    t_promise = find_anchor(words, "In the next few minutes", t_notweak)
    t_sub_hook = find_anchor(words, "If you want plain practical psychology", t_promise)
    t_after_sub = find_anchor(words, "Notice how this never stays", t_sub_hook)

    t_fri_din = find_anchor(words, "Say you go out for dinner", t_after_sub)
    t_rel_txt = find_anchor(words, "Or think about a relationship", t_fri_din)
    t_money = find_anchor(words, "Even with money", t_rel_txt)
    t_pattern = find_anchor(words, "Same pattern every single time", t_money)
    t_fix_pos = find_anchor(words, "Most people think the fix", t_pattern)

    t_study = find_anchor(words, "In 2001 psychologist Roy Baumeister", t_fix_pos)
    t_study_title = find_anchor(words, "The title was simple", t_study)
    t_study_rule = find_anchor(words, "And almost everywhere they looked", t_study_title)
    t_hl1 = find_anchor(words, "A bad mood lasts longer", t_study_rule)
    t_hl2 = find_anchor(words, "A piece of criticism", t_hl1)
    t_hl3 = find_anchor(words, "One rude moment", t_hl2)
    t_hl4 = find_anchor(words, "And people think about negative feedback", t_hl3)

    t_why_surv = find_anchor(words, "Why would our brains work like that", t_hl4)
    t_berry = find_anchor(words, "If your distant ancestor", t_why_surv)
    t_threat = find_anchor(words, "If they walked past a bush that looked like a threat", t_berry)
    t_vol = find_anchor(words, "So our brains learned to turn the volume", t_threat)
    t_cave_slack = find_anchor(words, "The problem is your brain cannot tell", t_vol)
    t_spotlight = find_anchor(words, "To your mind can we rethink", t_cave_slack)

    t_cost_intro = find_anchor(words, "Here is the part people rarely notice", t_spotlight)
    t_shrink = find_anchor(words, "Because when criticism feels twice", t_cost_intro)
    t_quiet = find_anchor(words, "You stop raising your hand", t_shrink)
    t_delay = find_anchor(words, "You delay sending a draft", t_quiet)
    t_avoid = find_anchor(words, "You avoid applying", t_delay)
    t_home = find_anchor(words, "And at home the people around you", t_avoid)
    t_rent = find_anchor(words, "Bad moments deserve attention", t_home)

    t_3steps = find_anchor(words, "So how do you actually stop", t_rent)
    t_fix1 = find_anchor(words, "First separate the comment", t_3steps)
    t_paper = find_anchor(words, "Take a piece of paper", t_fix1)
    t_facts = find_anchor(words, "right underneath the left column", t_paper)
    t_fix1_end = find_anchor(words, "You are not ignoring the bad note", t_facts)

    t_fix2 = find_anchor(words, "Second use the ten minute rule", t_fix1_end)
    t_timer = find_anchor(words, "Set a timer for ten minutes", t_fix2)
    t_park = find_anchor(words, "When the timer stops", t_timer)
    t_close_lap = find_anchor(words, "Close the tab", t_park)
    t_slot9 = find_anchor(words, "When your head tries to pull", t_close_lap)

    t_fix3 = find_anchor(words, "Third ask one plain question", t_slot9)
    t_vague = find_anchor(words, "Most of the pain comes from vague", t_fix3)
    t_ask_q = find_anchor(words, "So instead of replaying it", t_vague)
    t_ans = find_anchor(words, "Watch what happens when you do that", t_ask_q)
    t_trade = find_anchor(words, "You just traded two days", t_ans)

    t_cb = find_anchor(words, "So think back to that Tuesday", t_trade)
    t_recap = find_anchor(words, "Put the exact words on paper", t_cb)
    t_stop_care = find_anchor(words, "You do not need to stop caring", t_recap)
    t_outro_cta = find_anchor(words, "If this helped subscribe", t_stop_care)

    # Round total duration cleanly to an exact multiple of 6s so 6 parallel runners slice cleanly!
    total_dur = float(math.ceil((voice_dur + 9.0) / 6.0) * 6.0)
    t_outro_start = max(t_outro_cta - 0.15, voice_dur - 12.0)

    # Define ordered non-overlapping timeline segments: (id, start, kind, payload)
    raw_beats = [
        ("m1_inbox",      0.00,          "m1_inbox",      {"t_tue": t_tuesday, "t_van": t_vanish}),
        ("b_read4",       t_read4,       "broll",         {"img": "s_01", "mv": "zoom_in",   "hud": "TUESDAY · 4:15 PM"}),
        ("b_car",         t_car,         "broll",         {"img": "s_02", "mv": "pan_right", "hud": "COMMUTE HOME"}),
        ("b_dinner",      t_dinner,      "broll",         {"img": "s_03", "mv": "zoom_out",  "hud": "DINNER TABLE"}),
        ("b_11pm",        t_11pm,        "broll",         {"img": "s_04", "mv": "pan_left",  "hud": "11:00 PM"}),
        ("b_notweak",     t_notweak,     "broll",         {"img": "s_19", "mv": "zoom_in",   "hud": "NOT WEAKNESS"}),
        ("b_promise",     t_promise,     "punch",         {"l1": "ONE FLAT", "l2": "MESSAGE", "sub": "Why it hits harder · 3 fixes"}),
        ("m2_sub_hook",   t_sub_hook,    "m2_sub_hook",   {}),

        ("b_fridin",      t_after_sub,   "broll",         {"img": "s_05", "mv": "pan_right", "hud": "FRIDAY DINNER"}),
        ("b_reltxt",      t_rel_txt,     "broll",         {"img": "s_06", "mv": "zoom_in",   "hud": "SUNDAY · \"FINE. WHATEVER.\""}),
        ("b_money",       t_money,       "broll",         {"img": "s_07", "mv": "pan_left",  "hud": "ONE UNEXPECTED BILL"}),
        ("m3_weather",    t_pattern,     "m3_weather",    {"t_camp": find_anchor(words, "One bad thing sets up camp", t_pattern)}),
        ("b_fixpos",      t_fix_pos,     "broll",         {"img": "s_08", "mv": "zoom_out",  "hud": "NOT \"THINK POSITIVE\""}),

        ("m4_paper",      t_study,       "m4_paper",      {"t_title": t_study_title, "t_hl1": t_hl1, "t_hl2": t_hl2, "t_hl3": t_hl3, "t_hl4": t_hl4}),

        ("b_berry",       t_why_surv,    "broll",         {"img": "s_09", "mv": "pan_right", "hud": "SURVIVAL WIRING"}),
        ("b_threat",      t_threat,      "broll",         {"img": "s_10", "mv": "zoom_in",   "hud": "THREAT DETECTION"}),
        ("m5_alarm",      t_vol,         "m5_alarm",      {"t_slack": t_cave_slack, "t_spot": t_spotlight}),

        ("b_cost_intro",  t_cost_intro,  "broll",         {"img": "s_11", "mv": "zoom_out",  "hud": "QUIETLY SHRINKS"}),
        ("m6_career",     t_shrink,      "m6_career",     {"t_quiet": t_quiet, "t_delay": t_delay, "t_avoid": t_avoid}),
        ("b_home",        t_home,        "broll",         {"img": "s_03", "mv": "pan_left",  "hud": "LEFTOVER ATTENTION"}),
        ("b_rent",        t_rent,        "punch",         {"l1": "DON'T PAY", "l2": "RENT ALL WEEK", "sub": "Learn the lesson · Move on"}),

        ("b_3steps",      t_3steps,      "broll",         {"img": "s_12", "mv": "pan_right", "hud": "3 SIMPLE FIXES"}),
        ("m7_split",      t_fix1,        "m7_split",      {"t_paper": t_paper, "t_facts": t_facts}),
        ("b_fix1_end",    t_fix1_end,    "broll",         {"img": "s_13", "mv": "zoom_in",   "hud": "KEEP THE SCOREBOARD"}),

        ("m8_timer",      t_fix2,        "m8_timer",      {"t_timer": t_timer, "t_park": t_park}),
        ("b_close_lap",   t_close_lap,   "broll",         {"img": "s_14", "mv": "zoom_out",  "hud": "LAPTOP CLOSED"}),
        ("b_slot9",       t_slot9,       "broll",         {"img": "s_16", "mv": "pan_left",  "hud": "TOMORROW · 9:00 AM"}),

        ("m9_chat",       t_fix3,        "m9_chat",       {"t_ask": t_ask_q, "t_ans": t_ans, "t_trade": t_trade}),

        ("b_cb",          t_cb,          "broll",         {"img": "s_17", "mv": "zoom_in",   "hud": "BACK TO TUESDAY"}),
        ("m10_recap",     t_recap,       "m10_recap",     {"t_s2": find_anchor(words, "Give it ten minutes", t_recap), "t_s3": find_anchor(words, "And ask one plain question", t_recap)}),
        ("b_stopcare",    t_stop_care,   "broll",         {"img": "s_18", "mv": "zoom_out",  "hud": "KEEP GOING"}),
        ("m11_outro",     t_outro_start, "m11_outro",     {}),
    ]

    # Sort strictly monotonic & auto-enforce minimum 1.4s duration & b-roll split > MAX_HOLD
    beats: list[dict] = []
    for bid, st, kind, pl in raw_beats:
        st_cl = max(0.0, min(total_dur - 0.5, float(st)))
        if beats and st_cl <= beats[-1]["s"] + 1.0:
            st_cl = beats[-1]["s"] + 1.4
        beats.append({"id": bid, "s": st_cl, "kind": kind, "pl": pl})

    # Assign end times & auto-split any static b-roll shot longer than 4.45s
    expanded: list[dict] = []
    extra_imgs = ["s_20", "s_15", "s_11", "s_19", "s_08", "s_12", "s_14", "s_13", "s_17", "s_18", "s_01", "s_02", "s_05", "s_06", "s_07", "s_09", "s_10", "s_04"]
    ex_i = 0
    for i, b in enumerate(beats):
        end = beats[i + 1]["s"] if i + 1 < len(beats) else total_dur
        dur = end - b["s"]
        if b["kind"] == "broll" and dur > MAX_HOLD:
            n_parts = int(math.ceil(dur / 3.9))
            seg_d = dur / n_parts
            moves = ["zoom_in", "pan_right", "zoom_out", "pan_left"]
            for p in range(n_parts):
                img_id = b["pl"]["img"] if p == 0 else extra_imgs[ex_i % len(extra_imgs)]
                if p > 0:
                    ex_i += 1
                expanded.append({
                    "id": f"{b['id']}_{p}",
                    "s": b["s"] + p * seg_d,
                    "e": b["s"] + (p + 1) * seg_d,
                    "kind": "broll",
                    "pl": {"img": img_id, "mv": moves[(i + p) % 4], "hud": b["pl"]["hud"] if p == 0 else ""},
                })
        else:
            b["e"] = end
            expanded.append(b)

    # Render HTML & GSAP timeline
    scene_divs: list[str] = []
    tl: list[str] = []
    sfx_cues: list[dict] = [{"t": 0.04, "file": "whoosh.wav", "gain": 0.14}]
    hide_caps: list[tuple[float, float]] = []

    for b in expanded:
        bid, t0, t1, kind, pl = b["id"], b["s"], b["e"], b["kind"], b["pl"]
        dur = max(0.5, t1 - t0)
        tl.append(f'tl.set("#{bid}",{{display:"block",opacity:1}},{t0:.3f});')
        if t1 < total_dur - 0.02:
            tl.append(f'tl.set("#{bid}",{{display:"none",opacity:0}},{t1:.3f});')

        if kind == "broll":
            mv = pl["mv"]
            hud_html = f'<div id="{bid}-hud" class="hud-tl">{esc(pl["hud"])}</div>' if pl.get("hud") else ""
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <div class="broll-frame">
                <img id="{bid}-img" class="broll-img" src="assets/img/{pl["img"]}.jpg" />
                <div class="broll-vig" style="background:linear-gradient(180deg,rgba(10,12,18,0.28) 0%,rgba(10,12,18,0.08) 45%,rgba(10,12,18,0.72) 100%);"></div>
                {hud_html}
              </div>
            </div>''')
            if mv == "zoom_in":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.02,x:0,y:0}},{{scale:1.12,x:-14,y:-8,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            elif mv == "zoom_out":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.13,x:10,y:-6}},{{scale:1.02,x:0,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            elif mv == "pan_right":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.10,x:-38,y:0}},{{scale:1.10,x:38,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            else:
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.10,x:38,y:0}},{{scale:1.10,x:-38,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            if pl.get("hud"):
                tl.append(f'tl.fromTo("#{bid}-hud",{{y:-18,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t0+0.12:.3f});')
            sfx_cues.append({"t": t0 + 0.02, "file": "whoosh.wav", "gain": 0.07})

        elif kind == "punch":
            hide_caps.append((t0, t1))
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:relative;width:1920px;height:1080px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;">
                <div id="{bid}-l1" style="font-family:Montserrat,sans-serif;font-weight:900;font-size:126px;color:#F4F4F2;letter-spacing:-0.03em;line-height:0.96;opacity:0;">{esc(pl["l1"])}</div>
                <div id="{bid}-l2" style="font-family:Montserrat,sans-serif;font-weight:900;font-size:132px;color:#38BDF8;letter-spacing:-0.03em;line-height:1.0;text-shadow:0 0 46px rgba(56,189,248,0.45);opacity:0;">{esc(pl["l2"])}</div>
                <div id="{bid}-sub" style="margin-top:34px;font-family:'Playfair Display',serif;font-style:italic;font-weight:600;font-size:40px;color:#CBD5E1;opacity:0;">{esc(pl["sub"])}</div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#{bid}-l1",{{y:42,opacity:0}},{{y:0,opacity:1,duration:0.48,ease:"expo.out",immediateRender:false}},{t0+0.08:.3f});')
            tl.append(f'tl.fromTo("#{bid}-l2",{{y:46,scale:0.94,opacity:0}},{{y:0,scale:1,opacity:1,duration:0.52,ease:"expo.out",immediateRender:false}},{t0+0.38:.3f});')
            tl.append(f'tl.fromTo("#{bid}-sub",{{y:22,opacity:0}},{{y:0,opacity:1,duration:0.50,ease:"power3.out",immediateRender:false}},{t0+0.85:.3f});')
            sfx_cues.append({"t": t0 + 0.06, "file": "hit.wav", "gain": 0.16})

        elif kind == "m1_inbox":
            t_tue = max(t0 + 2.8, min(t1 - 2.0, pl["t_tue"]))
            t_van = max(t_tue + 0.8, min(t1 - 0.8, pl["t_van"]))
            good_msgs = [
                ("Client · Sarah M.", "Thanks! Really appreciate how quick this was."),
                ("Manager · Alex", "Deck looks clean. Ready for Friday."),
                ("Teammate · Sam", "Nice job on the vendor sheet."),
                ("Design · Maya", "Love the new layout."),
                ("Ops · Chris", "Everything ran smoothly today."),
                ("Client · Jordan", "Clear summary, thank you."),
                ("Finance · Priya", "Numbers checked out perfectly."),
                ("Lead · Omar", "Great catch on that slide."),
                ("HR · Elena", "Awesome feedback from the call."),
            ]
            rows_html = "".join(
                f'<div id="m1-r-{k}" class="m1-good" style="display:flex;align-items:center;justify-content:space-between;padding:12px 22px;border-radius:14px;background:rgba(34,197,94,0.08);border:1px solid rgba(34,197,94,0.28);opacity:0;">'
                f'<div style="display:flex;align-items:center;gap:14px;"><span style="width:10px;height:10px;border-radius:999px;background:#22C55E;display:inline-block;"></span>'
                f'<span style="font-family:Inter,sans-serif;font-weight:700;font-size:19px;color:#F4F4F2;">{esc(snd)}</span>'
                f'<span style="font-family:Inter,sans-serif;font-weight:500;font-size:19px;color:#94A3B8;">{esc(txt)}</span></div>'
                f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:14px;color:#4ADE80;">+1 GOOD</span></div>'
                for k, (snd, txt) in enumerate(good_msgs)
            )
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;top:52px;left:50%;transform:translateX(-50%);font-family:'JetBrains Mono',monospace;font-size:19px;letter-spacing:0.18em;color:#38BDF8;background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.40);padding:10px 26px;border-radius:999px;">WORK INBOX · THIS WEEK</div>
              <div id="m1-good-list" style="position:absolute;left:220px;right:220px;top:126px;display:flex;flex-direction:column;gap:9px;">
                {rows_html}
              </div>
              <div id="m1-bad" style="position:absolute;left:260px;right:260px;top:290px;padding:42px 50px;border-radius:26px;background:rgba(24,18,22,0.97);border:2px solid #EF4444;box-shadow:0 36px 90px rgba(0,0,0,0.75), 0 0 60px rgba(239,68,68,0.22);opacity:0;">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:18px;letter-spacing:0.14em;color:#FCA5A5;">TUESDAY · 4:15 PM · 1 NEW MESSAGE</div>
                  <div style="font-family:'JetBrains Mono',monospace;font-size:16px;color:#EF4444;background:rgba(239,68,68,0.16);padding:6px 14px;border-radius:999px;">UNREAD</div>
                </div>
                <div style="font-family:Inter,sans-serif;font-weight:700;font-size:48px;color:#F4F4F2;letter-spacing:-0.02em;line-height:1.22;">“Not quite working.<br/>Can we rethink this?”</div>
              </div>
            </div>''')
            for k in range(len(good_msgs)):
                tl.append(f'tl.fromTo("#m1-r-{k}",{{x:-28,opacity:0}},{{x:0,opacity:1,duration:0.28,ease:"expo.out",immediateRender:false}},{0.18 + k * 0.24:.3f});')
            tl.append(f'tl.to("#m1-good-list",{{opacity:0.08,scale:0.95,duration:0.55,ease:"power3.out"}},{t_tue:.3f});')
            tl.append(f'tl.fromTo("#m1-bad",{{y:58,scale:0.93,opacity:0}},{{y:0,scale:1,opacity:1,duration:0.48,ease:"back.out(1.4)",immediateRender:false}},{t_tue+0.08:.3f});')
            tl.append(f'tl.to("#m1-good-list",{{opacity:0.0,duration:0.45}},{t_van:.3f});')
            tl.append(f'tl.to("#m1-bad",{{scale:1.03,duration:0.35,ease:"power2.out"}},{t_van+0.1:.3f});')
            sfx_cues.append({"t": t_tue + 0.05, "file": "ping.wav", "gain": 0.22})
            sfx_cues.append({"t": t_van, "file": "hit.wav", "gain": 0.16})

        elif kind == "m2_sub_hook":
            hide_caps.append((t0, t1))
            scene_divs.append(f'<div id="{bid}" class="scene yt-white-bg">{build_white_yt_card_html("m2", next_card=False)}</div>')
            add_white_yt_tweens(tl, "m2", t0, dur, has_next=False)
            sfx_cues.append({"t": t0 + 0.05, "file": "whoosh.wav", "gain": 0.12})
            sfx_cues.append({"t": t0 + min(2.05, dur * 0.42) + 0.05, "file": "pop.wav", "gain": 0.20})
            sfx_cues.append({"t": t0 + min(2.05, dur * 0.42) + 0.25, "file": "ding.wav", "gain": 0.20})

        elif kind == "m3_weather":
            t_camp = max(t0 + 1.2, min(t1 - 1.5, pl["t_camp"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;top:76px;left:0;right:0;text-align:center;font-family:Montserrat,sans-serif;font-weight:900;font-size:60px;color:#F4F4F2;letter-spacing:-0.02em;">PASSING WEATHER <span style="color:#38BDF8;">vs</span> SETS UP CAMP</div>
              <div style="position:absolute;left:150px;right:150px;top:248px;height:185px;border-radius:22px;background:rgba(56,189,248,0.05);border:1px solid rgba(56,189,248,0.22);overflow:hidden;">
                <div style="position:absolute;top:20px;left:28px;font-family:'JetBrains Mono',monospace;font-size:16px;color:#38BDF8;letter-spacing:0.14em;">GOOD MOMENTS · DRIFT RIGHT PAST</div>
                <div id="m3-g1" style="position:absolute;top:76px;left:80px;padding:18px 28px;border-radius:14px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);font-family:Inter,sans-serif;font-weight:700;font-size:24px;color:#E0F2FE;">Client thank-you</div>
                <div id="m3-g2" style="position:absolute;top:76px;left:380px;padding:18px 28px;border-radius:14px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);font-family:Inter,sans-serif;font-weight:700;font-size:24px;color:#E0F2FE;">2 hours laughing</div>
                <div id="m3-g3" style="position:absolute;top:76px;left:690px;padding:18px 28px;border-radius:14px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);font-family:Inter,sans-serif;font-weight:700;font-size:24px;color:#E0F2FE;">Warm week</div>
                <div id="m3-g4" style="position:absolute;top:76px;left:950px;padding:18px 28px;border-radius:14px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);font-family:Inter,sans-serif;font-weight:700;font-size:24px;color:#E0F2FE;">On budget</div>
              </div>
              <div style="position:absolute;left:150px;right:150px;top:492px;height:210px;border-radius:22px;background:rgba(239,68,68,0.06);border:1px solid rgba(239,68,68,0.28);">
                <div style="position:absolute;top:20px;left:28px;font-family:'JetBrains Mono',monospace;font-size:16px;color:#FCA5A5;letter-spacing:0.14em;">ONE BAD MOMENT · LOCKS ON</div>
                <div style="position:absolute;left:80px;right:80px;top:148px;height:3px;background:rgba(255,255,255,0.14);"></div>
                <div style="position:absolute;left:80px;top:162px;font-family:'JetBrains Mono',monospace;font-size:15px;color:#94A3B8;">4:15 PM</div>
                <div style="position:absolute;left:50%;transform:translateX(-50%);top:162px;font-family:'JetBrains Mono',monospace;font-size:15px;color:#94A3B8;">7:30 PM</div>
                <div style="position:absolute;right:80px;top:162px;font-family:'JetBrains Mono',monospace;font-size:15px;color:#FCA5A5;">11:00 PM · STILL HERE</div>
                <div id="m3-camp" style="position:absolute;left:80px;top:64px;width:240px;height:66px;border-radius:14px;background:#EF4444;display:flex;align-items:center;justify-content:center;font-family:Inter,sans-serif;font-weight:700;font-size:24px;color:#FFFFFF;box-shadow:0 0 38px rgba(239,68,68,0.45);opacity:0;">One bad note</div>
                <div id="m3-bar" style="position:absolute;left:80px;top:145px;height:9px;width:0px;border-radius:999px;background:#EF4444;"></div>
              </div>
            </div>''')
            for idx_g in range(1, 5):
                tl.append(f'tl.fromTo("#m3-g{idx_g}",{{x:-60,opacity:0.9}},{{x:680,opacity:0.0,duration:{max(1.8, dur*0.65):.3f},ease:"none",immediateRender:false}},{t0 + 0.15 + (idx_g-1)*0.28:.3f});')
            tl.append(f'tl.fromTo("#m3-camp",{{scale:0.75,opacity:0}},{{scale:1,opacity:1,duration:0.35,ease:"back.out(1.6)",immediateRender:false}},{t_camp:.3f});')
            tl.append(f'tl.to("#m3-camp",{{x:1220,duration:{max(1.2, t1 - t_camp - 0.35):.3f},ease:"power2.out"}},{t_camp+0.25:.3f});')
            tl.append(f'tl.to("#m3-bar",{{width:1460,duration:{max(1.2, t1 - t_camp - 0.35):.3f},ease:"power2.out"}},{t_camp+0.25:.3f});')
            sfx_cues.append({"t": t_camp, "file": "hit.wav", "gain": 0.16})

        elif kind == "m4_paper":
            # Crisp WHITE Editorial Research Article — Baumeister et al., 2001 (locked 2026-12-17 rule!)
            scene_divs.append(f'''
            <div id="{bid}" class="scene" style="background:linear-gradient(180deg,#0E1118,#0A0C10);">
              <div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;padding-bottom:96px;">
                <div id="m4-sheet" style="width:1260px;background:#FFFFFF;border-radius:16px;padding:56px 76px;box-shadow:0 44px 110px rgba(0,0,0,0.75);border-top:10px solid #1C3258;color:#111827;opacity:0;">
                  <div style="display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid #E5E7EB;padding-bottom:18px;margin-bottom:28px;">
                    <div style="font-family:'JetBrains Mono',monospace;font-weight:500;font-size:17px;letter-spacing:0.14em;color:#1C3258;">REVIEW OF GENERAL PSYCHOLOGY</div>
                    <div style="font-family:'JetBrains Mono',monospace;font-size:16px;color:#64748B;">VOL. 5, NO. 4 · 2001</div>
                  </div>
                  <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:66px;line-height:1.08;color:#0F172A;letter-spacing:-0.015em;">
                    <span id="m4-title-hl" style="background-color:rgba(250,204,21,0.0);border-radius:6px;padding:2px 8px;">Bad Is Stronger Than Good</span>
                  </div>
                  <div style="font-family:Inter,sans-serif;font-weight:600;font-size:23px;color:#475569;margin-top:16px;">Roy F. Baumeister et al. · 2001</div>
                  <div style="height:1px;background:#E2E8F0;margin:28px 0;"></div>
                  <div style="font-family:'JetBrains Mono',monospace;font-size:15px;letter-spacing:0.16em;color:#64748B;margin-bottom:14px;">KEY FINDINGS ACROSS EVERYDAY LIFE</div>
                  <div style="display:flex;flex-direction:column;gap:14px;font-family:Inter,sans-serif;font-weight:600;font-size:27px;color:#1E293B;line-height:1.38;">
                    <div id="m4-f1" style="padding:10px 18px;border-radius:10px;background:rgba(250,204,21,0.0);border-left:5px solid transparent;">1. A bad mood lasts longer than a good mood of the same size.</div>
                    <div id="m4-f2" style="padding:10px 18px;border-radius:10px;background:rgba(250,204,21,0.0);border-left:5px solid transparent;">2. Criticism pulls more attention than praise.</div>
                    <div id="m4-f3" style="padding:10px 18px;border-radius:10px;background:rgba(250,204,21,0.0);border-left:5px solid transparent;">3. One rude moment breaks an impression faster than kindness builds it.</div>
                    <div id="m4-f4" style="padding:10px 18px;border-radius:10px;background:rgba(56,189,248,0.0);border-left:5px solid transparent;">4. Negative feedback is processed longer and in more detail.</div>
                  </div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m4-sheet",{{y:42,scale:0.95,opacity:0}},{{y:0,scale:1,opacity:1,duration:0.55,ease:"expo.out",immediateRender:false}},{t0+0.08:.3f});')
            tl.append(f'tl.to("#m4-title-hl",{{backgroundColor:"rgba(250,204,21,0.52)",duration:0.42,ease:"power2.out"}},{max(t0+0.6, pl["t_title"]):.3f});')
            tl.append(f'tl.to("#m4-f1",{{backgroundColor:"rgba(250,204,21,0.34)",borderLeftColor:"#EAB308",duration:0.35}},{max(t0+1.2, pl["t_hl1"]):.3f});')
            tl.append(f'tl.to("#m4-f2",{{backgroundColor:"rgba(250,204,21,0.34)",borderLeftColor:"#EAB308",duration:0.35}},{max(t0+1.8, pl["t_hl2"]):.3f});')
            tl.append(f'tl.to("#m4-f3",{{backgroundColor:"rgba(250,204,21,0.34)",borderLeftColor:"#EAB308",duration:0.35}},{max(t0+2.4, pl["t_hl3"]):.3f});')
            tl.append(f'tl.to("#m4-f4",{{backgroundColor:"rgba(56,189,248,0.22)",borderLeftColor:"#0284C7",duration:0.35}},{max(t0+3.0, pl["t_hl4"]):.3f});')
            sfx_cues.append({"t": t0 + 0.05, "file": "page_turn.wav", "gain": 0.25})
            sfx_cues.append({"t": max(t0 + 0.6, pl["t_title"]), "file": "focus_tick.wav", "gain": 0.14})
            sfx_cues.append({"t": max(t0 + 1.2, pl["t_hl1"]), "file": "focus_tick.wav", "gain": 0.11})
            sfx_cues.append({"t": max(t0 + 1.8, pl["t_hl2"]), "file": "focus_tick.wav", "gain": 0.11})
            sfx_cues.append({"t": max(t0 + 2.4, pl["t_hl3"]), "file": "focus_tick.wav", "gain": 0.11})
            sfx_cues.append({"t": max(t0 + 3.0, pl["t_hl4"]), "file": "focus_tick.wav", "gain": 0.12})

        elif kind == "m5_alarm":
            t_slack = max(t0 + 1.2, min(t1 - 2.0, pl["t_slack"]))
            t_spot = max(t_slack + 0.8, min(t1 - 0.8, pl["t_spot"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;top:76px;left:0;right:0;text-align:center;font-family:Montserrat,sans-serif;font-weight:900;font-size:58px;color:#F4F4F2;">SAME <span style="color:#EF4444;">ALARM SYSTEM</span></div>
              <div style="position:absolute;left:180px;right:180px;top:210px;display:flex;gap:36px;">
                <div id="m5-c1" style="flex:1;padding:34px 38px;border-radius:22px;background:rgba(34,197,94,0.08);border:1px solid rgba(34,197,94,0.35);opacity:0;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:17px;color:#4ADE80;letter-spacing:0.14em;">MISSED BERRY PATCH</div>
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:36px;color:#F4F4F2;margin-top:12px;">Miss a snack.<br/><span style="color:#94A3B8;font-size:26px;">Try again tomorrow.</span></div>
                </div>
                <div id="m5-c2" style="flex:1;padding:34px 38px;border-radius:22px;background:rgba(239,68,68,0.10);border:1px solid rgba(239,68,68,0.55);opacity:0;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:17px;color:#FCA5A5;letter-spacing:0.14em;">MISSED THREAT · OR BLUNT SLACK</div>
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:36px;color:#F4F4F2;margin-top:12px;">Volume slams up.<br/><span style="color:#FCA5A5;font-size:26px;">Full survival alert.</span></div>
                </div>
              </div>
              <div style="position:absolute;left:180px;right:180px;top:510px;padding:34px 44px;border-radius:24px;background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.12);">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:20px;color:#CBD5E1;letter-spacing:0.14em;">BRAIN THREAT VOLUME</div>
                  <div style="position:relative;width:360px;height:36px;text-align:right;">
                    <div id="m5-low" style="position:absolute;right:0;top:0;font-family:'JetBrains Mono',monospace;font-weight:500;font-size:26px;color:#38BDF8;">LOW · GOOD NEWS</div>
                    <div id="m5-max" style="position:absolute;right:0;top:0;font-family:'JetBrains Mono',monospace;font-weight:500;font-size:26px;color:#EF4444;opacity:0;">MAX · FULL ALARM</div>
                  </div>
                </div>
                <div style="width:100%;height:34px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden;">
                  <div id="m5-fill" style="width:18%;height:100%;border-radius:999px;background:linear-gradient(90deg,#38BDF8,#22C55E);"></div>
                </div>
                <div id="m5-msg" style="margin-top:22px;font-family:Inter,sans-serif;font-weight:600;font-size:28px;color:#FCA5A5;opacity:0;">“Can we rethink this?” → Treated like a real threat.</div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m5-c1",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.45,ease:"expo.out",immediateRender:false}},{t0+0.15:.3f});')
            tl.append(f'tl.fromTo("#m5-c2",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.45,ease:"expo.out",immediateRender:false}},{t0+0.55:.3f});')
            tl.append(f'tl.to("#m5-fill",{{width:"98%",background:"linear-gradient(90deg,#F59E0B,#EF4444)",duration:0.55,ease:"expo.out"}},{t_slack:.3f});')
            tl.append(f'tl.to("#m5-low",{{opacity:0,duration:0.20}},{t_slack:.3f});')
            tl.append(f'tl.to("#m5-max",{{opacity:1,duration:0.25}},{t_slack+0.12:.3f});')
            tl.append(f'tl.fromTo("#m5-msg",{{y:18,opacity:0}},{{y:0,opacity:1,duration:0.45,ease:"expo.out",immediateRender:false}},{t_spot:.3f});')
            sfx_cues.append({"t": t_slack, "file": "beam_drop.wav", "gain": 0.16})
            sfx_cues.append({"t": t_spot, "file": "hit.wav", "gain": 0.14})

        elif kind == "m6_career":
            items = [
                ("m6-k1", "MEETINGS", "Raise your hand", "Staying quiet feels safer", pl["t_quiet"]),
                ("m6-k2", "DRAFTS", "Send work on time", "Delayed two extra days", pl["t_delay"]),
                ("m6-k3", "CAREER", "Apply for bigger role", "1 rejection > 10 wins", pl["t_avoid"]),
            ]
            cards_html = "".join(
                f'<div id="{cid}" style="flex:1;padding:40px 36px;border-radius:24px;background:#181A21;border:2px solid rgba(56,189,248,0.35);transition:none;opacity:0;">'
                f'<div style="font-family:\'JetBrains Mono\',monospace;font-size:16px;letter-spacing:0.16em;color:#38BDF8;">{tag}</div>'
                f'<div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:36px;color:#F4F4F2;margin-top:16px;line-height:1.15;">{lbl}</div>'
                f'<div id="{cid}-sub" style="margin-top:26px;padding:12px 16px;border-radius:12px;background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.45);font-family:Inter,sans-serif;font-weight:600;font-size:21px;color:#FCA5A5;opacity:0;">{sub}</div>'
                f'</div>'
                for cid, tag, lbl, sub, _ in items
            )
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;top:92px;left:0;right:0;text-align:center;font-family:Montserrat,sans-serif;font-weight:900;font-size:60px;color:#F4F4F2;">PLAYING TO <span style="color:#EF4444;">AVOID</span> BAD NOTES</div>
              <div style="position:absolute;left:150px;right:150px;top:290px;display:flex;gap:34px;">{cards_html}</div>
            </div>''')
            for idx_k, (cid, _, _, _, tk) in enumerate(items):
                t_hit = max(t0 + 0.4 + idx_k * 0.6, min(t1 - 0.6, tk))
                tl.append(f'tl.fromTo("#{cid}",{{y:36,opacity:0}},{{y:0,opacity:1,duration:0.45,ease:"expo.out",immediateRender:false}},{t0 + 0.15 + idx_k * 0.20:.3f});')
                tl.append(f'tl.fromTo("#{cid}-sub",{{y:16,opacity:0}},{{y:0,opacity:1,duration:0.35,ease:"power2.out",immediateRender:false}},{t_hit:.3f});')
                tl.append(f'tl.to("#{cid}",{{borderColor:"rgba(239,68,68,0.55)",scale:0.96,duration:0.35}},{t_hit:.3f});')
                sfx_cues.append({"t": t_hit, "file": "dial_tick.wav", "gain": 0.15})

        elif kind == "m7_split":
            t_p = max(t0 + 1.0, min(t1 - 2.0, pl["t_paper"]))
            t_f = max(t_p + 0.8, min(t1 - 0.8, pl["t_facts"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;top:52px;left:50%;transform:translateX(-50%);font-family:'JetBrains Mono',monospace;font-size:19px;letter-spacing:0.18em;color:#38BDF8;background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.40);padding:9px 26px;border-radius:999px;">FIX 01 · SEPARATE COMMENT FROM STORY</div>
              <div id="m7-sheet" style="position:absolute;left:180px;right:180px;top:138px;height:620px;background:#FAFAF7;border-radius:20px;box-shadow:0 36px 90px rgba(0,0,0,0.65);display:flex;overflow:hidden;color:#0F172A;opacity:0;">
                <div style="flex:1;padding:46px 52px;border-right:3px solid #1E293B;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:17px;letter-spacing:0.14em;color:#0284C7;">EXACT WORDS SENT</div>
                  <div style="margin-top:26px;padding:24px 28px;border-radius:14px;background:#E0F2FE;font-family:Inter,sans-serif;font-weight:700;font-size:32px;color:#0F172A;line-height:1.3;">“Can we rethink slide four?”</div>
                  <div id="m7-facts" style="margin-top:42px;opacity:0;">
                    <div style="font-family:'JetBrains Mono',monospace;font-size:16px;letter-spacing:0.14em;color:#15803D;margin-bottom:14px;">2 REAL FACTS FROM THIS WEEK</div>
                    <div style="display:flex;flex-direction:column;gap:12px;">
                      <div style="padding:14px 20px;border-radius:12px;background:#DCFCE7;font-family:Inter,sans-serif;font-weight:700;font-size:24px;color:#14532D;">✓ Finished task ahead of time</div>
                      <div style="padding:14px 20px;border-radius:12px;background:#DCFCE7;font-family:Inter,sans-serif;font-weight:700;font-size:24px;color:#14532D;">✓ Client thank-you message</div>
                    </div>
                  </div>
                </div>
                <div style="flex:1;padding:46px 52px;position:relative;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:17px;letter-spacing:0.14em;color:#DC2626;">STORY YOUR HEAD ADDED</div>
                  <div style="position:relative;margin-top:26px;padding:24px 28px;border-radius:14px;background:#FEE2E2;font-family:Inter,sans-serif;font-weight:700;font-size:30px;color:#7F1D1D;line-height:1.32;">
                    “My manager thinks I am incompetent, and everyone else sees it too.”
                    <div id="m7-strike" style="position:absolute;left:14px;right:14px;top:52%;height:6px;background:#DC2626;border-radius:4px;transform:scaleX(0);transform-origin:left center;"></div>
                  </div>
                  <div id="m7-note" style="margin-top:42px;font-family:'Playfair Display',serif;font-style:italic;font-weight:600;font-size:32px;color:#475569;opacity:0;">Not a verdict.<br/>Just one note on one slide.</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m7-sheet",{{y:42,opacity:0}},{{y:0,opacity:1,duration:0.55,ease:"expo.out",immediateRender:false}},{t0+0.08:.3f});')
            tl.append(f'tl.to("#m7-strike",{{scaleX:1,duration:0.42,ease:"power3.out"}},{t_p:.3f});')
            tl.append(f'tl.fromTo("#m7-note",{{y:18,opacity:0}},{{y:0,opacity:1,duration:0.45,immediateRender:false}},{t_p+0.35:.3f});')
            tl.append(f'tl.fromTo("#m7-facts",{{y:24,opacity:0}},{{y:0,opacity:1,duration:0.48,ease:"expo.out",immediateRender:false}},{t_f:.3f});')
            sfx_cues.append({"t": t0 + 0.05, "file": "page_turn.wav", "gain": 0.24})
            sfx_cues.append({"t": t_p, "file": "slash.wav", "gain": 0.16})
            sfx_cues.append({"t": t_f, "file": "chime_soft.wav", "gain": 0.18})

        elif kind == "m8_timer":
            t_tm = max(t0 + 1.0, min(t1 - 2.0, pl["t_timer"]))
            t_pk = max(t_tm + 0.8, min(t1 - 0.8, pl["t_park"]))
            circ = 2 * math.pi * 150
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;top:52px;left:50%;transform:translateX(-50%);font-family:'JetBrains Mono',monospace;font-size:19px;letter-spacing:0.18em;color:#38BDF8;background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.40);padding:9px 26px;border-radius:999px;">FIX 02 · THE TEN-MINUTE RULE</div>
              <div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;gap:88px;padding-bottom:60px;">
                <div style="position:relative;width:360px;height:360px;">
                  <svg width="360" height="360" viewBox="0 0 360 360" style="transform:rotate(-90deg);">
                    <circle cx="180" cy="180" r="150" fill="none" stroke="rgba(255,255,255,0.10)" stroke-width="18"/>
                    <circle id="m8-ring" cx="180" cy="180" r="150" fill="none" stroke="#38BDF8" stroke-width="18" stroke-linecap="round" stroke-dasharray="{circ:.2f}" stroke-dashoffset="0"/>
                  </svg>
                  <div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;">
                    <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:78px;color:#F4F4F2;letter-spacing:-0.02em;">10:00</div>
                    <div style="font-family:'JetBrains Mono',monospace;font-size:16px;color:#38BDF8;letter-spacing:0.16em;">ONE SHORT WINDOW</div>
                  </div>
                </div>
                <div style="display:flex;flex-direction:column;gap:22px;width:620px;">
                  <div id="m8-o1" style="padding:26px 32px;border-radius:18px;background:#181A21;border:1px solid rgba(56,189,248,0.40);font-family:Inter,sans-serif;font-weight:700;font-size:30px;color:#F4F4F2;opacity:0;">1. Fix the real mistake now</div>
                  <div id="m8-o2" style="padding:26px 32px;border-radius:18px;background:#181A21;border:1px solid rgba(56,189,248,0.40);font-family:Inter,sans-serif;font-weight:700;font-size:30px;color:#F4F4F2;opacity:0;">2. Or write 1 clear lesson</div>
                  <div id="m8-park" style="padding:28px 34px;border-radius:18px;background:#FEF08A;color:#111216;font-family:Inter,sans-serif;font-weight:700;font-size:30px;box-shadow:0 24px 60px rgba(0,0,0,0.50);opacity:0;">
                    <div style="font-family:'JetBrains Mono',monospace;font-size:14px;letter-spacing:0.14em;color:#713F12;margin-bottom:6px;">PARKED · CLOSE LAPTOP</div>
                    Next step tomorrow at 9 a.m.
                  </div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m8-o1",{{x:28,opacity:0}},{{x:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t0+0.35:.3f});')
            tl.append(f'tl.fromTo("#m8-o2",{{x:28,opacity:0}},{{x:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t0+0.85:.3f});')
            tl.append(f'tl.to("#m8-ring",{{strokeDashoffset:{circ*0.92:.2f},duration:{max(1.5, t_pk - t_tm):.3f},ease:"none"}},{t_tm:.3f});')
            tl.append(f'tl.fromTo("#m8-park",{{y:28,scale:0.94,opacity:0}},{{y:0,scale:1,opacity:1,duration:0.48,ease:"back.out(1.4)",immediateRender:false}},{t_pk:.3f});')
            sfx_cues.append({"t": t_tm, "file": "dial_tick.wav", "gain": 0.16})
            sfx_cues.append({"t": t_pk, "file": "pop.wav", "gain": 0.20})

        elif kind == "m9_chat":
            t_ask = max(t0 + 1.0, min(t1 - 2.2, pl["t_ask"]))
            t_ans = max(t_ask + 1.0, min(t1 - 1.0, pl["t_ans"]))
            t_tr = max(t_ans + 0.5, min(t1 - 0.5, pl["t_trade"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;top:52px;left:50%;transform:translateX(-50%);font-family:'JetBrains Mono',monospace;font-size:19px;letter-spacing:0.18em;color:#38BDF8;background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.40);padding:9px 26px;border-radius:999px;">FIX 03 · ASK ONE PLAIN QUESTION</div>
              <div style="position:absolute;left:310px;right:310px;top:150px;background:#161922;border:1px solid rgba(255,255,255,0.10);border-radius:26px;padding:44px 52px;box-shadow:0 36px 90px rgba(0,0,0,0.60);display:flex;flex-direction:column;gap:24px;">
                <div id="m9-c1" style="align-self:flex-start;max-width:680px;padding:22px 28px;border-radius:20px 20px 20px 6px;background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.45);opacity:0;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:14px;color:#FCA5A5;margin-bottom:6px;">VAGUE COMMENT</div>
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:28px;color:#F4F4F2;">“Not quite working. Feels off.”</div>
                </div>
                <div id="m9-c2" style="align-self:flex-end;max-width:780px;padding:22px 28px;border-radius:20px 20px 6px 20px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.55);opacity:0;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:14px;color:#7DD3FC;margin-bottom:6px;">YOU · CALM &amp; PLAIN</div>
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:27px;color:#F4F4F2;">“Got it. Which specific part felt off so I can fix the right thing?”</div>
                </div>
                <div id="m9-c3" style="align-self:flex-start;max-width:740px;padding:22px 28px;border-radius:20px 20px 20px 6px;background:rgba(34,197,94,0.14);border:1px solid rgba(34,197,94,0.48);opacity:0;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:14px;color:#86EFAC;margin-bottom:6px;">ACTUAL REPLY · 30 SECONDS LATER</div>
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:27px;color:#F4F4F2;">“Just update one number on slide four — section was a bit long.”</div>
                </div>
                <div id="m9-pill" style="align-self:center;margin-top:8px;padding:12px 30px;border-radius:999px;background:#0F172A;border:1px solid #38BDF8;font-family:'JetBrains Mono',monospace;font-size:20px;color:#F4F4F2;opacity:0;">
                  <span style="color:#FCA5A5;text-decoration:line-through;">2 DAYS OF STRESS</span> &nbsp;→&nbsp; <span style="color:#4ADE80;">30-SECOND ANSWER</span>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m9-c1",{{x:-30,opacity:0}},{{x:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t0+0.20:.3f});')
            tl.append(f'tl.fromTo("#m9-c2",{{x:30,opacity:0}},{{x:0,opacity:1,duration:0.45,ease:"expo.out",immediateRender:false}},{t_ask:.3f});')
            tl.append(f'tl.fromTo("#m9-c3",{{x:-30,opacity:0}},{{x:0,opacity:1,duration:0.45,ease:"expo.out",immediateRender:false}},{t_ans:.3f});')
            tl.append(f'tl.fromTo("#m9-pill",{{y:18,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"back.out(1.5)",immediateRender:false}},{t_tr:.3f});')
            sfx_cues.append({"t": t_ask, "file": "ping.wav", "gain": 0.16})
            sfx_cues.append({"t": t_ans, "file": "chime_soft.wav", "gain": 0.18})

        elif kind == "m10_recap":
            rows = [
                ("m10-1", "01", "Put the exact words on paper", t0 + 0.15),
                ("m10-2", "02", "Give it ten minutes, park for tomorrow", max(t0 + 1.0, pl["t_s2"])),
                ("m10-3", "03", "Ask one plain question instead of guessing", max(t0 + 1.8, pl["t_s3"])),
            ]
            r_html = "".join(
                f'<div id="{rid}" style="display:flex;align-items:center;gap:30px;padding:30px 42px;border-radius:20px;background:#181A21;border:1px solid rgba(56,189,248,0.45);opacity:0;">'
                f'<div style="font-family:\'JetBrains Mono\',monospace;font-size:34px;color:#38BDF8;font-weight:500;">{num}</div>'
                f'<div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:38px;color:#F4F4F2;">{esc(txt)}</div>'
                f'</div>'
                for rid, num, txt, _ in rows
            )
            scene_divs.append(f'''
            <div id="{bid}" class="scene mg-dark">
              <div class="mg-grid"></div>
              <div style="position:absolute;left:280px;right:280px;top:215px;display:flex;flex-direction:column;gap:24px;">{r_html}</div>
            </div>''')
            for rid, _, _, rt in rows:
                tl.append(f'tl.fromTo("#{rid}",{{x:-34,opacity:0}},{{x:0,opacity:1,duration:0.45,ease:"expo.out",immediateRender:false}},{rt:.3f});')
                sfx_cues.append({"t": rt, "file": "pop.wav", "gain": 0.14})

        elif kind == "m11_outro":
            hide_caps.append((t0, total_dur + 1.0))
            scene_divs.append(f'<div id="{bid}" class="scene yt-white-bg">{build_white_yt_card_html("m11", next_card=True)}</div>')
            add_white_yt_tweens(tl, "m11", t0, dur, has_next=True)
            sfx_cues.append({"t": t0 + 0.05, "file": "whoosh.wav", "gain": 0.13})
            sfx_cues.append({"t": t0 + min(2.05, dur * 0.42) + 0.08, "file": "pop.wav", "gain": 0.22})
            sfx_cues.append({"t": t0 + min(2.05, dur * 0.42) + 0.25, "file": "ding.wav", "gain": 0.22})

    # Write scenes.html
    scenes_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: 1920px; height: 1080px; overflow: hidden; background: #111216; }}
  #scenes-root {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: #111216; }}
  .scene {{ position: absolute; inset: 0; width: 1920px; height: 1080px; display: none; opacity: 0; overflow: hidden; }}
  .mg-dark {{ background: linear-gradient(180deg, #171D2B 0%, #0E1016 58%, #090A0E 100%); }}
  .yt-white-bg {{ background: #FFFFFF; }}
  .mg-grid {{
    position: absolute; inset: 0;
    background-image: linear-gradient(rgba(255,255,255,0.03) 1px, transparent 1px),
                      linear-gradient(90deg, rgba(255,255,255,0.03) 1px, transparent 1px);
    background-size: 64px 64px;
  }}
  .broll-frame {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: #0E1016; }}
  .broll-img {{ position: absolute; inset: 0; width: 1920px; height: 1080px; object-fit: cover; transform-origin: center center; }}
  .broll-vig {{ position: absolute; inset: 0; pointer-events: none; }}
  .hud-tl {{
    position: absolute; top: 54px; left: 60px; padding: 12px 26px;
    border-radius: 999px; background: rgba(12,15,22,0.84);
    border: 1px solid rgba(56,189,248,0.48); color: #F4F4F2;
    font-family: 'JetBrains Mono', monospace; font-weight: 500; font-size: 18px; letter-spacing: 0.14em;
  }}
</style>
</head>
<body>
<div id="scenes-root" data-composition-id="scenes" data-start="0" data-duration="{total_dur:.3f}" data-width="1920" data-height="1080">
  {"".join(scene_divs)}
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  var tl = gsap.timeline({{ paused: true }});
  {chr(10).join(tl)}
  tl.set({{}}, {{}}, {total_dur:.3f});
  window.__timelines["scenes"] = tl;
</script>
</body>
</html>"""
    (COMP / "scenes.html").write_text(scenes_html, encoding="utf-8")

    # Log exact timeline & HARD-ASSERT critical beats aren't drifted!
    tl_lines = [f"{b['id']:16s} | {b['s']:6.2f}s -> {b['e']:6.2f}s ({b['e']-b['s']:5.2f}s) | {b['kind']}" for b in expanded]
    (V / "scene_timeline.txt").write_text("\n".join(tl_lines) + "\n", encoding="utf-8")
    print("=== Scene Timeline (Hard-checked) ===", flush=True)
    for ln in tl_lines:
        print(" ", ln, flush=True)
    m1_end = next(b["e"] for b in expanded if b["id"] == "m1_inbox")
    if m1_end > 28.0:
        raise RuntimeError(f"HARD ASSERT FAIL: m1_inbox ended too late ({m1_end:.2f}s > 28s)!")
    m4_s = next(b["s"] for b in expanded if b["id"] == "m4_paper")
    if not (85.0 <= m4_s <= 170.0):
        raise RuntimeError(f"HARD ASSERT FAIL: m4_paper out of range ({m4_s:.2f}s)!")

    # Build PIL-verified verbatim lower bold captions
    build_captions(words, hide_caps, total_dur)

    # Save 16 exact storyboard target frames for the mandatory GitHub approval gate!
    sb_picks: list[dict] = []
    key_specs = [
        ("m1_inbox", "abs", min(max(2.6, t_tuesday - 0.55), 10.0), "M1 · 9 Good Pings"),
        ("m1_inbox", "abs", min(t_tuesday + 1.5, m1_end - 0.5), "M1 · 1 Bad Note"),
        ("b_read4", "frac", 0.50, "B · Tuesday 4:15 PM"),
        ("m2_sub_hook", "frac", 0.72, "M2 · White Subscribe"),
        ("b_fridin", "frac", 0.50, "B · Friday Dinner"),
        ("m3_weather", "frac", 0.78, "M3 · Weather vs Camp"),
        ("m4_paper", "frac", 0.78, "M4 · Baumeister 2001"),
        ("m5_alarm", "frac", 0.80, "M5 · Threat Alarm"),
        ("m6_career", "frac", 0.82, "M6 · Career Shrink"),
        ("b_rent", "frac", 0.65, "P · Don't Pay Rent"),
        ("m7_split", "frac", 0.82, "M7 · Fact vs Story"),
        ("m8_timer", "frac", 0.82, "M8 · 10-Min Rule"),
        ("b_close_lap", "frac", 0.50, "B · Laptop Closed"),
        ("m9_chat", "frac", 0.85, "M9 · Plain Question"),
        ("m10_recap", "frac", 0.85, "M10 · 3-Step Recap"),
        ("m11_outro", "frac", 0.70, "M11 · White Outro"),
    ]
    for kid, mode, val, lbl in key_specs:
        match = next((b for b in expanded if b["id"] == kid or b["id"] == f"{kid}_0"), None)
        if not match:
            continue
        ts = float(val) if mode == "abs" else (match["s"] + (match["e"] - match["s"]) * float(val))
        ts = round(min(total_dur - 0.25, max(0.15, ts)), 2)
        words_near = " ".join(w["w"] for w in words if ts - 0.8 <= w["s"] <= ts + 2.2)[:48]
        sb_picks.append({"id": kid, "label": lbl, "t": ts, "words": words_near})
    (V / "storyboard_picks.json").write_text(json.dumps(sb_picks, indent=2), encoding="utf-8")

    # Write root index.html
    index_html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=1920, height=1080" />
    <script src="assets/gsap.min.js"></script>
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
    <div id="main" data-composition-id="main" data-start="0" data-duration="{total_dur:.3f}" data-width="1920" data-height="1080">
      <div id="scenes-host" class="clip" data-composition-src="compositions/scenes.html" data-composition-id="scenes" data-start="0" data-duration="{total_dur:.3f}" data-track-index="1" data-track-kind="graphics" style="z-index:1"></div>
      <div id="captions-host" class="clip" data-composition-src="compositions/captions.html" data-composition-id="captions" data-start="0" data-duration="{total_dur:.3f}" data-track-index="2" data-track-kind="captions" style="z-index:10"></div>
    </div>
    <script>window.__timelines=window.__timelines||{{}};var _mt=gsap.timeline({{paused:true}});_mt.set({{}},{{}},{total_dur:.3f});window.__timelines["main"]=_mt;</script>
  </body>
</html>"""
    (PROJ / "index.html").write_text(index_html, encoding="utf-8")

    return total_dur, sfx_cues


def build_captions(words: list[dict], hide_caps: list[tuple[float, float]], total_dur: float) -> None:
    font = ImageFont.truetype(str(ASSETS / "fonts" / "Montserrat_900.ttf"), 54)

    def hidden(t: float) -> bool:
        return any(a <= t <= b for a, b in hide_caps)

    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if hidden((w["s"] + w["e"]) * 0.5):
            if cur:
                chunks.append(cur)
                cur = []
            continue
        txt_try = " ".join([x["w"] for x in cur] + [w["w"]]).upper()
        gap = (w["s"] - cur[-1]["e"]) if cur else 0.0
        px = font.getlength(txt_try) + max(0, len(cur)) * 16
        if cur and (len(cur) >= 5 or len(txt_try) > 32 or px > 1580 or gap > 0.55):
            chunks.append(cur)
            cur = [w]
        else:
            cur.append(w)
        if cur and cur[-1]["w"].endswith((".", "?", "!")):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)

    divs: list[str] = []
    ctl: list[str] = []
    for ci, ch in enumerate(chunks):
        t_in = ch[0]["s"]
        t_out = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else min(total_dur, ch[-1]["e"] + 0.35)
        t_out = min(t_out, ch[-1]["e"] + 0.45)
        if t_out <= t_in:
            t_out = t_in + 0.12
        spans = "".join(f'<span id="cw-{ci}-{wi}" class="cw">{esc(x["w"].upper())}</span>' for wi, x in enumerate(ch))
        divs.append(f'<div id="cap-{ci}" class="cap-line">{spans}</div>')
        ctl.append(f'tl.set("#cap-{ci}",{{display:"flex",opacity:1}},{t_in:.3f});')
        for wi, x in enumerate(ch):
            ctl.append(f'tl.set("#cw-{ci}-{wi}",{{color:"#38BDF8",textShadow:"0 0 26px rgba(56,189,248,0.65), 0 4px 18px rgba(0,0,0,0.95)"}},{x["s"]:.3f});')
            ctl.append(f'tl.set("#cw-{ci}-{wi}",{{color:"#F4F4F2",textShadow:"0 4px 18px rgba(0,0,0,0.95), 0 1px 4px rgba(0,0,0,0.9)"}},{max(x["s"]+0.08, x["e"]):.3f});')
        ctl.append(f'tl.set("#cap-{ci}",{{display:"none",opacity:0}},{t_out:.3f});')

    caps_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: 1920px; height: 1080px; overflow: hidden; background: transparent; }}
  #caps-root {{ position: relative; width: 1920px; height: 1080px; }}
  .cap-line {{
    position: absolute; left: 90px; right: 90px; top: 862px;
    display: none; opacity: 0; align-items: center; justify-content: center;
    gap: 16px; flex-wrap: nowrap; white-space: nowrap;
  }}
  .cw {{
    font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 54px;
    letter-spacing: -0.015em; line-height: 1.08; color: #F4F4F2;
    text-shadow: 0 4px 18px rgba(0,0,0,0.95), 0 1px 4px rgba(0,0,0,0.9);
    -webkit-text-stroke: 2px rgba(10,12,18,0.55); paint-order: stroke fill;
  }}
</style>
</head>
<body>
<div id="caps-root" data-composition-id="captions" data-start="0" data-duration="{total_dur:.3f}" data-width="1920" data-height="1080">
  {"".join(divs)}
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  var tl = gsap.timeline({{ paused: true }});
  {chr(10).join(ctl)}
  tl.set({{}}, {{}}, {total_dur:.3f});
  window.__timelines["captions"] = tl;
</script>
</body>
</html>"""
    (COMP / "captions.html").write_text(caps_html, encoding="utf-8")
    print(f"  Captions built: {len(chunks)} PIL-verified chunks (<=5w, <=32c, <=1580px)", flush=True)


# ---------------------------------------------------------------------------
# 6. BROADCAST AUDIO MIX (Voice + Fresh "Blue Paint" Music + SFX)
# ---------------------------------------------------------------------------
def load_stereo(p: pathlib.Path) -> np.ndarray:
    tmp = AB / f"_tmp_{p.stem}.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(p), "-ar", str(SR), "-ac", "2", str(tmp)], check=True)
    data, _ = sf.read(str(tmp), dtype="float32", always_2d=True)
    tmp.unlink(missing_ok=True)
    return data[:, :2]


def mix_audio(total_dur: float, sfx_cues: list[dict]) -> None:
    AB.mkdir(parents=True, exist_ok=True)
    print("=== Step 5: Mixing broadcast audio (am_michael + Blue Paint music + SFX -> -14 LUFS) ===", flush=True)
    voice_master = AB / "voice_master.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(AD / "voice_tight.wav"), "-af", "loudnorm=I=-15:TP=-1.8:LRA=7.5,aresample=48000", "-ar", str(SR), "-ac", "2", str(voice_master)])
    voice = load_stereo(voice_master)
    n_total = int(round(total_dur * SR))
    voice_pad = np.zeros((n_total, 2), dtype=np.float32)
    n_v = min(len(voice), n_total)
    voice_pad[:n_v] = voice[:n_v]

    # Fresh unused track: Kevin MacLeod - "Blue Paint" (CC BY 4.0)
    music_src = load_stereo(ASSETS / "music" / "incompetech_blue_paint.mp3")
    xf = int(4.5 * SR)
    loop_seg = music_src[int(8 * SR):] if len(music_src) > int(12 * SR) else music_src
    music = music_src.copy()
    while len(music) < n_total:
        t = np.linspace(0, np.pi / 2, xf, dtype=np.float32)[:, None]
        blend = music[-xf:] * np.cos(t) + loop_seg[:xf] * np.sin(t)
        music = np.vstack([music[:-xf], blend, loop_seg[xf:]])
    music = music[:n_total]

    # Smooth sidechain speech ducking (~-19 dB under voice, swells in outro/pauses)
    mono_v = np.abs(voice_pad).mean(axis=1)
    k = int(SR * 0.06)
    env = np.convolve(mono_v, np.ones(k, dtype=np.float32) / k, mode="same")
    step = 480
    env_ds = env[::step]
    sm = np.zeros_like(env_ds)
    st = 0.0
    for i, x in enumerate(env_ds):
        act = 1.0 if x > 0.015 else 0.0
        st += (act - st) * (0.25 if act > st else 0.035)
        sm[i] = st
    duck = np.interp(np.arange(n_total), np.arange(len(sm)) * step, sm).astype(np.float32)
    rms = float(np.sqrt(np.mean(music ** 2)) + 1e-9)
    music = music * (10 ** (-19.0 / 20.0) / rms)
    gain = 0.28 * (1.0 - duck) + 0.145 * duck
    t_arr = np.arange(n_total) / SR
    fade_in = np.minimum(1.0, t_arr / 0.8)
    v_end = n_v / SR
    outro_swell = np.clip((t_arr - (v_end - 0.8)) / 1.8, 0.0, 1.0)
    fade_out = np.clip((total_dur - t_arr) / 2.6, 0.0, 1.0) ** 1.3
    music_bed = (music * (gain * (1.0 + 1.05 * outro_swell) * fade_in * fade_out)[:, None]).astype(np.float32)

    sfx_bus = np.zeros((n_total, 2), dtype=np.float32)
    last_t = -10.0
    cache: dict[str, np.ndarray] = {}
    used = 0
    for c in sorted(sfx_cues, key=lambda x: x["t"]):
        tc = float(c["t"])
        if tc < 0 or tc >= total_dur - 0.15 or (tc - last_t) < 0.35:
            continue
        fp = ASSETS / "sfx" / c["file"]
        if not fp.exists():
            continue
        if c["file"] not in cache:
            cache[c["file"]] = load_stereo(fp)
        clip = cache[c["file"]] * float(c.get("gain", 0.16))
        idx = int(round(tc * SR))
        end = min(n_total, idx + len(clip))
        sfx_bus[idx:end] += clip[:end - idx]
        last_t = tc
        used += 1

    pre = AB / "mix_pre.wav"
    sf.write(str(pre), voice_pad + music_bed + sfx_bus, SR, subtype="FLOAT")
    final_wav = AB / "final_master.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(pre), "-af", "loudnorm=I=-14:TP=-1.5:LRA=7.5,aresample=48000", "-ar", str(SR), "-ac", "2", str(final_wav)])
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(final_wav), "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2", str(AB / "final_master.m4a")])
    pre.unlink(missing_ok=True)
    print(f"  Audio mixed OK | {total_dur:.2f}s | {used} SFX cues placed", flush=True)


# ---------------------------------------------------------------------------
# 7. META, SHORTS, UPLOAD PACK
# ---------------------------------------------------------------------------
def write_metadata(manifest: dict, total_dur: float, script_text: str) -> None:
    n_parts = 6
    step = total_dur / n_parts
    parts = [{"index": i, "start": round(i * step, 3), "end": round((i + 1) * step if i < n_parts - 1 else total_dur, 3)} for i in range(n_parts)]
    meta = {
        "title": manifest["title"],
        "slug": manifest["slug"],
        "mp4_name": f"{manifest['slug']}.mp4",
        "duration_sec": round(total_dur, 3),
        "words": len(script_text.split()),
        "parts": parts,
    }
    (V / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    (V / "shorts.md").write_text(
        "# 3 Ready-to-Cut Shorts\n\n"
        "1. **Hook Short (0:00–0:48):** \"Nine good messages vanish after one blunt line on Tuesday.\"\n"
        "2. **Science Short (~2:05–2:55):** \"Baumeister et al. (2001): Bad Is Stronger Than Good — why office Slack triggers the berry-vs-threat alarm.\"\n"
        "3. **Tactical Fix Short (~5:15–6:05):** \"Ask one plain question instead of guessing for 3 days.\"\n",
        encoding="utf-8",
    )

    (V / "YOUTUBE_UPLOAD.txt").write_text(
        f"TITLE:\n{manifest['title']}\n\n"
        "THUMBNAIL TEXT: STILL STUCK\n\n"
        "DESCRIPTION:\n"
        "You get nine good messages at work this week — and then one blunt line ruins your whole evening.\n"
        "It isn't weakness. Based on psychologist Roy Baumeister and his team's 2001 paper, "
        "\"Bad Is Stronger Than Good,\" Review of General Psychology (Vol. 5, No. 4), negative feedback hits harder and "
        "lasts longer than positive feedback of the same size.\n\n"
        "In this guide, you get three simple fixes you can use today:\n"
        "1. Separate the exact words from the story your head added.\n"
        "2. Use the 10-minute fix-or-park rule.\n"
        "3. Ask one plain clarifying question instead of guessing.\n\n"
        "Music Credit (CC BY 4.0):\n"
        "\"Blue Paint\" Kevin MacLeod (incompetech.com)\n"
        "Licensed under Creative Commons: By Attribution 4.0 License\n"
        "http://creativecommons.org/licenses/by/4.0/\n",
        encoding="utf-8",
    )


def make_local_storyboard() -> None:
    """Capture 16 crisp labeled single-frame previews via HyperFrames draft still (lightweight — NO full render!)."""
    hf_bin = find_hf_bin()
    sb_dir = V / "storyboard"
    fr_dir = sb_dir / "frames"
    fr_dir.mkdir(parents=True, exist_ok=True)
    picks = json.loads((V / "storyboard_picks.json").read_text(encoding="utf-8"))
    font_hdr = ImageFont.truetype(str(ASSETS / "fonts" / "JetBrains_Mono_500.ttf"), 20)
    font_sub = ImageFont.truetype(str(ASSETS / "fonts" / "Inter_600.ttf"), 17)
    tiles = []
    print(f"=== Step 6: Capturing {len(picks)} local storyboard stills (lightweight, NO full MP4 render) ===", flush=True)
    for idx, pk in enumerate(picks):
        t0 = float(pk["t"])
        t1 = round(t0 + 0.16, 3)
        clip_mp4 = fr_dir / f"f_{idx:02d}.mp4"
        png = fr_dir / f"f_{idx:02d}.png"
        run_cmd([hf_bin, "render", str(PROJ), "--fps", "25", "--sdr", "-q", "draft", "--start", str(t0), "--end", str(t1), "-o", str(clip_mp4)])
        run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(clip_mp4), "-frames:v", "1", str(png)])
        clip_mp4.unlink(missing_ok=True)
        im = Image.open(png).convert("RGB").resize((640, 360), Image.Resampling.LANCZOS)
        card = Image.new("RGB", (640, 424), (17, 18, 22))
        card.paste(im, (0, 0))
        d = ImageDraw.Draw(card)
        mm, ss = int(t0 // 60), int(t0 % 60)
        d.text((12, 367), f"{idx+1:02d}. {pk['label']}  ({mm}:{ss:02d})", font=font_hdr, fill=(56, 189, 248))
        d.text((12, 394), pk.get("words", "")[:58], font=font_sub, fill=(220, 224, 232))
        tiles.append(card)
        print(f"  [{idx+1:02d}/{len(picks):02d}] {pk['label']} @ {t0:.2f}s", flush=True)
    for sheet_i in range(0, len(tiles), 8):
        group = tiles[sheet_i:sheet_i + 8]
        sheet = Image.new("RGB", (640 * 4 + 30, 424 * 2 + 24), (10, 11, 15))
        for k, card in enumerate(group):
            col, row = k % 4, k // 4
            sheet.paste(card, (6 + col * 646, 6 + row * 432))
        out_p = sb_dir / f"storyboard_{(sheet_i // 8) + 1}.jpg"
        sheet.save(out_p, "JPEG", quality=92, optimize=True)
        print(f"  Saved {out_p}", flush=True)


def main() -> None:
    load_env()
    do_sb = "--storyboard" in sys.argv
    manifest = json.loads(PROMPTS_P.read_text(encoding="utf-8"))
    script_text = SCRIPT_P.read_text(encoding="utf-8").strip()
    if (AD / "voice_tight.wav").exists() and (AD / "words_tight.json").exists() and "--reuse-voice" in sys.argv:
        voice_dur = probe_dur(AD / "voice_tight.wav")
        print(f"Reusing existing local voice_tight.wav ({voice_dur:.2f}s)", flush=True)
    else:
        voice_dur = build_voice(script_text)
    words = load_words()
    if len(words) < 100:
        raise RuntimeError(f"Too few transcribed words ({len(words)}); aborting.")
    generate_images(manifest)
    print("=== Step 4: Building bespoke HyperFrames project ===", flush=True)
    total_dur, sfx_cues = build_project(manifest, words, voice_dur)
    mix_audio(total_dur, sfx_cues)
    write_metadata(manifest, total_dur, script_text)
    if do_sb:
        make_local_storyboard()
    print(f"PREP READY: {total_dur:.2f}s ({total_dur/60:.2f} min) | 6 parallel render slices ready for GitHub!", flush=True)


if __name__ == "__main__":
    main()
