import contextlib
import fcntl
import hashlib
import io
import json
import os
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import mod_visual_proof as mvp


def png(width: int, height: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"


def csproj(version: str = "1.0.0", extra: str = "") -> str:
    return (
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup>\n"
        f"    <Version>{version}</Version>\n"
        f"    <AssemblyVersion>{version}</AssemblyVersion>\n"
        f"    <FileVersion>{version}</FileVersion>\n"
        "    <OutputPath>bin</OutputPath>\n"
        "  </PropertyGroup>\n"
        f"{extra}"
        "</Project>\n"
    )


def raw_legacy_digest(repo: "Repo", rev: str) -> str:
    """The pre-scheme digest: raw blob ids of visible files under the original path rules."""
    files = {}
    for line in repo.git("ls-tree", "-r", "-z", rev).split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            files[path] = meta.split()[2]

    def hidden(path: str) -> bool:
        if path in mvp.STORE_COPY:
            return False
        if path.split("/", 1)[0].startswith("."):
            return True
        if "/" not in path and (
            path.endswith(".md") or path.startswith("LICENSE") or path in ("gradlew", "gradlew.bat")
        ):
            return True
        return path.startswith(
            ("tests/", "scripts/", "licenses/", "gradle/", "src/test/", "src/gametest/", "docs/", "media/")
        )

    lines = "".join(f"{p}\t{files[p]}\n" for p in sorted(files) if not hidden(p))
    return hashlib.sha256(lines.encode()).hexdigest()


CAPTURE = "#!/bin/sh\nprintf x >> docs/screenshots/a.png\n"
VERDICTS = {
    "reviewer": "model:test",
    "coverage": {"verdict": "pass", "note": "shows the one feature"},
    "images": {
        "docs/screenshots/a.png": {"checks": {c: "pass" for c in mvp.CAPTURE_CHECKS}, "note": "the mod's panel"},
        "media/icon-400.png": {"checks": {"LOOK-10": "pass"}, "note": "the mod's sprite"},
    },
}


class Repo:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp())
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")
        self.write("src/main/Mod.java", "class Mod {}\n")
        self.write("README.md", "# Mod\n")
        self.write("docs/screenshots/a.png", png(1600, 900))
        self.write("media/icon-400.png", png(400, 400))
        self.write("scripts/capture.sh", CAPTURE)
        os.chmod(self.root / "scripts/capture.sh", 0o755)
        self.base = self.commit("init")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout

    def write(self, name: str, data: str | bytes) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def prove(self, verdicts: dict = VERDICTS) -> int:
        self.assert_ok(mvp.main(["--repo", str(self.root), "capture"]))
        path = self.root.parent / f"{self.root.name}-verdicts.json"
        path.write_text(json.dumps(verdicts))
        code = mvp.main(["--repo", str(self.root), "record", "--verdicts", str(path)])
        self.commit("proof")
        return code

    @staticmethod
    def assert_ok(code: int) -> None:
        assert code == 0, code

    def check(self) -> int:
        return mvp.main(["--repo", str(self.root), "check", "--base", self.base])


class VisibleTest(unittest.TestCase):
    def test_plumbing_tests_docs_and_gallery_are_not_visible(self):
        for path in [
            ".github/workflows/ci.yml",
            ".visual-proof.json",
            "README.md",
            "CHANGELOG.md",
            "LICENSE",
            "tests/x.cs",
            "scripts/capture.sh",
            "docs/screenshots/a.png",
            "media/icon-400.png",
            "docs/notes.md",
            "src/test/java/T.java",
            "src/gametest/java/G.java",
            "gradlew",
            "mod/src/test/java/T.java",
            "capture/src/gametest/java/Captures.java",
            "mead/gradle/wrapper/gradle-wrapper.properties",
            "mod/gradlew",
            "capture/gradlew.bat",
        ]:
            self.assertTrue(mvp.not_visible(path), path)

    def test_code_assets_lang_build_and_store_copy_are_visible(self):
        for path in [
            "src/main/java/Mod.java",
            "src/main/resources/assets/m/lang/en_us.json",
            "mod/src/main/java/com/example/media/Hud.java",
            "Mod/scripts/Hud.cs",
            "mod/docs/store.json",
            "mod/src/main/resources/src/test/recipe.json",
            "src/main/resources/assets/m/tests/fixture.json",
            "src/main/resources/data/m/scripts/data.json",
            "src/main/resources/assets/m/gradlew",
            "Mod/assets/mod/tests/icon.png",
            "capture/src/main/resources/assets/m/media/font.json",
            "Mod/Localization/en-US.hjson",
            "Mod/i18n/default.json",
            "build.gradle",
            "gradle.properties",
            "Mod/build.txt",
            "docs/store.md",
            "docs/store.json",
        ]:
            self.assertFalse(mvp.not_visible(path), path)


