import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from forever_tools import wowlua

FAKE = """#!/usr/bin/env python3
import json
import os
import pathlib
import sys

if sys.argv[1:] == ["--version"]:
    print(os.environ.get("FAKE_WOWLUA_VERSION", "1.0.0"))
    raise SystemExit(0)
record = os.environ.get("FAKE_WOWLUA_RECORD")
if record:
    data = {
        "args": sys.argv[1:],
        "core": pathlib.Path("Core.lua").read_text(encoding="utf-8"),
        "files": sorted(str(p) for p in pathlib.Path(".").rglob("*") if p.is_file()),
        "config": json.load(open(".wowluarc.json", encoding="utf-8")),
    }
    pathlib.Path(record).write_text(json.dumps(data), encoding="utf-8")
sys.stdout.write(os.environ.get("FAKE_WOWLUA_STDOUT", ""))
sys.stderr.write(os.environ.get("FAKE_WOWLUA_STDERR", ""))
raise SystemExit(int(os.environ.get("FAKE_WOWLUA_EXIT", "1")))
"""


class WowluaTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.root = base / "Addon"
        (self.root / "tools").mkdir(parents=True)
        (self.root / "tools" / "toolchain.json").write_text(
            json.dumps({"tools": {"wowlua_ls": {"version": "1.0.0"}}}), encoding="utf-8"
        )
        (self.root / "Addon.toc").write_text("## Interface: 16001\nCore.lua\n", encoding="utf-8")
        (self.root / "Core.lua").write_text("local x = 1\n", encoding="utf-8")
        self.bin = base / "bin"
        self.bin.mkdir()
        self.empty = base / "empty"
        self.empty.mkdir()
        self.fake = self.bin / "wowlua_ls"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IEXEC)
        self.path = f"{self.bin}:{os.environ.get('PATH', '')}"
        patcher = mock.patch.dict(os.environ, {"PATH": self.path})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_lint(self, stdout="", stderr="", code=1, version="1.0.0", path=None, record=None):
        variables = {
            "FAKE_WOWLUA_VERSION": version,
            "FAKE_WOWLUA_STDOUT": stdout,
            "FAKE_WOWLUA_STDERR": stderr,
            "FAKE_WOWLUA_EXIT": str(code),
        }
        if path is not None:
            variables["PATH"] = path
        if record is not None:
            variables["FAKE_WOWLUA_RECORD"] = str(record)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.dict(os.environ, variables):
            status = wowlua.run(self.root)
        return status, out.getvalue(), err.getvalue()

    def test_keeps_secret_and_wrong_flavor_findings_and_drops_general_types(self):
        status, out, _ = self.run_lint(
            stdout=(
                "Core.lua:1:5: warning[secret-comparison] value from `UnitGUID` may be secret\n"
                "Core.lua:1:20: warning[wrong-flavor-api] API 'GetInventorySlotInfo' is not in Forever\n"
                "Core.lua:1:30: warning[undefined-global] undefined global 'Foo'\n"
            ),
            stderr="Checked 1 files (1 lines) in 0.0s\n",
        )
        self.assertEqual(status, 1)
        self.assertEqual(
            out,
            "Core.lua:1: secret-comparison: value from `UnitGUID` may be secret\n"
            "Core.lua:1: wrong-flavor-api: API 'GetInventorySlotInfo' is not in Forever\n",
        )

    def test_dropped_diagnostics_pass_with_a_summary(self):
        status, out, _ = self.run_lint(
            stdout="Core.lua:1:1: warning[need-check-nil] field access on a possibly-nil value\n",
            stderr="Checked 1 files (1 lines) in 0.0s\n",
        )
        self.assertEqual(status, 0)
        self.assertEqual(out, "wowlua-ls: 1 files checked\n")

    def test_copies_runtime_lua_declarations_and_root_tocs_with_the_forever_config(self):
        (self.root / "Core").mkdir()
        (self.root / "Core" / "Sub.lua").write_text("local y = 2\n", encoding="utf-8")
        (self.root / "Addon.toc").write_text("## Interface: 16001\nCore.lua\nCore/Sub.lua\n", encoding="utf-8")
        (self.root / "tests").mkdir()
        (self.root / "tests" / "Spec.lua").write_text("local test = true\n", encoding="utf-8")
        # Without its declaration a generic guard like ns.Readable reads as passing the secret through.
        (self.root / "types").mkdir()
        (self.root / "types" / "Namespace.lua").write_text("---@meta\n", encoding="utf-8")
        log = self.root.parent / "record.json"
        status, out, err = self.run_lint(stderr="Checked 3 files (3 lines) in 0.0s\n", code=0, record=log)
        self.assertEqual(status, 0, err)
        self.assertEqual(out, "wowlua-ls: 3 files checked\n")
        seen = json.loads(log.read_text(encoding="utf-8"))
        self.assertEqual(seen["args"], ["check", "."])
        self.assertEqual(seen["config"], {"flavors": ["forever"]})
        self.assertEqual(
            seen["files"], [".wowluarc.json", "Addon.toc", "Core.lua", "Core/Sub.lua", "types/Namespace.lua"]
        )

    def test_a_waiver_on_the_line_or_line_above_excuses_a_finding(self):
        (self.root / "Core.lua").write_text(
            "-- wowlua-ok: reviewed against the client\nlocal guid = UnitGUID(unit)\n", encoding="utf-8"
        )
        status, out, err = self.run_lint(
            stdout="Core.lua:2:5: warning[secret-comparison] value from `UnitGUID` may be secret\n",
            stderr="Checked 1 files (2 lines) in 0.0s\n",
        )
        self.assertEqual(status, 0, out + err)
        self.assertEqual(out, "wowlua-ls: 1 files checked\n")

        (self.root / "Core.lua").write_text(
            "local guid = UnitGUID(unit) -- wowlua-ok: reviewed against the client\n", encoding="utf-8"
        )
        status, out, err = self.run_lint(
            stdout="Core.lua:1:5: warning[secret-comparison] value from `UnitGUID` may be secret\n",
            stderr="Checked 1 files (1 lines) in 0.0s\n",
        )
        self.assertEqual(status, 0, out + err)

    def test_a_waiver_does_not_excuse_uses_folded_into_one_finding(self):
        (self.root / "Core.lua").write_text("if a == b then end -- wowlua-ok: reviewed\n", encoding="utf-8")
        status, out, _ = self.run_lint(
            stdout="Core.lua:1:4: warning[secret-comparison] may be secret (and 1 more use below)\n",
            stderr="Checked 1 files (1 lines) in 0.0s\n",
        )
        self.assertEqual(status, 1)
        self.assertIn("a wowlua-ok covers one use, so guard the value", out)
        self.assertNotIn("wowlua-waiver-unused", out)

    def test_a_file_the_checker_cannot_parse_fails(self):
        status, out, _ = self.run_lint(
            stdout="Core.lua:1:9: error[syntax] unexpected token\n", stderr="Checked 1 files (1 lines) in 0.0s\n"
        )
        self.assertEqual(status, 1)
        self.assertIn("Core.lua:1: syntax:", out)

    def test_a_diagnostic_comment_does_not_reach_the_checker(self):
        (self.root / "Core.lua").write_text(
            "---@diagnostic disable-next-line: secret-comparison\nlocal x = 1\n--- @diagnostic disable\n",
            encoding="utf-8",
        )
        log = self.root.parent / "record.json"
        self.run_lint(stderr="Checked 1 files (3 lines) in 0.0s\n", code=0, record=log)
        core = json.loads(log.read_text(encoding="utf-8"))["core"]
        self.assertEqual(core.count("\n"), 3)
        self.assertNotIn("@diagnostic", core)

    def test_a_marker_inside_a_string_is_not_a_waiver(self):
        (self.root / "Core.lua").write_text('local text = "-- wowlua-ok: in a string"\n', encoding="utf-8")
        status, out, _ = self.run_lint(
            stdout="Core.lua:1:1: warning[wrong-flavor-api] API 'GetInventorySlotInfo' is not in Forever\n",
            stderr="Checked 1 files (1 lines) in 0.0s\n",
        )
        self.assertEqual(status, 1)
        self.assertEqual(out, "Core.lua:1: wrong-flavor-api: API 'GetInventorySlotInfo' is not in Forever\n")

    def test_a_stale_waiver_and_a_waiver_without_a_reason_fail(self):
        (self.root / "Core.lua").write_text(
            "local x = 1 -- wowlua-ok: excuses nothing\nlocal y = 2 -- wowlua-ok:\n", encoding="utf-8"
        )
        status, out, _ = self.run_lint(stderr="Checked 1 files (2 lines) in 0.0s\n", code=0)
        self.assertEqual(status, 1)
        self.assertIn("Core.lua:1: wowlua-waiver-unused: this wowlua-ok excuses no finding\n", out)
        self.assertIn("Core.lua:2: wowlua-waiver-unused: this wowlua-ok names no reason\n", out)

    def test_a_run_without_a_checked_line_is_refused_and_prints_stderr(self):
        status, _, err = self.run_lint(stderr="thread 'main' panicked: boom\n")
        self.assertEqual(status, 1)
        self.assertIn("Checked N files", err)
        self.assertIn("thread 'main' panicked: boom", err)

    def test_a_checked_count_below_the_copied_files_is_refused(self):
        (self.root / "Core").mkdir()
        (self.root / "Core" / "Sub.lua").write_text("local y = 2\n", encoding="utf-8")
        (self.root / "Addon.toc").write_text("## Interface: 16001\nCore.lua\nCore/Sub.lua\n", encoding="utf-8")
        status, _, err = self.run_lint(stderr="Checked 1 files (2 lines) in 0.0s\n", code=0)
        self.assertEqual(status, 1)
        self.assertIn("checked 1 files", err)
        self.assertIn("the 2 copied", err)

    def test_a_wrong_version_names_the_pin_the_release_url_and_the_path_name(self):
        status, _, err = self.run_lint(stderr="Checked 1 files\n", version="0.9.0")
        self.assertEqual(status, 1)
        self.assertIn("1.0.0", err)
        self.assertIn("https://github.com/TradeSkillMaster/wowlua-ls/releases/tag/v1.0.0", err)
        self.assertIn("wowlua_ls-x86_64-unknown-linux-gnu", err)
        self.assertIn("on PATH as wowlua_ls", err)

    def test_a_missing_binary_names_the_pin_the_release_url_and_the_path_name(self):
        status, _, err = self.run_lint(path=str(self.empty))
        self.assertEqual(status, 1)
        self.assertIn("1.0.0", err)
        self.assertIn("https://github.com/TradeSkillMaster/wowlua-ls/releases/tag/v1.0.0", err)
        self.assertIn("wowlua_ls-x86_64-unknown-linux-gnu", err)
        self.assertIn("on PATH as wowlua_ls", err)

    def test_no_runtime_files_is_refused(self):
        (self.root / "Core.lua").unlink()
        (self.root / "Addon.toc").write_text("## Interface: 16001\n", encoding="utf-8")
        status, _, err = self.run_lint(stderr="Checked 0 files\n", code=0)
        self.assertEqual(status, 1)
        self.assertIn("no runtime Lua files", err)


if __name__ == "__main__":
    unittest.main()
