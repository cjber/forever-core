import contextlib
import io
import json
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mod_visual_proof as mvp


def png(width: int, height: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"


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
        ]:
            self.assertTrue(mvp.not_visible(path), path)

    def test_code_assets_lang_build_and_store_copy_are_visible(self):
        for path in [
            "src/main/java/Mod.java",
            "src/main/resources/assets/m/lang/en_us.json",
            "Mod/Localization/en-US.hjson",
            "Mod/i18n/default.json",
            "build.gradle",
            "gradle.properties",
            "Mod/build.txt",
            "docs/store.md",
            "docs/store.json",
        ]:
            self.assertFalse(mvp.not_visible(path), path)


class CheckTest(unittest.TestCase):
    def test_a_change_no_player_sees_needs_no_proof(self):
        repo = Repo()
        repo.write("README.md", "# Mod, better words\n")
        repo.write(".github/workflows/ci.yml", "name: CI\n")
        repo.commit("docs")
        self.assertEqual(repo.check(), 0)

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

    def test_reviewer_must_be_named(self):
        repo = Repo()
        verdicts = {**VERDICTS, "reviewer": "someone"}
        self.assertEqual(repo.prove(verdicts), 1)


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
