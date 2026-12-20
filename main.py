import os
import shutil
import datetime
import subprocess
import asyncio
import json
from pathlib import Path
from typing import List, Dict, Optional, Tuple

from nicegui import ui, app, native
from PIL import Image, ExifTags, ImageOps
from pillow_heif import register_heif_opener
# import easygui # Removed due to Mac tkinter issues

# 1. Register HEIC opener
register_heif_opener()

# Import helper
from collage_utils import CANVAS_SIZE, LAYOUTS, MIN_ZOOM, collage_slots, crop_box, generate_collage

# State file path for save/load functionality
STATE_FILE_PATH = Path.home() / '.weekly_photo_organizer_state.json'


# NiceGUI re-executes this script on page reload. Keep the desktop session
# on the running application so a WebView reconnect cannot clear the calendar.
if not hasattr(app.state, 'organizer'):
    app.state.organizer = {
        'year': datetime.date.today().year + 1,
        'source_folder': '',
        'images': [],  # List of Path objects
        'weeks_data': {}, # Key: Week Number (0-52), Value: Path or None (Display Image)
        'weeks_originals': {}, # Key: Week Number, Value: List[Path] (Original Source Images)
        'dragged_image': None,
        'drag_source': None, # 'source' or int (week number)
        'preview_image': None, # current preview path
        'weeks_collage_config': {}, # Per-week layout, spacing and photo crops
    }
state = app.state.organizer

# --- Helper Functions ---

_creation_date_cache: Dict[Path, datetime.datetime] = {}

def get_image_creation_date(file_path: Path) -> datetime.datetime:
    """Extracts creation date from EXIF or falls back to file modification time."""
    cached = _creation_date_cache.get(file_path)
    if cached:
        return cached

    result = None
    try:
        with Image.open(file_path) as image:
            exif = image.getexif()
            # 36867 (DateTimeOriginal) lives in the Exif sub-IFD; 306 (DateTime) in IFD0
            date_str = exif.get_ifd(0x8769).get(36867) or exif.get(306)

        if date_str:
            result = datetime.datetime.strptime(date_str, '%Y:%m:%d %H:%M:%S')
    except Exception as e:
        print(f"Error reading EXIF for {file_path.name}: {e}")

    if result is None:
        # Fallback to file modification time
        result = datetime.datetime.fromtimestamp(file_path.stat().st_mtime)

    _creation_date_cache[file_path] = result
    return result

def get_display_size(file_path: Path) -> Tuple[int, int]:
    """Image size after EXIF rotation (swaps w/h for rotated photos), without decoding pixels."""
    with Image.open(file_path) as img:
        w, h = img.size
        orientation = img.getexif().get(0x0112, 1)
    if orientation in (5, 6, 7, 8):
        w, h = h, w
    return w, h

def get_weeks_for_year(year: int) -> List[Tuple[datetime.date, datetime.date]]:
    """
    Returns a list of 53 tuples (start_date, end_date) representing weeks.
    Week 1 starts on the Sunday of the week containing Jan 1st.
    """
    jan1 = datetime.date(year, 1, 1)
    # weekday(): Mon=0, Sun=6.
    # We want Start Date to be the Sunday.
    # If Jan 1 is Sunday (6), offset is 0.
    # If Jan 1 is Monday (0), offset is -1 (previous day is Sunday?) 
    # Wait, "Week 1 starts on SUNDAY ... containing Jan 1"
    # Logic: Go back to the nearest Sunday.
    
    # Python weekday: Mon=0, Tue=1, ... Sun=6
    # (jan1.weekday() + 1) % 7 gives days since Sunday?
    # Sun(6) + 1 = 7 % 7 = 0. Perfect.
    # Mon(0) + 1 = 1. We need to subtract 1 day.
    
    days_since_sunday = (jan1.weekday() + 1) % 7
    start_date = jan1 - datetime.timedelta(days=days_since_sunday)
    
    weeks = []
    current_start = start_date
    for _ in range(53):
        current_end = current_start + datetime.timedelta(days=6)
        weeks.append((current_start, current_end))
        current_start = current_end + datetime.timedelta(days=1)
        
    return weeks

