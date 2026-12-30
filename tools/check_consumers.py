"""Check every consuming Forever addon's copy of core's development tooling against this repo.

Each consumer carries a byte-identical copy of the files tools/check_core_shared.py lists in VENDORED: the project
rules and the dead-code gate. This gate is what stops the copies drifting: it compares each repo's main branch (or a
local checkout) with this repo's copy and names every mismatch. Consumers are compared from this repo (a private one
needs `GH_TOKEN` to be readable, and is otherwise reported as missing rather than crashing); `--local` supports an
offline check against local clones. A remote run resolves each branch to its commit once and reads every file at that
SHA, so a just-merged sync is checked at once rather than through the raw host's five-minute branch cache.

Once per consumer, deduplicated from VENDORED, a few more checks follow the copies, because a consumer's own config
drifts the same way:

- `tools/forever-core.txt`, when the consumer carries it, must name core's latest published release tag, so the
  addon's specs and CI test against the core a player runs. The tag comes from `forever_tools.core_pin.latest_release`,
  the same read every consumer's release gate uses; with `--local` it is this checkout's newest `v*` tag
  from `git describe`. A latest release that cannot be read fails this gate rather than skipping the check.
- `.pkgmeta`, when the root TOC opts in with `## X-Forever-Core-Embed: 1`, ships core only under `Libs/ForeverCore/`:
  no ForeverCore `externals:` entry, no top-level `move-folders:` rule, `forevercore` under `embedded-libraries:` and
  not under `required-dependencies:`, and `## X-Forever-Core:` equal to the pin (docs/dependency-transition.md).
- `.pkgmeta`, when the consumer's root TOC names ForeverCore in `## OptionalDeps` without opting in to the embed, keeps
  the bridge bundle until its embed release: `externals:` downloads `ForeverCore-<pin>-forever.zip` from the release
  the consumer's `tools/forever-core.txt` names and `move-folders:` places it beside the addon's own folder.
- The same root TOC must carry `## X-Forever-Core: <pin>`, the tag the bundled folder is, so a player's other Forever
  addon can name a sibling whose core is out of date. It must agree with `tools/forever-core.txt`.
- Each published consumer's own `release.yml`, which is not a vendored file, must still run the pin gate directly above
  its BigWigs packager, so a core release that lands after CI is caught before the upload.
- Each published consumer's own `ci.yml` must run `core_pin --latest-if-release-prep --base` on pull requests, so a
  release-prep PR with a stale pin fails before tagging while normal PRs stay unaffected.
- TOCs and release workflows must not retain the retired Wago store ID or upload credential.
- The same `release.yml` must carry core's own "Tag a manual release" step unchanged, the one that peels a signed tag
  and tags a workflow-changing commit with the PAT; `tools/sync_consumers.py` copies it in.
- The same `release.yml` must carry core's "Hold the release while stores are held" step directly before that tag step
  and before each upload (`release_hold_edit`), so it reads core main's `store-hold.json` whatever commit it releases.
- The same `release.yml` must pass `CURSEFORGE_CORE_API_KEY` to every step that runs the release check
  (`release_key_edit`), so its Core API read of the store's file listing has a key.
- A consumer that vendors a gate lint must run it from its own `tools/typecheck.sh`.
- Every BigWigs packager step that stages or builds a package in a consumer's `release.yml` and `ci.yml` must have
  `python3 -m tools.forever_tools.toc_version` before it, so `## Version` ships bare, never the tag's `v`.
- A consumer whose root TOC opts in with `## X-Forever-Core-Embed: 1` must run `python3 -m tools.forever_tools.embed`
  before every BigWigs packager step in its `release.yml` and `ci.yml`, so the zip it uploads and the package CI
  checks both carry `Libs/ForeverCore/` (docs/dependency-transition.md).
- A consumer whose root TOC opts in with `## X-AddonGazette: 1` must wrap each package build in its `release.yml` and
  `ci.yml` in core's Addon Gazette steps (`gazette_edit`), and one that does not must carry none of them.
- A consumer's `.github/workflows/speedpatrol.yml` installs the `speedpatrol@X` that `tools/toolchain.json` pins.


Those shared copies are compared by `forever_tools.core_pin`, the same function the vendored package check runs in each
consumer, so this gate and a consumer's own CI agree on the rule.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from check_core_shared import CONSUMER_ROOT, VENDORED, check_gate_invocations, source

CORE_ROOT = Path(__file__).resolve().parent.parent
TOOLING = CORE_ROOT / ".agents/skills/wow-forever-addon/tooling"
sys.path.insert(0, str(TOOLING))

from forever_tools import core_pin, gazette  # noqa: E402
from forever_tools import pkgmeta as pkgmeta_reader  # noqa: E402
from forever_tools import sync as tooling_sync  # noqa: E402

TOOLING_PACKAGE = TOOLING / "forever_tools"

# The shared comparison and the names tools/sync_consumer_prs.py rewrites the same bundle with.
PIN_PATH = core_pin.PIN_PATH
PKGMETA = core_pin.PKGMETA
CORE_FOLDER = core_pin.CORE_FOLDER
CORE_EXTERNAL = core_pin.CORE_EXTERNAL
EXTERNAL_TAG = core_pin.EXTERNAL_TAG
TOC_CORE_FIELD = core_pin.TOC_CORE_FIELD
compare = core_pin.compare
core_external = core_pin.core_external
pkgmeta_field = core_pin.pkgmeta_field

FOREVER_CORE = "forevercore"
VISUAL_WORKFLOW = ".github/workflows/visual-proof.yml"
RELEASE_WORKFLOW = ".github/workflows/release.yml"
# The step `tools/sync_consumers.py` inserts directly above the packager. It is the consumer's own file, so this gate
# verifies the step is still there and still last before the upload rather than comparing its bytes.
RELEASE_GATE = "Verify the ForeverCore pin is core's latest release"
RELEASE_GATE_COMMAND = "tools.forever_tools.core_pin --latest"
PR_PIN_GATE = "Verify the ForeverCore pin on a release-prep PR"
PR_PIN_GATE_COMMAND = "tools.forever_tools.core_pin --latest-if-release-prep"
CHANGELOG_CHECK_COMMAND = "tools/changelog.py --check"
# The step a manual release tags its commit with. It is the same shell in every repo, so core's own release.yml is its
# source and each consumer's copy must match it once reindented.
TAG_STEP = "Tag a manual release"
# The release steps a consumer carries byte for byte from core's own release.yml.
RELEASE_STEPS = (TAG_STEP, "Refuse a commit with another tag")
# The step that reads core's live store-hold.json. It goes directly before the tag step and each upload.
HOLD_STEP = "Hold the release while stores are held"
# The release check imports this module, and reads the Core API with the key its step env must carry.
RELEASE_CHECK_IMPORT = "from tools.release_check import main"
CORE_API_KEY_LINE = "CURSEFORGE_CORE_API_KEY: ${{ secrets.CURSEFORGE_CORE_API_KEY }}"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def consumer_path(repo, path):
    """Where `repo` keeps the vendored `path`, relative to that consumer repo's root."""
    folder = CONSUMER_ROOT.get(repo)
    return f"{folder}/{path}" if folder else path