class VersionTest(unittest.TestCase):
    FILES = {
        "Mod/build.txt": (
            "author = cjber\nversion = 1.0.0\ndisplayName = Soapy Boots\n",
            "version = 1.1.0",
            "displayName = Boots",
        ),
        "gradle.properties": (
            "minecraft_version=1.20.1\nmod_version=1.0.0\n",
            "mod_version=1.1.0",
            "minecraft_version=1.21",
        ),
        "Mod/manifest.json": (json.dumps({"Name": "M", "Version": "1.0.0"}), None, None),
        "pack/pack.toml": ('name = "Pack"\nversion = "1.0.0"\n\n[versions]\nminecraft = "1.21"\n', None, None),
    }

    def bump(self, repo: Repo, path: str) -> None:
        text = (repo.root / path).read_text()
        repo.write(path, text.replace("1.0.0", "1.1.0", 1))
        repo.commit("bump")

    def test_a_version_only_change_needs_no_proof(self):
        for path, (text, _, _) in self.FILES.items():
            repo = Repo()
            repo.write(path, text)
            repo.base = repo.commit("manifest")
            self.bump(repo, path)
            self.assertEqual(mvp.required(repo.root, repo.base), [], path)

    def test_a_player_visible_manifest_field_still_needs_a_proof(self):
        for path, old, new in [
            ("Mod/build.txt", "Soapy Boots", "Soapy Shoes"),
            ("gradle.properties", "1.20.1", "1.21"),
            ("Mod/manifest.json", '"M"', '"N"'),
            ("pack/pack.toml", '"1.21"', '"1.21.1"'),
        ]:
            repo = Repo()
            repo.write(path, self.FILES[path][0])
            repo.base = repo.commit("manifest")
            repo.write(path, self.FILES[path][0].replace(old, new))
            repo.commit("rename")
            self.assertEqual(mvp.required(repo.root, repo.base), [path], path)

    def test_a_version_bump_beside_a_visible_change_needs_a_proof(self):
        repo = Repo()
        repo.write("Mod/build.txt", self.FILES["Mod/build.txt"][0])
        repo.base = repo.commit("manifest")
        repo.write("Mod/build.txt", "author = cjber\nversion = 1.1.0\ndisplayName = Soapy Shoes\n")
        repo.commit("both")
        self.assertEqual(mvp.required(repo.root, repo.base), ["Mod/build.txt"])

    def test_a_nested_harness_change_needs_no_proof(self):
        repo = Repo()
        repo.write("capture/src/gametest/java/Captures.java", "class Captures {}")
        repo.commit("capture harness")
        self.assertEqual(mvp.required(repo.root, repo.base), [])

    def test_each_stardew_csproj_version_field_bump_needs_no_proof(self):
        for tag in ("Version", "AssemblyVersion", "FileVersion"):
            repo = Repo()
            text = (
                "<Project>\n  <PropertyGroup>\n"
                f"    <{tag}>1.0.0</{tag}>\n    <AssemblyName>Mod</AssemblyName>\n"
                "  </PropertyGroup>\n</Project>\n"
            )
            repo.write("Mod/Mod.csproj", text)
            repo.base = repo.commit("project")
            repo.write("Mod/Mod.csproj", text.replace("1.0.0", "1.1.0"))
            repo.commit("version")
            self.assertEqual(mvp.required(repo.root, repo.base), [], tag)

    def test_a_package_reference_version_change_needs_a_proof(self):
        versions = [
            ('<PackageReference Include="P" Version="1.0.0" />', '<PackageReference Include="P" Version="2.0.0" />'),
            (
                '<PackageReference Include="P">\n      <Version>1.0.0</Version>\n    </PackageReference>',
                '<PackageReference Include="P">\n      <Version>2.0.0</Version>\n    </PackageReference>',
            ),
        ]
        for old_ref, new_ref in versions:
            repo = Repo()
            old = csproj(extra=f"  <ItemGroup>\n    {old_ref}\n  </ItemGroup>\n")
            new = old.replace(old_ref, new_ref)
            repo.write("Mod/Mod.csproj", old)
            repo.base = repo.commit("project")
            repo.write("Mod/Mod.csproj", new)
            repo.commit("package")
            self.assertEqual(mvp.required(repo.root, repo.base), ["Mod/Mod.csproj"], old_ref)

    def test_a_malformed_csproj_counts_as_changed(self):
        for old, new in [
            (csproj(), "<Project><PropertyGroup><Version>1.1.0</PropertyGroup></Project>"),
            ("<Project>", "<Project>\n"),
        ]:
            repo = Repo()
            repo.write("Mod/Mod.csproj", old)
            repo.base = repo.commit("project")
            repo.write("Mod/Mod.csproj", new)
            repo.commit("broken")
            self.assertEqual(mvp.required(repo.root, repo.base), ["Mod/Mod.csproj"])

    def test_a_csproj_path_change_with_a_version_bump_needs_a_proof(self):
        old = csproj(extra='  <ItemGroup>\n    <Compile Include="A.cs" />\n  </ItemGroup>\n')
        new = old.replace("1.0.0", "1.1.0").replace("A.cs", "B.cs")
        repo = Repo()
        repo.write("Mod/Mod.csproj", old)
        repo.base = repo.commit("project")
        repo.write("Mod/Mod.csproj", new)
        repo.commit("path and version")
        self.assertEqual(mvp.required(repo.root, repo.base), ["Mod/Mod.csproj"])

    def test_a_renamed_csproj_needs_a_proof(self):
        repo = Repo()
        repo.write("Mod/Mod.csproj", csproj())
        repo.base = repo.commit("project")
        repo.git("rm", "-q", "Mod/Mod.csproj")
        repo.write("Other/Other.csproj", csproj())
        repo.commit("rename")
        self.assertEqual(mvp.required(repo.root, repo.base), ["Mod/Mod.csproj", "Other/Other.csproj"])