def load_images():
    """Loads images from source folder, sorts by creation date."""
    folder = state['source_folder']
    if not folder or not os.path.isdir(folder):
        ui.notify('Invalid source folder')
        return

    supported_exts = {'.jpg', '.jpeg', '.png', '.heic', '.heif', '.hif'}
    files = [
        p for p in Path(folder).iterdir() 
        if p.is_file() and p.suffix.lower() in supported_exts
    ]
    
    # Sort with key caching
    files_with_dates = []
    for f in files:
        files_with_dates.append((f, get_image_creation_date(f)))
        
    files_with_dates.sort(key=lambda x: x[1])
    state['images'] = [x[0] for x in files_with_dates]
    refresh_drawer_ui()

def clear_drag_state():
    state['dragged_image'] = None
    state['drag_source'] = None

def refresh_week_display(week_num: int):
    """Recomputes a week's display image from its assigned originals."""
    originals = state['weeks_originals'].get(week_num, [])
    if not originals:
        state['weeks_data'][week_num] = None
        state['weeks_collage_config'].pop(week_num, None)
    elif len(originals) == 1:
        state['weeks_data'][week_num] = originals[0]
        state['weeks_collage_config'].pop(week_num, None)
    else:
        config = state['weeks_collage_config'].get(week_num, {})
        try:
            state['weeks_data'][week_num] = generate_collage(
                originals, Path(state['source_folder']), spacing=config.get('spacing', 0),
                slot_configs=config.get('slots'), layout=config.get('layout'),
            )
        except (OSError, ValueError) as e:
            state['weeks_data'][week_num] = originals[0]
            ui.notify(f'Could not create collage: {e}', type='negative')

def save_state():
    """Saves current state to a JSON file for later resumption."""
    if not state['source_folder']:
        ui.notify('Select a source folder before saving.', type='warning')
        return
    try:
        # Convert Path objects to strings for JSON serialization
        save_data = {
            'year': state['year'],
            'source_folder': state['source_folder'],
            'images': [str(p) for p in state['images']],
            'weeks_data': {str(k): str(v) if v else None for k, v in state['weeks_data'].items()},
            'weeks_originals': {str(k): [str(p) for p in v] for k, v in state['weeks_originals'].items()},
            'weeks_collage_config': {str(k): v for k, v in state.get('weeks_collage_config', {}).items()},
        }
        
        with open(STATE_FILE_PATH, 'w') as f:
            json.dump(save_data, f, indent=2)
        
        ui.notify('Progress saved successfully!', type='positive')
    except Exception as e:
        ui.notify(f'Error saving state: {e}', type='negative')

def load_state():
    """Loads state from JSON file and restores the session."""
    global folder_input, year_input

    if not STATE_FILE_PATH.exists():
        ui.notify('No saved session found.', type='warning')
        return
    
    try:
        with open(STATE_FILE_PATH, 'r') as f:
            save_data = json.load(f)
        
        # Restore state
        state['year'] = save_data.get('year', datetime.date.today().year + 1)
        state['source_folder'] = save_data.get('source_folder', '')
        state['images'] = [Path(p) for p in save_data.get('images', [])]
        state['weeks_data'] = {int(k): Path(v) if v else None for k, v in save_data.get('weeks_data', {}).items()}
        state['weeks_originals'] = {int(k): [Path(p) for p in v] for k, v in save_data.get('weeks_originals', {}).items()}
        
        # Restore collage config
        # Just direct copy for now since it is basic types (int, float, dict)
        if 'weeks_collage_config' in save_data:
             state['weeks_collage_config'] = {int(k): v for k, v in save_data['weeks_collage_config'].items()}
        else:
             state['weeks_collage_config'] = {}

        # Update UI
        if hasattr(folder_input, 'value'):
            folder_input.value = state['source_folder']
        if hasattr(year_input, 'value'):
            year_input.value = state['year']

        refresh_drawer_ui()
        refresh_grid_ui()
        
        ui.notify('Session restored successfully!', type='positive')
    except Exception as e:
        ui.notify(f'Error loading state: {e}', type='negative')

