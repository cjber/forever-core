import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from store_drift import (
    Copy,
    Image,
    StoreError,
    bare_paths,
    check_modrinth,
    gallery_drift,
    html_text,
    links,
    load,
    normalise,
    report,
    text_drift,
    update_issue,
    words,
)

RAW = "https://raw.githubusercontent.com/cjber/x/main/"


def repo(files: dict[str, str]) -> Path:
    root = Path(tempfile.mkdtemp())
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


class TextTest(unittest.TestCase):
    def test_linkout_wrapper_compares_as_its_destination(self):
        wrapped = "https://www.curseforge.com/linkout?remoteUrl=https%253a%252f%252fko-fi.com%252fcjber"
        self.assertEqual(normalise(wrapped), "https://ko-fi.com/cjber")

    def test_links_include_image_and_link_targets(self):
        markdown = f"[![Ko-fi]({RAW}docs/kofi-button.png)](https://ko-fi.com/x/)\n"
        self.assertEqual(links(markdown), {f"{RAW}docs/kofi-button.png", "https://ko-fi.com/x"})

    MARKDOWN = (
        "<!-- forever-family -->\n## Tracks it\n\nIt's **free**: [sponsor me](https://github.com/sponsors/x).\n\n"
        f"![Shot]({RAW}docs/a.png)\n"
    )
    HTML = (
        "<h2>Tracks it</h2><p>It&rsquo;s <strong>free</strong>: "
        '<a href="https://github.com/sponsors/x">sponsor me</a>.</p>'
        f'<p><img src="{RAW}docs/a.png" alt="Shot"></p>'
    )

    def test_html_that_reads_like_the_markdown_matches(self):
        self.assertEqual(text_drift(self.MARKDOWN, *html_text(self.HTML)), [])

    def test_ordered_list_numbers_are_markup_not_words(self):
        html = "<h2>Usage</h2><ol><li>Install it.</li><li>Pay 1 gold.</li></ol>"
        self.assertEqual(text_drift("## Usage\n\n1. Install it.\n2. Pay 1 gold.\n", *html_text(html)), [])

    def test_html_tags_in_markdown_are_not_words(self):
        self.assertEqual(words('<p align="center">Hello</p>'), ["hello"])

    def test_extra_stored_text_is_named(self):
        found = text_drift(self.MARKDOWN, *html_text("<p>Old text.</p>" + self.HTML))
        self.assertEqual(len(found), 1)
        self.assertIn("store 'old text'", found[0])

    def test_a_changed_link_is_named(self):
        found = text_drift(self.MARKDOWN, *html_text(self.HTML.replace("sponsors/x", "sponsors/y")))
        self.assertEqual(
            found, ["links missing ['https://github.com/sponsors/x'], extra ['https://github.com/sponsors/y']"]
        )


class BarePathTest(unittest.TestCase):
    def test_paths_shown_as_text_are_named(self):
        self.assertEqual(
            bare_paths("1. `docs/screenshots/a.png`: A.\n- media/b.png | B\ndocs/screenshots/a.png"),
            ["docs/screenshots/a.png", "media/b.png", "docs/screenshots/a.png"],
        )

    def test_image_and_link_urls_are_not_text(self):
        markdown = (
            f"![A]({RAW}docs/screenshots/a.png)\n\n[shot](docs/screenshots/a.png) and "
            f'<img src="{RAW}media/b.png"> and <a href="media/b.png">b</a>\n'
            f"<{RAW}media/c.png> and {RAW}media/d.png\n"
        )
        self.assertEqual(bare_paths(markdown), [])

    def test_relative_prefixes_count_and_prose_with_media_does_not(self):
        self.assertEqual(
            bare_paths("See ./media/a.png and ../docs/screenshots/b.png."),
            ["./media/a.png", "../docs/screenshots/b.png"],
        )
        self.assertEqual(bare_paths("Share it on social media/video sites."), [])

    def test_unquoted_attributes_and_reference_links_are_urls(self):
        self.assertEqual(bare_paths("<img src=media/a.png>\n\n[shot]: docs/screenshots/a.png\n"), [])

    def test_the_alt_text_and_caption_still_count(self):
        self.assertEqual(
            bare_paths(f"![See docs/screenshots/a.png]({RAW}docs/screenshots/a.png)"), ["docs/screenshots/a.png"]
        )


