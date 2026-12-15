# Design System
Updated: 2026-12-15

Channel mood: **Sleek, bold, focused** — dark, high-contrast, cinematic minimalism built for **working professionals (25–40) in the UK, USA, and Canada** (Psychology & Self-Improvement, faceless AI voiceover).
Reference inspiration: `@TubeSenseiofficial` (clean minimal cards, restrained palette, one sharp glowing accent, smooth purposeful motion) — adapted into our own original look.

## Palette
- **Background:** `#111216` (Obsidian Charcoal) — sleek dark studio feel, easier on the eyes across 8–12 min videos than pure `#000000`.
- **Text:** `#F4F4F2` (Soft Off-White) — **17.0:1 contrast** against `#111216` (AAA). Crisp without harsh pure-white glare.
- **Main Accent:** `#38BDF8` (Electric Cyan-Blue) — **8.74:1 contrast** against `#111216`. Calm, sharp authority for professionals.
- **Second Accent:** None (`null`) — one brand accent only. Standard signal red (wrong/minus) and green (right/plus) are allowed *only* inside comparisons/diffs.
- **Card / Surface (derived):** slightly lifted dark charcoal (`~#181A21`) with crisp `1px` subtle border. Rare editorial light card (`#F4F4F2` surface, `#111216` text) allowed *only* for paper-document / study-quote mockups.

## Typography (Google Fonts, free — max 3)
- **Titles / Big Text:** `Montserrat Black` (900) — punchy geometric authority, reads sharply on mobile feeds and thumbnails.
- **Body / Subtitles:** `Inter SemiBold` (600) — clean, neutral legibility at any size.
- **Mono / Labels / Stats / Dates:** `JetBrains Mono` (500) — crisp technical polish for study citations, years, and metrics.

## Big Text Style
- **Soft glow on the accent word only** — main words stay flat `#F4F4F2`, the single key `#38BDF8` word gets a soft diffused cyan halo (echoes the sleek dark minimal reference without neon clutter).

## Thumbnails
- **Faceless** — no face required.
- **Formula:** **One minimal glowing icon/object + 2–3 bold words** (3–5 words hard max).
- **Font:** Same `Montserrat Black` font, `#111216` dark canvas, `#F4F4F2` + one `#38BDF8` glowing word/element.

## Captions (locked 2026-12-15)
- **Style:** **On** for both Long-form & Shorts — **1 line**, bold (`Montserrat Black`, `caption_size: 62`), active spoken word highlighted in `#38BDF8` with soft glow. **Hide captions whenever big on-screen kinetic text or headline words are already showing the same line** (never duplicate the spoken text both above and below). Also hide captions on pure b-roll and the Subscribe outro card.
- **Word count:** **Minimum 5–6 words per caption line** (avoid tiny 2–3 word flashes; pass `--max 44` for 16:9 in `tools/captions.py`).
- **Transitions:** Crisp instant swap between caption chunks (0.00s crossfade overlap — never stack outgoing and incoming caption lines).
- **Position:** **Slightly lower** than mid-screen, right above the YouTube player bar safe zone (`~70%` height / `y ≤ 756px` on 1920×1080; `caption_position: "bottom"` keeps clear of the bottom 30%).
- **Exact words:** Always match the script verbatim, never paraphrased.

## Sound
- **Voiceover (locked 2026-12-15):** **Kokoro-82M `am_michael`** (*Michael*, `en-US` male, local/free via `hyperframes tts --voice am_michael --speed 1.0`), tightened via `tools/tighten.py` (~175–190 WPM).
- **Background music:** Yes — **subtle low ambient music** (`-26` to `-30 dB` under voice).
- **Loudness rule:** Voice always on top (`-14 LUFS`, `-1.5 dBTP`), **one SFX at a time** (`≥ 0.35s` gap), never covering a spoken word.
- **Planned SFX (pending files in `sfx/` — skipped on build until added):**
  - `click`, `whoosh`, `pop`, `ding`, `typing`, `hit`, `boom`
  - Drop royalty-free `.wav`/`.mp3`/`.ogg`/`.m4a` files into `sfx/` (e.g. Pixabay, Mixkit), then copy those names into `sfx` in `brand/design.json`.

## Pace
- **Long-form (16:9):** New visual beat every **2.5–3.5 s**, longest static hold **`max_hold: 4.5` s** (unless a screen recording shows a live action).
- **Shorts (9:16):** Tighter visual beats every **1.5–2.5 s**.
- **Motion feel:** Smooth, purposeful glides (`expo.out`), one animated element entering at a time, reveals synced to the exact spoken word.

## Formats
- **Long-form (16:9, 1920×1080, 5–12 min):** 1 per week — deep psychology & self-improvement guides for 25–40 professionals.
- **YouTube Shorts (9:16, 1080×1920, 30–60 s):** 2–3 per week cut from the long video's strongest hooks/frameworks; same exact palette & fonts with tighter cuts.

## Never List
- Coding-tutorial templates, markdown/`.md` file mockups (e.g., `shutdown.md`, `## Heading`), or terminal/IDE chrome in Psychology videos.
- Wrong/abstract placeholder icons (never use terminal `>_` for Slack/chat or eyeball for meetings — every icon or UI mockup must literally match the thing spoken).
- Repetitive empty dotted-line roadmap shots shown multiple times in a row.
- Cheap basic wireframe Like/Subscribe buttons with a flat triangle cursor — always build a premium sleek frosted-glass outro card (animated bell, subtle glow, smooth morph).
- Fake research presentations that look like code files — show real editorial paper/journal cards (author, publication, year) or literal cinematic visuals.
- Flashy/glitch transitions, spinning wipes, or star wipes.
- Shaky cam or flashing lights.
- Cheesy smiling corporate stock-photo people.
- Extra accent colors or rainbow palettes (only `#38BDF8`, plus semantic red/green in comparisons/diffs).
- Loud memes or brainrot chaos.
- More than one animated element entering at the same time.
- Text overlays on top of full-screen b-roll.
- Intro title cards or *"hey guys welcome back"* openers — start straight on the hook.
- Text below the bottom 30% safe zone (never let the YouTube player bar cover text).
- Fake/invented statistics, quotes, or paraphrased on-screen script words.
- Clips cut from another creator's video.

## Changed
- 2026-12-15 (voiceover locked): Permanent voiceover locked to local free **Kokoro-82M `am_michael`** (`en-US` male, speed `1.0`).
- 2026-12-15 (v2 critique rules): Never use `ytb-edit-kit`'s coding-tutorial widgets (`filecard` with `##`, `chat` desktop window, `>_`/eyeball icons, empty repeated `path` roadmap, basic `subscribe` cursor) on Psychology videos. Use bespoke cinematic dark editorial imagery, literal realistic app/phone/notification/email mockups, real journal citation cards, crisp hard-swap captions (0 overlap), and a premium glassmorphic Subscribe outro.
- 2026-12-15: Initial design system created (channel name still TBD). `sfx` in `brand/design.json` kept empty (`[]`) until royalty-free audio files are placed in `sfx/`.
