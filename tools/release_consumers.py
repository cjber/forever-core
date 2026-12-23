"""Release every consumer whose newest CHANGELOG.md entry came from the ForeverCore sync.

Every consumer's release zip carries its own copy of the pinned ForeverCore, so all of the addons' latest releases must
ship the same core: a core release has to re-release every consumer. `tools/sync_consumer_prs.py` moves each
consumer's pin to the new core release, rewrites its bundle and, when its latest released tag bundles a different core
than that pin and has no pending fragments, adds a release entry to `CHANGELOG.md` carrying the
`<!-- forever-core-sync -->` marker above a marked entry whose own tag is already released. This script, run every 20
minutes by `.github/workflows/release-consumers.yml`, reads each consumer's `main` and dispatches that consumer's own
`release.yml` for the marked entry once all of these hold:

- the stores are not held (`store-hold.json` on ForeverCore's main, which each `release.yml` also checks);
- the newest `## [X.Y.Z]` entry carries the marker, so it is the sync's, not a hand-written release;
- no pending fragments sit in `changes/`: notes merged after the sync PR opened are that addon's
  own release notes, and this release would ship them under a maintenance line;
- the pending changes are not only the sync's own `changes/forever-core-sync.md` fragment: a release whose only
  change is the ForeverCore pin waits for the addon's next player-facing release (CurseForge Fair Play);
- the tag `vX.Y.Z` does not exist yet;
- no `release.yml` run is queued or in progress;
- no `release.yml` run for `main`'s head already finished with a failure, which the cron would otherwise dispatch
  again every 20 minutes forever;
- the `ci.yml` push run on `main`'s head concluded success, which is the release's own gate;
- the commit's build passed its pre-release checks: its newest `headless-smoke` commit status is `success`, or its
  committed `.visual-proof.json` verifies against its files with passing in-game checks, the same evidence
  `release.yml`'s `release_check` accepts. Either one records that the build passed with no Lua errors in the addon's
  folders. A commit with neither is reported as waiting and retried by the next run, never as failed, so a release
  waits for the smoke instead of turning the job red.

A run dispatches one consumer at most, because any two CurseForge uploads are at least 2 hours apart across the whole
account, every game together (the cjber/mods `## Store safety` rule). It dispatches none unless both of these hold,
and a read they need that fails is an error that dispatches nothing:

- the newest CurseForge file of every project the account owns is at least 2 hours old
  (`forever_tools.release_check.spacing_refusal`, `CURSEFORGE_CORE_API_KEY`);
- no `release.yml` run of any consumer or of ForeverCore is queued or running, or finished under 2 hours ago, since the
  Core API may not list what it uploaded yet.

The consumers that were ready but not dispatched are reported as waiting, and a later run takes the next one.

The consumers are discovered the same way `tools/sync_consumer_prs.py` discovers them, so a new addon needs no edit
here. The run dispatches only, never tags or writes, so it is idempotent and safe on a 20-minute schedule: a consumer
whose release is queued, running or published is reported as waiting, and one whose release already failed at main's
head is reported as failed and turns the job red, so the cron does not retry that failure every 20 minutes. `main`'s
head is read first and the changelog at that exact commit, then the same commit is dispatched, so a merge landing
mid-run cannot release notes it does not carry. The release runs are read after the CurseForge files, immediately
before the dispatch, so a release that started since the plan makes it wait instead of starting beside it.

    python3 tools/release_consumers.py

Set `GH_TOKEN` to the `CONSUMER_SYNC_TOKEN` secret, a fine-grained PAT with Contents, Pull requests, Workflows and
Actions write on the consumer repositories (Actions write is what dispatches their `release.yml`).
Without a token the script exits 0, so the workflow
stays green until the owner adds the secret.
"""

import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

# Run as a script, nothing has put the addon skill pack's tooling on the path yet.
TOOLING = Path(__file__).resolve().parent.parent / ".agents/skills/wow-forever-addon/tooling"
sys.path.insert(0, str(TOOLING))

from forever_tools import release_check, visual_proof  # noqa: E402
from sync_consumer_prs import (  # noqa: E402
    CORE_REPO,
    OWNER,
    SyncError,
    api_json,
    consumer_repos,
    discover_tooling_repos,
    gh,
    unreleased_notes,
)

