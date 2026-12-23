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
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(repo.prove(), 1)
        problems = out.getvalue()
        self.assertIn("854 px wide", problems)
        self.assertIn("256x256", problems)
        self.assertFalse((repo.root / mvp.PROOF).exists())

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


class OnlyCaptureTest(unittest.TestCase):
    CAPTURE = """#!/bin/sh
shots="a b"
if [ -n "${CAPTURE_ONLY:-}" ]; then
  shots="$(printf '%s' "$CAPTURE_ONLY" | tr ',' ' ')"
fi
for shot in $shots; do
  printf x >> "docs/screenshots/$shot.png"
done
"""

    def make_repo(self) -> Repo:
        repo = Repo()
        repo.write("docs/screenshots/b.png", png(1600, 900))
        repo.write("scripts/capture.sh", self.CAPTURE)
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        repo.base = repo.commit("two shots")
        return repo

    def verdicts(self) -> dict:
        return {
            "reviewer": "model:test",
            "coverage": {"verdict": "pass", "note": "shows both features"},
            "images": {
                "docs/screenshots/a.png": {"checks": {c: "pass" for c in mvp.CAPTURE_CHECKS}, "note": "a"},
                "docs/screenshots/b.png": {"checks": {c: "pass" for c in mvp.CAPTURE_CHECKS}, "note": "b"},
                "media/icon-400.png": {"checks": {"LOOK-10": "pass"}, "note": "icon"},
            },
        }

    def retake(self, repo: Repo, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mvp.main(["--repo", str(repo.root), "capture", *args])
        return code, out.getvalue(), err.getvalue()

    def record(self, repo: Repo, verdicts: dict, *args: str) -> tuple[int, str, str]:
        verdicts_path = repo.root.parent / f"{repo.root.name}-verdicts.json"
        verdicts_path.write_text(json.dumps(verdicts))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mvp.main(["--repo", str(repo.root), "record", "--verdicts", str(verdicts_path), *args])
        return code, out.getvalue(), err.getvalue()

    def test_only_retake_with_current_proof_rewrites_selected_and_records_all(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        old_proof = json.loads((repo.root / mvp.PROOF).read_text())
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        old_b = (repo.root / "docs/screenshots/b.png").read_bytes()
        old_b_mtime = (repo.root / "docs/screenshots/b.png").stat().st_mtime_ns
        code, _, err = self.retake(repo, "--only", "docs/screenshots/a.png")
        self.assertEqual(code, 0, err)
        self.assertNotEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)
        self.assertEqual((repo.root / "docs/screenshots/b.png").read_bytes(), old_b)
        self.assertEqual((repo.root / "docs/screenshots/b.png").stat().st_mtime_ns, old_b_mtime)
        pending = json.loads(mvp.pending_path(repo.root).read_text())
        self.assertEqual(pending["input_digest"], mvp.digest(mvp.tree(repo.root)))
        self.assertEqual(pending["source_commit"], repo.git("rev-parse", "HEAD").strip())
        self.assertEqual(pending["digest_scheme"], mvp.DIGEST_SCHEME)
        self.assertEqual(pending["capture"]["only"], ["docs/screenshots/a.png"])
        self.assertEqual(
            [image["path"] for image in pending["images"]],
            ["docs/screenshots/a.png", "docs/screenshots/b.png", "media/icon-400.png"],
        )
        old_images = {image["path"]: image for image in old_proof["images"]}
        new_images = {image["path"]: image for image in pending["images"]}
        self.assertEqual(new_images["docs/screenshots/b.png"]["sha256"], old_images["docs/screenshots/b.png"]["sha256"])
        self.assertNotEqual(
            new_images["docs/screenshots/a.png"]["sha256"], old_images["docs/screenshots/a.png"]["sha256"]
        )

    def test_only_accepts_comma_separated_repeated_and_alias_names_and_dedupes(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        code, _, err = self.retake(repo, "--only", "a.png,b", "--only", "docs/screenshots/a.png")
        self.assertEqual(code, 0, err)
        pending = json.loads(mvp.pending_path(repo.root).read_text())
        self.assertEqual(pending["capture"]["only"], ["docs/screenshots/a.png", "docs/screenshots/b.png"])

    def test_only_empty_keeps_full_capture_behavior(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        old_b = (repo.root / "docs/screenshots/b.png").read_bytes()
        code, _, err = self.retake(repo, "--only", "")
        self.assertEqual(code, 0, err)
        self.assertNotEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)
        self.assertNotEqual((repo.root / "docs/screenshots/b.png").read_bytes(), old_b)
        pending = json.loads(mvp.pending_path(repo.root).read_text())
        self.assertNotIn("only", pending["capture"])

    def test_only_allowed_when_only_capture_source_changed_since_source_commit(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        repo.write("fabric/src/capture/java/Captures.java", "class Captures {}\n")
        repo.commit("capture harness")
        self.assertNotEqual(mvp.verify(repo.root), [])
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 0, err)
        pending = json.loads(mvp.pending_path(repo.root).read_text())
        self.assertEqual(pending["input_digest"], mvp.digest(mvp.tree(repo.root)))
        self.assertEqual(pending["source_commit"], repo.git("rev-parse", "HEAD").strip())

    def test_only_rejected_after_player_visible_change_since_source_commit(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        repo.write("src/main/Mod.java", "class Mod { int changed; }\n")
        repo.commit("code")
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("full capture", err)
        self.assertIn("player-visible", err)
        self.assertIn("src/main/Mod.java", err)
        self.assertEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)

    def test_only_rejects_unknown_icon_and_ambiguous_names(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        for args, text in [
            (("--only", "missing-shot"), "matches no gallery capture"),
            (("--only", "media/icon-400.png"), "icon"),
            (("--only", "icon-400.png"), "icon"),
            (("--only", "icon-400"), "icon"),
            (("--only", "a,,b"), "empty"),
        ]:
            code, _, err = self.retake(repo, *args)
            self.assertEqual(code, 1, args)
            self.assertIn(text, err, args)
        repo.write("docs/screenshots/dup.png", png(1600, 900))
        repo.write("media/dup.png", png(1600, 900))
        for name in ("dup", "dup.png"):
            code, _, err = self.retake(repo, "--only", name)
            self.assertEqual(code, 1, name)
            self.assertIn("ambiguous", err, name)

    def test_only_rejected_when_selected_shot_not_rewritten(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        repo.write("scripts/capture.sh", "#!/bin/sh\ntrue\n")
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("docs/screenshots/a.png", err)
        self.assertIn("did not rewrite", err)

    def test_only_rejected_when_non_selected_shot_differs_from_proof(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        original_b = (repo.root / "docs/screenshots/b.png").read_bytes()
        repo.write("docs/screenshots/b.png", png(1600, 900) + b"other")
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("docs/screenshots/b.png", err)
        self.assertIn("sha256", err)
        self.assertIn("before capture", err)
        self.assertEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)
        repo.write("docs/screenshots/b.png", original_b)
        repo.write(
            "scripts/capture.sh",
            "#!/bin/sh\nprintf x >> docs/screenshots/a.png\nprintf x >> docs/screenshots/b.png\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("docs/screenshots/b.png", err)
        self.assertIn("after capture", err)
        repo.write("docs/screenshots/b.png", original_b)
        repo.write(
            "scripts/capture.sh",
            "#!/bin/sh\nrm docs/screenshots/b.png\nprintf x >> docs/screenshots/a.png\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("docs/screenshots/b.png", err)
        self.assertIn("missing", err)

    def test_record_keep_unchanged_carries_untouched_verdicts_and_applies_new(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        old_proof = json.loads((repo.root / mvp.PROOF).read_text())
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 0, err)
        new_checks = {c: "pass" for c in mvp.CAPTURE_CHECKS}
        code, _, err = self.record(
            repo,
            {
                "reviewer": "person:reviewer",
                "coverage": {"verdict": "pass", "note": "coverage after retake"},
                "images": {"docs/screenshots/a.png": {"checks": new_checks, "note": "a after retake"}},
            },
            "--keep-unchanged",
        )
        self.assertEqual(code, 0, err)
        proof = json.loads((repo.root / mvp.PROOF).read_text())
        old_images = {image["path"]: image for image in old_proof["images"]}
        images = {image["path"]: image for image in proof["images"]}
        self.assertEqual(proof["review"]["reviewer"], "person:reviewer")
        self.assertEqual(proof["review"]["coverage"]["note"], "coverage after retake")
        self.assertEqual(images["docs/screenshots/a.png"]["checks"], new_checks)
        self.assertEqual(images["docs/screenshots/a.png"]["note"], "a after retake")
        self.assertEqual(images["docs/screenshots/a.png"]["sha256"], mvp.sha256(repo.root / "docs/screenshots/a.png"))
        for path in ("docs/screenshots/b.png", "media/icon-400.png"):
            self.assertEqual(images[path]["checks"], old_images[path]["checks"], path)
            self.assertEqual(images[path]["note"], old_images[path]["note"], path)
            self.assertEqual(images[path]["sha256"], old_images[path]["sha256"], path)
        self.assertEqual(mvp.verify(repo.root), [])
        repo.commit("subset proof")
        self.assertEqual(repo.check(), 0)

    def test_record_keep_unchanged_uses_a_new_verdict_when_supplied_for_unchanged_shot(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 0, err)
        code, _, err = self.record(
            repo,
            {
                "reviewer": "person:reviewer",
                "coverage": {"verdict": "pass", "note": "coverage"},
                "images": {
                    "docs/screenshots/a.png": {
                        "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
                        "note": "a retaken",
                    },
                    "docs/screenshots/b.png": {
                        "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
                        "note": "b re-reviewed",
                    },
                },
            },
            "--keep-unchanged",
        )
        self.assertEqual(code, 0, err)
        proof = json.loads((repo.root / mvp.PROOF).read_text())
        images = {image["path"]: image for image in proof["images"]}
        self.assertEqual(images["docs/screenshots/b.png"]["note"], "b re-reviewed")
        self.assertEqual(images["media/icon-400.png"]["note"], "icon")
        self.assertEqual(mvp.verify(repo.root), [])

    def test_record_without_keep_unchanged_still_requires_every_verdict(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 0, err)
        code, _, err = self.record(
            repo,
            {
                "reviewer": "model:test",
                "coverage": {"verdict": "pass", "note": "coverage"},
                "images": {
                    "docs/screenshots/a.png": {
                        "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
                        "note": "a retaken",
                    }
                },
            },
        )
        self.assertEqual(code, 1)
        self.assertIn("has no verdict", err)

    def test_only_rejects_forged_source_commit_whose_digest_does_not_match_proof(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        repo.write("src/main/Mod.java", "class Mod { int changed; }\n")
        head = repo.commit("code")
        proof_path = repo.root / mvp.PROOF
        proof = json.loads(proof_path.read_text())
        proof["source_commit"] = head
        proof_path.write_text(json.dumps(proof, indent=2) + "\n")
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("full capture", err)
        self.assertIn("input_digest", err)
        self.assertIn("source_commit", err)
        self.assertEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)

    def test_capture_source_only_matches_actual_capture_roots(self):
        cases = {
            "capture/harness.py": True,
            "src/capture/Harness.java": True,
            "fabric/src/capture/java/Captures.java": True,
            "src/main/java/com/example/src/capture/Render.java": False,
            "fabric/src/main/java/com/example/src/capture/Render.java": False,
            "assets/mod/src/capture/Render.java": False,
            "mod/assets/src/capture/Render.java": False,
        }
        for path, expected in cases.items():
            self.assertEqual(mvp.capture_source(path), expected, path)
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        repo.write("src/main/java/com/example/src/capture/Render.java", "class Render {}\n")
        repo.commit("nested capture name")
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("full capture", err)
        self.assertIn("Render.java", err)
        self.assertEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)

    def test_capture_rejects_script_that_moves_head(self):
        repo = self.make_repo()
        repo.write(
            "scripts/capture.sh",
            "#!/bin/sh\n"
            "git commit --allow-empty -qm moved\n"
            "printf x >> docs/screenshots/a.png\n"
            "printf x >> docs/screenshots/b.png\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo)
        self.assertEqual(code, 1)
        self.assertIn("moved HEAD", err)

    def test_capture_rejects_script_that_dirties_player_visible_file(self):
        repo = self.make_repo()
        repo.write(
            "scripts/capture.sh",
            "#!/bin/sh\n"
            "printf x >> docs/screenshots/a.png\n"
            "printf x >> docs/screenshots/b.png\n"
            "echo changed >> src/main/Mod.java\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo)
        self.assertEqual(code, 1)
        self.assertIn("player-visible", err)
        self.assertIn("src/main/Mod.java", err)

    def test_record_keep_unchanged_rejects_invalid_or_old_standard_proof(self):
        mutations = [
            ("standard", lambda proof: proof.update({"standard": "mod-look/0"}), "standard"),
            ("schema", lambda proof: proof.update({"schema": "mod-visual-proof/0"}), "schema"),
            ("digest_scheme", lambda proof: proof.update({"digest_scheme": 3}), "digest scheme"),
        ]
        for name, mutate, message in mutations:
            repo = self.make_repo()
            self.assertEqual(repo.prove(self.verdicts()), 0)
            code, _, err = self.retake(repo, "--only", "a")
            self.assertEqual(code, 0, err)
            proof_path = repo.root / mvp.PROOF
            proof = json.loads(proof_path.read_text())
            mutate(proof)
            proof_path.write_text(json.dumps(proof, indent=2) + "\n")
            code, _, err = self.record(
                repo,
                {
                    "reviewer": "model:test",
                    "coverage": {"verdict": "pass", "note": "coverage"},
                    "images": {
                        "docs/screenshots/a.png": {
                            "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
                            "note": "a retaken",
                        }
                    },
                },
                "--keep-unchanged",
            )
            self.assertEqual(code, 1, name)
            self.assertIn(message, err, name)

    def test_record_keep_unchanged_rejects_prior_verdict_with_failed_check_or_empty_note(self):
        cases = [
            (
                "b failed check",
                "docs/screenshots/b.png",
                lambda item: item["checks"].update({"LOOK-1": "fail"}),
                "LOOK-1",
            ),
            (
                "b empty note",
                "docs/screenshots/b.png",
                lambda item: item.update({"note": "  "}),
                "review note is empty",
            ),
            (
                "icon failed check",
                "media/icon-400.png",
                lambda item: item["checks"].update({"LOOK-10": "fail"}),
                "LOOK-10",
            ),
            (
                "icon empty note",
                "media/icon-400.png",
                lambda item: item.update({"note": ""}),
                "review note is empty",
            ),
        ]
        for name, path, mutate, message in cases:
            repo = self.make_repo()
            self.assertEqual(repo.prove(self.verdicts()), 0)
            code, _, err = self.retake(repo, "--only", "a")
            self.assertEqual(code, 0, err)
            proof_path = repo.root / mvp.PROOF
            proof = json.loads(proof_path.read_text())
            image = next(item for item in proof["images"] if item["path"] == path)
            mutate(image)
            proof_path.write_text(json.dumps(proof, indent=2) + "\n")
            code, _, err = self.record(
                repo,
                {
                    "reviewer": "model:test",
                    "coverage": {"verdict": "pass", "note": "coverage"},
                    "images": {
                        "docs/screenshots/a.png": {
                            "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
                            "note": "a retaken",
                        }
                    },
                },
                "--keep-unchanged",
            )
            self.assertEqual(code, 1, name)
            self.assertIn(message, err, name)

    def test_only_requires_proof_matching_gallery_before_capture(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        repo.write("docs/screenshots/extra.png", png(1600, 900))
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("extra.png", err)
        self.assertIn("gallery images missing", err)
        (repo.root / "docs/screenshots/extra.png").unlink()
        proof_path = repo.root / mvp.PROOF
        proof = json.loads(proof_path.read_text())
        proof["images"] = [item for item in proof["images"] if item["path"] != "docs/screenshots/b.png"]
        proof_path.write_text(json.dumps(proof, indent=2) + "\n")
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("docs/screenshots/b.png", err)
        self.assertIn("gallery images missing", err)
        self.assertEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)

    def test_only_rejects_non_selected_prior_verdict_failure_before_capture(self):
        cases = [
            (
                "b failed check",
                "docs/screenshots/b.png",
                lambda item: item["checks"].update({"LOOK-1": "fail"}),
                "LOOK-1",
            ),
            (
                "b empty note",
                "docs/screenshots/b.png",
                lambda item: item.update({"note": ""}),
                "empty review note",
            ),
            (
                "icon failed check",
                "media/icon-400.png",
                lambda item: item["checks"].update({"LOOK-10": "fail"}),
                "LOOK-10",
            ),
            (
                "icon empty note",
                "media/icon-400.png",
                lambda item: item.update({"note": "  "}),
                "empty review note",
            ),
        ]
        for name, path, mutate, message in cases:
            repo = self.make_repo()
            self.assertEqual(repo.prove(self.verdicts()), 0)
            proof_path = repo.root / mvp.PROOF
            proof = json.loads(proof_path.read_text())
            image = next(item for item in proof["images"] if item["path"] == path)
            mutate(image)
            proof_path.write_text(json.dumps(proof, indent=2) + "\n")
            old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
            code, _, err = self.retake(repo, "--only", "a")
            self.assertEqual(code, 1, name)
            self.assertIn(message, err, name)
            self.assertEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)

    def test_only_rejects_icon_modified_during_capture(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        repo.write(
            "scripts/capture.sh",
            "#!/bin/sh\nprintf x >> docs/screenshots/a.png\nprintf x >> media/icon-400.png\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 1)
        self.assertIn("media/icon-400.png", err)
        self.assertIn("after capture", err)
        self.assertIn("sha256", err)

    def test_record_rejects_malformed_capture_only_in_pending(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        pending = repo.root.parent / f"{repo.root.name}-only-pending.json"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mvp.main(["--repo", str(repo.root), "capture", "--only", "a", "--out", str(pending)])
        self.assertEqual(code, 0, err.getvalue())
        valid = json.loads(pending.read_text())
        verdicts_path = repo.root.parent / f"{repo.root.name}-verdicts.json"
        verdicts_path.write_text(json.dumps(self.verdicts()))
        bad_values = (
            "docs/screenshots/a.png",
            None,
            [1],
            {"path": "docs/screenshots/a.png"},
            [],
            [""],
            ["media/icon-400.png"],
            ["docs/screenshots/missing.png"],
            ["docs/screenshots/a.png", "media/icon-400.png"],
        )
        for bad in bad_values:
            malformed = json.loads(json.dumps(valid))
            malformed["capture"]["only"] = bad
            pending.write_text(json.dumps(malformed))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = mvp.main(
                    ["--repo", str(repo.root), "record", "--pending", str(pending), "--verdicts", str(verdicts_path)]
                )
            self.assertEqual(code, 1, bad)
            self.assertIn("capture.only", err.getvalue(), bad)
            self.assertNotIn("Traceback", out.getvalue() + err.getvalue(), bad)

    def test_capture_rejects_script_that_stages_rename_of_visible_file(self):
        repo = self.make_repo()
        repo.write(
            "scripts/capture.sh",
            "#!/bin/sh\n"
            "git mv src/main/Mod.java docs/Mod.java\n"
            "printf x >> docs/screenshots/a.png\n"
            "printf x >> docs/screenshots/b.png\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo)
        self.assertEqual(code, 1)
        self.assertIn("player-visible", err)
        self.assertIn("src/main/Mod.java", err)

    def test_capture_rejects_script_that_changes_head_ref(self):
        repo = self.make_repo()
        repo.write(
            "scripts/capture.sh",
            "#!/bin/sh\n"
            "git checkout -qb moved-head\n"
            "printf x >> docs/screenshots/a.png\n"
            "printf x >> docs/screenshots/b.png\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        code, _, err = self.retake(repo)
        self.assertEqual(code, 1)
        self.assertIn("HEAD", err)
        self.assertIn("refs/heads/main", err)
        self.assertIn("refs/heads/moved-head", err)

    def test_capture_rejects_proof_modified_or_deleted_during_capture(self):
        for action in ("printf x >> .visual-proof.json\n", "rm .visual-proof.json\n"):
            repo = self.make_repo()
            self.assertEqual(repo.prove(self.verdicts()), 0)
            repo.write(
                "scripts/capture.sh",
                f"#!/bin/sh\n{action}printf x >> docs/screenshots/a.png\nprintf x >> docs/screenshots/b.png\n",
            )
            os.chmod(repo.root / "scripts/capture.sh", 0o755)
            code, _, err = self.retake(repo)
            self.assertEqual(code, 1, action)
            self.assertIn("modified or deleted", err, action)
            self.assertIn(".visual-proof.json", err, action)

    def test_record_keep_unchanged_requires_current_old_proof_and_matching_gallery(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 0, err)
        proof_path = repo.root / mvp.PROOF
        original = json.loads(proof_path.read_text())
        stale = {**original, "input_digest": "0" * 64}
        proof_path.write_text(json.dumps(stale, indent=2) + "\n")
        code, _, err = self.record(
            repo,
            {
                "reviewer": "model:test",
                "coverage": {"verdict": "pass", "note": "coverage"},
                "images": {
                    "docs/screenshots/a.png": {
                        "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
                        "note": "a retaken",
                    }
                },
            },
            "--keep-unchanged",
        )
        self.assertEqual(code, 1)
        self.assertIn("full capture", err)
        self.assertIn("input_digest", err)
        extra = json.loads(json.dumps(original))
        extra["images"].append(
            {"path": "docs/screenshots/extra.png", "sha256": "0" * 64, "checks": {}, "note": "extra"}
        )
        proof_path.write_text(json.dumps(extra, indent=2) + "\n")
        code, _, err = self.record(
            repo,
            {
                "reviewer": "model:test",
                "coverage": {"verdict": "pass", "note": "coverage"},
                "images": {
                    "docs/screenshots/a.png": {
                        "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
                        "note": "a retaken",
                    }
                },
            },
            "--keep-unchanged",
        )
        self.assertEqual(code, 1)
        self.assertIn("full capture", err)
        self.assertIn("extra.png", err)
        self.assertIn("images missing from the gallery", err)

    def test_record_failed_verification_preserves_proof_and_pending(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 0, err)
        pending = mvp.pending_path(repo.root)
        proof_before = (repo.root / mvp.PROOF).read_bytes()
        pending_before = pending.read_bytes()
        bad_checks = {c: "pass" for c in mvp.CAPTURE_CHECKS}
        bad_checks["LOOK-5"] = "fail"
        code, out, err = self.record(
            repo,
            {
                "reviewer": "model:test",
                "coverage": {"verdict": "pass", "note": "coverage"},
                "images": {"docs/screenshots/a.png": {"checks": bad_checks, "note": "a retaken"}},
            },
            "--keep-unchanged",
        )
        self.assertEqual(code, 1)
        self.assertIn("LOOK-5", out + err)
        self.assertEqual((repo.root / mvp.PROOF).read_bytes(), proof_before)
        self.assertTrue(pending.is_file())
        self.assertEqual(pending.read_bytes(), pending_before)

    def test_only_preflights_png_dimensions_of_untouched_images(self):
        cases = [
            ("docs/screenshots/b.png", b"not a png", "not a PNG"),
            ("docs/screenshots/b.png", png(800, 600), "under 1280"),
            ("media/icon-400.png", png(200, 200), "expected 400x400"),
            ("media/icon-400.png", b"not a png", "not a PNG"),
        ]
        for path, data, message in cases:
            repo = self.make_repo()
            self.assertEqual(repo.prove(self.verdicts()), 0)
            image_path = repo.root / path
            image_path.write_bytes(data)
            proof_path = repo.root / mvp.PROOF
            proof = json.loads(proof_path.read_text())
            image = next(item for item in proof["images"] if item["path"] == path)
            image["sha256"] = mvp.sha256(image_path)
            proof_path.write_text(json.dumps(proof, indent=2) + "\n")
            old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
            code, _, err = self.retake(repo, "--only", "a")
            self.assertEqual(code, 1, message)
            self.assertIn(message, err)
            self.assertEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)

    def test_only_rejects_selected_shot_with_duplicate_stem(self):
        repo = Repo()
        repo.write("docs/screenshots/dup.png", png(1600, 900))
        repo.write("media/dup.png", png(1600, 900))
        repo.write(
            "scripts/capture.sh",
            '#!/bin/sh\nif [ -z "${CAPTURE_ONLY:-}" ]; then\n'
            "  for f in docs/screenshots/a.png docs/screenshots/dup.png media/dup.png; do\n"
            '    printf x >> "$f"\n'
            "  done\n"
            "else\n"
            '  case ",$CAPTURE_ONLY," in\n'
            "    *,a,*) printf x >> docs/screenshots/a.png ;;\n"
            "    *,dup,*) printf x >> docs/screenshots/dup.png ;;\n"
            "  esac\n"
            "fi\n",
        )
        os.chmod(repo.root / "scripts/capture.sh", 0o755)
        repo.base = repo.commit("duplicate stems")
        verdicts = self.verdicts()
        verdicts["images"]["docs/screenshots/dup.png"] = {
            "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
            "note": "dup in docs",
        }
        verdicts["images"]["media/dup.png"] = {
            "checks": {c: "pass" for c in mvp.CAPTURE_CHECKS},
            "note": "dup in media",
        }
        self.assertEqual(repo.prove(verdicts), 0)
        before = (repo.root / "docs/screenshots/dup.png").read_bytes()
        code, _, err = self.retake(repo, "--only", "docs/screenshots/dup.png")
        self.assertEqual(code, 1)
        self.assertIn("duplicate stem", err)
        self.assertIn("CAPTURE_ONLY", err)
        self.assertIn("full capture", err)
        self.assertEqual((repo.root / "docs/screenshots/dup.png").read_bytes(), before)

    def test_capture_clears_ambient_capture_only_when_not_using_only(self):
        repo = self.make_repo()
        old_a = (repo.root / "docs/screenshots/a.png").read_bytes()
        old_b = (repo.root / "docs/screenshots/b.png").read_bytes()
        with mock.patch.dict(os.environ, {"CAPTURE_ONLY": "a"}):
            code, _, err = self.retake(repo)
        self.assertEqual(code, 0, err)
        self.assertNotEqual((repo.root / "docs/screenshots/a.png").read_bytes(), old_a)
        self.assertNotEqual((repo.root / "docs/screenshots/b.png").read_bytes(), old_b)
        pending = json.loads(mvp.pending_path(repo.root).read_text())
        self.assertNotIn("only", pending["capture"])

    def test_only_resolves_shot_names_once(self):
        repo = self.make_repo()
        self.assertEqual(repo.prove(self.verdicts()), 0)
        with mock.patch.object(mvp, "resolve_only", wraps=mvp.resolve_only) as spy:
            code, _, err = self.retake(repo, "--only", "a")
        self.assertEqual(code, 0, err)
        self.assertEqual(spy.call_count, 1)


if __name__ == "__main__":
    unittest.main()
