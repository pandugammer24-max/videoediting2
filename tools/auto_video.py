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


def _chunk_script_words(script_text: str, max_words: int = 120) -> list[str]:
    """Split script into natural sentence-boundary chunks so TTS and LLM planning never truncate long scripts."""
    sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", script_text.replace("\n", " ")) if s.strip()]
    if not sentences:
        return [script_text.strip()] if script_text.strip() else []
    chunks: list[str] = []
    cur: list[str] = []
    cur_wc = 0
    for sent in sentences:
        sw = len(sent.split())
        if sw > max_words:
            # Split extra-long run-on sentence on clauses or word chunks
            sub_parts = [p.strip() for p in re.split(r"(?<=[,;:])\s+", sent) if p.strip()]
            expanded: list[str] = []
            for sp in sub_parts:
                sp_words = sp.split()
                if len(sp_words) > max_words:
                    for i in range(0, len(sp_words), max_words):
                        expanded.append(" ".join(sp_words[i:i + max_words]))
                else:
                    expanded.append(sp)
            for ex in expanded:
                ew = len(ex.split())
                if cur and cur_wc + ew > max_words:
                    chunks.append(" ".join(cur))
                    cur, cur_wc = [ex], ew
                else:
                    cur.append(ex)
                    cur_wc += ew
            continue
        if cur and cur_wc + sw > max_words:
            chunks.append(" ".join(cur))
            cur, cur_wc = [sent], sw
        else:
            cur.append(sent)
            cur_wc += sw
    if cur:
        chunks.append(" ".join(cur))
    return chunks


def _probe_duration(path: pathlib.Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out)


def synthesize_tts_chunked(script_text: str, audio_dir: pathlib.Path, hf_bin: str) -> tuple[pathlib.Path, pathlib.Path, float]:
    """Synthesize unlimited-length narration in ~120-word chunks and concat cleanly with FFmpeg."""
    chunks = _chunk_script_words(script_text, max_words=120)
    chunk_dir = audio_dir / "chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    wav_paths: list[pathlib.Path] = []
    norm_paths: list[pathlib.Path] = []
    total_words = len(script_text.split())
    print(f"TTS chunking: {total_words} words -> {len(chunks)} chunk(s)")

    for i, ch in enumerate(chunks):
        c_wc = len(ch.split())
        txt_p = chunk_dir / f"c_{i:03d}.txt"
        raw_p = chunk_dir / f"c_{i:03d}.wav"
        norm_p = chunk_dir / f"n_{i:03d}.wav"
        txt_p.write_text(ch, encoding="utf8")

        min_expected = (c_wc / 280.0) * 60.0 if c_wc >= 10 else 0.0
        dur = 0.0
        for attempt in range(2):
            subprocess.run(
                [hf_bin, "tts", "--text-file", str(txt_p), "--voice", "am_michael", "--speed", "1.0", "-o", str(raw_p)],
                check=True,
            )
            dur = _probe_duration(raw_p)
            if dur >= min_expected:
                break
            print(f"  ! TTS chunk {i + 1}/{len(chunks)} too short ({dur:.1f}s for {c_wc} words), retrying...")
        if dur < min_expected:
            raise RuntimeError(f"TTS chunk {i + 1}/{len(chunks)} truncated: {dur:.1f}s for {c_wc} words (expected >= {min_expected:.1f}s).")

        # Normalize sample rate/channel layout before concat so FFmpeg never mismatches headers
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(raw_p), "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(norm_p)],
            check=True,
        )
        print(f"  TTS chunk {i + 1}/{len(chunks)}: {c_wc} words -> {dur:.1f}s")
        wav_paths.append(raw_p)
        norm_paths.append(norm_p)

    raw_wav = audio_dir / "voice_raw.wav"
    if len(norm_paths) == 1:
        shutil.copy2(norm_paths[0], raw_wav)
    else:
        concat_list = chunk_dir / "concat.txt"
        lines = []
        for p in norm_paths:
            esc = str(p.resolve()).replace("'", "'\\''")
            lines.append(f"file '{esc}'")
        concat_list.write_text("\n".join(lines) + "\n", encoding="utf8")
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c:a", "pcm_s16le", str(raw_wav)],
            check=True,
        )
    raw_dur = _probe_duration(raw_wav)
    mp3 = audio_dir / "voice.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw_wav), "-b:a", "192k", str(mp3)], check=True)
    # Remove intermediate chunk WAVs so CI bundle stays small & fast across 6 parallel runners
    shutil.rmtree(chunk_dir, ignore_errors=True)
    return raw_wav, mp3, raw_dur


_FALLBACK_STOCK_QUERIES = [
    "dark minimal architecture",
    "night city skyline dark",
    "empty desk lamp night",
    "rain window night dark",
    "minimal shadow concrete",
    "closed laptop dark",
    "dark corridor light",
    "foggy night street",
    "minimal dark clock",
    "dark glass reflection",
    "black notebook pen",
    "moonlight window shadow",
]

_STOP_WORDS = {
    "the", "and", "but", "for", "with", "that", "this", "from", "your", "you", "they", "them",
    "have", "has", "had", "was", "were", "are", "is", "not", "into", "about", "when", "what",
    "who", "why", "how", "will", "would", "could", "should", "just", "only", "more", "most",
    "like", "than", "then", "there", "their", "some", "even", "still", "back", "over", "after",
    "before", "because", "while", "where", "being", "been", "very", "also", "much", "many",
    "every", "same", "each", "both", "such", "does", "didn", "isn", "don", "won", "can", "it",
    "its", "our", "out", "all", "one", "two", "now", "say", "says", "said", "make", "made",
}


def _query_from_text(text: str, fallback_idx: int) -> str:
    """Derive a clean concrete Pixabay photo query for B-roll splits."""
    low = text.lower()
    mapping = [
        (("manager", "boss", "review", "promotion", "meeting"), "office meeting dark"),
        (("email", "inbox", "reply", "slack", "message", "text", "ping"), "smartphone dark night"),
        (("laptop", "screen", "report", "spreadsheet", "desk"), "laptop desk dark"),
        (("clock", "hour", "minute", "time", "late", "thursday", "evening", "night"), "dark office night"),
        (("burnout", "tired", "exhausted", "drained", "stress", "sleep"), "silhouette window dusk"),
        (("city", "building", "office", "career", "corporate", "company"), "city skyline night"),
        (("focus", "think", "mind", "brain", "attention", "calm"), "minimal dark architecture"),
        (("notebook", "write", "journal", "plan", "list", "goal"), "notebook pen dark"),
        (("commute", "street", "walk", "train", "rain"), "rain window night"),
        (("coffee", "break", "morning", "start"), "coffee cup dark desk"),
    ]
    for keys, q in mapping:
        if any(re.search(rf"\b{k}\b", low) for k in keys):
            return q
    return _FALLBACK_STOCK_QUERIES[fallback_idx % len(_FALLBACK_STOCK_QUERIES)]