class LoadTest(unittest.TestCase):
    def test_wow_addon_reads_the_toc_and_curseforge_md(self):
        root = repo(
            {
                "Addon.toc": "## Title: |cff00ff00Tweaks|r Forever\n## Notes: Small fixes.\n"
                "## X-Curse-Project-ID: 42\n",
                "docs/curseforge.md": "<!-- forever-family:start -->\nIntro.\n\n"
                f"![Map view]({RAW}docs/screenshots/map.png)\n![Button]({RAW}docs/kofi-button.png)\n",
            }
        )
        copy = load(root, "cjber/x")
        self.assertEqual(
            (copy.name, copy.summary, copy.curseforge_id, copy.modrinth_id),
            ("Tweaks Forever", "Small fixes.", "42", ""),
        )
        self.assertEqual(
            copy.curseforge_text,
            f"Intro.\n\n![Map view]({RAW}docs/screenshots/map.png)\n![Button]({RAW}docs/kofi-button.png)\n",
        )
        self.assertEqual([(i.file, i.title) for i in copy.gallery], [("docs/screenshots/map.png", "Map view")])

    def test_gallery_md_adds_images_the_description_does_not_show(self):
        root = repo(
            {
                "Addon.toc": "## Title: A\n## Notes: B\n## X-Curse-Project-ID: 1\n",
                "docs/curseforge.md": f"![Map]({RAW}docs/screenshots/map.png)\n",
                "docs/gallery.md": f"![Map]({RAW}docs/screenshots/map.png)\n![Bags](docs/screenshots/bags.png)\n",
            }
        )
        self.assertEqual(
            [i.file for i in load(root, "cjber/x").gallery], ["docs/screenshots/map.png", "docs/screenshots/bags.png"]
        )

    def test_mod_reads_store_json_and_store_md(self):
        meta = {
            "name": "Mod",
            "summary": "Does one thing.",
            "curseforge_project_id": 7,
            "modrinth_project_id": "AbC",
            "gallery": [{"file": "docs/screenshots/a.png", "title": "A", "description": "The a."}],
        }
        root = repo({"docs/store.json": json.dumps(meta), "docs/store.md": "Body.\n"})
        copy = load(root, "cjber/x", modrinth_id="AbC")
        self.assertEqual(
            (copy.curseforge_id, copy.modrinth_id, copy.curseforge_text, copy.modrinth_text),
            ("7", "AbC", "Body.\n", "Body.\n"),
        )
        self.assertEqual(copy.gallery, [Image("docs/screenshots/a.png", "A", "The a.")])
        self.assertEqual(copy.icon, "media/icon-400.png")

    def test_curseforge_md_overrides_store_md_on_curseforge_only(self):
        meta = {"name": "Pack", "summary": "S", "curseforge_project_id": 7, "modrinth_project_id": "AbC"}
        root = repo(
            {"docs/store.json": json.dumps(meta), "docs/store.md": "Both.\n", "docs/curseforge.md": "CF only.\n"}
        )
        copy = load(root, "cjber/x")
        self.assertEqual((copy.curseforge_text, copy.modrinth_text), ("CF only.\n", "Both.\n"))

    def test_a_description_showing_repository_paths_is_an_error(self):
        meta = {"name": "M", "summary": "S", "curseforge_project_id": 7}
        for name in ("docs/store.md", "docs/curseforge.md"):
            root = repo(
                {
                    "docs/store.json": json.dumps(meta),
                    "docs/store.md": "Body.\n",
                    name: "## Gallery\n\n1. `docs/screenshots/a.png`: A shot.\n",
                }
            )
            with self.assertRaisesRegex(StoreError, f"{name} shows repository paths as text.*docs/screenshots/a.png"):
                load(root, "cjber/x")

    def test_a_repository_variable_that_disagrees_is_an_error(self):
        root = repo(
            {
                "docs/store.json": json.dumps({"name": "M", "summary": "S", "curseforge_project_id": 7}),
                "docs/store.md": "B\n",
            }
        )
        with self.assertRaisesRegex(StoreError, "variable says 8"):
            load(root, "cjber/x", curseforge_id="8")

    def test_a_variable_supplies_a_missing_id(self):
        root = repo({"docs/store.json": json.dumps({"name": "M", "summary": "S"}), "docs/store.md": "B\n"})
        self.assertEqual(load(root, "cjber/x", modrinth_id="AbC").modrinth_id, "AbC")

    def test_an_id_that_is_not_plain_is_an_error(self):
        root = repo({"docs/store.json": json.dumps({"name": "M", "summary": "S"}), "docs/store.md": "B\n"})
        with self.assertRaisesRegex(StoreError, "not a plain id"):
            load(root, "cjber/x", modrinth_id="x/../other")

    def test_no_store_id_is_an_error(self):
        root = repo({"docs/store.json": json.dumps({"name": "M", "summary": "S"}), "docs/store.md": "B\n"})
        with self.assertRaisesRegex(StoreError, "no CurseForge or Modrinth project id"):
            load(root, "cjber/x")


RED, BLUE, GREEN = [200, 0, 0] * 1024, [0, 0, 200] * 1024, [0, 200, 0] * 1024
NEAR_RED = [196, 4, 3] * 1024


