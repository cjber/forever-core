"""Audit the ForeverCore copies in the latest GitHub and CurseForge consumer releases."""

import argparse
import json
import os
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from check_consumers import read_pkgmeta, remote_json, root_toc

# check_consumers loads the producer tooling onto sys.path.
from forever_tools import core_archive, core_pin  # noqa: E402
from release_consumers import CF_FILES, curseforge_get
from released_consumers import (
    OWNER,
    ReleasedError,
    addon_assets,
    addon_folders,
    consumer_repos,
    discover_tooling_repos,
    download,
    extract,
    latest_release,
)

CORE_REPO = "forever-core"
MIN_CORE = "v1.15.0"
# A core released this shortly before a file was published may not have reached that addon's pin yet.
GRACE = timedelta(hours=24)
CF_APPROVED = 4
CF_RELEASE = 1
CF_FOREVER = 88568  # The Forever game-version type in BigWigs packager v2.7.0.
ISSUE_TITLE = "Store releases ship outdated ForeverCore"
READ_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    RuntimeError,
    zipfile.BadZipFile,
)


def discover():
    return consumer_repos(discover_tooling_repos(strict=True))


class NoApprovedRelease(ReleasedError):
    """The project has published no approved Forever file yet, such as a new project in moderation."""


def moment(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def curseforge_asset(project, *, key=None, fetch=curseforge_get):
    """Resolve the newest stable Forever file players can download from this project, through the Core API."""
    key = key or os.environ.get("CURSEFORGE_CORE_API_KEY")
    if not key:
        raise ReleasedError("CURSEFORGE_CORE_API_KEY is not set; cannot read the CurseForge files")
    files = []
    index = 0
    while True:
        page = fetch(CF_FILES.format(project=project, index=index), key)
        files.extend(page["data"])
        index = len(files)
        if not page["data"] or index >= page["pagination"]["totalCount"]:
            break
    stable = [
        item
        for item in files
        if item["releaseType"] == CF_RELEASE
        and item["fileStatus"] == CF_APPROVED
        and item["isAvailable"]
        and any(version["gameVersionTypeId"] == CF_FOREVER for version in item["sortableGameVersions"])
    ]
    if not stable:
        raise NoApprovedRelease(f"CurseForge project {project} has no approved Forever release")
    newest = max(stable, key=lambda item: moment(item["fileDate"]))
    return {
        "name": newest["fileName"],
        "browser_download_url": newest["downloadUrl"],
        "published_at": newest["fileDate"],
    }


def core_releases():
    """Every published stable ForeverCore release as `(tag, published_at)`."""
    url = f"https://api.github.com/repos/{OWNER}/{CORE_REPO}/releases?per_page=100&page="
    listing = []
    page = 1
    while True:
        batch = remote_json(f"{url}{page}")
        listing.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return [
        (item["tag_name"], moment(item["published_at"]))
        for item in listing
        # The 0.x releases predate the version format and MIN_CORE.
        if not item["draft"] and not item["prerelease"] and not item["tag_name"].startswith("v0.")
    ]


def required_core(releases, built):
    """The core a file published at `built` had to carry: the newest one already out for GRACE, or None.

    A core release alone never re-releases an addon (it ships with the addon's next player-facing release), so a file
    is only stale when it was built without a core that already existed.
    """
    out = [tag for tag, published in releases if built - published >= GRACE]
    return max(out, key=core_archive.version, default=None)


def inspect_package(folder, latest, *, required, awaiting_approval=False):
    copies, failures = core_archive.inspect(folder)
    addons = addon_folders(folder)
    if not addons:
        failures.append("package contains no addon folder")
    projects = set()
    embedded = False
    for name, addon in addons:
        toc = (addon / f"{name}.toc").read_bytes()
        project = core_pin.toc_fields(toc).get("x-curse-project-id")
        if project:
            projects.add(int(project))
        if core_pin.embeds(toc):
            embedded = True
            expected = f"{name}/Libs/ForeverCore".casefold()
            if not any(copy.path.casefold() == expected for copy in copies):
                failures.append(f"{name}: opted in to embedding but is missing Libs/ForeverCore")
    if not copies:
        failures.append("package carries no ForeverCore")
    for copy in copies:
        version = core_archive.version(copy.tag)
        if copy.layout == "bridge" and embedded:
            failures.append(f"{copy.path}: embed-only package still installs a top-level ForeverCore")
        if awaiting_approval:
            continue
        if version < core_archive.version(MIN_CORE):
            failures.append(f"{copy.path}: {copy.tag} is below the minimum {MIN_CORE}")
        # A top-level install overwrites every other addon's core, so it has to be the latest.
        wanted = latest if copy.layout == "bridge" else required
        if wanted and version < core_archive.version(wanted):
            failures.append(f"{copy.path}: {copy.tag} is older than {wanted}")
    report = ", ".join(f"{copy.layout} {copy.tag} ({copy.path})" for copy in copies) or "no readable ForeverCore copies"
    return report, failures, projects


def project_lookup(repo):
    """Find the project on main when the GitHub archive cannot provide its TOC."""
    path, pkgmeta, error = read_pkgmeta(repo, "main", None)
    if error:
        raise ReleasedError(f"{path}: {error}")
    _folder, toc, error = root_toc(repo, pkgmeta or "", "main", None, path)
    if error:
        raise ReleasedError(error)
    project = core_pin.toc_fields(toc).get("x-curse-project-id")
    if not project:
        return None
    return int(project)


def audit(
    cache,
    *,
    now,
    repos=discover,
    release=latest_release,
    releases=core_releases,
    fetch_asset=download,
    cf_asset=curseforge_asset,
    lookup_project=project_lookup,
):
    reports, failures = [], []
    try:
        history = releases()
        latest = max((tag for tag, _published in history), key=core_archive.version)
        names = repos()
        if not names:
            raise ReleasedError("no consumer repositories discovered")
    except READ_ERRORS as error:
        return reports, [f"Could not establish audit inputs: {error}"]

    for repo in names:
        projects = set()
        release_tag = "(unavailable)"
        assets = []
        recent_github = False
        built = now
        github_failures = []
        try:
            github = release(repo)
            if github is None:
                # Nothing is published, so no player download can carry a ForeverCore.
                reports.append(f"{repo}: no published release")
                continue
            if not github.get("tag_name"):
                raise ReleasedError("latest published release unavailable")
            release_tag = github["tag_name"]
            assets = addon_assets(github)
            if not assets:
                raise ReleasedError(f"{release_tag} ships no downloadable addon archive")
            if github.get("published_at"):
                built = published = moment(github["published_at"])
                recent_github = timedelta(0) <= now - published < GRACE
        except READ_ERRORS as error:
            github_failures.append(f"{repo} GitHub {release_tag}: {error}")

        for index, asset in enumerate(assets):
            label = f"{repo} GitHub {release_tag} ({asset['name']})"
            try:
                archive = fetch_asset(asset, cache / f"{repo}-{index}.github")
                folder = cache / f"{repo}-{index}-github"
                extract(archive, folder)
                report, problems, asset_projects = inspect_package(
                    folder, latest, required=required_core(history, built)
                )
                projects.update(asset_projects)
                reports.append(f"{label}: {report}")
                github_failures.extend(f"{label}: {problem}" for problem in problems)
            except READ_ERRORS as error:
                github_failures.append(f"{label}: {error}")
        failures.extend(github_failures)
        github_names = {asset["name"] for asset in assets}
        if not projects:
            try:
                project = lookup_project(repo)
            except READ_ERRORS as error:
                failures.append(f"{repo} CurseForge: {error}")
            else:
                if project is None:
                    reports.append(f"{repo}: no CurseForge project declared; GitHub-only")
                else:
                    projects.add(project)

        for project in sorted(projects):
            try:
                cf = cf_asset(project)
            except NoApprovedRelease as error:
                # A new CurseForge project waits for its first moderation approval, which no GitHub archive can show
                # during the same grace a re-release gets. Past that, the missing file is a real audit failure.
                if recent_github and not github_failures:
                    reports.append(
                        f"{repo} CurseForge project {project}: awaiting initial approval for GitHub {release_tag}"
                    )
                else:
                    failures.append(f"{repo} CurseForge project {project}: {error}")
                continue
            except READ_ERRORS as error:
                failures.append(f"{repo} CurseForge project {project}: {error}")
                continue
            try:
                archive = fetch_asset(cf, cache / f"{repo}-{project}.curseforge", request=urllib.request.Request)
                folder = cache / f"{repo}-{project}-curseforge"
                extract(archive, folder)
                file_name = cf["name"]
                mismatch = bool(github_names) and file_name not in github_names
                awaiting_approval = mismatch and recent_github and not github_failures
                report, problems, _projects = inspect_package(
                    folder,
                    latest,
                    required=required_core(history, moment(cf["published_at"])),
                    awaiting_approval=awaiting_approval,
                )
                reports.append(f"{repo} CurseForge {file_name} (GitHub {release_tag}): {report}")
                if mismatch and not awaiting_approval:
                    expected = ", ".join(sorted(github_names))
                    problems.append(f"file-name parity mismatch with GitHub {release_tag}: expected one of {expected}")
                failures.extend(f"{repo} CurseForge {file_name}: {problem}" for problem in problems)
            except READ_ERRORS as error:
                failures.append(f"{repo} CurseForge project {project}: {error}")
    return reports, failures


def issue_api(path, method="GET", data=None):
    token = os.environ["GITHUB_TOKEN"]
    request = urllib.request.Request(
        f"https://api.github.com/repos/{OWNER}/{CORE_REPO}/{path}",
        data=None if data is None else json.dumps(data).encode(),
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def update_issue(failures, *, api=issue_api):
    body = "\n".join(["The latest store audit failed.", "", *(f"- {failure}" for failure in failures)])
    page = 1
    while True:
        issues = api(f"issues?state=open&per_page=100&page={page}")
        for issue in issues:
            if "pull_request" not in issue and issue["title"] == ISSUE_TITLE:
                if issue.get("body") != body:
                    api(f"issues/{issue['number']}", "PATCH", {"body": body})
                return
        if len(issues) < 100:
            api("issues", "POST", {"title": ISSUE_TITLE, "body": body})
            return
        page += 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--update-issue", action="store_true")
    args = parser.parse_args(argv)
    args.cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="store-core-", dir=args.cache) as directory:
        reports, failures = audit(
            Path(directory),
            now=datetime.now(timezone.utc),
        )
    for report in reports:
        print(report)
    for failure in failures:
        print(failure, file=sys.stderr)
    if failures and args.update_issue:
        try:
            update_issue(failures)
        except READ_ERRORS as error:
            print(f"Could not record the audit issue: {error}", file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