def generate_scene_plan(title: str, script_text: str, words: list[dict], duration_sec: float, channel: str) -> dict:
    """Use Llama 3.3 70B in ~300-word sections so even 8-10 min scripts get fast 2.8-3.5s varied scenes with zero truncation."""
    script_sections = _chunk_script_words(script_text, max_words=300)
    total_words = max(1, len(script_text.split()))

    system = """You are an elite YouTube film director for a sleek, emotional, high-craft dark Psychology & Career channel (Obsidian #111216, Off-White #F4F4F2, Electric Cyan #38BDF8, pairing bold Montserrat Black with reflective Playfair Display Italic).
CRITICAL ANTI-HALLUCINATION RULES (STRICT):
- EVERY word of on-screen text (headlines, quotes, cards, badges, messages) MUST come directly from THIS script's actual story, examples, and phrases. NEVER invent unrelated slogans or copy generic self-help cliches (like "Blame others", "Take responsibility", "Mixed Emotions", "20 open tabs", "Appreciation", "Confusion").
- PACING: Fast, cinematic, dynamic! New visual every 2.8-3.6s (max 4.5s).
- NEVER show smiling corporate teams, handshakes, bright offices, close-up human faces, selfies, food, cartoons, coding terminals, or markdown files.
- Every "image_prompt" MUST describe a specific, concrete, physical dark-studio STILL-LIFE or wide architectural scene (e.g. closed laptop beside evening window, empty glass conference table, glowing phone face-up on dark oak desk, dimly lit hallway with closed door) — NEVER abstract words like "confusion" or "appreciation", and NEVER readable text/numbers/screens/calendars/clocks-with-words/floating-rings.
- Vary scene types constantly; NEVER repeat the same type twice in a row.
- Available scene types (exact JSON schema — replace ALL angle-bracket placeholders with content from THIS script):
  1. {"type":"image","anchor":"verbatim 3-5 words","visual_source":"flux","image_prompt":"<concrete physical dark-studio still-life or wide moody scene depicting this exact sentence — NO close-up faces, NO readable text>"}
  2. {"type":"hero_overlay","anchor":"verbatim 3-5 words","eyebrow":"<1-2 WORDS>","title":"<1-2 CAPS FROM SCRIPT>","italic_accent":"<1-2 Reflective Words From Script>","visual_source":"flux","image_prompt":"<moody dark studio object/silhouette cleanly on LEFT side, dark empty space on RIGHT side, subtle cyan rim light, NO close-up face, NO text>"}
  3. {"type":"image_quote","anchor":"verbatim 3-5 words","headline":"<2-4 SHORT CAPS FROM SCRIPT>","accent":"<1 KEY WORD>","sub_italic":"<short 4-7 word phrase matching this moment>","sub_accent":"<1-2 key words>","visual_source":"flux","image_prompt":"<calm wide dark still-life object or dusk architectural scene, NO human face, dark center space, NO text>"}
  4. {"type":"punch","anchor":"verbatim 3-5 words","line1":"<2-3 CAPS FROM SCRIPT>","line2":"<1-3 CAPS FROM SCRIPT>","accent":"<1 WORD FROM line1/line2>","sub_italic":"<optional quiet 3-6 word line>"}
  5. {"type":"strike","anchor":"verbatim 3-5 words","label":"IT ISN'T","wrong":"<1-2 word misconception actually named in this script>"}
  6. {"type":"journal","anchor":"verbatim 3-5 words","journal":"<Exact Real Journal Name>","title":"<Exact Real Paper Title>","highlight":"<2-3 word phrase from title>","author":"<Researcher Name>","affiliation":"<University>","year":"<YYYY>"}
  7. {"type":"flow3","anchor":"verbatim 3-5 words","items":[{"icon":"slack|video|doc|clock|shield|pen|bolt|brain|heart|target","app":"<Real App/Moment From Script>","time":"<short time/context>","msg":"<short line from script>","foot":"<short label>","badge":"","progress":0},{"icon":"...","app":"...","time":"...","msg":"...","foot":"...","badge":"","progress":0},{"icon":"...","app":"...","time":"...","msg":"...","foot":"...","badge":"","progress":45}]}
  8. {"type":"browser_tabs","anchor":"verbatim 3-5 words","eyebrow":"<TIME CONTEXT FROM SCRIPT>","calm_title":"<2 SHORT WORDS>","calm_sub":"<short phrase from script>","overload_count":20,"overload_sub":"<short phrase from script>"}
     - ONLY use "browser_tabs" if this script literally mentions tabs, multitasking, inbox flood, or constant app switching. Otherwise DO NOT use it.
  9. {"type":"cards3","anchor":"verbatim 3-5 words","heading":"<SHORT HEADING FROM SCRIPT>","items":[{"icon":"chat|video|doc|clock|bell_off|shield|pen|check|bolt|brain|heart|target","title":"<2-3 words>","sub":"<3-5 words>"},{"icon":"...","title":"...","sub":"..."},{"icon":"...","title":"...","sub":"..."}]}
  10. {"type":"note_card","anchor":"verbatim 3-5 words","step_num":"01","step_label":"<SHORT LABEL>","note_hdr":"<SHORT HEADER>","note_text":"<exact short line or action from script>","badge_text":"<2-word status>","image_prompt":"<dark overhead open blank notebook and pen on obsidian desk, warm dim light, zero text>"}
  11. {"type":"compare2","anchor":"verbatim 3-5 words","heading":"<SHORT HEADING FROM SCRIPT>","bad_label":"<2 WORDS>","bad_quote":"<exact old phrase/behavior from script>","bad_note":"<short consequence>","good_label":"<2 WORDS>","good_quote":"<exact better phrase/behavior from script>","good_note":"<short benefit>"}
  12. {"type":"phone","anchor":"verbatim 3-5 words","eyebrow":"<2-WORD CONTEXT>","headline":"<2-3 SHORT CAPS>","accent":"<1 WORD>","date_label":"<Day/Time from script>","time":"<HH:MM from script>","app":"<App name from script>","sender":"<Sender from script>","message":"<EXACT short message quoted in script>","show_toggle":false,"toggle_label":"Notifications","tg_before":"On","tg_after":"Silenced","dnd_text":"Do Not Disturb · ON"}
      - Only set "show_toggle":true when the script is literally about muting notifications / Do Not Disturb.
  13. {"type":"bars","anchor":"verbatim 3-5 words","heading":"<SHORT HEADING FROM SCRIPT>","left_label":"<Metric A from script>","left_pct":58,"right_label":"<Metric B from script>","right_pct":42,"image_prompt":"<dark minimal moody glass texture or architectural shadow background, zero faces, zero text>"}
  14. {"type":"outro","anchor":"<final CTA words>","tagline":"Sharp weekly guides for focused professionals.","save_text":"Save for tonight"}

- Only use "journal" if the script actually names a real researcher/study; never invent studies.
- Every "anchor" MUST be copied verbatim from the provided section in chronological order.
- Return STRICT valid JSON only. No markdown commentary."""

    all_scenes: list[dict] = []
    thumbnail: dict | None = None
    shorts: list[dict] = []
    used_punches: list[str] = []
    prev_type = ""

    for si, sec_text in enumerate(script_sections):
        sec_wc = max(1, len(sec_text.split()))
        sec_dur = max(10.0, duration_sec * (sec_wc / total_words))
        sec_desired = max(4, round(sec_dur / 2.9))
        is_first = si == 0
        is_last = si == len(script_sections) - 1

        extras = []
        if is_first:
            extras.append('Start scenes[0] with type "image" (anchor = first 4 words of this section).')
            extras.append('Include "thumbnail": {"kicker":"2 WORDS","line1":"1-2 WORDS","accent_word":"1 WORD","image_prompt":"ONE specific glowing focal object on dark background, zero text, zero circles"}.')
            extras.append('Include "shorts": array of 3 objects [{"hook":"1-line hook","start_quote":"verbatim start","end_quote":"verbatim end"}] if possible.')
        else:
            extras.append(f'Do NOT repeat previous scene type "{prev_type}" as the first scene.')
        if is_last:
            extras.append('Make the LAST scene type "outro".')
        else:
            extras.append('Do NOT include an "outro" scene in this middle section.')
        if used_punches:
            extras.append(f'Do NOT reuse these punch headlines: {", ".join(used_punches[-10:])}.')

        user = (
            f"TITLE: {title}\n"
            f"SECTION {si + 1}/{len(script_sections)} (~{sec_dur:.1f}s -> create ~{sec_desired} crisp scenes, 1 every ~3.2s!)\n"
            f"CHANNEL: {channel}\n"
            f"EXTRA RULES: {' '.join(extras)}\n\n"
            f"SECTION SCRIPT (exact verbatim anchors in chronological order):\n{sec_text}\n\n"
            'Return JSON: {"scenes":[...]' + (',"thumbnail":{...},"shorts":[...]' if is_first else '') + '}'
        )
        try:
            raw = cf_chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=4000, temperature=0.45)
            part = _extract_json_block(raw)
            sec_scenes = part.get("scenes")
            if not isinstance(sec_scenes, list) or len(sec_scenes) < 2:
                raise ValueError(f"Too few scenes ({len(sec_scenes) if isinstance(sec_scenes, list) else 0})")
            if is_first and isinstance(part.get("thumbnail"), dict):
                thumbnail = part["thumbnail"]
            if is_first and isinstance(part.get("shorts"), list):
                shorts = part["shorts"]
        except Exception as ex:
            print(f"! LLM scene-plan section {si + 1}/{len(script_sections)} fallback ({ex})")
            fb = _fallback_scene_plan(title, sec_text, sec_desired, channel, include_outro=is_last)
            sec_scenes = fb["scenes"]
            if is_first and not thumbnail:
                thumbnail = fb["thumbnail"]

        for sc in sec_scenes:
            if not isinstance(sc, dict) or not sc.get("type"):
                continue
            if not is_last and sc["type"] == "outro":
                continue
            if sc["type"] == "punch":
                p_txt = f"{sc.get('line1', '')} {sc.get('line2', '')}".strip().upper()
                if p_txt in used_punches:
                    sc = {
                        "type": "image",
                        "anchor": sc.get("anchor", ""),
                        "visual_source": "stock",
                        "stock_query": _query_from_text(str(sc.get("anchor", "")), len(all_scenes)),
                    }
                else:
                    used_punches.append(p_txt)
            # Prevent accidental consecutive duplicate types right at section boundaries
            if all_scenes and all_scenes[-1].get("type") == sc["type"] and sc["type"] != "image":
                continue
            all_scenes.append(sc)
            prev_type = sc["type"]

    if not all_scenes:
        return _fallback_scene_plan(title, script_text, max(6, round(duration_sec / 3.2)), channel, include_outro=True)
    if all_scenes[0].get("type") != "image":
        first_anchor = " ".join(script_text.split()[:4])
        all_scenes.insert(0, {
            "type": "image",
            "anchor": first_anchor,
            "visual_source": "flux",
            "image_prompt": f"Moody minimalist dark obsidian editorial photograph representing {title}, subtle cyan rim lighting, zero text",
            "stock_query": _query_from_text(title, 0),
        })
    if all_scenes[-1].get("type") != "outro":
        tail_anchor = " ".join(script_text.split()[-4:])
        all_scenes.append({
            "type": "outro",
            "anchor": tail_anchor,
            "tagline": "Sharp weekly guides for focused professionals.",
            "save_text": "Save for tonight",
        })
    if not thumbnail:
        thumbnail = {
            "kicker": "MINDSET SHIFT",
            "line1": "STOP",
            "accent_word": "THIS.",
            "image_prompt": f"Minimal glowing focal object symbolizing {title} on pure #111216 dark background, subtle #38BDF8 cyan rim light, zero text",
        }
    all_scenes = sanitize_scene_plan(all_scenes, script_text, title)
    return {"thumbnail": thumbnail, "shorts": shorts, "scenes": all_scenes}


