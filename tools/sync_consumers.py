"""Copy this repo's development tooling into the consumer addons' working trees.

Fixing a shared rule is one change here and one command, instead of eight hand-edited copies. Each target file is
overwritten only when its content differs, so a run on an up-to-date checkout touches nothing and every change is
visible in `git status` for the consumer's own PR.

The shared load warning is copied into each addon and wired into its TOC ahead of `Core/Require.lua`. It must
be available even when the loaded ForeverCore cannot provide the API the addon requires.

A consumer whose addon lives below its repo root gets every file
under the addon folder CONSUMER_ROOT names. The visual-proof workflow stays a root file and reaches only the published
addons; its job imports tools/forever_tools/visual_proof.py, so a rollout that changes it also carries the full
forever_tools sync, never the workflow alone.

The release workflow is not a vendored file: each addon keeps its own. A full sync therefore inserts the ForeverCore
release gate directly above the BigWigs packager step in every consumer that has one, idempotently, so a core release
that lands between CI and the upload is still caught. A workflow with no packager step
is left alone and its exact step is printed for the maintainer. The same full sync inserts the release-prep pin gate
(`forever_tools.core_pin --latest-if-release-prep`) into each consumer's CI workflow right after its changelog check,
so a release-prep PR with a stale pin fails before tagging while normal PRs stay unaffected. It also puts the bare
version step (`forever_tools.toc_version`) above each package build in the release and CI workflows, so the zip's TOC
never carries the tag's `v`, wraps each package build in the Addon Gazette steps when the root TOC sets
`## X-AddonGazette: 1` (and unwraps it when the TOC drops the line), sets the `package: speedpatrol@X` line of each
speedpatrol workflow to the version tools/toolchain.json pins, puts the store hold before the tag step and each upload
and passes `CURSEFORGE_CORE_API_KEY` to every release-check step in the release workflow, and removes the retired Wago
store metadata, upload credential and store links from consumer-owned publishing files. It also adds `CLAUDE.md` to
each consumer's `.pkgmeta` ignore list, straight after `AGENTS.md`, because the pointer file must never ship.

"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

from check_consumers import (
    CI_WORKFLOW,
    FLEET_COMMAND,
    PR_PIN_GATE,
    PR_PIN_GATE_COMMAND,
    RELEASE_STEPS,
    SPEEDPATROL_WORKFLOW,
    VERSION_COMMAND,
    changelog_check_step,
    core_step,
    gazette_edit,
    has_pr_pin_gate,
    missing_version_steps,
    pkgmeta_field,
    release_hold_edit,
    release_key_edit,
    speedpatrol_edit,
    speedpatrol_version,
    workflow_step,
)
from check_core_shared import CONSUMER_ROOT, VENDORED, source
from forever_tools import fleet, gazette
from forever_tools.toc import file_line

CORE_ROOT = Path(__file__).resolve().parent.parent
TOOLING_MANIFESTS = ("tools/forever_tools/MANIFEST.json", "tools/forever_sim/MANIFEST.json")
WARNING_MODULE = "Core/ForeverRequire.lua"
FONT_MANIFEST = "tools/font_bindings.json"
LOAD_GUARD = "Core/Require.lua"
VISUAL_WORKFLOW = ".github/workflows/visual-proof.yml"
VISUAL_PROOF_MODULE = "tools/forever_tools/visual_proof.py"
RELEASE_WORKFLOW = ".github/workflows/release.yml"
RELEASE_GATE_NAME = "Verify the ForeverCore pin is core's latest release"
# The step every consumer's release workflow shares: the packager that builds the zip and uploads it. The gate goes
# immediately above it, so nothing but the packager runs between the check and the upload.
PACKAGER_STEP = re.compile(r"^(?P<indent>[ \t]*)- uses: BigWigsMods/packager@", re.MULTILINE)


def consumer_path(repo, path):
    """Where `repo` keeps the vendored `path`, relative to that consumer repo's root."""
    folder = CONSUMER_ROOT.get(repo)
    return f"{folder}/{path}" if folder else path


