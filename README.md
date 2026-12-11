# ZAP Magazine Studio

Turns a finished wedding, couple shoot or other session by ZAP Photography into a magazine issue.

**Stage 1 (this build):** import a folder, cull with Claude using the *select-photos* skill, arrange chapters and cover candidates, preview the pages.
Next stages: Story (Claude writes the story of the images), Choose (cover templates, masthead, style, tone), Export (300 ppi print PDF, flipbook on the ZAP VPS, optional PSDs).

## How it is built
- `ui/`: the app screens (HTML/CSS/JS, Fraunces + Inter).
- `engine/`: a local Python engine the window talks to on 127.0.0.1 with a random token.
  - `core.py`: projects, import (originals are linked, never changed), previews, the skill's scan.
  - `cull.py`: Claude culling in three passes following select-photos v1.0.0 (screening, highlights + chapters, eye check with swap candidates). Writes the skill's `photo_selection_manifest.json` and report.
  - `plan.py`: chapters to magazine pages, preview rendering.
  - `select_photos/`: the select-photos skill's own scripts, unchanged, plus a bundled face-detection file.
  - `magazine/`: the ZAP Wedding Magazine renderer, fonts and cover templates.
- `src-tauri/`: the Mac app window (Tauri v2). Starts the engine and stops it on quit.
- `.github/workflows/build-mac.yml`: builds the Intel Mac app (.dmg) on every push.

## Where things live on the Mac
- Projects: `~/ZAP Magazine Studio/Projects/<name>/` (skill layout: 02_media, 03_analysis, 04_plan, 05_delivery)
- Claude API key: macOS Keychain ("ZAP Magazine Studio")
- Cut-out model (downloaded once, 176 MB): `~/ZAP Magazine Studio/models`

## Run in development
```
pip install -r engine/requirements.txt
ZMS_UI=ui python3 engine/server.py --open
```