def sanitize_scene_plan(scenes: list[dict], script_text: str, title: str) -> list[dict]:
    """Strip hallucinated/leaked template text so every scene genuinely reflects the script."""
    low_script = script_text.lower()
    tab_allowed = any(k in low_script for k in ("tab", "multitask", "inbox", "notification", "ping", "overwhelm", "switch"))
    banned_compare = ("blame others", "take responsibility")
    cleaned: list[dict] = []
    for idx, sc in enumerate(scenes):
        typ = sc.get("type", "image")
        sc = dict(sc)
        if typ == "browser_tabs":
            blob = f"{sc.get('calm_title', '')} {sc.get('overload_sub', '')}".lower()
            if (not tab_allowed) or ("burning energy inside your head" in blob and "burning energy" not in low_script):
                print(f"  ! Dropped off-script browser_tabs scene at index {idx}")
                cleaned.append({
                    "type": "image",
                    "anchor": sc.get("anchor", ""),
                    "visual_source": "flux",
                    "image_prompt": f"Dark minimalist overhead desk with closed laptop and empty chair under soft cyan window light evoking {sc.get('anchor', title)}, zero text",
                })
                continue
        if typ == "compare2":
            bq = str(sc.get("bad_quote", "")).lower()
            gq = str(sc.get("good_quote", "")).lower()
            if any(p in bq or p in gq for p in banned_compare) and not any(p in low_script for p in banned_compare):
                print(f"  ! Replaced generic compare2 scene ('{bq}'/'{gq}') with bespoke image")
                cleaned.append({
                    "type": "image",
                    "anchor": sc.get("anchor", ""),
                    "visual_source": "flux",
                    "image_prompt": f"Moody empty glass-walled conference room at dusk with soft slate shadows and subtle cyan rim light evoking {sc.get('anchor', title)}, zero people, zero text",
                })
                continue
        if typ in ("image_quote", "hero_overlay"):
            # Ensure concrete non-face still-life prompt for crisp editorial framing
            ip = str(sc.get("image_prompt") or "").strip()
            if not ip or len(ip) < 12:
                sc["image_prompt"] = (
                    f"Calm wide dark studio still-life desk scene with closed notebook and subtle cyan rim light evoking {sc.get('anchor', title)}, zero faces, zero text"
                )
            elif "face" not in ip.lower():
                sc["image_prompt"] = ip + ", wide framing, no close-up human face"
            # Catch ultra-generic one-word cheese like "APPRECIATION" / "CONFUSION" / "MIXED EMOTIONS"
            label_blob = f"{sc.get('title', '')} {sc.get('italic_accent', '')} {sc.get('headline', '')}".strip().lower()
            if label_blob in ("thanks mixed emotions", "mixed emotions", "confusion", "appreciation", ""):
                cleaned.append({
                    "type": "image",
                    "anchor": sc.get("anchor", ""),
                    "visual_source": "flux",
                    "image_prompt": sc["image_prompt"],
                })
                continue
        if typ == "image" and not sc.get("image_prompt"):
            sc["image_prompt"] = f"Minimalist dark studio still-life representing {sc.get('anchor', title)}, slate-obsidian tones with subtle cyan rim light, zero faces, zero text"
        if typ == "image":
            sc["visual_source"] = "flux"
        cleaned.append(sc)
    return cleaned


