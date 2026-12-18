"""Objective tracker line colours."""

import unittest

from wowmock import TRACKER_LINE, TRACKER_LINE_COMPLETE, TrackerBlock, TrackerModule, objective_tracker


class RecordingCanvas:
    def __init__(self):
        self.drawn = []

    def text_width(self, text, _font):
        return 6 * len(text)

    def draw(self, *_args):
        pass

    def text(self, _x, _y, text, _font, color=None, **_kwargs):
        self.drawn.append((text, color))


class RecordingUi:
    def __init__(self):
        self.canvases = []

    def canvas(self, *_size):
        self.canvases.append(RecordingCanvas())
        return self.canvases[-1]

    def global_color(self, _name):
        return (1, 1, 1, 1)

    def atlas(self, _name):
        return type("Atlas", (), {"width": 1, "height": 1})()


class TrackerLineColourTest(unittest.TestCase):
    def test_line_colour_defaults_and_overrides(self):
        ui = RecordingUi()
        lines = ["plain", ("done", True, True), ("custom", False, (1, 0, 0))]
        objective_tracker(ui, [TrackerModule("M", [TrackerBlock("B", lines)])])
        colours = {text: color for text, color in ui.canvases[-1].drawn}
        self.assertEqual(colours["plain"], TRACKER_LINE)
        self.assertEqual(colours["done"], TRACKER_LINE_COMPLETE)
        self.assertEqual(colours["custom"], (1, 0, 0))


if __name__ == "__main__":
    unittest.main()
