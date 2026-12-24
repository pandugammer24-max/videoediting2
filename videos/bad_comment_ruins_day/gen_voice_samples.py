"""Generate 3 distinct, natural camera-talk ~1-minute voice samples via Edge Neural TTS.

Produces 3 MP3 samples in videos/bad_comment_ruins_day/voice_samples/:
  01_andrew_warm_friend.mp3   (en-US-AndrewMultilingualNeural)
  02_brian_casual_buddy.mp3   (en-US-BrianMultilingualNeural)
  03_ava_natural_warm.mp3     (en-US-AvaMultilingualNeural)
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess

import edge_tts
import numpy as np
import soundfile as sf

V = pathlib.Path(__file__).resolve().parent
OUT_DIR = V / "voice_samples"
TMP_DIR = OUT_DIR / "_tmp"
SR = 48000

# Subtle human rhythm per natural spoken beat (native pitch only, varied rate + breath pause).
BEATS = [
    ("Hey, how was your week?", +2, 0.40),
    ("Really, stop and think about it for a second.", 0, 0.24),
    ("You probably had a good week, right?", +5, 0.26),
    ("You did your work. You helped someone out.", +5, 0.18),
    ("Someone even said, thank you, to you. Everything was going fine.", +1, 0.48),
    ("And then one person sends you one short message.", 0, 0.22),
    ("Something like... This is not good. Can you do it again?", -3, 0.44),
    ("And just like that, your whole day is gone.", -4, 0.54),
    ("All the good things you did this week? You forget them in one second.", +5, 0.20),
    ("You read that bad message one time.", +2, 0.16),
    ("Then you read it again. And again.", +4, 0.24),
    ("You go home, you sit down to eat dinner, and you are still thinking about it.", +3, 0.26),
    ("You are eating your food, but your mind is still fighting with that one person.", +1, 0.30),
    ("And that person? They probably forgot about that message twenty minutes later!", +6, 0.46),
    ("Crazy, right?", +1, 0.52),
    ("Look, if this happens to you, please don't feel bad about yourself.", -2, 0.26),
    ("Nothing is wrong with you. You are not weak. You just care.", -4, 0.48),
    ("Hey, if you like real talks like this, hit subscribe. It really helps a lot. Okay, let's get back to it.", +3, 0.30),
]

VOICES = [
    (
        "01_andrew_warm_friend",
        ["en-US-AndrewMultilingualNeural", "en-US-AndrewNeural"],
        0,  # base rate offset %
        "Warm, confident friend looking straight at the camera",
    ),
    (
        "02_brian_casual_buddy",
        ["en-US-BrianMultilingualNeural", "en-US-BrianNeural"],
        +3,
        "Casual, relaxed, energetic buddy talking off the cuff",
    ),
    (
        "03_ava_natural_warm",
        ["en-US-AvaMultilingualNeural", "en-US-AvaNeural"],
        +1,
        "Warm, calm, confident natural female camera voice",
    ),
]


def fmt_rate(pct: int) -> str:
    return f"+{pct}%" if pct >= 0 else f"{pct}%"


def trim_clip(wav_path: pathlib.Path) -> np.ndarray:
    data, sr = sf.read(wav_path, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    # Trim leading/trailing digital silence while keeping 18ms smooth breath head/tail.
    amp = np.abs(data)
    thresh = 0.004
    idx = np.where(amp > thresh)[0]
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


async def synth_phrase(text: str, voice: str, rate_pct: int, out_mp3: pathlib.Path) -> None:
    for attempt in range(4):
        try:
            comm = edge_tts.Communicate(text=text, voice=voice, rate=fmt_rate(rate_pct))
            await comm.save(str(out_mp3))
            return
        except Exception as exc:
            if attempt == 3:
                raise
            print(f"  retry {attempt+1} for {voice}: {exc}", flush=True)
            await asyncio.sleep(1.5 * (attempt + 1))


async def build_all() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)

    try:
        avail = {v["ShortName"] for v in await edge_tts.list_voices()}
    except Exception:
        avail = set()
    meta = []

    for slug, candidates, base_rate, desc in VOICES:
        chosen = next((c for c in candidates if c in avail), candidates[0]) if avail else candidates[0]
        print(f"\n=== Generating {slug} ({chosen}) ===", flush=True)
        chunks: list[np.ndarray] = [np.zeros(int(0.18 * SR), dtype="float32")]

        for i, (text, delta_rate, pause_s) in enumerate(BEATS):
            mp3_p = TMP_DIR / f"{slug}_{i:02d}.mp3"
            wav_p = TMP_DIR / f"{slug}_{i:02d}.wav"
            await synth_phrase(text, chosen, base_rate + delta_rate, mp3_p)
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(mp3_p), "-ar", str(SR), "-ac", "1", str(wav_p)],
                check=True,
            )
            chunks.append(trim_clip(wav_p))
            chunks.append(np.zeros(int(pause_s * SR), dtype="float32"))

        raw = np.concatenate(chunks)
        # Subtle -64 dB warm room floor prevents unnatural dead-digital drops between words.
        rng = np.random.default_rng(42)
        room = rng.normal(0.0, 0.00055, size=len(raw)).astype("float32")
        combined = np.clip(raw + room, -0.99, 0.99)

        raw_wav = TMP_DIR / f"{slug}_raw.wav"
        sf.write(raw_wav, combined, SR, subtype="PCM_16")

        final_mp3 = OUT_DIR / f"{slug}.mp3"
        af = (
            "highpass=f=75,"
            "equalizer=f=210:t=q:w=1.1:g=2.0,"
            "equalizer=f=3400:t=q:w=1.3:g=1.4,"
            "acompressor=threshold=-20dB:ratio=2.0:attack=15:release=140:makeup=1dB,"
            "loudnorm=I=-14.0:TP=-1.5:LRA=8"
        )
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(raw_wav), "-af", af, "-c:a", "libmp3lame", "-b:a", "192k", str(final_mp3)],
            check=True,
        )
        dur = float(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(final_mp3)],
                text=True,
            ).strip()
        )
        print(f"Saved {final_mp3.name} -> {dur:.2f}s ({final_mp3.stat().st_size // 1024} KB)", flush=True)
        meta.append({"file": final_mp3.name, "voice": chosen, "duration_s": round(dur, 2), "style": desc})

    (OUT_DIR / "samples.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(build_all())