class CheckTest(unittest.TestCase):
    def test_a_change_no_player_sees_needs_no_proof(self):
        repo = Repo()
        repo.write("README.md", "# Mod, better words\n")
        repo.write(".github/workflows/ci.yml", "name: CI\n")
        repo.commit("docs")
        self.assertEqual(repo.check(), 0)

    def test_a_nested_projects_harness_and_tests_need_no_proof(self):
        repo = Repo()
        repo.write("capture/src/gametest/java/Captures.java", "class Captures {}\n")
        repo.write("capture/gradlew", "#!/bin/sh\n")
        repo.write("mead/gradle/wrapper/gradle-wrapper.properties", "distributionUrl=x\n")
        repo.write("mod/src/test/java/T.java", "class T {}\n")
        repo.commit("harness")
        self.assertEqual(mvp.required(repo.root, repo.base), [])
        self.assertEqual(repo.check(), 0)

    def test_a_resource_with_a_plumbing_name_still_needs_a_proof(self):
        repo = Repo()
        repo.write("src/main/resources/assets/mod/tests/fixture.json", "{}")
        repo.commit("asset")
        self.assertEqual(repo.check(), 1)

    def test_a_code_change_without_a_proof_fails(self):
        repo = Repo()
        repo.write("src/main/Mod.java", "class Mod { int x; }\n")
        repo.commit("code")
        self.assertEqual(repo.check(), 1)

    def test_store_copy_change_needs_a_proof(self):
        repo = Repo()
        repo.write("docs/store.md", "Does a thing.\n")
        repo.commit("copy")
        self.assertEqual(repo.check(), 1)

    def test_a_store_id_change_needs_no_proof_and_keeps_the_proof_current(self):
        repo = Repo()
        repo.write("docs/store.json", json.dumps({"name": "Mod", "curseforge_project_id": 1}))
        repo.commit("store")
        repo.prove()
        repo.base = repo.git("rev-parse", "HEAD").strip()
        repo.write("docs/store.json", json.dumps({"name": "Mod", "modrinth_project_id": "C7tVRZ2Z"}, indent=2))
        repo.commit("ids")
        self.assertEqual(mvp.required(repo.root, repo.base), [])
        self.assertEqual(mvp.verify(repo.root), [])

    def test_a_store_field_change_beside_an_id_needs_a_proof(self):
        repo = Repo()
        repo.write("docs/store.json", json.dumps({"name": "Mod", "summary": "Old."}))
        repo.base = repo.commit("store")
        repo.write("docs/store.json", json.dumps({"name": "Mod", "summary": "New.", "modrinth_project_id": "x"}))
        repo.commit("summary and id")
        self.assertEqual(mvp.required(repo.root, repo.base), ["docs/store.json"])

    def test_a_version_only_stardew_bump_keeps_the_proof_valid(self):
        repo = Repo()
        repo.write("Mod/Mod.csproj", csproj())
        repo.write("Mod/manifest.json", json.dumps({"Name": "Mod", "Version": "1.0.0"}))
        repo.commit("project")
        repo.prove()
        repo.base = repo.git("rev-parse", "HEAD").strip()
        repo.write("Mod/Mod.csproj", csproj("1.1.0"))
        repo.write("Mod/manifest.json", json.dumps({"Name": "Mod", "Version": "1.1.0"}))
        repo.write("CHANGELOG.md", "# Changes\n")
        repo.commit("release")
        self.assertEqual(mvp.required(repo.root, repo.base), [])
        self.assertEqual(mvp.verify(repo.root), [])
        self.assertEqual(repo.check(), 0)

    def test_a_malformed_store_file_counts_as_changed(self):
        repo = Repo()
        for text in ["{", "[1]"]:
            repo.write("docs/store.json", text)
            repo.commit("broken store")
            self.assertEqual(mvp.changed(repo.root, repo.base), ["docs/store.json"])

    def test_a_captured_and_reviewed_change_passes(self):
        repo = Repo()
        repo.write("src/main/Mod.java", "class Mod { int x; }\n")
        repo.commit("code")
        self.assertEqual(repo.prove(), 0)
        self.assertEqual(repo.check(), 0)

    def test_a_later_visible_change_makes_the_proof_stale(self):
        repo = Repo()
        repo.prove()
        repo.write("src/main/Mod.java", "class Mod { int y; }\n")
        repo.commit("more code")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(repo.check(), 1)
        self.assertIn("stale", out.getvalue())
        self.assertIn("src/main/Mod.java", out.getvalue())

    def test_a_failed_look_check_fails(self):
        repo = Repo()
        verdicts = json.loads(json.dumps(VERDICTS))
        verdicts["images"]["docs/screenshots/a.png"]["checks"]["LOOK-5"] = "fail"
        self.assertEqual(repo.prove(verdicts), 1)
        self.assertEqual(repo.check(), 1)

    def test_a_swapped_image_fails(self):
        repo = Repo()
        repo.prove()
        repo.write("docs/screenshots/a.png", png(1600, 900) + b"other")
        repo.commit("swap")
        self.assertEqual(repo.check(), 1)

    def test_an_unreviewed_new_image_fails(self):
        repo = Repo()
        repo.prove()
        repo.write("docs/screenshots/b.png", png(1600, 900))
        repo.commit("new shot")
        self.assertEqual(repo.check(), 1)

    def test_small_capture_and_wrong_icon_size_fail(self):
        repo = Repo()
        repo.write("docs/screenshots/a.png", png(854, 480))
        repo.write("media/icon-400.png", png(256, 256))
        repo.commit("small")
        repo.prove()
        problems = mvp.verify(repo.root)
        self.assertTrue(any("854 px wide" in p for p in problems), problems)
        self.assertTrue(any("256x256" in p for p in problems), problems)

    def test_deleting_a_gallery_image_needs_a_proof(self):
        repo = Repo()
        repo.prove()
        repo.base = repo.git("rev-parse", "HEAD").strip()
        repo.git("rm", "-q", "media/icon-400.png")
        repo.commit("drop icon")
        self.assertEqual(repo.check(), 1)

    def test_an_unknown_base_still_verifies(self):
        repo = Repo()
        repo.prove()
        repo.base = "0123456789abcdef0123456789abcdef01234567"
        self.assertEqual(repo.check(), 0)

    def test_a_proof_from_another_digest_scheme_says_so(self):
        repo = Repo()
        repo.prove()
        proof = json.loads((repo.root / mvp.PROOF).read_text())
        (repo.root / mvp.PROOF).write_text(json.dumps({**proof, "input_digest": "0" * 64, "digest_scheme": 2}))
        repo.commit("older tool")
        problems = mvp.verify(repo.root)
        self.assertEqual(len(problems), 1, problems)
        message = problems[0]
        self.assertIn("digest scheme 2", message)
        self.assertIn(f"scheme {mvp.DIGEST_SCHEME}", message)
        self.assertIn("forever-core commit", message)
        self.assertIn("pins", message)
        self.assertIn("no player-visible files changed", message)
        self.assertNotIn("recorded:", message)

    def test_a_foreign_scheme_proof_still_reports_a_real_visible_change(self):
        repo = Repo()
        repo.prove()
        proof = json.loads((repo.root / mvp.PROOF).read_text())
        (repo.root / mvp.PROOF).write_text(json.dumps({**proof, "input_digest": "0" * 64, "digest_scheme": 2}))
        repo.write("src/main/Mod.java", "class Mod { int x; }\n")
        repo.commit("real change")
        message = next(p for p in mvp.verify(repo.root) if p.startswith("input_digest"))
        self.assertIn("player-visible files changed since the proof was recorded: src/main/Mod.java", message)
        self.assertIn("digest scheme 2", message)
        self.assertIn("pins", message)

    def test_a_foreign_scheme_proof_with_unavailable_source_still_fails(self):
        repo = Repo()
        repo.prove()
        proof = json.loads((repo.root / mvp.PROOF).read_text())
        (repo.root / mvp.PROOF).write_text(
            json.dumps({**proof, "source_commit": "f" * 40, "input_digest": "0" * 64, "digest_scheme": 2})
        )
        repo.commit("unavailable source")
        message = next(p for p in mvp.verify(repo.root) if p.startswith("input_digest"))
        self.assertIn("source commit is unavailable", message)
        self.assertIn("digest scheme 2", message)
        self.assertIn("pins", message)
        self.assertNotIn("recorded:", message)

    def test_a_stale_proof_from_this_digest_scheme_blames_only_the_files(self):
        repo = Repo()
        repo.prove()
        repo.write("src/main/Mod.java", "class Mod { int y; }\n")
        repo.commit("more code")
        problems = mvp.verify(repo.root)
        self.assertTrue(any("stale" in p for p in problems), problems)
        self.assertFalse(any("scheme" in p for p in problems), problems)

    def test_a_capture_record_from_another_digest_scheme_says_so(self):
        repo = Repo()
        pending = repo.root.parent / f"{repo.root.name}-pending.json"
        self.assertEqual(mvp.main(["--repo", str(repo.root), "capture", "--out", str(pending)]), 0)
        run = json.loads(pending.read_text())
        del run["digest_scheme"]
        pending.write_text(json.dumps({**run, "input_digest": "0" * 64}))
        verdicts = repo.root.parent / f"{repo.root.name}-verdicts.json"
        verdicts.write_text(json.dumps(VERDICTS))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            args = ["record", "--pending", str(pending), "--verdicts", str(verdicts)]
            code = mvp.main(["--repo", str(repo.root), *args])
        self.assertEqual(code, 1)
        self.assertIn("before digest schemes were recorded", err.getvalue())

    def test_reviewer_must_be_named(self):
        repo = Repo()
        verdicts = {**VERDICTS, "reviewer": "someone"}
        self.assertEqual(repo.prove(verdicts), 1)

    def test_malformed_nested_proof_fields_fail_cleanly(self):
        cases = [
            {"images": None},
            {"images": "x"},
            {"images": [1]},
            {"images": [{"path": "docs/screenshots/a.png", "sha256": "x", "checks": None, "note": "x"}]},
            {"review": []},
            {"review": {"reviewer": "model:test", "coverage": []}},
            {"review": {"reviewer": "model:test", "coverage": {"verdict": "pass", "note": None}}},
            {"capture": []},
            {"source_commit": "HEAD"},
            {"digest_scheme": None},
            {"digest_scheme": 4.0},
        ]
        for change in cases:
            repo = Repo()
            self.assertEqual(repo.prove(), 0)
            path = repo.root / mvp.PROOF
            proof = json.loads(path.read_text())
            proof.update(change)
            path.write_text(json.dumps(proof, indent=2) + "\n")
            repo.commit("malformed")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = mvp.main(["--repo", str(repo.root), "check"])
            self.assertEqual(code, 1, change)
            self.assertNotIn("Traceback", out.getvalue() + err.getvalue())


