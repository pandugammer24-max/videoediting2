"""v4 HUMAN-EDITOR build for 'Why One Bad Comment Ruins Your Day'.
Dr tahira Rubab (@Psychology-dr-tahira · Everyday Psychology)

Fixes ALL 8 creator review items:
  1. ZERO AI-template look: NO .mg-grid blueprint, NO glowing neon cyan boxes, NO neon donut ring,
     NO filler empty 3-box card (m6_career deleted!). Solid matte film-charcoal (#0E0F12), real
     photography, crisp hairlines, warm ivory paper textures, subtle documentary typography.
  2. NO 5-7s held headline card: 'ONE FLAT MESSAGE' is <=2.6s, surrounded by fast 2.5-3.5s real-photo cuts.
  3. Authentic FULL-SCREEN YouTube Light Mode Channel Page (top bar, search, avatar, banner strip,
     tabs, real channel video grid with 4 real thumbnails, REAL live count 33 -> 34 subscribers!).
  4. Authentic printed academic journal page (m4_paper): warm ivory stock #F6F3EB, -0.6deg tilt over
     dimmed desk photo, 2-column abstract & review text, live YELLOW (#FDE047) + RED (#DC2626)
     marker highlight & underline sweeps.
  5. Deleted m6_career empty 3 boxes -> replaced with literal real-photo cinema cuts (conference room,
     late desk, glass tower, quiet dinner table).
  6. Replaced m8_timer neon donut ring -> real analog clock macro (s_15) with crisp off-white 10:00,
     yellow sticky note desk (s_16) with dark ink note, evening laptop (s_14), morning sun desk (s_17).
  7. Smart caption placement: subtle crisp lower captions ON for b-roll AND documentary graphics/paper/
     diagram/chat scenes; OFF ONLY for giant full-screen headline punches & full YouTube pages.
  8. Fixed loud music: voice normalized FIRST (-14 LUFS), 'Blue Paint' low-passed (4.2 kHz) and mixed
     ~12 dB quieter at -31 dB BELOW active speech RMS (-24 dB in silent pauses/outro)!
"""
from __future__ import annotations

import difflib
import html as H
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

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
MAX_HOLD = 4.25
LIVE_SUBS = 33

_NUM_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirty": "30",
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


def find_hf_bin() -> str:
    for cand in (
        shutil.which("hyperframes"),
        shutil.which("hyperframes.cmd"),
        str(pathlib.Path(os.environ.get("APPDATA", "")) / "npm" / "hyperframes.cmd"),
    ):
        if cand and pathlib.Path(cand).exists():
            return cand
    return "hyperframes"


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
        if hi == "19":
            if lo == "00":
                return "nineteen hundred"
            if lo.startswith("0"):
                return f"nineteen oh {ones[lo[1]]}"
            if lo in teens:
                return f"nineteen {teens[lo]}"
            return f"nineteen {tens.get(lo[0], '')}" + (f" {ones[lo[1]]}" if lo[1] != "0" else "")
        return y

    return re.sub(r"\b(?:19|20)\d{2}\b", _yr, text)


def chunk_script(text: str, max_words: int = 102) -> list[str]:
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


