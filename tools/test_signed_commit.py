"""Exercise local signing and leases with real Git repositories."""

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import signed_commit


class SignedCommitTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.root / "checkout"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "core.hooksPath", os.devnull)

    def git(self, *args):
        return signed_commit.git(self.repo, *args)

    def test_signs_with_the_gmail_identity_and_removes_the_private_key(self):
        key = self.root / "fixture-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
        allowed = self.root / "allowed_signers"
        allowed.write_text(f"cjberragan@gmail.com {key.with_suffix('.pub').read_text()}")
        (self.repo / "file.txt").write_text("commit content\n")
        self.git("add", "file.txt")
        with (
            mock.patch.dict(
                os.environ,
                {
                    "GIT_AUTHOR_NAME": "Runner",
                    "GIT_AUTHOR_EMAIL": "runner@example.test",
                    "GIT_COMMITTER_NAME": "Runner",
                    "GIT_COMMITTER_EMAIL": "runner@example.test",
                },
            ),
            signed_commit.signing_key(key.read_text().rstrip("\n")) as loaded,
        ):
            self.assertEqual(stat.S_IMODE(loaded.stat().st_mode), 0o600)
            oid = signed_commit.commit(self.repo, "Signed update\n", loaded)
        self.assertFalse(loaded.exists())
        self.assertFalse(loaded.parent.exists())
        self.assertEqual(oid, self.git("rev-parse", "HEAD"))
        self.assertEqual(
            self.git("log", "-1", "--format=%an <%ae>%n%cn <%ce>"),
            "cjber <cjberragan@gmail.com>\ncjber <cjberragan@gmail.com>",
        )
        config = ("-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={allowed}")
        self.git(*config, "verify-commit", oid)
        self.assertEqual(self.git(*config, "log", "-1", "--format=%G?"), "G")

    def test_key_is_removed_if_signing_fails(self):
        with self.assertRaisesRegex(signed_commit.SignedCommitError, "signing failed"):
            with signed_commit.signing_key("test key") as loaded:
                raise signed_commit.SignedCommitError("signing failed")
        self.assertFalse(loaded.exists())

    def test_remote_rejection_is_not_a_lease_rejection(self):
        reason = "remote rejected a workflow update"
        with mock.patch.object(signed_commit, "remote_git", side_effect=signed_commit.SignedCommitError(reason)):
            with self.assertRaisesRegex(signed_commit.SignedCommitError, reason) as rejected:
                signed_commit.push(self.repo, "cjber/test", "oid", "sync", "expected")
        self.assertNotIsInstance(rejected.exception, signed_commit.LeaseRejected)

    def test_push_creates_branch_and_checks_the_observed_head(self):
        remote = self.root / "remote.git"
        self.git("init", "--bare", "-q", str(remote))

        def make_commit(message):
            self.git(
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.test",
                "commit",
                "--no-gpg-sign",
                "--allow-empty",
                "-m",
                message,
            )
            return self.git("rev-parse", "HEAD")

        def push(oid, expected):
            signed_commit.push(self.repo, "cjber/test", oid, "sync", expected, remote_url=remote.as_uri())

        def head():
            return signed_commit.remote_head(self.repo, "cjber/test", "sync", remote_url=remote.as_uri())

        initial = make_commit("Initial")
        first = make_commit("First sync")
        self.assertEqual(head(), "")
        push(first, "")
        self.assertEqual(head(), first)
        self.git("checkout", "--detach", initial)
        rebuilt = make_commit("Rebuilt sync")
        push(rebuilt, first)
        self.assertEqual(head(), rebuilt)
        for stale in (first, ""):
            with self.subTest(stale=stale), self.assertRaisesRegex(signed_commit.LeaseRejected, "stale info"):
                push(initial, stale)
            self.assertEqual(head(), rebuilt)


if __name__ == "__main__":
    unittest.main()
