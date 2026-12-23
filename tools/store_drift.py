"""Report where a mod's live store pages differ from the store copy in its repository.

The repository is the source of truth for every store page: name, summary, description, icon and gallery. This
script reads the live CurseForge page through the CurseForge Core API and the live Modrinth project through the
Modrinth API, compares each field with the repository, and names every field that differs. CurseForge has no API to
write a page, so its drift goes to one issue labelled `store-drift` for the coordinator to apply by hand. Modrinth
drift in the text fields is fixed in place with `--sync-modrinth` once the project is approved; Modrinth writes
are paused while `MODRINTH_WRITES_PAUSED` is True.

Where each field comes from:

- WoW addons: the root TOC's `## Title` (name), `## Notes` (summary) and `## X-Curse-Project-ID`.
- Other mods: `docs/store.json`'s `name`, `summary`, `curseforge_project_id` and `modrinth_project_id`.
- Description: `docs/curseforge.md` on CurseForge when it exists, else `docs/store.md`; `docs/store.md` on Modrinth.
  Lines containing `forever-family` are sync markers, not text.
- Icon: `docs/store.json`'s `icon`, else `media/icon-400.png`.
- Description check: a description that shows a repository path such as `docs/screenshots/a.png` or `media/a.png` as
  text, outside an image or link URL, is an error, because that reads as tooling output on the store page.
- Gallery: `docs/store.json`'s `gallery` list (`file`, `title`, optional `description`) when it has one, else the
  `docs/screenshots/` images the description shows, in order, titled by their alt text, then any more that
  `docs/gallery.md` shows.

Text is compared as the words a reader sees, so Markdown in the repository and the HTML CurseForge stores compare
equal when they read the same. Stores re-encode and resize every image, so images are compared by their pixels at a
small size rather than byte for byte.

    keys run mods-dev -- python3 tools/store_drift.py ~/drive/mods/wow/tweaks-forever
    keys run mods-dev -- python3 tools/store_drift.py ~/drive/mods/minecraft/stillborough --json

Exit status: 0 when the pages match, or when `--issue` recorded the drift; 1 when drift is left unreported; 2 on an
error.
"""

import argparse
import difflib
import io
import json
import os
import re
import sys
import uuid
from dataclasses import asdict, dataclass
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen

MARKER = "forever-family"  # comment lines the family sync keeps in the file; they are not description text
LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
TOC_FIELD = re.compile(r"^## ([\w-]+):\s*(.*?)\s*$", re.M)
COLOUR = re.compile(r"\|c[0-9a-fA-F]{8}|\|r")
SCREENSHOTS = "docs/screenshots/"
# A repository path in a description's text. Image and link URLs are removed first, and a path inside a URL is
# preceded by a slash, so only a path a reader would see on the store page matches.
BARE_PATH = re.compile(r"(?<![\w/.:-])(?:\.{1,2}/)*(?:docs/screenshots|media)/[\w-]+(?:/[\w-]+)*\.\w+")
URL_TARGET = re.compile(
    r"\]\([^)]*\)|^\s*\[[^\]]+\]:\s*\S+|\b(?:src|href)=(?:\"[^\"]*\"|'[^']*'|[^\s>]+)|<https?://[^>]*>|https?://\S+",
    re.M,
)
ISSUE_LABEL = "store-drift"
ISSUE_TITLE = "Store pages differ from the repository"
# Modrinth moderators review a project's text while it is a draft or in review, so CI only edits approved projects.
MODRINTH_SYNCED = {"approved", "unlisted", "private", "archived"}
# All Modrinth writes are paused (cjber/mods#70); lifting the pause is setting this to False, then repinning callers
# of the store-drift action.
MODRINTH_WRITES_PAUSED = True
# Mean per-channel difference, out of 255, at 32x32 px. Store re-encoding (WebP, JPEG, resizing) moves two copies of
# one image by a few levels; two different screenshots differ by tens. A threshold is the right test here because the
# stores never keep the uploaded bytes.
IMAGE_TOLERANCE = 10.0
USER_AGENT = "cjber/forever-core store-drift"


class StoreError(Exception):
    """A store or the repository could not be read."""


@dataclass
class Drift:
    store: str
    field: str
    detail: str