class LegacyDigestVectorTest(unittest.TestCase):
    def test_scheme_1_and_2_match_historical_tool_vectors(self):
        repo = Repo()
        files = {
            "src/main/Mod.java": "class Mod {}\n",
            "README.md": "# Mod\n",
            "gradle.properties": "minecraft_version=1.20.1\nmod_version=1.0.0\n",
            "Mod/build.txt": "author = cjber\nversion = 1.0.0\ndisplayName = Soapy Boots\n",
            "Mod/manifest.json": json.dumps({"Name": "Mod", "Version": "1.0.0", "Author": "cjber"}, indent=2) + "\n",
            "pack/pack.toml": 'name = "Pack"\nversion = "1.0.0"\n\n[versions]\nminecraft = "1.21"\n',
            "docs/store.json": json.dumps(
                {"name": "Mod", "summary": "Does a thing.", "curseforge_project_id": 123, "modrinth_project_id": "abc"},
                indent=2,
            )
            + "\n",
            "docs/screenshots/a.png": "png",
            "media/icon-400.png": "png",
        }
        for path, text in files.items():
            repo.write(path, text)
        source = repo.commit("vector")
        # Expected digests were produced by the historical tools at c881420 (scheme 1) and 49372d8 (scheme 2).
        self.assertEqual(
            mvp.legacy_digest(repo.root, source, 1), "57a14c582537bc668cf8823c0b4ac5d8ed96ad900990de27c73f5fe69e4ccc4d"
        )
        self.assertEqual(
            mvp.legacy_digest(repo.root, source, 2), "0e8174246526efe6e6a6787750b6d78d93af2159289fce9ebc108931c789d9f4"
        )