def _fallback_scene_plan(title: str, script_text: str, n: int, channel: str, include_outro: bool = True) -> dict:
    toks = script_text.split()
    step = max(6, len(toks) // max(3, n))
    scenes = []
    for idx_i, i in enumerate(range(0, len(toks), step)):
        anchor = " ".join(toks[i:i + 4])
        snippet = " ".join(toks[i:i + 12])
        if idx_i == 0:
            scenes.append({
                "type": "image",
                "anchor": anchor,
                "visual_source": "flux",
                "image_prompt": f"Moody minimalist dark obsidian desk scene evoking {title}, subtle #38BDF8 cyan rim light, zero text, zero faces",
                "stock_query": _query_from_text(snippet or title, idx_i),
            })
        elif include_outro and i + step >= len(toks):
            scenes.append({"type": "outro", "anchor": anchor, "tagline": "Sharp weekly guides for focused professionals.", "save_text": "Save for tonight"})
        else:
            scenes.append({
                "type": "image",
                "anchor": anchor,
                "visual_source": "stock",
                "stock_query": _query_from_text(snippet, idx_i),
            })
    if include_outro and (not scenes or scenes[-1]["type"] != "outro"):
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


def _crop_16x9(
    src_bytes: bytes, dst: pathlib.Path, size: tuple[int, int] = (1920, 1080),
    darken: float = 0.88, desaturate: float = 1.0,
) -> None:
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
    if desaturate < 0.99:
        im = ImageEnhance.Color(im).enhance(desaturate)
    im = ImageEnhance.Brightness(im).enhance(darken)
    im = ImageEnhance.Contrast(im).enhance(1.09)
    im.save(dst, quality=92)


def fetch_cf_image(prompt: str, dst: pathlib.Path, size: tuple[int, int] = (1920, 1080)) -> bool:
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not acc or not tok:
        return False
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    full_prompt = (
        f"{prompt}. Well-lit cinematic dark editorial still-life photography, clear visible subject with soft directional key light "
        "and subtle cyan-blue (#38BDF8) rim highlight, deep slate-obsidian (#111216) shadows (NOT pitch black), shallow depth of field, "
        "clean open lower third, strictly no close-up faces, no smiling people, no text, no letters, no numbers, "
        "no readable screens, no clocks with words, no calendars, no signs, no floating circles or rings, no watermark, no logos."
    )
    body = json.dumps({"prompt": full_prompt, "steps": 4}).encode("utf8")
    req = urllib.request.Request(url, data=body, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.loads(r.read().decode("utf8"))
        b64 = res.get("result", {}).get("image")
        if b64:
            _crop_16x9(base64.b64decode(b64), dst, size=size, darken=1.0, desaturate=0.92)
            return True
    except Exception as ex:
        print(f"  ! CF FLUX failed ({ex})")
    return False


_BAD_PIXABAY_TAGS = (
    "cartoon", "illustration", "vector", "drawing", "clipart", "whiteboard", "icon",
    "smile", "smiling", "happy", "cheerful", "laugh", "thumbs up", "emoji", "logo", "banner",
    "watermark", "meme", "comic", "anime", "woman", "man", "person", "people", "human",
    "face", "portrait", "selfie", "girl", "boy", "businesspeople", "team", "handshake",
    "banana", "fruit", "food", "shoe", "sneaker", "pink", "nail", "manicure", "makeup",
    "fashion", "dog", "cat", "wedding", "party", "beach", "flower", "colorful", "rainbow",
)


def fetch_pixabay_image(query: str, dst: pathlib.Path, used_ids: set[int], size: tuple[int, int] = (1920, 1080)) -> bool:
    """Strict dark-mood still-life Pixabay fallback (rejects people, bright stock studios, food, weird items)."""
    from io import BytesIO
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key or not query:
        return False
    q = urllib.parse.urlencode({
        "key": key, "q": query[:80], "image_type": "photo",
        "orientation": "horizontal", "safesearch": "true",
        "min_width": 1280, "per_page": 25,
    })
    try:
        req = urllib.request.Request(f"https://pixabay.com/api/?{q}", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf8"))
        for hit in data.get("hits", []):
            hid = hit.get("id")
            if hid in used_ids:
                continue
            tags = str(hit.get("tags", "")).lower()
            if any(bad in tags for bad in _BAD_PIXABAY_TAGS):
                continue
            img_url = hit.get("largeImageURL") or hit.get("webformatURL")
            if not img_url:
                continue
            with urllib.request.urlopen(urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0"}), timeout=25) as ir:
                raw_bytes = ir.read()
            # Reject overly bright white-studio or oversaturated photos before accepting!
            arr = np.asarray(Image.open(BytesIO(raw_bytes)).convert("RGB"), dtype=np.float32)
            mean_luma = float(0.299 * arr[:, :, 0].mean() + 0.587 * arr[:, :, 1].mean() + 0.114 * arr[:, :, 2].mean())
            if mean_luma > 125.0 or mean_luma < 8.0:
                continue
            spread = float(np.mean(np.max(arr, axis=2) - np.min(arr, axis=2)))
            if spread > 78.0:
                continue
            _crop_16x9(raw_bytes, dst, size=size, darken=0.62, desaturate=0.55)
            used_ids.add(hid)
            return True
    except Exception as ex:
        print(f"  ! Pixabay fetch failed ({ex})")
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


def resolve_scene_times(scenes: list[dict], words: list[dict], end_sec: float, max_hold: float = 4.5) -> list[dict]:
    toks = [norm(w["w"]) for w in words]
    pos = 0
    resolved: list[dict] = []
    matched_idxs: list[int] = []

    for idx, sc in enumerate(scenes):
        if idx == 0:
            t_start: float | None = 0.0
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
                            found = i
                            break
                        if not target.startswith(got):
                            break
                    if found is not None:
                        break
                # Bigram fallback inside forward window if exact 4-word anchor drifted
                if found is None and len(want) >= 2:
                    bi = want[0] + want[1]
                    for i in range(pos, min(len(toks), pos + 80)):
                        if i + 1 < len(toks) and toks[i] + toks[i + 1] == bi:
                            found = i
                            break
            if found is not None:
                t_start = words[found]["s"]
                pos = found + 1
            else:
                t_start = None
        item = dict(sc)
        item["t"] = round(max(0.0, t_start), 3) if t_start is not None else None
        resolved.append(item)
        if t_start is not None:
            matched_idxs.append(idx)

    # Interpolate any unmatched anchors smoothly between anchored neighbors (no wild jumps!)
    if not matched_idxs:
        matched_idxs = [0]
        resolved[0]["t"] = 0.0
    for i, sc in enumerate(resolved):
        if sc["t"] is not None:
            continue
        prev_i = max([m for m in matched_idxs if m < i], default=None)
        next_i = min([m for m in matched_idxs if m > i], default=None)
        t0 = resolved[prev_i]["t"] if prev_i is not None else 0.0
        i0 = prev_i if prev_i is not None else -1
        t1 = resolved[next_i]["t"] if next_i is not None else max(0.0, end_sec - 3.8)
        i1 = next_i if next_i is not None else len(resolved)
        frac = (i - i0) / max(1, i1 - i0)
        sc["t"] = round(t0 + frac * max(0.0, t1 - t0), 3)

    # Strictly increasing with >= 1.5s minimum spacing
    for i in range(1, len(resolved)):
        if resolved[i]["t"] < resolved[i - 1]["t"] + 1.5:
            resolved[i]["t"] = round(resolved[i - 1]["t"] + 1.5, 3)

    # Drop or clamp overflow scenes near tail so outro sits cleanly at the last 3.6-4.2s
    if len(resolved) >= 2 and resolved[-1].get("type") == "outro":
        outro = resolved.pop()
        outro_t = round(max(0.0, end_sec - 4.0), 3)
        resolved = [sc for sc in resolved if sc["t"] <= outro_t - 1.5]
        outro["t"] = outro_t
        resolved.append(outro)
    elif resolved and resolved[-1]["t"] > end_sec - 1.8:
        resolved[-1]["t"] = round(max(0.0, end_sec - 3.8), 3)

    for i, sc in enumerate(resolved):
        sc["e"] = round(resolved[i + 1]["t"] if i + 1 < len(resolved) else end_sec, 3)

    # HARD MAX_HOLD ENFORCER: split ANY scene longer than max_hold (4.5s) into fresh dark stock B-roll cuts!
    final_scenes: list[dict] = []
    broll_counter = 0
    for sc in resolved:
        t0, t1 = sc["t"], sc["e"]
        dur = t1 - t0
        if dur <= max_hold:
            final_scenes.append(sc)
            continue
        if sc.get("type") == "outro":
            # Keep outro punchy at the very end; fill leading gap with fresh dark B-roll
            o_start = round(max(t0, t1 - 4.0), 3)
            lead_dur = o_start - t0
            n_lead = max(1, math.ceil(lead_dur / max_hold))
            step_d = lead_dur / n_lead
            for j in range(n_lead):
                st = round(t0 + j * step_d, 3)
                se = round(o_start if j == n_lead - 1 else t0 + (j + 1) * step_d, 3)
                span_txt = " ".join(w["w"] for w in words if st <= w["s"] < se)
                final_scenes.append({
                    "type": "image",
                    "t": st,
                    "e": se,
                    "anchor": span_txt[:80],
                    "visual_source": "flux",
                    "image_prompt": f"Wide moody dark editorial still-life evoking: {span_txt[:100]}",
                    "stock_query": _FALLBACK_STOCK_QUERIES[broll_counter % len(_FALLBACK_STOCK_QUERIES)],
                    "is_broll_cut": True,
                })
                broll_counter += 1
            outro_c = dict(sc)
            outro_c["t"] = o_start
            outro_c["e"] = t1
            final_scenes.append(outro_c)
            continue

        n_sub = math.ceil(dur / max_hold)
        step_d = dur / n_sub
        first_c = dict(sc)
        first_c["t"] = round(t0, 3)
        first_c["e"] = round(t0 + step_d, 3)
        final_scenes.append(first_c)
        for j in range(1, n_sub):
            st = round(t0 + j * step_d, 3)
            se = round(t1 if j == n_sub - 1 else t0 + (j + 1) * step_d, 3)
            span_txt = " ".join(w["w"] for w in words if st <= w["s"] < se)
            final_scenes.append({
                "type": "image",
                "t": st,
                "e": se,
                "anchor": span_txt[:80],
                "visual_source": "flux",
                "image_prompt": f"Wide moody dark editorial still-life evoking: {span_txt[:100]}",
                "stock_query": _FALLBACK_STOCK_QUERIES[broll_counter % len(_FALLBACK_STOCK_QUERIES)],
                "is_broll_cut": True,
            })
            broll_counter += 1

    holds = [round(s["e"] - s["t"], 2) for s in final_scenes]
    if holds:
        print(
            f"Scene pacing locked: {len(final_scenes)} scenes | "
            f"avg {sum(holds) / len(holds):.2f}s | max {max(holds):.2f}s (limit {max_hold:.1f}s) | "
            f"broll splits: {broll_counter}"
        )
    return final_scenes


def build_hyperframes_project(
    proj: pathlib.Path, scenes: list[dict], words: list[dict],
    voice_end: float, end_sec: float, channel: str
) -> None:
    comps = proj / "compositions"
    comps.mkdir(parents=True, exist_ok=True)
    # Hide captions whenever big headline/emotional text or Subscribe outro is on screen (never duplicate text!)
    hide_ranges = [
        (s["t"] - 0.04, s["e"] + 0.04)
        for s in scenes
        if s.get("type") in ("punch", "strike", "hero_overlay", "image_quote", "outro")
    ]

    # Merge hyphen tokens cleanly
    merged = []
    for w in words:
        if w["w"].startswith("-") and merged:
            merged[-1] = {"w": merged[-1]["w"] + w["w"], "s": merged[-1]["s"], "e": w["e"]}
        else:
            merged.append(dict(w))

    # Group visible words into STRICT 5-6 word bold chunks (never 7+!) with ZERO overlap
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
                if len(m2) <= 6:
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
            cap_js.append(f'tl.set("#{wid}",{{color:"#38BDF8",textShadow:"0 0 28px rgba(56,189,248,0.9), 0 0 8px rgba(56,189,248,0.55), 0 4px 18px rgba(0,0,0,0.95)"}},{w_on:.3f});')
            if wi + 1 < len(ch):
                w_off = max(w_on + 0.04, ch[wi + 1]["s"] - 0.01)
                cap_js.append(f'tl.set("#{wid}",{{color:"#F4F4F2",textShadow:"0 6px 24px rgba(0,0,0,0.96), 0 2px 6px rgba(0,0,0,0.95)"}},{w_off:.3f});')
        cid = f"cg_{ci}"
        llen = len(" ".join(x["w"] for x in ch))
        fs = 48 if llen > 44 else (54 if llen > 36 else 60)
        cap_html.append(f'<div class="cg" id="{cid}" style="font-size:{fs}px">{" ".join(spans)}</div>')
        cap_js.append(f'tl.set("#{cid}",{{opacity:0}},0);tl.set("#{cid}",{{opacity:1}},{c_start:.3f});tl.set("#{cid}",{{opacity:0}},{c_end:.3f});')

    (comps / "captions.html").write_text(f'''<template id="captions-template">
<div id="root" data-composition-id="captions" data-width="1920" data-height="1080" data-start="0" data-duration="{end_sec:.3f}">
<style>
#root {{ position: relative; width: 1920px; height: 1080px; overflow: hidden; background: transparent; pointer-events: none; }}
.cap-wrap {{ position: absolute; left: 72px; right: 72px; top: 862px; height: 86px; display: flex; align-items: center; justify-content: center; }}
.cg {{ position: absolute; left: 0; right: 0; text-align: center; font-family: "Montserrat", sans-serif; font-weight: 900; line-height: 1.04; letter-spacing: -0.02em; text-transform: uppercase; white-space: nowrap; color: #F4F4F2; opacity: 0; }}
.cw {{ display: inline-block; margin: 0 0.14em; color: #F4F4F2; text-shadow: 0 6px 24px rgba(0,0,0,0.96), 0 2px 6px rgba(0,0,0,0.95), 0 0 2px rgba(0,0,0,0.95); }}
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
        sc_js.append(f'tl.set("#{sid}",{{opacity:0}},0);tl.fromTo("#{sid}",{{opacity:0}},{{opacity:1,duration:0.16,ease:"power2.out"}},{t:.3f});')
        if k + 1 < len(scenes):
            sc_js.append(f'tl.to("#{sid}",{{opacity:0,duration:0.12,ease:"power1.in"}},{max(t + 0.18, e - 0.11):.3f});')

        if typ == "image" and s.get("_img"):
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><img class="fullimg" id="{sid}_i" src="assets/img/{s["_img"]}" alt=""/>'
                f'<div class="vignette"></div></div>'
            )
            # Alternating subtle Ken Burns zoom/pan for crisp kinetic energy on every cut
            kb = k % 4
            if kb == 0:
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.0,x:0}},{{scale:1.08,x:0,duration:{dur:.2f},ease:"none"}},{t:.3f});')
            elif kb == 1:
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.09,x:-18}},{{scale:1.02,x:14,duration:{dur:.2f},ease:"none"}},{t:.3f});')
            elif kb == 2:
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.02,x:16}},{{scale:1.09,x:-14,duration:{dur:.2f},ease:"none"}},{t:.3f});')
            else:
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.08,y:-10}},{{scale:1.01,y:8,duration:{dur:.2f},ease:"none"}},{t:.3f});')
        elif typ == "hero_overlay":
            bg_tag = f'<img class="fullimg" id="{sid}_i" src="assets/img/{s["_img"]}" alt=""/>' if s.get("_img") else '<div class="bg-base"></div>'
            eyebrow = H.escape(str(s.get("eyebrow") or "IT IS"))
            t_main = H.escape(str(s.get("title") or "").upper())
            t_it = H.escape(str(s.get("italic_accent") or ""))
            sc_blocks.append(
                f'<div class="sc" id="{sid}">{bg_tag}'
                f'<div class="vignette-side"></div>'
                f'<div class="ar-label" id="{sid}_lb">'
                f'<div class="ar-eyebrow mono">{eyebrow}</div>'
                f'<div class="ar-title">{t_main}<br/><span class="serif-it cyan-glow" style="text-transform:none;font-size:108px">{t_it}</span></div>'
                f'</div></div>'
            )
            if s.get("_img"):
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.0}},{{scale:1.08,duration:{dur:.2f},ease:"none"}},{t:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_lb",{{x:28,opacity:0.65}},{{x:0,opacity:1,duration:0.32,ease:"expo.out"}},{t:.3f});')
        elif typ == "image_quote":
            bg_tag = f'<img class="fullimg" id="{sid}_i" src="assets/img/{s["_img"]}" alt=""/>' if s.get("_img") else '<div class="bg-base"></div>'
            hq = H.escape(str(s.get("headline") or "").upper())
            hacc = H.escape(str(s.get("accent") or "").upper())
            if hacc and hacc in hq:
                hq = hq.replace(hacc, f'<span class="cyan-glow">{hacc}</span>', 1)
            sub_it = H.escape(str(s.get("sub_italic") or ""))
            sub_acc = H.escape(str(s.get("sub_accent") or ""))
            if sub_acc and sub_acc.lower() in sub_it.lower():
                sub_it = re.sub(
                    re.escape(sub_acc),
                    lambda m: f'<span class="cyan-glow" style="font-family:Montserrat,sans-serif;font-style:normal;font-weight:900;text-transform:uppercase;font-size:58px">{m.group(0)}</span>',
                    sub_it, count=1, flags=re.I,
                )
            sub_block = f'<div class="serif-it" id="{sid}_b" style="font-size:56px;color:#E2E8F0;margin-top:26px">{sub_it}</div>' if sub_it else ""
            sc_blocks.append(
                f'<div class="sc" id="{sid}">{bg_tag}'
                f'<div class="vignette-dim"></div>'
                f'<div class="k-center">'
                f'<div class="k-big" id="{sid}_a" style="font-size:106px">{hq}</div>'
                f'{sub_block}</div></div>'
            )
            if s.get("_img"):
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.0}},{{scale:1.08,duration:{dur:.2f},ease:"none"}},{t:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_a",{{y:30,opacity:0.25}},{{y:0,opacity:1,duration:0.34,ease:"expo.out"}},{t:.3f});')
            if sub_it:
                sc_js.append(f'tl.fromTo("#{sid}_b",{{y:24,opacity:0}},{{y:0,opacity:1,duration:0.4,ease:"expo.out"}},{t + min(0.85, dur * 0.35):.3f});')
        elif typ == "punch":
            l1 = H.escape(str(s.get("line1", "")).upper())
            l2 = H.escape(str(s.get("line2", "")).upper())
            acc = H.escape(str(s.get("accent", "")).upper())
            sub_it = H.escape(str(s.get("sub_italic") or ""))
            def hl(txt):
                if acc and acc in txt:
                    return txt.replace(acc, f'<span class="cyan-glow">{acc}</span>', 1)
                return txt
            sub_p = f'<div class="serif-it" id="{sid}_s" style="font-size:44px;color:#CBD5E1;margin-top:24px">{sub_it}</div>' if sub_it else ""
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div>'
                f'<div class="k-center"><div class="k-big" id="{sid}_a">{hl(l1)}</div>'
                f'<div class="k-big" id="{sid}_b" style="margin-top:10px">{hl(l2)}</div>{sub_p}</div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_a",{{y:32,opacity:0.25}},{{y:0,opacity:1,duration:0.3,ease:"expo.out"}},{t:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_b",{{y:36,opacity:0}},{{y:0,opacity:1,duration:0.32,ease:"expo.out"}},{t + 0.28:.3f});')
            if sub_it:
                sc_js.append(f'tl.fromTo("#{sid}_s",{{y:20,opacity:0}},{{y:0,opacity:1,duration:0.35,ease:"expo.out"}},{t + 0.62:.3f});')
        elif typ == "strike":
            st_lbl = H.escape(str(s.get("label", "IT ISN'T")).upper())
            st_wrg = H.escape(str(s.get("wrong", "")).upper())
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div>'
                f'<div class="k-center"><div class="k-sub mono">{st_lbl}</div>'
                f'<div class="k-big"><span class="k-line" id="{sid}_w">{st_wrg}'
                f'<i class="k-slash" id="{sid}_sl"></i></span></div></div></div>'
            )
            sc_js.append(f'gsap.set("#{sid}_sl",{{scaleX:0}});tl.fromTo("#{sid}_w",{{y:20,opacity:0.7}},{{y:0,opacity:1,duration:0.26,ease:"expo.out"}},{t:.3f});tl.to("#{sid}_sl",{{scaleX:1,duration:0.34,ease:"power2.inOut"}},{t + 0.55:.3f});tl.to("#{sid}_w",{{opacity:0.46,duration:0.25}},{t + 0.9:.3f});')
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
            sc_js.append(f'tl.fromTo("#{sid}_c",{{y:26,scale:0.97,opacity:0.65}},{{y:0,scale:1,opacity:1,duration:0.36,ease:"expo.out"}},{t:.3f});')
            if f'id="{sid}_hl"' in sc_blocks[-1]:
                sc_js.append(f'gsap.set("#{sid}_hl",{{scaleX:0}});tl.to("#{sid}_hl",{{scaleX:1,duration:0.55,ease:"power2.out"}},{t + 0.55:.3f});')
        elif typ == "flow3":
            items = (s.get("items") or [])[:3]
            f_parts = []
            for ci, it in enumerate(items):
                icon_k = str(it.get("icon", "doc"))
                if icon_k == "slack":
                    ico_html = (
                        '<div class="wico" style="background:#4A154B"><svg width="30" height="30" viewBox="0 0 24 24" fill="none">'
                        '<path d="M6 15a2 2 0 1 1-2-2h2v2zm1 0a2 2 0 1 1 4 0v5a2 2 0 1 1-4 0v-5z" fill="#36C5F0"/>'
                        '<path d="M9 6a2 2 0 1 1 2-2v2H9zm0 1a2 2 0 1 1 0 4H4a2 2 0 1 1 0-4h5z" fill="#2EB67D"/>'
                        '<path d="M18 9a2 2 0 1 1 2 2h-2V9zm-1 0a2 2 0 1 1-4 0V4a2 2 0 1 1 4 0v5z" fill="#ECB22E"/>'
                        '<path d="M15 18a2 2 0 1 1-2 2v-2h2zm0-1a2 2 0 1 1 0-4h5a2 2 0 1 1 0 4h-5z" fill="#E01E5A"/></svg></div>'
                    )
                elif ci == 2:
                    svg = ICON_SVGS.get(icon_k, ICON_SVGS["doc"])
                    ico_html = f'<div class="wico" style="background:rgba(245,158,11,0.16);border:1.5px solid #F59E0B"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#FBBF24" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">{svg}</svg></div>'
                else:
                    svg = ICON_SVGS.get(icon_k, ICON_SVGS["video"])
                    ico_html = f'<div class="wico" style="background:rgba(56,189,248,0.16);border:1.5px solid #38BDF8"><svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#38BDF8" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">{svg}</svg></div>'
                prog = int(it.get("progress") or 0)
                prog_html = f'<div class="prog-track"><div class="prog-fill" style="width:{max(10, min(95, prog))}%"></div></div>' if prog > 0 else ""
                badge_txt = str(it.get("badge") or "")
                foot_txt = H.escape(str(it.get("foot") or f"Step #{ci + 1}"))
                if badge_txt:
                    foot_left = f'<span class="live-pill"><i class="live-dot"></i>{H.escape(badge_txt)}</span>'
                elif ci == 2 and prog > 0:
                    foot_left = f'<span style="color:#FBBF24">{prog}% · Open</span>'
                else:
                    foot_left = '<span style="color:#38BDF8">● Active</span>'
                cls_acc = " accent" if ci == 2 else ""
                f_parts.append(
                    f'<div class="wcard{cls_acc}" id="{sid}_c{ci}">'
                    f'<div class="wcard-hd">{ico_html}<div><div class="wcard-app">{H.escape(str(it.get("app", "")))}</div>'
                    f'<div class="wcard-time">{H.escape(str(it.get("time", "")))}</div></div></div>'
                    f'<div><div class="wcard-msg">{H.escape(str(it.get("msg", "")))}</div>{prog_html}</div>'
                    f'<div class="wcard-foot">{foot_left}<span>{foot_txt}</span></div></div>'
                )
                if ci + 1 < len(items):
                    f_parts.append(f'<svg class="ctx-arr" id="{sid}_a{ci + 1}" width="38" height="38" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 5l7 7-7 7"/></svg>')
            sc_blocks.append(f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="ctx-stage">{"".join(f_parts)}</div></div>')
            for ci in range(len(items)):
                if ci == 0:
                    sc_js.append(f'tl.fromTo("#{sid}_c0",{{y:20,opacity:0.45}},{{y:0,opacity:1,duration:0.26,ease:"expo.out"}},{t:.3f});')
                else:
                    d_at = t + min(0.55 * ci, max(0.25, dur * 0.28 * ci))
                    sc_js.append(f'gsap.set(["#{sid}_a{ci}","#{sid}_c{ci}"],{{opacity:0}});tl.to("#{sid}_a{ci}",{{opacity:0.85,duration:0.18}},{max(t + 0.1, d_at - 0.1):.3f});tl.fromTo("#{sid}_c{ci}",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.3,ease:"expo.out"}},{d_at:.3f});')
        elif typ == "browser_tabs":
            tab_names = [
                "Q3 Proposal", "Slack · #ops", "Inbox (14)", "Budget Sheet", "Team Sync",
                "Client Notes", "Jira · Task", "Calendar", "Design Deck", "Review Doc",
                "Analytics", "Draft v3", "Expense Form", "Roadmap", "Zoom Call",
                "Feedback", "Metrics", "Contract", "Wiki Guide", "Slide Deck",
            ]
            tabs_h = "".join(
                f'<div class="btab{" hot" if ti in (1, 2, 6, 11, 14) else ""}" id="{sid}_bt{ti}"><i class="bdot"></i><span>{H.escape(nm)}</span></div>'
                for ti, nm in enumerate(tab_names)
            )
            ov_n = max(8, min(20, int(s.get("overload_count", 20))))
            calm_t = H.escape(str(s.get("calm_title") or "ONE JOB.").upper())
            calm_s = H.escape(str(s.get("calm_sub") or "Clean mind. Deep focus."))
            ov_s = H.escape(str(s.get("overload_sub") or "Still burning energy inside your head."))
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="br-stage">'
                f'<div class="br-meta"><div class="br-time mono">{H.escape(str(s.get("eyebrow") or "BY 5:00 PM").upper())}</div>'
                f'<div class="br-count" id="{sid}_cnt">1 OPEN TAB</div></div>'
                f'<div class="browser" id="{sid}_br"><div class="br-top">'
                f'<div class="br-dots"><i style="background:#FF5F57"></i><i style="background:#FEBC2E"></i><i style="background:#28C840"></i></div>'
                f'<div class="br-tabs">{tabs_h}</div></div>'
                f'<div class="br-body">'
                f'<div class="br-calm" id="{sid}_m1"><div class="br-calm-title">{calm_t}</div><div class="br-calm-sub">{calm_s}</div></div>'
                f'<div class="br-calm" id="{sid}_m2" style="display:none"><div class="br-calm-title"><span style="color:#FCA5A5;text-shadow:0 0 28px rgba(239,68,68,0.55)">{ov_n}</span> OPEN TABS.</div><div class="br-calm-sub">{ov_s}</div></div>'
                f'</div></div></div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_br",{{y:28,opacity:0.45}},{{y:0,opacity:1,duration:0.32,ease:"expo.out"}},{t:.3f});')
            for ti in range(1, 20):
                sc_js.append(f'tl.set("#{sid}_bt{ti}",{{display:"none",opacity:0}},0);')
            sc_js.append(f'tl.set("#{sid}_bt0",{{display:"flex",opacity:1}},{t:.3f});')
            swap_at = t + min(1.35, dur * 0.42)
            for ti in range(1, ov_n):
                sc_js.append(f'tl.set("#{sid}_bt{ti}",{{display:"flex",opacity:1}},{swap_at + ti * 0.055:.3f});')
            sc_js.append(f'tl.set("#{sid}_m1",{{display:"none"}},{swap_at + 0.18:.3f});tl.set("#{sid}_m2",{{display:"block",opacity:1}},{swap_at + 0.18:.3f});')
            sc_js.append(f'tl.set("#{sid}_cnt",{{innerText:"{ov_n} OPEN TABS",className:"br-count warn"}},{swap_at + 0.65:.3f});')
        elif typ == "note_card":
            bg_tag = f'<img class="fullimg" id="{sid}_i" src="assets/img/{s["_img"]}" alt=""/>' if s.get("_img") else '<div class="bg-base"></div>'
            st_num = H.escape(str(s.get("step_num") or "01"))
            st_lbl = H.escape(str(s.get("step_label") or "ACTION STEP").upper())
            n_hdr = H.escape(str(s.get("note_hdr") or "KEY TAKEAWAY").upper())
            n_txt = H.escape(str(s.get("note_text") or ""))
            b_txt = H.escape(str(s.get("badge_text") or "Loop closed"))
            sc_blocks.append(
                f'<div class="sc" id="{sid}">{bg_tag}'
                f'<div class="vignette-dim"></div>'
                f'<div class="nb-badge mono" id="{sid}_bd"><b>{st_num}</b><span>{st_lbl}</span></div>'
                f'<div class="note-stage"><div class="note-paper" id="{sid}_np">'
                f'<div class="nb-ink-hdr mono">{n_hdr}</div>'
                f'<div class="nb-ink-task">{n_txt}</div>'
                f'<div class="nb-ink-check" id="{sid}_ck"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5L20 7"/></svg><span>{b_txt}</span></div>'
                f'</div></div></div>'
            )
            if s.get("_img"):
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.0}},{{scale:1.07,duration:{dur:.2f},ease:"none"}},{t:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_bd",{{x:-20,opacity:0.4}},{{x:0,opacity:1,duration:0.28,ease:"expo.out"}},{t:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_np",{{y:28,opacity:0.35}},{{y:0,opacity:1,duration:0.36,ease:"expo.out"}},{t:.3f});')
            sc_js.append(f'gsap.set("#{sid}_ck",{{scale:0.75,opacity:0}});tl.to("#{sid}_ck",{{scale:1,opacity:1,duration:0.32,ease:"back.out(2)"}},{t + min(1.15, dur * 0.45):.3f});')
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
                if ci == 0:
                    sc_js.append(f'tl.fromTo("#{sid}_c0",{{y:18,opacity:0.45}},{{y:0,opacity:1,duration:0.22,ease:"expo.out"}},{t:.3f});')
                else:
                    delay = min(0.28 * ci, max(0.18, dur * 0.18 * ci))
                    sc_js.append(f'tl.fromTo("#{sid}_c{ci}",{{y:28,opacity:0}},{{y:0,opacity:1,duration:0.28,ease:"expo.out"}},{t + delay:.3f});')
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
            sc_js.append(f'tl.fromTo("#{sid}_l",{{x:-22,opacity:0.65}},{{x:0,opacity:1,duration:0.28,ease:"expo.out"}},{t:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_r",{{x:28,opacity:0}},{{x:0,opacity:1,duration:0.32,ease:"expo.out"}},{t + min(0.85, dur * 0.35):.3f});')
            sc_js.append(f'tl.to("#{sid}_l",{{opacity:0.46,duration:0.28}},{t + min(1.35, dur * 0.55):.3f});')
        elif typ == "phone":
            eyebrow = H.escape(str(s.get("eyebrow") or "WORK MESSAGE").upper())
            raw_head = str(s.get("headline") or "ONE WORD\nREPLY.").upper()
            raw_acc = str(s.get("accent") or "").upper()
            head_html = H.escape(raw_head).replace("\\N", "<br/>").replace("\n", "<br/>")
            if raw_acc and raw_acc in head_html:
                head_html = head_html.replace(raw_acc, f'<span class="cyan-glow">{raw_acc}</span>', 1)
            date_lbl = H.escape(str(s.get("date_label") or ""))
            show_toggle = bool(s.get("show_toggle", False))
            toggle_lbl = H.escape(str(s.get("toggle_label") or "Work Notifications"))
            tg_before = H.escape(str(s.get("tg_before") or "On"))
            tg_after = H.escape(str(s.get("tg_after") or "Silenced"))
            dnd_txt = H.escape(str(s.get("dnd_text") or "Do Not Disturb · ON"))
            toggle_block = (
                f'<div class="ph-toggle"><div class="tg-pill" id="{sid}_tgp"><i class="tg-knob" id="{sid}_tgk"></i></div>'
                f'<div><div style="font-size:20px;font-weight:700;color:#F4F4F2">{toggle_lbl}</div>'
                f'<div style="font-size:15px;color:#94A3B8" id="{sid}_tgs">{tg_before}</div></div></div>'
                if show_toggle else ""
            )
            dnd_block = (
                f'<div class="ph-dnd" id="{sid}_dnd"><svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg><span>{dnd_txt}</span></div>'
                if show_toggle else ""
            )
            sc_blocks.append(
                f'<div class="sc" id="{sid}"><div class="bg-base"></div><div class="ph-stage">'
                f'<div class="ph-copy"><div class="ph-step mono">{eyebrow}</div>'
                f'<div class="ph-h">{head_html}</div>'
                f'{toggle_block}</div>'
                f'<div class="iphone" id="{sid}_ph"><div class="iphone-scr"><div class="notch"></div>'
                f'<div class="ph-date">{date_lbl}</div><div class="ph-clock">{H.escape(str(s.get("time", "4:41")))}</div>'
                f'<div class="ph-notif" id="{sid}_nt"><div class="ph-n-hd"><span class="ph-n-app"><i class="ph-n-dot"></i>{H.escape(str(s.get("app", "Work")))}</span><span>now</span></div>'
                f'<div class="ph-n-title">{H.escape(str(s.get("sender", "Manager")))}</div>'
                f'<div class="ph-n-body">{H.escape(str(s.get("message", "")))}</div></div>'
                f'{dnd_block}'
                f'</div></div></div></div>'
            )
            sc_js.append(f'tl.fromTo("#{sid}_ph",{{y:32,opacity:0.4}},{{y:0,opacity:1,duration:0.3,ease:"expo.out"}},{t:.3f});')
            sc_js.append(f'gsap.set("#{sid}_nt",{{opacity:0}});tl.fromTo("#{sid}_nt",{{y:-34,opacity:0}},{{y:0,opacity:1,duration:0.34,ease:"back.out(1.7)"}},{t + 0.35:.3f});')
            # Subtle vibration shake when message arrives (signature demo2 touch!)
            sc_js.append(f'tl.to("#{sid}_ph",{{x:-6,duration:0.06,yoyo:true,repeat:5,ease:"sine.inOut"}},{t + 0.42:.3f});')
            if show_toggle:
                tg_at = t + min(1.55, dur * 0.55)
                sc_js.append(
                    f'gsap.set("#{sid}_dnd",{{opacity:0}});tl.to("#{sid}_tgk",{{x:32,duration:0.25,ease:"power2.out"}},{tg_at:.3f});'
                    f'tl.to("#{sid}_tgp",{{backgroundColor:"#38BDF8",duration:0.25}},{tg_at:.3f});'
                    f'tl.set("#{sid}_tgs",{{innerText:{json.dumps(tg_after)}}},{tg_at + 0.08:.3f});'
                    f'tl.fromTo("#{sid}_dnd",{{y:14,opacity:0}},{{y:0,opacity:1,duration:0.28}},{tg_at:.3f});'
                )
        elif typ == "bars":
            lp = max(10, min(90, int(s.get("left_pct", 55))))
            rp = 100 - lp
            bg_tag = f'<img class="fullimg" id="{sid}_i" src="assets/img/{s["_img"]}" alt=""/>' if s.get("_img") else '<div class="bg-base"></div>'
            dim_layer = '<div class="vignette" style="background:rgba(17,18,22,0.58)"></div>' if s.get("_img") else ""
            sc_blocks.append(
                f'<div class="sc" id="{sid}">{bg_tag}{dim_layer}<div class="s8-overlay">'
                f'<div class="s8-pill mono">{H.escape(str(s.get("heading", "FOCUS SPLIT")).upper())}</div>'
                f'<div class="s8-bar-card" id="{sid}_bc"><div class="s8-lbls"><span style="color:#38BDF8">{H.escape(str(s.get("left_label", "Available Focus")))} · {lp}%</span>'
                f'<span style="color:#FCA5A5">{H.escape(str(s.get("right_label", "Drained")))} · {rp}%</span></div>'
                f'<div class="s8-track"><div class="s8-now" id="{sid}_n"></div><div class="s8-stuck" id="{sid}_st" style="width:{rp}%"></div></div></div></div></div>'
            )
            if s.get("_img"):
                sc_js.append(f'tl.fromTo("#{sid}_i",{{scale:1.06,x:-24}},{{scale:1.13,x:10,duration:{dur:.2f},ease:"none"}},{t:.3f});')
            sc_js.append(f'tl.fromTo("#{sid}_bc",{{y:26,opacity:0.4}},{{y:0,opacity:1,duration:0.3,ease:"expo.out"}},{t:.3f});')
            sc_js.append(f'gsap.set("#{sid}_st",{{opacity:0}});tl.to("#{sid}_n",{{scaleX:{lp/100:.2f},duration:0.7,ease:"power2.inOut"}},{t + 0.3:.3f});tl.to("#{sid}_st",{{opacity:1,duration:0.35}},{t + 0.5:.3f});')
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
.vignette { position: absolute; inset: 0; background: linear-gradient(180deg, rgba(17,18,22,0.22) 0%, rgba(17,18,22,0.06) 44%, rgba(17,18,22,0.68) 76%, rgba(17,18,22,0.95) 100%); }
.vignette-side { position: absolute; inset: 0; background: linear-gradient(90deg, rgba(17,18,22,0.14) 0%, rgba(17,18,22,0.28) 42%, rgba(17,18,22,0.82) 72%, rgba(17,18,22,0.95) 100%); }
.vignette-dim { position: absolute; inset: 0; background: linear-gradient(180deg, rgba(17,18,22,0.52) 0%, rgba(17,18,22,0.40) 48%, rgba(17,18,22,0.86) 100%); }
.serif-it { font-family: "Playfair Display", Georgia, serif; font-style: italic; font-weight: 600; }
.cyan-glow { color: #38BDF8; text-shadow: 0 0 32px rgba(56,189,248,0.62), 0 0 10px rgba(56,189,248,0.42); }
.mono { font-family: "JetBrains Mono", monospace; }
.ar-label { position: absolute; right: 110px; top: 300px; text-align: right; max-width: 820px; }
.ar-eyebrow { font-size: 20px; letter-spacing: 0.16em; text-transform: uppercase; color: #38BDF8; margin-bottom: 14px; }
.ar-title { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 92px; line-height: 0.96; letter-spacing: -0.03em; text-transform: uppercase; color: #F4F4F2; }
.ctx-stage { position: absolute; left: 100px; right: 100px; top: 210px; height: 420px; display: flex; align-items: center; justify-content: center; gap: 36px; }
.wcard { width: 460px; height: 310px; border-radius: 22px; padding: 30px; box-sizing: border-box; background: rgba(24,26,33,0.94); border: 1.5px solid #2F3646; box-shadow: 0 32px 80px rgba(0,0,0,0.62), inset 0 1px 0 rgba(255,255,255,0.08); display: flex; flex-direction: column; justify-content: space-between; }
.wcard.accent { border-color: #38BDF8; box-shadow: 0 32px 80px rgba(0,0,0,0.62), 0 0 42px rgba(56,189,248,0.22), inset 0 1px 0 rgba(255,255,255,0.1); }
.wcard-hd { display: flex; align-items: center; gap: 16px; }
.wico { width: 58px; height: 58px; border-radius: 14px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
.wcard-app { font-size: 22px; font-weight: 700; color: #F4F4F2; }
.wcard-time { font-size: 15px; color: #94A3B8; margin-top: 2px; }
.wcard-msg { font-size: 24px; line-height: 1.38; color: #E2E8F0; font-weight: 500; }
.wcard-foot { display: flex; align-items: center; justify-content: space-between; font-size: 16px; font-weight: 600; color: #94A3B8; }
.prog-track { width: 100%; height: 12px; border-radius: 6px; background: #262C3B; overflow: hidden; margin-top: 12px; }
.prog-fill { height: 100%; border-radius: 6px; background: linear-gradient(90deg, #F59E0B, #F97316); }
.live-pill { padding: 6px 14px; border-radius: 999px; background: rgba(239,68,68,0.18); color: #FCA5A5; border: 1px solid rgba(239,68,68,0.45); font-size: 14px; font-weight: 700; display: inline-flex; align-items: center; gap: 8px; }
.live-dot { width: 9px; height: 9px; border-radius: 50%; background: #EF4444; }
.ctx-arr { flex-shrink: 0; color: #38BDF8; opacity: 0.7; }
.br-stage { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: flex-start; padding-top: 170px; }
.br-meta { width: 1460px; display: flex; justify-content: space-between; align-items: center; margin-bottom: 22px; }
.br-time { font-size: 24px; font-weight: 700; color: #94A3B8; letter-spacing: 0.1em; }
.br-count { padding: 10px 26px; border-radius: 999px; font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 26px; background: #181A21; border: 2px solid #38BDF8; color: #38BDF8; }
.br-count.warn { border-color: #EF4444; color: #FCA5A5; background: rgba(239,68,68,0.14); }
.browser { width: 1460px; height: 430px; border-radius: 22px; overflow: hidden; background: #181A21; border: 1.5px solid #2F3646; box-shadow: 0 42px 100px rgba(0,0,0,0.72), inset 0 1px 0 rgba(255,255,255,0.08); }
.br-top { height: 74px; background: #0E1016; border-bottom: 1.5px solid #282E3D; display: flex; align-items: center; padding: 0 18px; gap: 10px; }
.br-dots { display: flex; gap: 8px; margin-right: 12px; flex-shrink: 0; }
.br-dots i { width: 13px; height: 13px; border-radius: 50%; display: block; }
.br-tabs { display: flex; gap: 6px; flex: 1; overflow: hidden; align-items: flex-end; height: 56px; }
.btab { height: 46px; padding: 0 14px; border-radius: 10px 10px 0 0; background: #202430; border: 1px solid #313849; border-bottom: none; display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0; font-size: 14px; font-weight: 600; color: #CBD5E1; white-space: nowrap; overflow: hidden; }
.btab span { overflow: hidden; text-overflow: ellipsis; }
.btab .bdot { width: 8px; height: 8px; border-radius: 50%; background: #38BDF8; flex-shrink: 0; }
.btab.hot .bdot { background: #EF4444; box-shadow: 0 0 8px rgba(239,68,68,0.8); }
.br-body { padding: 48px 56px; display: flex; align-items: center; justify-content: center; height: 356px; box-sizing: border-box; }
.br-calm { text-align: center; width: 100%; }
.br-calm-title { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 72px; color: #F4F4F2; letter-spacing: -0.02em; }
.br-calm-sub { font-size: 26px; color: #94A3B8; margin-top: 12px; }
.nb-badge { position: absolute; left: 86px; top: 68px; display: flex; align-items: center; gap: 14px; padding: 12px 24px; border-radius: 999px; background: rgba(17,18,22,0.86); border: 1.5px solid #38BDF8; font-size: 20px; font-weight: 700; color: #F4F4F2; }
.nb-badge b { color: #38BDF8; }
.note-stage { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; padding-bottom: 120px; }
.note-paper { width: 780px; padding: 56px 64px; border-radius: 18px; background: linear-gradient(180deg, #F9F8F4 0%, #EFECE3 100%); color: #16181F; box-shadow: 0 50px 120px rgba(0,0,0,0.78), 0 0 80px rgba(56,189,248,0.12); transform: rotate(-0.8deg); }
.nb-ink-hdr { font-size: 16px; letter-spacing: 0.14em; text-transform: uppercase; color: #646873; font-weight: 700; margin-bottom: 22px; padding-bottom: 12px; border-bottom: 1.5px solid rgba(31,34,42,0.22); }
.nb-ink-task { font-family: "Playfair Display", Georgia, serif; font-style: italic; font-weight: 600; font-size: 46px; line-height: 1.28; color: #16181F; }
.nb-ink-check { margin-top: 34px; display: inline-flex; align-items: center; gap: 10px; padding: 10px 20px; border-radius: 999px; background: rgba(14,165,233,0.16); border: 1.5px solid #0284C7; color: #0369A1; font-size: 18px; font-weight: 700; }
.k-center { position: absolute; left: 100px; right: 100px; top: 0; bottom: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }
.k-big { font-family: "Montserrat", sans-serif; font-weight: 900; font-size: 112px; line-height: 1.02; letter-spacing: -0.03em; text-transform: uppercase; color: #F4F4F2; }
.k-line { position: relative; display: inline-block; }
.k-slash { position: absolute; left: -3%; right: -3%; top: 52%; height: 14px; border-radius: 7px; background: #EF4444; box-shadow: 0 0 26px rgba(239,68,68,0.7); transform-origin: 0% 50%; }
.k-sub { margin-bottom: 20px; font-size: 28px; color: #64748B; font-weight: 600; letter-spacing: 0.1em; }
.paper-stage { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; padding-bottom: 140px; }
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
.ph-stage { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 100px; padding-bottom: 180px; }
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
.ph-dnd { margin-top: auto; margin-bottom: 18px; display: inline-flex; align-items: center; gap: 10px; padding: 10px 20px; border-radius: 999px; background: rgba(56,189,248,0.18); border: 1px solid rgba(56,189,248,0.55); color: #38BDF8; font-size: 15px; font-weight: 700; }
.s8-overlay { position: absolute; left: 100px; right: 100px; top: 240px; display: flex; flex-direction: column; align-items: center; }
.s8-pill { padding: 10px 24px; border-radius: 999px; background: rgba(17,18,22,0.78); border: 1px solid rgba(56,189,248,0.5); font-size: 18px; letter-spacing: 0.14em; color: #38BDF8; font-weight: 600; text-transform: uppercase; }
.s8-bar-card { margin-top: 38px; width: 1040px; padding: 38px 46px; border-radius: 22px; background: rgba(17,18,22,0.84); border: 1.5px solid #2F3646; box-shadow: 0 32px 80px rgba(0,0,0,0.65), inset 0 1px 0 rgba(255,255,255,0.08); }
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
    script_chars = len(script_text)
    est_min = round(wc / 180.0, 1)
    print(f"Script ready: {script_chars} chars | {wc} words (~{est_min} min at 180 WPM)")
    (out / "script.txt").write_text(script_text, encoding="utf8")

    if args.dry_run:
        fake_words = [{"w": w, "s": round(i * 0.33, 2), "e": round((i + 1) * 0.33, 2)} for i, w in enumerate(script_text.split())]
        est_dur = max(30.0, wc * 0.33)
        plan = generate_scene_plan(title, script_text, fake_words, est_dur, args.channel)
        resolved = resolve_scene_times(plan["scenes"], fake_words, est_dur, max_hold=4.5)
        (out / "scenes.json").write_text(json.dumps({"thumbnail": plan.get("thumbnail"), "shorts": plan.get("shorts"), "scenes": resolved}, indent=2), encoding="utf8")
        print(f"DRY RUN OK: {len(resolved)} resolved scenes (max_hold<=4.5s) saved to {out / 'scenes.json'}")
        return

    # 2. Voiceover (locked: Kokoro-82M am_michael, speed 1.0, chunked for unlimited length!)
    print("=== Step 2: Generating chunked voiceover (Kokoro-82M am_michael) ===")
    hf_bin = shutil.which("hyperframes") or "hyperframes"
    _, _, raw_dur = synthesize_tts_chunked(script_text, audio_dir, hf_bin)
    print(f"Raw TTS complete: {raw_dur:.2f}s for {wc} words")

    # 3. Transcribe + Tighten pauses (-14 LUFS)
    print("=== Step 3: Transcribing (faster-whisper small.en) & tightening audio ===")
    subprocess.run([sys.executable, str(ROOT / "tools" / "transcribe.py"), "voice.mp3", str(out / "script.txt")], cwd=str(audio_dir), check=True)
    subprocess.run([sys.executable, str(ROOT / "tools" / "tighten.py")], cwd=str(audio_dir), check=True)

    words_data = json.loads((audio_dir / "words_tight.json").read_text(encoding="utf8"))
    words = [w for seg in words_data for w in seg["words"]]
    voice_end = _probe_duration(audio_dir / "voice_tight.wav")
    end_sec = round(voice_end + 1.6, 2)
    actual_wpm = round((wc / max(1.0, voice_end)) * 60.0, 1)
    print(f"Audio finalized: {voice_end:.2f}s voice ({len(words)} transcribed / {wc} script words, ~{actual_wpm} WPM) -> {end_sec:.2f}s video")
    # Loud truncation guard so silent partial renders can never ship again
    if wc >= 40:
        min_voice_sec = (wc / 260.0) * 60.0
        if voice_end < min_voice_sec:
            raise RuntimeError(
                f"Voiceover truncation detected! {voice_end:.1f}s is too short for {wc} words "
                f"(expected >= {min_voice_sec:.1f}s). Aborting instead of publishing a cut-off video."
            )

    # 4. Scene plan from Llama 3.3 70B (chunked + hard max_hold <= 4.5s)
    print("=== Step 4: Planning fast visual scenes (max_hold <= 4.5s) ===")
    plan = generate_scene_plan(title, script_text, words, end_sec, args.channel)
    scenes = resolve_scene_times(plan["scenes"], words, end_sec, max_hold=4.5)
    (out / "scenes.json").write_text(json.dumps({"thumbnail": plan.get("thumbnail"), "shorts": plan.get("shorts"), "scenes": scenes}, indent=2), encoding="utf8")

    # Save Shorts guide
    shorts_md = [f"# Shorts Guide — {title}", ""]
    for i, sh in enumerate(plan.get("shorts", [])[:3], 1):
        shorts_md += [f"## Short {i}", f"- **Hook:** {sh.get('hook', '')}", f"- **Start:** {sh.get('start_quote', '')}", f"- **End:** {sh.get('end_quote', '')}", ""]
    (out / "shorts.md").write_text("\n".join(shorts_md), encoding="utf8")

    # 5. Assets: Fonts + Ambient + Quota-smart Pixabay / Cloudflare FLUX + Thumbnail
    print("=== Step 5: Fetching fonts, ambient bed, and visuals ===")
    download_fonts(fdir)
    shutil.copy2(audio_dir / "voice_tight.wav", proj_dir / "assets" / "voice_tight.wav")
    make_ambient(proj_dir / "assets" / "ambient.wav", end_sec)

    used_px: set[int] = set()
    first_img_path = None
    flux_used = 0
    max_flux = 45  # Bespoke dark-studio FLUX images FIRST so videos match demo2 mood (zero banana peels / smiling teams!)
    fb_i = 0

    for idx, s in enumerate(scenes):
        if s.get("type") not in ("image", "hero_overlay", "image_quote", "bars", "note_card"):
            continue
        dst = img_dir / f"scene_{idx:03d}.jpg"
        ok = False
        prompt_txt = str(s.get("image_prompt") or "").strip()
        if not prompt_txt:
            anchor_hint = str(s.get("anchor") or s.get("stock_query") or title)
            prompt_txt = f"Minimalist dark studio still-life scene representing {anchor_hint}, slate-obsidian lighting with subtle cyan rim light, no faces, no text"
        # Use FLUX first for cohesive studio quality; fall back ONLY to curated dark-filtered Pixabay queries
        if flux_used < max_flux:
            ok = fetch_cf_image(prompt_txt, dst)
            if ok:
                flux_used += 1
        if not ok:
            for _ in range(4):
                fq = _FALLBACK_STOCK_QUERIES[fb_i % len(_FALLBACK_STOCK_QUERIES)]
                fb_i += 1
                if fetch_pixabay_image(fq, dst, used_px):
                    ok = True
                    break
        if ok:
            s["_img"] = dst.name
            if first_img_path is None:
                first_img_path = dst
    print(f"Visual assets ready: {sum(1 for s in scenes if s.get('_img'))} images ({flux_used} FLUX AI + {len(used_px)} Pixabay HD)")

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