def reset_cell(week_num: int):
    """Resets a week cell, returning all assigned photos back to the source panel."""
    # Get all original images from this cell
    originals = state['weeks_originals'].get(week_num, [])
    
    # Return them to state['images']
    for img_path in originals:
        if img_path not in state['images']:
            state['images'].append(img_path)
    
    # Re-sort images by date
    state['images'].sort(key=lambda x: get_image_creation_date(x))
    
    # Clear the cell
    state['weeks_data'][week_num] = None
    state['weeks_originals'][week_num] = []
    state['weeks_collage_config'].pop(week_num, None)

    # Refresh UI
    refresh_drawer_ui()
    refresh_grid_ui()
    
    ui.notify(f'Week {week_num} reset')


def remove_image_from_source(img_path: Path):
    """Removes an image from the source list (but not from disk)."""
    if img_path in state['images']:
        state['images'].remove(img_path)
        # Also clear any selection or drag state if needed
        if state['dragged_image'] == img_path:
            state['dragged_image'] = None
            state['drag_source'] = None
        refresh_drawer_ui()
        ui.notify('Image removed from list')

# --- UI Components ---

@ui.refreshable
def refresh_drawer_ui():
    """Refreshes the left column with draggable image cards."""
    left_drawer.clear()
    with left_drawer:
        # Source is also a Drop Zone for returning images
        left_drawer.classes('relative')
        
        # Overlay for drop indication or just handle on the container
        def on_drop(e):
            dragged = state['dragged_image']
            source = state['drag_source']
            if dragged and source != 'source':
                # Figure out what to return. Dragging a collage thumbnail
                # (a generated temp file, not one of the originals) returns
                # all of that week's photos.
                returned = [dragged]
                if isinstance(source, int):
                    originals = state['weeks_originals'].get(source, [])
                    if originals and dragged not in originals:
                        returned = list(originals)
                    for img in returned:
                        if img in originals:
                            originals.remove(img)
                    refresh_week_display(source)
                    refresh_grid_ui()

                # Return to source (never the generated collage file itself)
                changed = False
                for img in returned:
                    if img not in state['images'] and img.parent.name != 'temp_collages':
                        state['images'].append(img)
                        changed = True
                if changed:
                    # Resort by date
                    state['images'].sort(key=get_image_creation_date)

                clear_drag_state()
                refresh_drawer_ui()
                ui.notify('Image returned to source')

        left_drawer.on('drop', on_drop)
        # Client side prop for smooth drop
        left_drawer.props('ondragover="event.preventDefault()"')

        if not state['images']:
            ui.label('No images found or all assigned.').classes('text-gray-400 italic')
            return
            
        # Grid Layout
        with ui.grid(columns=3).classes('w-full gap-2 p-1'): 
            for img_path in state['images']:
                # Draggable Card
                # Use a specific container for each to be neat
                with ui.card().classes('p-0 cursor-move border-0 shadow-none bg-transparent relative group') as card:
                    card.props('draggable')
                    
                    def on_drag_start(e, p=img_path):
                        state['dragged_image'] = p
                        state['drag_source'] = 'source'

                    card.on('dragstart', on_drag_start)
                    # Clear drag state even if the drop never lands on a target,
                    # otherwise the zoom preview stays blocked
                    card.on('dragend', lambda e: clear_drag_state())
                    
                    # Display Date & Square Thumb
                    c_date = get_image_creation_date(img_path)
                    date_str = c_date.strftime('%Y-%m-%d %H:%M')
                    
                    with ui.column().classes('w-full items-center p-0 gap-0'):
                        # Image is standard, draggable via parent
                        ui.image(img_path).classes('w-full h-24 object-cover rounded')
                        
                        ui.label(date_str).classes('text-[10px] text-gray-600 leading-tight text-center')

                    # Zoom Icon Overlay
                    # Use 'absolute' positioning
                    with ui.icon('zoom_in', color='white').classes('absolute top-1 right-1 bg-black/50 rounded-full p-1 cursor-pointer hover:bg-blue-600 transition-colors') as zoom_btn:
                         zoom_btn.on('click', lambda e, p=img_path: open_preview(p))
                         # Prevent drag start on the icon itself
                         # We only stop mousedown to prevent drag. We ALLOW click to bubble (or handling it here is enough).
                         zoom_btn.props('draggable="false" onmousedown="event.stopPropagation()"')

                    # Context Menu for Delete
                    with card:
                        with ui.context_menu():
                            ui.menu_item('Delete', on_click=lambda p=img_path: remove_image_from_source(p))

