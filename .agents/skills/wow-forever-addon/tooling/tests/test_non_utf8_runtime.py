"""A runtime Lua file that is not UTF-8 is still read and checked (#1143)."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from forever_tools import art, assets, identity, lua, multivalue, package, readable, widget_handlers

# A generated data file may keep a zlib blob as raw bytes inside a string literal.
RAW = b'local pad = "\xda"\n'
FORBIDDEN = b't:SetTexture("Interface/Buttons/UI-Panel-Button-Up")\n'


def write(directory, name, data):
    path = Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class NonUtf8RuntimeTest(unittest.TestCase):
    def test_the_shared_reader_preserves_an_undecodable_byte(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write(directory, "Tiles.lua", RAW)
            self.assertEqual(lua.read_source(path), 'local pad = "\udcda"\n')

    def test_the_assets_check_scans_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write(directory, "Tiles.lua", FORBIDDEN + RAW)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(assets.run([path]), 1)
            self.assertIn("ui-panel-button-up", output.getvalue())

    def test_the_identity_check_scans_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            icon = "Interface\\Icons\\INV_Misc_Map_01"
            (root / "Addon.toc").write_text(
                f"## Dependencies: ForeverCore\n## X-Forever-Icon: {icon}\nCore.lua\n", encoding="utf-8"
            )
            write(root, "Core.lua", b'local ICON = "interface\\\\icons\\\\inv_misc_map_01"\n' + RAW)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(identity.run(root), 1)
            self.assertIn("read it from the TOC", output.getvalue())
            self.assertNotIn("codec", output.getvalue())

    def test_the_art_check_scans_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = write(root, "Core.lua", RAW)
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.assertEqual(art.run(root, [path], frozenset()), 0)
            self.assertNotIn("codec", output.getvalue())

    def test_the_secret_lint_scans_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write(directory, "Core.lua", RAW)
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.assertEqual(readable.run([path]), 0)

    def test_the_multi_value_lint_scans_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write(directory, "Core.lua", RAW)
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.assertEqual(multivalue.run([path]), 0)

    def test_the_widget_handler_lint_scans_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write(root, "Addon/Addon.toc", b"Core.lua\n")
            write(root, "Addon/Core.lua", b'frame:SetScript("OnShow", frame.SetAlpha)\n' + RAW)
            self.assertEqual(len(widget_handlers.check_root(root, ("Addon",))), 1)

    def test_the_package_check_scans_it(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "Release" / "Addon"
            write(folder, "Addon.toc", b"Core.lua\n")
            write(folder, "Core.lua", RAW)
            self.assertEqual(package.check_loaded(folder.parent, folder, folder / "Addon.toc", ("Addon",)), [])


if __name__ == "__main__":
    unittest.main()