@dataclass
class Image:
    file: str
    title: str
    description: str = ""


@dataclass
class Copy:
    """The store copy a repository holds."""

    repo: str
    name: str
    summary: str
    curseforge_text: str
    modrinth_text: str
    icon: str
    gallery: list[Image]
    curseforge_id: str
    modrinth_id: str


def read(path: Path) -> str:
    return "".join(line for line in path.read_text(encoding="utf-8").splitlines(keepends=True) if MARKER not in line)


def root_toc(root: Path) -> dict[str, str] | None:
    """The fields of the root TOC that names a CurseForge project, or of the first root TOC."""
    tocs = [dict(TOC_FIELD.findall(t.read_text(encoding="utf-8-sig"))) for t in sorted(root.glob("*.toc"))]
    return next((t for t in tocs if "X-Curse-Project-ID" in t), tocs[0] if tocs else None)


def repo_file(ref: str, repo: str) -> str | None:
    """The repository path an image reference points at, for a relative path or this repo's raw GitHub URL."""
    parsed = urlparse(ref)
    if not parsed.scheme:
        return ref.removeprefix("./")
    prefix = f"/{repo}/".lower()
    if parsed.netloc == "raw.githubusercontent.com" and parsed.path.lower().startswith(prefix):
        return parsed.path[len(prefix) :].split("/", 1)[1]  # drop the branch
    return None


def shown_images(markdown: str, repo: str) -> list[Image]:
    found: list[Image] = []
    for alt, ref in IMAGE.findall(markdown):
        path = repo_file(ref, repo)
        if path and path.startswith(SCREENSHOTS) and path not in {i.file for i in found}:
            found.append(Image(path, alt.strip()))
    return found


def bare_paths(markdown: str) -> list[str]:
    """Repository paths such as `docs/screenshots/a.png` shown as text: a store page has no use for them."""
    return BARE_PATH.findall(URL_TARGET.sub(" ", markdown))


def load(root: Path, repo: str, curseforge_id: str = "", modrinth_id: str = "") -> Copy:
    """Read the store copy from a checkout; ids passed in (the repo's variables) must agree with the files."""
    store_json = root / "docs/store.json"
    meta = json.loads(store_json.read_text(encoding="utf-8")) if store_json.exists() else {}
    toc = root_toc(root)
    if meta:
        name, summary = meta.get("name", ""), meta.get("summary", "")
        file_ids = {
            "curseforge": str(meta.get("curseforge_project_id") or ""),
            "modrinth": str(meta.get("modrinth_project_id") or ""),
        }
    elif toc:
        name, summary = COLOUR.sub("", toc.get("Title", "")), COLOUR.sub("", toc.get("Notes", ""))
        file_ids = {"curseforge": toc.get("X-Curse-Project-ID", ""), "modrinth": ""}
    else:
        raise StoreError(f"{root}: no docs/store.json and no TOC, so no store copy to compare")
    ids = {}
    for store, given in (("curseforge", curseforge_id), ("modrinth", modrinth_id)):
        if given and file_ids[store] and given != file_ids[store]:
            raise StoreError(
                f"{store} project id: the repository variable says {given}, the store copy {file_ids[store]}"
            )
        ids[store] = given or file_ids[store]
        # The id goes into an API path that carries the Modrinth token, so it must be a plain id.
        if ids[store] and not re.fullmatch(r"[A-Za-z0-9]+", ids[store]):
            raise StoreError(f"{store} project id {ids[store]!r} is not a plain id")
    if not ids["curseforge"] and not ids["modrinth"]:
        raise StoreError(f"{root}: no CurseForge or Modrinth project id")
    store_md, curseforge_md = root / "docs/store.md", root / "docs/curseforge.md"
    modrinth_text = read(store_md) if store_md.exists() else ""
    curseforge_text = read(curseforge_md) if curseforge_md.exists() else modrinth_text
    for description in (store_md, curseforge_md):
        if description.exists() and (paths := bare_paths(read(description))):
            raise StoreError(
                f"{description} shows repository paths as text ({', '.join(sorted(set(paths)))}); "
                "embed each image as ![alt](raw GitHub URL) with a caption instead"
            )
    if ids["curseforge"] and not curseforge_text:
        raise StoreError(f"{root}: a CurseForge project but no docs/curseforge.md or docs/store.md")
    if ids["modrinth"] and not modrinth_text:
        raise StoreError(f"{root}: a Modrinth project but no docs/store.md")
    if meta.get("gallery"):
        gallery = [Image(g["file"], g.get("title", ""), g.get("description", "")) for g in meta["gallery"]]
    else:
        gallery = shown_images(curseforge_text or modrinth_text, repo)
        if (root / "docs/gallery.md").exists():
            seen = {i.file for i in gallery}
            gallery += [i for i in shown_images(read(root / "docs/gallery.md"), repo) if i.file not in seen]
    return Copy(
        repo=repo,
        name=name,
        summary=summary,
        curseforge_text=curseforge_text,
        modrinth_text=modrinth_text,
        icon=meta.get("icon", "media/icon-400.png"),
        gallery=gallery,
        curseforge_id=ids["curseforge"],
        modrinth_id=ids["modrinth"],
    )