def digest(data):
    """The hex SHA-256 of `data`, to compare a copy with its source."""
    return hashlib.sha256(data).hexdigest()


def carries_file(root, relative):
    """An existing regular copy reached entirely through this checkout."""
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        return False
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            return False
    return path.is_file()


def tooling_packages(root: Path) -> list[str]:
    """The tooling packages this checkout carries, in a stable order."""
    return [path.split("/")[1] for path in TOOLING_MANIFESTS if carries_file(root, path)]


def warning_toc_edit(root, repo, *, discovered=False):
    """Return the package TOC and its new contents, or None when it already loads the warning."""
    pkgmeta = root / consumer_path(repo, ".pkgmeta")
    if discovered and not carries_file(root, ".pkgmeta"):
        raise ValueError(f"{pkgmeta} must be a regular checkout file")
    package = pkgmeta_field(pkgmeta.read_text(encoding="utf-8"), "package-as")
    if not package:
        raise ValueError(f"{pkgmeta} does not name the addon in package-as")
    toc = root / consumer_path(repo, f"{package}.toc")
    if discovered and not carries_file(root, f"{package}.toc"):
        raise ValueError(f"{toc} must be a regular checkout file")
    text = toc.read_bytes().decode("utf-8")
    lines = text.splitlines(keepends=True)
    entries = [entry.path if (entry := file_line(line)) else "" for line in lines]
    try:
        guard = entries.index(LOAD_GUARD)
    except ValueError as error:
        raise ValueError(f"{toc} does not load {LOAD_GUARD}") from error
    if WARNING_MODULE in entries[:guard]:
        return None
    newline = "\r\n" if lines[guard].endswith("\r\n") else "\n"
    warning = WARNING_MODULE.replace("/", "\\") + newline
    before = "".join(lines[:guard])
    after = "".join(line for line, entry in zip(lines[guard:], entries[guard:], strict=True) if entry != WARNING_MODULE)
    return toc, before + warning + after


def font_digest_edit(root, repo, path, content):
    """`path`'s pinned font-binding digest refreshed to `content`, or None.

    `path` is core's file, vendored into `repo` by this sync, so the addon cannot review it; a digest the addon
    pins for it would otherwise fail the addon's typecheck on every core change to the file (#998). Only the
    digest moves: bindings, notes and every other producer stay exactly as the addon reviewed them.
    """
    manifest = root / consumer_path(repo, FONT_MANIFEST)
    if not manifest.is_file():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    producers = data.get("producers")
    if not isinstance(producers, list):
        return None
    fresh = digest(content)
    stale = [p for p in producers if isinstance(p, dict) and p.get("source") == path and p.get("sha256") != fresh]
    if not stale:
        return None
    for producer in stale:
        producer["sha256"] = fresh
    return manifest, json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def release_gate_step(indent="      "):
    """The release-workflow step that fails a stale pin immediately before the packager uploads."""
    return (
        f"{indent}# A ForeverCore release can land between this commit's CI and this upload, and the zip carries the\n"
        f"{indent}# core its pin names. The package job compares the three copies offline; check --latest here,\n"
        f"{indent}# with nothing between it and the packager.\n"
        f"{indent}- name: {RELEASE_GATE_NAME}\n"
        f"{indent}  env:\n"
        f"{indent}    GH_TOKEN: ${{{{ secrets.GITHUB_TOKEN }}}}\n"
        f"{indent}  run: python3 -m tools.forever_tools.core_pin --latest\n"
    )


