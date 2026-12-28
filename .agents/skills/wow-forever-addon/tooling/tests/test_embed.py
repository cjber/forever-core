import contextlib
import hashlib
import io
import json
import posixpath
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from forever_tools import embed, toc

CORE = Path(__file__).resolve().parents[5]


class EmbedTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "DemoForever"
        (self.root / "UI").mkdir(parents=True)
        (self.root / "tools").mkdir()
        (self.root / "tools" / "forever-core.txt").write_text("v1.14.5\n")
        self.toc()
        (self.root / "Main.lua").write_text("local addon, ns = ...\nns.main = addon\n")
        (self.root / "UI" / "UI.xml").write_text(
            '<Ui xmlns="http://www.blizzard.com/wow/ui/">\n  <Script file="Window.lua"/>\n</Ui>\n'
        )
        (self.root / "UI" / "Window.lua").write_bytes(b"\xef\xbb\xbflocal _, ns = ...\nns.window = true\n")

    def toc(
        self, fields="## OptionalDeps: ForeverCore\n## X-Forever-Core-Embed: 1\n## SavedVariables: DemoForeverDB\n"
    ):
        (self.root / "DemoForever.toc").write_text(f"## Interface: 16001\n{fields}\nMain.lua\nUI\\UI.xml\n")

    def run_embed(self):
        return embed.transform(self.root, CORE, "1.14.5")

    def test_the_toc_loads_core_then_the_host_then_the_addon(self):
        result = self.run_embed()
        self.assertEqual(result["wrapped"], 2)
        loads = [line for line in (self.root / "DemoForever.toc").read_text().splitlines() if line and line[0] != "#"]
        self.assertEqual(loads[0], "Libs\\ForeverCore\\Core\\Loader.lua")
        host = loads.index(embed.HOST_BEGIN)
        self.assertTrue(all(line.startswith("Libs\\ForeverCore\\") for line in loads[:host]))
        self.assertEqual(loads[host + 1 :], ["Main.lua", "UI\\UI.xml", embed.HOST_RUN, embed.READY])
        manifest = json.loads((self.root / "Libs/ForeverCore/bundle.json").read_text())
        self.assertEqual(manifest["wrapped"], ["Main.lua", "UI/Window.lua"])

    def test_wrapping_keeps_line_one_and_the_byte_order_mark(self):
        self.run_embed()
        main = (self.root / "Main.lua").read_bytes()
        self.assertTrue(main.startswith(embed.HEADER + b"local addon, ns = ...\n"))
        window = (self.root / "UI" / "Window.lua").read_bytes()
        self.assertTrue(window.startswith(embed.BOM + embed.HEADER + b"local _, ns = ...\n"))

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def test_a_wrapped_file_without_the_host_runs_at_once(self):
        self.run_embed()
        script = (
            f"local chunk = assert(loadfile({str(self.root / 'Main.lua')!r})) "
            'local ns = {} chunk("DemoForever", ns) '
            'assert(ns.main == "DemoForever", "ran at once") '
            'local hosted = { ForeverCoreHostChunks = {} } chunk("DemoForever", hosted) '
            'assert(hosted.main == nil and #hosted.ForeverCoreHostChunks == 1, "deferred under the host")'
        )
        subprocess.run(["luajit", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def test_the_addon_files_run_even_when_core_did_not_start(self):
        self.run_embed()
        run = self.root / embed.HOST_RUN
        script = (
            "local ready = {} "
            "local frames = {} "
            "ForeverCoreLoader = { OnReady = function(callback) ready[#ready + 1] = callback end } "
            "CreateFrame = function() "
            "  local frame = { scripts = {}, shown = false } "
            "  function frame:SetScript(name, f) self.scripts[name] = f end "
            "  function frame:RegisterEvent() end "
            "  function frame:UnregisterEvent() end "
            "  function frame:Hide() self.shown = false end "
            "  function frame:Show() self.shown = true end "
            "  frames[#frames + 1] = frame "
            "  return frame "
            "end "
            "local function tick() "
            "  for _, frame in ipairs(frames) do "
            "    if frame.shown and frame.scripts.OnUpdate then frame.scripts.OnUpdate(frame, 0) end "
            "  end "
            "end "
            "local ran = 0 "
            "local host = { ForeverCoreHostChunks = { function() ran = ran + 1 end } } "
            f"assert(loadfile({str(run)!r}))('DemoForever', host) "
            "ready[1](nil, nil) "
            "assert(ran == 0, 'the loader callback shows the runner instead of running the files on its path') "
            "tick() "
            "assert(ran == 1, 'the files run, so the addon require gate can answer with the fix') "
            "tick() "
            "assert(ran == 1, 'the files run once') "
        )
        subprocess.run(["luajit", "-e", script], check=True)

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def test_the_addon_files_get_the_loading_events_they_missed(self):
        self.run_embed()
        run = self.root / embed.HOST_RUN
        harness = Path(__file__).with_name("run_replay_harness.lua")
        subprocess.run(["luajit", str(harness), str(run)], check=True)

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def test_a_wrapped_file_the_client_did_not_load_stops_the_addon_at_its_require_gate(self):
        self.run_embed()
        run = self.root / embed.HOST_RUN
        require = CORE / "tools" / "consumer" / "ForeverRequire.lua"
        script = (
            "ForeverCoreLoader = { OnReady = function(callback) callback() end } "
            "CreateFrame = function() "
            "  return { SetScript = function() end, RegisterEvent = function() end, "
            "  UnregisterEvent = function() end, Hide = function() end } "
            "end "
            "local function load(chunks) "
            "  local ns = { ForeverCoreHostChunks = chunks } "
            f"  assert(loadfile({str(require)!r}))('DemoForever', ns) "
            f"  assert(loadfile({str(run)!r}))('DemoForever', ns) "
            "  return ns "
            "end "
            "local function gate(_, ns) ns.started = ns.ForeverRequire(true) end "
            "local whole = load({ gate, function() end }) "
            "assert(whole.started == true and not whole.broken, 'both wrapped files loaded: the addon starts') "
            "local short = load({ gate }) "
            "assert(short.broken == true and short.started ~= true, 'one missing: the require gate stops the addon') "
        )
        subprocess.run(["luajit", "-e", script], check=True)

    def test_a_file_waiting_for_its_own_addon_through_the_client_is_refused(self):
        waits = (
            "EventUtil.ContinueOnAddOnLoaded(addon, function() end)",
            'EventUtil.ContinueOnAddOnLoaded("DemoForever", function() end)',
        )
        for wait in waits:
            (self.root / "Main.lua").write_text(f"\tlocal addon, ns = ...\nns.main = addon\n{wait}\n")
            with self.assertRaisesRegex(embed.EmbedError, r"Main\.lua:3: .*ns\.OnFilesLoaded"):
                self.run_embed()
            self.assertFalse((self.root / "Main.lua").read_bytes().startswith(embed.HEADER), "nothing was rewritten")
        (self.root / "Main.lua").write_text(
            'local addon, ns = ...\nEventUtil.ContinueOnAddOnLoaded("OtherAddon", function() end)\n'
            "-- not EventUtil.ContinueOnAddOnLoaded(addon, callback): it calls back before the later files\n"
            'ns.note = "ContinueOnAddOnLoaded(addon, callback)"\n'
            "ns.OnFilesLoaded(function() end)\n"
        )
        self.assertEqual(self.run_embed()["wrapped"], 2, "another addon's load, a mention and the shared wait embed")

    def test_a_file_waiting_for_events_through_the_client_is_refused(self):
        # cjber/forever-core#980: deferred to login, the wait never sees PLAYER_LOGIN and the callback is lost.
        (self.root / "Main.lua").write_text(
            'local addon, ns = ...\nns.main = addon\nEventUtil.ContinueAfterAllEvents(function() end, "PLAYER_LOGIN")\n'
        )
        with self.assertRaisesRegex(embed.EmbedError, r"Main\.lua:3: .*ns\.AfterEvents"):
            self.run_embed()
        self.assertFalse((self.root / "Main.lua").read_bytes().startswith(embed.HEADER), "nothing was rewritten")
        (self.root / "Main.lua").write_text(
            "local addon, ns = ...\n"
            "-- not EventUtil.ContinueAfterAllEvents(callback, event): it never sees a past event\n"
            'ns.note = "ContinueAfterAllEvents(callback)"\n'
            'ns.AfterEvents(function() end, "PLAYER_LOGIN")\n'
        )
        self.assertEqual(self.run_embed()["wrapped"], 2, "a mention and the shared wait embed")

    def test_a_file_naming_the_canonical_line_template_is_refused(self):
        # cjber/forever-core#964: SkillUp drew tracker lines from the canonical name, which no embedded copy declares.
        mention = "-- ForeverTrackerInteractiveLineTemplate, in a comment\n"
        (self.root / "UI" / "Window.lua").write_text(
            f'local _, ns = ...\n{mention}local T = "ForeverTrackerInteractiveLineTemplate"\n'
        )
        with self.assertRaisesRegex(embed.EmbedError, r"UI/Window\.lua:3: .*ForeverCore\.TrackerLine\.template"):
            self.run_embed()
        self.assertFalse((self.root / "Main.lua").read_bytes().startswith(embed.HEADER), "nothing was rewritten")
        (self.root / "UI" / "Window.lua").write_text(
            f"local _, ns = ...\n{mention}ns.T = ForeverCore.TrackerLine.template\n"
        )
        self.assertEqual(self.run_embed()["wrapped"], 2, "a mention in a comment and the running copy's name embed")

    @unittest.skipUnless(shutil.which("git"), "git not on PATH")
    def test_in_a_git_checkout_the_new_files_are_tracked_for_the_packager(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        self.run_embed()
        others = subprocess.run(
            ["git", "-C", str(self.root), "ls-files", "--others", "--directory"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(others, "")
        tracked = subprocess.run(
            ["git", "-C", str(self.root), "ls-files"], capture_output=True, text=True, check=True
        ).stdout.split()
        self.assertIn("Libs/ForeverCore/Core/Loader.lua", tracked)
        self.assertIn(embed.HOST_RUN, tracked)

    def test_a_required_core_is_refused(self):
        self.toc("## Dependencies: ForeverCore\n## X-Forever-Core-Embed: 1\n## SavedVariables: DemoForeverDB\n")
        with self.assertRaisesRegex(embed.EmbedError, "OptionalDeps"):
            self.run_embed()

    def test_an_addon_without_saved_variables_is_refused(self):
        self.toc("## OptionalDeps: ForeverCore\n## X-Forever-Core-Embed: 1\n")
        with self.assertRaisesRegex(embed.EmbedError, "SavedVariables"):
            self.run_embed()

    def test_an_addon_with_only_per_character_saved_variables_is_refused(self):
        self.toc(
            "## OptionalDeps: ForeverCore\n## X-Forever-Core-Embed: 1\n## SavedVariablesPerCharacter: DemoCharDB\n"
        )
        with self.assertRaisesRegex(embed.EmbedError, "per character"):
            self.run_embed()
        self.assertFalse((self.root / "Libs").exists())

    def test_an_addon_with_several_account_saved_variables_is_refused(self):
        self.toc("## OptionalDeps: ForeverCore\n## X-Forever-Core-Embed: 1\n## SavedVariables: DemoDB, DemoOtherDB\n")
        with self.assertRaisesRegex(embed.EmbedError, "exactly one"):
            self.run_embed()
        self.assertFalse((self.root / "Libs").exists())

    def test_one_account_global_beside_a_per_character_one_embeds(self):
        self.toc(
            "## OptionalDeps: ForeverCore\n## X-Forever-Core-Embed: 1\n## SavedVariables: DemoForeverDB\n"
            "## SavedVariablesPerCharacter: DemoCharDB\n"
        )
        self.assertEqual(self.run_embed()["wrapped"], 2)

    def test_the_last_opt_in_line_decides(self):
        for fields in (
            "## X-Forever-Core-Embed: 0\n## X-Forever-Core-Embed: 1\n",
            "##X-Forever-Core-Embed: 1\n",
            "  ## X-Forever-Core-Embed: 1\n",
        ):
            with self.subTest(fields=fields):
                self.toc("## OptionalDeps: ForeverCore\n## SavedVariables: DemoForeverDB\n" + fields)
                self.assertIs(embed.enabled(self.root), True)

    def test_an_opt_in_value_other_than_1_is_refused(self):
        for fields in (
            "## X-Forever-Core-Embed: 1\n## X-Forever-Core-Embed: 0\n",
            "## X-Forever-Core-Embed: 1, 1\n",
            "## X-Forever-Core-Embed: true\n",
            "## X-Forever-Core-Embed: 1 # note\n",
        ):
            with self.subTest(fields=fields):
                self.toc("## OptionalDeps: ForeverCore\n## SavedVariables: DemoForeverDB\n" + fields)
                with self.assertRaisesRegex(embed.EmbedError, "exactly 1"):
                    embed.enabled(self.root)

    def test_the_toc_is_the_one_package_as_names(self):
        (self.root / ".pkgmeta").write_text("package-as: DemoForever\n")
        (self.root / "Demo.toc").write_text("## Interface: 16001\n")
        self.assertTrue(embed.enabled(self.root))
        with self.assertRaisesRegex(embed.EmbedError, "also has Demo.toc"):
            self.run_embed()

    def test_a_second_package_as_is_refused(self):
        (self.root / ".pkgmeta").write_text("package-as: Wrong\npackage-as: DemoForever\n")
        with self.assertRaisesRegex(embed.EmbedError, "set 2 times"):
            embed.enabled(self.root)

    def test_a_flavor_toc_beside_the_root_toc_is_refused(self):
        (self.root / "DemoForever_Mainline.toc").write_text("## Interface: 110000\n")
        with self.assertRaisesRegex(embed.EmbedError, "DemoForever_Mainline.toc"):
            self.run_embed()

    def test_a_second_run_is_refused(self):
        self.run_embed()
        with self.assertRaisesRegex(embed.EmbedError, "already"):
            self.run_embed()

    def test_without_the_field_the_cli_changes_nothing(self):
        self.toc("## OptionalDeps: ForeverCore\n## SavedVariables: DemoForeverDB\n")
        before = (self.root / "DemoForever.toc").read_text()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(embed.main(["--core", str(CORE), str(self.root)]), 0)
        self.assertEqual((self.root / "DemoForever.toc").read_text(), before)
        self.assertFalse((self.root / "Libs").exists())

    def write_consumer_toc(self, lines):
        fields = "## Interface: 16001, 120107\n## OptionalDeps: ForeverCore\n## X-Forever-Core-Embed: 1\n"
        fields += "## SavedVariables: DemoForeverDB\n"
        text = fields + "\n".join(lines) + "\n"
        (self.root / "DemoForever.toc").write_text(text, encoding="utf-8")
        return text

    def write_lua(self, relative):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"local addon, ns = ...\nns[{relative!r}] = true\n", encoding="utf-8")

    def client_lua(self, toc_text, game_types, skip=frozenset()):
        """The consumer Lua files a client with `game_types` loads, through XML Script/Include."""
        loaded = []

        def visit(relative):
            if relative in skip:
                return
            if relative.lower().endswith(".lua"):
                loaded.append(relative)
            elif relative.lower().endswith(".xml"):
                for element in ET.parse(self.root / relative).iter():
                    if element.tag.rsplit("}", 1)[-1] in {"Script", "Include"} and "file" in element.attrib:
                        target = element.attrib["file"].replace("\\", "/")
                        visit(posixpath.normpath(posixpath.join(posixpath.dirname(relative), target)))

        for entry in toc.file_lines(toc_text):
            if toc.allowed(entry.conditions, game_types):
                visit(entry.path)
        return loaded

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def run_client(self, toc_text, interface, game_types, skip=frozenset()):
        """Load what `game_types` loads into one namespace, then run ForeverCoreRun.lua as that client."""
        loaded = self.client_lua(toc_text, game_types, skip)
        run = self.root / embed.HOST_RUN
        script = (
            "local runPath = arg[1] "
            "local interface = tonumber(arg[2]) "
            "GetBuildInfo = function() return '1.60.1', '70425', 'date', interface end "
            "ForeverCoreLoader = { OnReady = function(callback) callback() end } "
            "CreateFrame = function() "
            "  return { SetScript = function() end, RegisterEvent = function() end, "
            "  UnregisterEvent = function() end, Hide = function() end } "
            "end "
            "local ns = { ForeverCoreHostChunks = {} } "
            "for i = 3, #arg do assert(loadfile(arg[i]))('DemoForever', ns) end "
            "local count = #ns.ForeverCoreHostChunks "
            "assert(loadfile(runPath))('DemoForever', ns) "
            "io.write((ns.ForeverCoreHostIncomplete and 'INCOMPLETE' or 'COMPLETE') .. ':' .. count)"
        )
        paths = [str(self.root / relative) for relative in loaded]
        result = subprocess.run(
            ["luajit", "-", str(run), str(interface), *paths],
            input=script,
            text=True,
            capture_output=True,
            check=True,
        )
        status, count = result.stdout.split(":")
        return status, int(count)

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def test_conditional_lines_keep_conditions_wrap_every_branch_and_use_per_client_totals(self):
        lines = [
            r"Data\Portals.lua [AllowLoadGameType camelot]",
            r"Data\Retail\Portals.lua [AllowLoadGameType standard]",
            r"Core\Both.lua [AllowLoadGameType mainline] [ExcludeLoadGameType standard]",
            r"Core\Planner.lua",
            r"UI\UI.xml [ExcludeLoadGameType standard]",
            "Main.lua",
        ]
        original = self.write_consumer_toc(lines)
        for relative in ("Data/Portals.lua", "Data/Retail/Portals.lua", "Core/Both.lua", "Core/Planner.lua"):
            self.write_lua(relative)

        result = self.run_embed()
        toc_lines = (self.root / "DemoForever.toc").read_text(encoding="utf-8").splitlines()
        for line in ["## Interface: 16001, 120107", *lines]:
            self.assertIn(line, toc_lines)
        for entry in toc.file_lines(original):
            if entry.path.lower().endswith(".lua"):
                path = self.root / entry.path
                self.assertTrue(path.read_bytes().startswith(embed.HEADER), f"{entry.path} wrapped")

        manifest = json.loads((self.root / "Libs/ForeverCore/bundle.json").read_text())
        expected_wrapped = [
            "Data/Portals.lua",
            "Data/Retail/Portals.lua",
            "Core/Both.lua",
            "Core/Planner.lua",
            "UI/Window.lua",
            "Main.lua",
        ]
        self.assertEqual(manifest["wrapped"], expected_wrapped)
        self.assertEqual(result["wrapped"], 6)
        run = (self.root / embed.HOST_RUN).read_text(encoding="utf-8")
        self.assertIn("select(4, GetBuildInfo()) >= 100000", run)

        # Forever loads camelot + mainline (and UI.xml) but not standard; Retail loads standard + planner + Main.
        self.assertEqual(self.run_client(original, 16001, "forever"), ("COMPLETE", 5))
        self.assertEqual(self.run_client(original, 120107, "retail"), ("COMPLETE", 3))

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def test_a_missing_conditional_file_sets_incomplete_on_each_client(self):
        lines = [
            r"Data\Portals.lua [AllowLoadGameType camelot]",
            r"Data\Retail\Portals.lua [AllowLoadGameType standard]",
            r"Core\Extra.lua [AllowLoadGameType forever]",
            r"Core\Planner.lua",
        ]
        original = self.write_consumer_toc(lines)
        for relative in ("Data/Portals.lua", "Data/Retail/Portals.lua", "Core/Extra.lua", "Core/Planner.lua"):
            self.write_lua(relative)
        self.run_embed()

        # Forever (interface 16001 < 100000) loads 3 files; Retail (interface 120107 >= 100000) loads 2.
        self.assertEqual(self.run_client(original, 16001, "forever"), ("COMPLETE", 3))
        self.assertEqual(self.run_client(original, 120107, "retail"), ("COMPLETE", 2))
        self.assertEqual(self.run_client(original, 16001, "forever", skip={"Data/Portals.lua"}), ("INCOMPLETE", 2))
        self.assertEqual(self.run_client(original, 16001, "forever", skip={"Core/Extra.lua"}), ("INCOMPLETE", 2))
        self.assertEqual(
            self.run_client(original, 120107, "retail", skip={"Data/Retail/Portals.lua"}), ("INCOMPLETE", 1)
        )
        self.assertEqual(self.run_client(original, 120107, "retail", skip={"Core/Planner.lua"}), ("INCOMPLETE", 1))

    def test_a_conditional_file_missing_from_the_checkout_is_refused(self):
        self.write_consumer_toc([r"Data\OnlyRetail.lua [AllowLoadGameType standard]"])
        with self.assertRaisesRegex(embed.EmbedError, "OnlyRetail.lua, which is not in the checkout"):
            self.run_embed()

    def test_a_retail_only_file_still_goes_through_embeds_lints(self):
        self.write_consumer_toc([r"OnlyRetail.lua [AllowLoadGameType standard]"])
        (self.root / "OnlyRetail.lua").write_text(
            'local addon = ...\nEventUtil.ContinueOnAddOnLoaded("DemoForever", function() end)\n', encoding="utf-8"
        )
        with self.assertRaisesRegex(embed.EmbedError, r"OnlyRetail\.lua:2: .*ns\.OnFilesLoaded"):
            self.run_embed()

    @unittest.skipUnless(shutil.which("luajit"), "luajit not on PATH")
    def test_one_file_allowed_for_each_client_loads_once_per_client_but_not_twice_for_one_client(self):
        self.write_consumer_toc([r"Main.lua [AllowLoadGameType camelot]", r"Main.lua [AllowLoadGameType forever]"])
        with self.assertRaisesRegex(embed.EmbedError, "Main.lua a second time"):
            self.run_embed()

        original = self.write_consumer_toc(
            [r"Main.lua [AllowLoadGameType camelot]", r"Main.lua [AllowLoadGameType standard]"]
        )
        self.run_embed()
        manifest = json.loads((self.root / "Libs/ForeverCore/bundle.json").read_text())
        self.assertEqual(manifest["wrapped"], ["Main.lua"])
        self.assertEqual(self.run_client(original, 16001, "forever"), ("COMPLETE", 1))
        self.assertEqual(self.run_client(original, 120107, "retail"), ("COMPLETE", 1))

    def test_an_unknown_condition_kind_is_refused_naming_the_line(self):
        for condition in (
            "[BogusKind camelot]",
            "[AllowLoad Game]",
            "[AllowLoadGameType",
            "[ExcludeLoadGameType [standard]",
            "[ AllowLoadGameType camelot]",
        ):
            with self.subTest(condition=condition):
                self.write_lua("Core/Planner.lua")
                self.write_consumer_toc([r"Core\Planner.lua", rf"Main.lua {condition}"])
                with self.assertRaises(embed.EmbedError) as raised:
                    self.run_embed()
                self.assertIn(f"Main.lua {condition}", str(raised.exception))
                self.assertFalse((self.root / "Main.lua").read_bytes().startswith(embed.HEADER))

    def test_one_file_spelled_two_ways_is_refused(self):
        self.write_consumer_toc([r"Main.lua [AllowLoadGameType camelot]", r"main.lua [AllowLoadGameType standard]"])
        with self.assertRaisesRegex(embed.EmbedError, "loads main.lua, spelled Main.lua"):
            self.run_embed()

    def test_a_path_may_hold_spaces(self):
        self.write_lua("My Files/Core.lua")
        self.write_consumer_toc([r"My Files\Core.lua", r"Main.lua"])
        self.run_embed()
        manifest = json.loads((self.root / "Libs/ForeverCore/bundle.json").read_text())
        self.assertEqual(manifest["wrapped"], ["My Files/Core.lua", "Main.lua"])

    def test_an_unconditioned_toc_is_byte_identical_to_today(self):
        self.run_embed()
        run = (self.root / embed.HOST_RUN).read_bytes()
        self.assertEqual(run, embed.RUN_SOURCE.replace(b"__WRAPPED__", b"2"))
        self.assertNotIn(b"GetBuildInfo", run)
        hashes = {
            str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in self.root.rglob("*")
            if path.is_file()
        }
        combined = hashlib.sha256(
            "\n".join(f"{name} {digest}" for name, digest in sorted(hashes.items())).encode()
        ).hexdigest()
        # Recorded from embed.transform before per-client conditions existed (all 83 output files).
        self.assertEqual(combined, "b4bf103d6acae6dca6a29e22f745f8600e31c61c123a2d6b4ec678c40830ff67")


if __name__ == "__main__":
    unittest.main()
