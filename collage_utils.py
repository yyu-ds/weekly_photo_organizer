import uuid
from pathlib import Path
from typing import List, Optional, Dict
from PIL import Image, ImageOps

CANVAS_SIZE = (1600, 1200)
MIN_ZOOM = 0.25
# The first layout for each photo count is also the default for older sessions.
LAYOUTS = {
    1: ('Single',),
    2: ('Columns', 'Rows', 'Wide left', 'Wide right'),
    3: ('Large left', 'Large right', 'Large top', 'Columns'),
    4: ('Grid', 'Large left', 'Large right', 'Large top'),
}


def collage_slots(qty: int, layout: Optional[str] = None, spacing: int = 0):
    """Return (x, y, width, height) in output pixels, in photo order."""
    width, height = CANVAS_SIZE
    if layout not in LAYOUTS[qty]:
        layout = LAYOUTS[qty][0]

    def split(length, count):
        # Split the available pixels without losing the remainder at the far edge.
        available = length - spacing * (count - 1)
        for i in range(count):
            start = available * i // count
            yield start + spacing * i, available * (i + 1) // count - start

    if layout in ('Single', 'Grid', 'Columns', 'Rows'):
        cols = {'Single': 1, 'Grid': 2, 'Columns': qty, 'Rows': 1}[layout]
        return [(x, y, w, h) for y, h in split(height, qty // cols)
                for x, w in split(width, cols)]

    if layout == 'Large top':
        (_, top), (y, bottom) = split(height, 2)
        return [(0, 0, width, top)] + [(x, y, w, bottom) for x, w in split(width, qty - 1)]

    left = (width - spacing) // 2
    if layout == 'Wide left':
        left = (width - spacing) * 2 // 3
    elif layout == 'Wide right':
        left = (width - spacing) // 3
    right = width - spacing - left
    if layout == 'Large right':
        return [(0, y, left, h) for y, h in split(height, qty - 1)] + [(left + spacing, 0, right, height)]
    return [(0, 0, left, height)] + [(left + spacing, y, right, h) for y, h in split(height, qty - 1)]


def crop_box(image_size, slot_size, config):
    """Slot bounds in source pixels, including any space around a zoomed-out photo."""
    width, height = image_size
    w, h = slot_size
    scale = max(w / width, h / height) * max(MIN_ZOOM, config.get('zoom', 1))

    def bounds(length, visible, center):
        # Keep the smaller of the photo and the slot fully inside the larger.
        low, high = sorted((0, length - visible))
        start = max(low, min(high, length * center - visible / 2))
        return start, start + visible

    left, right = bounds(width, w / scale, config.get('center_x', 0.5))
    top, bottom = bounds(height, h / scale, config.get('center_y', 0.5))
    return left, top, right, bottom


def generate_collage(image_paths: List[Path], output_folder: Path, spacing: int = 0,
                     slot_configs: Optional[List[Dict]] = None, layout: Optional[str] = None) -> Optional[Path]:
    """Render a 4:3 collage using the same slots and crops as the editor."""
    if not image_paths:
        return None

    paths = image_paths[:4]
    slots = collage_slots(len(paths), layout, spacing)
    canvas = Image.new('RGB', CANVAS_SIZE, 'white')
    for i, (x, y, w, h) in enumerate(slots):
        config = slot_configs[i] if slot_configs and i < len(slot_configs) else {}
        with Image.open(paths[i]) as original:
            img = ImageOps.exif_transpose(original)
            if img.mode != 'RGB':
                img = img.convert('RGB')
            left, top, right, bottom = crop_box(img.size, (w, h), config)
            # Resize only the part covered by the photo, leaving the canvas white elsewhere.
            box = (max(0, left), max(0, top), min(img.width, right), min(img.height, bottom))
            scale = w / (right - left)
            dx, dy = round((box[0] - left) * scale), round((box[1] - top) * scale)
            size = round((box[2] - left) * scale) - dx, round((box[3] - top) * scale) - dy
            canvas.paste(img.resize(size, box=box, resample=Image.LANCZOS), (x + dx, y + dy))

    temp_dir = output_folder / 'temp_collages'
    temp_dir.mkdir(exist_ok=True)
    # A timestamp would collide when regenerated twice within the same second.
    out_path = temp_dir / f"collage_{uuid.uuid4().hex[:12]}.jpg"
    canvas.save(out_path, quality=90)
    return out_path