def release_gate_edit(root, repo):
    """`(path, updated_text, notice)` for `repo`'s release workflow.

    `updated_text` is None when nothing should be written: the gate is already present, there is no release workflow,
    or no packager step anchors the insertion. `notice` explains a workflow the sync cannot edit.
    """
    path = root / RELEASE_WORKFLOW
    if not path.is_file():
        return None, None, f"{repo}: no {RELEASE_WORKFLOW}; no release gate inserted"
    text = path.read_text(encoding="utf-8")
    if RELEASE_GATE_NAME in text:
        return path, None, None
    packager = PACKAGER_STEP.search(text)
    if packager is None:
        return (
            path,
            None,
            f"{repo}: {RELEASE_WORKFLOW} has no BigWigs packager step; add this before its upload:\n"
            f"{release_gate_step()}",
        )
    return path, text[: packager.start()] + release_gate_step(packager["indent"]) + text[packager.start() :], None


def version_step(indent="      "):
    """The step that writes the bare version into the TOC, so the packager never fills in the tag's `v`."""
    return (
        f"{indent}# The packager fills @project-version@ with the tag, v and all; write the bare version first.\n"
        f"{indent}- name: Write the bare version into the TOC\n"
        f"{indent}  run: python3 -m {VERSION_COMMAND}\n"
    )


def version_step_edit(text):
    """Insert version steps before the builds that need them, preserving the workflow's formatting."""
    missing = list(missing_version_steps(text))
    if not missing:
        return None
    lines = text.splitlines(keepends=True)
    for packager, previous in reversed(missing):
        anchor = packager["line"]
        indent = lines[anchor][: len(lines[anchor]) - len(lines[anchor].lstrip())]
        # Keep the pin gate and its comments together immediately before the packager.
        if previous.get("name") == RELEASE_GATE_NAME:
            anchor = previous["line"]
            while anchor > 0 and lines[anchor - 1].lstrip().startswith("#"):
                anchor -= 1
        lines.insert(anchor, version_step(indent))
    return "".join(lines)


def sync_version_step(root, repo, dry_run):
    """Insert missing version steps in `repo`'s release and CI workflows and count edited files."""
    changed = 0
    for workflow in (RELEASE_WORKFLOW, CI_WORKFLOW):
        path = root / workflow
        if not path.is_file():
            continue
        updated = version_step_edit(path.read_text(encoding="utf-8"))
        if updated is None:
            continue
        changed += 1
        print(f"{repo}: {workflow}: the bare version step")
        if not dry_run:
            path.write_text(updated, encoding="utf-8")
    return changed


def pr_pin_gate_step(indent="      "):
    """The CI step that runs core_pin --latest on pull requests whose CHANGELOG adds a version heading."""
    return (
        f"{indent}# A release-prep pull request adds a new CHANGELOG.md version heading; check --latest here so a\n"
        f"{indent}# stale pin fails the pull request instead of the release workflow after tagging.\n"
        f"{indent}- name: {PR_PIN_GATE}\n"
        f"{indent}  if: github.event_name == 'pull_request'\n"
        f"{indent}  env:\n"
        f"{indent}    BASE: ${{{{ github.base_ref }}}}\n"
        f"{indent}    GH_TOKEN: ${{{{ secrets.GITHUB_TOKEN }}}}\n"
        f'{indent}  run: python3 -m {PR_PIN_GATE_COMMAND} --base "origin/$BASE"\n'
    )


def pr_pin_gate_edit(text):
    """Insert the release-prep pin gate right after the changelog check step, or None when not needed."""
    if has_pr_pin_gate(text):
        return None
    anchor_step = changelog_check_step(text)
    if anchor_step is None:
        return None
    lines = text.splitlines(keepends=True)
    start_line = anchor_step["line"]
    step_indent = len(lines[start_line]) - len(lines[start_line].lstrip())
    indent = lines[start_line][:step_indent]
    insert = start_line + 1
    while insert < len(lines):
        stripped = lines[insert].lstrip(" \t")
        if stripped.strip() and len(lines[insert]) - len(stripped) <= step_indent:
            break
        insert += 1
    while insert > start_line + 1 and not lines[insert - 1].strip():
        insert -= 1
    if insert > 0 and not lines[insert - 1].endswith("\n"):
        lines[insert - 1] += "\n"
    lines.insert(insert, pr_pin_gate_step(indent))
    return "".join(lines)


