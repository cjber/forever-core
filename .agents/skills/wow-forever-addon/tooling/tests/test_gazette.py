import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from forever_tools import gazette

CHANGELOG = """# Changelog

Intro for players.

## [Unreleased]

- Not out yet.

## [1.3.0] - 2026-12-01

<!-- forever-core-sync -->

- Ships with the same shared code as your other Forever addons.

### Added

- **A new map.**

### For addon authors

- A new API.

## [1.2.0] - 2026-11-01

### For addon authors

- Only an API change.

## [1.1.0] - 2026-10-01

This release also carries 1.0.1.

### Changed

- **Faster.**

### Fixed

- **A crash.**

## [1.0.0] - 2026-09-01

- First release.
"""


def git(root, *args):
    identity = ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "tag.gpgSign=false", "-c", "commit.gpgSign=false"]
    subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True)


class PlayerNotesTest(unittest.TestCase):
    def test_notes_keep_only_what_players_read_in_categories_gazette_accepts(self):
        notes = gazette.player_notes(CHANGELOG)
        self.assertTrue(notes.startswith("# Changelog\n\nIntro for players.\n\n## [1.3.0] - 2026-12-01\n"))
        self.assertNotIn("Unreleased", notes)
        self.assertNotIn("For addon authors", notes)
        # A release with only author notes has nothing for players.
        self.assertNotIn("1.2.0", notes)
        # Notes above the categories join Changed, with any comment kept and skipped by Gazette.
        self.assertIn(
            "## [1.3.0] - 2026-12-01\n\n### Changed\n\n<!-- forever-core-sync -->\n\n"
            "- Ships with the same shared code as your other Forever addons.\n\n### Added\n\n- **A new map.**\n",
            notes,
        )
        self.assertIn("### Changed\n\nThis release also carries 1.0.1.\n- **Faster.**\n\n### Fixed", notes)
        # A plain list with no categories stays as it is.
        self.assertTrue(notes.endswith("## [1.0.0] - 2026-09-01\n\n- First release.\n"))

    def test_a_release_with_only_a_comment_is_dropped(self):
        notes = gazette.player_notes("## [1.0.0] - 2026-09-01\n\n<!-- marker -->\n")
        self.assertEqual(notes, "\n")


class PrepareTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "addon"
        self.root.mkdir()
        self.out = Path(directory.name) / "notes.md"
        (self.root / ".pkgmeta").write_text("package-as: Addon\n", encoding="utf-8")
        (self.root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
        self.toc = self.root / "Addon.toc"
        self.toc.write_bytes(
            b"## Interface: 11508\r\n## Version: 1.3.0-2-gabc1234\r\n## X-AddonGazette: 1\r\n\r\nMain.lua\r\n"
        )
        self.flavor = self.root / "Addon_Vanilla.toc"
        self.flavor.write_text("## Interface: 11508\n## Version: 1.3.0-2-gabc1234\nMain.lua", encoding="utf-8")
        (self.root / "Other.toc").write_text("## Version: x\n", encoding="utf-8")
        git(self.root, "init", "-q")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "c")

    def test_an_untagged_build_rehearses_the_newest_release(self):
        self.assertEqual(gazette.prepare(self.root, self.out), "1.3.0")
        self.assertEqual(self.out.read_text(encoding="utf-8"), gazette.player_notes(CHANGELOG))
        self.assertEqual(
            self.toc.read_bytes(),
            b"## Interface: 11508\r\n## Version: 1.3.0\r\n## X-AddonGazette: 1\r\n\r\nMain.lua\r\n"
            b"GazetteProvider.lua\r\n",
        )
        self.assertEqual(
            self.flavor.read_text(encoding="utf-8"),
            "## Interface: 11508\n## Version: 1.3.0\nMain.lua\nGazetteProvider.lua\n",
        )
        self.assertEqual((self.root / "Other.toc").read_text(encoding="utf-8"), "## Version: x\n")
        # A second run lists the provider once.
        gazette.prepare(self.root, self.out)
        self.assertEqual(self.toc.read_bytes().count(b"GazetteProvider.lua"), 1)

    def test_a_release_tag_keeps_its_version(self):
        git(self.root, "tag", "v1.1.0")
        self.assertEqual(gazette.prepare(self.root, self.out), "1.1.0")
        self.assertIn(b"## Version: 1.3.0-2-gabc1234", self.toc.read_bytes())
        self.assertIn(b"GazetteProvider.lua", self.toc.read_bytes())

    def test_a_beta_or_a_release_without_player_notes_skips_gazette(self):
        for tag in ("v1.3.1-beta.1", "v1.2.0"):
            with self.subTest(tag=tag):
                git(self.root, "tag", tag)
                self.assertIsNone(gazette.prepare(self.root, self.out))
                self.assertNotIn(b"GazetteProvider.lua", self.toc.read_bytes())
                git(self.root, "tag", "-d", tag)

    def test_a_toc_that_does_not_opt_in_fails(self):
        self.toc.write_text("## Interface: 11508\nMain.lua\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "X-AddonGazette: 1"):
            gazette.prepare(self.root, self.out)

    def test_main_writes_the_run_output(self):
        output = self.out.with_name("output")
        cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, cwd)
        for tag, run in ((None, "true"), ("v1.2.0", "false")):
            if tag:
                git(self.root, "tag", tag)
            output.write_text("", encoding="utf-8")
            os.environ["GITHUB_OUTPUT"] = str(output)
            self.addCleanup(os.environ.pop, "GITHUB_OUTPUT", None)
            self.assertEqual(gazette.main(["prepare", str(self.out)]), 0)
            self.assertEqual(output.read_text(encoding="utf-8"), f"run={run}\n")


if __name__ == "__main__":
    unittest.main()