class GalleryTest(unittest.TestCase):
    def test_reencoded_images_in_order_with_titles_match(self):
        expected = [(Image("docs/screenshots/a.png", "A"), RED), (Image("docs/screenshots/b.png", "B"), BLUE)]
        self.assertEqual(gallery_drift(expected, [("A", "", NEAR_RED), ("B", "", BLUE)]), [])

    def test_similar_images_each_take_their_closest_card(self):
        # a is closer to b's card (6.7) than to its own re-encoded card (8.3); b matches its card exactly.
        a, stored_a = [20, 0, 200] * 1024, [20, 0, 175] * 1024
        expected = [(Image("docs/screenshots/a.png", "A"), a), (Image("docs/screenshots/b.png", "B"), BLUE)]
        self.assertEqual(gallery_drift(expected, [("A", "", stored_a), ("B", "", BLUE)]), [])

    def test_missing_extra_order_and_title_are_named(self):
        expected = [
            (Image("docs/screenshots/a.png", "A"), RED),
            (Image("docs/screenshots/b.png", "B", "The b."), BLUE),
            (Image("docs/screenshots/c.png", "C"), [90, 90, 90] * 1024),
        ]
        live = [("B", "Old b.", BLUE), ("Alpha", "", RED), ("Green", "", GREEN)]
        self.assertEqual(
            gallery_drift(expected, live),
            [
                "title of docs/screenshots/a.png: repo 'A', store 'Alpha'",
                "description of docs/screenshots/b.png: repo 'The b.', store 'Old b.'",
                "missing docs/screenshots/c.png",
                "extra image 3 on the store, titled 'Green'",
                "order: the store shows b.png, a.png",
            ],
        )


class FakeStores:
    def __init__(self, project):
        self.project, self.patches = project, []

    def modrinth(self, _):
        return self.project

    def modrinth_patch(self, _, fields):
        self.patches.append(fields)
        self.project = {**self.project, **fields}

    def image(self, _):
        return RED


class ModrinthTest(unittest.TestCase):
    def copy(self):
        return Copy("cjber/x", "Mod", "Does one thing.", "", "Body.\n", "media/icon.png", [], "", "AbC")

    def project(self, status):
        return {
            "status": status,
            "title": "Old",
            "description": "Does one thing.",
            "body": "Body.",
            "icon_url": "u",
            "source_url": "https://github.com/cjber/x",
            "issues_url": "https://github.com/cjber/x/issues",
            "gallery": [],
        }

    def setUp(self):
        from PIL import Image as Pil

        self.root = repo({})
        (self.root / "media").mkdir()
        Pil.new("RGB", (8, 8), (200, 0, 0)).save(self.root / "media/icon.png")

    def test_an_approved_project_is_synced_and_then_matches(self):
        with patch("store_drift.MODRINTH_WRITES_PAUSED", False):
            stores = FakeStores(self.project("approved"))
            found, synced = check_modrinth(self.copy(), self.root, stores, sync=True)
        self.assertEqual((found, synced, stores.patches), ([], ["title"], [{"title": "Mod"}]))

    def test_an_approved_project_is_reported_and_not_patched_while_writes_are_paused(self):
        stores = FakeStores(self.project("approved"))
        found, synced = check_modrinth(self.copy(), self.root, stores, sync=True)
        self.assertEqual((synced, stores.patches), ([], []))
        self.assertEqual([(d.store, d.field) for d in found], [("Modrinth", "title")])

    def test_a_project_in_review_is_reported_not_written(self):
        stores = FakeStores(self.project("processing"))
        found, synced = check_modrinth(self.copy(), self.root, stores, sync=True)
        self.assertEqual((synced, stores.patches), ([], []))
        self.assertEqual([(d.store, d.field) for d in found], [("Modrinth", "title")])


class FakeGitHub:
    def __init__(self, issues, label_exists=True):
        self.issues, self.label_exists, self.calls = issues, label_exists, []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            return self.issues
        if path == "/labels" and self.label_exists:
            raise HTTPError(path, 422, "exists", {}, None)
        return {"number": 9}


class IssueTest(unittest.TestCase):
    def test_drift_opens_one_labelled_issue(self):
        github = FakeGitHub([{"number": 3, "pull_request": {}, "body": ""}])
        self.assertEqual(update_issue(github, "body"), "opened #9")
        self.assertEqual(
            github.calls[-1],
            (
                "POST",
                "/issues",
                {"title": "Store pages differ from the repository", "body": "body", "labels": ["store-drift"]},
            ),
        )

    def test_changed_drift_rewrites_the_open_issue(self):
        github = FakeGitHub([{"number": 4, "body": "old"}])
        self.assertEqual(update_issue(github, "new"), "updated #4")
        self.assertEqual(github.calls[-1], ("PATCH", "/issues/4", {"body": "new"}))

    def test_unchanged_drift_writes_nothing(self):
        github = FakeGitHub([{"number": 4, "body": "same"}])
        self.assertEqual(update_issue(github, "same"), "#4 is current")
        self.assertEqual([c[0] for c in github.calls], ["GET"])

    def test_matching_pages_close_the_issue(self):
        github = FakeGitHub([{"number": 4, "body": "old"}])
        self.assertEqual(update_issue(github, None), "closed #4")
        self.assertEqual(github.calls[-1], ("PATCH", "/issues/4", {"state": "closed", "state_reason": "completed"}))

    def test_report_escapes_table_pipes(self):
        copy = Copy("cjber/x", "M", "S", "", "", "i", [], "7", "")
        from store_drift import Drift

        self.assertIn("| CurseForge | name | repo 'a\\|b' |", report(copy, [Drift("CurseForge", "name", "repo 'a|b'")]))


if __name__ == "__main__":
    unittest.main()
