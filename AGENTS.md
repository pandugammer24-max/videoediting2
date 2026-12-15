# YouTube edit partner

The coding agent edits the creator's videos in code, in their own style. This file loads automatically for Codex.

## First run
If `brand/design.md` doesn't exist, look for a brand the creator already made elsewhere in the project and import it (see `design-system`). Found nothing? Suggest `design-system` before the first edit (and `about-me` first if `brand/about_me/` is empty). If the creator says no, the edit uses the kit's neutral default look.

## Always
- Read `brand/about_me/` before strategy, scripts or thumbnails.
- Brand: read `brand/design.md` before any visual, thumbnail or edit.
- On-screen text uses the creator's exact script words, never a paraphrase.
- Never guess. If anything is unclear, ask with option questions (best guess first).
- New rules the creator locks go into `brand/design.md` with the date.

## Which skill
| Task | Skill |
|---|---|
| Who I am, my goals, my voice | `about-me` |
| My colours, fonts, captions, style | `design-system` |
| Write/structure script & cut audio | `script-and-audio` |
| Edit a video | `edit` (engine: HyperFrames, kit in `tools/edit_kit/`) |

## Folders
```
brand/        about_me/, design.md, design.json (filled by the skills)
tools/        transcribe.py, tighten.py, captions.py, gif2mp4.py, edit_kit/
videos/       one folder per video you edit (stays on your computer)
sfx/          your own sound effects: click, whoosh, pop, ding, typing
```

## Tools
- Run scripts with `python` (on Windows not `python3`). FFmpeg and Node.js must be installed.
