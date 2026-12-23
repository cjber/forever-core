"""Check that a game mod's player-visible change carries a reviewed, current visual proof.

The mod counterpart of the WoW addons' visual-proof gate, for the Minecraft, Terraria and Stardew Valley repositories
in cjber/mods. A pull request that changes what a player sees (code, assets, lang or i18n, build inputs or the store
copy) must commit a `.visual-proof.json` recorded for exactly those inputs. The proof names every gallery image with
its sha256 and a reviewer's verdict against the look standard (`mod-look/1`, the game-mod skill's look.md), so a
proof is fresh captures that someone judged, not only files that exist.

The gallery is the tracked and untracked, unignored images under the gallery paths, so a capture that makes a new
image proves it before it is committed; CI's clean checkout holds only committed ones.

Player-visible is every tracked file except the ones in `not_visible`: repository plumbing, tests, scripts, docs
other than the store copy, and the gallery itself (checked image by image instead). The input digest is the sha256
of the sorted `path<TAB>blob` lines of the visible files at HEAD, so committing the proof and its images does not
change it, and any later visible change does. `docs/store.json` counts by its content without the store project ids,
and build.txt, gradle.properties, pack.toml, manifest.json and csproj files omit release versions.
Adding an id or bumping a release version needs no proof.

    python3 tools/mod_visual_proof.py check --base <sha>     # CI: fail a visible change without a current proof
    python3 tools/mod_visual_proof.py check                  # verify the proof whatever changed
    python3 tools/mod_visual_proof.py capture                # run scripts/capture.sh, note what it made
    python3 tools/mod_visual_proof.py capture --only a,b     # retake named gallery shots with CAPTURE_ONLY
    python3 tools/mod_visual_proof.py record --verdicts v.json  # write .visual-proof.json from the capture + review
    python3 tools/mod_visual_proof.py record --keep-unchanged --verdicts v.json  # keep verdicts of untouched images
    python3 tools/mod_visual_proof.py migrate                # move a legacy proof to the current digest scheme

`capture` refuses uncommitted visible changes, runs the capture script (holding the flock named by
`MOD_CAPTURE_LOCK` when set; a capture that waits prints the holder and the wait every minute), and writes a
pending record: the digest, and every gallery capture the run rewrote.
A capture the run did not rewrite is an error, so an old image cannot ride along. `record` joins that record with
the reviewer's verdicts, one per gallery image, and writes the proof; it then verifies it as CI would.
`capture --only` needs an existing valid proof and no player-visible change outside capture sources since its
source commit, retakes only the selected shots, and keeps every untouched shot matching the proof's sha256.

Verdicts file:

    {"reviewer": "model:claude-opus-5-5" | "person:<github login>",
     "coverage": {"verdict": "pass", "note": "every README feature is shown"},
     "images": {"docs/screenshots/a.png": {"checks": {"LOOK-1": "pass", ...}, "note": "what it shows"}}}

The digest rules have a scheme number (`DIGEST_SCHEME`), written into the capture record and the proof, so a digest
mismatch against a record or proof from a tool with other rules names the possible version mismatch: run the tool
from the forever-core commit the repository's workflow pins.

`migrate` moves a proof from a legacy scheme (or from before schemes were recorded) to the current one without
recapturing. It recomputes the old digest at the proof's full `source_commit` with the older rules, requires it to
equal the recorded `input_digest`, validates the result in memory, and atomically replaces only `input_digest`
and `digest_scheme`, leaving the images, verdicts and capture unchanged. It refuses when the source commit is
unavailable or not a full commit ID, the legacy rules are unknown, the recorded digest does not verify, or
player-visible files changed since the source commit. Update a repository's workflow pin from an older forever-core
commit to one that reads digest scheme 4 before migrating, since an older pinned tool rejects the migrated proof
as a digest mismatch.

There is no label or flag that waives the check. Exit status: 0 pass or not required, 1 failure, 2 usage error.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

PROOF = ".visual-proof.json"
SCHEMA = "mod-visual-proof/1"
STANDARD = "mod-look/1"
CAPTURE_CHECKS = [f"LOOK-{n}" for n in range(1, 9)]
ICON_CHECKS = ["LOOK-10"]
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
GALLERY_DIRS = ("docs/screenshots/", "media/")
STORE_JSON = "docs/store.json"
STORE_COPY = {"docs/store.md", STORE_JSON, "docs/curseforge.md"}
STORE_IDS = {"curseforge_project_id", "modrinth_project_id"}  # release plumbing; every other field counts as visible
NOT_VISIBLE_DIRS = ("tests/", "scripts/", "licenses/", "gradle/", "src/test/", "src/gametest/", "docs/", "media/")
NOT_VISIBLE_FILES = {"gradlew", "gradlew.bat"}
# build.txt, gradle.properties and pack.toml; minecraft_version stays
VERSION_LINE = re.compile(r"^\s*(mod_)?version\s*[=:]")
VERSIONED = ("build.txt", "gradle.properties", "pack.toml")  # packwiz: the pack version is release plumbing
MANIFEST = "manifest.json"  # Stardew: the Version field is release plumbing
CSPROJ_VERSIONS = {"Version", "AssemblyVersion", "FileVersion"}  # Stardew: project metadata, never PackageReference
LOCK_POLL_S = 1.0
LOCK_REPORT_S = 60.0
MUTED = {"SDL_AUDIODRIVER": "dummy", "ALSOFT_DRIVERS": "null"}  # MOD-11b: a background game never plays sound
MIN_CAPTURE_WIDTH = 1280  # LOOK-8
ICON_SIZE = 400  # LOOK-10
# Raise it whenever `digest` or `content_id` would give the same tree another value: 1 hid the store ids, 2 also the
# Terraria, Minecraft and Stardew release versions (#1297), 3 also the packwiz pack version (#1302), 4 also the Stardew
# csproj version metadata (#1315).
DIGEST_SCHEME = 4
LEGACY_SCHEMES = (0, 1, 2, 3)  # 0 predates the recorded scheme; 1-3 are the rules pinned for those proofs
REVIEWER = re.compile(r"^(person|model):\S+$")
ZERO_SHA = re.compile(r"^0+$")
FULL_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")  # the full commit ID capture records, SHA-1 or SHA-256


class ProofError(Exception):
    pass


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout


def not_visible(path: str) -> bool:
    """True for a file no player sees: plumbing, tests, scripts, non-store docs, and the gallery itself."""
    if path in STORE_COPY:
        return False
    first = path.split("/", 1)[0]
    if first.startswith("."):
        return True  # .github, .gitignore, .visual-proof.json, editor and tool config
    if "/" not in path and (path.endswith(".md") or path.startswith("LICENSE") or path in NOT_VISIBLE_FILES):
        return True  # README, CHANGELOG, AGENTS and the other root documents
    if path.startswith(NOT_VISIBLE_DIRS):
        return True
    # Only Gradle's harness paths repeat inside subprojects. A production Java package
    # can itself be called media or scripts, and resources can contain wrapper names.
    parts = path.split("/")
    for i, part in enumerate(parts[:-1]):
        if part in ("assets", "src"):
            return part == "src" and parts[i + 1] in ("test", "gametest")
        if part == "gradle" and parts[i + 1] == "wrapper":
            return True
    return parts[-1] in NOT_VISIBLE_FILES


def xml_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def content_id(root: Path, path: str, blob: str) -> str:
    """The blob, or for a file that carries release plumbing what a player sees of it: docs/store.json without the
    project ids, a build.txt, gradle.properties or packwiz pack.toml without its version line, a Stardew manifest
    without its Version, and a csproj without its version metadata in a project PropertyGroup."""
    name = path.rsplit("/", 1)[-1]
    if path == STORE_JSON or name == MANIFEST:
        try:
            data = json.loads(git(root, "cat-file", "blob", blob))
        except json.JSONDecodeError:
            return blob
        if not isinstance(data, dict):
            return blob
        hidden = STORE_IDS if path == STORE_JSON else {"Version"}
        shown = {k: v for k, v in data.items() if k not in hidden}
        return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()
    if name in VERSIONED:
        lines = git(root, "cat-file", "blob", blob).splitlines(keepends=True)
        return hashlib.sha256("".join(line for line in lines if not VERSION_LINE.match(line)).encode()).hexdigest()
    if name.endswith(".csproj"):
        try:
            project = ET.fromstring(git(root, "cat-file", "blob", blob))
        except ET.ParseError:
            return blob
        if xml_name(project.tag) != "Project":
            return blob
        has_version = False
        for group in project:
            if xml_name(group.tag) != "PropertyGroup":
                continue
            for child in list(group):
                if xml_name(child.tag) in CSPROJ_VERSIONS:
                    child.text = None
                    has_version = True
        if not has_version:
            return blob
        return hashlib.sha256(ET.tostring(project, encoding="utf-8")).hexdigest()
    return blob


def tree(root: Path, rev: str = "HEAD") -> dict[str, str]:
    """path -> content id for every file tracked at rev: its blob, or for release plumbing what a player sees of it."""
    out = {}
    for line in git(root, "ls-tree", "-r", "-z", rev).split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            out[path] = content_id(root, path, meta.split()[2])
    return out


def on_disk(root: Path) -> dict[str, str]:
    """The tracked files plus untracked, unignored ones, so a capture that makes a new image can be reviewed."""
    untracked = git(root, "ls-files", "-z", "--others", "--exclude-standard").split("\0")
    return {**tree(root), **{p: "untracked" for p in untracked if p}}


def digest(files: dict[str, str]) -> str:
    lines = "".join(f"{p}\t{files[p]}\n" for p in sorted(files) if not not_visible(p))
    return hashlib.sha256(lines.encode()).hexdigest()


def legacy_not_visible(path: str) -> bool:
    """`not_visible` as digest schemes 0 through 3 applied it, before nested harness paths were understood."""
    if path in STORE_COPY:
        return False
    first = path.split("/", 1)[0]
    if first.startswith("."):
        return True
    if "/" not in path and (path.endswith(".md") or path.startswith("LICENSE") or path in NOT_VISIBLE_FILES):
        return True
    return path.startswith(NOT_VISIBLE_DIRS)


def legacy_content_id(root: Path, path: str, blob: str, scheme: int) -> str:
    """What a tool at digest scheme 0, 1, 2 or 3 hashed for one tracked file."""
    if scheme == 0:
        return blob
    name = path.rsplit("/", 1)[-1]
    if path == STORE_JSON or (scheme >= 2 and name == MANIFEST):
        try:
            data = json.loads(git(root, "cat-file", "blob", blob))
        except json.JSONDecodeError:
            return blob
        if not isinstance(data, dict):
            return blob
        hidden = STORE_IDS if path == STORE_JSON else {"Version"}
        shown = {k: v for k, v in data.items() if k not in hidden}
        return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()
    versioned = ("build.txt", "gradle.properties") if scheme == 2 else VERSIONED if scheme == 3 else ()
    if name in versioned:
        lines = git(root, "cat-file", "blob", blob).splitlines(keepends=True)
        return hashlib.sha256("".join(line for line in lines if not VERSION_LINE.match(line)).encode()).hexdigest()
    return blob


def legacy_digest(root: Path, rev: str, scheme: int) -> str:
    """The input digest a tool at a legacy scheme computed for the tracked files at rev."""
    files = {}
    for line in git(root, "ls-tree", "-r", "-z", rev).split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            files[path] = legacy_content_id(root, path, meta.split()[2], scheme)
    lines = "".join(f"{p}\t{files[p]}\n" for p in sorted(files) if not legacy_not_visible(p))
    return hashlib.sha256(lines.encode()).hexdigest()


def store_json(root: Path) -> dict:
    path = root / STORE_JSON
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def icon_path(root: Path, files: dict[str, str]) -> str | None:
    icon = store_json(root).get("icon") or "media/icon-400.png"
    return icon if icon in files else None


def gallery(root: Path, files: dict[str, str]) -> dict[str, str]:
    """Every image a store or README shows: path -> 'icon' or 'capture'."""
    paths = {p for p in files if p.startswith(GALLERY_DIRS) and p.lower().endswith(IMAGE_SUFFIXES)}
    paths |= {g["file"] for g in store_json(root).get("gallery", []) if g.get("file") in files}
    icon = icon_path(root, files)
    if icon:
        paths.add(icon)
    return {p: "icon" if p == icon else "capture" for p in sorted(paths)}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shot_stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].rsplit(".", 1)[0]


def capture_source(path: str) -> bool:
    """True for a capture harness source file: capture/... or <subproject>/src/capture/... ."""
    if path.startswith("capture/"):
        return True
    parts = path.split("/")
    for i, part in enumerate(parts[:-1]):
        if part == "assets":
            return False
        if part == "src":
            return len(parts) > i + 2 and parts[i + 1] == "capture"
    return False


def parse_only(raw: list[str] | None) -> list[str]:
    """Split comma-separated and repeated --only values, keeping unique non-empty names in order."""
    if not raw or all(not value.strip() for value in raw):
        return []
    names = []
    for value in raw:
        for name in value.split(","):
            name = name.strip()
            if not name:
                raise ProofError("--only has an empty shot name")
            names.append(name)
    return list(dict.fromkeys(names))


def resolve_only(root: Path, files: dict[str, str], names: list[str]) -> list[str]:
    """Resolve --only names to gallery capture paths by path, filename or filename stem."""
    shown = gallery(root, files)
    captures = sorted(p for p, kind in shown.items() if kind == "capture")
    icon = next((p for p, kind in shown.items() if kind == "icon"), None)
    icon_names = (icon, icon.rsplit("/", 1)[-1], shot_stem(icon)) if icon else ()
    selected = set()
    for name in names:
        if icon:
            if name in icon_names:
                raise ProofError(f"--only names the icon {icon}: only gallery capture shots can be selected")
        matches = [p for p in captures if name in (p, p.rsplit("/", 1)[-1], shot_stem(p))]
        if not matches:
            raise ProofError(f"--only {name!r} matches no gallery capture shot")
        if len(matches) > 1:
            raise ProofError(f"--only {name!r} is ambiguous: matches {', '.join(matches)}")
        selected.add(matches[0])
    stems: dict[str, list[str]] = {}
    for p in captures:
        stems.setdefault(shot_stem(p), []).append(p)
    conflicts = {p: [q for q in stems[shot_stem(p)] if q != p] for p in selected if len(stems[shot_stem(p)]) > 1}
    if conflicts:
        details = "; ".join(f"{shot_stem(p)}: {', '.join(paths)}" for p, paths in sorted(conflicts.items()))
        raise ProofError(
            f"--only cannot retake shots with duplicate stems via CAPTURE_ONLY ({details}); run a full capture"
        )
    return sorted(selected)


def existing_proof(root: Path, purpose: str) -> dict:
    """Read and validate the current proof for a subset retake."""
    path = root / PROOF
    if not path.is_file():
        raise ProofError(f"{purpose} requires an existing {PROOF}: run a full capture first")
    try:
        proof = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProofError(f"{purpose} requires a valid {PROOF}: invalid JSON: {exc}") from exc
    problems = shape_problems(proof)
    if problems:
        raise ProofError(f"{purpose} requires a valid {PROOF}: {'; '.join(problems)}")
    if proof.get("digest_scheme") != DIGEST_SCHEME:
        raise ProofError(f"{purpose} requires {PROOF} at digest scheme {DIGEST_SCHEME}.{scheme_mismatch(proof)}")
    return proof


def require_current_proof(root: Path, proof: dict, files: dict[str, str]) -> None:
    """Refuse --only when anything player-visible outside capture sources changed since the proof."""
    if proof["input_digest"] == digest(files):
        return
    source = proof.get("source_commit")
    if not isinstance(source, str) or not has_commit(root, source):
        raise ProofError(
            f"--only requires a full capture: {PROOF} input_digest does not match HEAD and its source commit is"
            " unavailable"
        )
    if digest(tree(root, source)) != proof["input_digest"]:
        raise ProofError(
            f"--only requires a full capture: {PROOF} input_digest does not match its source_commit {source}"
        )
    moved = [p for p in changed(root, source) if not not_visible(p) and not capture_source(p)]
    if moved:
        paths = ", ".join(moved[:10]) + (" ..." if len(moved) > 10 else "")
        raise ProofError(f"--only requires a full capture: player-visible mod files changed since {source}: {paths}")


def proof_image_map(proof: dict) -> dict[str, dict]:
    return {image["path"]: image for image in proof["images"]}


def verify_proof_gallery(root: Path, proof: dict, shown: dict[str, str], when: str) -> None:
    """Require the proof and the checkout gallery to name exactly the same images."""
    proof_paths = set(proof_image_map(proof))
    shown_paths = set(shown)
    missing = sorted(shown_paths - proof_paths)
    extra = sorted(proof_paths - shown_paths)
    if missing or extra:
        details = []
        if missing:
            details.append(f"gallery images missing from {PROOF}: {', '.join(missing)}")
        if extra:
            details.append(f"{PROOF} images missing from the gallery: {', '.join(extra)}")
        raise ProofError(f"--only requires a full capture ({when}): {'; '.join(details)}")


def verify_unchanged_gallery(root: Path, proof: dict, shown: dict[str, str], selected: set[str], when: str) -> None:
    """Require every non-selected gallery image, icon included, to be reviewed and unchanged."""
    images = proof_image_map(proof)
    for p, kind in sorted(shown.items()):
        if p in selected:
            continue
        image = images.get(p)
        if image is None:
            raise ProofError(f"{p} is not in {PROOF} ({when}); run a full capture instead of --only")
        wanted = ICON_CHECKS if kind == "icon" else CAPTURE_CHECKS
        checks = image.get("checks")
        if not isinstance(checks, dict):
            checks = {}
        failed = [c for c in wanted if checks.get(c) != "pass"]
        if failed:
            raise ProofError(
                f"{p} has no passing {', '.join(failed)} in {PROOF} ({when}); run a full capture or review it"
            )
        note = image.get("note")
        if not isinstance(note, str) or not note.strip():
            raise ProofError(f"{p} has an empty review note in {PROOF} ({when}); review it first")
        path = root / p
        if not path.is_file():
            raise ProofError(f"{p} is missing from the checkout ({when}); run a full capture instead of --only")
        size = png_size(path)
        if size is None:
            raise ProofError(f"{p} is not a PNG ({when}); run a full capture instead of --only (LOOK-8)")
        if kind == "icon" and size != (ICON_SIZE, ICON_SIZE):
            raise ProofError(f"{p} icon is {size[0]}x{size[1]}, expected {ICON_SIZE}x{ICON_SIZE} ({when}; LOOK-10)")
        if kind == "capture" and size[0] < MIN_CAPTURE_WIDTH:
            raise ProofError(f"{p} capture is {size[0]} px wide, under {MIN_CAPTURE_WIDTH} ({when}; LOOK-8)")
        if sha256(path) != image["sha256"]:
            raise ProofError(
                f"{p} does not match its recorded {PROOF} sha256 ({when}); run a full capture instead of --only"
            )


def png_size(path: Path) -> tuple[int, int] | None:
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def has_commit(root: Path, rev: str) -> bool:
    probe = ["git", "-C", str(root), "cat-file", "-e", f"{rev}^{{commit}}"]
    return subprocess.run(probe, capture_output=True).returncode == 0


def changed(root: Path, base: str) -> list[str]:
    old, new = tree(root, base), tree(root)
    return sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))


def required(root: Path, base: str) -> list[str]:
    """The changed paths that make a proof necessary; empty when the change shows a player nothing new."""
    shown = set(gallery(root, tree(root))) | set(gallery(root, tree(root, base)))  # base too: a deleted image counts
    return [p for p in changed(root, base) if not not_visible(p) or p in shown or p == PROOF]


def shape_problems(proof: object) -> list[str]:
    """Every reason the proof is malformed or names the wrong schema, review or capture, before digest checks."""
    if not isinstance(proof, dict):
        return [f"{PROOF} is not a proof object"]
    problems = []
    if proof.get("schema") != SCHEMA:
        problems.append(f"schema is {proof.get('schema')!r}, expected {SCHEMA!r}")
    if proof.get("standard") != STANDARD:
        problems.append(f"standard is {proof.get('standard')!r}: review again against {STANDARD}")
    if "digest_scheme" in proof:
        scheme = proof["digest_scheme"]
        if isinstance(scheme, bool) or not isinstance(scheme, int):
            problems.append(f"digest_scheme is {scheme!r}, expected an integer")
    source = proof.get("source_commit")
    if not isinstance(source, str) or FULL_SHA.fullmatch(source) is None:
        problems.append(f"source commit (source_commit) is {source!r}, expected the full commit ID")
    if not isinstance(proof.get("input_digest"), str):
        problems.append(f"input_digest is {proof.get('input_digest')!r}, expected a sha256 string")
    review = proof.get("review")
    if not isinstance(review, dict):
        problems.append("review must be an object")
    else:
        if not REVIEWER.match(str(review.get("reviewer", ""))):
            problems.append("review.reviewer must be 'person:<login>' or 'model:<model id>'")
        coverage = review.get("coverage")
        if not isinstance(coverage, dict):
            problems.append("review.coverage must be an object")
        else:
            note = coverage.get("note")
            if coverage.get("verdict") != "pass" or not isinstance(note, str) or not note.strip():
                problems.append(
                    "review.coverage needs verdict 'pass' and a note on how the gallery covers the README (LOOK-9)"
                )
    capture = proof.get("capture")
    if not isinstance(capture, dict):
        problems.append("capture must be an object")
    elif not (
        isinstance(capture.get("script"), str)
        and capture["script"]
        and isinstance(capture.get("finished_at"), str)
        and capture["finished_at"]
    ):
        problems.append("capture must name the script and when it finished")
    images = proof.get("images")
    if not isinstance(images, list):
        problems.append("images must be a list")
    else:
        seen = set()
        for i, image in enumerate(images):
            if not isinstance(image, dict):
                problems.append(f"images[{i}] must be an object")
                continue
            path = image.get("path")
            if not isinstance(path, str) or not path:
                problems.append(f"images[{i}].path must be a non-empty string")
                continue
            if path in seen:
                problems.append(f"images has more than one entry for {path}")
                continue
            seen.add(path)
            if not isinstance(image.get("sha256"), str):
                problems.append(f"{path}: sha256 must be a string")
            if not isinstance(image.get("checks"), dict):
                problems.append(f"{path}: checks must be an object")
            if not isinstance(image.get("note"), str):
                problems.append(f"{path}: note must be a string")
    return problems


def verify_proof(root: Path, proof: object) -> list[str]:
    """Every reason `proof` does not prove the current checkout; empty when it does."""
    problems = shape_problems(proof)
    if not isinstance(proof, dict):
        return problems
    files = tree(root)
    if proof.get("input_digest") != digest(files):
        source = proof.get("source_commit", "")
        detail = "the source commit is unavailable"
        if isinstance(source, str) and FULL_SHA.fullmatch(source) and has_commit(root, source):
            moved = [p for p in changed(root, source) if not not_visible(p)]
            detail = "no player-visible files changed since the proof was recorded"
            if moved:
                paths = ", ".join(moved[:10]) + (" ..." if len(moved) > 10 else "")
                detail = f"player-visible files changed since the proof was recorded: {paths}"
        advice = scheme_mismatch(proof) or " Capture and review again."
        problems.append(f"input_digest is stale, {detail}.{advice}")
    try:
        shown = gallery(root, on_disk(root))
    except (json.JSONDecodeError, AttributeError, TypeError) as exc:
        problems.append(f"{STORE_JSON} is malformed: {exc}")
        return problems
    images = {}
    raw_images = proof.get("images")
    if isinstance(raw_images, list):
        for image in raw_images:
            if isinstance(image, dict) and isinstance(image.get("path"), str) and image["path"] not in images:
                images[image["path"]] = image
    if "capture" not in shown.values():
        problems.append("the gallery has no capture under docs/screenshots/")
    for p in sorted(set(shown) - set(images)):
        problems.append(f"{p}: in the gallery but not in the proof")
    for p in sorted(set(images) - set(shown)):
        problems.append(f"{p}: in the proof but not a gallery image in the checkout")
    for p, kind in shown.items():
        image = images.get(p)
        if image is None:
            continue
        if image.get("sha256") != sha256(root / p):
            problems.append(f"{p}: sha256 differs from the proof; the reviewed image is not the committed one")
        checks = image.get("checks")
        if not isinstance(checks, dict):
            checks = {}
        wanted = ICON_CHECKS if kind == "icon" else CAPTURE_CHECKS
        failed = [c for c in wanted if checks.get(c) != "pass"]
        if failed:
            problems.append(f"{p}: {', '.join(failed)} not passed")
        note = image.get("note")
        if isinstance(note, str) and not note.strip():
            problems.append(f"{p}: the review note saying what the image shows is empty")
        size = png_size(root / p)
        if size is None:
            problems.append(f"{p}: not a PNG (LOOK-8)")
        elif kind == "icon" and size != (ICON_SIZE, ICON_SIZE):
            problems.append(f"{p}: icon is {size[0]}x{size[1]}, expected {ICON_SIZE}x{ICON_SIZE} (LOOK-10)")
        elif kind == "capture" and size[0] < MIN_CAPTURE_WIDTH:
            problems.append(f"{p}: capture is {size[0]} px wide, under {MIN_CAPTURE_WIDTH} (LOOK-8)")
    return problems


def verify(root: Path) -> list[str]:
    """Every reason the committed proof does not prove HEAD; empty when it does."""
    path = root / PROOF
    if not path.is_file():
        return [f"{PROOF} is missing: run capture, review every image against {STANDARD}, then record"]
    try:
        proof = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"{PROOF} is not JSON: {exc}"]
    return verify_proof(root, proof)


def check(root: Path, base: str | None) -> int:
    if base and not ZERO_SHA.match(base) and has_commit(root, base):  # a force push can leave base unknown: verify
        why = required(root, base)
        if not why:
            print("visual-proof: not required, no player-visible file, gallery image or proof changed")
            return 0
        print(f"visual-proof: required by {', '.join(why[:10])}{' ...' if len(why) > 10 else ''}")
    problems = verify(root)
    for problem in problems:
        print(f"::error::visual-proof: {problem}")
    if not problems:
        print(f"visual-proof: {PROOF} proves this build against {STANDARD}")
    return 1 if problems else 0


def scheme_mismatch(record: dict) -> str:
    """Name incompatible digest rules without assuming they explain every stale proof."""
    scheme = record.get("digest_scheme")
    if scheme == DIGEST_SCHEME:
        return ""
    written = f"digest scheme {scheme}" if scheme else "a tool from before digest schemes were recorded"
    return (
        f" Digest scheme mismatch. The record used {written} and this tool uses scheme {DIGEST_SCHEME}."
        " Run the tool from the forever-core commit the repository's workflow pins."
    )


def pending_path(root: Path) -> Path:
    return Path(git(root, "rev-parse", "--absolute-git-dir").strip()) / "visual-proof-pending.json"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def has_open(pid: int, st: os.stat_result) -> bool:
    """Whether `pid` has the file `st` describes open."""
    try:
        fds = list(Path(f"/proc/{pid}/fd").iterdir())
    except OSError:
        return False
    for fd in fds:
        try:
            other = fd.stat()
        except OSError:
            continue
        if (other.st_dev, other.st_ino) == (st.st_dev, st.st_ino):
            return True
    return False


def lock_holder(handle) -> str:
    """Who holds the flock on `handle`'s file, from /proc/locks; a pid outside this pid namespace is not shown."""
    st = os.fstat(handle.fileno())
    try:
        locks = Path("/proc/locks").read_text().splitlines()
    except OSError:
        locks = []
    # "1: FLOCK  ADVISORY  WRITE 109205 00:2a:1234 0 EOF"; a waiter's line has "->" after the number. The device
    # there is the superblock's, which on btrfs is not the st_dev stat reports, so a lock on this inode number counts
    # only when its pid has this very file open.
    pids = sorted(
        {
            int(f[4])
            for f in (line.split() for line in locks)
            if len(f) > 5 and f[5].endswith(f":{st.st_ino}") and f[4] != "0" and has_open(int(f[4]), st)
        }
    )
    handle.seek(0)
    record = handle.read().strip()
    holders = []
    for pid in pids:
        if f" pid {pid} " in f" {record} ":
            holders.append(record)
            continue
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
        except OSError:
            cmd = ""
        holders.append(f"pid {pid} ({cmd})" if cmd else f"pid {pid}")
    return ", ".join(holders) or "an unknown holder"