def sync_pr_pin_gate(root, repo, dry_run):
    """Insert the release-prep pin gate into `repo`'s CI workflow, returning whether it changed."""
    path = root / CI_WORKFLOW
    if not path.is_file():
        return 0
    updated = pr_pin_gate_edit(path.read_text(encoding="utf-8"))
    if updated is None:
        return 0
    print(f"{repo}: {CI_WORKFLOW}: {PR_PIN_GATE}")
    if not dry_run:
        path.write_text(updated, encoding="utf-8")
    return 1


FLEET_HOLD_NAME = "Hold until every Forever addon embeds ForeverCore"


def fleet_hold_step(indent="      "):
    """The release-workflow step that holds an embedding addon's release until every addon embeds core."""
    return (
        f"{indent}# While any published addon still ships the shared top-level ForeverCore folder, removing that\n"
        f"{indent}# addon would take core away from this one (cjber/forever-core#448), so an embedded release waits\n"
        f"{indent}# until every addon embeds.\n"
        f"{indent}- name: {FLEET_HOLD_NAME}\n"
        f"{indent}  env:\n"
        f"{indent}    GH_TOKEN: ${{{{ secrets.GITHUB_TOKEN }}}}\n"
        f"{indent}  run: python3 -m {FLEET_COMMAND}\n"
    )


def fleet_hold_edit(root):
    """The release workflow text with the fleet hold added directly below the pin gate, or None to leave it alone.

    Only a consumer whose root TOC opts in to the embedded core needs it (`check_embed_steps` asks for exactly those),
    and only once the pin gate is there to anchor it, so a full sync inserts the gate first, the hold in the same run.
    """
    path = root / RELEASE_WORKFLOW
    if not path.is_file() or not fleet.opted_in(*fleet.local(root)):
        return None
    text = path.read_text(encoding="utf-8")
    if FLEET_COMMAND in text:
        return None
    gate = re.search(
        rf"^(?P<indent>[ \t]*)- name: {re.escape(RELEASE_GATE_NAME)}\n(?:(?P=indent) .*\n)+", text, re.MULTILINE
    )
    if gate is None:
        return None
    return text[: gate.end()] + fleet_hold_step(gate["indent"]) + text[gate.end() :]


def sync_fleet_hold(root, repo, dry_run):
    """Insert the fleet hold into an embedding `repo`'s release workflow, returning whether it changed."""
    try:
        updated = fleet_hold_edit(root)
    except fleet.FleetUnreadable as error:
        print(f"{repo}: no fleet hold inserted: {error}")
        return 0
    if updated is None:
        return 0
    print(f"{repo}: {RELEASE_WORKFLOW}: the fleet hold")
    if not dry_run:
        (root / RELEASE_WORKFLOW).write_text(updated, encoding="utf-8")
    return 1


def sync_gazette(root, repo, dry_run):
    """Wrap `repo`'s package builds in the Addon Gazette steps when its root TOC opts in, and unwrap them when it does
    not, counting edited files. A checkout with no root TOC to read is left alone; its other checks name that."""
    try:
        opted = gazette.enabled(root)
    except ValueError:
        return 0
    changed = 0
    for workflow in (RELEASE_WORKFLOW, CI_WORKFLOW):
        path = root / workflow
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        updated = gazette_edit(text, workflow == RELEASE_WORKFLOW, opted)
        if updated == text:
            continue
        changed += 1
        print(f"{repo}: {workflow}: the Addon Gazette steps {'added' if opted else 'removed'}")
        if not dry_run:
            path.write_text(updated, encoding="utf-8")
    return changed