# Text


def normalise(url: str) -> str:
    """CurseForge wraps outgoing links in its linkout redirect, with the destination encoded twice; compare that."""
    parsed = urlparse(url)
    if parsed.path.rstrip("/").endswith("/linkout"):
        url = unquote(parse_qs(parsed.query)["remoteUrl"][0])
    return url.rstrip("/")


def links(markdown: str) -> set[str]:
    return {normalise(url) for url in LINK.findall(markdown)}


def words(text: str) -> list[str]:
    """The words a reader sees, lower case: comments, images, link targets, tags and markup characters go."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    # An ordered list's numbers are markup: the stored page draws the list as <ol>, whose numbers are not text.
    text = re.sub(r"^[ \t]*\d+[.)][ \t]", " ", text, flags=re.M)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[#*_`|>\-]+", " ", unescape(text))
    return re.findall(r"\w+", text.replace("\u2019", "").replace("'", "").lower())


class _Html(HTMLParser):
    """The link and image URLs and the visible text of stored HTML."""

    def __init__(self):
        super().__init__()
        self.urls: set[str] = set()
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if (tag, name) in (("a", "href"), ("img", "src")) and value:
                self.urls.add(normalise(value))

    def handle_data(self, data):
        self.text.append(data)


def html_text(html: str) -> tuple[list[str], set[str]]:
    parser = _Html()
    parser.feed(html)
    return words(" ".join(parser.text)), parser.urls


def text_drift(markdown: str, live_words: list[str], live_urls: set[str]) -> list[str]:
    """How a stored description differs from the repository's Markdown; empty when it reads the same."""
    found = []
    want = words(markdown)
    if want != live_words:
        matcher = difflib.SequenceMatcher(None, want, live_words, autojunk=False)
        _, i1, i2, j1, j2 = next(op for op in matcher.get_opcodes() if op[0] != "equal")
        found.append(
            f"words differ ({len(want)} in the repo, {len(live_words)} on the store), first at word {i1}: "
            f"repo {' '.join(want[i1:i2])[:160]!r}, store {' '.join(live_words[j1:j2])[:160]!r}"
        )
    expected = links(markdown)
    missing, extra = sorted(expected - live_urls), sorted(live_urls - expected)
    if missing or extra:
        found.append(f"links missing {missing}, extra {extra}")
    return found


def plain(text: str | None) -> str:
    return " ".join((text or "").split())


# Images


def fingerprint(data: bytes) -> list[int]:
    """The first frame at 32x32 px over mid grey, as flat RGB values."""
    from PIL import Image as Pil

    with Pil.open(io.BytesIO(data)) as img:
        img.seek(0)
        rgba = img.convert("RGBA")
    flat = Pil.new("RGBA", rgba.size, (128, 128, 128, 255))
    flat.alpha_composite(rgba)
    return list(flat.convert("RGB").resize((32, 32), Pil.Resampling.BOX).tobytes())


