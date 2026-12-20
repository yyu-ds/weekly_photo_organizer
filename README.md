# Weekly Photo Organizer

A desktop app for organizing photos into a 53-week yearly calendar. Drag photos from a source folder onto week slots, auto-generate collages for weeks with multiple photos, and export everything as sequentially-named JPEG files.

## Features

- **Drag & drop** photos onto weekly slots (supports JPG, PNG, HEIC/HEIF); drag a photo back to the source panel to unassign it
- **Auto collage** — dropping 2–4 photos on a week generates a composite image (2-up, 3-up, or 2×2 grid)
- **Collage editor** — double-click a multi-photo week to choose a layout, adjust spacing, and pan or zoom each photo independently
- **EXIF-aware** — source photos sorted by capture date (falls back to file modification time); rotation is applied so portrait phone photos export upright
- **Save / Load session** — persists work to `~/.weekly_photo_organizer_state.json`
- **Export** — converts assigned weeks to `001.jpg`–`053.jpg` in a `Sorted_<year>/` subfolder

## Requirements

- Python 3.9+
- macOS (folder picker uses `osascript`)

## Installation

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Usage

```bash
.venv/bin/python main.py
```

1. Set the **Year** in the header.
2. Click **Select Source** to choose a folder of photos.
3. Drag photos from the left panel onto week cards on the right.
4. Double-click a week with 2–4 photos, or right-click and choose **Adjust Collage**.
   Pick a layout and adjust **Spacing**. Drag a photo to reposition it. Scroll over it or select it and use **Zoom** (0.25×–5×).
   At 1× the photo fills its frame. Zooming out reveals more of the photo and leaves any unused space white.
   **Reset** recenters the selected photo at 1×. **Save** applies the collage to the week. **Cancel** discards the edits.
5. Your work survives a window refresh while the app is running. Before quitting, use **Save** in the main window to save the session, including the collage settings. Use **Load** to restore it.
6. Click **Process & Rename** to export all assigned weeks to `Sorted_<year>/`.
   Collage adjustments made after an export update the exported file automatically.

## Project Structure

```
main.py          — NiceGUI app, UI layout, drag-and-drop logic, state management
collage_utils.py — Pillow-based collage generator (pan/zoom/crop per slot)
requirements.txt — Python dependencies
```

## Dependencies

| Package | Purpose |
|---|---|
| `nicegui[native]` | Desktop UI framework |
| `pillow` | Image processing and JPEG export |
| `pillow-heif` | HEIC/HEIF file support |