weeks_grid = None

@ui.refreshable
def refresh_grid_ui():
    """Refreshes the right grid of weeks."""
    if weeks_grid:
        weeks_grid.clear()
        
    year = int(state['year'])
    weeks = get_weeks_for_year(year)
    
    with weeks_grid:
        for i, (start, end) in enumerate(weeks):
            week_num = i + 1
            wk_date_str = f"{start.strftime('%b %d')} - {end.strftime('%b %d')}"
            
            # Drop Zone Card
            with ui.card().classes('w-full h-32 p-1 relative border-2').style('border-color: #e5e7eb') as drop_card:
                drop_card.classes('hover:bg-blue-50 transition-colors')
                
                # Header
                with ui.row().classes('w-full justify-between items-start px-1'):
                    ui.label(f"W {week_num:02d}").classes('font-bold text-xs text-blue-800')
                    ui.label(wk_date_str).classes('text-xs text-gray-500')
                
                # Dropped Content Container
                content_area = ui.column().classes('w-full h-full justify-center items-center overflow-hidden')
                
                # Check if we have an image for this week
                current_img = state['weeks_data'].get(week_num)
                
                is_collage = len(state['weeks_originals'].get(week_num, [])) > 1

                def render_assigned_image(img_p, container):
                    with container:
                        container.clear()
                        # Make assigned image draggable too (to move to another week or back source)
                        with ui.image(img_p).classes('w-full h-20 object-contain rounded cursor-move') as img_el:
                            img_el.props('draggable')
                            if is_collage:
                                img_el.props('fit=contain')
                                img_el.bind_source_from(state, 'weeks_data', lambda data, w=week_num: data[w])
                            def on_drag_start_assigned(e, w=week_num):
                                state['dragged_image'] = state['weeks_data'][w]
                                state['drag_source'] = w
                            img_el.on('dragstart', on_drag_start_assigned)
                            img_el.on('dragend', lambda e: clear_drag_state())
                        
                if current_img:
                    render_assigned_image(current_img, content_area)
                    # Add right-click context menu for reset
                    with drop_card:
                        with ui.context_menu():
                            ui.menu_item('Reset Cell', on_click=lambda w=week_num: reset_cell(w))
                            if is_collage:
                                ui.menu_item('Adjust Collage', on_click=lambda w=week_num: open_collage_editor(w))
                    if is_collage:
                        drop_card.props('title="Double-click to customize collage"')
                        drop_card.on('dblclick.prevent', lambda e, w=week_num: open_collage_editor(w), args=[])
                else:
                    with content_area:
                        ui.icon('add_photo_alternate', size='2em', color='grey-300')
                
                # Drop Logic
                # Crucial: 'ondragover' must prevent default to allow dropping. 
                # Doing this via props prevents server roundtrip latency issues.
                drop_card.props('ondragover="event.preventDefault()"')
                    
                def on_drop(e, w=week_num, c=content_area):
                    dragged = state['dragged_image']

                    if dragged:
                        # 1. Figure out which photos are moving. Dragging a collage
                        # thumbnail (a generated temp file, not one of the originals)
                        # moves all of that week's photos.
                        moved = [dragged]
                        for k in list(state['weeks_data'].keys()):
                            if k != w and state['weeks_data'][k] == dragged:
                                originals_k = state['weeks_originals'].get(k, [])
                                if dragged not in originals_k:
                                    if originals_k:
                                        moved = list(originals_k)
                                    else:
                                        state['weeks_data'][k] = None
                                break

                        # 2. Remove the moved photos from the source list and any other week
                        for img in moved:
                            if img in state['images']:
                                state['images'].remove(img)
                            for k in list(state['weeks_originals'].keys()):
                                if k != w and img in state['weeks_originals'][k]:
                                    state['weeks_originals'][k].remove(img)
                                    refresh_week_display(k)

                        # 3. Add to New Week (Accumulate)
                        current_originals = state['weeks_originals'].setdefault(w, [])
                        added = False
                        for img in moved:
                            # Avoid duplicates; never adopt a generated collage file as a photo
                            if img not in current_originals and img.parent.name != 'temp_collages':
                                current_originals.append(img)
                                added = True

                        # 4. Determine Display Image
                        if added:
                            if len(current_originals) > 1:
                                ui.notify(f'Generating collage for {len(current_originals)} images...')
                            # Layout changes when the photo count changes, so drop saved adjustments
                            state['weeks_collage_config'].pop(w, None)
                            refresh_week_display(w)

                        # 5. Global Refresh to ensure UI consistency
                        # This is slightly heavier but guarantees 0 duplication visual bugs
                        refresh_grid_ui()
                        refresh_drawer_ui()

                        ui.notify(f'Assigned to Week {w}')
                        clear_drag_state()

                # drop_card.on('dragover', on_dragover) # Removed server-side handler
                drop_card.on('drop', on_drop)
                