def distance(a: list[int], b: list[int]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / len(a)


def gallery_drift(expected: list[tuple[Image, list[int]]], live: list[tuple[str, str, list[int]]]) -> list[str]:
    """Missing, extra, misordered and mistitled images; live entries are (title, description, fingerprint)."""
    # Pair the closest images first across the whole gallery, so two similar screenshots each take
    # their own card instead of the first one claiming the other's.
    pairs = sorted(
        (d, i, j)
        for i, (_, print_) in enumerate(expected)
        for j, (_, _, p) in enumerate(live)
        if (d := distance(print_, p)) <= IMAGE_TOLERANCE
    )
    card: dict[int, int] = {}
    for _, i, j in pairs:
        if i not in card and j not in card.values():
            card[i] = j
    found, matched, used = [], [], set(card.values())
    for i, (image, _) in enumerate(expected):
        if i not in card:
            found.append(f"missing {image.file}")
            continue
        matched.append((image, card[i]))
        title, description, _ = live[card[i]]
        if image.title and plain(image.title) != plain(title):
            found.append(f"title of {image.file}: repo {plain(image.title)!r}, store {plain(title)!r}")
        if image.description and plain(image.description) != plain(description):
            found.append(
                f"description of {image.file}: repo {plain(image.description)!r}, store {plain(description)!r}"
            )
    for j, (title, _, _) in enumerate(live):
        if j not in used:
            found.append(f"extra image {j + 1} on the store, titled {plain(title)!r}")
    positions = [j for _, j in matched]
    if positions != sorted(positions):
        shown = sorted(matched, key=lambda m: m[1])
        found.append("order: the store shows " + ", ".join(i.file.rsplit("/", 1)[-1] for i, _ in shown))
    return found


# Stores


def get(url: str, headers: dict[str, str] | None = None) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urlopen(request, timeout=60) as response:
            return response.read()
    except OSError as error:  # HTTPError and URLError are OSErrors
        raise StoreError(f"GET {urlparse(url).netloc}{urlparse(url).path}: {error}") from error


class Stores:
    """The live pages, read through the stores' own APIs."""

    def __init__(self, curseforge_key: str = "", modrinth_token: str = ""):
        self.curseforge_key = curseforge_key
        self.modrinth_token = modrinth_token

    def curseforge(self, path: str):
        if not self.curseforge_key:
            raise StoreError("set CURSEFORGE_CORE_API_KEY to read CurseForge")
        # CloudFront caches the Core API for minutes, keyed partly on User-Agent, so each read gets a User-Agent of
        # its own and sees the page as stored now.
        headers = {
            "x-api-key": self.curseforge_key,
            "Accept": "application/json",
            "User-Agent": f"{USER_AGENT}/{uuid.uuid4()}",
        }
        return json.loads(get(f"https://api.curseforge.com{path}", headers))["data"]

    def auth(self) -> dict[str, str]:
        return {"Authorization": self.modrinth_token} if self.modrinth_token else {}

    def modrinth(self, project: str) -> dict:
        return json.loads(get(f"https://api.modrinth.com/v2/project/{project}", self.auth()))

    def modrinth_patch(self, project: str, fields: dict) -> None:
        if MODRINTH_WRITES_PAUSED:
            raise StoreError("Modrinth writes are paused")
        if not self.modrinth_token:
            raise StoreError("set MODRINTH_TOKEN to sync Modrinth")
        request = Request(
            f"https://api.modrinth.com/v2/project/{project}",
            data=json.dumps(fields).encode(),
            method="PATCH",
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/json", **self.auth()},
        )
        try:
            with urlopen(request, timeout=60):
                pass
        except OSError as error:
            raise StoreError(f"PATCH Modrinth project {project}: {error}") from error

    def image(self, url: str) -> list[int]:
        return fingerprint(get(url))


def local_print(root: Path, file: str) -> list[int]:
    path = root / file
    if not path.exists():
        raise StoreError(f"{file} is named in the store copy but missing from the repository")
    return fingerprint(path.read_bytes())


def icon_drift(root: Path, copy: Copy, url: str | None, stores: Stores) -> str | None:
    if not url:
        return "the store has no icon"
    if distance(local_print(root, copy.icon), stores.image(url)) > IMAGE_TOLERANCE:
        return f"the store icon differs from {copy.icon}"
    return None


def check_curseforge(copy: Copy, root: Path, stores: Stores) -> list[Drift]:
    mod = stores.curseforge(f"/v1/mods/{copy.curseforge_id}")
    found = []

    def drift(field: str, detail: str | None) -> None:
        if detail:
            found.append(Drift("CurseForge", field, detail))

    if plain(mod["name"]) != plain(copy.name):
        drift("name", f"repo {plain(copy.name)!r}, store {plain(mod['name'])!r}")
    if plain(mod["summary"]) != plain(copy.summary):
        drift("summary", f"repo {plain(copy.summary)!r}, store {plain(mod['summary'])!r}")
    source, stored_source = f"https://github.com/{copy.repo}", (mod.get("links") or {}).get("sourceUrl") or ""
    if normalise(stored_source).lower() != source.lower():
        drift("source link", f"repo {source!r}, store {stored_source!r}")
    description = stores.curseforge(f"/v1/mods/{copy.curseforge_id}/description")
    for detail in text_drift(copy.curseforge_text, *html_text(description)):
        drift("description", detail)
    drift("icon", icon_drift(root, copy, (mod.get("logo") or {}).get("url"), stores))
    expected = [(i, local_print(root, i.file)) for i in copy.gallery]
    live = [
        (s.get("title") or "", s.get("description") or "", stores.image(s["url"])) for s in mod.get("screenshots") or []
    ]
    for detail in gallery_drift(expected, live):
        drift("gallery", detail)
    return found


def modrinth_fields(copy: Copy) -> dict[str, str]:
    return {
        "title": plain(copy.name),
        "description": plain(copy.summary),
        "body": copy.modrinth_text,
        "source_url": f"https://github.com/{copy.repo}",
        "issues_url": f"https://github.com/{copy.repo}/issues",
    }


def modrinth_text_drift(copy: Copy, project: dict) -> dict[str, str]:
    """Each text field Modrinth holds differently from the repository, with how it differs."""
    want, found = modrinth_fields(copy), {}
    for field in ("title", "description", "source_url", "issues_url"):
        if plain(project.get(field)).rstrip("/").lower() != want[field].lower():
            found[field] = f"repo {want[field]!r}, store {plain(project.get(field))!r}"
    body = project.get("body") or ""
    if differences := text_drift(copy.modrinth_text, words(body), links(body)):
        found["body"] = "; ".join(differences)
    return found


def check_modrinth(copy: Copy, root: Path, stores: Stores, sync: bool) -> tuple[list[Drift], list[str]]:
    """The Modrinth drift left after an optional sync, and the fields the sync wrote."""
    project = stores.modrinth(copy.modrinth_id)
    text = modrinth_text_drift(copy, project)
    synced: list[str] = []
    if sync and not MODRINTH_WRITES_PAUSED and text and project.get("status") in MODRINTH_SYNCED:
        want = modrinth_fields(copy)
        stores.modrinth_patch(copy.modrinth_id, {field: want[field] for field in text})
        synced = sorted(text)
        project = stores.modrinth(copy.modrinth_id)
        text = modrinth_text_drift(copy, project)
    found = [Drift("Modrinth", field.replace("_", " "), detail) for field, detail in text.items()]
    if detail := icon_drift(root, copy, project.get("icon_url"), stores):
        found.append(Drift("Modrinth", "icon", detail))
    ordered = sorted(project.get("gallery") or [], key=lambda g: g.get("ordering", 0))
    expected = [(i, local_print(root, i.file)) for i in copy.gallery]
    live = [
        (g.get("title") or "", g.get("description") or "", stores.image(g.get("raw_url") or g["url"])) for g in ordered
    ]
    found += [Drift("Modrinth", "gallery", d) for d in gallery_drift(expected, live)]
    return found, synced


def check(copy: Copy, root: Path, stores: Stores, sync_modrinth: bool = False) -> tuple[list[Drift], list[str]]:
    found: list[Drift] = []
    synced: list[str] = []
    if copy.curseforge_id:
        found += check_curseforge(copy, root, stores)
    if copy.modrinth_id:
        modrinth, synced = check_modrinth(copy, root, stores, sync_modrinth)
        found += modrinth
    return found, synced


# Report


def report(copy: Copy, found: list[Drift]) -> str:
    pages = [f"CurseForge project {copy.curseforge_id}"] if copy.curseforge_id else []
    pages += [f"Modrinth project {copy.modrinth_id}"] if copy.modrinth_id else []
    lines = [
        f"The live store pages ({', '.join(pages)}) differ from the store copy on main:",
        "",
        "| Store | Field | Difference |",
        "| --- | --- | --- |",
    ]
    lines += [
        "| " + " | ".join(cell.replace("|", "\\|") for cell in (d.store, d.field, d.detail)) + " |" for d in found
    ]
    lines += [
        "",
        "The repository is the source of truth: fix whichever side is wrong. A repository change goes through a PR. On",
        "CurseForge the coordinator applies the repository copy through fastbrowse, one page at a time. On Modrinth CI",
        "syncs the name, summary, description and links once the project is approved, and the coordinator uploads the",
        "icon and gallery through the Modrinth API. Modrinth writes are paused while MODRINTH_WRITES_PAUSED is True.",
        "",
        "The store-drift workflow updates this issue when the drift changes and closes it once the pages match.",
    ]
    return "\n".join(lines) + "\n"


class GitHub:
    def __init__(self, repo: str, token: str):
        self.repo, self.token = repo, token

    def call(self, method: str, path: str, body: dict | None = None):
        request = Request(
            f"https://api.github.com/repos/{self.repo}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": USER_AGENT,
            },
        )
        with urlopen(request, timeout=60) as response:
            data = response.read()
        return json.loads(data) if data else None


