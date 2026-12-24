"""v5 FRIEND-TO-FRIEND EDIT for 'Why One Bad Comment Ruins Your Day'.
Dr tahira Rubab (@Psychology-dr-tahira · Everyday Psychology)

Locked specs:
  - Script: V3 approved ultra-simple, warm friend-to-friend talk (ZERO research, ZERO video-script clichés).
  - Voice: Microsoft Edge Neural 'en-US-AndrewMultilingualNeural' (Selected Sample 01 Andrew),
    synthesized sentence-by-sentence with natural human pacing & breath gaps, subtle -64 dB studio floor,
    close-mic warm EQ, -14.0 LUFS, per-chunk Whisper forced alignment onto verbatim script tokens.
  - Captions: Exact classic channel style (#F4F4F2 text, #38BDF8 active spoken word cyan glow,
    Montserrat Black 900, 56px, uppercase, top: 862px, <= 5 words, soft bottom scrim).
    Hidden cleanly on inbox/chat/YT screens and short headline punches so text never collides.
  - Channel screens: Exact replica overlay directly on creator's real uploaded YouTube screenshot
    ('yt_viewport.jpg' cropped Chrome/taskbar-free), animating exact live 31 -> 32 subs + Subscribe click.
  - Music: 'Inspired' (Kevin MacLeod, CC BY 4.0) — warm upbeat human vibe, low-passed 4.2 kHz,
    mixed -31 dB under active speech (-23 dB in pauses/outro).
"""
from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import difflib
import html as H
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import time
import urllib.request

import edge_tts
import numpy as np
import soundfile as sf
from PIL import Image, ImageFont, ImageOps

V = pathlib.Path(__file__).resolve().parent
ASSETS = V / "assets"
SCRIPT_P = V / "script.txt"
PROMPTS_TXT = V / "prompts_only.txt"
AD = V / "audio"
AB = V / "audio_build"
PROJ = V / "project"
COMP = PROJ / "compositions"

SR = 48000
VOICE_ID = "en-US-AndrewMultilingualNeural"
VOICE_FALLBACK = "en-US-AndrewNeural"
MAX_HOLD = 3.75
TITLE = "Why One Bad Comment Ruins Your Day"
SLUG = "bad-comment-ruins-day"

_NUM_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "twenty": "20", "thirty": "30",
}


def esc(s: str) -> str:
    return H.escape(str(s), quote=True)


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