# --- Processing Logic ---

def get_sorted_folder() -> Path:
    return Path(state['source_folder']) / f"Sorted_{state['year']}"

def export_week(w_num: int, sorted_folder: Path):
    """Exports one week's display image as Sorted_<year>/NNN.jpg."""
    img_path = state['weeks_data'].get(w_num)
    if not img_path:
        return

    # Target Name: 001.jpg, 053.jpg
    target_path = sorted_folder / f"{w_num:03d}.jpg"

    with Image.open(img_path) as im:
        # Apply EXIF rotation so portrait phone photos aren't sideways
        im = ImageOps.exif_transpose(im)

        # Convert to RGB if necessary (e.g. from RGBA or CMYK)
        if im.mode != 'RGB':
            im = im.convert('RGB')

        im.save(target_path, 'JPEG', quality=95)

def process_and_organize():
    if not state['weeks_data']:
        ui.notify('No photos assigned to weeks!', type='warning')
        return

    folder = Path(state['source_folder'])
    if not folder.exists():
        ui.notify('Source folder seems missing.')
        return

    sorted_folder = get_sorted_folder()
    sorted_folder.mkdir(exist_ok=True)

    count = 0
    for w_num, img_path in state['weeks_data'].items():
        if not img_path: continue
        try:
            export_week(w_num, sorted_folder)
            count += 1
        except Exception as e:
            ui.notify(f"Error processing Week {w_num}: {e}", type='negative')

    ui.notify(f"Success! Processed {count} files into {sorted_folder.name}", type='positive')
    # Open folder
    # os.system(f'open "{sorted_folder}"') # Mac specific
    
    
# --- Main Layout ---

