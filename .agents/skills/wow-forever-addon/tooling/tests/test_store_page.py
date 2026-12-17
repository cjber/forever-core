import tempfile
import unittest
from pathlib import Path

from forever_tools import credits, family, store_page

REPO = "demo-forever"
RAW = f"https://raw.githubusercontent.com/cjber/{REPO}/main"


def page(shots=3, features=3, extra_heading=False, caption="These images are generated previews of the Demo UI."):
    parts = ["Demo Forever shows things in the stock UI."]
    for n in range(shots):
        parts += [f"![Shot {n}]({RAW}/docs/screenshots/s{n}.png)", f"Caption {n}."]
    parts += [caption, "## Features"]
    parts.append("\n".join(f"- **Thing {n}.** It does thing {n}." for n in range(features)))
    if extra_heading:
        parts += ["## Prices", "How prices work."]
    parts += [
        "## Usage",
        "Type `/demo`.",
        "For a bug report, paste `/demo report`.",
        "Translated into German (corrections welcome through the "
        f"[translation form](https://github.com/cjber/{REPO}/issues/new?template=translation.yml)).",
        family.BLOCK,
        store_page.SPONSOR,
        store_page.buttons(REPO),
        store_page.source_line(REPO),
        store_page.AI_LINE,
    ]
    return "\n\n".join(parts) + "\n"


class StorePageTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "docs/screenshots").mkdir(parents=True)
        for n in range(8):
            (self.root / f"docs/screenshots/s{n}.png").write_bytes(b"")
        for name in ("discord-button.png", "github-sponsors-button.png", "kofi-button.png"):
            (self.root / "docs" / name).write_bytes(b"")
        (self.root / "Locales").mkdir()
        for locale in ("enUS", "deDE"):
            (self.root / f"Locales/{locale}.lua").write_text("", encoding="utf-8")
        (self.root / "Demo.toc").write_text(
            f"## Interface: 16001\n## Title: |cff00ff00Demo Forever|r\n## X-Website: https://github.com/cjber/{REPO}\n",
            encoding="utf-8",
        )

    def check(self, text):
        (self.root / store_page.FILE).write_text(text, encoding="utf-8")
        return store_page.check(self.root)

    def test_template_page_passes(self):
        self.assertEqual(self.check(page()), [])
        self.assertEqual(self.check(page(shots=6, features=8, extra_heading=True)), [])

    def test_capture_caption_passes_and_others_fail(self):
        self.assertEqual(self.check(page(caption="These images are captures from the game client.")), [])
        for caption in ("These images are screenshots.", "These images are captures from the game client"):
            self.assertTrue(any("images line" in p for p in self.check(page(caption=caption))))

    def test_mixed_page_names_every_preview_and_captions_the_capture(self):
        line = "The first image is an in-game capture. The {} images are generated previews of the Demo UI."
        mixed = page(shots=5, caption=line.format("dungeon map, chat, nameplate and tooltip"))
        text = mixed.replace("Caption 0.", "Captured in game: your target is outlined.")
        self.assertEqual(self.check(text), [])
        self.assertTrue(any("open its caption with" in p for p in self.check(mixed)))
        unnamed = text.replace("dungeon map, chat, nameplate and tooltip", "dungeon map, chat and nameplate")
        self.assertTrue(any("names 3 generated previews; the page has 4" in p for p in self.check(unnamed)))
        self.assertTrue(any("no caption" in p for p in self.check(text.replace("\n\nCaption 4.", ""))))
        lead_only = text.replace(line.format("dungeon map, chat, nameplate and tooltip"), line.split(" The {}")[0])
        self.assertTrue(any("images line" in p for p in self.check(lead_only)))

    def test_preview_lead_before_captures_needs_its_caption(self):
        line = "The first image is a generated preview of the Demo UI. The others are captures from the game client."
        mixed = page(caption=line)
        self.assertEqual(self.check(mixed.replace("Caption 0.", "Generated preview: your target is outlined.")), [])
        self.assertTrue(any("open its caption with 'Generated preview: '" in p for p in self.check(mixed)))
        first_only = page(caption=line.split(" The others")[0])
        self.assertTrue(any("images line" in p for p in self.check(first_only)))
        lead_last = f"Demo Forever shows things.\n\n{line}\n\n![Shot 0]({RAW}/docs/screenshots/s0.png)"
        self.assertTrue(any("open its caption with" in p for p in self.check(lead_last)))

    def test_any_mix_labels_every_caption(self):
        line = (
            "Each caption says whether its image is a capture from the game client"
            " or a generated preview of the Demo UI."
        )
        mixed = page(caption=line)
        labelled = mixed.replace("Caption 0.", "Generated preview: a.").replace("Caption 1.", "Generated preview: b.")
        self.assertEqual(self.check(labelled.replace("Caption 2.", "Captured in game: c.")), [])
        problems = self.check(labelled)
        self.assertEqual(len(problems), 1)
        self.assertIn("s2.png's caption with 'Captured in game: ' or 'Generated preview: '", problems[0])

    def test_image_count_bounds(self):
        self.assertTrue(any("2 screenshots" in p for p in self.check(page(shots=2))))
        self.assertTrue(any("7 screenshots" in p for p in self.check(page(shots=7))))

    def test_missing_screenshot_file(self):
        text = page().replace("s0.png", "gone.png")
        self.assertTrue(any("gone.png is not in docs/screenshots/" in p for p in self.check(text)))

    def test_uncaptioned_image(self):
        text = page().replace("\n\nCaption 0.", "")
        self.assertTrue(any("no caption" in p for p in self.check(text)))

    def test_feature_bullet_form(self):
        text = page().replace("- **Thing 0.** It", "- **Thing 0**: it")
        self.assertTrue(any("bold name" in p for p in self.check(text)))

    def test_missing_usage_and_buttons(self):
        text = page().replace("## Usage", "## Help").replace(store_page.buttons(REPO), "")
        problems = self.check(text)
        self.assertTrue(any("`## Usage` missing" in p for p in problems))
        self.assertTrue(any("must end with" in p for p in problems))

    def test_donation_links_at_the_top_fail(self):
        foot = f"{store_page.SPONSOR}\n\n{store_page.buttons(REPO)}\n\n"
        text = page().replace(foot, "").replace("stock UI.\n\n", "stock UI.\n\n" + foot)
        self.assertTrue(any("must end with" in p for p in self.check(text)))

    def test_translation_line_only_when_translated(self):
        text = "\n\n".join(b for b in page().split("\n\n") if not b.startswith("Translated into"))
        self.assertTrue(any("translation line" in p for p in self.check(text)))
        (self.root / "Locales/deDE.lua").unlink()
        self.assertEqual(self.check(text), [])

    def test_pitch_opens_with_toc_title(self):
        text = page().replace("Demo Forever shows", "Shows")
        self.assertTrue(any("TOC title" in p for p in self.check(text)))

    def test_word_cap(self):
        text = page().replace("How prices work.", "") + ("word " * store_page.MAX_WORDS)
        self.assertTrue(any("prose words" in p for p in self.check(text)))

    def test_word_cap_ignores_the_generated_credits_block(self):
        block = credits.render_block([{"name": f"Player Number {n}", "what": ""} for n in range(400)])
        self.assertGreater(len(block.split()), store_page.MAX_WORDS)
        text = page().replace(store_page.SPONSOR, f"{block}\n\n{store_page.SPONSOR}")
        self.assertEqual(self.check(text), [])


if __name__ == "__main__":
    unittest.main()
