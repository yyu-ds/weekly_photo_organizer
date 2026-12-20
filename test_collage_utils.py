import unittest
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from collage_utils import CANVAS_SIZE, LAYOUTS, collage_slots, crop_box, generate_collage


class CollageTests(unittest.TestCase):
    def test_original_layouts_are_defaults(self):
        self.assertEqual(collage_slots(2), [(0, 0, 800, 1200), (800, 0, 800, 1200)])
        self.assertEqual(collage_slots(3), [(0, 0, 800, 1200), (800, 0, 800, 600), (800, 600, 800, 600)])
        self.assertEqual(collage_slots(4), [(0, 0, 800, 600), (800, 0, 800, 600),
                                            (0, 600, 800, 600), (800, 600, 800, 600)])

    def test_layouts_fill_canvas_and_respect_spacing(self):
        width, height = CANVAS_SIZE
        for qty, layouts in LAYOUTS.items():
            for layout in layouts:
                for gap in (0, 17, 50):
                    with self.subTest(qty=qty, layout=layout, gap=gap):
                        slots = collage_slots(qty, layout, gap)
                        self.assertEqual(len(slots), qty)
                        for x, y, w, h in slots:
                            self.assertTrue(0 <= x < x + w <= width)
                            self.assertTrue(0 <= y < y + h <= height)
                        for (x, y, w, h), (a, b, c, d) in combinations(slots, 2):
                            self.assertTrue(x + w + gap <= a or a + c + gap <= x or
                                            y + h + gap <= b or b + d + gap <= y)
                        if not gap:
                            self.assertEqual(sum(w * h for _, _, w, h in slots), width * height)

    def test_pan_and_zoom_stay_inside_photo(self):
        self.assertEqual(crop_box((900, 600), (800, 1200), {}), (250, 0, 650, 600))
        config = {'zoom': 2, 'center_x': 1.2, 'center_y': -0.2}
        self.assertEqual(crop_box((900, 600), (800, 1200), config), (700, 0, 900, 300))

    def test_zoom_out_allows_padding_and_panning_to_the_edge(self):
        self.assertEqual(crop_box((600, 900), (1200, 800), {'zoom': 0.5}), (-300, 50, 900, 850))
        config = {'zoom': 0.1, 'center_x': -2, 'center_y': 3}
        self.assertEqual(crop_box((800, 600), (800, 600), config), (-2400, 0, 800, 2400))

    def test_four_photo_zoom_out_renders_white_space_inside_one_slot(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'photo.png'
            Image.new('RGB', (800, 600), 'black').save(path)
            crops = [{'zoom': 0.25, 'center_x': 0.0}]
            result = generate_collage([path] * 4, path.parent, slot_configs=crops)
            with Image.open(result) as rendered:
                first_slot = rendered.crop((0, 0, 800, 600)).convert('L')
                photo = first_slot.point(lambda v: 255 if v < 128 else 0)
                self.assertEqual(photo.getbbox(), (400, 225, 600, 375))
                for point in [(801, 50), (5, 605), (1200, 900)]:
                    self.assertEqual(rendered.getpixel(point), (0, 0, 0))

    def test_render_uses_selected_layout_and_independent_crops(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'bands.png'
            photo = Image.new('RGB', (600, 600), 'red')
            photo.paste('blue', (0, 300, 600, 600))
            photo.save(path)
            crops = [{'center_y': 1, 'zoom': 2}, {'center_y': 0}]
            result = generate_collage([path, path], path.parent, spacing=40, slot_configs=crops, layout='Rows')
            with Image.open(result) as rendered:
                self.assertEqual(rendered.size, CANVAS_SIZE)
                self.assertGreater(rendered.getpixel((800, 300))[2], 245)
                self.assertEqual(rendered.getpixel((800, 600)), (255, 255, 255))
                self.assertGreater(rendered.getpixel((800, 900))[0], 245)