def prepare_tts_text(text: str) -> str:
    ones = {"0": "", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine"}
    teens = {"10": "ten", "11": "eleven", "12": "twelve", "13": "thirteen", "14": "fourteen", "15": "fifteen", "16": "sixteen", "17": "seventeen", "18": "eighteen", "19": "nineteen"}
    tens = {"2": "twenty", "3": "thirty", "4": "forty", "5": "fifty", "6": "sixty", "7": "seventy", "8": "eighty", "9": "ninety"}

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
            return f"twenty {tens.get(lo[0], '')}" + (f" {ones[lo[1]]}" if lo[1] != "0" else "")
        return y

    return re.sub(r"\b(?:19|20)\d{2}\b", _yr, text)


def split_sentences_for_tts(para: str) -> list[tuple[str, int]]:
    """Split a paragraph into crisp conversational beats + subtle rate offset (%) so Andrew breathes naturally."""
    # Split cleanly after ., ?, ! (including closing quotes like 'Fine."')
    raw_parts = re.split(r'(?<=[.!?])\s+(?=[A-Z"\'])|(?<=[.!?]")\s+(?=[A-Z"\'])', para.strip())
    beats: list[tuple[str, int]] = []
    buf = ""
    for part in raw_parts:
        p = part.strip()
        if not p:
            continue
        # Merge super tiny quote openers so TTS keeps natural intonation, keep standalone reactions like "Crazy, right?"
        if buf and len(buf.split()) < 4 and not buf.endswith("?"):
            buf = f"{buf} {p}"
        else:
            if buf:
                beats.append((buf, 0))
            buf = p
    if buf:
        beats.append((buf, 0))

    styled: list[tuple[str, int]] = []
    for sent, _ in beats:
        low = sent.lower()
        if any(k in low for k in ("please don't", "nothing is wrong", "you are not weak", "whole day is gone", "doing great", "stay with me", "not going to tell you")):
            rate = -2
        elif "?" in sent or "!" in sent or len(sent.split()) <= 6:
            rate = +4
        else:
            rate = +1
        styled.append((sent, rate))
    return styled


def trim_clip(wav_path: pathlib.Path) -> np.ndarray:
    data, sr = sf.read(wav_path, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    amp = np.abs(data)
    idx = np.where(amp > 0.004)[0]
    if len(idx) == 0:
        return data
    pad = int(0.018 * sr)
    s0 = max(0, int(idx[0]) - pad)
    s1 = min(len(data), int(idx[-1]) + pad)
    clip = data[s0:s1].copy()
    fade = min(int(0.008 * sr), len(clip) // 4)
    if fade > 1:
        ramp = np.linspace(0.0, 1.0, fade, dtype="float32")
        clip[:fade] *= ramp
        clip[-fade:] *= ramp[::-1]
    return clip


async def synth_all_sentences(items: list[tuple[int, int, str, int]], cdir: pathlib.Path) -> dict[tuple[int, int], pathlib.Path]:
    try:
        avail = {v["ShortName"] for v in await edge_tts.list_voices()}
    except Exception:
        avail = set()
    voice = VOICE_ID if (not avail or VOICE_ID in avail) else VOICE_FALLBACK
    print(f"  Using Edge Neural voice: {voice} ({len(items)} sentences)", flush=True)

    sem = asyncio.Semaphore(2)
    results: dict[tuple[int, int], pathlib.Path] = {}

    async def _one(pi: int, si: int, text: str, rate_pct: int) -> None:
        mp3_p = cdir / f"s_{pi:02d}_{si:02d}.mp3"
        wav_p = cdir / f"s_{pi:02d}_{si:02d}.wav"
        rate_str = f"+{rate_pct}%" if rate_pct >= 0 else f"{rate_pct}%"
        tts_txt = prepare_tts_text(text)
        async with sem:
            for att in range(5):
                try:
                    comm = edge_tts.Communicate(text=tts_txt, voice=voice, rate=rate_str)
                    await comm.save(str(mp3_p))
                    break
                except Exception as exc:
                    if att == 4:
                        raise
                    print(f"    retry p{pi}s{si} ({att+1}): {exc}", flush=True)
                    await asyncio.sleep(1.5 * (att + 1))
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(mp3_p), "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(wav_p)],
            check=True,
        )
        results[(pi, si)] = wav_p

    await asyncio.gather(*[_one(pi, si, txt, rt) for pi, si, txt, rt in items])
    return results


# ---------------------------------------------------------------------------
# 0. GENERATE 40 REAL 16:9 FLUX IMAGES VIA CLOUDFLARE (WITH STAGED HD FALLBACK)
# ---------------------------------------------------------------------------
FALLBACK_MAP = {
    1: "s_01", 2: "i_05", 3: "i_02", 4: "s_03", 5: "i_24",
    6: "i_37", 7: "i_43", 8: "i_03", 9: "i_26", 10: "i_22",
    11: "i_47", 12: "s_02", 13: "i_29", 14: "f_24", 15: "s_06",
    16: "s_04", 17: "i_21", 18: "s_19", 19: "i_04", 20: "i_23",
    21: "i_20", 22: "i_07", 23: "i_33", 24: "s_20", 25: "i_49",
    26: "i_41", 27: "i_40", 28: "s_11", 29: "s_12", 30: "i_48",
    31: "s_15", 32: "s_16", 33: "s_14", 34: "i_39", 35: "f_33",
    36: "s_07", 37: "s_17", 38: "i_42", 39: "s_05", 40: "i_50",
}


def parse_prompts_only() -> list[tuple[int, str]]:
    if not PROMPTS_TXT.exists():
        return []
    raw = PROMPTS_TXT.read_text(encoding="utf-8").strip()
    blocks = [b.strip() for b in re.split(r"\n{2,}", raw) if b.strip()]
    out: list[tuple[int, str]] = []
    for blk in blocks:
        lines = [l.strip() for l in blk.splitlines() if l.strip()]
        if len(lines) >= 2 and re.match(r"^\d{1,2}\.$", lines[0]):
            out.append((int(lines[0].rstrip(".")), " ".join(lines[1:])))
    return out


def generate_flux_images() -> None:
    img_dir = PROJ / "assets" / "img"
    img_dir.mkdir(parents=True, exist_ok=True)
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    prompts = parse_prompts_only()
    cf_alive = bool(acc and tok)
    if cf_alive and prompts:
        # Quick 1-shot probe so 429 doesn't waste 40x retries
        try:
            url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
            req = urllib.request.Request(
                url,
                data=json.dumps({"prompt": prompts[0][1], "steps": 4}).encode("utf-8"),
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                raw = resp.read()
            j = json.loads(raw.decode("utf-8"))
            b64 = j.get("result", {}).get("image")
            if b64:
                tmp_p = img_dir / "_tmp_v5_01.bin"
                tmp_p.write_bytes(base64.b64decode(b64))
                with Image.open(tmp_p) as im:
                    ImageOps.fit(im.convert("RGB"), (1920, 1080), method=Image.Resampling.LANCZOS).save(img_dir / "v5_01.jpg", "JPEG", quality=92, optimize=True)
                tmp_p.unlink(missing_ok=True)
        except Exception as exc:
            print(f"  [FLUX probe -> using 40 unique staged HD photos] {exc}", flush=True)
            cf_alive = False

    print(f"=== Step 0: Preparing {len(prompts)} 16:9 photos (CF={'ON' if cf_alive else 'HD_STAGED'}) ===", flush=True)

    def _one(idx: int, prompt: str) -> tuple[int, str]:
        dst = img_dir / f"v5_{idx:02d}.jpg"
        if dst.exists() and dst.stat().st_size > 20000:
            return idx, "flux"
        if cf_alive:
            url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
            payload = json.dumps({"prompt": prompt, "steps": 4}).encode("utf-8")
            for att in range(2):
                try:
                    req = urllib.request.Request(
                        url,
                        data=payload,
                        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=55) as resp:
                        raw = resp.read()
                    ct = resp.headers.get("Content-Type", "")
                    if "json" in ct or raw.lstrip().startswith(b"{"):
                        j = json.loads(raw.decode("utf-8"))
                        b64 = j.get("result", {}).get("image")
                        if not b64:
                            raise RuntimeError(f"No image field: {j}")
                        img_bytes = base64.b64decode(b64)
                    else:
                        img_bytes = raw
                    tmp_p = img_dir / f"_tmp_v5_{idx:02d}.bin"
                    tmp_p.write_bytes(img_bytes)
                    with Image.open(tmp_p) as im:
                        ImageOps.fit(im.convert("RGB"), (1920, 1080), method=Image.Resampling.LANCZOS).save(dst, "JPEG", quality=92, optimize=True)
                    tmp_p.unlink(missing_ok=True)
                    if dst.stat().st_size > 15000:
                        return idx, "flux"
                except Exception as exc:
                    if att == 1:
                        print(f"  [FLUX {idx:02d} fallback] {exc}", flush=True)
                    else:
                        time.sleep(1.5)
        fb = img_dir / f"{FALLBACK_MAP.get(idx, 's_01')}.jpg"
        shutil.copy2(fb, dst)
        return idx, "fallback_hd"

    if prompts:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            res = list(ex.map(lambda item: _one(item[0], item[1]), prompts))
        flux_n = sum(1 for _, st in res if st == "flux")
        fb_n = sum(1 for _, st in res if st == "fallback_hd")
        print(f"  Images ready: {flux_n} fresh FLUX + {fb_n} unique HD photos (0 gradients)", flush=True)


# ---------------------------------------------------------------------------
# 1. ANDREW VOICE + PER-PARAGRAPH FORCED-ALIGNED WHISPER
# ---------------------------------------------------------------------------
def build_voice(script_text: str) -> float:
    AD.mkdir(parents=True, exist_ok=True)
    cdir = AD / "chunks"
    cdir.mkdir(parents=True, exist_ok=True)

    paras = [p.strip() for p in re.split(r"\n+", script_text.strip()) if p.strip()]
    # Group paragraphs cleanly into ~70-95 word alignment chunks while keeping sentence-level audio naturalness
    para_groups: list[list[str]] = []
    cur: list[str] = []
    cur_wc = 0
    for p in paras:
        pw = len(p.split())
        if cur and cur_wc + pw > 92:
            para_groups.append(cur)
            cur, cur_wc = [p], pw
        else:
            cur.append(p)
            cur_wc += pw
    if cur:
        para_groups.append(cur)

    # Plan sentence TTS tasks per paragraph
    jobs: list[tuple[int, int, str, int]] = []
    grp_meta: list[tuple[str, list[tuple[int, int, str, float]]]] = []
    p_idx = 0
    for grp in para_groups:
        grp_sentences: list[tuple[int, int, str, float]] = []
        grp_txt = " ".join(grp)
        for pi_in, p in enumerate(grp):
            sents = split_sentences_for_tts(p)
            for si, (stxt, r_pct) in enumerate(sents):
                jobs.append((p_idx, si, stxt, r_pct))
                is_last_sent = (si == len(sents) - 1)
                is_last_para = (pi_in == len(grp) - 1)
                # Natural human pauses: shorter within paragraph, slightly wider on paragraph turn
                if is_last_sent and is_last_para:
                    pause_after = 0.0
                elif is_last_sent:
                    pause_after = 0.42
                elif stxt.endswith("?"):
                    pause_after = 0.28
                else:
                    pause_after = 0.20
                grp_sentences.append((p_idx, si, stxt, pause_after))
            p_idx += 1
        grp_meta.append((grp_txt, grp_sentences))

    print(f"=== Step 1: Edge Andrew TTS ({len(script_text.split())}w -> {len(jobs)} natural beats, {len(grp_meta)} chunks) ===", flush=True)
    wav_map = asyncio.run(synth_all_sentences(jobs, cdir))

    # Assemble each alignment chunk WAV cleanly with close-mic warm polish
    chunk_wavs: list[pathlib.Path] = []
    for gi, (grp_txt, s_list) in enumerate(grp_meta):
        parts: list[np.ndarray] = []
        for pi, si, _, pause_s in s_list:
            parts.append(trim_clip(wav_map[(pi, si)]))
            if pause_s > 0.0:
                parts.append(np.zeros(int(pause_s * SR), dtype="float32"))
        pcm_arr = np.concatenate(parts)
        raw_p = cdir / f"graw_{gi:02d}.wav"
        eq_p = cdir / f"geq_{gi:02d}.wav"
        sf.write(raw_p, np.clip(pcm_arr, -0.99, 0.99), SR, subtype="PCM_16")
        # Gentle close-mic studio warmth before forced alignment & normalization
        af_warm = (
            "highpass=f=75,"
            "equalizer=f=210:t=q:w=1.1:g=2.0,"
            "equalizer=f=3400:t=q:w=1.3:g=1.4,"
            "acompressor=threshold=-20dB:ratio=2.0:attack=15:release=140:makeup=1dB"
        )
        run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(raw_p), "-af", af_warm, "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(eq_p)])
        chunk_wavs.append(eq_p)

    print("=== Step 2: Whisper forced alignment onto exact script tokens ===", flush=True)
    from faster_whisper import WhisperModel
    wm = WhisperModel("small.en", device="cpu", compute_type="int8")

    def _align(raw_words: list[dict], expected_text: str, t0: float, t1: float) -> list[dict]:
        toks = [x for x in expected_text.split() if x.strip()]
        n = len(toks)
        dur = max(0.2, t1 - t0)
        if not raw_words:
            wts = [max(2, len(norm_tok(x))) for x in toks]
            tw = sum(wts)
            acc = t0
            out = []
            for tok, wt in zip(toks, wts):
                wd = dur * (wt / tw)
                out.append({"w": tok, "s": round(acc, 3), "e": round(acc + wd, 3)})
                acc += wd
            return out
        sm = difflib.SequenceMatcher(None, [norm_tok(x) for x in toks], [norm_tok(w["w"]) for w in raw_words], autojunk=False)
        mapped: list[tuple[float, float] | None] = [None] * n
        for a, b, sz in sm.get_matching_blocks():
            for k in range(sz):
                mapped[a + k] = (float(raw_words[b + k]["s"]), float(raw_words[b + k]["e"]))
        i = 0
        while i < n:
            if mapped[i] is not None:
                i += 1
                continue
            j = i
            while j < n and mapped[j] is None:
                j += 1
            lt = mapped[i - 1][1] if i > 0 and mapped[i - 1] is not None else t0
            rt = mapped[j][0] if j < n and mapped[j] is not None else t1
            if rt <= lt:
                rt = min(t1, lt + 0.08 * (j - i))
            span = max(0.05, rt - lt)
            wts = [max(2, len(norm_tok(toks[m]))) for m in range(i, j)]
            tw = sum(wts)
            ct = lt
            for m, wt in zip(range(i, j), wts):
                wd = span * (wt / tw)
                mapped[m] = (ct, ct + wd)
                ct += wd
            i = j
        return [
            {"w": tok, "s": round(max(t0, min(t1 - 0.02, s0)), 3), "e": round(max(s0 + 0.04, min(t1, e0)), 3)}
            for tok, (s0, e0) in zip(toks, mapped)  # type: ignore[misc]
        ]

    tight_segs: list[dict] = []
    join_arrays: list[np.ndarray] = [np.zeros(int(0.18 * SR), dtype="float32")]
    cursor = 0.18

    for gi, ((grp_txt, _), cw_p) in enumerate(zip(grp_meta, chunk_wavs)):
        cdur = probe_dur(cw_p)
        pcm16 = np.frombuffer(
            subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(cw_p), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]),
            np.float32,
        )
        raw_words: list[dict] = []
        exp_wc = len(grp_txt.split())
        for cfg in ({"beam_size": 5, "temperature": 0.0}, {"beam_size": 1, "temperature": 0.0}):
            segs_it, _ = wm.transcribe(pcm16, word_timestamps=True, vad_filter=False, condition_on_previous_text=True, **cfg)
            cand = [{"w": w.word.strip(), "s": cursor + float(w.start), "e": cursor + float(w.end)} for sg in segs_it for w in (sg.words or []) if w.word.strip()]
            if len(cand) > len(raw_words):
                raw_words = cand
            if len(raw_words) >= int(exp_wc * 0.78):
                break
        ch_w = _align(raw_words, grp_txt, cursor, cursor + cdur)
        tight_segs.append({"start": round(cursor, 3), "end": round(cursor + cdur, 3), "text": " ".join(x["w"] for x in ch_w), "words": ch_w})

        arr48, _ = sf.read(cw_p, dtype="float32")
        if arr48.ndim > 1:
            arr48 = arr48.mean(axis=1)
        join_arrays.append(arr48)
        print(f"  [Align {gi+1:02d}/{len(grp_meta):02d}] raw={len(raw_words):3d}/{exp_wc:3d} | {cursor:6.2f}s -> {cursor+cdur:6.2f}s", flush=True)
        cursor += cdur
        if gi < len(grp_meta) - 1:
            gap_s = 0.40
            join_arrays.append(np.zeros(int(gap_s * SR), dtype="float32"))
            cursor += gap_s

    full_raw = np.concatenate(join_arrays)
    rng = np.random.default_rng(42)
    room_floor = rng.normal(0.0, 0.00050, size=len(full_raw)).astype("float32")
    full_with_room = np.clip(full_raw + room_floor, -0.99, 0.99)

    tmp_j = AD / "voice_join.wav"
    tight_wav = AD / "voice_tight.wav"
    sf.write(tmp_j, full_with_room, SR, subtype="PCM_16")
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(tmp_j), "-af", "loudnorm=I=-14.0:TP=-1.5:LRA=8.0", "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(tight_wav)])
    tmp_j.unlink(missing_ok=True)
    (AD / "words_tight.json").write_text(json.dumps(tight_segs, indent=1), encoding="utf-8")
    return probe_dur(tight_wav)


def load_words() -> list[dict]:
    segs = json.loads((AD / "words_tight.json").read_text(encoding="utf-8"))
    raw = [{"w": str(w["w"]).strip(), "s": float(w["s"]), "e": float(w["e"])} for s in segs for w in s.get("words", []) if str(w.get("w", "")).strip()]
    words: list[dict] = []
    i = 0
    while i < len(raw):
        lows = [x["w"].lower() for x in raw[i:i + 2]]
        if len(lows) == 2 and lows[0] in ("a", "p") and lows[1].startswith(".m"):
            words.append({"w": f"{raw[i]['w']}{raw[i+1]['w']}", "s": raw[i]["s"], "e": raw[i + 1]["e"]})
            i += 2
            continue
        if len(lows) == 2 and raw[i]["w"].isdigit() and lows[1] in ("a.m.", "a.m", "p.m.", "p.m"):
            words.append({"w": f"{raw[i]['w']} {raw[i+1]['w']}", "s": raw[i]["s"], "e": raw[i + 1]["e"]})
            i += 2
            continue
        words.append(raw[i])
        i += 1
    return words


def find_anchor(words: list[dict], phrase: str, after_t: float = 0.0, max_jump: float = 65.0) -> float:
    toks = [norm_tok(x) for x in phrase.split() if norm_tok(x)]
    normed = [norm_tok(w["w"]) for w in words]
    for n_req in (len(toks), min(3, len(toks)), min(2, len(toks))):
        if n_req < 2:
            continue
        for i in range(len(normed) - n_req + 1):
            if words[i]["s"] + 0.04 < after_t:
                continue
            if words[i]["s"] - after_t > max_jump:
                break
            if normed[i:i + n_req] == toks[:n_req]:
                return words[i]["s"]
    for n_req in (len(toks), min(3, len(toks)), min(2, len(toks))):
        if n_req < 2:
            continue
        for i in range(len(normed) - n_req + 1):
            if words[i]["s"] + 0.04 < after_t:
                continue
            if normed[i:i + n_req] == toks[:n_req]:
                return words[i]["s"]
    raise RuntimeError(f"Anchor NOT found for {phrase!r} after {after_t:.2f}s")


# ---------------------------------------------------------------------------
# 2. REAL UPLOADED YOUTUBE SCREENSHOT OVERLAY (31 -> 32 LIVE SUBS!)
# ---------------------------------------------------------------------------
def build_exact_yt_screenshot_page(prefix: str, subs_now: int = 31) -> str:
    """Places creator's exact real YouTube channel screenshot ('yt_viewport.jpg') full-bleed
    on pure white, hiding only Chrome/scrollbar chrome, and seamlessly animates the
    real black 'Subscribe' pill -> 'Subscribed' + ringing bell + 31 -> 32 count!
    """
    return f"""
    <div id="{prefix}-page" style="width:1920px;height:1080px;background:#FFFFFF;position:relative;overflow:hidden;font-family:Inter,sans-serif;">
      <img src="assets/img/yt_viewport.jpg" style="position:absolute;left:0;top:0;width:1919px;height:942px;display:block;object-fit:fill;" />
      <!-- Hide grey browser scrollbar strip on far right -->
      <div style="position:absolute;right:0;top:0;width:22px;height:1080px;background:#FFFFFF;"></div>
      <!-- Soft bottom transition bar -->
      <div style="position:absolute;left:0;right:0;top:942px;bottom:0;background:#FFFFFF;"></div>

      <!-- Seamless counter patch matching exact #F1F6FA background over '31' at x=767, y=135 -->
      <div style="position:absolute;left:766px;top:134px;width:24px;height:22px;background:#F1F6FA;overflow:hidden;">
        <span id="{prefix}-sub-old" style="position:absolute;left:2px;top:2px;font-size:14px;font-weight:500;color:#606060;line-height:1;">{subs_now}</span>
        <span id="{prefix}-sub-new" style="position:absolute;left:2px;top:22px;font-size:14px;font-weight:700;color:#0F0F0F;line-height:1;">{subs_now + 1}</span>
      </div>

      <!-- Seamless mask over static Subscribe pill (x=607, y=201) + animated button morph -->
      <div style="position:absolute;left:606px;top:200px;width:146px;height:38px;background:#F4F8FC;">
        <div id="{prefix}-btn-sub" style="position:absolute;left:2px;top:2px;width:93px;height:34px;border-radius:999px;background:#0F0F0F;color:#FFFFFF;font-weight:600;font-size:14px;display:flex;align-items:center;justify-content:center;">Subscribe</div>
        <div id="{prefix}-btn-done" style="position:absolute;left:2px;top:2px;width:132px;height:34px;border-radius:999px;background:#E5E5E5;color:#0F0F0F;font-weight:600;font-size:14px;display:flex;align-items:center;justify-content:center;gap:6px;opacity:0;">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#0F0F0F" stroke-width="2.3"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
          Subscribed
        </div>
      </div>

      <!-- Crisp click pulse + real cursor -->
      <div id="{prefix}-ripple" style="position:absolute;left:628px;top:193px;width:48px;height:48px;border-radius:999px;border:3px solid #DC2626;opacity:0;pointer-events:none;"></div>
      <svg id="{prefix}-cursor" width="32" height="32" viewBox="0 0 24 24" style="position:absolute;left:725px;top:278px;opacity:0;filter:drop-shadow(0 4px 10px rgba(0,0,0,0.35));"><path d="M4 2l16 10-7 2-3 8L4 2z" fill="#0F0F0F" stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round"/></svg>
    </div>"""


def add_yt_overlay_tweens(tl: list[str], prefix: str, t0: float, dur: float) -> None:
    tc = t0 + min(1.85, dur * 0.40)
    tl.append(f'tl.fromTo("#{prefix}-page",{{opacity:0}},{{opacity:1,duration:0.32,immediateRender:false}},{t0:.3f});')
    tl.append(f'tl.fromTo("#{prefix}-cursor",{{x:60,y:45,opacity:0}},{{x:-66,y:-58,opacity:1,duration:0.72,ease:"power3.out",immediateRender:false}},{tc-0.75:.3f});')
    tl.append(f'tl.to("#{prefix}-cursor",{{scale:0.78,duration:0.09,ease:"power2.in"}},{tc:.3f});')
    tl.append(f'tl.to("#{prefix}-cursor",{{scale:1.0,duration:0.15,ease:"power2.out"}},{tc+0.09:.3f});')
    tl.append(f'tl.to("#{prefix}-btn-sub",{{opacity:0,duration:0.12}},{tc+0.05:.3f});')
    tl.append(f'tl.fromTo("#{prefix}-btn-done",{{opacity:0,scale:0.92}},{{opacity:1,scale:1,duration:0.24,ease:"back.out(1.7)",immediateRender:false}},{tc+0.07:.3f});')
    tl.append(f'tl.fromTo("#{prefix}-ripple",{{scale:0.4,opacity:0.9}},{{scale:2.0,opacity:0,duration:0.52,ease:"power2.out",immediateRender:false}},{tc+0.05:.3f});')
    tl.append(f'tl.to("#{prefix}-sub-old",{{y:-20,opacity:0,duration:0.28,ease:"power2.in"}},{tc+0.12:.3f});')
    tl.append(f'tl.to("#{prefix}-sub-new",{{y:-20,duration:0.34,ease:"back.out(1.6)"}},{tc+0.12:.3f});')
    tl.append(f'tl.to("#{prefix}-cursor",{{opacity:0,duration:0.35}},{tc+0.9:.3f});')


# ---------------------------------------------------------------------------
# 3. BUILD v5 FRIEND-TO-FRIEND PROJECT
# ---------------------------------------------------------------------------
def build_project(words: list[dict], voice_dur: float) -> tuple[float, list[dict]]:
    COMP.mkdir(parents=True, exist_ok=True)
    for sub in ("fonts", "sfx"):
        shutil.copytree(ASSETS / sub, PROJ / "assets" / sub, dirs_exist_ok=True)
    shutil.copy2(ASSETS / "gsap.min.js", PROJ / "assets" / "gsap.min.js")

    # Anchor every visual turn straight onto the spoken script
    t_work = find_anchor(words, "You did your work", 0.5)
    t_thank = find_anchor(words, "Someone even said thank you", t_work)
    t_bad_msg = find_anchor(words, "And then one person sends you", t_thank)
    t_day_gone = find_anchor(words, "And just like that", t_bad_msg)
    t_forget = find_anchor(words, "All the good things you did", t_day_gone)
    t_read_bad = find_anchor(words, "You read that bad message", t_forget)
    t_dinner = find_anchor(words, "You go home you sit down to eat dinner", t_read_bad)
    t_fighting = find_anchor(words, "You are eating your food", t_dinner)
    t_forgot20 = find_anchor(words, "They probably forgot about that message", t_fighting)
    t_crazy = find_anchor(words, "Crazy right", t_forgot20)

    t_dont_feel = find_anchor(words, "Look if this happens to you", t_crazy)
    t_you_care = find_anchor(words, "Nothing is wrong with you", t_dont_feel)
    t_dont_care = find_anchor(words, "who don't care", t_you_care)
    t_hurts_try = find_anchor(words, "It hurts you because you try", t_dont_care)
    t_sub_mid = find_anchor(words, "Hey if you like real talks like this", t_hurts_try)

    t_not_just = find_anchor(words, "it's not just work", t_sub_mid)
    t_friends = find_anchor(words, "Think about going out with friends", t_not_just)
    t_bad_joke = find_anchor(words, "Then on the way home", t_friends)
    t_all_night = find_anchor(words, "You play it in your head all night", t_bad_joke)
    t_love = find_anchor(words, "Or think about someone you love", t_all_night)
    t_fine = find_anchor(words, "Just the word Fine", t_love)
    t_chk_phone = find_anchor(words, "checking your phone every five minutes", t_fine)
    t_funny_m = find_anchor(words, "Our minds are really funny", t_chk_phone)
    t_ten_good = find_anchor(words, "Someone can say ten good things", t_funny_m)
    t_one_bad_n = find_anchor(words, "One person says one bad thing", t_ten_good)

    t_not_happy = find_anchor(words, "going to tell you", t_one_bad_n)
    t_real_hap = find_anchor(words, "Here is what is really happening", t_not_happy)
    t_fix_now = find_anchor(words, "When someone looks unhappy", t_real_hap)
    t_sad_part = find_anchor(words, "The sad part is", t_fix_now)
    t_big_thg = find_anchor(words, "You stop trying big things", t_sad_part)
    t_meeting = find_anchor(words, "You are in a meeting", t_big_thg)
    t_better_job = find_anchor(words, "You see a better job", t_meeting)
    t_smaller = find_anchor(words, "You start living smaller and smaller", t_better_job)
    t_dont_do = find_anchor(words, "don't do that to yourself", t_smaller)

    t_what_do = find_anchor(words, "So what can you actually do", t_dont_do)
    t_slow_words = find_anchor(words, "First slow down and read only", t_what_do)
    t_angry_v = find_anchor(words, "Not the angry voice you made", t_slow_words)
    t_in_hurry = find_anchor(words, "Maybe they were just in a hurry", t_angry_v)
    t_just_ask = find_anchor(words, "And if you are not sure", t_in_hurry)
    t_ask_msg = find_anchor(words, "Just send a simple calm message", t_just_ask)
    t_rep_p2 = find_anchor(words, "Many times they say", t_ask_msg)
    t_mistake = find_anchor(words, "And hey what if you really did make", t_rep_p2)
    t_ten_min = find_anchor(words, "Give yourself ten minutes", t_mistake)
    t_write_tom = find_anchor(words, "Write down what you will fix", t_ten_min)
    t_close_lap = find_anchor(words, "Then close the laptop", t_write_tom)
    t_cup_tea = find_anchor(words, "Go make a cup of tea", t_close_lap)
    t_sit_fam = find_anchor(words, "Sit with your family", t_cup_tea)
    t_mind_nag = find_anchor(words, "Your mind will still say", t_sit_fam)
    t_nine_am = find_anchor(words, "No I will fix it tomorrow", t_mind_nag)
    t_tonight_me = find_anchor(words, "Tonight is for me", t_nine_am)

    t_before_slp = find_anchor(words, "And before you go to sleep tonight", t_tonight_me)
    t_real_facts = find_anchor(words, "You finished your work", t_before_slp)
    t_one_yr = find_anchor(words, "Think about one year ago", t_real_facts)
    t_got_thru = find_anchor(words, "You got through that day", t_one_yr)
    t_still_here = find_anchor(words, "You are still here", t_got_thru)
    t_one_bad_no = find_anchor(words, "One bad message does not change", t_still_here)
    t_people_try = find_anchor(words, "When you really try in life", t_one_bad_no)
    t_so_tonight = find_anchor(words, "So tonight close your laptop", t_people_try)
    t_eat_hot = find_anchor(words, "Eat your food while it is hot", t_so_tonight)
    t_call_love = find_anchor(words, "Call someone you love", t_eat_hot)
    t_doing_great = find_anchor(words, "You are doing great okay", t_call_love)
    t_always_are = find_anchor(words, "And tomorrow morning you will be ready", t_doing_great)
    t_sub_end = find_anchor(words, "And hey if this helped you feel", t_always_are)

    total_dur = float(math.ceil((voice_dur + 7.5) / 6.0) * 6.0)
    t_outro_start = max(t_sub_end - 0.10, voice_dur - 11.5)

    # Human-edited literal timeline: 40 unique v5_01..v5_40 photos, fast cuts (<=3.75s), cyan captions on b-roll!
    raw_beats = [
        ("m1_inbox",      0.00,             "m1_inbox",     {"t_work": t_work, "t_thank": t_thank, "t_bad": t_bad_msg}),
        ("p_gone",        t_day_gone,       "punch",        {"l1": "WHOLE DAY", "l2": "GONE."}),
        ("b_forget",      t_forget,         "broll",        {"img": "v5_02", "mv": "zoom_in"}),
        ("b_readbad",     t_read_bad,       "broll",        {"img": "v5_03", "mv": "pan_right"}),
        ("b_dinner",      t_dinner,         "broll",        {"img": "v5_04", "mv": "zoom_out"}),
        ("b_fighting",    t_fighting,       "broll",        {"img": "v5_05", "mv": "pan_left"}),
        ("b_forgot20",    t_forgot20,       "broll",        {"img": "v5_06", "mv": "zoom_in"}),
        ("p_crazy",       t_crazy,          "punch",        {"l1": "CRAZY,", "l2": "RIGHT?"}),

        ("b_dontfeel",    t_dont_feel,      "broll",        {"img": "v5_07", "mv": "pan_right"}),
        ("b_youcare",     t_you_care,       "broll",        {"img": "v5_08", "mv": "zoom_in"}),
        ("b_dontcare",    t_dont_care,      "broll",        {"img": "v5_09", "mv": "zoom_out"}),
        ("b_hurtstry",    t_hurts_try,      "broll",        {"img": "v5_10", "mv": "pan_left"}),
        ("m2_yt_mid",     t_sub_mid,        "yt_page",      {}),

        ("b_notjust",     t_not_just,       "broll",        {"img": "s_19",  "mv": "zoom_in"}),
        ("b_friends",     t_friends,        "broll",        {"img": "v5_11", "mv": "pan_right"}),
        ("b_badjoke",     t_bad_joke,       "broll",        {"img": "v5_12", "mv": "pan_left"}),
        ("b_allnight",    t_all_night,      "broll",        {"img": "v5_13", "mv": "zoom_out"}),
        ("b_love",        t_love,           "broll",        {"img": "v5_14", "mv": "pan_right"}),
        ("m3_fine_sms",   t_fine - 0.6,     "phone_fine",   {"t_fine": t_fine, "t_chk": t_chk_phone}),
        ("m4_10vs1",      t_ten_good,       "compare_10_1", {"t_one": t_one_bad_n}),
        ("b_midnight",    t_one_bad_n + 2.8,"broll",        {"img": "v5_16", "mv": "zoom_in"}),

        ("b_nothappy",    t_not_happy,      "broll",        {"img": "v5_17", "mv": "pan_left"}),
        ("b_realhap",     t_real_hap,       "broll",        {"img": "v5_18", "mv": "zoom_in"}),
        ("b_fixnow",      t_fix_now,        "broll",        {"img": "v5_19", "mv": "pan_right"}),
        ("b_sadpart",     t_sad_part,       "broll",        {"img": "v5_20", "mv": "zoom_out"}),
        ("b_bigthg",      t_big_thg,        "broll",        {"img": "v5_21", "mv": "pan_right"}),
        ("b_meeting",     t_meeting,        "broll",        {"img": "v5_22", "mv": "zoom_in"}),
        ("b_betterjob",   t_better_job,     "broll",        {"img": "v5_23", "mv": "pan_left"}),
        ("b_smaller",     t_smaller,        "broll",        {"img": "v5_24", "mv": "zoom_out"}),
        ("p_dontdo",      t_dont_do,        "punch",        {"l1": "DON'T LIVE", "l2": "SMALLER."}),

        ("b_whatdo",      t_what_do,        "broll",        {"img": "v5_26", "mv": "pan_right"}),
        ("m5_words_head", t_slow_words,     "words_vs_head",{"t_angry": t_angry_v}),
        ("b_notabout",    t_in_hurry - 2.0, "broll",        {"img": "v5_25", "mv": "zoom_in"}),
        ("b_inhurry",     t_in_hurry,       "broll",        {"img": "v5_28", "mv": "pan_left"}),
        ("m6_chat_ask",   t_just_ask,       "chat_ask",     {"t_ask": t_ask_msg, "t_rep": t_rep_p2}),
        ("b_mistake",     t_mistake,        "broll",        {"img": "v5_30", "mv": "zoom_out"}),
        ("m7_clock10",    t_ten_min,        "clock_10",     {}),
        ("b_sticky9",     t_write_tom,      "broll_note",   {"img": "v5_32"}),
        ("b_closelap",    t_close_lap,      "broll",        {"img": "v5_33", "mv": "zoom_out"}),
        ("b_cuptea",      t_cup_tea,        "broll",        {"img": "v5_34", "mv": "zoom_in"}),
        ("b_sitfam",      t_sit_fam,        "broll",        {"img": "v5_35", "mv": "pan_right"}),
        ("b_mindnag",     t_mind_nag,       "broll",        {"img": "v5_29", "mv": "zoom_in"}),
        ("b_nineam",      t_nine_am,        "broll",        {"img": "v5_36", "mv": "pan_left"}),
        ("p_tonight",     t_tonight_me,     "punch",        {"l1": "TONIGHT IS", "l2": "FOR ME."}),

        ("b_beforeslp",   t_before_slp,     "broll",        {"img": "i_40",  "mv": "zoom_in"}),
        ("m8_realfacts",  t_real_facts,     "real_facts",   {}),
        ("m9_oneyr",      t_one_yr,         "year_compare", {"t_now": t_got_thru}),
        ("b_gotthru",     t_got_thru + 2.2, "broll",        {"img": "i_42",  "mv": "pan_right"}),
        ("p_stillhere",   t_still_here,     "punch",        {"l1": "STILL HERE.", "l2": "STILL LEARNING."}),
        ("b_onebadno",    t_one_bad_no,     "broll",        {"img": "v5_38", "mv": "zoom_in"}),
        ("b_peopletry",   t_people_try,     "broll",        {"img": "s_18",  "mv": "pan_left"}),
        ("b_sotonight",   t_so_tonight,     "broll",        {"img": "s_14",  "mv": "zoom_out"}),
        ("b_eathot",      t_eat_hot,        "broll",        {"img": "v5_39", "mv": "pan_right"}),
        ("b_calllove",    t_call_love,      "broll",        {"img": "f_33",  "mv": "zoom_in"}),
        ("b_doinggreat",  t_doing_great,    "broll",        {"img": "v5_40", "mv": "zoom_in"}),
        ("b_alwaysare",   t_always_are,     "broll",        {"img": "v5_37", "mv": "pan_right"}),
        ("m10_yt_outro",  t_outro_start,    "yt_outro",     {}),
    ]

    beats: list[dict] = []
    for bid, st, kind, pl in raw_beats:
        st_cl = max(0.0, min(total_dur - 0.6, float(st)))
        if beats and st_cl <= beats[-1]["s"] + 0.9:
            st_cl = beats[-1]["s"] + 1.25
        beats.append({"id": bid, "s": st_cl, "kind": kind, "pl": pl})

    # Automatically split long b-roll spans into crisp <=3.75s dynamic photo cuts
    expanded: list[dict] = []
    extra_pool = ["s_11", "i_43", "s_12", "s_19", "i_41", "s_01", "i_48", "s_20", "i_03", "s_18", "f_35", "s_12", "s_13", "i_39", "s_05", "s_08"]
    ex_i = 0
    for i, b in enumerate(beats):
        end = beats[i + 1]["s"] if i + 1 < len(beats) else total_dur
        dur = end - b["s"]
        if b["kind"] == "broll" and dur > MAX_HOLD:
            n_parts = int(math.ceil(dur / 3.4))
            seg_d = dur / n_parts
            moves = ["zoom_in", "pan_right", "zoom_out", "pan_left"]
            for p in range(n_parts):
                img_id = b["pl"]["img"] if p == 0 else extra_pool[ex_i % len(extra_pool)]
                if p > 0:
                    ex_i += 1
                expanded.append({"id": f"{b['id']}_{p}", "s": b["s"] + p * seg_d, "e": b["s"] + (p + 1) * seg_d, "kind": "broll", "pl": {"img": img_id, "mv": moves[(i + p) % 4]}})
        else:
            b["e"] = end
            expanded.append(b)

    scene_divs: list[str] = []
    tl: list[str] = []
    sfx_cues: list[dict] = [{"t": 0.05, "file": "whoosh.wav", "gain": 0.12}]
    hide_caps: list[tuple[float, float]] = []

    for b in expanded:
        bid, t0, t1, kind, pl = b["id"], b["s"], b["e"], b["kind"], b["pl"]
        dur = max(0.5, t1 - t0)
        tl.append(f'tl.set("#{bid}",{{display:"block",opacity:1}},{t0:.3f});')
        if t1 < total_dur - 0.02:
            tl.append(f'tl.set("#{bid}",{{display:"none",opacity:0}},{t1:.3f});')

        if kind == "broll":
            mv = pl["mv"]
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <div class="broll-frame">
                <img id="{bid}-img" class="broll-img" src="assets/img/{pl["img"]}.jpg" />
                <div class="broll-vig"></div>
              </div>
            </div>''')
            if mv == "zoom_in":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.02,x:0,y:0}},{{scale:1.12,x:-12,y:-6,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            elif mv == "zoom_out":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.12,x:8,y:-4}},{{scale:1.02,x:0,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            elif mv == "pan_right":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.09,x:-34,y:0}},{{scale:1.09,x:34,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            else:
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.09,x:34,y:0}},{{scale:1.09,x:-34,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')

        elif kind == "broll_note":
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <div class="broll-frame">
                <img id="{bid}-img" class="broll-img" src="assets/img/{pl["img"]}.jpg" />
                <div class="broll-vig"></div>
                <div id="{bid}-card" style="position:absolute;left:50%;top:32%;transform:translate(-50%,-50%) rotate(-1.4deg);background:#FEF08A;padding:30px 44px;box-shadow:0 24px 60px rgba(0,0,0,0.65);border-radius:4px;opacity:0;">
                  <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:48px;color:#1C1917;line-height:1.18;text-align:center;">Fix tomorrow<br/>at 9:00 AM ✓</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.02}},{{scale:1.10,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            tl.append(f'tl.fromTo("#{bid}-card",{{opacity:0,y:18,scale:0.94}},{{opacity:0.96,y:0,scale:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t0+0.15:.3f});')
            sfx_cues.append({"t": t0 + 0.12, "file": "page_turn.wav", "gain": 0.15})

        elif kind == "punch":
            hide_caps.append((t0, t1))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:relative;width:1920px;height:1080px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:0 140px;">
                <div id="{bid}-l1" style="font-family:Montserrat,sans-serif;font-weight:900;font-size:108px;color:#F4F4F2;letter-spacing:-0.025em;line-height:1.0;opacity:0;">{esc(pl["l1"])}</div>
                <div id="{bid}-l2" style="font-family:Montserrat,sans-serif;font-weight:900;font-size:112px;color:#38BDF8;letter-spacing:-0.025em;line-height:1.04;text-shadow:0 0 42px rgba(56,189,248,0.55);opacity:0;">{esc(pl["l2"])}</div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#{bid}-l1",{{y:26,opacity:0}},{{y:0,opacity:1,duration:0.34,ease:"expo.out",immediateRender:false}},{t0+0.04:.3f});')
            tl.append(f'tl.fromTo("#{bid}-l2",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.38,ease:"expo.out",immediateRender:false}},{t0+0.24:.3f});')
            sfx_cues.append({"t": t0 + 0.04, "file": "hit.wav", "gain": 0.13})

        elif kind == "m1_inbox":
            hide_caps.append((t0, t1))
            t_wk = max(t0 + 1.2, min(t1 - 4.0, pl["t_work"]))
            t_thk = max(t_wk + 0.9, min(t1 - 2.6, pl["t_thank"]))
            t_bad = max(t_thk + 0.9, min(t1 - 1.4, pl["t_bad"]))
            msgs = [
                ("SM", "#0284C7", "Sarah M.", "Thanks so much for getting this done early!", t0 + 0.35),
                ("AX", "#0F766E", "Alex · Manager", "Great job on the slides today.", t_wk),
                ("SL", "#4338CA", "Sam · Team", "Really helped me out on that client note!", t_wk + 0.85),
                ("MK", "#B45309", "Maya · Client", "Thank you — everything looks really solid.", t_thk),
                ("CD", "#15803D", "Chris · Ops", "Smooth handoff today. Nice work.", t_thk + 0.70),
            ]
            rows_h = "".join(
                f'<div id="m1-r-{k}" style="display:flex;align-items:center;justify-content:space-between;padding:18px 30px;border-bottom:1px solid #E5E7EB;background:#FFFFFF;opacity:0;">'
                f'<div style="display:flex;align-items:center;gap:18px;">'
                f'<div style="width:42px;height:42px;border-radius:999px;background:{col};color:#FFFFFF;font-weight:700;font-size:15px;display:flex;align-items:center;justify-content:center;">{ini}</div>'
                f'<div><span style="font-weight:700;font-size:21px;color:#111827;margin-right:12px;">{esc(snd)}</span>'
                f'<span style="font-weight:400;font-size:21px;color:#374151;">{esc(txt)}</span></div></div>'
                f'<div style="width:28px;height:28px;border-radius:999px;background:#DCFCE7;color:#15803D;font-weight:700;font-size:16px;display:flex;align-items:center;justify-content:center;">✓</div></div>'
                for k, (ini, col, snd, txt, _) in enumerate(msgs)
            )
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <img src="assets/img/v5_01.jpg" style="position:absolute;inset:0;width:1920px;height:1080px;object-fit:cover;filter:brightness(0.32) blur(4px);transform:scale(1.04);" />
              <div id="m1-list" style="position:absolute;left:320px;right:320px;top:50%;transform:translateY(-50%);background:#F9FAFB;border-radius:16px;overflow:hidden;box-shadow:0 40px 100px rgba(0,0,0,0.72);font-family:Inter,sans-serif;">
                <div style="display:flex;align-items:center;justify-content:space-between;padding:18px 30px;background:#F3F4F6;border-bottom:1px solid #E5E7EB;">
                  <div style="font-weight:700;font-size:19px;color:#111827;">Work Messages · This week</div>
                  <div style="font-weight:600;font-size:15px;color:#15803D;">Good week ✓</div>
                </div>
                {rows_h}
              </div>
              <div id="m1-bad" style="position:absolute;left:280px;right:280px;top:50%;transform:translateY(-50%);background:#F6F3EB;color:#111216;border-left:8px solid #DC2626;padding:54px 62px;box-shadow:0 42px 110px rgba(0,0,0,0.82);opacity:0;">
                <div style="font-family:Inter,sans-serif;font-weight:600;font-size:18px;letter-spacing:0.04em;color:#6B7280;margin-bottom:16px;">New message</div>
                <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:56px;color:#111216;line-height:1.18;">“This is not good.<br/>Can you do it again?”</div>
              </div>
            </div>''')
            for k, (*_, rt) in enumerate(msgs):
                tl.append(f'tl.fromTo("#m1-r-{k}",{{opacity:0,y:10}},{{opacity:1,y:0,duration:0.26,ease:"power2.out",immediateRender:false}},{rt:.3f});')
            tl.append(f'tl.to("#m1-list",{{opacity:0.12,scale:0.97,duration:0.42}},{t_bad:.3f});')
            tl.append(f'tl.fromTo("#m1-bad",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.40,ease:"expo.out",immediateRender:false}},{t_bad+0.05:.3f});')
            sfx_cues.append({"t": t_bad + 0.04, "file": "ping.wav", "gain": 0.16})

        elif kind in ("yt_page", "yt_outro"):
            hide_caps.append((t0, total_dur + 1.0 if kind == "yt_outro" else t1))
            scene_divs.append(f'<div id="{bid}" class="scene">{build_exact_yt_screenshot_page(bid, subs_now=31)}</div>')
            add_yt_overlay_tweens(tl, bid, t0, dur)
            tc = t0 + min(1.85, dur * 0.40)
            sfx_cues.append({"t": tc + 0.04, "file": "pop.wav", "gain": 0.16})
            sfx_cues.append({"t": tc + 0.18, "file": "ding.wav", "gain": 0.14})

        elif kind == "phone_fine":
            hide_caps.append((t0, t1))
            tf = max(t0 + 0.4, min(t1 - 2.2, pl["t_fine"]))
            tc = max(tf + 0.9, min(t1 - 0.6, pl["t_chk"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <img src="assets/img/v5_15.jpg" style="position:absolute;inset:0;width:1920px;height:1080px;object-fit:cover;filter:brightness(0.24) blur(5px);transform:scale(1.06);" />
              <div style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:620px;background:#1C1D24;border:1px solid #2E303A;border-radius:32px;padding:34px 36px;box-shadow:0 36px 90px rgba(0,0,0,0.82);font-family:Inter,sans-serif;">
                <div style="display:flex;align-items:center;justify-content:space-between;padding-bottom:18px;border-bottom:1px solid #2D303A;margin-bottom:24px;">
                  <div style="font-weight:700;font-size:21px;color:#F4F4F2;">Messages</div>
                  <div style="font-size:15px;color:#9CA3AF;">10:08 PM</div>
                </div>
                <div style="display:flex;flex-direction:column;gap:18px;">
                  <div style="align-self:flex-end;background:#0284C7;color:#FFFFFF;padding:16px 22px;border-radius:20px 20px 4px 20px;font-size:22px;">Hey! Got home safe, hope your day was good 😊</div>
                  <div id="m3-fine" style="align-self:flex-start;background:#2E313D;color:#FFFFFF;padding:16px 26px;border-radius:20px 20px 20px 4px;font-size:28px;font-weight:700;opacity:0;">Fine.</div>
                  <div id="m3-chk" style="align-self:center;margin-top:8px;font-family:'JetBrains Mono',monospace;font-size:16px;color:#38BDF8;opacity:0;">Checked again 5 minutes later...</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m3-fine",{{y:14,opacity:0}},{{y:0,opacity:1,duration:0.35,ease:"expo.out",immediateRender:false}},{tf:.3f});')
            tl.append(f'tl.fromTo("#m3-chk",{{opacity:0}},{{opacity:1,duration:0.35}},{tc:.3f});')
            sfx_cues.append({"t": tf, "file": "ping.wav", "gain": 0.15})

        elif kind == "compare_10_1":
            # Positioned above y=740 so classic lower cyan captions keep running smoothly underneath!
            t_one = max(t0 + 1.2, min(t1 - 1.2, pl["t_one"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:absolute;left:220px;right:220px;top:170px;display:flex;flex-direction:column;gap:42px;">
                <div id="m4-good" style="display:flex;align-items:center;justify-content:space-between;padding:42px 52px;background:#181A21;border-left:8px solid #38BDF8;border-radius:12px;">
                  <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:58px;color:#F4F4F2;">10 GOOD THINGS</div>
                  <div style="font-family:Inter,sans-serif;font-weight:600;font-size:32px;color:#9CA3AF;">5-second smile → forgotten</div>
                </div>
                <div id="m4-bad" style="display:flex;align-items:center;justify-content:space-between;padding:42px 52px;background:#261619;border-left:8px solid #EF4444;border-radius:12px;opacity:0;">
                  <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:58px;color:#FCA5A5;">1 BAD THING</div>
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:32px;color:#F4F4F2;">Awake until midnight</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.to("#m4-good",{{opacity:0.45,duration:0.40}},{t_one:.3f});')
            tl.append(f'tl.fromTo("#m4-bad",{{y:20,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t_one:.3f});')
            sfx_cues.append({"t": t_one, "file": "hit.wav", "gain": 0.13})

        elif kind == "words_vs_head":
            hide_caps.append((t0, t1))
            t_ang = max(t0 + 1.2, min(t1 - 1.5, pl["t_angry"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <img src="assets/img/v5_27.jpg" style="position:absolute;inset:0;width:1920px;height:1080px;object-fit:cover;filter:brightness(0.24) blur(4px);transform:scale(1.04);" />
              <div style="position:absolute;left:180px;right:180px;top:50%;transform:translateY(-50%);display:flex;gap:46px;">
                <div id="m5-real" style="flex:1;background:#F6F3EB;padding:56px 52px;border-radius:12px;border-top:8px solid #0284C7;box-shadow:0 36px 90px rgba(0,0,0,0.75);opacity:0;">
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:17px;letter-spacing:0.12em;color:#0284C7;margin-bottom:24px;">WORDS THEY WROTE</div>
                  <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:44px;color:#111216;line-height:1.25;">“Can we change this part?”</div>
                  <div style="font-family:Inter,sans-serif;font-weight:500;font-size:22px;color:#4B5563;margin-top:26px;">About one page of work.</div>
                </div>
                <div id="m5-head" style="flex:1;background:#F6F3EB;padding:56px 52px;border-radius:12px;border-top:8px solid #DC2626;box-shadow:0 36px 90px rgba(0,0,0,0.75);opacity:0;">
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:17px;letter-spacing:0.12em;color:#DC2626;margin-bottom:24px;">VOICE IN YOUR HEAD</div>
                  <div style="position:relative;font-family:'Playfair Display',serif;font-style:italic;font-size:42px;color:#7F1D1D;line-height:1.25;">
                    “Everyone thinks I'm bad at my job.”
                    <div id="m5-x" style="position:absolute;left:-6px;right:-6px;top:52%;height:6px;background:#DC2626;transform:scaleX(0);transform-origin:left center;"></div>
                  </div>
                  <div style="font-family:Inter,sans-serif;font-weight:500;font-size:22px;color:#991B1B;margin-top:26px;">Not written anywhere.</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m5-real",{{y:24,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t0+0.12:.3f});')
            tl.append(f'tl.fromTo("#m5-head",{{y:24,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t_ang:.3f});')
            tl.append(f'tl.to("#m5-x",{{scaleX:1,duration:0.40,ease:"power3.out"}},{min(t1-0.6, t_ang+1.2):.3f});')
            sfx_cues.append({"t": min(t1 - 0.6, t_ang + 1.2), "file": "slash.wav", "gain": 0.13})

        elif kind == "chat_ask":
            hide_caps.append((t0, t1))
            t_ask = max(t0 + 1.2, min(t1 - 3.2, pl["t_ask"]))
            t_rep = max(t_ask + 1.6, min(t1 - 1.2, pl["t_rep"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:absolute;left:360px;right:360px;top:50%;transform:translateY(-50%);display:flex;flex-direction:column;gap:26px;font-family:Inter,sans-serif;">
                <div id="m6-1" style="align-self:flex-start;max-width:740px;padding:26px 32px;border-radius:18px 18px 18px 4px;background:#262832;color:#F4F4F2;font-size:29px;opacity:0;">“This is not good. Can you do it again?”</div>
                <div id="m6-2" style="align-self:flex-end;max-width:820px;padding:26px 32px;border-radius:18px 18px 4px 18px;background:#0284C7;color:#FFFFFF;font-weight:600;font-size:28px;opacity:0;">“Hey, I am happy to fix this. Which part should I change?”</div>
                <div id="m6-3" style="align-self:flex-start;max-width:820px;padding:26px 32px;border-radius:18px 18px 18px 4px;background:#1F2937;border-left:6px solid #38BDF8;color:#F4F4F2;font-size:28px;opacity:0;">“Oh, nothing big — just change one number on page two. Everything else looks great.”</div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m6-1",{{y:16,opacity:0}},{{y:0,opacity:1,duration:0.36,immediateRender:false}},{t0+0.15:.3f});')
            tl.append(f'tl.fromTo("#m6-2",{{y:16,opacity:0}},{{y:0,opacity:1,duration:0.38,immediateRender:false}},{t_ask:.3f});')
            tl.append(f'tl.fromTo("#m6-3",{{y:16,opacity:0}},{{y:0,opacity:1,duration:0.38,immediateRender:false}},{t_rep:.3f});')
            sfx_cues.append({"t": t_ask, "file": "ping.wav", "gain": 0.14})
            sfx_cues.append({"t": t_rep, "file": "pop.wav", "gain": 0.14})

        elif kind == "clock_10":
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <div class="broll-frame">
                <img id="{bid}-img" class="broll-img" src="assets/img/v5_31.jpg" style="filter:brightness(0.55);" />
                <div class="broll-vig"></div>
                <div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;padding-bottom:96px;text-align:center;">
                  <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:152px;color:#F4F4F2;text-shadow:0 12px 42px rgba(0,0,0,0.88);">10:00</div>
                  <div style="font-family:Inter,sans-serif;font-weight:600;font-size:28px;color:#38BDF8;text-shadow:0 4px 16px rgba(0,0,0,0.9);">Give yourself ten minutes</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.02}},{{scale:1.10,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            sfx_cues.append({"t": t0 + 0.15, "file": "dial_tick.wav", "gain": 0.13})

        elif kind == "real_facts":
            # Positioned in center-upper area above captions so lower cyan captions stay visible and clean
            rows = [
                ("m8-r1", "Finished your work", t0 + 0.25),
                ("m8-r2", "Helped someone out", t0 + 1.35),
                ("m8-r3", "Got through hard days", t0 + 2.45),
            ]
            r_html = "".join(
                f'<div id="{rid}" style="display:flex;align-items:center;gap:24px;padding:24px 36px;background:rgba(17,18,22,0.84);border-left:6px solid #38BDF8;border-radius:10px;opacity:0;">'
                f'<div style="width:36px;height:36px;border-radius:999px;background:#38BDF8;color:#0F172A;font-weight:900;font-size:22px;display:flex;align-items:center;justify-content:center;">✓</div>'
                f'<div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:38px;color:#F4F4F2;">{esc(txt)}</div></div>'
                for rid, txt, _ in rows
            )
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <img src="assets/img/v5_37.jpg" style="position:absolute;inset:0;width:1920px;height:1080px;object-fit:cover;filter:brightness(0.45);" />
              <div style="position:absolute;left:420px;right:420px;top:145px;display:flex;flex-direction:column;gap:22px;">{r_html}</div>
            </div>''')
            for rid, _, rt in rows:
                if rt < t1 - 0.3:
                    tl.append(f'tl.fromTo("#{rid}",{{x:-20,opacity:0}},{{x:0,opacity:1,duration:0.38,ease:"expo.out",immediateRender:false}},{rt:.3f});')
                    sfx_cues.append({"t": rt, "file": "pop.wav", "gain": 0.12})

        elif kind == "year_compare":
            t_now = max(t0 + 1.2, min(t1 - 1.2, pl["t_now"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:absolute;left:220px;right:220px;top:190px;display:flex;gap:46px;">
                <div style="flex:1;padding:48px;background:#181A21;border-top:6px solid #6B7280;border-radius:12px;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:18px;letter-spacing:0.12em;color:#9CA3AF;">1 YEAR AGO</div>
                  <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:48px;color:#F4F4F2;margin-top:18px;line-height:1.12;">Felt huge. Couldn't sleep.</div>
                </div>
                <div id="m9-today" style="flex:1;padding:48px;background:#102230;border-top:6px solid #38BDF8;border-radius:12px;opacity:0;">
                  <div style="font-family:'JetBrains Mono',monospace;font-size:18px;letter-spacing:0.12em;color:#38BDF8;">TODAY</div>
                  <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:48px;color:#F4F4F2;margin-top:18px;line-height:1.12;">You got through it.</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m9-today",{{y:20,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t_now:.3f});')
            sfx_cues.append({"t": t_now, "file": "ding.wav", "gain": 0.13})

    scenes_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: 1920px; height: 1080px; overflow: hidden; background: #111216; }}
  #scenes-root {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: #111216; }}
  .scene {{ position: absolute; inset: 0; width: 1920px; height: 1080px; display: none; opacity: 0; overflow: hidden; }}
  .matte-dark {{ background: #111216; }}
  .broll-frame {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: #111216; }}
  .broll-img {{ position: absolute; inset: 0; width: 1920px; height: 1080px; object-fit: cover; transform-origin: center center; }}
  .broll-vig {{ position: absolute; inset: 0; pointer-events: none; background: radial-gradient(ellipse at center, rgba(17,18,22,0) 46%, rgba(17,18,22,0.58) 100%); }}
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
    (V / "scene_timeline.txt").write_text("\n".join(f"{b['id']:16s} | {b['s']:6.2f}s -> {b['e']:6.2f}s ({b['e']-b['s']:5.2f}s) | {b['kind']}" for b in expanded) + "\n", encoding="utf-8")

    # Classic channel lower captions: #F4F4F2 + #38BDF8 Montserrat Black 900!
    build_captions(words, hide_caps, total_dur)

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

    # 16 storyboard picks covering every visual beat + exact screenshot overlays
    sb_picks: list[dict] = []
    specs = [
        ("m1_inbox",      "abs",  min(max(2.0, t_bad_msg - 0.8), 8.0), "M1 · Good Week Inbox"),
        ("m1_inbox",      "abs",  min(t_bad_msg + 1.4, t_day_gone - 0.3), "M1 · Bad Message"),
        ("p_gone",        "frac", 0.65, "P · Whole Day Gone"),
        ("b_dinner",      "frac", 0.50, "B · Dinner + Cyan Cap"),
        ("m2_yt_mid",     "frac", 0.72, "M2 · Real YT Page (32)"),
        ("b_friends",     "frac", 0.50, "B · Out With Friends"),
        ("m3_fine_sms",   "frac", 0.82, "M3 · Fine Text Phone"),
        ("m4_10vs1",      "frac", 0.78, "M4 · 10 Good vs 1 Bad"),
        ("b_meeting",     "frac", 0.50, "B · Quiet in Meeting"),
        ("m5_words_head", "frac", 0.82, "M5 · Words vs Head"),
        ("m6_chat_ask",   "frac", 0.86, "M6 · Just Ask Chat"),
        ("m7_clock10",    "frac", 0.60, "M7 · 10:00 Clock"),
        ("b_sticky9",     "frac", 0.65, "B · Fix 9AM Sticky"),
        ("m8_realfacts",  "frac", 0.85, "M8 · Real Week Facts"),
        ("m9_oneyr",      "frac", 0.75, "M9 · 1 Yr Ago vs Today"),
        ("m10_yt_outro",  "frac", 0.72, "M10 · Real YT Outro (32)"),
    ]
    for kid, mode, val, lbl in specs:
        match = next((b for b in expanded if b["id"] == kid or b["id"] == f"{kid}_0"), None)
        if not match:
            continue
        ts = float(val) if mode == "abs" else (match["s"] + (match["e"] - match["s"]) * float(val))
        ts = round(min(total_dur - 0.25, max(0.15, ts)), 2)
        words_near = " ".join(w["w"] for w in words if ts - 0.7 <= w["s"] <= ts + 2.0)[:46]
        sb_picks.append({"id": kid, "label": lbl, "t": ts, "words": words_near})
    (V / "storyboard_picks.json").write_text(json.dumps(sb_picks, indent=2), encoding="utf-8")

    return total_dur, sfx_cues


def build_captions(words: list[dict], hide_caps: list[tuple[float, float]], total_dur: float) -> None:
    font56 = ImageFont.truetype(str(ASSETS / "fonts" / "Montserrat_900.ttf"), 56)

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
        txt_try = " ".join([x["w"].upper() for x in cur] + [w["w"].upper()])
        gap = (w["s"] - cur[-1]["e"]) if cur else 0.0
        px = font56.getlength(txt_try) + max(0, len(cur)) * 14
        if cur and (len(cur) >= 5 or len(txt_try) > 33 or px > 1520 or gap > 0.55):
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
        # Check exact font size fit so zero edge clipping
        line_u = " ".join(x["w"].upper() for x in ch)
        fsize = 56
        if font56.getlength(line_u) + max(0, len(ch) - 1) * 14 > 1580:
            fsize = 50
        spans = "".join(f'<span id="cw-{ci}-{wi}" class="cw">{esc(x["w"].upper())}</span>' for wi, x in enumerate(ch))
        divs.append(f'<div id="cap-{ci}" class="cap-line" style="font-size:{fsize}px;">{spans}</div>')
        ctl.append(f'tl.set("#cap-{ci}",{{opacity:1}},{t_in:.3f});')
        for wi, x in enumerate(ch):
            ctl.append(f'tl.set("#cw-{ci}-{wi}",{{color:CC,textShadow:SC}},{x["s"]:.3f});')
            ctl.append(f'tl.set("#cw-{ci}-{wi}",{{color:CW,textShadow:SW}},{max(x["s"]+0.08, x["e"]):.3f});')
        ctl.append(f'tl.set("#cap-{ci}",{{opacity:0}},{t_out:.3f});')

    # Toggle subtle dark bottom gradient scrim only on caption windows
    ctl.append('tl.set("#cap-scrim",{opacity:0},0.000);')
    for a, b in sorted(hide_caps):
        pass
    # Build clean active windows from chunks
    vis_spans: list[tuple[float, float]] = []
    for ci, ch in enumerate(chunks):
        t_in = ch[0]["s"]
        t_out = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else min(total_dur, ch[-1]["e"] + 0.35)
        t_out = min(t_out, ch[-1]["e"] + 0.45)
        if not vis_spans or t_in - vis_spans[-1][1] > 0.6:
            vis_spans.append((t_in, t_out))
        else:
            vis_spans[-1] = (vis_spans[-1][0], max(vis_spans[-1][1], t_out))
    for va, vb in vis_spans:
        ctl.append(f'tl.set("#cap-scrim",{{opacity:1}},{max(0.02, va-0.08):.3f});')
        ctl.append(f'tl.set("#cap-scrim",{{opacity:0}},{min(total_dur, vb+0.05):.3f});')

    caps_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: 1920px; height: 1080px; overflow: hidden; background: transparent; }}
  #caps-root {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; pointer-events: none; }}
  .cap-scrim {{ position: absolute; left: 0; right: 0; bottom: 0; height: 260px; opacity: 0; background: linear-gradient(180deg, rgba(17,18,22,0) 0%, rgba(17,18,22,0.52) 60%, rgba(17,18,22,0.82) 100%); }}
  .cap-wrap {{ position: absolute; left: 80px; right: 80px; top: 862px; height: 84px; }}
  .cap-line {{
    position: absolute; inset: 0;
    display: flex; align-items: center; justify-content: center; opacity: 0;
    font-family: "Montserrat", sans-serif; font-weight: 900; line-height: 1.04;
    letter-spacing: -0.02em; text-transform: uppercase; white-space: nowrap;
    gap: 14px;
  }}
  .cw {{
    display: inline-block; color: #F4F4F2;
    text-shadow: 0 6px 24px rgba(0,0,0,0.96), 0 2px 6px rgba(0,0,0,0.95), 0 0 2px rgba(0,0,0,0.95);
  }}
</style>
</head>
<body>
<div id="caps-root" data-composition-id="captions" data-start="0" data-duration="{total_dur:.3f}" data-width="1920" data-height="1080">
  <div class="cap-scrim" id="cap-scrim"></div>
  <div class="cap-wrap" data-layout-allow-overlap="true">
    {"".join(divs)}
  </div>
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  var tl = gsap.timeline({{ paused: true }});
  var CW = "#F4F4F2", CC = "#38BDF8";
  var SW = "0 6px 24px rgba(0,0,0,0.96), 0 2px 6px rgba(0,0,0,0.95), 0 0 2px rgba(0,0,0,0.95)";
  var SC = "0 0 28px rgba(56,189,248,0.88), 0 0 8px rgba(56,189,248,0.55), 0 4px 18px rgba(0,0,0,0.95)";
  {chr(10).join(ctl)}
  tl.set({{}}, {{}}, {total_dur:.3f});
  window.__timelines["captions"] = tl;
</script>
</body>
</html>"""
    (COMP / "captions.html").write_text(caps_html, encoding="utf-8")
    print(f"  Classic #F4F4F2 + #38BDF8 Montserrat captions built: {len(chunks)} chunks", flush=True)


# ---------------------------------------------------------------------------
# 4. BROADCAST AUDIO MIX (VOICE -14 LUFS, 'INSPIRED' MUSIC -31 dB BELOW VOICE)
# ---------------------------------------------------------------------------
def load_stereo(p: pathlib.Path, af: str | None = None) -> np.ndarray:
    tmp = AB / f"_tmp_{p.stem}.wav"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(p)]
    if af:
        cmd.extend(["-af", af])
    cmd.extend(["-ar", str(SR), "-ac", "2", str(tmp)])
    subprocess.run(cmd, check=True)
    data, _ = sf.read(str(tmp), dtype="float32", always_2d=True)
    tmp.unlink(missing_ok=True)
    return data[:, :2]


def mix_audio(total_dur: float, sfx_cues: list[dict]) -> None:
    AB.mkdir(parents=True, exist_ok=True)
    print("=== Step 4: Mixing Andrew voice (-14 LUFS) + 'Inspired' music (-31 dB under voice) ===", flush=True)
    voice_master = AB / "voice_master.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(AD / "voice_tight.wav"), "-af", "loudnorm=I=-14.0:TP=-1.5:LRA=8.0,aresample=48000", "-ar", str(SR), "-ac", "2", str(voice_master)])
    voice = load_stereo(voice_master)
    n_total = int(round(total_dur * SR))
    voice_pad = np.zeros((n_total, 2), dtype=np.float32)
    n_v = min(len(voice), n_total)
    voice_pad[:n_v] = voice[:n_v]

    v_mono = np.abs(voice_pad[:n_v]).mean(axis=1)
    active_samples = v_mono[v_mono > 0.012]
    v_rms = float(np.sqrt(np.mean(active_samples ** 2))) if active_samples.size > 0 else 0.12

    music_src = load_stereo(ASSETS / "music" / "incompetech_inspired.mp3", af="lowpass=f=4200,highpass=f=90")
    xf = int(4.0 * SR)
    loop_seg = music_src[int(8 * SR):] if len(music_src) > int(12 * SR) else music_src
    music = music_src.copy()
    while len(music) < n_total:
        t = np.linspace(0, np.pi / 2, xf, dtype=np.float32)[:, None]
        music = np.vstack([music[:-xf], music[-xf:] * np.cos(t) + loop_seg[:xf] * np.sin(t), loop_seg[xf:]])
    music = music[:n_total]
    m_rms = float(np.sqrt(np.mean(music ** 2)) + 1e-9)

    gain_speech = (v_rms * (10 ** (-31.0 / 20.0))) / m_rms
    gain_pause = (v_rms * (10 ** (-23.0 / 20.0))) / m_rms

    k = int(SR * 0.08)
    env = np.convolve(np.abs(voice_pad).mean(axis=1), np.ones(k, dtype=np.float32) / k, mode="same")
    step = 480
    env_ds = env[::step]
    sm = np.zeros_like(env_ds)
    st = 0.0
    for i, x in enumerate(env_ds):
        act = 1.0 if x > 0.010 else 0.0
        delta = act - st
        st += delta * (0.30 if delta > 0 else 0.025)
        sm[i] = st
    duck = np.interp(np.arange(n_total), np.arange(len(sm)) * step, sm).astype(np.float32)

    g_arr = gain_pause * (1.0 - duck) + gain_speech * duck
    t_arr = np.arange(n_total) / SR
    fade_in = np.minimum(1.0, t_arr / 1.0)
    fade_out = np.clip((total_dur - t_arr) / 3.0, 0.0, 1.0) ** 1.3
    music_bed = (music * (g_arr * fade_in * fade_out)[:, None]).astype(np.float32)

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
        clip = cache[c["file"]] * float(c.get("gain", 0.13))
        idx = int(round(tc * SR))
        end = min(n_total, idx + len(clip))
        sfx_bus[idx:end] += clip[:end - idx]
        last_t = tc
        used += 1

    pre = AB / "mix_pre.wav"
    sf.write(str(pre), np.clip(voice_pad + music_bed + sfx_bus, -0.99, 0.99), SR, subtype="FLOAT")
    final_wav = AB / "final_master.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(pre), "-af", "alimiter=limit=-1.5dB:attack=5:release=50", "-ar", str(SR), "-ac", "2", str(final_wav)])
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(final_wav), "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2", str(AB / "final_master.m4a")])
    pre.unlink(missing_ok=True)
    m_final_rms = float(np.sqrt(np.mean(music_bed[:n_v] ** 2)) + 1e-9)
    print(f"  Audio OK: voice_rms={20*math.log10(v_rms):.1f} dBFS | music_rms={20*math.log10(m_final_rms):.1f} dBFS | diff={20*math.log10(m_final_rms/v_rms):.1f} dB | sfx={used}", flush=True)


def write_metadata(total_dur: float, script_text: str) -> None:
    n_parts = 6
    step = total_dur / n_parts
    parts = [{"index": i, "start": round(i * step, 3), "end": round((i + 1) * step if i < n_parts - 1 else total_dur, 3)} for i in range(n_parts)]
    meta = {"title": TITLE, "slug": SLUG, "mp4_name": f"{SLUG}.mp4", "duration_sec": round(total_dur, 3), "words": len(script_text.split()), "parts": parts}
    (V / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (V / "shorts.md").write_text(
        "# 3 Ready-to-Cut Shorts\n\n"
        "1. **Hook Short (0:00–0:45):** \"All the good things you did this week? Gone because of one bad message.\"\n"
        "2. **10 Good vs 1 Bad Short (~1:35–2:20):** \"Someone can say ten good things... one dry text keeps us awake till midnight.\"\n"
        "3. **Ten-Minute Fix Short (~3:15–4:05):** \"Write down what you will fix tomorrow. Close the laptop. Tonight is for me.\"\n",
        encoding="utf-8",
    )
    (V / "YOUTUBE_UPLOAD.txt").write_text(
        f"TITLE:\n{TITLE}\n\nTHUMBNAIL TEXT: STILL STUCK\n\nDESCRIPTION:\n"
        "You had a good week, did your work, and helped people out — and then one short message ruined your whole evening.\n"
        "Here is an honest, calm talk about why one bad moment hurts so much and how to let it go tonight so you can sleep peacefully.\n\n"
        "Music Credit (CC BY 4.0):\n\"Inspired\" Kevin MacLeod (incompetech.com)\n"
        "Licensed under Creative Commons: By Attribution 4.0 License\nhttp://creativecommons.org/licenses/by/4.0/\n",
        encoding="utf-8",
    )


def main() -> None:
    generate_flux_images()
    script_text = SCRIPT_P.read_text(encoding="utf-8").strip()
    voice_dur = build_voice(script_text)
    words = load_words()
    print("=== Step 3: Building v5 Friend-to-Friend HyperFrames project ===", flush=True)
    total_dur, sfx_cues = build_project(words, voice_dur)
    mix_audio(total_dur, sfx_cues)
    write_metadata(total_dur, script_text)
    print(f"v5 READY: {total_dur:.2f}s ({total_dur/60:.2f} min)", flush=True)


if __name__ == "__main__":
    main()
