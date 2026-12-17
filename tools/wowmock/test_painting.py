"""A painting backdrop is the client's art cropped to the given box, scaled to the canvas and dimmed."""

import unittest

import wowmock
from PIL import Image


class PaintingUi:
    scale = 2

    def __init__(self):
        self.refs = []

    def texture(self, ref):
        self.refs.append(ref)
        art = Image.new("RGBA", (200, 200), (200, 0, 0, 255))
        art.paste((0, 0, 200, 255), (0, 100, 200, 200))
        return art

    def canvas(self, width, height):
        return wowmock.Canvas(self, width, height)


class PaintingTest(unittest.TestCase):
    def test_crops_scales_and_dims(self):
        ui = PaintingUi()
        canvas = wowmock.painting(ui, 131833, (0, 100, 200, 200), 80, 40)
        self.assertEqual(ui.refs, [131833])
        self.assertEqual(canvas.image.size, (160, 80))
        red, green, blue, alpha = canvas.image.getpixel((80, 40))
        self.assertEqual((red, green, alpha), (0, 0, 255))
        self.assertEqual(blue, round(200 * 0.55))

    def test_box_past_the_edge_is_refused(self):
        with self.assertRaises(ValueError):
            wowmock.painting(PaintingUi(), 131833, (0, 100, 200, 260), 80, 40)


if __name__ == "__main__":
    unittest.main()
