---
name: wow-addon-publish
description: "Use in a WoW addon repo (a .toc at the root; cjber's WoW: Forever addons such as tweaks-forever, skillup-forever, legacy-forever, shortest-path-forever) to publish it on CurseForge and GitHub, prepare a new store project or apply a store-drift issue's description, logo or gallery change (CurseForge store safety), or cut a release that uploads to CurseForge and GitHub. Not for non-WoW repos."
---

# Publish a WoW addon to CurseForge and GitHub

The pipeline is: a CurseForge project → its ID in the TOC → a signed `v*` tag → the BigWigs
packager uploads to GitHub and CurseForge. Agents write to the store in two ways only: that
release upload, and the coordinator's own session creating and editing project pages (Store updates).

## Store safety

A CurseForge ban takes down every addon on the account, so this section outranks the rest of the skill and any
sweep (the mods workspace `AGENTS.md` `## Store safety` is the full rule).

- Agents reach CurseForge through the release upload in CI, Core API reads (`api.curseforge.com`), and the
  coordinator's project creation and page edits through fastbrowse at human pace (Store updates). Never read its website pages or
  `/api/v1` endpoints from a script: Overwolf's terms forbid access "through automated or non-human means".
  Comments are the user's.
- One project per addon; game flavors are files of that project, never projects of their own.
- Any two CurseForge uploads are at least 2 hours apart across the whole account, every game together; the one
  exception is the rollback of a regression two players reported. `release_check.py` and
  `tools/release_consumers.py` check this against every project's newest file. Other upload routes are not
  checked, two releases started close together can both pass, and the check has no rollback override, so start
  one at a time. A consumer addon enforces it only once it has synced this tooling, so land the consumer syncs
  before the store hold is lifted.
- Every release has a player-facing changelog entry. A release whose only change is the ForeverCore pin waits
  for the addon's next player-facing release.
- Donation and portfolio links sit at the bottom of the description; comments never point at other projects.

Never enter passwords, API keys or tokens into a page, never log in for the user, never print a secret.
If a token is missing, ask the user to run, in their own terminal (not `!`: it has no TTY, so gh's hidden
prompt reads empty stdin and stores an empty secret), `gh secret set <NAME> -R <owner>/<repo>`, or
`--body "$VAR"` when the key is in a variable. The upload token's name is exactly `CF_API_KEY`, and the Core API read
key's is `CURSEFORGE_CORE_API_KEY`. An empty secret shows as a blank rather than `***` in the release log.

## 1. Repo prerequisites

- `.github/workflows/release.yml` on `push: tags: ["v*"]` running `BigWigsMods/packager` (pinned by SHA)
  with `CF_API_KEY` and `GITHUB_OAUTH: ${{ secrets.GITHUB_TOKEN }}`, and
  `permissions: contents: write`. Copy it from `cjber/skillup-forever` rather than writing one. `release.yml` also
  needs `CURSEFORGE_CORE_API_KEY`, a Core API key for reads, distinct from the `CF_API_KEY` upload token.
- Release notes = this version's rendered changelog entry (`tools/changelog.py <tag>`, also in skillup-forever),
  prose style, `## [x.y.z] - YYYY-MM-DD` headings. API changes go under an optional `### For addon authors`
  subsection after the player bullets; the notes carry it to GitHub and CurseForge as written.
- A `package` CI job builds with the packager's `-d -z` and runs `tools/check_package.py`
  (`wow-forever-addon` WFA-15), so `.pkgmeta` drift fails before a tag, not after an upload.
- `docs/curseforge.md`: the store description, pitched and worded per `wow-forever-addon` WFA-23/24
  (`voice.md`); run its `check_copy.py docs/curseforge.md README.md` before every paste (Markdown; screenshots referenced by
  `raw.githubusercontent.com/<owner>/<repo>/main/docs/screenshots/*.png`). Make screenshots with the
  `wow-mock-screenshots` skill.
- Check secrets exist: `gh secret list -R <owner>/<repo>` (names only; that is enough).

## Requiring ForeverCore

Every Forever addon depends on ForeverCore, the suite's shared library, and ships it inside its own release zip.
In the TOC:

```toc
## OptionalDeps: ForeverCore
## X-Forever-Core: v1.4.1
```

Never name ForeverCore in `## Dependencies`: the client would skip the addon when core is missing, and the player would
see nothing. As an optional dependency it loads first when installed. Without it, an addon that embeds core runs on its
own copy and shows no install prompt.