def update_issue(github: GitHub, body: str | None) -> str:
    """Open, rewrite or close the repository's one store-drift issue; a body of None means the pages match."""
    issues = github.call("GET", f"/issues?state=open&labels={ISSUE_LABEL}&per_page=10")
    issue = next((i for i in issues if "pull_request" not in i), None)
    if body is None:
        if not issue:
            return "no store-drift issue open"
        github.call(
            "POST", f"/issues/{issue['number']}/comments", {"body": "The store pages match the repository again."}
        )
        github.call("PATCH", f"/issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
        return f"closed #{issue['number']}"
    if issue:
        if issue["body"] == body:
            return f"#{issue['number']} is current"
        github.call("PATCH", f"/issues/{issue['number']}", {"body": body})
        return f"updated #{issue['number']}"
    try:
        github.call(
            "POST",
            "/labels",
            {"name": ISSUE_LABEL, "color": "d93f0b", "description": "A store page differs from the repo"},
        )
    except HTTPError as error:
        if error.code != 422:  # the label exists
            raise
    created = github.call("POST", "/issues", {"title": ISSUE_TITLE, "body": body, "labels": [ISSUE_LABEL]})
    return f"opened #{created['number']}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("root", type=Path, help="the mod's checkout")
    parser.add_argument(
        "--repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="owner/name (default: cjber/<folder>)"
    )
    parser.add_argument("--curseforge-id", default="", help="the repository's CURSEFORGE_PROJECT_ID variable, if set")
    parser.add_argument("--modrinth-id", default="", help="the repository's MODRINTH_PROJECT_ID variable, if set")
    parser.add_argument("--sync-modrinth", action="store_true", help="write drifted Modrinth text fields first")
    parser.add_argument("--issue", action="store_true", help="open, update or close the store-drift issue")
    parser.add_argument("--json", action="store_true", help="print the drift as JSON")
    args = parser.parse_args()

    repo = args.repo or f"cjber/{args.root.resolve().name}"
    stores = Stores(os.environ.get("CURSEFORGE_CORE_API_KEY", ""), os.environ.get("MODRINTH_TOKEN", ""))
    try:
        copy = load(args.root, repo, args.curseforge_id, args.modrinth_id)
        # Without a token Modrinth is only read, so its drift is reported instead of failing the sync.
        found, synced = check(copy, args.root, stores, args.sync_modrinth and bool(stores.modrinth_token))
    except StoreError as error:
        print(f"store-drift: {error}", file=sys.stderr)
        return 2
    for field in synced:
        print(f"Modrinth {field}: synced from the repository")
    if args.json:
        print(json.dumps({"repo": repo, "drift": [asdict(d) for d in found]}, indent=2))
    else:
        print("\n".join(f"{d.store} {d.field}: {d.detail}" for d in found) or f"{repo}: the store pages match")
    if args.issue:
        print(update_issue(GitHub(repo, os.environ["GITHUB_TOKEN"]), report(copy, found) if found else None))
        return 0
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