def authorized(url):
    """The request for `url`, with the token a private consumer needs; without one it answers 404."""
    request = urllib.request.Request(url)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    return request


def remote(repo, path, revision):
    """One consumer file at `revision`, a commit SHA the raw host cannot serve from its branch cache."""
    url = f"https://raw.githubusercontent.com/cjber/{repo}/{revision}/{path}"
    with urllib.request.urlopen(authorized(url), timeout=60) as response:
        return response.read()


def remote_json(url):
    """One authenticated GitHub API response, decoded as JSON."""
    with urllib.request.urlopen(authorized(url), timeout=60) as response:
        return json.loads(response.read())


def commit_sha(repo, branch):
    """The commit `branch` points at in `repo`, read through the API rather than the raw host's cached branch path."""
    url = f"https://api.github.com/repos/cjber/{repo}/commits/{quote(branch, safe='')}"
    return str(remote_json(url)["sha"])


def resolve_revisions(consumers, branch):
    """Each consumer's commit SHA, resolved once, and a failure for each branch that cannot be read.

    Every file read for a consumer then uses that one SHA, so a run sees a single commit even when the branch moves
    under it. A branch that cannot be resolved is left out of the mapping; the caller skips that consumer rather than
    falling back to a branch path the raw host may serve from its cache.
    """
    revisions = {}
    failures = []
    for repo in sorted(set(consumers)):
        try:
            revisions[repo] = commit_sha(repo, branch)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                failures.append(f"{repo}: cjber/{repo}@{branch}: no such branch, or a private repo without a token")
            else:
                failures.append(f"{repo}: cjber/{repo}@{branch}: could not resolve its commit: {error}")
        except (OSError, urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            failures.append(f"{repo}: cjber/{repo}@{branch}: could not resolve its commit: {error}")
    return revisions, failures


def latest_tag(local):
    """Core's newest published release tag, or `LatestReleaseUnavailable` when it cannot be read.

    The GitHub API read is `forever_tools.core_pin.latest_release`, the function every consumer's release
    gate calls, so both release checks agree on the tag and fail when it cannot be read.
    """
    if local:
        tag = local_latest_tag()
        if tag is None:
            raise core_pin.LatestReleaseUnavailable("this checkout has no readable newest v* tag")
        return tag
    return core_pin.latest_release()


def local_latest_tag():
    """Core's newest `v*` tag in this checkout, for `--local`, with no network."""
    shown = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", "--match", "v*"],
        cwd=CORE_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if shown.returncode:
        print(f"Could not read this checkout's newest v* tag ({shown.stderr.strip()}).")
        return None
    return shown.stdout.strip() or None


def read_consumer(repo, path, revision, local):
    """One consumer file's bytes, or (None, None) when the consumer does not carry it.

    A read that fails for another reason is (None, reason), so each check names it in its own words.
    """
    if local:
        target = local / repo / path
        try:
            return (target.read_bytes() if target.is_file() else None), None
        except OSError as error:
            return None, f"could not be read: {error}"
    try:
        return remote(repo, path, revision), None
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None, None
        return None, f"could not be read: {error}"
    except (OSError, urllib.error.URLError, TimeoutError) as error:
        return None, f"could not be read: {error}"


def pkgmeta_blocks(text):
    """A `.pkgmeta`'s top-level keys, each with the indented lines under it, read line by line."""
    blocks = {}
    key = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line[:1].isspace():
            key = stripped.partition(":")[0].strip()
            blocks.setdefault(key, [])
        elif key is not None:
            blocks[key].append(stripped)
    return blocks


def block_values(lines):
    """One `.pkgmeta` block's entries, lowercased: `- name` items as name -> "", `name: value` as name -> value."""
    values = {}
    for line in lines:
        if line.startswith("- "):
            name, value = line[2:].strip(), ""
        else:
            name, _, value = line.partition(":")
            name = name.strip()
        values[name.strip("'\"").lower()] = value.strip().strip("'\"")
    return values


def block_entries(lines):
    """The names in one `.pkgmeta` block, lowercased: `- name` items and the keys of `name: value` entries."""
    return list(block_values(lines))


def toc_names(toc, header):
    """The names in a TOC's `## <header>:` line, lowercased."""
    wanted = f"## {header}".lower()
    for line in toc.decode("utf-8", "replace").splitlines():
        name, separator, value = line.strip().partition(":")
        if separator and name.strip().lower() == wanted:
            return {part.strip().lower() for part in value.split(",")}
    return set()


def toc_core(toc):
    """Whether a TOC names ForeverCore in each dependency header: `(required, optional)`.

    Consumers declare `## OptionalDeps: ForeverCore` so the addon still loads without core and can say what is
    missing; `## Dependencies: ForeverCore` makes the client skip the addon entirely, so it is a failure.
    """
    return FOREVER_CORE in toc_names(toc, "Dependencies"), FOREVER_CORE in toc_names(toc, "OptionalDeps")


def read_pkgmeta(repo, revision, local):
    """The consumer's packager policy as `(path, text, error)`: `.pkgmeta`, else `pkgmeta.yaml`, as the packager reads.

    A consumer with neither is `(.pkgmeta path, None, None)`; a read that fails is that file's path and the reason.
    """
    for name in pkgmeta_reader.FILES:
        path = consumer_path(repo, name)
        data, error = read_consumer(repo, path, revision, local)
        if error:
            return path, None, error
        if data is not None:
            return path, data.decode("utf-8", "replace"), None
    return consumer_path(repo, PKGMETA), None, None


def root_toc_names(repo, revision, local):
    """The `.toc` file names in the consumer's root folder at `revision`."""
    folder = CONSUMER_ROOT.get(repo, "")
    if local:
        return [path.name for path in (local / repo / folder).glob("*.toc")]
    suffix = f"/{folder}" if folder else ""
    listing = remote_json(f"https://api.github.com/repos/cjber/{repo}/contents{suffix}?ref={quote(revision, safe='')}")
    return [entry["name"] for entry in listing if entry.get("type") == "file" and entry["name"].endswith(".toc")]


def root_toc(repo, pkgmeta, revision, local, pkgmeta_path=PKGMETA):
    """`(package, TOC bytes, failure)` for the consumer's root TOC, chosen as the packager chooses it.

    `package-as` names the TOC. Without it the packager takes the shortest visible root TOC name, ties broken by name,
    and refuses a flavor-suffixed one (`forever_tools.pkgmeta.project_toc_files`), so this does the same. A consumer
    whose root TOC is not in the checkout has no packaging to check and is `(package, None, None)`; a TOC that cannot be
    listed or read is a failure, never a skipped check.
    """
    try:
        package = core_pin.policy_package(pkgmeta)
    except ValueError as error:
        return None, None, f"{repo}: {pkgmeta_path}: {error}"
    configured = bool(package)
    if not package:
        try:
            names = root_toc_names(repo, revision, local)
        except (OSError, urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            return (
                None,
                None,
                f"{repo}: {pkgmeta_path}: no `package-as`, and the root TOCs could not be listed: {error}",
            )
        try:
            name = core_pin.toc_name_for("", names)
        except ValueError as error:
            return None, None, f"{repo}: {pkgmeta_path}: {error}; set `package-as` or add a plain fallback TOC"
        if name is None:
            return None, None, None
        package = name[: -len(".toc")]
    path = consumer_path(repo, f"{package}.toc")
    data, error = read_consumer(repo, path, revision, local)
    if error:
        return package, None, f"{repo}: {path}: {error}"
    if data is None and configured:
        return package, None, f"{repo}: {pkgmeta_path}: `package-as: {package}` names {path}, which does not exist"
    return package, data, None


def read_pins(revisions, local):
    """Every consumer's `tools/forever-core.txt` tag at its resolved commit, with a failure for each unreadable pin."""
    pins = {}
    failures = []
    for repo, revision in revisions.items():
        path = consumer_path(repo, PIN_PATH)
        data, error = read_consumer(repo, path, revision, local)
        if error:
            failures.append(f"{repo}: {path}: {error}")
        elif data is not None:
            pins[repo] = data.decode("utf-8", "replace").strip()
    return pins, failures


def check_pins(pins, local):
    """Every consumer's pin names core's latest release; an unreadable latest release is itself a failure."""
    failures = []
    if not pins:
        return failures
    try:
        latest = latest_tag(local)
    except core_pin.LatestReleaseUnavailable as error:
        return [f"forever-core: could not read the latest published release ({error}); the pin check cannot pass"]
    for repo in sorted(pins):
        pin = pins[repo]
        failures += [
            f"{repo}: {failure}"
            for failure in core_pin.compare_latest(pin, latest, pin_path=consumer_path(repo, PIN_PATH))
        ]
    return failures


def check_packaging(repo, pin, revision, local):
    """A consumer that requires core ships it in its own zip, from the release its pin names, and owns it once."""
    path, pkgmeta, error = read_pkgmeta(repo, revision, local)
    if error:
        return [f"{repo}: {path}: {error}"]
    if pkgmeta is None:
        # No policy: the packager ships the shortest root TOC with no relations, so an opted-in TOC is a failure.
        package, toc, failure = root_toc(repo, "", revision, local, path)
        if failure:
            return [failure]
        if toc is not None and core_pin.embeds(toc):
            return [
                f"{repo}: {consumer_path(repo, f'{package}.toc')}: embeds ForeverCore, but the repository has no"
                f" {PKGMETA} or {pkgmeta_reader.FALLBACK}; the release would carry no embedded-libraries relation"
            ]
        return []
    package, toc, failure = root_toc(repo, pkgmeta, revision, local, path)
    if failure:
        return [failure]
    if toc is None:
        return []
    toc_path = consumer_path(repo, f"{package}.toc")
    problem = core_pin.embed_problem(toc, toc_path)
    if problem:
        return [f"{repo}: {problem}"]
    required, optional = toc_core(toc)
    blocks = pkgmeta_blocks(pkgmeta)
    ships = bool(core_pin.external_line(pkgmeta))
    declares = "forevercore" in block_entries(blocks.get("required-dependencies", []))
    failures = []
    if toc_names(toc, "X-Wago-ID"):
        failures.append(f"{repo}: {toc_path}: retired X-Wago-ID; run the core sync")
    if required:
        failures.append(
            f"{repo}: {toc_path}: lists ForeverCore in `## Dependencies`, so the client skips the addon when core is"
            " missing; move it to `## OptionalDeps` and keep the other names on that line"
        )
    embeds = core_pin.embeds(toc)
    if not (required or optional or ships or declares or embeds):
        return failures
    if not optional and not required:
        failures.append(
            f"{repo}: {toc_path}: a Forever addon with no `## OptionalDeps: ForeverCore`; add it so the client loads"
            " core first when it is installed and this addon still loads without it"
        )
    if embeds:
        try:
            root_tocs = root_toc_names(repo, revision, local)
        except (OSError, urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            return failures + [f"{repo}: the root TOCs could not be listed: {error}"]
        return failures + [
            f"{repo}: {failure}"
            for failure in check_embedded_packaging(
                pin or "", toc, pkgmeta, package, path=path, toc_path=toc_path, root_tocs=root_tocs
            )
        ]
    failures += [
        f"{repo}: {failure}"
        for failure in compare(
            pin or "",
            pkgmeta,
            toc.decode("utf-8", "replace"),
            pin_path=consumer_path(repo, PIN_PATH),
            pkgmeta_path=path,
            toc_path=toc_path,
            require_external=True,
        )
    ]
    moved = block_values(blocks.get("move-folders", []))
    if moved.get(f"{package}/{CORE_FOLDER}".lower()) != CORE_FOLDER:
        failures.append(
            f"{repo}: {path}: `move-folders:` must place ForeverCore at the zip's top level with"
            f" `{package}/{CORE_FOLDER}: {CORE_FOLDER}`"
        )
    # During standalone dependency adoption the pinned bundle remains the fallback for old installations.
    # Removal is gated by manager lifecycle proof, documented in docs/dependency-transition.md.
    return failures


external_ships_core = core_pin.external_ships_core


def check_embedded_packaging(pin, toc, pkgmeta, package, *, path, toc_path, root_tocs=()):
    """The embedded end state (`core_pin.embedded_packaging`, the same function each consumer's own gate runs)."""
    return core_pin.embedded_packaging(
        pin,
        toc,
        pkgmeta,
        package,
        root_tocs=root_tocs,
        pin_path=PIN_PATH,
        policy_path=path,
        toc_path=toc_path,
    )


def check_release_gate(repo, revision, local):
    """A consumer's own release workflow runs the pin gate directly above the packager.

    The workflow is not vendorable: each addon keeps its own. This is the one check that the step `sync_consumers.py`
    inserts is still present and still the last thing before the upload, so a hand edit cannot quietly reopen the gap
    between a green CI run and a stale pin. A workflow with no BigWigs packager step
    has no packager to gate and is left alone.
    """
    path = consumer_path(repo, RELEASE_WORKFLOW)
    data, error = read_consumer(repo, path, revision, local)
    if error:
        return [f"{repo}: {path}: {error}"]
    if data is None:
        return []
    text = data.decode("utf-8", "replace")
    if "WAGO_API_TOKEN" in text:
        return [f"{repo}: {path}: retired WAGO_API_TOKEN; run the core sync"]
    packager = text.find("BigWigsMods/packager@")
    if packager < 0:
        return []
    gate = text.find(RELEASE_GATE)
    if gate < 0:
        return [
            f"{repo}: {path}: no ForeverCore pin gate; insert `- name: {RELEASE_GATE}` running"
            f" `python3 -m {RELEASE_GATE_COMMAND}` directly above the packager"
        ]
    if gate > packager:
        return [f"{repo}: {path}: the ForeverCore pin gate is after the packager; move it directly above the upload"]
    if text.find(RELEASE_GATE_COMMAND, gate, packager) < 0:
        return [
            f"{repo}: {path}: the ForeverCore pin gate must run `python3 -m {RELEASE_GATE_COMMAND}` directly above"
            " the packager"
        ]
    jobs = workflow_steps(text)
    return [f"{repo}: {path}: {problem}" for problem in archive_release_problems(jobs)]


ARCHIVE_COMMAND = "python3 -m tools.forever_tools.core_archive --release-dir .release --latest"
ARCHIVE_CHECKSUM = """printf '%s  %s\\n' "$ARCHIVE_SHA256" "$ARCHIVE" | sha256sum --check --status"""


def archive_release_problems(jobs):
    """Require the same job to build, check and upload the checked ZIP."""
    failures = []
    uploads = 0
    for steps in jobs:
        built = validated = False
        validator_id = ""
        previous = {}
        for step in steps:
            before, previous = previous, step
            if (
                built
                and step.get("run", "").strip() == ARCHIVE_COMMAND
                and not step.get("if")
                and step.get("continue-on-error", "false") == "false"
                and not step.get("working-directory")
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", step.get("id", ""))
            ):
                validated = True
                validator_id = step["id"]
            if not step.get("uses", "").startswith("BigWigsMods/packager@"):
                continue
            args = step.get("args", "").split()
            if args == ["-d"]:
                built = not step.get("if") and step.get("continue-on-error", "false") == "false"
                validated = False
                continue
            uploads += 1
            output = f"${{{{ steps.{validator_id}.outputs.archive }}}}"
            name = f"${{{{ steps.{validator_id}.outputs.archive_name }}}}"
            if (
                not validated
                or set(args) != {"-c", "-z"}
                or step.get("archive") != output
                or step.get("archive_name") != name
                or step.get("if")
                or step.get("continue-on-error", "false") != "false"
                or before.get("run", "").strip() != ARCHIVE_CHECKSUM
                or before.get("ARCHIVE") != output
                or before.get("ARCHIVE_SHA256") != f"${{{{ steps.{validator_id}.outputs.sha256 }}}}"
                or before.get("if")
                or before.get("continue-on-error", "false") != "false"
            ):
                failures.append(
                    f"upload must use the validated ZIP: build with args: -d, run `{ARCHIVE_COMMAND}`"
                    " in the same job, verify its SHA-256, then upload with args: -c -z and the"
                    " validator's archive outputs; see docs/dependency-transition.md#check-the-built-consumer-zip"
                )
    if not uploads:
        failures.append("release workflow has no BigWigs upload of the validated ZIP")
    return failures


def step_runs_pr_pin_gate(step):
    """Whether a CI step actively runs the release-prep ForeverCore pin gate with --base and a token."""
    if (
        step.get("if", "").strip().casefold() in NEVER
        or step.get("continue-on-error", "false").strip().casefold() != "false"
        or step.get("working-directory")
    ):
        return False
    if not (step.get("GH_TOKEN") or step.get("GITHUB_TOKEN")):
        return False
    command = f"python3 -m {PR_PIN_GATE_COMMAND}"
    for line in step.get("run", "").splitlines():
        code = shell_code(line)
        if command not in code or "--base" not in code:
            continue
        if ("$BASE" in code or "${BASE}" in code) and not step.get("BASE"):
            return False
        return True
    return False


def has_pr_pin_gate(text):
    """Whether a CI workflow runs the release-prep ForeverCore pin gate."""
    return any(step_runs_pr_pin_gate(step) for steps in workflow_steps(text) for step in steps)


def changelog_check_step(text):
    """The first active step in `text` that runs `tools/changelog.py --check`, or None."""
    for steps in workflow_steps(text):
        for step in steps:
            if step.get("if", "").strip().casefold() in NEVER:
                continue
            if any(CHANGELOG_CHECK_COMMAND in shell_code(line) for line in step.get("run", "").splitlines()):
                return step
    return None


def check_pr_pin_gate(repo, revision, local):
    """A consumer's CI workflow checks `core_pin --latest` on pull requests that add a CHANGELOG version."""
    path = consumer_path(repo, CI_WORKFLOW)
    data, error = read_consumer(repo, path, revision, local)
    if error:
        return [f"{repo}: {path}: {error}"]
    if data is None:
        return []
    text = data.decode("utf-8", "replace")
    if has_pr_pin_gate(text):
        return []
    return [
        f"{repo}: {path}: no release-prep ForeverCore pin gate; add a pull_request step running"
        f' `python3 -m {PR_PIN_GATE_COMMAND} --base "origin/$BASE"` (run tools/sync_consumers.py)'
    ]


EMBED_COMMAND = "tools.forever_tools.embed"
CI_WORKFLOW = ".github/workflows/ci.yml"
VERSION_COMMAND = "tools.forever_tools.toc_version"


def missing_version_steps(text):
    """Yield each build missing its version step and the preceding step in the same job."""
    for steps in workflow_steps(text):
        versioned = False
        previous = {}
        for step in steps:
            if step_runs(step, VERSION_COMMAND):
                versioned = True
            # -c skips staging files and -z skips creating the ZIP. Together they reuse an existing archive.
            if step_packages(step) and not {"-c", "-z"}.issubset(step.get("args", "").split()):
                if not versioned:
                    yield step, previous
                versioned = False
            previous = step


def check_version_step(repo, revision, local):
    """Every build in a consumer's release and CI workflows has the bare version step before it.

    The packager alone writes the tag, `v1.2.3`, into `## Version`, which no addon's version comparison matches.
    """
    failures = []
    command = f"python3 -m {VERSION_COMMAND}"
    for workflow in (RELEASE_WORKFLOW, CI_WORKFLOW):
        path = consumer_path(repo, workflow)
        data, error = read_consumer(repo, path, revision, local)
        if error:
            failures.append(f"{repo}: {path}: {error}")
            continue
        text = "" if data is None else data.decode("utf-8", "replace")
        for _ in missing_version_steps(text):
            failures.append(
                f"{repo}: {path}: a packager step with no `{command}` before it, so the TOC ships the tag's v;"
                " run tools/sync_consumers.py"
            )
    return failures


def check_embed(repo, revision, local):
    """An opted-in consumer embeds core before each packager step, in its release and in its CI package check.

    The embed step rewrites the checkout the packager zips. A packager step with no embed before it uploads, or checks,
    an addon that cannot run without the standalone ForeverCore, which is the case the embedded copy exists for.
    """
    _path, pkgmeta, error = read_pkgmeta(repo, revision, local)
    if error or pkgmeta is None:
        return []
    # An unreadable or unresolvable root TOC is check_packaging's failure; it is not reported twice.
    _package, toc, _failure = root_toc(repo, pkgmeta, revision, local)
    if toc is None or not core_pin.embeds(toc):
        return []
    failures = []
    for workflow in (RELEASE_WORKFLOW, CI_WORKFLOW):
        path = consumer_path(repo, workflow)
        data, error = read_consumer(repo, path, revision, local)
        if error:
            failures.append(f"{repo}: {path}: {error}")
            continue
        text = "" if data is None else data.decode("utf-8", "replace")
        jobs = workflow_steps(text)
        if not any(step_packages(step) for steps in jobs for step in steps):
            failures.append(f"{repo}: {path}: opts in to the embedded ForeverCore but runs no BigWigs packager")
        # Each job has its own fresh checkout, so the embed has to run in the packager's own job, earlier in its steps;
        # a comment or a step that never runs (`if: false`) embeds nothing.
        for steps in jobs:
            embedded = held = False
            for step in steps:
                if step_embeds(step):
                    embedded = True
                if step_runs(step, FLEET_COMMAND):
                    held = True
                if not step_packages(step):
                    continue
                if not embedded:
                    failures.append(
                        f"{repo}: {path}: a packager step with no `python3 -m {EMBED_COMMAND}` step before it in its"
                        " job; the TOC sets `## X-Forever-Core-Embed: 1`, so embed the pinned core first"
                    )
                if workflow == RELEASE_WORKFLOW and not held:
                    failures.append(
                        f"{repo}: {path}: a release packager step with no `python3 -m {FLEET_COMMAND}` step before it"
                        " in its job; a hand-run release or a pushed tag must hold until every Forever addon embeds"
                        " ForeverCore (cjber/forever-core#448)"
                    )
    return failures


# Addon Gazette (cjber/forever-core#1278): an addon opts in with `## X-AddonGazette: 1` in its root TOC, and the sync
# puts these steps around each workflow's package build. The action is pinned by its full commit SHA. GAZETTE_ACTION is
# only the pin a workflow starts with: after that the consumer's Dependabot moves it, and the sync keeps what it finds.
# Only a step's `uses:` line is a live pin; a comment may name an old one.
GAZETTE_PINNED = re.compile(r"^[ \t-]*uses:[ \t]*(simonjacknine/addongazette@[0-9a-f]{40} # v[\w.-]+)", re.MULTILINE)
GAZETTE_ACTION = "simonjacknine/addongazette@2863392d383ed35a11b04737b9b8bbe2c6c6c49d # v1.4.2"
GAZETTE_COMMAND = "tools.forever_tools.gazette"
GAZETTE_PREPARE = "Prepare the Addon Gazette notes"
GAZETTE_GENERATE = "Generate the Addon Gazette provider"
GAZETTE_VERIFY = "Check the Addon Gazette provider in the ZIP"


def gazette_steps(indent, pin=GAZETTE_ACTION):
    """The steps that go before a package build and the one that goes after it, as `(before, after)`.

    A release build reads its version from the tag on HEAD and the untagged CI build from the notes, in
    `forever_tools.gazette` and in Gazette's action alike, so both workflows carry the same steps.
    """

    def action(name, mode, inputs):
        return (
            f"{indent}- name: {name}\n"
            f"{indent}  if: steps.gazette.outputs.run == 'true'\n"
            f"{indent}  uses: {pin}\n"
            f"{indent}  with:\n"
            f"{indent}    mode: {mode}\n"
            f"{indent}    packager: bigwigs\n"
            # CurseForge relations stay as the store pages set them by hand.
            f"{indent}    optional-dependency: 'false'\n"
            f"{inputs}"
        )

    prepare = (
        f"{indent}- name: {GAZETTE_PREPARE}\n"
        f"{indent}  id: gazette\n"
        f'{indent}  run: python3 -m {GAZETTE_COMMAND} prepare "$RUNNER_TEMP/gazette-changelog.md"\n'
    )
    generate = action(
        GAZETTE_GENERATE,
        "generate",
        f"{indent}    source: changelog\n"
        f"{indent}    changelog: ${{{{ runner.temp }}}}/gazette-changelog.md\n"
        f"{indent}    # The provider stays in memory for players without Gazette, so it carries recent releases\n"
        f"{indent}    # only; the full history stays in CHANGELOG.md and on the store page.\n"
        f"{indent}    history-limit: '20'\n",
    )
    return prepare + generate, action(GAZETTE_VERIFY, "verify-zip", "")


def _step_end(lines, start):
    """The index after the last line of the step that starts on `lines[start]` (the comment above the next step is not
    the step's)."""
    indent = len(lines[start]) - len(lines[start].lstrip(" \t"))
    end = start + 1
    while end < len(lines):
        body = lines[end].lstrip(" \t")
        if body.strip() and len(lines[end]) - len(body) <= indent:
            break
        end += 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def _zip_flag(line, skip):
    """A packager `args:` line with its `-z` flag (skip the ZIP) when `skip`, and without it otherwise."""
    head, _, value = line.rstrip("\r\n").partition("args:")
    flags = [flag for flag in value.split() if flag != "-z"] + (["-z"] if skip else [])
    return f"{head}args: {' '.join(flags)}{line[len(line.rstrip(chr(13) + chr(10))) :]}"


def gazette_edit(text, release, opted):
    """`text` with the Gazette steps around each package build when `opted`, and without them otherwise.

    The CI package build skips its ZIP (`-z`); with Gazette it builds one, since `verify-zip` reads the ZIP. Raises
    ValueError when an opted-in workflow has no package build to wrap.
    """
    names = (GAZETTE_PREPARE, GAZETTE_GENERATE, GAZETTE_VERIFY)
    had = GAZETTE_VERIFY in text
    pinned = GAZETTE_PINNED.search(text)
    pin = pinned[1] if pinned else GAZETTE_ACTION
    while span := next(filter(None, (workflow_step(text, name) for name in names)), None):
        text = text[: span[0]] + text[span[1] :]
    lines = text.splitlines(keepends=True)
    builds = [
        step
        for steps in workflow_steps(text)
        for step in steps
        if step_packages(step) and not {"-c", "-z"}.issubset(step.get("args", "").split())
    ]
    if opted and not builds:
        raise ValueError("opts in to Addon Gazette but runs no BigWigs package build")
    if not opted and not (had and not release):
        return text
    for build in reversed(builds):
        start, end = build["line"], _step_end(lines, build["line"])
        if not release:
            for index in range(start, end):
                if lines[index].lstrip(" \t-").startswith("args:"):
                    lines[index] = _zip_flag(lines[index], skip=not opted)
        if not opted:
            continue
        indent = lines[start][: len(lines[start]) - len(lines[start].lstrip(" \t"))]
        before, after = gazette_steps(indent, pin)
        if end > 0 and not lines[end - 1].endswith("\n"):
            lines[end - 1] += "\n"
        lines.insert(end, after)
        # Comments above the build describe it, so the new steps go above them.
        while start > 0 and lines[start - 1].lstrip().startswith("#"):
            start -= 1
        lines.insert(start, before)
    return "".join(lines)


def check_gazette(repo, revision, local):
    """Each consumer's release and CI package builds carry the Gazette steps exactly when its root TOC opts in."""
    _path, pkgmeta, error = read_pkgmeta(repo, revision, local)
    if error or pkgmeta is None:
        return []
    _package, toc, _failure = root_toc(repo, pkgmeta, revision, local)
    if toc is None:
        return []
    opted = gazette.opted_in(toc)
    failures = []
    for workflow in (RELEASE_WORKFLOW, CI_WORKFLOW):
        path = consumer_path(repo, workflow)
        data, error = read_consumer(repo, path, revision, local)
        if error:
            failures.append(f"{repo}: {path}: {error}")
            continue
        if data is None:
            continue
        text = data.decode("utf-8", "replace")
        try:
            canonical = gazette_edit(text, workflow == RELEASE_WORKFLOW, opted)
        except ValueError as problem:
            failures.append(f"{repo}: {path}: {problem}")
            continue
        if canonical != text:
            wanted = (
                "the Addon Gazette steps core's" if opted else "no Addon Gazette steps; its TOC does not opt in, so"
            )
            failures.append(f"{repo}: {path}: must carry {wanted} tools/sync_consumers.py writes")
    return failures


SPEEDPATROL_WORKFLOW = ".github/workflows/speedpatrol.yml"
SPEEDPATROL_PACKAGE = re.compile(r"^(?P<head>[ \t]*package:[ \t]*speedpatrol@)\S+", re.MULTILINE)
TOOLCHAIN = CORE_ROOT / "tools" / "toolchain.json"


def speedpatrol_version():
    """The speedpatrol npm version tools/toolchain.json pins, the one every consumer's workflow installs."""
    return json.loads(TOOLCHAIN.read_text(encoding="utf-8"))["tools"]["speedpatrol"]["version"]


def speedpatrol_edit(text, version):
    """`text` with its `package: speedpatrol@X` line set to `version`; unchanged when it carries no such line."""
    return SPEEDPATROL_PACKAGE.sub(lambda match: match["head"] + version, text)


def check_speedpatrol(repo, revision, local):
    """A consumer's speedpatrol workflow installs the speedpatrol version core's toolchain pins."""
    path = consumer_path(repo, SPEEDPATROL_WORKFLOW)
    data, error = read_consumer(repo, path, revision, local)
    if error:
        return [f"{repo}: {path}: {error}"]
    if data is None:
        return []
    text = data.decode("utf-8", "replace")
    version = speedpatrol_version()
    if SPEEDPATROL_PACKAGE.search(text) is None:
        return [f"{repo}: {path}: no `package: speedpatrol@{version}` line"]
    if speedpatrol_edit(text, version) != text:
        return [f"{repo}: {path}: must install speedpatrol@{version}, the version tools/toolchain.json pins"]
    return []


# A step that never runs: GitHub evaluates `if:` and skips the step on a false literal.
NEVER = {"false", "${{ false }}", "${{false}}"}


FLEET_COMMAND = "tools.forever_tools.fleet"


def step_runs(step, module):
    """Whether a workflow step runs `python3 -m <module>` in a shell line that is not a comment."""
    return step.get("if", "").strip().casefold() not in NEVER and any(
        f"python3 -m {module}" in shell_code(line) for line in step.get("run", "").splitlines()
    )


def step_embeds(step):
    """Whether a workflow step runs the embed command."""
    return step_runs(step, EMBED_COMMAND)


def step_packages(step):
    """Whether a workflow step uses the BigWigs packager."""
    return step.get("if", "").strip().casefold() not in NEVER and step.get("uses", "").startswith(
        "BigWigsMods/packager@"
    )


def shell_code(line):
    """One shell line without its comment: a `#` that starts a word begins one."""
    return re.split(r"(?:^|\s)#", line, maxsplit=1)[0]


QUOTED_SCALAR = r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*')"""
WORKFLOW_FIELD = re.compile(rf"^({QUOTED_SCALAR}|[\w-]+):\s*(.*)$")


def yaml_value(value):
    """Read a plain or quoted workflow scalar, with any YAML comment removed."""
    quoted = re.fullmatch(rf"({QUOTED_SCALAR})(?:\s+#.*)?", value)
    if quoted:
        scalar = quoted[1]
        if scalar.startswith("'"):
            return scalar[1:-1].replace("''", "'")
        try:
            return json.loads(scalar)
        except ValueError:
            # YAML has additional escapes beyond JSON; leave unsupported spellings unmatched.
            return scalar
    return re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()


def workflow_steps(text):
    """Every job's steps under top-level `jobs:`, with each step's line number and selected fields.

    A run or release key block is the lines indented under it. Comment lines are dropped. A workflow with no
    `jobs:` key has no jobs.
    """
    lines = [line.rstrip() for line in text.splitlines()]

    def mapping_header(line, key):
        field = WORKFLOW_FIELD.fullmatch(line)
        return field is not None and yaml_value(field[1]) == key and not yaml_value(field[2])

    start = next((index for index, line in enumerate(lines) if mapping_header(line, "jobs")), None)
    if start is None:
        return []
    jobs = []
    job_indent = None
    steps_indent = None
    item_indent = None
    step = None
    block = None
    mapping = None
    for line_number, line in enumerate(lines[start + 1 :], start + 1):
        if not line.strip():
            if block is not None:
                step[block[1]] += "\n"
            continue
        width = len(line) - len(line.lstrip())
        if block is not None:
            if width > block[0]:
                step[block[1]] += line.strip() + "\n"
                continue
            block = None
        if line.lstrip().startswith("#"):
            continue
        if width == 0:
            break
        if job_indent is None:
            job_indent = width
        if width == job_indent:
            jobs.append([])
            steps_indent = item_indent = step = None
            continue
        if not jobs:
            continue
        body = line.strip()
        if steps_indent is None:
            if mapping_header(body, "steps"):
                steps_indent = width
            continue
        if width <= steps_indent and not body.startswith("- "):
            steps_indent = item_indent = step = None
            if mapping_header(body, "steps"):
                steps_indent = width
            continue
        if body.startswith("- ") and (item_indent is None or width == item_indent):
            item_indent = width
            step = {"line": line_number}
            mapping = None
            jobs[-1].append(step)
            body = body[2:].strip()
            width += 2
        if step is None:
            continue
        field = WORKFLOW_FIELD.fullmatch(body)
        if field is None:
            continue
        key, value = yaml_value(field[1]), field[2]
        if width == item_indent + 2:
            mapping = key if key in ("with", "env") else None
            if key not in ("name", "uses", "run", "if", "id", "continue-on-error", "working-directory"):
                continue
        elif mapping == "with" and key == "args":
            pass
        elif mapping == "env" and key in (
            "archive",
            "archive_name",
            "ARCHIVE",
            "ARCHIVE_SHA256",
            "BASE",
            "CURSEFORGE_CORE_API_KEY",
            "GH_TOKEN",
            "GITHUB_TOKEN",
        ):
            pass
        else:
            continue
        value = value.strip()
        if key in ("run", "CURSEFORGE_CORE_API_KEY") and value[:1] in ("|", ">"):
            step[key] = ""
            block = (width, key)
        else:
            step[key] = yaml_value(value)
    return jobs


def workflow_step(text, name):
    """`(start, end, indent)` of the step `- name: <name>` in a workflow's text, or None when it has none.

    The step runs from its `- name:` line to the line before the next one at its indent or less: the next step, or
    the comment above it.
    """
    match = re.search(rf"^(?P<indent>[ \t]*)- name: {re.escape(name)}\n", text, re.MULTILINE)
    if match is None:
        return None
    indent = match["indent"]
    end = match.end()
    for line in text[end:].splitlines(keepends=True):
        body = line.lstrip(" \t")
        if body.strip() and len(line) - len(body) <= len(indent):
            break
        end += len(line)
    return match.start(), end, indent


def core_step(name, indent):
    """Core's own release step `name`, reindented to `indent`."""
    text = (CORE_ROOT / RELEASE_WORKFLOW).read_text(encoding="utf-8")
    start, end, own = workflow_step(text, name)
    lines = text[start:end].splitlines(keepends=True)
    return "".join(indent + line[len(own) :] if line.startswith(own) else line for line in lines)


def release_hold_edit(text):
    """`text` with core's HOLD_STEP directly before its tag step and each packager upload, and nowhere else.

    A checked ZIP's checksum step stays directly above its upload (`archive_release_problems`), as does the pin gate
    above a lone packager (`check_release_gate`), so the hold goes above either pair.
    """
    while span := workflow_step(text, HOLD_STEP):
        text = text[: span[0]] + text[span[1] :]
    anchors = []
    for steps in workflow_steps(text):
        previous = {}
        for step in steps:
            if step.get("name") == TAG_STEP:
                anchors.append(step["line"])
            elif step_packages(step) and step.get("args", "").split() != ["-d"]:
                paired = previous.get("run", "").strip() in (ARCHIVE_CHECKSUM, f"python3 -m {RELEASE_GATE_COMMAND}")
                anchors.append((previous if paired else step)["line"])
            previous = step
    lines = text.splitlines(keepends=True)
    for anchor in reversed(anchors):
        indent = lines[anchor][: len(lines[anchor]) - len(lines[anchor].lstrip(" \t"))]
        # Comments above a step describe it, so the hold goes above them.
        while anchor > 0 and lines[anchor - 1].lstrip().startswith("#"):
            anchor -= 1
        lines.insert(anchor, core_step(HOLD_STEP, indent))
    return "".join(lines)


def release_check_steps(text):
    return [step for job in workflow_steps(text) for step in job if RELEASE_CHECK_IMPORT in step.get("run", "")]


def release_key_edit(text):
    """`text` with CURSEFORGE_CORE_API_KEY in the `env:` of every step that runs the release check."""
    lines = text.splitlines(keepends=True)
    for step in reversed(release_check_steps(text)):
        if "CURSEFORGE_CORE_API_KEY" in step:
            continue
        start = step["line"]
        end = _step_end(lines, start)
        block = lines[start:end]
        indent = lines[start][: len(lines[start]) - len(lines[start].lstrip(" \t"))] + "  "
        env = next((i for i, line in enumerate(block) if line.startswith(f"{indent}env:")), None)
        if env is not None:
            lines.insert(start + env + 1, f"{indent}  {CORE_API_KEY_LINE}\n")
            continue
        run = next((i for i, line in enumerate(block) if line.startswith(f"{indent}run:")), None)
        if run is None:
            raise ValueError(f"release check step at line {start + 1} has no env: or run: line")
        lines[start + run : start + run] = [f"{indent}env:\n", f"{indent}  {CORE_API_KEY_LINE}\n"]
    return "".join(lines)


def check_release_steps(repo, revision, local):
    """A consumer's release tags and guards its commit with core's own RELEASE_STEPS, byte for byte once reindented,
    reads the store hold before it tags or uploads, and gives the release check its Core API key."""
    path = consumer_path(repo, RELEASE_WORKFLOW)
    data, error = read_consumer(repo, path, revision, local)
    if error:
        return [f"{repo}: {path}: {error}"]
    if data is None:
        return []
    text = data.decode("utf-8", "replace")
    failures = []
    if release_hold_edit(text) != text:
        failures.append(
            f"{repo}: {path}: `{HOLD_STEP}` must run before the tag step and each upload; run tools/sync_consumers.py"
        )
    if release_key_edit(text) != text:
        failures.append(
            f"{repo}: {path}: the release check step must set `CURSEFORGE_CORE_API_KEY`; run tools/sync_consumers.py"
        )
    for step in release_check_steps(text):
        binding = step.get("CURSEFORGE_CORE_API_KEY")
        if binding is None:
            continue
        # Never replace a consumer's condition with an unconditional secret. Check the
        # reference here and leave verification of its runtime value to release_check.
        # Consume quoted strings as units. A closing delimiter outside a
        # string ends the expression, so literal text between expressions cannot count.
        expression = re.fullmatch(r"\$\{\{(.*)}}", binding.strip(), re.DOTALL)
        tokens = re.findall(
            r"'(?:[^']|'')*'|}}|(?<![\w.-])secrets\s*"
            r"(?:\.\s*CURSEFORGE_CORE_API_KEY(?![\w-])|\[\s*'CURSEFORGE_CORE_API_KEY'\s*\])",
            expression[1] if expression else "",
        )
        if "}}" in tokens or not any(token.startswith("secrets") for token in tokens):
            failures.append(
                f"{repo}: {path}: release check at line {step['line'] + 1} must reference "
                "secrets.CURSEFORGE_CORE_API_KEY in its CURSEFORGE_CORE_API_KEY binding"
            )
    for name in RELEASE_STEPS:
        found = workflow_step(text, name)
        if found is None:
            failures.append(f"{repo}: {path}: no `- name: {name}` step; run tools/sync_consumers.py")
            continue
        start, end, indent = found
        if text[start:end] != core_step(name, indent):
            failures.append(f"{repo}: {path}: `{name}` differs from core's; run tools/sync_consumers.py")
    return failures


def canonical_visual_workflow():
    """Failures in this repository's own visual-proof template, the file every consumer copies."""
    path = CORE_ROOT / source(VISUAL_WORKFLOW)
    if not path.is_file():
        return [f"forever-core: {source(VISUAL_WORKFLOW)}: missing"]
    return []


def blob_sha(data):
    """The Git blob object id for `data`, the same SHA a repository tree and the Contents API report."""
    header = f"blob {len(data)}\0".encode()
    return hashlib.sha1(header + data).hexdigest()


def tooling_listing(repo, revision, local):
    """A consumer's forever_tools files as name -> Git blob SHA, from one read of the folder at `revision`.

    Remote reads use the Contents API's directory listing, so 39 files cost one authenticated REST call per consumer
    instead of one per file. The listing carries each blob's object id, which is exact identity: no file body needs to
    be downloaded to compare it with the canonical producer file.
    """
    folder = consumer_path(repo, "tools/forever_tools")
    if local:
        base = local / repo / folder
        if not base.is_dir():
            return None, None
        try:
            return {path.name: blob_sha(path.read_bytes()) for path in base.iterdir() if path.is_file()}, None
        except OSError as error:
            return None, f"could not be read: {error}"
    url = f"https://api.github.com/repos/cjber/{repo}/contents/{quote(folder, safe='/')}?ref={quote(revision, safe='')}"
    try:
        listing = remote_json(url)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None, None
        return None, f"could not be read: {error}"
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        return None, f"could not be read: {error}"
    if not isinstance(listing, list):
        return None, "could not be read: the Contents API did not return a directory listing"
    try:
        return {entry["name"]: entry["sha"] for entry in listing if entry.get("type") == "file"}, None
    except (AttributeError, KeyError, TypeError) as error:
        return None, f"could not be read: malformed directory listing ({error})"


def tooling_sync_problems(repo, revision, local):
    """Every file the canonical forever_tools MANIFEST lists, present and byte-identical in the consumer.

    The visual-proof job imports `visual_proof`, which imports `pkgmeta` and `toc`; checking the manifest the tooling
    sync already maintains keeps this from duplicating that import graph by hand. A consumer that took the workflow
    without the full tooling sync fails here instead of at the job's import.
    """
    manifest = tooling_sync.read_manifest(TOOLING_PACKAGE)
    folder = consumer_path(repo, "tools/forever_tools")
    listing, error = tooling_listing(repo, revision, local)
    if error:
        return [f"{repo}: {folder}: {error}"]
    if listing is None:
        return [f"{repo}: {folder}: missing; sync the full forever_tools package the visual-proof workflow imports"]
    failures = []
    for name in sorted(manifest["files"]):
        path = f"{folder}/{name}"
        canonical = TOOLING_PACKAGE / name
        if not canonical.is_file():
            failures.append(f"forever-core: {canonical}: missing from the canonical MANIFEST file map")
            continue
        expected = blob_sha(canonical.read_bytes())
        actual = listing.get(name)
        if actual is None:
            failures.append(
                f"{repo}: {path}: missing from the full forever_tools sync the visual-proof workflow imports"
            )
        elif actual != expected:
            failures.append(
                f"{repo}: {path}: {actual[:12]} here, {expected[:12]} in the canonical tooling; "
                "sync the full forever_tools package, not the workflow alone"
            )
    extras = sorted(set(listing) - set(manifest["files"]) - {"MANIFEST.json"})
    failures.extend(
        f"{repo}: {folder}/{name}: not in the canonical MANIFEST file map; sync the full forever_tools package"
        for name in extras
    )
    return failures


def check_visual_workflow(repo, revision, local):
    """A consumer's standalone workflow is present, canonical, and has the checker its job imports."""
    failures = []
    target = consumer_path(repo, VISUAL_WORKFLOW)
    data, error = read_consumer(repo, target, revision, local)
    if error:
        failures.append(f"{repo}: {target}: {error}")
    elif data is None:
        failures.append(
            f"{repo}: {target}: missing canonical visual-proof workflow; remove any inline visual-proof job, "
            "then run tools/sync_consumers.py"
        )
    else:
        expected_path = CORE_ROOT / source(VISUAL_WORKFLOW)
        if not expected_path.is_file():
            # `canonical_visual_workflow` already names the missing producer file.
            return failures
        expected = expected_path.read_bytes()
        if digest(data) != digest(expected):
            failures.append(
                f"{repo}: {target}: drifted from {source(VISUAL_WORKFLOW)}: "
                f"consumer {digest(data)[:12]} core {digest(expected)[:12]}"
            )
    return failures + tooling_sync_problems(repo, revision, local)


def check_consumer_gates(repo, revision, local):
    """Read only the consumer-owned typecheck gate, locally or remotely."""
    lints = ("tools/lint_client_calls.py", "tools/lint_wowlua.py")
    if not any(repo in VENDORED.get(script, ()) for script in lints):
        return []
    path = consumer_path(repo, "tools/typecheck.sh")
    data, error = read_consumer(repo, path, revision, local)
    if error:
        return [f"{repo}: {path}: {error}"]
    return [
        f"{repo}: {failure}"
        for failure in check_gate_invocations(repo, data.decode("utf-8", "replace") if data is not None else "")
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--branch", default="main", help="the consumers' branch to compare (default: main)")
    parser.add_argument("--local", type=Path, help="compare checkouts under this directory instead of GitHub")
    arguments = parser.parse_args(argv)

    failures = []
    comparisons = 0
    if VISUAL_WORKFLOW in VENDORED:
        failures += canonical_visual_workflow()
    repos = sorted({repo for consumers in VENDORED.values() for repo in consumers})
    if arguments.local:
        # A local checkout is its own snapshot; the branch name is unused by every local read.
        revisions = {repo: arguments.branch for repo in repos}
    else:
        revisions, resolution_failures = resolve_revisions(repos, arguments.branch)
        failures += resolution_failures
    for path, consumers in VENDORED.items():
        # The visual-proof copy gets its own message and migration check below, so a missing or drifted workflow names
        # the required status instead of only a digest.
        if path == VISUAL_WORKFLOW:
            continue
        mine = (CORE_ROOT / source(path)).read_bytes()
        for repo in consumers:
            if repo not in revisions:
                continue
            comparisons += 1
            target = consumer_path(repo, path)
            try:
                if arguments.local:
                    theirs = (arguments.local / repo / target).read_bytes()
                else:
                    theirs = remote(repo, target, revisions[repo])
            except FileNotFoundError:
                failures.append(f"{repo}: {target}: missing here")
                continue
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    failures.append(
                        f"{repo}: {target}: missing from cjber/{repo}@{arguments.branch} "
                        "(not pushed yet, or a private repo without a token)"
                    )
                else:
                    failures.append(f"{repo}: {target}: could not be read: {error}")
                continue
            except (OSError, urllib.error.URLError, TimeoutError) as error:
                failures.append(f"{repo}: {target}: could not be read: {error}")
                continue
            if digest(theirs) != digest(mine):
                failures.append(f"{repo}: {target}: {digest(theirs)[:12]} here {digest(mine)[:12]}")

    # The copies are checked per file above; these two read the consumer's own config, once per repository.
    pins, pin_failures = read_pins(revisions, arguments.local)
    failures += pin_failures
    failures += check_pins(pins, arguments.local)
    for repo, revision in revisions.items():
        failures += check_packaging(repo, pins.get(repo), revision, arguments.local)
    for repo in VENDORED.get(VISUAL_WORKFLOW, ()):
        if repo in revisions:
            failures += check_visual_workflow(repo, revisions[repo], arguments.local)
    # The published addons are the ones with a visual-proof workflow, and every one of them packages with BigWigs.
    for repo in VENDORED.get(VISUAL_WORKFLOW, ()):
        if repo not in revisions:
            continue
        failures += check_release_gate(repo, revisions[repo], arguments.local)
        failures += check_pr_pin_gate(repo, revisions[repo], arguments.local)
        failures += check_release_steps(repo, revisions[repo], arguments.local)
    # Any consumer's own CI may run the package check; each such step must be authenticated, whether or not the addon
    # publishes a visual-proof workflow.
    for repo, revision in revisions.items():
        failures += check_consumer_gates(repo, revision, arguments.local)
        failures += check_embed(repo, revision, arguments.local)
        failures += check_gazette(repo, revision, arguments.local)
        failures += check_speedpatrol(repo, revision, arguments.local)
        failures += check_version_step(repo, revision, arguments.local)

    if failures:
        print("Consumers differ from this repo:")
        for failure in failures:
            print(f"  {failure}")
        print(
            "Fix the copies with tools/sync_consumers.py; the sync-consumers workflow moves a lagging pin. "
            "Then commit in the consumer repos."
        )
        return 1
    print(f"{comparisons} shared file copies match their consumer repos; pins and packaging agree.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