The addon embeds ForeverCore: its TOC also sets `## X-Forever-Core-Embed: 1`, and the embed step copies the release
`tools/forever-core.txt` pins under `Libs/ForeverCore/` at package time. `.pkgmeta` lists core as an embedded library
and ships no top-level ForeverCore folder:

```yaml
embedded-libraries:
  - forevercore
```

Inspect the published CurseForge file relation: project 1796337 must be `embeddedLibrary`, so the app links core on the
project page without installing it as required. Core's `docs/dependency-transition.md` is the source for this layout.

Keep `## X-Forever-Core:` and the tag in `tools/forever-core.txt` equal; `tools/check_consumers.py` fails a mismatch, a
top-level ForeverCore external or `move-folders` rule, a relation for core other than `embedded-libraries`, a TOC that
names core in `## Dependencies`, one without `## OptionalDeps: ForeverCore`, and a release workflow without the fleet
hold (`python3 -m tools.forever_tools.fleet`) before its packager; the addon's own `core_pin` gate checks the same
packaging. The field is what
a sibling addon reads at load to name an out-of-date ForeverCore. ForeverCore's CurseForge page is
`forevercore` (project 1796337; `forever-core` belongs to someone else). Do not
copy its runtime files into the addon.

Every core release reaches players through each addon's own release, because each carries its own copy. Without an installed standalone the
highest embedded copy runs. An installed older standalone (1.15.0 and earlier) is adopted for the session instead,
and the player sees a notice once per standalone version to update or disable it. Core's sync PR moves `tools/forever-core.txt` and the TOC field and adds `changes/forever-core-sync.md` under
`### Changed`, never a dated pin-only release entry, so the core ships in the addon's own next player-facing release (CurseForge
Fair Play: none for a pin-only change). `tools/release_consumers.py` skips a consumer whose only pending change is that
fragment. Otherwise it dispatches the addon's own `release.yml` once full CI on main is green, one consumer a run,
skipping it while the tag exists or pending fragments remain in `changes/`, and waiting while the account's spacing
is not met or any consumer's release is queued, running or under 2 hours old. A consumer whose `CHANGELOG.md` still has notes under
`## [Unreleased]` also defers the release; the shared bullet joins those notes. Do not delete or edit a marked entry
by hand; a release published without the new core
leaves that addon's zip with an old copy. The `CONSUMER_SYNC_TOKEN` secret needs Actions write on the consumers, because
dispatching their release is a workflow run.

While a store pause or moderation notice stands, `store-hold.json` on ForeverCore's main holds releases: the
dispatcher waits, `release_check.py` refuses, and `release.yml` reads the file again before it tags and before it
uploads. Set `"held": false` only once the pause has cleared as the mods
workspace's `## Store safety` says.

The hold does not reach these, so push no tag and start no release for them while it stands:

- a consumer whose sync PR has not merged the hold step and checker;
- a tag pushed on a commit older than that merge, which runs that commit's own workflow;
- a repository whose `release.yml` runs neither, such as spec-renamer;
- store writes outside `release.yml`: project pages, images and Modrinth.

## 2. CurseForge project (the coordinator creates it)

A new addon must be a distinct product, not a variant or split of a published one (Store safety). The
coordinator's own session fills the create wizard at `https://authors.curseforge.com/#/projects/create/choose-game`
through fastbrowse (Store updates), one project at a time and only with content that passed review:

1. World of Warcraft, category Addons.
2. Name and summary from the TOC and `docs/curseforge.md` (no game, class or version name), categories, and the
   400×400 logo `media/icon-400.png`. Donation Method: Ko-fi, username `cjber`.
3. Description: the path of `docs/curseforge.md`, pasted in Markdown mode.
4. Licence GPLv3; "Allow distribution to 3rd party".

The project ID is the number in the URL after Create. A new project stays hidden until a moderator approves it.

## Store updates

The repository holds the store copy: the TOC's `## Title` and `## Notes` are the name and summary, `docs/curseforge.md`
the description (lines containing `forever-family` dropped), `media/icon-400.png` the logo, and the gallery the
`docs/screenshots/` images the description shows, in order and titled by their alt text, then the rest of
`docs/gallery.md`. Each addon's `store-drift` workflow (forever-core `.github/actions/store-drift`) compares that copy
with the live page through the Core API on every push to `main` and daily, and keeps one issue labelled `store-drift`
naming each field that differs. CurseForge has no API to write a page, so the coordinator applies the repository copy
on the author site through fastbrowse, one page at a time at human pace. Run it as `keys run fastbrowse-dev -- fastbrowse --extension --start <author-site URL> "<task>"`: it drives the user's signed-in Chrome in a hidden window, so it needs no sign-in or cloud profile. A hook refuses that route to subagents, so the coordinator's own session runs it.