MARKER = "<!-- forever-core-sync -->"
CHANGELOG = "CHANGELOG.md"
SYNC_FRAGMENT = "forever-core-sync.md"
RELEASE_WORKFLOW = "release.yml"
CI_WORKFLOW = "ci.yml"
# The one CI job `release.yml` waives under `skip_visual_proof`, since a sync merge's proof is bound to the PR head.
VISUAL_PROOF_JOB = "visual-proof"
# The commit status that records a commit's pre-release checks, posted ahead of a release.
SMOKE_CONTEXT = "headless-smoke"
HEADING = re.compile(r"^## \[(?P<version>\d+\.\d+\.\d+)\][^\r\n]*$", re.MULTILINE)


class DispatchForbidden(SyncError):
    """The token may not run the consumer's release workflow."""


@dataclass(frozen=True)
class Decision:
    """What one consumer's state says: release `version` at `commit`, wait and say why, or fail its `release.yml`."""

    version: str | None = None
    commit: str | None = None
    reason: str = ""
    failed: bool = False
    skip_visual_proof: bool = False

    @property
    def release(self) -> bool:
        """Whether this consumer's release should be dispatched now."""
        return self.version is not None and self.commit is not None


def version_key(version: str) -> tuple[int, int, int]:
    """A `X.Y.Z` version as numbers, so 1.10.0 is newer than 1.9.0."""
    return tuple(int(part) for part in version.split("."))


def newest_entry(text: str) -> tuple[str, str] | None:
    """The newest `## [X.Y.Z]` entry's version and body, or None when the changelog has no release."""
    matches = list(HEADING.finditer(text))
    if not matches:
        return None
    newest = max(matches, key=lambda match: version_key(match["version"]))
    following = re.search(r"^## ", text[newest.end() :], re.MULTILINE)
    end = newest.end() + following.start() if following else len(text)
    return newest["version"], text[newest.end() : end]


def ci_state(runs: dict, sha: str) -> str:
    """Full CI's state for `sha` on main, as `completed/success`, a running status, or `none` with no run yet."""
    matching = [
        run for run in runs.get("workflow_runs", []) if run.get("head_branch") == "main" and run.get("head_sha") == sha
    ]
    if not matching:
        return "none"
    newest = max(matching, key=lambda run: run.get("run_started_at") or "")
    if newest.get("status") != "completed":
        return newest.get("status") or "unknown"
    return f"completed/{newest.get('conclusion') or 'unknown'}"


def has_pending_release(runs: dict) -> bool:
    """Whether a release run is queued or in progress, so a second dispatch would only duplicate it."""
    return any(run.get("status") != "completed" for run in runs.get("workflow_runs", []))


def has_failed_release(runs: dict, sha: str) -> bool:
    """Whether `sha` has no successful `release.yml` run and its newest finished one did not succeed.

    A 20-minute cron would otherwise dispatch the same failing release again and again, forever, so a failure at the
    head commit is the maintainer's to fix and dispatch by hand. A single success settles it: a released sha usually
    also carries a failed `workflow_dispatch` duplicate of its tag push, and a cancelled run, so the newest run alone
    would report a shipped release as failed. Any success, then a failure rerun to success, clears it. A release tags
    its commit before the packager uploads, so this is read before the tag: a tag left by a failed upload is not a
    published release.
    """
    finished = [
        run for run in runs.get("workflow_runs", []) if run.get("head_sha") == sha and run.get("status") == "completed"
    ]
    if not finished:
        return False
    if any(run.get("conclusion") == "success" for run in finished):
        return False
    newest = max(finished, key=lambda run: run.get("run_started_at") or "")
    return newest.get("conclusion") != "success"


