"""Sign automation commits locally and publish them with an explicit branch lease."""

import base64
import os
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

AUTHOR_NAME = "cjber"
AUTHOR_EMAIL = "cjberragan@gmail.com"


class SignedCommitError(RuntimeError):
    """A signing or publishing operation failed."""


@contextmanager
def signing_key() -> Iterator[Path]:
    key = os.environ.get("SYNC_SIGNING_KEY", "").strip()
    if not key:
        raise SignedCommitError("CONSUMER_SYNC_SIGNING_KEY is not set (SYNC_SIGNING_KEY).")
    with tempfile.TemporaryDirectory(prefix="forever-signing-") as directory:
        path = Path(directory) / "signing_key"
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
            handle.write(key + "\n")
        yield path


def git(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    child_env = dict(os.environ if env is None else env)
    child_env.pop("SYNC_SIGNING_KEY", None)
    result = subprocess.run(["git", *args], cwd=root, env=child_env, capture_output=True, text=True, check=False)
    if result.returncode:
        raise SignedCommitError((result.stderr or result.stdout).strip())
    return result.stdout.strip()


def commit(root: Path, message: str, key_path: Path) -> str:
    env = os.environ | {
        "GIT_AUTHOR_NAME": AUTHOR_NAME,
        "GIT_AUTHOR_EMAIL": AUTHOR_EMAIL,
        "GIT_COMMITTER_NAME": AUTHOR_NAME,
        "GIT_COMMITTER_EMAIL": AUTHOR_EMAIL,
    }
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as handle:
        handle.write(message)
        handle.flush()
        git(
            root,
            "-c",
            f"user.name={AUTHOR_NAME}",
            "-c",
            f"user.email={AUTHOR_EMAIL}",
            "-c",
            "gpg.format=ssh",
            "-c",
            f"user.signingkey={key_path}",
            "-c",
            "commit.gpgsign=true",
            "commit",
            "-S",
            "-F",
            handle.name,
            env=env,
        )
    return git(root, "rev-parse", "HEAD")


def remote_git(root: Path, repo: str, command: str, args: list[str], remote_url: str | None) -> str:
    if remote_url is not None:
        return git(root, command, remote_url, *args)
    token = os.environ.get("GH_TOKEN")
    if not token:
        raise SignedCommitError("CONSUMER_SYNC_TOKEN is not set (GH_TOKEN).")
    credentials = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = os.environ | {
        "SYNC_GIT_AUTH_HEADER": f"Authorization: Basic {credentials}",
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        return git(
            root,
            "--config-env=http.https://github.com/.extraheader=SYNC_GIT_AUTH_HEADER",
            command,
            f"https://github.com/{repo}.git",
            *args,
            env=env,
        )
    except SignedCommitError as error:
        detail = str(error).replace(credentials, "[redacted]").replace(token, "[redacted]")
        raise SignedCommitError(detail) from None


def remote_head(root: Path, repo: str, branch: str, *, remote_url: str | None = None) -> str:
    """Read the remote branch or return an empty lease for an absent branch."""
    ref = f"refs/heads/{branch}"
    result = remote_git(root, repo, "ls-remote", [ref], remote_url)
    for line in result.splitlines():
        oid, _, name = line.partition("\t")
        if name == ref:
            return oid
    return ""


def push(
    root: Path, repo_full_name: str, sha: str, branch: str, expected: str | None, *, remote_url: str | None = None
) -> None:
    ref = f"refs/heads/{branch}"
    args = [f"{sha}:{ref}"]
    if expected is not None:
        args.append(f"--force-with-lease={ref}:{expected}")
    remote_git(root, repo_full_name, "push", args, remote_url)