def start_ticks(pid: int) -> str:
    """The process's start time in clock ticks (field 22 of /proc/<pid>/stat), empty when it is gone.

    A ticket names it so a reused pid does not keep a dead waiter's ticket alive."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]
    except (OSError, IndexError):
        return ""


def queue_position(queue: Path, mine: str) -> int:
    """1-based place of ticket `mine` among the live tickets in `queue`, oldest first; dead ones are removed."""
    place = 0
    for ticket in sorted(queue.iterdir(), key=lambda t: t.name):
        _, pid, ticks = f"{ticket.name}--".split("-")[:3]
        if not (pid.isdigit() and ticks and start_ticks(int(pid)) == ticks):
            ticket.unlink(missing_ok=True)
            continue
        place += 1
        if ticket.name == mine:
            return place
    return place + 1


def acquire_lock(stack: ExitStack, lock_path: str, root: Path) -> None:
    """Take the exclusive flock in arrival order, polling without blocking so the wait can say who holds it.

    The flock is the mutual exclusion; a ticket in `<lock>.queue/` (arrival time, pid, pid start time) only orders the
    waiters: just the oldest live ticket polls the flock, and a ticket whose pid is gone is skipped. A bare `flock`
    on the file is still excluded by the flock itself. The holder (repository, pid, start time) is written into the
    file once acquired. The wait names the holders the kernel reports, using that record only for the pid it names:
    the record outlives a holder that died, and a bare `flock` takes the lock without writing one."""
    Path(lock_path).parent.mkdir(parents=True, exist_ok=True)
    handle = stack.enter_context(open(lock_path, "a+"))
    queue = Path(f"{lock_path}.queue")
    queue.mkdir(exist_ok=True)
    mine = f"{time.time_ns():020d}-{os.getpid()}-{start_ticks(os.getpid())}"
    (queue / mine).touch()
    stack.callback((queue / mine).unlink, missing_ok=True)
    started = reported = time.monotonic()
    print(f"capture: waiting for {lock_path}", flush=True)
    while True:
        place = queue_position(queue, mine)
        if place == 1:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                pass
        time.sleep(LOCK_POLL_S)
        if time.monotonic() - reported >= LOCK_REPORT_S:
            reported = time.monotonic()
            print(
                f"capture: waited {int(reported - started)}s for {lock_path}, position {place} in the queue,"
                f" held by {lock_holder(handle)}",
                flush=True,
            )
    (queue / mine).unlink(missing_ok=True)
    handle.seek(0)
    handle.truncate()
    handle.write(f"{root.name} pid {os.getpid()} since {now()}\n")
    handle.flush()


def visible_dirty(root: Path) -> list[str]:
    """Player-visible paths in a dirty working tree from `git status --porcelain -z`."""
    entries = iter(git(root, "status", "--porcelain", "-z").split("\0"))
    dirty = []
    for entry in entries:
        if not entry:
            continue
        if entry[:1] in ("R", "C"):
            src = next(entries, "")  # -z puts a rename's source path in the following entry
            if src and not not_visible(src):
                dirty.append(src)
        if not not_visible(entry[3:]):
            dirty.append(entry[3:])
    return dirty


def capture(root: Path, script: str, out: Path, only_raw: list[str] | None = None) -> int:
    head_before = git(root, "rev-parse", "HEAD").strip()
    ref_before = subprocess.run(
        ["git", "-C", str(root), "symbolic-ref", "-q", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    files_before = tree(root, head_before)
    dirty = visible_dirty(root)
    if dirty:
        raise ProofError(f"commit the player-visible changes first, the proof is for HEAD: {', '.join(dirty[:10])}")
    if not (root / script).is_file():
        raise ProofError(f"{script} is missing: every mod needs a capture script (MOD-11)")
    names = parse_only(only_raw)
    only = bool(names)
    with ExitStack() as stack:
        lock_path = os.environ.get("MOD_CAPTURE_LOCK")  # the machine's shared capture queue, when it has one
        if lock_path:
            acquire_lock(stack, lock_path, root)
        shown_before = gallery(root, on_disk(root))
        captures_before = {p for p, kind in shown_before.items() if kind == "capture"}
        proof = None
        if only:
            selected = resolve_only(root, on_disk(root), names)
            proof = existing_proof(root, "--only")
            require_current_proof(root, proof, files_before)
            verify_proof_gallery(root, proof, shown_before, "before capture")
            verify_unchanged_gallery(root, proof, shown_before, set(selected), "before capture")
        shots = selected if only else sorted(captures_before)
        before = {}
        for p in shots:
            path = root / p
            if not path.is_file():
                raise ProofError(f"{p} is missing from the checkout: capture it from the script or remove it")
            before[p] = path.stat().st_mtime_ns
        env = {**os.environ, **MUTED}
        env.pop("CAPTURE_ONLY", None)
        if only:
            env["CAPTURE_ONLY"] = ",".join(shot_stem(p) for p in selected)
        proof_path = root / PROOF
        proof_before = sha256(proof_path) if proof_path.is_file() else None
        subprocess.run([str(root / script)], cwd=root, check=True, env=env)
        head_after = git(root, "rev-parse", "HEAD").strip()
        ref_after = subprocess.run(
            ["git", "-C", str(root), "symbolic-ref", "-q", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        if head_after != head_before:
            raise ProofError(
                f"{script} moved HEAD from {head_before} to {head_after}: capture scripts must not change HEAD"
            )
        if ref_after != ref_before:
            raise ProofError(
                f"{script} changed HEAD ref from {ref_before or 'detached HEAD'} to"
                f" {ref_after or 'detached HEAD'}: capture scripts must not change HEAD"
            )
        dirty_after = visible_dirty(root)
        if dirty_after:
            raise ProofError(f"{script} left uncommitted player-visible changes: {', '.join(dirty_after[:10])}")
        if proof_before is not None and (not proof_path.is_file() or sha256(proof_path) != proof_before):
            raise ProofError(f"{script} modified or deleted {PROOF} during capture")
        shown_after = gallery(root, on_disk(root))
        if only:
            verify_unchanged_gallery(root, proof, {**shown_before, **shown_after}, set(selected), "after capture")
            stale = [p for p in selected if not (root / p).is_file() or (root / p).stat().st_mtime_ns == before[p]]
            if stale:
                raise ProofError(
                    f"{script} did not rewrite the selected shots {', '.join(stale)}: capture them from the script or"
                    " remove them"
                )
        else:
            stale = [p for p in shots if not (root / p).is_file() or (root / p).stat().st_mtime_ns == before[p]]
            if stale:
                raise ProofError(
                    f"{script} did not rewrite {', '.join(stale)}: capture it from the script or remove it"
                )
    images = [{"path": p, "kind": kind, "sha256": sha256(root / p)} for p, kind in shown_after.items()]
    run = os.environ.get("GITHUB_RUN_ID")
    where = (
        f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run}" if run else "local"
    )
    meta = {"script": script, "where": where, "finished_at": now()}
    if only:
        meta["only"] = sorted(selected)
    record = {
        "input_digest": digest(files_before),
        "digest_scheme": DIGEST_SCHEME,
        "source_commit": head_before,
        "capture": meta,
        "images": images,
    }
    out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"capture: {len(images)} gallery images noted in {out}; review each against {STANDARD}, then record")
    return 0


def record(root: Path, pending: Path, verdicts_path: Path, keep_unchanged: bool = False) -> int:
    if not pending.is_file():
        raise ProofError(f"no capture record at {pending}: run capture first")
    run = json.loads(pending.read_text(encoding="utf-8"))
    verdicts = json.loads(verdicts_path.read_text(encoding="utf-8"))
    if run["input_digest"] != digest(tree(root)):
        raise ProofError(f"capture digest is stale. Capture again.{scheme_mismatch(run)}")
    reviewed = verdicts.get("images", {})
    capture_meta = run.get("capture")
    retaken: set[str] = set()
    if isinstance(capture_meta, dict) and "only" in capture_meta:
        only_paths = capture_meta["only"]
        if (
            not isinstance(only_paths, list)
            or not only_paths
            or not all(isinstance(item, str) and item for item in only_paths)
        ):
            raise ProofError(f"{pending}: capture.only must be a non-empty list of capture shot paths")
        capture_paths = {
            image.get("path")
            for image in run.get("images", [])
            if isinstance(image, dict) and image.get("kind") == "capture"
        }
        unknown = [item for item in only_paths if item not in capture_paths]
        if unknown:
            raise ProofError(
                f"{pending}: capture.only names paths that are not capture images in the record: {', '.join(unknown)}"
            )
        retaken = set(only_paths)
    old_images: dict[str, dict] = {}
    old_gallery: dict[str, str] = {}
    if keep_unchanged:
        old = existing_proof(root, "--keep-unchanged")
        require_current_proof(root, old, tree(root))
        try:
            old_gallery = gallery(root, on_disk(root))
        except (json.JSONDecodeError, AttributeError, TypeError) as exc:
            raise ProofError(f"cannot keep unchanged verdicts: {STORE_JSON} is malformed: {exc}") from exc
        verify_proof_gallery(root, old, old_gallery, "--keep-unchanged")
        old_images = {item["path"]: item for item in old["images"]}

    def prior_kind(path: str, image: dict) -> str:
        return old_gallery.get(path, image.get("kind", "capture"))

    def prior_verdict(path: str, image: dict) -> dict:
        prior = old_images.get(path)
        if prior is None:
            raise ProofError(f"{path} has no verdict: review every gallery image")
        if prior.get("sha256") != image["sha256"]:
            raise ProofError(f"{path} changed since {PROOF}; review it or capture again")
        wanted = ICON_CHECKS if prior_kind(path, image) == "icon" else CAPTURE_CHECKS
        checks = prior.get("checks")
        if not isinstance(checks, dict):
            checks = {}
        failed = [c for c in wanted if checks.get(c) != "pass"]
        if failed:
            raise ProofError(f"{path} cannot keep unchanged verdict from {PROOF}: {', '.join(failed)} not passed")
        note = prior.get("note")
        if not isinstance(note, str) or not note.strip():
            raise ProofError(f"{path} cannot keep unchanged verdict from {PROOF}: the review note is empty")
        return prior

    images = []
    for image in run["images"]:
        p = image["path"]
        if sha256(root / p) != image["sha256"]:
            raise ProofError(f"{p} changed since the capture; capture again")
        verdict = reviewed.get(p)
        if verdict is None:
            if not keep_unchanged or p in retaken:
                raise ProofError(f"{p} has no verdict: review every gallery image")
            verdict = prior_verdict(p, image)
        images.append({**image, "checks": verdict.get("checks", {}), "note": verdict.get("note", "")})
    proof = {
        "schema": SCHEMA,
        "standard": STANDARD,
        "input_digest": run["input_digest"],
        "digest_scheme": DIGEST_SCHEME,
        "source_commit": run["source_commit"],
        "capture": run["capture"],
        "review": {
            "reviewer": verdicts.get("reviewer", ""),
            "reviewed_at": now(),
            "coverage": verdicts.get("coverage", {}),
        },
        "images": images,
    }
    problems = verify_proof(root, proof)
    if problems:
        for problem in problems:
            print(f"::error::visual-proof: {problem}")
        return 1
    (root / PROOF).write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    if pending.resolve().is_relative_to(root):
        pending.unlink()  # a downloaded CI capture record; it never belongs in a commit
    print(f"record: wrote {PROOF}; commit it with the images")
    return check(root, None)


def replace_atomically(path: Path, data: bytes) -> None:
    """Write `data` to a sibling temporary file and replace `path` atomically, leaving `path` untouched on failure."""
    mode = path.stat().st_mode & 0o7777
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        try:
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            if fd != -1:
                os.close(fd)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def migrate(root: Path) -> int:
    """Move a legacy proof to the current digest scheme after verifying its old digest at its source commit."""
    path = root / PROOF
    if not path.is_file():
        raise ProofError(f"{PROOF} is missing: nothing to migrate")
    original = path.read_bytes()
    try:
        text = original.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProofError(f"{PROOF} is not UTF-8: {exc}") from exc
    try:
        proof = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProofError(f"{PROOF} is not JSON: {exc}") from exc
    if not isinstance(proof, dict):
        raise ProofError(f"{PROOF} is not a proof object")
    schema = proof.get("schema")
    if schema != SCHEMA:
        raise ProofError(f"cannot migrate {PROOF}: schema is {schema!r}, expected {SCHEMA!r}")
    missing_scheme = "digest_scheme" not in proof
    scheme = None if missing_scheme else proof["digest_scheme"]
    if not missing_scheme and (
        isinstance(scheme, bool)
        or not isinstance(scheme, int)
        or (scheme != DIGEST_SCHEME and scheme not in LEGACY_SCHEMES)
    ):
        raise ProofError(
            f"cannot migrate {PROOF}: digest scheme {scheme!r} (digest_scheme) is not a legacy scheme this tool"
            " knows; it must be an integer"
        )
    problems = shape_problems(proof)
    if problems:
        raise ProofError(f"cannot migrate {PROOF}: {'; '.join(problems)}")
    if scheme == DIGEST_SCHEME:
        print(f"migrate: {PROOF} already uses digest scheme {DIGEST_SCHEME}")
        return 0
    source = proof["source_commit"]
    if not has_commit(root, source):
        raise ProofError(f"cannot migrate {PROOF}: source commit {source!r} is unavailable")
    candidates = LEGACY_SCHEMES if missing_scheme else (scheme,)
    recorded = proof["input_digest"]
    if not any(legacy_digest(root, source, s) == recorded for s in candidates):
        which = "any legacy digest scheme" if missing_scheme else f"digest scheme {scheme}"
        raise ProofError(
            f"cannot migrate {PROOF}: input_digest does not match {source} under {which}; capture and review again"
        )
    new_digest = digest(tree(root, source))
    if digest(tree(root)) != new_digest:
        moved = [p for p in changed(root, source) if not not_visible(p)]
        paths = ", ".join(moved[:10]) + (" ..." if len(moved) > 10 else "")
        detail = f"player-visible files changed since {source}: {paths}" if moved else f"files changed since {source}"
        raise ProofError(f"cannot migrate {PROOF}: {detail}; capture and review again")
    migrated = {**proof, "input_digest": new_digest, "digest_scheme": DIGEST_SCHEME}
    problems = verify_proof(root, migrated)
    if problems:
        for problem in problems:
            print(f"::error::visual-proof: {problem}")
        return 1
    replace_atomically(path, (json.dumps(migrated, indent=2) + "\n").encode("utf-8"))
    print(f"migrate: moved {PROOF} to digest scheme {DIGEST_SCHEME}; commit it")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="the mod repository (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="verify the proof; with --base, only when the change needs one")
    c.add_argument("--base", help="the commit the change is measured from (the PR base or the previous main)")
    cap = sub.add_parser("capture", help="run the capture script and note the gallery it made")
    cap.add_argument("--script", default="scripts/capture.sh")
    cap.add_argument("--out", type=Path, help="where to write the capture record (default: inside .git)")
    cap.add_argument(
        "--only",
        action="append",
        default=[],
        help="retake only these gallery capture shots (path, filename or stem; comma-separated or repeated)",
    )
    rec = sub.add_parser("record", help="write the proof from the capture record and the review verdicts")
    rec.add_argument("--verdicts", type=Path, required=True)
    rec.add_argument("--pending", type=Path, help="a capture record from elsewhere, such as a CI capture artifact")
    rec.add_argument(
        "--keep-unchanged",
        action="store_true",
        help="carry forward existing proof verdicts for images whose sha256 is unchanged",
    )
    sub.add_parser("migrate", help="move a legacy proof to the current digest scheme without recapturing")
    args = parser.parse_args(argv)
    root = args.repo.resolve()
    try:
        if args.command == "check":
            return check(root, args.base)
        if args.command == "capture":
            return capture(root, args.script, args.out or pending_path(root), args.only)
        if args.command == "migrate":
            return migrate(root)
        return record(root, args.pending or pending_path(root), args.verdicts, args.keep_unchanged)
    except (ProofError, subprocess.CalledProcessError, OSError, KeyError, json.JSONDecodeError) as exc:
        print(f"::error::visual-proof: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