def sync_speedpatrol(root, repo, dry_run):
    """Set `repo`'s speedpatrol workflow to the speedpatrol version tools/toolchain.json pins, returning whether it
    changed. A consumer with no such workflow is left alone."""
    path = root / SPEEDPATROL_WORKFLOW
    if not path.is_file():
        return 0
    text = path.read_text(encoding="utf-8")
    updated = speedpatrol_edit(text, speedpatrol_version())
    if updated == text:
        return 0
    print(f"{repo}: {SPEEDPATROL_WORKFLOW}: speedpatrol@{speedpatrol_version()}")
    if not dry_run:
        path.write_text(updated, encoding="utf-8")
    return 1


def sync_release_gate(root, repo, dry_run):
    """Insert the release gate into `repo`'s release workflow, returning whether it changed."""
    path, updated, notice = release_gate_edit(root, repo)
    if notice:
        print(notice)
    if path is None or updated is None:
        return 0
    print(f"{repo}: {RELEASE_WORKFLOW}")
    if not dry_run:
        path.write_text(updated, encoding="utf-8")
    return 1


def without_wago_store(text):
    """Remove the retired publishing channel, preserving wago.tools data attribution.

    These are store metadata keys and Markdown store links, not a keyword filter over game-data sources.
    """
    text = re.sub(r"^##\s*X-Wago-ID\s*:.*(?:\n|$)", "", text, flags=re.MULTILINE | re.IGNORECASE)
    text = re.sub(r"^[ \t]*WAGO_API_TOKEN\s*:.*(?:\n|$)", "", text, flags=re.MULTILINE)
    text = re.sub(r" or\s+\[Wago(?: Addons)?\]\(https://addons\.wago\.io/[^)]+\)", "", text)
    return text.replace("CurseForge and Wago install", "CurseForge installs").replace(
        "CurseForge and Wago", "CurseForge"
    )


def sync_store_channels(root, repo, dry_run):
    """Retire Wago in consumer-owned publishing files during a full sync."""
    addon = root / CONSUMER_ROOT.get(repo, "")
    paths = [root / RELEASE_WORKFLOW, root / "README.md", addon / "docs/curseforge.md", *sorted(addon.glob("*.toc"))]
    changed = 0
    for path in paths:
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8")
        updated = without_wago_store(text)
        if updated == text:
            continue
        changed += 1
        print(f"{repo}: {path.relative_to(root)}")
        if not dry_run:
            path.write_bytes(updated.encode("utf-8"))
    return changed


AGENTS_IGNORE = "AGENTS.md"
CLAUDE_IGNORE = "CLAUDE.md"
IGNORE_KEY = re.compile(r"^ignore:[ \t]*(?:#.*)?$")
IGNORE_ITEM = re.compile(r"^(?P<indent>[ \t]*)-[ \t]+(?P<name>\S+)[ \t]*(?:#.*)?$")


def pkgmeta_ignore_edit(text):
    """`text` with `CLAUDE.md` added after the `ignore:` list's `AGENTS.md` item, or None to leave it alone.

    Only the top-level `ignore:` list counts, and the new item keeps the indentation and line ending of `AGENTS.md`.
    """
    lines = text.splitlines(keepends=True)
    start = next((index for index, line in enumerate(lines) if IGNORE_KEY.match(line.rstrip("\r\n"))), None)
    if start is None:
        return None
    items = []
    for index in range(start + 1, len(lines)):
        line = lines[index].rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        found = IGNORE_ITEM.match(line)
        if found is None:
            break
        items.append((index, found))
    names = {found["name"].strip("'\"") for _index, found in items}
    if CLAUDE_IGNORE in names or AGENTS_IGNORE not in names:
        return None
    index, found = next(entry for entry in items if entry[1]["name"].strip("'\"") == AGENTS_IGNORE)
    line = lines[index]
    newline = "\r\n" if "\r\n" in text else "\n"
    item = f"{found['indent']}- {CLAUDE_IGNORE}"
    if line.rstrip("\r\n") == line:
        lines[index] = line + newline
        lines.append(item)
    else:
        lines.insert(index + 1, item + newline)
    return "".join(lines)