# ---------------------------------------------------------------------------
# 1. VOICE + PER-CHUNK FORCE-ALIGNED WHISPER (0 hallucinations / 0 skips)
# ---------------------------------------------------------------------------
def build_voice(script_text: str) -> float:
    AD.mkdir(parents=True, exist_ok=True)
    cdir = AD / "chunks"
    cdir.mkdir(parents=True, exist_ok=True)
    hf_bin = find_hf_bin()

    script_chunks = chunk_script(script_text, max_words=102)
    tts_chunks = [prepare_tts_text(sc) for sc in script_chunks]
    print(f"=== Step 1: Kokoro am_michael TTS ({len(script_text.split())}w -> {len(tts_chunks)} chunks) ===", flush=True)

    for i, ch in enumerate(tts_chunks):
        tp = cdir / f"c_{i:02d}.txt"
        rp = cdir / f"c_{i:02d}.wav"
        np_w = cdir / f"n_{i:02d}.wav"
        tp.write_text(ch, encoding="utf-8")
        c_wc = len(ch.split())
        min_exp = max(1.0, (c_wc / 290.0) * 60.0)
        for attempt in range(3):
            run_cmd([hf_bin, "tts", "--text-file", str(tp), "--voice", "am_michael", "--speed", "1.0", "-o", str(rp)])
            if probe_dur(rp) >= min_exp:
                break
            time.sleep(2)
        run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(rp), "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(np_w)])

    print("=== Step 2: Whisper forced alignment onto real script tokens ===", flush=True)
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
    join_list: list[pathlib.Path] = []
    cursor = 0.0
    for i, disp_txt in enumerate(script_chunks):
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
        raw_words: list[dict] = []
        exp_wc = len(disp_txt.split())
        for cfg in ({"beam_size": 5, "temperature": 0.0}, {"beam_size": 1, "temperature": 0.0}):
            segs_it, _ = wm.transcribe(pcm, word_timestamps=True, vad_filter=False, condition_on_previous_text=True, **cfg)
            cand = [{"w": w.word.strip(), "s": cursor + float(w.start), "e": cursor + float(w.end)} for sg in segs_it for w in (sg.words or []) if w.word.strip()]
            if len(cand) > len(raw_words):
                raw_words = cand
            if len(raw_words) >= int(exp_wc * 0.78):
                break
        ch_w = _align(raw_words, disp_txt, cursor, cursor + cdur)
        tight_segs.append({"start": round(cursor, 3), "end": round(cursor + cdur, 3), "text": " ".join(x["w"] for x in ch_w), "words": ch_w})
        join_list.append(tr_w)
        print(f"  [Align {i+1:02d}/{len(script_chunks):02d}] raw={len(raw_words):3d}/{exp_wc:3d} | {cursor:6.2f}s -> {cursor+cdur:6.2f}s", flush=True)
        cursor += cdur
        if i < len(script_chunks) - 1:
            gw = cdir / f"fg_{i:02d}.wav"
            run_cmd(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", "0.26", "-c:a", "pcm_s16le", str(gw)])
            join_list.append(gw)
            cursor += 0.26

    cf = cdir / "concat.txt"
    cf.write_text("\n".join(f"file '{p.resolve()}'" for p in join_list) + "\n", encoding="utf-8")
    tmp_j = AD / "voice_join.wav"
    tight_wav = AD / "voice_tight.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(cf), "-c:a", "pcm_s16le", str(tmp_j)])
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(tmp_j), "-af", "loudnorm=I=-14:TP=-1.5:LRA=7.0", "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(tight_wav)])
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


def find_anchor(words: list[dict], phrase: str, after_t: float = 0.0, max_jump: float = 52.0) -> float:
    toks = [norm_tok(x) for x in phrase.split() if norm_tok(x)]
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
                return words[i]["s"]
    raise RuntimeError(f"Anchor NOT found for {phrase!r} after {after_t:.2f}s")


# ---------------------------------------------------------------------------
# 2. AUTHENTIC FULL-SCREEN YOUTUBE LIGHT MODE CHANNEL PAGE (33 -> 34 live!)
# ---------------------------------------------------------------------------
def build_real_yt_channel_page(prefix: str, subs_now: int = LIVE_SUBS, highlight_next: bool = False) -> str:
    vids = [
        ("yt_v1.png", "5:30", "Why You Overthink Small Things", "Everyday Psychology · 1 week ago"),
        ("yt_v2.png", "5:14", "Why You Scroll at 1 AM", "Everyday Psychology · 2 weeks ago"),
        ("yt_v3.png", "6:12", "Why You Outgrow Your Old Life", "Everyday Psychology · 3 weeks ago"),
        ("yt_v4.png", "4:48", "Why Friends Drift After 25", "Everyday Psychology · 1 month ago"),
    ]
    vid_cards = "".join(
        f"""
        <div style="width:356px;">
          <div style="position:relative;width:356px;height:200px;border-radius:12px;overflow:hidden;background:#0F172A;">
            <img src="assets/img/{fn}" style="width:100%;height:100%;object-fit:cover;" />
            <div style="position:absolute;right:8px;bottom:8px;padding:3px 7px;border-radius:5px;background:rgba(0,0,0,0.84);color:#FFFFFF;font-family:Inter,sans-serif;font-weight:600;font-size:13px;">{dur}</div>
          </div>
          <div style="font-family:Inter,sans-serif;font-weight:700;font-size:17px;color:#0F0F0F;margin-top:10px;line-height:1.28;">{esc(ttl)}</div>
          <div style="font-family:Inter,sans-serif;font-weight:500;font-size:14px;color:#606060;margin-top:4px;">{esc(meta)}</div>
        </div>"""
        for fn, dur, ttl, meta in vids
    )
    next_banner = ""
    if highlight_next:
        next_banner = """
        <div style="position:absolute;right:126px;top:276px;display:flex;align-items:center;gap:12px;padding:10px 18px;border-radius:10px;background:#F8FAFC;border:1px solid #CBD5E1;max-width:520px;">
          <div style="width:8px;height:8px;border-radius:999px;background:#DC2626;flex-shrink:0;"></div>
          <div style="font-family:Inter,sans-serif;font-weight:600;font-size:15px;color:#0F0F0F;white-space:nowrap;">Next: <span style="color:#0284C7;">Why You Say Yes When You Mean No</span></div>
        </div>"""

    return f"""
    <div id="{prefix}-page" style="width:1920px;height:1080px;background:#FFFFFF;font-family:Inter,sans-serif;color:#0F0F0F;position:relative;overflow:hidden;">
      <!-- Authentic YouTube Top Navbar -->
      <div style="height:68px;padding:0 32px;display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #E5E7EB;background:#FFFFFF;">
        <div style="display:flex;align-items:center;gap:22px;">
          <div style="display:flex;flex-direction:column;gap:5px;width:22px;">
            <span style="height:2px;background:#0F0F0F;display:block;"></span>
            <span style="height:2px;background:#0F0F0F;display:block;"></span>
            <span style="height:2px;background:#0F0F0F;display:block;"></span>
          </div>
          <div style="display:flex;align-items:center;gap:7px;">
            <svg width="34" height="24" viewBox="0 0 34 24"><rect width="34" height="24" rx="6" fill="#FF0000"/><polygon points="14,7 23,12 14,17" fill="#FFFFFF"/></svg>
            <span style="font-family:Inter,sans-serif;font-weight:700;font-size:23px;letter-spacing:-0.04em;color:#0F0F0F;">YouTube</span>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:14px;">
          <div style="width:620px;height:44px;border:1px solid #D1D5DB;border-radius:999px;display:flex;align-items:center;justify-content:space-between;padding:0 0 0 22px;background:#FFFFFF;">
            <span style="font-size:17px;color:#0F0F0F;">Dr tahira Rubab</span>
            <div style="width:64px;height:44px;border-left:1px solid #D1D5DB;border-radius:0 999px 999px 0;background:#F8F8F8;display:flex;align-items:center;justify-content:center;">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0F0F0F" stroke-width="2"><circle cx="11" cy="11" r="7"/><line x1="20" y1="20" x2="16.2" y2="16.2"/></svg>
            </div>
          </div>
        </div>
        <div style="width:36px;height:36px;border-radius:999px;background:#0284C7;color:#FFFFFF;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:16px;">Y</div>
      </div>

      <!-- Clean Channel Banner Strip -->
      <div style="width:1668px;margin:22px auto 0;height:184px;border-radius:16px;background:linear-gradient(120deg,#0E1525 0%,#142740 55%,#0C3B59 100%);display:flex;align-items:center;justify-content:space-between;padding:0 64px;position:relative;overflow:hidden;">
        <div>
          <div style="font-family:Montserrat,sans-serif;font-weight:900;font-size:46px;color:#F4F4F2;letter-spacing:-0.02em;">EVERYDAY <span style="color:#38BDF8;">PSYCHOLOGY</span></div>
          <div style="font-family:Inter,sans-serif;font-weight:500;font-size:19px;color:#CBD5E1;margin-top:8px;">Clear, practical psychology for work, confidence &amp; real life.</div>
        </div>
        <div style="font-family:'JetBrains Mono',monospace;font-size:15px;letter-spacing:0.14em;color:#7DD3FC;">NEW GUIDE EVERY WEEK</div>
      </div>

      <!-- Channel Profile Row (EXACT Real-Time Subscriber Count 33 -> 34!) -->
      <div style="width:1668px;margin:26px auto 0;display:flex;align-items:center;gap:30px;position:relative;">
        <img src="assets/img/channel_avatar.png" style="width:146px;height:146px;border-radius:999px;object-fit:cover;border:2px solid #E5E7EB;flex-shrink:0;" />
        <div style="flex:1;">
          <div style="font-weight:700;font-size:42px;color:#0F0F0F;letter-spacing:-0.02em;line-height:1.12;">Dr tahira Rubab</div>
          <div style="font-size:19px;color:#606060;margin-top:8px;display:flex;align-items:center;gap:10px;">
            <span style="font-weight:600;color:#0F0F0F;">@Psychology-dr-tahira</span>
            <span>·</span>
            <span style="display:inline-flex;align-items:baseline;gap:6px;">
              <span style="position:relative;display:inline-block;width:30px;height:24px;overflow:hidden;vertical-align:bottom;">
                <span id="{prefix}-sub-old" style="position:absolute;left:0;top:0;font-weight:700;color:#0F0F0F;">{subs_now}</span>
                <span id="{prefix}-sub-new" style="position:absolute;left:0;top:24px;font-weight:700;color:#0F0F0F;">{subs_now + 1}</span>
              </span>
              <span style="color:#606060;">subscribers</span>
            </span>
            <span>·</span>
            <span>4 videos</span>
          </div>
          <div style="font-size:17px;color:#606060;margin-top:8px;">Practical psychology for working professionals in the UK, USA &amp; Canada.</div>
          <div style="margin-top:18px;display:flex;align-items:center;gap:12px;position:relative;">
            <div style="position:relative;width:152px;height:46px;">
              <div id="{prefix}-btn-sub" style="position:absolute;inset:0;border-radius:999px;background:#0F0F0F;color:#FFFFFF;font-weight:700;font-size:17px;display:flex;align-items:center;justify-content:center;">Subscribe</div>
              <div id="{prefix}-btn-done" style="position:absolute;inset:0;border-radius:999px;background:#F2F2F2;color:#0F0F0F;font-weight:700;font-size:16px;display:flex;align-items:center;justify-content:center;gap:7px;opacity:0;">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#0F0F0F" stroke-width="2.4"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
                Subscribed
              </div>
            </div>
            <div id="{prefix}-ripple" style="position:absolute;left:50px;top:0px;width:52px;height:52px;border-radius:999px;border:3px solid #DC2626;opacity:0;pointer-events:none;"></div>
            <svg id="{prefix}-cursor" width="34" height="34" viewBox="0 0 24 24" style="position:absolute;left:190px;top:66px;opacity:0;filter:drop-shadow(0 4px 8px rgba(0,0,0,0.32));"><path d="M4 2l16 10-7 2-3 8L4 2z" fill="#0F0F0F" stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round"/></svg>
          </div>
        </div>
      </div>
      {next_banner}

      <!-- Tabs Bar -->
      <div style="width:1668px;margin:28px auto 0;border-bottom:1px solid #E5E7EB;display:flex;gap:34px;font-weight:600;font-size:18px;color:#606060;">
        <div style="padding:12px 2px;color:#0F0F0F;border-bottom:3px solid #0F0F0F;">Videos</div>
        <div style="padding:12px 2px;">Shorts</div>
        <div style="padding:12px 2px;">Playlists</div>
        <div style="padding:12px 2px;">Posts</div>
      </div>

      <!-- Real Uploaded Videos Grid -->
      <div id="{prefix}-grid" style="width:1668px;margin:28px auto 0;display:flex;gap:38px;justify-content:space-between;">
        {vid_cards}
      </div>
    </div>"""


def add_yt_page_tweens(tl: list[str], prefix: str, t0: float, dur: float) -> None:
    tc = t0 + min(2.0, dur * 0.42)
    tl.append(f'tl.fromTo("#{prefix}-page",{{opacity:0}},{{opacity:1,duration:0.35,immediateRender:false}},{t0:.3f});')
    tl.append(f'tl.fromTo("#{prefix}-cursor",{{x:80,y:60,opacity:0}},{{x:-110,y:-44,opacity:1,duration:0.78,ease:"power3.out",immediateRender:false}},{tc-0.82:.3f});')
    tl.append(f'tl.to("#{prefix}-cursor",{{scale:0.80,duration:0.10,ease:"power2.in"}},{tc:.3f});')
    tl.append(f'tl.to("#{prefix}-cursor",{{scale:1.0,duration:0.16,ease:"power2.out"}},{tc+0.10:.3f});')
    tl.append(f'tl.to("#{prefix}-btn-sub",{{opacity:0,duration:0.12}},{tc+0.06:.3f});')
    tl.append(f'tl.fromTo("#{prefix}-btn-done",{{opacity:0,scale:0.92}},{{opacity:1,scale:1,duration:0.24,ease:"back.out(1.7)",immediateRender:false}},{tc+0.08:.3f});')
    tl.append(f'tl.fromTo("#{prefix}-ripple",{{scale:0.4,opacity:0.9}},{{scale:2.1,opacity:0,duration:0.55,ease:"power2.out",immediateRender:false}},{tc+0.06:.3f});')
    # Live subscriber roll 33 -> 34!
    tl.append(f'tl.to("#{prefix}-sub-old",{{y:-26,opacity:0,duration:0.32,ease:"power2.in"}},{tc+0.14:.3f});')
    tl.append(f'tl.to("#{prefix}-sub-new",{{y:-24,duration:0.36,ease:"back.out(1.6)"}},{tc+0.14:.3f});')
    tl.append(f'tl.to("#{prefix}-cursor",{{opacity:0,duration:0.4}},{tc+0.9:.3f});')


# ---------------------------------------------------------------------------
# 3. BUILD v4 HUMAN-EDITOR PROJECT
# ---------------------------------------------------------------------------
def build_project(manifest: dict, words: list[dict], voice_dur: float) -> tuple[float, list[dict]]:
    COMP.mkdir(parents=True, exist_ok=True)
    for sub in ("fonts", "sfx"):
        shutil.copytree(ASSETS / sub, PROJ / "assets" / sub, dirs_exist_ok=True)
    shutil.copy2(ASSETS / "gsap.min.js", PROJ / "assets" / "gsap.min.js")
    (PROJ / "assets" / "img").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ASSETS / "img" / "channel_avatar.png", PROJ / "assets" / "img" / "channel_avatar.png")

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
    t_quiet = find_anchor(words, "You stop raising your hand", t_cost_intro)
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
    t_ask_q = find_anchor(words, "So instead of replaying it", t_fix3)
    t_ans = find_anchor(words, "Watch what happens when you do that", t_ask_q)
    t_trade = find_anchor(words, "You just traded two days", t_ans)

    t_cb = find_anchor(words, "So think back to that Tuesday", t_trade)
    t_recap = find_anchor(words, "Put the exact words on paper", t_cb)
    t_stop_care = find_anchor(words, "You do not need to stop caring", t_recap)
    t_outro_cta = find_anchor(words, "If this helped subscribe", t_stop_care)

    total_dur = float(math.ceil((voice_dur + 9.0) / 6.0) * 6.0)
    t_outro_start = max(t_outro_cta - 0.15, voice_dur - 12.0)

    # STRICT human-editor timeline (ZERO 5-7s held headline, ZERO m6_career empty boxes!)
    raw_beats = [
        ("m1_inbox",     0.00,          "m1_inbox",     {"t_tue": t_tuesday, "t_van": t_vanish}),
        ("b_read4",      t_read4,       "broll",        {"img": "s_01", "mv": "zoom_in"}),
        ("b_car",        t_car,         "broll",        {"img": "s_02", "mv": "pan_right"}),
        ("b_dinner",     t_dinner,      "broll",        {"img": "s_03", "mv": "zoom_out"}),
        ("b_11pm",       t_11pm,        "broll",        {"img": "s_04", "mv": "pan_left"}),
        ("b_notweak",    t_notweak,     "broll",        {"img": "s_19", "mv": "zoom_in"}),
        # Short <= 2.6s punch beat (NO 15s stuck headline!)
        ("p_flat",       t_promise,     "punch",        {"l1": "ONE FLAT", "l2": "MESSAGE", "sub": "Why it hits harder"}),
        ("b_prom_cut",   t_promise+2.5, "broll",        {"img": "s_11", "mv": "pan_right"}),
        ("m2_yt_page",   t_sub_hook,    "m2_yt_page",   {}),

        ("b_fridin",     t_after_sub,   "broll",        {"img": "s_05", "mv": "pan_right"}),
        ("b_reltxt",     t_rel_txt,     "broll",        {"img": "s_06", "mv": "zoom_in"}),
        ("b_money",      t_money,       "broll",        {"img": "s_07", "mv": "pan_left"}),
        ("m3_timeline",  t_pattern,     "m3_timeline",  {"t_camp": find_anchor(words, "One bad thing sets up camp", t_pattern)}),
        ("b_fixpos",     t_fix_pos,     "broll",        {"img": "s_08", "mv": "zoom_out"}),

        ("m4_paper",     t_study,       "m4_paper",     {"t_title": t_study_title, "t_hl1": t_hl1, "t_hl2": t_hl2, "t_hl3": t_hl3, "t_hl4": t_hl4}),

        ("b_berry",      t_why_surv,    "broll",        {"img": "s_09", "mv": "pan_right"}),
        ("b_threat",     t_threat,      "broll",        {"img": "s_10", "mv": "zoom_in"}),
        ("m5_meter",     t_vol,         "m5_meter",     {"t_slack": t_cave_slack, "t_spot": t_spotlight}),

        # DELETED m6_career empty 3 boxes -> pure literal human-editor cinema cuts!
        ("b_cost_hall",  t_cost_intro,  "broll",        {"img": "s_11", "mv": "zoom_out"}),
        ("b_cost_meet",  t_quiet,       "broll",        {"img": "s_12", "mv": "pan_right"}),
        ("b_cost_draft", t_delay,       "broll",        {"img": "s_01", "mv": "zoom_in"}),
        ("b_cost_role",  t_avoid,       "broll",        {"img": "s_18", "mv": "pan_left"}),
        ("b_cost_home",  t_home,        "broll",        {"img": "s_03", "mv": "zoom_out"}),
        ("p_rent",       t_rent,        "punch",        {"l1": "DON'T PAY", "l2": "RENT ALL WEEK", "sub": "Learn the lesson · Move on"}),
        ("b_rent_cut",   t_rent + 2.6,  "broll",        {"img": "s_20", "mv": "zoom_in"}),

        ("b_3steps",     t_3steps,      "broll",        {"img": "s_12", "mv": "pan_left"}),
        ("m7_notebook",  t_fix1,        "m7_notebook",  {"t_paper": t_paper, "t_facts": t_facts}),
        ("b_fix1_end",   t_fix1_end,    "broll",        {"img": "s_13", "mv": "zoom_in"}),

        # DELETED neon donut timer -> real analog clock macro + real yellow sticky note + evening laptop!
        ("m8_clock",     t_fix2,        "m8_clock",     {"t_timer": t_timer}),
        ("b_sticky",     t_park,        "broll_note",   {"img": "s_16", "note": "Next step:\ntomorrow at 9 a.m."}),
        ("b_close_lap",  t_close_lap,   "broll",        {"img": "s_14", "mv": "zoom_out"}),
        ("b_slot9",      t_slot9,       "broll",        {"img": "s_17", "mv": "pan_right"}),

        ("m9_chat",      t_fix3,        "m9_chat",      {"t_ask": t_ask_q, "t_ans": t_ans, "t_trade": t_trade}),

        ("b_cb",         t_cb,          "broll",        {"img": "s_17", "mv": "zoom_in"}),
        ("m10_recap",    t_recap,       "m10_recap",    {"t_s2": find_anchor(words, "Give it ten minutes", t_recap), "t_s3": find_anchor(words, "And ask one plain question", t_recap)}),
        ("b_stopcare",   t_stop_care,   "broll",        {"img": "s_18", "mv": "zoom_out"}),
        ("m11_outro",    t_outro_start, "m11_outro",    {}),
    ]

    beats: list[dict] = []
    for bid, st, kind, pl in raw_beats:
        st_cl = max(0.0, min(total_dur - 0.5, float(st)))
        if beats and st_cl <= beats[-1]["s"] + 1.0:
            st_cl = beats[-1]["s"] + 1.4
        beats.append({"id": bid, "s": st_cl, "kind": kind, "pl": pl})

    expanded: list[dict] = []
    extra_imgs = ["s_20", "s_19", "s_08", "s_12", "s_14", "s_13", "s_17", "s_18", "s_01", "s_02", "s_05", "s_06", "s_07", "s_09", "s_10", "s_04"]
    ex_i = 0
    for i, b in enumerate(beats):
        end = beats[i + 1]["s"] if i + 1 < len(beats) else total_dur
        dur = end - b["s"]
        if b["kind"] == "broll" and dur > MAX_HOLD:
            n_parts = int(math.ceil(dur / 3.6))
            seg_d = dur / n_parts
            moves = ["zoom_in", "pan_right", "zoom_out", "pan_left"]
            for p in range(n_parts):
                img_id = b["pl"]["img"] if p == 0 else extra_imgs[ex_i % len(extra_imgs)]
                if p > 0:
                    ex_i += 1
                expanded.append({"id": f"{b['id']}_{p}", "s": b["s"] + p * seg_d, "e": b["s"] + (p + 1) * seg_d, "kind": "broll", "pl": {"img": img_id, "mv": moves[(i + p) % 4]}})
        else:
            b["e"] = end
            expanded.append(b)

    scene_divs: list[str] = []
    tl: list[str] = []
    sfx_cues: list[dict] = [{"t": 0.04, "file": "whoosh.wav", "gain": 0.12}]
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
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.02,x:0,y:0}},{{scale:1.11,x:-12,y:-6,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            elif mv == "zoom_out":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.12,x:8,y:-4}},{{scale:1.02,x:0,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            elif mv == "pan_right":
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.09,x:-34,y:0}},{{scale:1.09,x:34,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            else:
                tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.09,x:34,y:0}},{{scale:1.09,x:-34,y:0,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')

        elif kind == "broll_note":
            # Real yellow sticky note photo with crisp handwritten-feel dark ink text!
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <div class="broll-frame">
                <img id="{bid}-img" class="broll-img" src="assets/img/{pl["img"]}.jpg" />
                <div class="broll-vig"></div>
                <div id="{bid}-txt" style="position:absolute;left:50%;top:42%;transform:translate(-50%,-50%) rotate(-1.2deg);font-family:'Playfair Display',serif;font-weight:700;font-size:66px;color:#1C1917;text-align:center;line-height:1.18;opacity:0;">Next step:<br/>tomorrow at 9 a.m.</div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.02}},{{scale:1.08,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            tl.append(f'tl.fromTo("#{bid}-txt",{{opacity:0,y:16}},{{opacity:0.92,y:0,duration:0.45,ease:"expo.out",immediateRender:false}},{t0+0.25:.3f});')
            sfx_cues.append({"t": t0 + 0.15, "file": "page_turn.wav", "gain": 0.16})

        elif kind == "punch":
            # Short <=2.6s matte editorial headline — NO neon glow, NO .mg-grid, NO caption!
            hide_caps.append((t0, t1))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:relative;width:1920px;height:1080px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;">
                <div id="{bid}-l1" style="font-family:'Playfair Display',serif;font-weight:700;font-size:112px;color:#F3F1EA;letter-spacing:-0.02em;line-height:0.98;opacity:0;">{esc(pl["l1"])}</div>
                <div id="{bid}-l2" style="font-family:'Playfair Display',serif;font-style:italic;font-weight:600;font-size:118px;color:#FDE047;letter-spacing:-0.015em;line-height:1.04;opacity:0;">{esc(pl["l2"])}</div>
                <div id="{bid}-line" style="width:0px;height:3px;background:#DC2626;margin-top:24px;"></div>
                <div id="{bid}-sub" style="margin-top:20px;font-family:Inter,sans-serif;font-weight:500;font-size:28px;color:#A1A1AA;letter-spacing:0.04em;opacity:0;">{esc(pl["sub"])}</div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#{bid}-l1",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.38,ease:"expo.out",immediateRender:false}},{t0+0.05:.3f});')
            tl.append(f'tl.fromTo("#{bid}-l2",{{y:32,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t0+0.28:.3f});')
            tl.append(f'tl.to("#{bid}-line",{{width:"240px",duration:0.42,ease:"expo.out"}},{t0+0.42:.3f});')
            tl.append(f'tl.fromTo("#{bid}-sub",{{opacity:0}},{{opacity:1,duration:0.38}},{t0+0.62:.3f});')
            sfx_cues.append({"t": t0 + 0.05, "file": "hit.wav", "gain": 0.14})

        elif kind == "m1_inbox":
            hide_caps.append((t0, t1))
            t_tue = max(t0 + 2.8, min(t1 - 2.0, pl["t_tue"]))
            t_van = max(t_tue + 0.8, min(t1 - 0.8, pl["t_van"]))
            good_msgs = [
                ("SM", "#0284C7", "Sarah M.", "Client", "Thanks — really appreciate how fast this was."),
                ("AM", "#0F766E", "Alex", "Manager", "Deck looks clean. Ready for Friday."),
                ("SL", "#4338CA", "Sam", "Team", "Nice job on the vendor sheet."),
                ("MK", "#B45309", "Maya", "Design", "Love the new layout."),
                ("CD", "#15803D", "Chris", "Ops", "Everything ran smoothly today."),
                ("JR", "#0369A1", "Jordan", "Client", "Clear summary, thank you."),
                ("PP", "#6D28D9", "Priya", "Finance", "Numbers checked out perfectly."),
                ("OH", "#334155", "Omar", "Lead", "Great catch on that slide."),
                ("ER", "#047857", "Elena", "HR", "Strong feedback from the call."),
            ]
            rows = "".join(
                f'<div id="m1-r-{k}" style="display:flex;align-items:center;justify-content:space-between;padding:14px 28px;border-bottom:1px solid #E5E2D9;background:#FFFFFF;opacity:0;">'
                f'<div style="display:flex;align-items:center;gap:18px;min-width:0;">'
                f'<div style="width:40px;height:40px;border-radius:999px;background:{col};color:#FFFFFF;font-family:Inter,sans-serif;font-weight:700;font-size:15px;display:flex;align-items:center;justify-content:center;flex-shrink:0;">{ini}</div>'
                f'<div style="display:flex;align-items:baseline;gap:12px;white-space:nowrap;overflow:hidden;">'
                f'<span style="font-family:Inter,sans-serif;font-weight:700;font-size:21px;color:#111827;">{esc(snd)}</span>'
                f'<span style="font-family:Inter,sans-serif;font-weight:500;font-size:15px;color:#6B7280;">{esc(role)}</span>'
                f'<span style="font-family:Inter,sans-serif;font-weight:400;font-size:21px;color:#374151;">{esc(txt)}</span></div></div>'
                f'<div style="width:26px;height:26px;border-radius:999px;background:#DCFCE7;color:#15803D;font-family:Inter,sans-serif;font-weight:700;font-size:15px;display:flex;align-items:center;justify-content:center;flex-shrink:0;">✓</div></div>'
                for k, (ini, col, snd, role, txt) in enumerate(good_msgs)
            )
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <img src="assets/img/s_01.jpg" style="position:absolute;inset:0;width:1920px;height:1080px;object-fit:cover;filter:brightness(0.32) blur(4px);transform:scale(1.05);" />
              <div id="m1-list" style="position:absolute;left:300px;right:300px;top:50%;transform:translateY(-50%);background:#F6F3EB;border-radius:16px;overflow:hidden;box-shadow:0 44px 110px rgba(0,0,0,0.72), 0 0 0 1px rgba(0,0,0,0.08);">
                <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 28px;background:#F3F0E8;border-bottom:1px solid #DFDAD0;">
                  <div style="font-family:Inter,sans-serif;font-weight:700;font-size:18px;color:#111827;">Messages · This week</div>
                  <div style="font-family:Inter,sans-serif;font-weight:600;font-size:14px;color:#15803D;">9 positive notes</div>
                </div>
                {rows}
              </div>
              <div id="m1-bad" style="position:absolute;left:260px;right:260px;top:50%;transform:translateY(-50%);background:#F6F3EB;color:#111216;border-left:8px solid #DC2626;padding:54px 62px;box-shadow:0 42px 110px rgba(0,0,0,0.82);opacity:0;">
                <div style="font-family:Inter,sans-serif;font-weight:600;font-size:18px;letter-spacing:0.06em;color:#6B7280;margin-bottom:18px;">Tuesday, 4:15 PM</div>
                <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:56px;color:#111216;line-height:1.18;">“Not quite working.<br/>Can we rethink this?”</div>
              </div>
            </div>''')
            for k in range(len(good_msgs)):
                tl.append(f'tl.fromTo("#m1-r-{k}",{{opacity:0,y:10}},{{opacity:1,y:0,duration:0.24,ease:"power2.out",immediateRender:false}},{0.16 + k * 0.24:.3f});')
            tl.append(f'tl.to("#m1-list",{{opacity:0.14,scale:0.97,duration:0.45}},{t_tue:.3f});')
            tl.append(f'tl.fromTo("#m1-bad",{{y:30,opacity:0}},{{y:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{t_tue+0.06:.3f});')
            tl.append(f'tl.to("#m1-list",{{opacity:0,duration:0.35}},{t_van:.3f});')
            sfx_cues.append({"t": t_tue + 0.04, "file": "ping.wav", "gain": 0.16})

        elif kind == "m2_yt_page":
            hide_caps.append((t0, t1))
            scene_divs.append(f'<div id="{bid}" class="scene">{build_real_yt_channel_page("m2", LIVE_SUBS, highlight_next=False)}</div>')
            add_yt_page_tweens(tl, "m2", t0, dur)
            sfx_cues.append({"t": t0 + min(2.0, dur * 0.42) + 0.04, "file": "pop.wav", "gain": 0.16})
            sfx_cues.append({"t": t0 + min(2.0, dur * 0.42) + 0.20, "file": "ding.wav", "gain": 0.14})

        elif kind == "m3_timeline":
            # REAL-EDITOR matte editorial hairline timeline (NO grid, NO neon boxes!) + captions ON!
            t_camp = max(t0 + 1.0, min(t1 - 1.5, pl["t_camp"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:absolute;left:180px;right:180px;top:300px;">
                <div style="font-family:Inter,sans-serif;font-weight:500;font-size:18px;letter-spacing:0.12em;color:#71717A;margin-bottom:20px;">GOOD MOMENTS</div>
                <div style="position:relative;height:64px;border-bottom:1px solid #2C2E35;">
                  <div id="m3-g1" style="position:absolute;left:40px;top:6px;font-family:'Playfair Display',serif;font-style:italic;font-size:32px;color:#A1A1AA;">Client thank-you</div>
                  <div id="m3-g2" style="position:absolute;left:360px;top:6px;font-family:'Playfair Display',serif;font-style:italic;font-size:32px;color:#A1A1AA;">2 hours laughing</div>
                  <div id="m3-g3" style="position:absolute;left:690px;top:6px;font-family:'Playfair Display',serif;font-style:italic;font-size:32px;color:#A1A1AA;">Easy week</div>
                  <div id="m3-g4" style="position:absolute;left:960px;top:6px;font-family:'Playfair Display',serif;font-style:italic;font-size:32px;color:#A1A1AA;">On budget</div>
                </div>
              </div>
              <div style="position:absolute;left:180px;right:180px;top:495px;">
                <div style="font-family:Inter,sans-serif;font-weight:600;font-size:18px;letter-spacing:0.12em;color:#F87171;margin-bottom:46px;">ONE BAD COMMENT</div>
                <div style="position:relative;height:3px;background:#3F3F46;">
                  <div id="m3-bar" style="position:absolute;left:0;top:-1px;height:5px;width:0px;background:#DC2626;"></div>
                  <div id="m3-dot" style="position:absolute;left:0;top:-11px;width:24px;height:24px;border-radius:999px;background:#DC2626;opacity:0;"></div>
                </div>
                <div style="display:flex;justify-content:space-between;margin-top:20px;font-family:'JetBrains Mono',monospace;font-size:17px;color:#A1A1AA;">
                  <span>4:15 PM</span><span>7:30 PM</span><span style="color:#F87171;">11:00 PM · STILL THERE</span>
                </div>
              </div>
            </div>''')
            for idx_g in range(1, 5):
                tl.append(f'tl.fromTo("#m3-g{idx_g}",{{x:0,opacity:0.85}},{{x:420,opacity:0,duration:{max(1.8, dur*0.62):.3f},ease:"none",immediateRender:false}},{t0 + 0.15 + (idx_g-1)*0.25:.3f});')
            tl.append(f'tl.fromTo("#m3-dot",{{opacity:0,scale:0.5}},{{opacity:1,scale:1,duration:0.30,immediateRender:false}},{t_camp:.3f});')
            tl.append(f'tl.to("#m3-dot",{{x:1536,duration:{max(1.2, t1 - t_camp - 0.35):.3f},ease:"power2.out"}},{t_camp+0.15:.3f});')
            tl.append(f'tl.to("#m3-bar",{{width:"1560px",duration:{max(1.2, t1 - t_camp - 0.35):.3f},ease:"power2.out"}},{t_camp+0.15:.3f});')
            sfx_cues.append({"t": t_camp, "file": "hit.wav", "gain": 0.13})

        elif kind == "m4_paper":
            # AUTHENTIC PRINTED ACADEMIC JOURNAL PAGE over dimmed desk photo — YELLOW + RED marker highlights! Captions ON below!
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <img src="assets/img/s_13.jpg" style="position:absolute;inset:0;width:1920px;height:1080px;object-fit:cover;filter:brightness(0.24) blur(3px);transform:scale(1.04);" />
              <div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;padding-bottom:118px;">
                <div id="m4-page" style="width:1280px;background:#F6F3EB;padding:54px 72px 58px;box-shadow:0 44px 100px rgba(0,0,0,0.78), 0 2px 6px rgba(0,0,0,0.35);transform:rotate(-0.55deg);border:1px solid #DFD9CA;color:#1C1917;opacity:0;">
                  <div style="display:flex;justify-content:space-between;align-items:baseline;border-bottom:2px solid #1C1917;padding-bottom:10px;">
                    <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:21px;letter-spacing:0.10em;">REVIEW OF GENERAL PSYCHOLOGY</div>
                    <div style="font-family:'JetBrains Mono',monospace;font-size:14px;color:#57534E;">2001, Vol. 5, No. 4, 323–370</div>
                  </div>
                  <div style="font-family:'JetBrains Mono',monospace;font-size:12px;color:#78716C;letter-spacing:0.08em;margin-top:6px;">EDUCATIONAL PUBLISHING FOUNDATION · REVIEW ARTICLE</div>
                  <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:58px;line-height:1.08;color:#0C0A09;margin-top:26px;">
                    <span id="m4-hy" style="background-color:rgba(253,224,71,0.0);padding:2px 6px;border-radius:3px;">Bad Is Stronger Than Good</span>
                  </div>
                  <div style="font-family:Inter,sans-serif;font-weight:600;font-size:20px;color:#44403C;margin-top:14px;">Roy F. Baumeister et al.</div>
                  <div style="height:1px;background:#D6D0C2;margin:24px 0 22px;"></div>
                  <div style="display:flex;gap:48px;font-family:'Playfair Display',serif;font-size:23px;line-height:1.58;color:#292524;">
                    <div style="flex:1;">
                      <div style="font-family:Inter,sans-serif;font-weight:700;font-size:13px;letter-spacing:0.14em;color:#57534E;margin-bottom:10px;">ABSTRACT</div>
                      The greater power of bad events over good ones is found in everyday events, close relationships, and feedback. A bad mood <span id="m4-h1" style="background-color:rgba(253,224,71,0.0);padding:1px 3px;">lasts longer than a good mood</span> of the same size. Across dozens of areas, negative outcomes outweigh positive ones.
                    </div>
                    <div style="flex:1;">
                      <div style="font-family:Inter,sans-serif;font-weight:700;font-size:13px;letter-spacing:0.14em;color:#57534E;margin-bottom:10px;">CORE FINDINGS</div>
                      In workplace feedback, <span id="m4-h2" style="background-color:rgba(239,68,68,0.0);border-bottom:3px solid transparent;padding:1px 3px;">criticism pulls more attention than praise</span>. One rude moment <span id="m4-h3" style="background-color:rgba(239,68,68,0.0);border-bottom:3px solid transparent;padding:1px 3px;">breaks an impression far faster</span> than kindness builds it. Negative feedback is <span id="m4-h4" style="background-color:rgba(253,224,71,0.0);padding:1px 3px;">processed longer and in more detail</span>.
                    </div>
                  </div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m4-page",{{y:36,opacity:0,scale:0.96}},{{y:0,opacity:1,scale:1,duration:0.55,ease:"expo.out",immediateRender:false}},{t0+0.08:.3f});')
            tl.append(f'tl.to("#m4-hy",{{backgroundColor:"rgba(253,224,71,0.58)",duration:0.42}},{max(t0+0.6, pl["t_title"]):.3f});')
            tl.append(f'tl.to("#m4-h1",{{backgroundColor:"rgba(253,224,71,0.62)",duration:0.35}},{max(t0+1.2, pl["t_hl1"]):.3f});')
            tl.append(f'tl.to("#m4-h2",{{backgroundColor:"rgba(239,68,68,0.28)",borderBottomColor:"#DC2626",duration:0.35}},{max(t0+1.8, pl["t_hl2"]):.3f});')
            tl.append(f'tl.to("#m4-h3",{{backgroundColor:"rgba(239,68,68,0.28)",borderBottomColor:"#DC2626",duration:0.35}},{max(t0+2.4, pl["t_hl3"]):.3f});')
            tl.append(f'tl.to("#m4-h4",{{backgroundColor:"rgba(253,224,71,0.62)",duration:0.35}},{max(t0+3.0, pl["t_hl4"]):.3f});')
            sfx_cues.append({"t": t0 + 0.06, "file": "page_turn.wav", "gain": 0.20})

        elif kind == "m5_meter":
            # Clean matte documentary split + minimal flat bar (NO grid, NO glowing SaaS boxes!) + captions ON!
            t_slack = max(t0 + 1.2, min(t1 - 2.0, pl["t_slack"]))
            t_spot = max(t_slack + 0.8, min(t1 - 0.8, pl["t_spot"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:absolute;left:200px;right:200px;top:210px;display:flex;align-items:stretch;">
                <div style="flex:1;padding-right:64px;border-right:1px solid #2E3038;">
                  <div style="font-family:Inter,sans-serif;font-weight:600;font-size:17px;letter-spacing:0.12em;color:#9CA3AF;">MISSED BERRY PATCH</div>
                  <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:50px;color:#F3F1EA;margin-top:14px;">Miss a snack.</div>
                  <div style="font-family:Inter,sans-serif;font-size:24px;color:#A1A1AA;margin-top:10px;">Try again tomorrow.</div>
                </div>
                <div style="flex:1;padding-left:64px;">
                  <div style="font-family:Inter,sans-serif;font-weight:600;font-size:17px;letter-spacing:0.12em;color:#F87171;">THREAT · OR BLUNT SLACK</div>
                  <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:50px;color:#F3F1EA;margin-top:14px;">Full survival alert.</div>
                  <div style="font-family:Inter,sans-serif;font-size:24px;color:#FCA5A5;margin-top:10px;">Volume slams to max.</div>
                </div>
              </div>
              <div style="position:absolute;left:200px;right:200px;top:510px;">
                <div style="display:flex;justify-content:space-between;margin-bottom:14px;font-family:'JetBrains Mono',monospace;font-size:18px;letter-spacing:0.10em;">
                  <span style="color:#A1A1AA;">ALARM LEVEL</span>
                  <span id="m5-lbl-max" style="color:#EF4444;opacity:0;">MAX ALARM</span>
                </div>
                <div style="width:100%;height:14px;background:#26272E;overflow:hidden;">
                  <div id="m5-fill" style="width:16%;height:100%;background:#FDE047;"></div>
                </div>
                <div id="m5-msg" style="margin-top:26px;font-family:'Playfair Display',serif;font-style:italic;font-size:34px;color:#F3F1EA;opacity:0;">“Can we rethink this?” triggers the exact same alarm.</div>
              </div>
            </div>''')
            tl.append(f'tl.to("#m5-fill",{{width:"98%",backgroundColor:"#DC2626",duration:0.55,ease:"expo.out"}},{t_slack:.3f});')
            tl.append(f'tl.to("#m5-lbl-max",{{opacity:1,duration:0.25}},{t_slack+0.15:.3f});')
            tl.append(f'tl.fromTo("#m5-msg",{{y:14,opacity:0}},{{y:0,opacity:1,duration:0.42,immediateRender:false}},{t_spot:.3f});')
            sfx_cues.append({"t": t_slack, "file": "beam_drop.wav", "gain": 0.13})

        elif kind == "m7_notebook":
            # Authentic open warm-ivory notebook spread over dimmed desk photo + RED strikeout + YELLOW facts! Captions ON!
            t_p = max(t0 + 1.0, min(t1 - 2.0, pl["t_paper"]))
            t_f = max(t_p + 0.8, min(t1 - 0.8, pl["t_facts"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <img src="assets/img/s_13.jpg" style="position:absolute;inset:0;width:1920px;height:1080px;object-fit:cover;filter:brightness(0.24) blur(3px);transform:scale(1.04);" />
              <div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;padding-bottom:118px;">
                <div id="m7-book" style="width:1320px;height:590px;background:#F6F3EB;box-shadow:0 44px 100px rgba(0,0,0,0.78);display:flex;position:relative;border:1px solid #DCD6C7;transform:rotate(0.35deg);opacity:0;">
                  <div style="position:absolute;left:50%;top:0;bottom:0;width:28px;margin-left:-14px;background:linear-gradient(90deg,rgba(0,0,0,0.0),rgba(0,0,0,0.12),rgba(0,0,0,0.0));"></div>
                  <div style="flex:1;padding:52px 58px;">
                    <div style="font-family:Inter,sans-serif;font-weight:700;font-size:15px;letter-spacing:0.14em;color:#57534E;">EXACT WORDS SENT</div>
                    <div style="margin-top:26px;font-family:'Playfair Display',serif;font-weight:700;font-size:38px;color:#111216;line-height:1.25;">“Can we rethink slide four?”</div>
                    <div id="m7-facts" style="margin-top:68px;opacity:0;">
                      <div style="font-family:Inter,sans-serif;font-weight:700;font-size:14px;letter-spacing:0.14em;color:#57534E;margin-bottom:16px;">TWO REAL FACTS THIS WEEK</div>
                      <div style="font-family:Inter,sans-serif;font-weight:600;font-size:25px;color:#1C1917;line-height:1.7;">
                        <span style="background:rgba(253,224,71,0.58);padding:2px 6px;">✓ Finished task ahead of time</span><br/>
                        <span style="background:rgba(253,224,71,0.58);padding:2px 6px;">✓ Client thank-you message</span>
                      </div>
                    </div>
                  </div>
                  <div style="flex:1;padding:52px 58px;">
                    <div style="font-family:Inter,sans-serif;font-weight:700;font-size:15px;letter-spacing:0.14em;color:#DC2626;">STORY YOUR HEAD ADDED</div>
                    <div style="position:relative;margin-top:26px;font-family:'Playfair Display',serif;font-style:italic;font-size:36px;color:#7F1D1D;line-height:1.32;">
                      “My manager thinks I am incompetent, and everyone else sees it too.”
                      <div id="m7-strike" style="position:absolute;left:-6px;right:-6px;top:52%;height:5px;background:#DC2626;transform:scaleX(0);transform-origin:left center;"></div>
                    </div>
                  </div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m7-book",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.48,ease:"expo.out",immediateRender:false}},{t0+0.08:.3f});')
            tl.append(f'tl.to("#m7-strike",{{scaleX:1,duration:0.42,ease:"power3.out"}},{t_p:.3f});')
            tl.append(f'tl.fromTo("#m7-facts",{{y:16,opacity:0}},{{y:0,opacity:1,duration:0.45,immediateRender:false}},{t_f:.3f});')
            sfx_cues.append({"t": t0 + 0.05, "file": "page_turn.wav", "gain": 0.18})
            sfx_cues.append({"t": t_p, "file": "slash.wav", "gain": 0.13})

        elif kind == "m8_clock":
            # REAL analog desk clock photo (s_15.jpg) + clean off-white 10:00 (NO neon donut ring!) + captions ON!
            scene_divs.append(f'''
            <div id="{bid}" class="scene">
              <div class="broll-frame">
                <img id="{bid}-img" class="broll-img" src="assets/img/s_15.jpg" style="filter:brightness(0.55);" />
                <div class="broll-vig"></div>
                <div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;padding-bottom:96px;text-align:center;">
                  <div style="font-family:'Playfair Display',serif;font-weight:700;font-size:158px;color:#F3F1EA;letter-spacing:-0.02em;text-shadow:0 12px 40px rgba(0,0,0,0.85);">10:00</div>
                  <div style="font-family:Inter,sans-serif;font-weight:500;font-size:28px;color:#E5E5E5;margin-top:6px;text-shadow:0 4px 16px rgba(0,0,0,0.85);">Fix the mistake · or write one lesson</div>
                </div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#{bid}-img",{{scale:1.02}},{{scale:1.10,duration:{dur:.3f},ease:"none",immediateRender:false}},{t0:.3f});')
            sfx_cues.append({"t": max(t0 + 0.5, pl["t_timer"]), "file": "dial_tick.wav", "gain": 0.13})

        elif kind == "m9_chat":
            # Minimal authentic chat thread on matte charcoal (NO grid, NO neon glow!) + captions ON!
            t_ask = max(t0 + 1.0, min(t1 - 2.2, pl["t_ask"]))
            t_ans = max(t_ask + 1.0, min(t1 - 1.0, pl["t_ans"]))
            t_tr = max(t_ans + 0.5, min(t1 - 0.5, pl["t_trade"]))
            scene_divs.append(f'''
            <div id="{bid}" class="scene matte-dark">
              <div style="position:absolute;left:380px;right:380px;top:44%;transform:translateY(-50%);display:flex;flex-direction:column;gap:26px;">
                <div id="m9-c1" style="align-self:flex-start;max-width:680px;padding:24px 30px;border-radius:18px 18px 18px 4px;background:#26272E;color:#F3F1EA;font-family:Inter,sans-serif;font-weight:500;font-size:29px;opacity:0;">“Not quite working. Feels off.”</div>
                <div id="m9-c2" style="align-self:flex-end;max-width:780px;padding:24px 30px;border-radius:18px 18px 4px 18px;background:#F6F3EB;color:#111216;font-family:Inter,sans-serif;font-weight:600;font-size:28px;opacity:0;">“Got it. Which specific part felt off so I can fix the right thing?”</div>
                <div id="m9-c3" style="align-self:flex-start;max-width:760px;padding:24px 30px;border-radius:18px 18px 18px 4px;background:#26272E;border-left:5px solid #FDE047;color:#F3F1EA;font-family:Inter,sans-serif;font-weight:500;font-size:28px;opacity:0;">“Just update one number on slide four — section was a bit long.”</div>
                <div id="m9-tr" style="align-self:center;margin-top:10px;font-family:'JetBrains Mono',monospace;font-size:20px;color:#A1A1AA;opacity:0;">2 DAYS OF STRESS &nbsp;→&nbsp; <span style="color:#FDE047;">30-SECOND ANSWER</span></div>
              </div>
            </div>''')
            tl.append(f'tl.fromTo("#m9-c1",{{y:18,opacity:0}},{{y:0,opacity:1,duration:0.38,immediateRender:false}},{t0+0.15:.3f});')
            tl.append(f'tl.fromTo("#m9-c2",{{y:18,opacity:0}},{{y:0,opacity:1,duration:0.40,immediateRender:false}},{t_ask:.3f});')
            tl.append(f'tl.fromTo("#m9-c3",{{y:18,opacity:0}},{{y:0,opacity:1,duration:0.40,immediateRender:false}},{t_ans:.3f});')
            tl.append(f'tl.fromTo("#m9-tr",{{opacity:0}},{{opacity:1,duration:0.38}},{t_tr:.3f});')
            sfx_cues.append({"t": t_ask, "file": "ping.wav", "gain": 0.13})

        elif kind == "m10_recap":
            hide_caps.append((t0, t1))
            rows = [
                ("m10-1", "01", "Exact words on paper", t0 + 0.12),
                ("m10-2", "02", "Ten minutes, then park to 9 a.m.", max(t0 + 1.0, pl["t_s2"])),
                ("m10-3", "03", "Ask one plain question", max(t0 + 1.8, pl["t_s3"])),
            ]
            r_html = "".join(
                f'<div id="{rid}" style="display:flex;align-items:baseline;gap:36px;padding:28px 0;border-bottom:1px solid #2A2C34;opacity:0;">'
                f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:28px;color:#FDE047;">{num}</span>'
                f'<span style="font-family:\'Playfair Display\',serif;font-weight:700;font-size:50px;color:#F3F1EA;">{esc(txt)}</span></div>'
                for rid, num, txt, _ in rows
            )
            scene_divs.append(f'<div id="{bid}" class="scene matte-dark"><div style="position:absolute;left:320px;right:320px;top:50%;transform:translateY(-50%);">{r_html}</div></div>')
            for rid, _, _, rt in rows:
                tl.append(f'tl.fromTo("#{rid}",{{x:-20,opacity:0}},{{x:0,opacity:1,duration:0.42,ease:"expo.out",immediateRender:false}},{rt:.3f});')
                sfx_cues.append({"t": rt, "file": "pop.wav", "gain": 0.12})

        elif kind == "m11_outro":
            hide_caps.append((t0, total_dur + 1.0))
            scene_divs.append(f'<div id="{bid}" class="scene">{build_real_yt_channel_page("m11", LIVE_SUBS, highlight_next=True)}</div>')
            add_yt_page_tweens(tl, "m11", t0, dur)
            sfx_cues.append({"t": t0 + min(2.0, dur * 0.42) + 0.04, "file": "pop.wav", "gain": 0.16})
            sfx_cues.append({"t": t0 + min(2.0, dur * 0.42) + 0.20, "file": "ding.wav", "gain": 0.14})

    scenes_html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{ width: 1920px; height: 1080px; overflow: hidden; background: #0E0F12; }}
  #scenes-root {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: #0E0F12; }}
  .scene {{ position: absolute; inset: 0; width: 1920px; height: 1080px; display: none; opacity: 0; overflow: hidden; }}
  .matte-dark {{ background: #0E0F12; }}
  .broll-frame {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: #0E0F12; }}
  .broll-img {{ position: absolute; inset: 0; width: 1920px; height: 1080px; object-fit: cover; transform-origin: center center; }}
  .broll-vig {{ position: absolute; inset: 0; pointer-events: none; background: linear-gradient(180deg, rgba(10,11,14,0.16) 0%, rgba(10,11,14,0.04) 52%, rgba(10,11,14,0.72) 100%); }}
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

    # Timeline sanity asserts
    m1_end = next(b["e"] for b in expanded if b["id"] == "m1_inbox")
    p_flat = next(b for b in expanded if b["id"] == "p_flat")
    assert m1_end <= 28.0, f"m1_inbox ended too late: {m1_end:.2f}s"
    assert (p_flat["e"] - p_flat["s"]) <= 3.1, f"p_flat held too long: {p_flat['e']-p_flat['s']:.2f}s"
    (V / "scene_timeline.txt").write_text("\n".join(f"{b['id']:16s} | {b['s']:6.2f}s -> {b['e']:6.2f}s ({b['e']-b['s']:5.2f}s) | {b['kind']}" for b in expanded) + "\n", encoding="utf-8")

    # Subtle human-editor lower captions (ON during b-roll + paper + diagrams + chat; OFF only on giant punches & YT pages)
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
      html, body {{ margin: 0; width: 1920px; height: 1080px; overflow: hidden; background: #0E0F12; }}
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

    # 16 storyboard picks covering every single redesigned scene!
    sb_picks: list[dict] = []
    specs = [
        ("m1_inbox", "abs", min(max(2.6, t_tuesday - 0.55), 10.0), "M1 · 9 Good Rows"),
        ("m1_inbox", "abs", min(t_tuesday + 1.5, m1_end - 0.4), "M1 · Tuesday Email"),
        ("p_flat", "frac", 0.65, "P · One Flat (2.5s)"),
        ("m2_yt_page", "frac", 0.72, "M2 · YouTube Page (34)"),
        ("b_fridin", "frac", 0.50, "B · Friday Dinner"),
        ("m3_timeline", "frac", 0.76, "M3 · Editorial Line"),
        ("m4_paper", "frac", 0.78, "M4 · Journal (Y+R)"),
        ("m5_meter", "frac", 0.80, "M5 · Alarm + Captions"),
        ("b_cost_meet", "frac", 0.50, "B · Meeting Room"),
        ("b_cost_role", "frac", 0.50, "B · Glass Tower"),
        ("m7_notebook", "frac", 0.82, "M7 · Open Notebook"),
        ("m8_clock", "frac", 0.55, "M8 · Analog 10:00"),
        ("b_sticky", "frac", 0.65, "B · Sticky Note 9 AM"),
        ("m9_chat", "frac", 0.85, "M9 · Clean Chat"),
        ("m10_recap", "frac", 0.85, "M10 · Editorial Recap"),
        ("m11_outro", "frac", 0.72, "M11 · YT Outro (34)"),
    ]
    for kid, mode, val, lbl in specs:
        match = next((b for b in expanded if b["id"] == kid or b["id"] == f"{kid}_0"), None)
        if not match:
            continue
        ts = float(val) if mode == "abs" else (match["s"] + (match["e"] - match["s"]) * float(val))
        ts = round(min(total_dur - 0.25, max(0.15, ts)), 2)
        words_near = " ".join(w["w"] for w in words if ts - 0.8 <= w["s"] <= ts + 2.2)[:48]
        sb_picks.append({"id": kid, "label": lbl, "t": ts, "words": words_near})
    (V / "storyboard_picks.json").write_text(json.dumps(sb_picks, indent=2), encoding="utf-8")

    return total_dur, sfx_cues


def build_captions(words: list[dict], hide_caps: list[tuple[float, float]], total_dur: float) -> None:
    font = ImageFont.truetype(str(ASSETS / "fonts" / "Inter_700.ttf"), 46)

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
        txt_try = " ".join([x["w"] for x in cur] + [w["w"]])
        gap = (w["s"] - cur[-1]["e"]) if cur else 0.0
        px = font.getlength(txt_try) + max(0, len(cur)) * 10
        if cur and (len(cur) >= 6 or len(txt_try) > 38 or px > 1480 or gap > 0.55):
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
        spans = "".join(f'<span id="cw-{ci}-{wi}" class="cw">{esc(x["w"])}</span>' for wi, x in enumerate(ch))
        divs.append(f'<div id="cap-{ci}" class="cap-line">{spans}</div>')
        ctl.append(f'tl.set("#cap-{ci}",{{display:"flex",opacity:1}},{t_in:.3f});')
        for wi, x in enumerate(ch):
            ctl.append(f'tl.set("#cw-{ci}-{wi}",{{color:"#FDE047"}},{x["s"]:.3f});')
            ctl.append(f'tl.set("#cw-{ci}-{wi}",{{color:"#F3F1EA"}},{max(x["s"]+0.08, x["e"]):.3f});')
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
    position: absolute; left: 100px; right: 100px; top: 924px;
    display: none; opacity: 0; align-items: center; justify-content: center;
    gap: 11px; flex-wrap: nowrap; white-space: nowrap;
  }}
  .cw {{
    font-family: "Inter", sans-serif; font-weight: 700; font-size: 46px;
    letter-spacing: -0.01em; line-height: 1.15; color: #F3F1EA;
    text-shadow: 0 3px 14px rgba(0,0,0,0.92), 0 1px 3px rgba(0,0,0,0.95);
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
    print(f"  Editorial captions built: {len(chunks)} chunks", flush=True)


# ---------------------------------------------------------------------------
# 4. BROADCAST AUDIO MIX (VOICE FRONT & CENTER, MUSIC -31 dB BELOW VOICE!)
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
    print("=== Step 4: Mixing quiet-underscore broadcast audio (voice -14 LUFS, music -31 dB under voice!) ===", flush=True)
    voice_master = AB / "voice_master.wav"
    run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(AD / "voice_tight.wav"), "-af", "loudnorm=I=-14:TP=-1.5:LRA=7.0,aresample=48000", "-ar", str(SR), "-ac", "2", str(voice_master)])
    voice = load_stereo(voice_master)
    n_total = int(round(total_dur * SR))
    voice_pad = np.zeros((n_total, 2), dtype=np.float32)
    n_v = min(len(voice), n_total)
    voice_pad[:n_v] = voice[:n_v]

    # Measure TRUE active speech RMS (ignoring silence)
    v_mono = np.abs(voice_pad[:n_v]).mean(axis=1)
    active_samples = v_mono[v_mono > 0.012]
    v_rms = float(np.sqrt(np.mean(active_samples ** 2))) if active_samples.size > 0 else 0.12

    # Low-pass music at 4.2 kHz so melody never clashes with speech consonants!
    music_src = load_stereo(ASSETS / "music" / "incompetech_blue_paint.mp3", af="lowpass=f=4200,highpass=f=90")
    xf = int(4.5 * SR)
    loop_seg = music_src[int(8 * SR):] if len(music_src) > int(12 * SR) else music_src
    music = music_src.copy()
    while len(music) < n_total:
        t = np.linspace(0, np.pi / 2, xf, dtype=np.float32)[:, None]
        music = np.vstack([music[:-xf], music[-xf:] * np.cos(t) + loop_seg[:xf] * np.sin(t), loop_seg[xf:]])
    music = music[:n_total]
    m_rms = float(np.sqrt(np.mean(music ** 2)) + 1e-9)

    # EXACT relative target: -31 dB below active speech during voice, -24 dB in silent pauses/outro!
    gain_speech = (v_rms * (10 ** (-31.0 / 20.0))) / m_rms
    gain_pause = (v_rms * (10 ** (-24.0 / 20.0))) / m_rms

    k = int(SR * 0.08)
    env = np.convolve(np.abs(voice_pad).mean(axis=1), np.ones(k, dtype=np.float32) / k, mode="same")
    step = 480
    env_ds = env[::step]
    sm = np.zeros_like(env_ds)
    st = 0.0
    for i, x in enumerate(env_ds):
        act = 1.0 if x > 0.010 else 0.0
        st += (active := act - st) * (0.30 if active > 0 else 0.025)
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


def write_metadata(manifest: dict, total_dur: float, script_text: str) -> None:
    n_parts = 6
    step = total_dur / n_parts
    parts = [{"index": i, "start": round(i * step, 3), "end": round((i + 1) * step if i < n_parts - 1 else total_dur, 3)} for i in range(n_parts)]
    meta = {"title": manifest["title"], "slug": manifest["slug"], "mp4_name": f"{manifest['slug']}.mp4", "duration_sec": round(total_dur, 3), "words": len(script_text.split()), "parts": parts}
    (V / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (V / "shorts.md").write_text(
        "# 3 Ready-to-Cut Shorts\n\n"
        "1. **Hook Short (0:00–0:48):** \"Nine good messages vanish after one blunt line on Tuesday.\"\n"
        "2. **Science Short (~2:05–2:55):** \"Roy Baumeister (2001): Bad Is Stronger Than Good.\"\n"
        "3. **Tactical Fix Short (~5:30–6:20):** \"Ask one plain question instead of guessing for 3 days.\"\n",
        encoding="utf-8",
    )
    (V / "YOUTUBE_UPLOAD.txt").write_text(
        f"TITLE:\n{manifest['title']}\n\nTHUMBNAIL TEXT: STILL STUCK\n\nDESCRIPTION:\n"
        "You get nine good messages at work this week — and then one blunt line ruins your whole evening.\n"
        "Based on psychologist Roy Baumeister and his team's 2001 paper, \"Bad Is Stronger Than Good\" "
        "(Review of General Psychology, Vol. 5, No. 4), negative feedback hits harder and lasts longer.\n\n"
        "Music Credit (CC BY 4.0):\n\"Blue Paint\" Kevin MacLeod (incompetech.com)\n"
        "Licensed under Creative Commons: By Attribution 4.0 License\nhttp://creativecommons.org/licenses/by/4.0/\n",
        encoding="utf-8",
    )


def main() -> None:
    manifest = json.loads(PROMPTS_P.read_text(encoding="utf-8"))
    script_text = SCRIPT_P.read_text(encoding="utf-8").strip()
    voice_dur = build_voice(script_text)
    words = load_words()
    print("=== Step 3: Building human-editor v4 HyperFrames project ===", flush=True)
    total_dur, sfx_cues = build_project(manifest, words, voice_dur)
    mix_audio(total_dur, sfx_cues)
    write_metadata(manifest, total_dur, script_text)
    print(f"v4 READY: {total_dur:.2f}s ({total_dur/60:.2f} min)", flush=True)


if __name__ == "__main__":
    main()