class MigrateTest(unittest.TestCase):
    def legacy_repo(self, scheme: int = 0, extra: dict[str, str] | None = None, recorded: bool = False):
        repo = Repo()
        repo.write("gradle.properties", "minecraft_version=1.20.1\nmod_version=1.0.0\n")
        for path, text in (extra or {}).items():
            repo.write(path, text)
        source = repo.commit("project")
        self.assertEqual(repo.prove(), 0)
        path = repo.root / mvp.PROOF
        proof = json.loads(path.read_text())
        self.assertEqual(proof["source_commit"], source)
        proof["input_digest"] = (
            raw_legacy_digest(repo, source) if scheme == 0 else mvp.legacy_digest(repo.root, source, scheme)
        )
        if recorded:
            proof["digest_scheme"] = scheme
        else:
            proof.pop("digest_scheme", None)
        path.write_text(json.dumps(proof, indent=2) + "\n")
        repo.commit("legacy proof")
        return repo, proof

    def migrate(self, repo: Repo) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mvp.main(["--repo", str(repo.root), "migrate"])
        return code, out.getvalue(), err.getvalue()

    def assert_migrated(self, repo: Repo, old: dict) -> dict:
        code, out, err = self.migrate(repo)
        self.assertEqual(code, 0, (out, err))
        self.assertIn(f"digest scheme {mvp.DIGEST_SCHEME}", out)
        new = json.loads((repo.root / mvp.PROOF).read_text())
        self.assertEqual(new["digest_scheme"], mvp.DIGEST_SCHEME)
        self.assertEqual(new["input_digest"], mvp.digest(mvp.tree(repo.root)))
        for key in ("schema", "standard", "source_commit", "capture", "review", "images"):
            self.assertEqual(new[key], old[key], key)
        self.assertEqual(mvp.verify(repo.root), [])
        self.assertEqual(repo.check(), 0)
        return new

    def test_a_pre_scheme_proof_with_unchanged_files_migrates(self):
        repo, old = self.legacy_repo(0)
        new = self.assert_migrated(repo, old)
        self.assertNotEqual(new["input_digest"], old["input_digest"])

    def test_a_pre_scheme_proof_migrates_after_a_release_version_bump(self):
        repo, old = self.legacy_repo(0)
        repo.write("gradle.properties", "minecraft_version=1.20.1\nmod_version=1.1.0\n")
        repo.commit("release version")
        self.assertEqual(repo.check(), 1)
        self.assert_migrated(repo, old)

    def test_a_pre_scheme_proof_for_a_csproj_verifies_with_the_scheme_3_rules(self):
        repo, old = self.legacy_repo(3, {"Mod/Mod.csproj": csproj()})
        new = self.assert_migrated(repo, old)
        self.assertNotEqual(new["input_digest"], old["input_digest"])

    def test_a_proof_with_a_recorded_legacy_scheme_migrates(self):
        repo, old = self.legacy_repo(3, {"Mod/Mod.csproj": csproj()}, recorded=True)
        self.assert_migrated(repo, old)

    def test_a_changed_asset_after_the_source_commit_refuses_migration(self):
        repo, _ = self.legacy_repo(0)
        repo.write("src/main/Mod.java", "class Mod { int changed; }\n")
        repo.commit("changed asset")
        before = (repo.root / mvp.PROOF).read_text()
        code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("player-visible files changed since", err)
        self.assertIn("src/main/Mod.java", err)
        self.assertEqual((repo.root / mvp.PROOF).read_text(), before)
        self.assertEqual(repo.check(), 1)

    def test_a_changed_gallery_image_refuses_migration(self):
        repo, _ = self.legacy_repo(0)
        repo.write("docs/screenshots/a.png", png(1600, 900) + b"changed")
        repo.commit("changed image")
        before = (repo.root / mvp.PROOF).read_text()
        code, out, _ = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("sha256 differs", out)
        self.assertEqual((repo.root / mvp.PROOF).read_text(), before)

    def test_a_legacy_digest_that_does_not_verify_is_refused(self):
        repo, _ = self.legacy_repo(0)
        path = repo.root / mvp.PROOF
        proof = json.loads(path.read_text())
        proof["input_digest"] = "0" * 64
        path.write_text(json.dumps(proof, indent=2) + "\n")
        before = path.read_text()
        code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("input_digest does not match", err)
        self.assertIn("capture and review again", err)
        self.assertEqual(path.read_text(), before)

    def test_a_recorded_legacy_scheme_verifies_only_its_own_rules(self):
        repo, old = self.legacy_repo(0)
        path = repo.root / mvp.PROOF
        proof = json.loads(path.read_text())
        proof["digest_scheme"] = 3
        path.write_text(json.dumps(proof, indent=2) + "\n")
        before = path.read_text()
        code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("digest scheme 3", err)
        self.assertIn("input_digest does not match", err)
        self.assertEqual(path.read_text(), before)

    def test_an_unavailable_source_commit_is_refused(self):
        repo, _ = self.legacy_repo(0)
        path = repo.root / mvp.PROOF
        proof = json.loads(path.read_text())
        proof["source_commit"] = "f" * 40
        path.write_text(json.dumps(proof, indent=2) + "\n")
        before = path.read_text()
        code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("source commit", err)
        self.assertIn("unavailable", err)
        self.assertEqual(path.read_text(), before)

    def test_an_unknown_digest_scheme_is_refused(self):
        repo, _ = self.legacy_repo(0)
        path = repo.root / mvp.PROOF
        proof = json.loads(path.read_text())
        proof["digest_scheme"] = 9
        path.write_text(json.dumps(proof, indent=2) + "\n")
        before = path.read_text()
        code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("not a legacy scheme", err)
        self.assertEqual(path.read_text(), before)

    def test_a_missing_proof_is_refused(self):
        repo = Repo()
        code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("missing", err)

    def test_a_current_scheme_proof_is_left_alone(self):
        repo = Repo()
        self.assertEqual(repo.prove(), 0)
        path = repo.root / mvp.PROOF
        before = path.read_text()
        code, out, _ = self.migrate(repo)
        self.assertEqual(code, 0)
        self.assertIn(f"already uses digest scheme {mvp.DIGEST_SCHEME}", out)
        self.assertEqual(path.read_text(), before)

    def test_an_invalid_schema_is_refused_even_with_a_current_scheme(self):
        for scheme in (mvp.DIGEST_SCHEME, 4.0):
            repo = Repo()
            self.assertEqual(repo.prove(), 0)
            path = repo.root / mvp.PROOF
            proof = json.loads(path.read_text())
            proof["schema"] = "mod-visual-proof/0"
            proof["digest_scheme"] = scheme
            before = (json.dumps(proof, indent=2) + "\n").encode()
            path.write_bytes(before)
            code, _, err = self.migrate(repo)
            self.assertEqual(code, 1, scheme)
            self.assertIn("schema", err)
            self.assertEqual(path.read_bytes(), before)

    def test_an_explicit_null_or_non_integer_digest_scheme_is_refused(self):
        for value in (None, 4.0, True, "3"):
            repo, _ = self.legacy_repo(0)
            path = repo.root / mvp.PROOF
            proof = json.loads(path.read_text())
            proof["digest_scheme"] = value
            before = (json.dumps(proof, indent=2) + "\n").encode()
            path.write_bytes(before)
            code, _, err = self.migrate(repo)
            self.assertEqual(code, 1, value)
            self.assertIn("digest scheme", err)
            self.assertEqual(path.read_bytes(), before)

    def test_a_source_commit_symbol_or_short_id_is_refused(self):
        for value in ("HEAD", "main", "abc1234"):
            repo, _ = self.legacy_repo(0)
            path = repo.root / mvp.PROOF
            proof = json.loads(path.read_text())
            proof["source_commit"] = value
            before = (json.dumps(proof, indent=2) + "\n").encode()
            path.write_bytes(before)
            code, _, err = self.migrate(repo)
            self.assertEqual(code, 1, value)
            self.assertIn("full commit ID", err)
            self.assertEqual(path.read_bytes(), before)

    def test_a_malformed_nested_field_is_refused_without_touching_bytes(self):
        cases = [
            {"images": None},
            {"images": "x"},
            {"review": []},
            {"capture": []},
            {"review": {"reviewer": "model:test", "coverage": None}},
            {"review": {"reviewer": "model:test", "coverage": {"verdict": "pass", "note": None}}},
        ]
        for change in cases:
            repo, _ = self.legacy_repo(0)
            path = repo.root / mvp.PROOF
            proof = json.loads(path.read_text())
            proof.update(change)
            original = json.dumps(proof, indent=2).replace("\n", "\r\n").encode()
            path.write_bytes(original)
            code, out, err = self.migrate(repo)
            self.assertEqual(code, 1, change)
            self.assertTrue(out or err, change)
            self.assertEqual(path.read_bytes(), original)
            self.assertNotIn("Traceback", out + err)

    def test_a_malformed_working_tree_store_file_refuses_without_writing(self):
        repo, _ = self.legacy_repo(0)
        repo.write("docs/store.json", "{")
        path = repo.root / mvp.PROOF
        before = path.read_bytes()
        files_before = sorted(p.name for p in repo.root.iterdir())
        code, out, _ = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("docs/store.json", out)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in repo.root.iterdir()), files_before)

    def test_a_failed_temp_write_leaves_the_exact_bytes_and_no_temp_file(self):
        repo, _ = self.legacy_repo(0)
        path = repo.root / mvp.PROOF
        original = path.read_bytes().replace(b"\n", b"\r\n")
        path.write_bytes(original)
        files_before = sorted(p.name for p in repo.root.iterdir())
        real_fdopen = os.fdopen

        def failing_fdopen(fd, mode="r", *args, **kwargs):
            if mode == "wb":
                raise OSError("write failed")
            return real_fdopen(fd, mode, *args, **kwargs)

        with mock.patch.object(mvp.os, "fdopen", side_effect=failing_fdopen):
            code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("write failed", err)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in repo.root.iterdir()), files_before)

    def test_a_failed_replace_leaves_the_exact_bytes_and_no_temp_file(self):
        repo, _ = self.legacy_repo(0)
        path = repo.root / mvp.PROOF
        original = path.read_bytes().replace(b"\n", b"\r\n")
        path.write_bytes(original)
        files_before = sorted(p.name for p in repo.root.iterdir())
        with mock.patch.object(mvp.os, "replace", side_effect=OSError("replace failed")):
            code, _, err = self.migrate(repo)
        self.assertEqual(code, 1)
        self.assertIn("replace failed", err)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in repo.root.iterdir()), files_before)

    def test_migrate_replaces_from_a_sibling_temp_file(self):
        repo, old = self.legacy_repo(0)
        path = repo.root / mvp.PROOF
        calls = []
        real_replace = os.replace

        def spy(src, dst):
            src, dst = Path(src), Path(dst)
            calls.append((src, dst))
            self.assertEqual(src.parent, path.parent)
            self.assertTrue(src.is_file())
            self.assertEqual(dst, path)
            self.assertNotEqual(src, dst)
            real_replace(src, dst)

        files_before = sorted(p.name for p in repo.root.iterdir())
        with mock.patch.object(mvp.os, "replace", side_effect=spy):
            self.assert_migrated(repo, old)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(p.name for p in repo.root.iterdir()), files_before)