def decide(
    changelog: str | None,
    head: str | None,
    tag_exists: bool,
    release_pending: bool,
    ci_state: str,
    release_failed: bool = False,
    smoke: str = "success",
    changes_pending: bool = False,
    sync_only: bool = False,
) -> Decision:
    """The release decision for one consumer, from what main holds and what its workflows report.

    Pure, so the whole rule is unit-tested without the network: only a marked newest entry with no notes under
    `## [Unreleased]`, whose tag is missing, whose release is idle, whose head has no failed release run, whose full
    CI on main's head passed and whose head carries a green `headless-smoke` status or a verified visual proof
    (`smoke="proof"`) is dispatched. A missing smoke is a reason to wait and try again, never a failure.
    """
    if changelog is None:
        return Decision(reason="main has no CHANGELOG.md")
    entry = newest_entry(changelog)
    if entry is None:
        return Decision(reason="CHANGELOG.md has no release entry")
    version, body = entry
    if MARKER not in body:
        return Decision(reason=f"the newest entry, v{version}, is not a ForeverCore sync")
    if (unreleased_notes(changelog) or "").strip():
        # The addon's own next release carries those notes; this one would publish them under a maintenance line.
        return Decision(reason=f"unreleased notes sit above v{version}; its own release ships them")
    if changes_pending and sync_only:
        return Decision(
            reason=f"only the ForeverCore pin changed since v{version}; it waits for the addon's next release"
        )
    if changes_pending:
        return Decision(reason=f"change notes in changes/ sit above v{version}; its own release ships them")
    if release_pending:
        return Decision(reason=f"{RELEASE_WORKFLOW} is queued or running")
    if release_failed and head is not None:
        # Before the tag: a release tags its commit before it uploads, so a failed upload leaves a tag behind.
        return Decision(
            reason=f"{RELEASE_WORKFLOW} failed at {head[:7]}; fix it and dispatch by hand",
            failed=True,
        )
    if tag_exists:
        return Decision(reason=f"v{version} is already released")
    if head is None:
        return Decision(reason="main has no head commit")
    if ci_state != "completed/success":
        return Decision(reason=f"{CI_WORKFLOW} on main's head {head[:7]} is {ci_state}")
    if smoke not in ("success", "proof"):
        return Decision(reason=f"waiting for {SMOKE_CONTEXT} on {head[:7]}, which is {smoke}")
    return Decision(version, head, f"releases v{version} at {head}")


def read_file(repo: str, path: str, ref: str) -> str | None:
    """`path` at `ref` as text, or None when the repository has no such file there."""
    result = gh(
        "api",
        f"repos/{OWNER}/{repo}/contents/{path}?ref={ref}",
        "-H",
        "Accept: application/vnd.github.raw",
        check=False,
    )
    if result.returncode == 0:
        return result.stdout
    detail = (result.stderr or result.stdout).strip()
    if "404" in detail or "Not Found" in detail:
        return None
    raise SyncError(f"could not read {repo}'s {path}: {detail}")


def read_changelog(repo: str, ref: str) -> str | None:
    """CHANGELOG.md at `ref` as text, or None when the repository has none there."""
    return read_file(repo, CHANGELOG, ref)