with ui.column().classes('w-full h-screen p-0'):
    
    # 0. Global Preview Overlay (Using ui.dialog for proper z-index)
    with ui.dialog() as preview_dialog, ui.card().classes('p-0 bg-transparent border-0 shadow-none items-center justify-center w-full h-full'):
        # Click background to close is default for dialog
        preview_image_el = ui.image().classes('max-w-[90vw] max-h-[90vh] object-contain cursor-pointer')
        preview_image_el.on('click', preview_dialog.close)
        
    def open_preview(path):
        if state['dragged_image']: return
        
        if 'preview_dialog' in globals() and preview_dialog:
            preview_image_el.set_source(str(path))
            preview_dialog.open()
        else:
             ui.notify("Error: Preview dialog not initialized", type='negative')

    # --- Collage Editor ---
    editor_dialog = ui.dialog()

    def open_collage_editor(week_num):
        originals = state['weeks_originals'].get(week_num, [])[:4]
        qty = len(originals)
        if qty < 2:
            return
        try:
            sizes = [get_display_size(path) for path in originals]
        except (OSError, ValueError) as e:
            ui.notify(f'Could not open photo: {e}', type='negative')
            return

        # Work on a private draft. Closing the dialog discards all changes.
        saved = state['weeks_collage_config'].get(week_num, {})
        layouts = LAYOUTS[qty]
        layout = saved['layout'] if saved.get('layout') in layouts else layouts[0]
        saved_slots = saved.get('slots', [])
        default_crop = {'center_x': 0.5, 'center_y': 0.5, 'zoom': 1.0}
        crops = [default_crop.copy() for _ in originals]
        for crop, previous in zip(crops, saved_slots):
            crop.update(previous)
            crop['zoom'] = max(MIN_ZOOM, crop['zoom'])
        selected = 0
        rects = []
        frames, photos, buttons = [], [], {}
        width, height = CANVAS_SIZE

        def position(rect):
            x, y, w, h = rect
            return (f'left: {100*x/width}%; top: {100*y/height}%; '
                    f'width: {100*w/width}%; height: {100*h/height}%')

        def display_crop(i, dx=0, dy=0):
            # Drag distances are fractions of the visible slot, independent of window size.
            w, h = sizes[i]
            size = rects[i][2:]
            crop = crops[i]
            left, top, right, bottom = crop_box((w, h), size, crop)
            if dx or dy:
                crop['center_x'] = ((left + right) / 2 - dx * (right - left)) / w
                crop['center_y'] = ((top + bottom) / 2 - dy * (bottom - top)) / h
                left, top, right, bottom = crop_box((w, h), size, crop)
                # Trying a different layout alone should not overwrite the chosen focal point.
                crop['center_x'] = (left + right) / (2 * w)
                crop['center_y'] = (top + bottom) / (2 * h)
            vw, vh = right - left, bottom - top
            photos[i].style(f'left: {-100*left/vw}%; top: {-100*top/vh}%; '
                            f'width: {100*w/vw}%; height: {100*h/vh}%')

        def set_layout(name):
            nonlocal layout, rects
            layout = name
            gap = int(spacing.value)
            spacing_label.set_text(f'{gap} px')
            rects = collage_slots(qty, layout, gap)
            for key, button in buttons.items():
                active = key == layout
                button.props(f'aria-pressed="{str(active).lower()}"')
                button.style('background: #eff6ff; color: #2563eb; border-color: #2563eb' if active
                             else 'background: white; color: #64748b; border-color: #dbe2ea')
            for i, rect in enumerate(rects):
                frames[i].style(position(rect))
                display_crop(i)
            selection.style(position(rects[selected]))

        def select_photo(i):
            nonlocal selected
            selected = i
            selection.style(position(rects[i]))
            photo_label.set_text(f'Photo {i + 1} of {qty}')
            zoom.value = crops[i]['zoom']
            zoom_label.set_text(f'{zoom.value:.2f}×')

        def set_zoom(e):
            crops[selected]['zoom'] = e.value
            zoom_label.set_text(f'{e.value:.2f}×')
            display_crop(selected)

        def wheel(e, i):
            if not e.args['deltaY']:
                return
            select_photo(i)
            step = 0.05 if e.args['deltaY'] < 0 else -0.05
            zoom.value = max(MIN_ZOOM, min(5, round(zoom.value + step, 2)))

        def reset_photo():
            crops[selected] = default_crop.copy()
            select_photo(selected)
            display_crop(selected)

        async def save_collage_edits():
            if not save_button.enabled or not editor_dialog.value:
                return
            save_button.disable()
            save_button.props('loading')
            editor_dialog.props('persistent')
            editor_card.props('inert')
            previous_image = state['weeks_data'][week_num]
            sorted_folder = get_sorted_folder()
            config = {'layout': layout, 'spacing': int(spacing.value), 'slots': [c.copy() for c in crops]}
            try:
                # Keep WebView heartbeats running while Pillow decodes full-resolution photos.
                result = await asyncio.to_thread(
                    generate_collage, originals, Path(state['source_folder']),
                    config['spacing'], config['slots'], config['layout'],
                )
            except (OSError, ValueError) as e:
                if not editor_dialog.is_deleted:
                    ui.notify(f'Could not save collage: {e}', type='negative')
                return
            finally:
                if not editor_dialog.is_deleted:
                    editor_dialog.props(remove='persistent')
                    editor_card.props(remove='inert')
                    save_button.props(remove='loading')
                    save_button.enable()

            # A reconnected window may already have reassigned this week.
            if state['weeks_data'].get(week_num) != previous_image or get_sorted_folder() != sorted_folder:
                return
            state['weeks_collage_config'][week_num] = config
            state['weeks_data'][week_num] = result

            # Keep an existing export in sync with the edited week.
            message, status = 'Collage updated!', 'positive'
            target = sorted_folder / f"{week_num:03d}.jpg"
            if target.exists():
                try:
                    export_week(week_num, sorted_folder)
                    message = f'Updated {sorted_folder.name}/{target.name}'
                except Exception as e:
                    message, status = f'Could not update {target.name}: {e}', 'negative'
            if not editor_dialog.is_deleted:
                editor_dialog.close()
                ui.notify(message, type=status)

        editor_dialog.clear()
        with editor_dialog, ui.card().classes('p-0 gap-0 no-wrap').style('width: 1060px; max-width: 96vw') as editor_card:
            with ui.row().classes('w-full items-center px-6 py-4 gap-3 border-b border-gray-200'):
                ui.label('Customize Collage').classes('text-xl font-bold text-blue-900')
                ui.label(f'Week {week_num:02d}').classes('text-gray-500')
                ui.space()
                ui.button('Cancel', on_click=editor_dialog.close).props('flat no-caps color=grey-8')
                save_button = ui.button('Save', on_click=save_collage_edits).props('unelevated no-caps icon=check')
            with ui.row().classes('w-full no-wrap gap-0'):
                with ui.element('div').classes('flex flex-1 items-center justify-center bg-gray-100 p-5'):
                    with ui.element('div').classes('relative bg-white shadow-md').style(
                            'aspect-ratio: 4/3; width: min(100%, calc((100vh - 160px) * 4 / 3))'):
                        for i, path in enumerate(originals):
                            with ui.element('div').classes('absolute overflow-hidden cursor-grab select-none') as frame:
                                frame.style('touch-action: none')
                                frames.append(frame)
                                photos.append(ui.image(path).props('draggable=false').classes('absolute pointer-events-none'))
                                frame.on('pointerdown', lambda e, idx=i: select_photo(idx), js_handler="""
                                    e => {
                                        if (e.button !== 0) return;
                                        e.currentTarget.setPointerCapture(e.pointerId);
                                        e.currentTarget.lastX = e.clientX;
                                        e.currentTarget.lastY = e.clientY;
                                        emit({});
                                    }""")
                                frame.on('pointermove', lambda e, idx=i: display_crop(idx, **e.args), js_handler="""
                                    e => {
                                        const frame = e.currentTarget;
                                        if (!frame.hasPointerCapture(e.pointerId)) return;
                                        const box = frame.getBoundingClientRect();
                                        emit({dx: (e.clientX - frame.lastX) / box.width,
                                              dy: (e.clientY - frame.lastY) / box.height});
                                        frame.lastX = e.clientX;
                                        frame.lastY = e.clientY;
                                    }""")
                                frame.on('wheel.prevent', lambda e, idx=i: wheel(e, idx), args=['deltaY'])
                        selection = ui.element('div').classes('absolute pointer-events-none').style(
                            'box-shadow: inset 0 0 0 3px #2563eb, inset 0 0 0 4px white')

                with ui.column().classes('p-6 gap-3 shrink-0').style('width: 290px'):
                    ui.label('Layout').classes('font-bold text-base')
                    with ui.grid(columns=2).classes('w-full gap-2'):
                        for name in layouts:
                            with ui.element('button').classes('column items-center rounded-lg border gap-1 py-2') as button:
                                buttons[name] = button
                                button.on('click', lambda e, key=name: set_layout(key), args=[])
                                with ui.element('div').classes('relative').style('width: 44px; height: 33px'):
                                    for rect in collage_slots(qty, name, 90):
                                        ui.element('div').classes('absolute rounded-sm').style(
                                            f'background: currentColor; {position(rect)}')
                                ui.label(name).classes('text-xs font-medium')
                    with ui.row().classes('w-full justify-between mt-2'):
                        ui.label('Spacing')
                        spacing_label = ui.label().classes('text-gray-500')
                    spacing = ui.slider(min=0, max=50, value=saved.get('spacing', 0),
                                        on_change=lambda: set_layout(layout)).classes('w-full')
                    ui.separator()
                    with ui.row().classes('w-full justify-between items-center'):
                        photo_label = ui.label().classes('font-bold text-base')
                        ui.button('Reset', on_click=reset_photo).props('flat dense no-caps icon=restart_alt')
                    with ui.row().classes('w-full justify-between'):
                        ui.label('Zoom')
                        zoom_label = ui.label().classes('text-gray-500')
                    zoom = ui.slider(min=MIN_ZOOM, max=5, step=0.01, value=1, on_change=set_zoom).classes('w-full')
                    ui.label('Click a photo to select it. Drag to reposition or scroll to zoom.').classes('text-sm text-gray-500')

        set_layout(layout)
        select_photo(0)
        editor_dialog.open()

    # 1. Header
    with ui.row().classes('w-full bg-blue-100 p-4 items-center gap-4'):
        ui.label('Weekly Photo Organizer').classes('text-xl font-bold text-blue-900')
        
        def on_year_change(e):
            if e.value is None:
                return
            state['year'] = int(e.value)
            refresh_grid_ui()

        year_input = ui.number(label='Year', value=state['year'], format='%.0f',
                               on_change=on_year_change).classes('w-24')
        

        async def pick_folder():
            # Use AppleScript to pick folder, works robustly on macOS without extra deps
            try:
                # Run async to avoid blocking UI loop
                # Command: choose folder with prompt "Select Source Folder"
                # 'POSIX path of' converts the AppleScript alias to standard path
                
                cmd = [
                    "osascript", "-e",
                    'return POSIX path of (choose folder with prompt "Select Source Folder")'
                ]
                
                # Execute in executor to be safe with blocking IO
                loop = asyncio.get_running_loop()
                result = await loop.run_in_executor(
                    None, 
                    lambda: subprocess.run(cmd, capture_output=True, text=True)
                )
                
                if result.returncode == 0:
                    path = result.stdout.strip()
                    if path:
                        state['source_folder'] = path
                        folder_input.value = path
                        load_images()
                else:
                    # User cancelled (usually returncode 1) or error
                    pass 
                    
            except Exception as e:
                ui.notify(f"Error picking folder: {e}", type='negative')

        folder_input = ui.input('Source Directory', value=state['source_folder']).classes('w-96').props('readonly')
        ui.button('Select Source', icon='folder', on_click=pick_folder)
        
        ui.space()
        ui.button('Save', icon='bookmark', on_click=save_state).classes('bg-yellow-600')
        ui.button('Load', icon='restore', on_click=load_state).classes('bg-orange-600')
        ui.button('Process & Rename', icon='save', on_click=process_and_organize).classes('bg-green-600')

    # 2. Main Split Area
    with ui.splitter(value=25).classes('w-full h-full') as splitter:
        
        # Left Drawer (Source)
        with splitter.before:
            with ui.column().classes('w-full h-full p-2 bg-gray-50 overflow-y-auto'):
                ui.label('Source Photos').classes('font-bold text-gray-700 mb-2')
                left_drawer = ui.column().classes('w-full')
                refresh_drawer_ui()

        # Right Grid (Destination)
        with splitter.after:
            with ui.column().classes('w-full h-full p-4 bg-white overflow-y-auto'):
                ui.label('Weekly Plan').classes('font-bold text-gray-700 mb-2')
                # Grid wrapper
                weeks_grid = ui.grid(columns=4).classes('w-full gap-4')
                refresh_grid_ui()

# Start the App
if __name__ in {"__main__", "__mp_main__"}:
    # Note: 'native=True' creates a standalone window.
    ui.run(title='Weekly Photo Organizer', native=True, window_size=(1200, 800), reload=False)
