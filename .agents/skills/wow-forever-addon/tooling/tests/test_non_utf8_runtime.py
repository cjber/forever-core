"""A runtime Lua file that is not UTF-8 is still read and checked (#1143)."""

import contextlib
import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from forever_tools import art, assets, embed, font_glyphs, identity, lua, multivalue, package, readable, widget_handlers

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

    def test_embedding_preserves_the_lua_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            core = Path(__file__).resolve().parents[5]
            write(
                root,
                "Addon.toc",
                b"## OptionalDeps: ForeverCore\n## X-Forever-Core-Embed: 1\n## SavedVariables: AddonDB\nCore.lua\n",
            )
            body = b"-- caf\xc3\xa9\r\n" + RAW.replace(b"\n", b"\r\n")
            path = write(root, "Core.lua", embed.BOM + body)
            self.assertEqual(embed.transform(root, core, "1.14.5")["wrapped"], 1)
            self.assertEqual(path.read_bytes(), embed.BOM + embed.HEADER + body + embed.FOOTER)

    def test_the_font_glyph_check_scans_locale_and_producer_lua(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            locale = write(root, "Locales/enUS.lua", b"")
            source = RAW + b'widget:SetText("Hello!")\n'
            write(root, "Core.lua", source)
            data = {
                "objects": {"TestFont": {"roman": "test.ttf"}},
                "fonts": {"test.ttf": {"ranges": [[32, 32], [65, 122]]}},
            }
            manifest = {
                "producers": [
                    {
                        "source": "Core.lua",
                        "sha256": hashlib.sha256(source).hexdigest(),
                        "bindings": [{"phrase": "Hello!", "font": "TestFont", "widget": "widget"}],
                    }
                ]
            }
            self.assertEqual(
                font_glyphs.check_bindings(root, data, manifest),
                [f"{root / 'Core.lua'}:2: 'Hello!': U+0021 absent in test.ttf (TestFont, enUS; widget)"],
            )
            locale.write_bytes(RAW)
            self.assertEqual(font_glyphs.read_entries(locale), ("enUS", {}))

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