def sync_pkgmeta_ignore(root, repo, dry_run):
    """Ignore `CLAUDE.md` in `repo`'s package, returning whether its `.pkgmeta` changed."""
    path = root / consumer_path(repo, ".pkgmeta")
    if not path.is_file():
        return 0
    text = path.read_bytes().decode("utf-8")
    updated = pkgmeta_ignore_edit(text)
    if updated is None:
        return 0
    print(f"{repo}: {path.relative_to(root)}: {CLAUDE_IGNORE} ignored")
    if not dry_run:
        path.write_bytes(updated.encode("utf-8"))
    return 1


def sync_release_steps(root, repo, dry_run):
    """Replace each of `repo`'s RELEASE_STEPS with core's own, returning whether any changed.

    A missing step goes directly after the one before it. A workflow without the first is
    left alone: it has no manual release to tag.
    """
    path = root / RELEASE_WORKFLOW
    if not path.is_file():
        return 0
    original = text = path.read_text(encoding="utf-8")
    previous = None  # (end, indent) of the step before
    for name in RELEASE_STEPS:
        found = workflow_step(text, name)
        if found is None:
            if previous is None:
                return 0
            start = end = previous[0]
            indent = previous[1]
        else:
            start, end, indent = found
        step = core_step(name, indent)
        if text[start:end] != step:
            print(f"{repo}: {RELEASE_WORKFLOW}: {name}")
            text = text[:start] + step + text[end:]
        previous = (start + len(step), indent)
    if text == original:
        return 0
    if not dry_run:
        path.write_text(text, encoding="utf-8")
    return 1


def sync_release_workflow(root, repo, dry_run, edit, label):
    """Apply a pure release-workflow edit to `repo`, returning whether its workflow changed."""
    path = root / RELEASE_WORKFLOW
    if not path.is_file():
        return 0
    text = path.read_text(encoding="utf-8")
    updated = edit(text)
    if updated == text:
        return 0
    print(f"{repo}: {RELEASE_WORKFLOW}: {label}")
    if not dry_run:
        path.write_text(updated, encoding="utf-8")
    return 1


def sync_release_hold(root, repo, dry_run):
    """Put core's store hold before `repo`'s tag step and each upload, returning whether its workflow changed."""
    return sync_release_workflow(root, repo, dry_run, release_hold_edit, "the store hold")