- **Descriptions.** Paste the file in Markdown mode at `https://authors.curseforge.com/#/projects/<ID>/description`.
- **Gallery.** Upload each missing image (title from its alt text, under 128 characters, under 2 MB: stage a lossless
  WebP for a larger PNG), delete each extra one, and fix the order.
- **Check.** `keys run forever-core-dev -- python3 tools/store_drift.py <addon checkout>` from forever-core prints what
  still differs; the Core API can lag a few minutes. The workflow closes the issue on its next run once the page matches.
- **Comments.** Draft a reply for the user to post, in their own voice. A pinned comment carries thanks and the
  Discord invite only, with no list of other addons.

## Keep galleries in sync

A gallery image that no longer matches the addon is a defect of the change that made it stale.
Whenever a visible feature changes, regenerate its mocks in the same PR (`wow-mock-screenshots`),
and the store-drift issue lists the gallery changes once it merges. Every image can be rebuilt from the repo.

## 3. TOC and release

```
## X-Curse-Project-ID: <numeric id>
```

Before the version bump, the exact commit being released needs a green `headless-smoke` commit status on
cjber/<repo>, the record of its pre-release checks, and every release, manual or automatic, refuses without one:
`tools/release_check.py` checks it beside full CI in the release workflow. Read it with
`gh api repos/cjber/<repo>/commits/<sha>/statuses`. Missing or pending means waiting; a failure names the errors to fix
before the next commit is checked.

A release preparation that edits the update notice or a locale also records the visual proof its runtime change
needs, so the required `visual-proof` check passes without an admin merge: commit the `.visual-proof.json` for that
exact build with the change. The same goes for the sync pull request that moves the ForeverCore pin.

After merging main into a release branch, re-read the version section; `changelog.py --check` catches a bullet that appears twice.

A feature release (major or minor bump) names its hero, one of the repo's own rendered screenshots showing
the new feature at its native size, at the top of a fragment with
`<!-- discord-image: docs/screenshots/<file>.png -->`. `tools/changelog.py release X.Y.Z` puts the comment
at the top of the release section and fails a feature release without one.

Before creating or pushing any release tag, beta tags included, read the hold and stop unless it prints `false`:

```sh
gh api -H "Accept: application/vnd.github.raw+json" "repos/cjber/forever-core/contents/store-hold.json?ref=main" | jq .held
```

Then run `python3 tools/changelog.py release x.y.z`, signed commit (personal email for these
repos), push, `git tag -s vX.Y.Z -m vX.Y.Z`, push the tag, and watch the run:

```sh
id=$(gh run list -R <owner>/<repo> -w release.yml -L1 --json databaseId -q '.[0].databaseId')
gh run watch "$id" -R <owner>/<repo> --exit-status
gh run view "$id" -R <owner>/<repo> --log | grep -A1 "Uploading"
```

### Beta first

A release that changes how a core flow behaves (WFA-41) ships first as a beta, from the same release preparation
(`changelog.py release X.Y.Z`), tagged `git tag -s vX.Y.Z-beta.1 -m vX.Y.Z-beta.1`. The BigWigs packager (pinned
v2.7.0, `release.sh`) marks any tag containing `beta` as `file_type=beta`: CurseForge `releaseType` beta and a GitHub
release with `prerelease: true`. The release notes are the `X.Y.Z` entry (`changelog.py` reads it for the beta tag),
the TOC `## Version` is `X.Y.Z-beta.1`, and `release_check.py` treats `vX.Y.Z-beta.1` and `vX.Y.Z` as separate builds.
A beta is never core's latest GitHub release, so no consumer pin moves to it, and the consumer sync starts only for
the full release; promotion keeps the beta's pin because it releases the core the beta soaked with.

After 48 hours with no regression report, tag the same commit `vX.Y.Z` to promote it; the full release publishes a
second package, so the checks above apply again. A fix that must change the beta needs `-beta.2` on a new commit.
When two or more players report the same regression after a release, the next release restores the previous
behaviour (a revert and a patch release) before any proper fix.

Done means the log shows `CurseForge ID: <id> [token set]` and a
`Success!` after each `Uploading ... to` line. `[token set]` missing = secret missing; the packager
then silently skips that site while the run stays green.

## Things only the user can do

On the CurseForge website: posting, editing or pinning comments, and deleting a released file. Setting the API-token
secrets too. Say exactly which, with the page and the repo file to use.
