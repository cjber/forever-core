import hashlib
import json
import tempfile
import unittest
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import audit_store_core as audit


class StoreAuditTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        self.now = datetime(2026, 11, 20, tzinfo=timezone.utc)
        self.github = {"name": "FieldGuideForever-v0.8.15-forever.zip"}
        self.curseforge = self.github | {"published_at": (self.now - timedelta(hours=48)).isoformat()}
        self.assets = [self.github]
        self.consumer_published = self.now - timedelta(hours=48)

    def core_releases(self):
        return [("v1.15.3", self.now), ("v1.15.2", self.now - timedelta(days=9))]

    def release(self, repo):
        return {"tag_name": "v0.8.15", "assets": self.assets, "published_at": self.consumer_published.isoformat()}

    def run_audit(self, hours=0, lookup_project=lambda repo: 1, cf_asset=None):
        return audit.audit(
            self.cache,
            now=self.now + timedelta(hours=hours),
            repos=lambda: ["field-guide-forever"],
            release=self.release,
            releases=self.core_releases,
            fetch_asset=self.fetch,
            cf_asset=cf_asset or (lambda project: self.curseforge),
            lookup_project=lookup_project,
        )

    @staticmethod
    def no_approved_release(project):
        raise audit.NoApprovedRelease(f"CurseForge project {project} has no approved Forever release")

    def fetch(self, asset, destination, **kwargs):
        curse = asset is self.curseforge
        if curse:
            self.assertIs(kwargs["request"], urllib.request.Request)
        if asset.get("unavailable"):
            raise OSError("read unavailable")
        with zipfile.ZipFile(destination, "w") as archive:
            addon = "FieldGuideForever"
            toc = "" if "no-project" in asset else "## X-Curse-Project-ID: 1\n"
            if "embed" in asset:
                major, minor, patch = map(int, asset["embed"].split("."))
                build = major * 1000000 + minor * 1000 + patch
                digest = "a" * 64
                stamp = f'host.ForeverCoreCopy = ForeverCoreLoader.Begin(addon, {build}, "{digest}")'.encode()
                prefix = "Libs/ForeverCore/"
                manifest = {
                    "schema": 1,
                    "standalone": False,
                    "version": asset["embed"],
                    "build": build,
                    "source_digest": digest,
                    "files": {prefix + "Begin.lua": hashlib.sha256(stamp).hexdigest()},
                }
                archive.writestr(f"{addon}/{prefix}Begin.lua", stamp)
                archive.writestr(f"{addon}/{prefix}bundle.json", json.dumps(manifest))
                toc += "## X-Forever-Core-Embed: 1\n"
            archive.writestr(f"{addon}/{addon}.toc", toc)
            if "bridge" in asset:
                archive.writestr("ForeverCore/ForeverCore.toc", f"## Version: {asset['bridge']}\n")
        return destination

    def test_field_guide_legacy_file_is_flagged_on_both_stores_during_grace(self):
        self.github["bridge"] = self.curseforge["bridge"] = "v1.14.5"
        reports, failures = self.run_audit()
        self.assertEqual(len(reports), 2)
        self.assertTrue(all("v0.8.15" in row and "bridge v1.14.5" in row for row in reports))
        self.assertEqual(sum("below the minimum v1.15.0" in row for row in failures), 2)
        self.assertEqual(sum("older than v1.15.3" in row for row in failures), 2)

    def test_bridge_above_floor_still_fails_during_grace(self):
        self.github["bridge"] = self.curseforge["bridge"] = "v1.15.2"
        _, failures = self.run_audit()
        self.assertEqual(len(failures), 2)
        self.assertTrue(all("older than v1.15.3" in row for row in failures))

    def test_an_embedded_core_is_judged_by_when_the_file_was_published(self):
        self.github["embed"] = self.curseforge["embed"] = "1.15.2"
        # Published before v1.15.3 had been out for a day: the addon's next release carries it.
        for published in (self.now - timedelta(hours=48), self.now + timedelta(hours=23)):
            with self.subTest(published=published):
                self.consumer_published = published
                self.curseforge["published_at"] = published.isoformat()
                self.assertEqual(self.run_audit(hours=200)[1], [])
        self.consumer_published = self.now + timedelta(hours=24)
        self.curseforge["published_at"] = self.consumer_published.isoformat()
        self.assertEqual(sum("older than v1.15.3" in row for row in self.run_audit(hours=200)[1]), 2)
        self.curseforge["embed"] = "1.14.5"
        self.assertTrue(any("below the minimum" in row for row in self.run_audit(hours=200)[1]))

    def test_reports_fresh_github_and_stale_curseforge_independently(self):
        self.github["embed"] = self.curseforge["embed"] = "1.15.3"
        self.assertEqual(self.run_audit(hours=25)[1], [])
        self.curseforge.update(name="FieldGuideForever-v0.8.14-forever.zip", embed="1.15.1")
        _, failures = self.run_audit(hours=25)
        self.assertEqual(len(failures), 2)
        self.assertTrue(all("CurseForge" in row for row in failures))
        self.assertTrue(any("file-name parity" in row and "GitHub v0.8.15" in row for row in failures))

    def test_all_forever_assets_are_inspected_and_can_match_curseforge(self):
        self.github["embed"] = "1.15.3"
        second = {"name": "Other-v0.8.15-forever.zip", "bridge": "v1.14.5"}
        self.assets.append(second)
        self.curseforge.update(name=second["name"], embed="1.15.3")
        reports, failures = self.run_audit(hours=25)
        self.assertEqual(len(reports), 3)
        self.assertTrue(any(second["name"] in row and "below the minimum" in row for row in failures))
        self.assertFalse(any("file-name parity" in row for row in failures))

    def test_fresh_clean_github_release_allows_previous_curseforge_file(self):
        self.github["embed"] = "1.15.3"
        self.consumer_published = self.now + timedelta(hours=25)
        self.curseforge["name"] = "FieldGuideForever-v0.8.14-forever.zip"
        for layout, version in (("bridge", "v1.14.5"), ("embed", "1.14.5")):
            with self.subTest(layout=layout):
                self.curseforge[layout] = version
                self.assertEqual(self.run_audit(hours=48)[1], [])
                failures = self.run_audit(hours=49)[1]
                self.assertTrue(any("below the minimum" in row for row in failures))
                self.assertTrue(any("file-name parity" in row for row in failures))
                del self.curseforge[layout]

    def test_fresh_unclean_github_does_not_excuse_curseforge(self):
        self.consumer_published = self.now
        self.github["embed"] = "1.14.5"
        self.curseforge.update(name="FieldGuideForever-v0.8.14-forever.zip", bridge="v1.14.5")
        _, failures = self.run_audit()
        self.assertTrue(any("CurseForge" in row and "file-name parity" in row for row in failures))
        self.assertTrue(any("CurseForge" in row and "below the minimum" in row for row in failures))

    def test_new_project_awaits_initial_approval_within_grace(self):
        self.github["embed"] = "1.15.3"
        self.consumer_published = self.now
        reports, failures = self.run_audit(cf_asset=self.no_approved_release)
        self.assertEqual(failures, [])
        self.assertIn(
            "field-guide-forever CurseForge project 1: awaiting initial approval for GitHub v0.8.15",
            reports,
        )

    def test_new_project_past_grace_still_fails(self):
        self.github["embed"] = "1.15.3"
        self.consumer_published = self.now - timedelta(hours=25)
        _, failures = self.run_audit(cf_asset=self.no_approved_release)
        self.assertEqual(
            failures,
            ["field-guide-forever CurseForge project 1: CurseForge project 1 has no approved Forever release"],
        )

    def test_new_project_does_not_wait_on_a_broken_github_release(self):
        self.github["embed"] = "1.14.5"
        self.consumer_published = self.now
        _, failures = self.run_audit(cf_asset=self.no_approved_release)
        self.assertTrue(any("below the minimum" in failure for failure in failures))
        self.assertTrue(any("no approved Forever release" in failure for failure in failures))

    def test_read_failure_and_missing_core_fail_the_audit(self):
        self.curseforge["unavailable"] = True
        _, failures = self.run_audit()
        self.assertEqual(len(failures), 2)
        self.assertIn("package carries no ForeverCore", failures[0])
        self.assertIn("CurseForge project 1: read unavailable", failures[1])

    def test_a_consumer_with_no_release_is_reported_not_failed(self):
        self.release = lambda repo: None
        reports, failures = self.run_audit()
        self.assertEqual(failures, [])
        self.assertEqual(reports, ["field-guide-forever: no published release"])

    def test_github_read_failure_still_audits_curseforge(self):
        self.github["unavailable"] = True
        self.curseforge["bridge"] = "v1.14.5"
        reports, failures = self.run_audit()
        self.assertEqual(len(reports), 1)
        self.assertIn("CurseForge", reports[0])
        self.assertIn("GitHub v0.8.15 (FieldGuideForever-v0.8.15-forever.zip): read unavailable", failures[0])
        self.assertIn("below the minimum", failures[1])

    def test_consumer_without_curseforge_project_is_reported_not_failed(self):
        self.github["embed"] = "1.15.3"
        self.github["no-project"] = True
        reports, failures = self.run_audit(lookup_project=lambda repo: None)
        self.assertEqual(failures, [])
        self.assertTrue(any("GitHub-only" in row for row in reports))
        self.assertTrue(any(self.github["name"] in row for row in reports))

    def test_workflow_uses_the_repository_token_for_github_reads(self):
        workflow = Path(audit.__file__).resolve().parents[1] / ".github/workflows/store-core-audit.yml"
        self.assertIn("GH_TOKEN: ${{ github.token }}", workflow.read_text())

    def test_curseforge_reads_every_page_and_takes_the_newest_approved_stable_forever_file(self):
        def item(name, day, release_type=1, status=4, game=88568, available=True):
            return {
                "fileName": name,
                "fileDate": f"2026-11-{day:02}T00:00:00Z",
                "releaseType": release_type,
                "fileStatus": status,
                "isAvailable": available,
                "sortableGameVersions": [{"gameVersionTypeId": game}],
                "downloadUrl": f"https://edge.forgecdn.net/{name}",
            }

        pages = [
            [item("old.zip", 1), item("beta.zip", 9, release_type=2), item("pending.zip", 8, status=1)],
            [item("retail.zip", 7, game=517), item("new.zip", 3), item("withdrawn.zip", 6, available=False)],
        ]

        def fetch(url, key):
            self.assertTrue(url.startswith("https://api.curseforge.com/v1/mods/123/files?"))
            self.assertEqual(key, "test-key")
            return {"data": pages[0 if "index=0&" in url else 1], "pagination": {"totalCount": 6}}

        result = audit.curseforge_asset(123, fetch=fetch, key="test-key")
        self.assertEqual(result["name"], "new.zip")
        self.assertEqual(result["browser_download_url"], "https://edge.forgecdn.net/new.zip")
        with patch.dict("os.environ", {"CURSEFORGE_CORE_API_KEY": "test-key"}):
            self.assertEqual(audit.curseforge_asset(123, fetch=fetch)["name"], "new.zip")
        with patch.dict("os.environ", clear=True):
            with self.assertRaisesRegex(audit.ReleasedError, "CURSEFORGE_CORE_API_KEY"):
                audit.curseforge_asset(123, fetch=fetch)

    def test_core_releases_reads_every_page_and_skips_unpublishable_ones(self):
        def item(tag, draft=False):
            return {"tag_name": tag, "published_at": "2026-11-01T00:00:00Z", "draft": draft, "prerelease": False}

        pages = [[item("v1.16.0", draft=True)] * 99 + [item("v1.15.3")], [item("v1.15.2"), item("v0.5.4")]]
        with patch.object(audit, "remote_json", lambda url: pages[int(url.rsplit("=", 1)[1]) - 1]):
            self.assertEqual([tag for tag, _published in audit.core_releases()], ["v1.15.3", "v1.15.2"])

    def test_matching_issue_is_updated_instead_of_duplicated(self):
        calls = []

        def api(*args):
            calls.append(args)
            return [{"title": audit.ISSUE_TITLE, "number": 42, "body": "previous"}]

        audit.update_issue(["bad file"], api=api)
        self.assertEqual(calls[-1][0:2], ("issues/42", "PATCH"))
        self.assertIn("bad file", calls[-1][2]["body"])
        calls.clear()

        def empty(*args):
            calls.append(args)
            return []

        audit.update_issue(["bad file"], api=empty)
        self.assertEqual(calls[-1][0:2], ("issues", "POST"))
        self.assertEqual(calls[-1][2]["title"], audit.ISSUE_TITLE)


if __name__ == "__main__":
    unittest.main()