def sync_release_key(root, repo, dry_run):
    """Pass the Core API key to `repo`'s release check step, returning whether its workflow changed."""
    return sync_release_workflow(root, repo, dry_run, release_key_edit, "the release check Core API key")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkouts", type=Path, help="the directory holding the consumer checkouts")
    parser.add_argument("--dry-run", action="store_true", help="report what would change and write nothing")
    parser.add_argument("--only", action="append", choices=VENDORED, help="sync only this shared path; may be repeated")
    parser.add_argument(
        "--consumer",
        action="append",
        metavar="REPO",
        help=(
            "select a consumer (repeatable). Mapped repositories receive their required files. "
            "Other checkouts with a tooling manifest refresh only the shared files they already carry."
        ),
    )
    arguments = parser.parse_args(argv)

    known_consumers = {repo for consumers in VENDORED.values() for repo in consumers}
    wanted = set(arguments.consumer or ())
    discovered = set()
    for repo in wanted - known_consumers:
        root = arguments.checkouts / repo
        if (
            repo.lower() != "forever-core"
            and repo not in ("", ".", "..")
            and Path(repo).name == repo
            and not root.is_symlink()
            and tooling_packages(root)
        ):
            discovered.add(repo)
    unknown = wanted - known_consumers - discovered
    if unknown:
        parser.error(f"unknown consumer(s): {', '.join(sorted(unknown))}")

    changed = 0
    failures = []
    selected = arguments.only or VENDORED.keys()
    for path in selected:
        # Manifest-discovered addons opt in to each shared file by carrying a copy.
        consumers = (
            *VENDORED[path],
            *(repo for repo in sorted(discovered) if carries_file(arguments.checkouts / repo, path)),
        )
        origin = CORE_ROOT / source(path)
        for repo in consumers:
            if wanted and repo not in wanted:
                continue
            root = arguments.checkouts / repo
            target = root / consumer_path(repo, path)
            if not root.is_dir():
                print(f"{repo}: not checked out under {arguments.checkouts}, skipped")
                continue
            content = origin.read_bytes()
            try:
                toc_edit = (
                    warning_toc_edit(root, repo, discovered=repo in discovered) if path == WARNING_MODULE else None
                )
                if not (target.exists() and digest(target.read_bytes()) == digest(content)):
                    changed += 1
                    print(f"{repo}: {path}")
                    if not arguments.dry_run:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(origin, target)
                refreshed = None
                if repo not in discovered or carries_file(root, FONT_MANIFEST):
                    refreshed = font_digest_edit(root, repo, path, content)
                if refreshed is not None:
                    font_manifest, font_text = refreshed
                    changed += 1
                    print(f"{repo}: {font_manifest.relative_to(root)}: {path} digest")
                    if not arguments.dry_run:
                        font_manifest.write_text(font_text, encoding="utf-8")
                if toc_edit is not None:
                    toc, text = toc_edit
                    changed += 1
                    print(f"{repo}: {toc.relative_to(root)}")
                    if not arguments.dry_run:
                        toc.write_bytes(text.encode("utf-8"))
            except (OSError, ValueError) as error:
                # Reported against this consumer and the run carries on: one addon's missing file once stopped the
                # sync for every consumer after it (#976).
                print(f"{repo}: {path}: {error}", file=sys.stderr)
                failures.append(repo)
    # A full sync also carries the release gate: that workflow is the addon's own, so it is inserted rather than
    # copied, and only when the maintainer asked for everything.
    if arguments.only is None:
        for repo in sorted(known_consumers):
            if wanted and repo not in wanted:
                continue
            root = arguments.checkouts / repo
            if not root.is_dir():
                continue
            try:
                changed += sync_store_channels(root, repo, arguments.dry_run)
                changed += sync_pkgmeta_ignore(root, repo, arguments.dry_run)
                changed += sync_release_gate(root, repo, arguments.dry_run)
                changed += sync_fleet_hold(root, repo, arguments.dry_run)
                changed += sync_pr_pin_gate(root, repo, arguments.dry_run)
                changed += sync_release_steps(root, repo, arguments.dry_run)
                changed += sync_version_step(root, repo, arguments.dry_run)
                # Last: the Gazette steps go directly above each package build, after the version and embed steps.
                changed += sync_gazette(root, repo, arguments.dry_run)
                # After every step that is inserted above a packager, so the hold stays next to the upload.
                changed += sync_release_hold(root, repo, arguments.dry_run)
                changed += sync_release_key(root, repo, arguments.dry_run)
                changed += sync_speedpatrol(root, repo, arguments.dry_run)
            except (OSError, ValueError) as error:
                print(f"{repo}: {RELEASE_WORKFLOW}: {error}", file=sys.stderr)
                failures.append(repo)
    if changed and not arguments.dry_run:
        print("Run each changed consumer's gates and open one PR per consumer for the shared tooling.")
    if changed and VISUAL_WORKFLOW in selected:
        print(
            f"The visual-proof workflow imports {VISUAL_PROOF_MODULE}; its PR must also carry the full forever_tools"
            " sync, or the job fails on import."
        )
    verb = "would change" if arguments.dry_run else "changed"
    print(f"{changed} file(s) {verb}.")
    if failures:
        failed = ", ".join(sorted(set(failures)))
        print(f"{len(set(failures))} consumer(s) failed and left the rest alone: {failed}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