def change_fragments(repo: str, ref: str) -> list[str]:
    """The names of the markdown fragments in `changes/` at `ref`."""
    result = gh("api", f"repos/{OWNER}/{repo}/contents/changes?ref={ref}", check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if "404" in detail or "Not Found" in detail:
            return []
        raise SyncError(f"could not read {repo}'s changes/: {detail}")
    try:
        entries = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise SyncError(f"could not read {repo}'s changes/: invalid response") from error
    return [
        str(entry["name"])
        for entry in entries
        if isinstance(entry, dict) and entry.get("type") == "file" and str(entry.get("name", "")).endswith(".md")
    ]


def tag_exists(repo: str, tag: str) -> bool:
    """Whether the consumer already has `tag`; an API failure other than 404 is a SyncError."""
    result = gh("api", f"repos/{OWNER}/{repo}/git/ref/tags/{tag}", "--silent", check=False)
    if result.returncode == 0:
        return True
    detail = (result.stderr or result.stdout).strip()
    if "404" in detail or "Not Found" in detail:
        return False
    raise SyncError(f"could not check {tag} in {repo}: {detail}")


def release_runs(repo: str) -> dict:
    """The consumer's recent `release.yml` runs, newest first."""
    return api_json(f"repos/{OWNER}/{repo}/actions/workflows/{RELEASE_WORKFLOW}/runs?per_page=20")


def main_head(repo: str) -> str:
    """The full SHA of the consumer's `main` head."""
    return str(api_json(f"repos/{OWNER}/{repo}/commits/main")["sha"])


def ci_runs(repo: str, sha: str) -> dict:
    """The `ci.yml` push runs for `sha`, which `release.yml` checks before it publishes."""
    return api_json(f"repos/{OWNER}/{repo}/actions/workflows/{CI_WORKFLOW}/runs?head_sha={sha}&event=push&per_page=100")


def ci_jobs(repo: str, run_id: int) -> dict:
    """The jobs of one `ci.yml` run, which say whether only the visual-proof job failed."""
    return api_json(f"repos/{OWNER}/{repo}/actions/runs/{run_id}/jobs?per_page=100")


def only_visual_proof_failed(repo: str, runs: dict, sha: str) -> bool:
    """Whether `sha`'s newest main CI run failed only on `VISUAL_PROOF_JOB`, the failure `release.yml` waives."""
    matching = [
        run for run in runs.get("workflow_runs", []) if run.get("head_branch") == "main" and run.get("head_sha") == sha
    ]
    if not matching:
        return False
    newest = max(matching, key=lambda run: run.get("run_started_at") or "")
    if newest.get("conclusion") != "failure":
        return False
    run_id = newest.get("id")
    if not isinstance(run_id, int):
        return False
    try:
        jobs = ci_jobs(repo, run_id).get("jobs")
    except (AttributeError, json.JSONDecodeError, KeyError, TypeError):
        return False
    if not isinstance(jobs, list):
        return False
    if any(not isinstance(job, dict) or job.get("status") != "completed" for job in jobs):
        return False
    failed = release_check.failed_jobs(jobs)
    return bool(failed) and all(name == VISUAL_PROOF_JOB for name in failed)


def smoke_status(repo: str, sha: str) -> str:
    """The state of the newest `headless-smoke` status on `sha`, or `missing` before any smoke has posted one.

    A release waits for it rather than failing, so a commit that has not been checked yet is simply not released this
    run.
    """
    statuses = api_json(f"repos/{OWNER}/{repo}/commits/{sha}/statuses")
    for status in statuses:
        if status.get("context") == SMOKE_CONTEXT:
            return str(status.get("state") or "unknown")
    return "missing"


# The vendored modules `release_check` runs to judge a proof: itself and everything it imports from `forever_tools`.
PROOF_GATE = ("release_check.py", "visual_proof.py", "pkgmeta.py", "toc.py")


def proof_covers(repo: str, sha: str) -> bool:
    """Whether `sha`'s committed `.visual-proof.json` stands in for its headless smoke, as `release_check` decides.

    The proof is bound to the commit's file contents, so the check runs over the commit's own tree: its tarball,
    extracted outside any git work tree, where the packager has no untracked paths to leave out. Core's gate judges
    the proof, so it covers the commit only when the consumer vendors that same gate: a consumer whose release check
    still predates proofs, or differs in any other way, would refuse the dispatched release, so it waits for its smoke.
    """
    if read_file(repo, visual_proof.PROOF.as_posix(), sha) is None:
        return False
    result = subprocess.run(["gh", "api", f"repos/{OWNER}/{repo}/tarball/{sha}"], capture_output=True, check=False)
    if result.returncode:
        raise SyncError(f"could not download {repo} at {sha[:7]}: {result.stderr.decode(errors='replace').strip()}")
    with tempfile.TemporaryDirectory(prefix="forever-proof-") as scratch:
        archive = Path(scratch) / "tree.tar.gz"
        archive.write_bytes(result.stdout)
        tree = Path(scratch) / "tree"
        with tarfile.open(archive) as bundle:
            bundle.extractall(tree, filter="data")
        (top,) = tree.iterdir()
        vendored = top / "tools/forever_tools"
        if any(
            not (vendored / name).is_file()
            or (vendored / name).read_bytes() != (TOOLING / "forever_tools" / name).read_bytes()
            for name in PROOF_GATE
        ):
            return False
        return release_check.proof_refusal(top) is None


def build_evidence(repo: str, sha: str) -> str:
    """`success` when `sha` has a green headless smoke, `proof` when its visual proof covers it, else the smoke state.

    `release_check` accepts either one.
    """
    state = smoke_status(repo, sha)
    if state != "success" and proof_covers(repo, sha):
        return "proof"
    return state


def plan(repo: str) -> Decision:
    """Read one consumer's state and decide whether to release it now, with as few API reads as the rule allows.

    `main`'s head is read first and the changelog at that exact commit, so a merge that lands between two reads can
    never dispatch a release for an intent the commit does not carry. CI and the build evidence are both read for that
    same commit, and the evidence only once CI is green, which is the only path to a dispatch.
    """
    head = main_head(repo)
    changelog = read_changelog(repo, head)
    entry = newest_entry(changelog) if changelog else None
    if entry is None or MARKER not in entry[1]:
        return decide(changelog, None, False, False, "none")
    fragments = change_fragments(repo, head)
    if fragments:
        return decide(
            changelog, None, False, False, "none", changes_pending=True, sync_only=fragments == [SYNC_FRAGMENT]
        )
    version = entry[0]
    runs = release_runs(repo)
    if has_pending_release(runs):
        return decide(changelog, None, False, True, "none")
    if has_failed_release(runs, head):
        return decide(changelog, head, False, False, "none", release_failed=True)
    if tag_exists(repo, f"v{version}"):
        return decide(changelog, None, True, False, "none")
    ci = ci_runs(repo, head)
    state = ci_state(ci, head)
    skip_visual_proof = state == "completed/failure" and only_visual_proof_failed(repo, ci, head)
    if skip_visual_proof:
        state = "completed/success"
    smoke = build_evidence(repo, head) if state == "completed/success" else "missing"
    decision = decide(changelog, head, False, False, state, smoke=smoke)
    return replace(decision, skip_visual_proof=True) if decision.release and skip_visual_proof else decision


def recent_release(repos: list[str], now: datetime) -> str | None:
    """Why no release may start yet: a `release.yml` run of one of `repos` is unfinished or under 2 hours old."""
    for repo in repos:
        runs = release_runs(repo)
        if has_pending_release(runs):
            return f"{repo}'s {RELEASE_WORKFLOW} is queued or running"
        for run in runs["workflow_runs"]:
            finished = datetime.fromisoformat(run["updated_at"].replace("Z", "+00:00"))
            if now - finished < release_check.CF_SPACING:
                return f"{repo}'s {RELEASE_WORKFLOW} finished at {finished:%H:%M} UTC, under 2 hours ago"
    return None


def account_wait(consumers: list[str]) -> str | None:
    """Why the account may not upload now, or None. A read that fails raises, so the run dispatches nothing."""
    key = os.environ.get("CURSEFORGE_CORE_API_KEY")
    if not key:
        raise SyncError("CURSEFORGE_CORE_API_KEY is not set; cannot check the account's newest CurseForge file")
    now = datetime.now(timezone.utc)
    # The runs last: they are what can change between the plan and the dispatch.
    return release_check.spacing_refusal(key, now) or recent_release([*consumers, CORE_REPO], now)


def dispatch(repo: str, version: str, commit: str, *, skip_visual_proof: bool = False) -> None:
    """Start the consumer's own release workflow for the marked entry, at the commit full CI passed."""
    waiver_input = ["-f", "skip_visual_proof=true"] if skip_visual_proof else []
    try:
        gh(
            "workflow",
            "run",
            RELEASE_WORKFLOW,
            "-R",
            f"{OWNER}/{repo}",
            "--ref",
            "main",
            "-f",
            f"version={version}",
            "-f",
            f"commit={commit}",
            *waiver_input,
        )
    except SyncError as error:
        # The message carries the command, whose commit hash can hold the digits alone.
        if "HTTP 403" in str(error):
            raise DispatchForbidden(str(error)) from error
        raise


def main() -> int:
    """Release one ready consumer at most, print one line per consumer, and fail on an error or a failed release."""
    if not os.environ.get("GH_TOKEN"):
        print("::notice::CONSUMER_SYNC_TOKEN is not set; skipping the consumer release check.")
        return 0
    if hold := release_check.store_hold():
        print(f"::notice::{hold}")
        return 0

    try:
        repos = consumer_repos(discover_tooling_repos(strict=True))
    except (SyncError, json.JSONDecodeError) as error:
        print(f"::error::{error}")
        return 1

    failed = 0
    ready: list[tuple[str, Decision]] = []
    for repo in repos:
        try:
            decision = plan(repo)
        except (SyncError, json.JSONDecodeError, OSError, KeyError, TypeError) as error:
            failed += 1
            print(f"{repo}: failed: {error}")
            continue
        if decision.release:
            ready.append((repo, decision))
        elif decision.failed:
            failed += 1
            print(f"{repo}: failed: {decision.reason}")
        else:
            print(f"{repo}: waiting: {decision.reason}")

    if not ready:
        return int(failed > 0)
    try:
        wait = account_wait(repos)
    except (SyncError, OSError, KeyError, TypeError, ValueError) as error:
        failed += 1
        print(f"::error::{error}")
        wait = "the account's uploads could not be read"

    for repo, decision in ready:
        if wait:
            print(f"{repo}: waiting: {wait}")
            continue
        try:
            dispatch(repo, decision.version, decision.commit, skip_visual_proof=decision.skip_visual_proof)
        except DispatchForbidden:
            # Nothing started, so the next ready consumer may have the slot.
            failed += 1
            print(f"::error::CONSUMER_SYNC_TOKEN lacks Actions: Read and write on {OWNER}/{repo}")
            continue
        except (SyncError, OSError) as error:
            failed += 1
            print(f"{repo}: failed: {error}")
        else:
            print(f"{repo}: dispatched {RELEASE_WORKFLOW} for v{decision.version} at {decision.commit}")
        # One attempt per run, since a dispatch that reported an error may still have started.
        wait = "one release per run"
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