class CaptureTest(unittest.TestCase):
    def test_a_capture_the_script_did_not_rewrite_is_refused(self):
        repo = Repo()
        repo.write("scripts/capture.sh", "#!/bin/sh\ntrue\n")
        repo.commit("lazy capture")
        self.assertEqual(mvp.main(["--repo", str(repo.root), "capture"]), 1)

    def test_a_staged_rename_into_visible_code_is_refused(self):
        repo = Repo()
        repo.write("scripts/extra.sh", "true\n")
        repo.commit("extra")
        repo.git("mv", "scripts/extra.sh", "src/main/extra.sh")
        self.assertEqual(mvp.main(["--repo", str(repo.root), "capture"]), 1)

    def test_a_new_image_the_capture_makes_is_proved(self):
        repo = Repo()
        repo.write("scripts/capture.sh", CAPTURE + "cp docs/screenshots/a.png docs/screenshots/b.png\n")
        repo.commit("second shot")
        verdicts = json.loads(json.dumps(VERDICTS))
        verdicts["images"]["docs/screenshots/b.png"] = verdicts["images"]["docs/screenshots/a.png"]
        self.assertEqual(repo.prove(verdicts), 0)
        self.assertEqual(repo.check(), 0)

    def test_a_leftover_untracked_image_the_capture_did_not_rewrite_is_refused(self):
        repo = Repo()
        (repo.root / "docs/screenshots/old.png").write_bytes(png(1280, 720))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mvp.main(["--repo", str(repo.root), "capture"]), 1)

    def test_the_capture_lock_directory_is_created(self):
        repo = Repo()
        lock = repo.root.parent / f"{repo.root.name}-locks" / "capture.lock"
        with mock.patch.dict(os.environ, {"MOD_CAPTURE_LOCK": str(lock)}):
            self.assertEqual(mvp.main(["--repo", str(repo.root), "capture"]), 0)
        self.assertTrue(lock.exists())

    def wait_on_held_lock(self, record: str) -> str:
        repo = Repo()
        lock = repo.root.parent / f"{repo.root.name}-held.lock"
        lock.write_text(record)
        held = open(lock, "a+")
        fcntl.flock(held, fcntl.LOCK_EX)
        release = threading.Timer(0.3, lambda: (fcntl.flock(held, fcntl.LOCK_UN), held.close()))
        release.start()
        out = io.StringIO()
        env = {"MOD_CAPTURE_LOCK": str(lock)}
        with mock.patch.dict(os.environ, env), mock.patch.object(mvp, "LOCK_POLL_S", 0.05):
            with mock.patch.object(mvp, "LOCK_REPORT_S", 0.1), contextlib.redirect_stdout(out):
                self.assertEqual(mvp.main(["--repo", str(repo.root), "capture"]), 0)
        release.join()
        self.assertIn(f"{repo.root.name} pid {os.getpid()}", lock.read_text())
        self.assertNotIn("other-mod", lock.read_text())
        return out.getvalue()

    def test_a_waiting_capture_names_the_recorded_holder_then_takes_the_lock(self):
        out = self.wait_on_held_lock(f"other-mod pid {os.getpid()} since then\n")
        self.assertIn(f"held by other-mod pid {os.getpid()} since then", out)

    def test_a_waiting_capture_names_the_live_holder_not_a_dead_one_in_the_record(self):
        out = self.wait_on_held_lock("other-mod pid 999999999 since then\n")
        self.assertIn(f"held by pid {os.getpid()} (", out)
        self.assertNotIn("other-mod", out)

    def test_waiters_take_the_lock_in_arrival_order_and_dead_tickets_are_skipped(self):
        tmp = Path(tempfile.mkdtemp())
        lock = tmp / "capture.lock"
        held = open(lock, "a+")
        fcntl.flock(held, fcntl.LOCK_EX)
        queue = Path(f"{lock}.queue")
        queue.mkdir()
        (queue / f"{1:020d}-999999999-1").touch()  # a dead pid that arrived first
        order, stacks = [], []

        def live():
            return [t for t in queue.iterdir() if not t.name.endswith("-999999999-1")]

        def waiter(name):
            stack = contextlib.ExitStack()
            mvp.acquire_lock(stack, str(lock), Path(name))
            order.append(name)
            stacks.append(stack)

        with mock.patch.object(mvp, "LOCK_POLL_S", 0.02):
            a = threading.Thread(target=waiter, args=("a",))
            a.start()
            while len(live()) < 1:
                time.sleep(0.01)
            b = threading.Thread(target=waiter, args=("b",))
            b.start()
            while len(live()) < 2:
                time.sleep(0.01)
            fcntl.flock(held, fcntl.LOCK_UN)
            a.join(5)
            self.assertEqual(order, ["a"])  # b polls too but is behind a, and a holds the flock
            stacks[0].close()
            b.join(5)
        stacks[1].close()
        held.close()
        self.assertEqual(order, ["a", "b"])
        self.assertEqual(list(queue.iterdir()), [])

    def test_the_capture_script_runs_muted(self):
        repo = Repo()
        repo.write("scripts/capture.sh", CAPTURE + 'echo "$SDL_AUDIODRIVER $ALSOFT_DRIVERS" > "$0.audio"\n')
        repo.commit("capture notes its audio drivers")
        self.assertEqual(mvp.main(["--repo", str(repo.root), "capture"]), 0)
        self.assertEqual((repo.root / "scripts/capture.sh.audio").read_text(), "dummy null\n")

    def test_uncommitted_visible_changes_are_refused(self):
        repo = Repo()
        repo.write("src/main/Mod.java", "class Mod { int z; }\n")
        self.assertEqual(mvp.main(["--repo", str(repo.root), "capture"]), 1)


if __name__ == "__main__":
    unittest.main()
