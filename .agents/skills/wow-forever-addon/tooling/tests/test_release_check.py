"""The release gate: full CI on main, the release smoke, and the manual visual-proof skip."""

import contextlib
import io
import json
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from forever_tools import release_check

COMMIT = "a" * 40


def run(**overrides):
    record = {
        "id": 7,
        "head_sha": COMMIT,
        "head_branch": "main",
        "path": ".github/workflows/ci.yml",
        "event": "push",
        "status": "completed",
        "conclusion": "success",
    }
    record.update(overrides)
    return record


def job(name, conclusion):
    return {"name": name, "conclusion": conclusion}


NO_PROOF = ".visual-proof.json: missing"


class VisualProofSkipTest(unittest.TestCase):
    """`--skip-visual-proof` waives one named job, and nothing else."""

    def test_a_successful_run_passes_without_reading_jobs(self):
        def jobs_for(_run):
            raise AssertionError("a successful run needs no job lookup")

        self.assertTrue(release_check.verified([run()], COMMIT, jobs_for=jobs_for))
        self.assertTrue(release_check.verified([run()], COMMIT, jobs_for=jobs_for, skip_visual_proof=True))

    def test_a_visual_proof_only_failure_passes_only_with_the_flag(self):
        failing = run(conclusion="failure")
        jobs = [
            job("check", "success"),
            job(release_check.VISUAL_PROOF_JOB, "failure"),
            job("visual-proof-status", "skipped"),
        ]
        looked_up = []

        def jobs_for(candidate):
            looked_up.append(candidate)
            return jobs

        self.assertFalse(release_check.verified([failing], COMMIT, jobs_for=jobs_for))
        self.assertEqual(looked_up, [])
        self.assertTrue(release_check.verified([failing], COMMIT, jobs_for=jobs_for, skip_visual_proof=True))
        self.assertEqual(looked_up, [failing])

    def test_another_failed_job_blocks_the_skip(self):
        failing = run(conclusion="failure")
        jobs = [job("check", "failure"), job(release_check.VISUAL_PROOF_JOB, "failure")]
        self.assertFalse(release_check.verified([failing], COMMIT, jobs_for=lambda _: jobs, skip_visual_proof=True))

    def test_a_failure_no_job_explains_is_not_skipped(self):
        failing = run(conclusion="failure")
        for jobs in ([], [job("check", "success"), job("packaged", "skipped")]):
            with self.subTest(jobs=jobs):
                self.assertFalse(
                    release_check.verified(
                        [failing],
                        COMMIT,
                        jobs_for=lambda _, jobs=jobs: jobs,
                        skip_visual_proof=True,
                    )
                )

    def test_a_run_that_did_not_conclude_in_failure_is_not_skipped(self):
        jobs = [job(release_check.VISUAL_PROOF_JOB, "failure")]
        for conclusion in ("cancelled", "timed_out", "stale", None):
            with self.subTest(conclusion=conclusion):
                self.assertFalse(
                    release_check.verified(
                        [run(conclusion=conclusion)],
                        COMMIT,
                        jobs_for=lambda _: jobs,
                        skip_visual_proof=True,
                    )
                )

    def test_a_job_without_a_conclusion_counts_as_failed(self):
        failing = run(conclusion="failure")
        unnamed = [job("check", None)]
        self.assertFalse(release_check.verified([failing], COMMIT, jobs_for=lambda _: unnamed, skip_visual_proof=True))
        visual = [job(release_check.VISUAL_PROOF_JOB, None)]
        self.assertTrue(release_check.verified([failing], COMMIT, jobs_for=lambda _: visual, skip_visual_proof=True))

    def test_only_a_complete_green_main_push_for_the_commit_can_be_skipped(self):
        jobs = [job(release_check.VISUAL_PROOF_JOB, "failure")]
        for key, value in (
            ("head_sha", "b" * 40),
            ("head_branch", "dev"),
            ("path", ".github/workflows/visual-proof.yml"),
            ("event", "pull_request"),
            ("status", "in_progress"),
        ):
            with self.subTest(key=key):
                self.assertFalse(
                    release_check.verified(
                        [run(conclusion="failure", **{key: value})],
                        COMMIT,
                        jobs_for=lambda _: jobs,
                        skip_visual_proof=True,
                    )
                )

    def test_the_jobs_request_names_the_run(self):
        requests = []

        def fake(path, text=True):
            requests.append(path)
            return json.dumps([{"jobs": [job("check", "success")]}])

        with patch.object(release_check.subprocess, "check_output", side_effect=fake):
            self.assertEqual(len(release_check.jobs("cjber/forever-core", 7)), 1)
        self.assertEqual(requests[0][-1], "repos/cjber/forever-core/actions/runs/7/jobs?per_page=100")

    def release(self, arguments, runs, jobs, statuses, proof=NO_PROOF):
        """Run main over recorded API answers, returning its output or the reason it exited.

        `jobs` is None for a run whose jobs are never read, and `proof` is what `proof_refusal` says of the checkout:
        a verified proof (None) reads no statuses.
        """
        answers = [json.dumps([{"workflow_runs": runs}])]
        if jobs is not None:
            answers.append(json.dumps([{"jobs": jobs}]))
        if proof is not None:
            answers.append(json.dumps([statuses]))
        # The releases listing: no GitHub release carries v1.0.0 yet.
        answers.append(json.dumps([[]]))
        environ = {
            "GITHUB_REPOSITORY": "cjber/forever-core",
            "GITHUB_SHA": COMMIT,
            "GITHUB_REF": "refs/tags/v1.0.0",
            "GITHUB_REF_NAME": "v1.0.0",
        }
        with (
            patch.dict("os.environ", environ),
            patch.object(release_check, "curseforge_projects", return_value=[]),
            patch.object(release_check, "proof_refusal", return_value=proof),
            patch.object(release_check, "store_hold", return_value=None),
            patch.object(release_check.subprocess, "check_output", side_effect=answers) as request,
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            try:
                release_check.main(arguments)
            except SystemExit as exit:
                return exit.code, request, out.getvalue()
        return None, request, out.getvalue()

    def test_main_prints_the_skip_and_still_checks_the_smoke(self):
        failing = run(conclusion="failure")
        jobs = [job("check", "success"), job(release_check.VISUAL_PROOF_JOB, "failure")]
        refusal, request, out = self.release(
            ["--skip-visual-proof"], [failing], jobs, [{"context": "headless-smoke", "state": "success"}]
        )
        self.assertIsNone(refusal)
        self.assertEqual(request.call_count, 4)
        self.assertIn("Release skips the failed visual-proof job", out)
        self.assertIn("--skip-visual-proof", out)
        self.assertIn("(skipping visual-proof)", out)
        self.assertIn("headless-smoke passed", out)

    def test_main_without_the_flag_refuses_and_never_reads_jobs(self):
        failing = run(conclusion="failure")
        refusal, request, _out = self.release([], [failing], [], [])
        self.assertIn("successful full CI run", refusal)
        self.assertEqual(request.call_count, 1)

    def test_main_never_skips_the_smoke(self):
        failing = run(conclusion="failure")
        jobs = [job(release_check.VISUAL_PROOF_JOB, "failure")]
        refusal, _request, _out = self.release(
            ["--skip-visual-proof"],
            [failing],
            jobs,
            [{"context": "headless-smoke", "state": "failure", "description": "2 Lua errors"}],
        )
        self.assertEqual(
            refusal,
            f"Release blocked: headless-smoke on {COMMIT} is failure: 2 Lua errors; "
            f"the committed visual proof does not stand in for it: {NO_PROOF}",
        )

    def test_a_verified_proof_releases_without_reading_the_smoke(self):
        refusal, request, out = self.release([], [run()], None, [], proof=None)
        self.assertIsNone(refusal)
        self.assertEqual(request.call_count, 2, "the runs and the releases listing, no statuses")
        self.assertIn(".visual-proof.json proves the build", out)

    def test_a_proof_that_does_not_verify_falls_back_to_the_smoke(self):
        refusal, request, out = self.release(
            [], [run()], None, [{"context": "headless-smoke", "state": "success"}], proof="visual proof selftest failed"
        )
        self.assertIsNone(refusal)
        self.assertEqual(request.call_count, 3)
        self.assertIn("headless-smoke passed", out)

    def test_main_refuses_another_failed_job_even_with_the_flag(self):
        failing = run(conclusion="failure")
        jobs = [job("check", "failure"), job(release_check.VISUAL_PROOF_JOB, "failure")]
        refusal, _request, out = self.release(
            ["--skip-visual-proof"], [failing], jobs, [{"context": "headless-smoke", "state": "success"}]
        )
        self.assertIn("successful full CI run", refusal)
        self.assertNotIn("skipping", out)


# The three files CurseForge listed for SkillUp 1.14.10: the first was built before the fix it announced, and the tag
# was then moved and released again under the same version (cjber/skillup-forever#901).
SKILLUP_FILES = [
    "SkillUpForever-v1.14.10-forever.zip",
    "SkillUpForever-v1.14.10-forever.zip",
    "SkillUpForever-v1.14.10-forever.zip",
    "SkillUpForever-v1.14.9-forever.zip",
    "SkillUpForever-v1.14.9-forever.zip",
]


class PublishedOnceTest(unittest.TestCase):
    """A version publishes once: a second build under a number players already installed is refused."""

    def test_the_skillup_1_14_10_rerelease_is_refused(self):
        refusal = release_check.published_refusal("v1.14.10", ["release.json"], {"1705762": SKILLUP_FILES})
        self.assertIn("v1.14.10 is already on CurseForge project 1705762", refusal)
        self.assertIsNone(release_check.published_refusal("v1.14.11", None, {"1705762": SKILLUP_FILES}))

    def test_a_github_package_for_the_tag_is_refused(self):
        refusal = release_check.published_refusal("v1.0.0", ["release.json", "Addon-v1.0.0-forever.zip"], {})
        self.assertIn("already published on GitHub (Addon-v1.0.0-forever.zip)", refusal)
        # A release with no package yet (a draft, or one whose upload never ran) has shipped nothing.
        self.assertIsNone(release_check.published_refusal("v1.0.0", [], {}))
        self.assertIsNone(release_check.published_refusal("v1.0.0", ["release.json"], {}))

    def test_a_file_name_names_only_its_own_version(self):
        self.assertTrue(release_check.names_version("SkillUpForever-v1.14.10-forever.zip", "v1.14.10"))
        self.assertTrue(release_check.names_version("Kiln-v1.14.10.zip", "v1.14.10"))
        self.assertFalse(release_check.names_version("SkillUpForever-v1.14.10-forever.zip", "v1.14.1"))
        self.assertFalse(release_check.names_version("SkillUpForever-v1.14.100-forever.zip", "v1.14.10"))

    def test_a_beta_and_its_promotion_are_separate_builds(self):
        beta = "SkillUpForever-v1.2.3-beta.1-forever.zip"
        self.assertTrue(release_check.names_version(beta, "v1.2.3-beta.1"))
        self.assertFalse(release_check.names_version(beta, "v1.2.3-beta.2"))
        self.assertFalse(release_check.names_version(beta, "v1.2.3"))
        self.assertTrue(release_check.names_version("SkillUpForever-v1.2.3-forever.zip", "v1.2.3"))
        self.assertFalse(release_check.names_version("SkillUpForever-v1.2.3-forever.zip", "v1.2.3-beta.1"))
        self.assertIsNone(release_check.published_refusal("v1.2.3", None, {"1": [beta]}))
        self.assertIn("already on CurseForge", release_check.published_refusal("v1.2.3-beta.1", None, {"1": [beta]}))
        self.assertIsNotNone(release_check.published_refusal("v1.2.3", None, {"1": [beta, "Addon-v1.2.3-forever.zip"]}))

    def test_the_tag_comes_from_the_push_or_the_manual_version(self):
        self.assertEqual(
            release_check.release_tag({"GITHUB_REF": "refs/tags/v2.0.1", "GITHUB_REF_NAME": "v2.0.1"}), "v2.0.1"
        )
        with tempfile.TemporaryDirectory() as folder:
            event = Path(folder) / "event.json"
            event.write_text(json.dumps({"inputs": {"version": "2.0.2", "commit": ""}}), encoding="utf-8")
            environ = {"GITHUB_REF": "refs/heads/main", "GITHUB_REF_NAME": "main", "GITHUB_EVENT_PATH": str(event)}
            self.assertEqual(release_check.release_tag(environ), "v2.0.2")
            event.write_text(json.dumps({}), encoding="utf-8")
            self.assertIsNone(release_check.release_tag(environ))
        self.assertIsNone(release_check.release_tag({"GITHUB_REF": "refs/heads/main"}))

    def test_the_projects_come_from_the_root_tocs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Addon.toc").write_text(
                "\ufeff## Interface: 16001\n## X-Curse-Project-ID: 1705762\n## X-Wago-ID: abc\nCore.lua\n",
                encoding="utf-8",
            )
            (root / "Addon_Vanilla.toc").write_text("## X-Curse-Project-ID: 1705762\n", encoding="utf-8")
            self.assertEqual(release_check.curseforge_projects(root), ["1705762"])
            (root / "Addon.toc").write_text("## Interface: 16001\n", encoding="utf-8")
            (root / "Addon_Vanilla.toc").unlink()
            self.assertEqual(release_check.curseforge_projects(root), [])

    def test_the_store_listing_is_read_through_the_core_api_by_file_index(self):
        # The Core API's index counts files, not pages: with two files a page, the next index is 2.
        pages = {
            0: [{"fileName": "A-v1.0.2-forever.zip"}, {"fileName": "A-v1.0.1-forever.zip"}],
            2: [{"fileName": "A-v1.0.0-forever.zip"}, {"fileName": "A-v0.9.1-forever.zip"}],
            4: [{"fileName": "A-v0.9.0-forever.zip"}],
        }
        requested = []

        def fetch(url, key):
            requested.append((url, key))
            index = int(url.split("index=")[1].split("&")[0])
            return {"data": pages[index], "pagination": {"totalCount": 5}}

        files = release_check.curseforge_files("42", "secret-key", fetch)
        self.assertEqual(
            [item["fileName"] for item in files],
            [
                "A-v1.0.2-forever.zip",
                "A-v1.0.1-forever.zip",
                "A-v1.0.0-forever.zip",
                "A-v0.9.1-forever.zip",
                "A-v0.9.0-forever.zip",
            ],
        )
        self.assertEqual(len(requested), 3)
        self.assertTrue(requested[0][0].startswith("https://api.curseforge.com/v1/mods/42/files?"))
        self.assertIn("index=0&", requested[0][0])
        self.assertIn("index=2&", requested[1][0])
        self.assertIn("index=4&", requested[2][0])
        self.assertEqual([key for _url, key in requested], ["secret-key"] * 3)

    def test_the_getter_sends_the_core_api_key_without_trailing_whitespace(self):
        with patch.object(
            release_check.urllib.request,
            "urlopen",
            return_value=contextlib.closing(io.StringIO("{}")),
        ) as urlopen:
            self.assertEqual(release_check.curseforge_get("https://example.test/files", "k\n"), {})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("X-api-key"), "k")
        self.assertEqual(request.get_header("Accept"), "application/json")

    def test_the_github_release_is_found_by_its_tag(self):
        pages = [[{"tag_name": "v1.0.1", "assets": []}], [{"tag_name": "v1.0.0", "assets": [{"name": "A.zip"}]}]]
        with patch.object(release_check.subprocess, "check_output", return_value=json.dumps(pages)):
            self.assertEqual(release_check.github_release_assets("cjber/a", "v1.0.0"), ["A.zip"])
            self.assertIsNone(release_check.github_release_assets("cjber/a", "v2.0.0"))

    def test_main_refuses_a_version_already_on_curseforge(self):
        answers = [
            json.dumps([{"workflow_runs": [run()]}]),
            json.dumps([[{"context": "headless-smoke", "state": "success"}]]),
            json.dumps([[{"tag_name": "v1.14.10", "assets": [{"name": "release.json"}]}]]),
        ]
        environ = {
            "GITHUB_REPOSITORY": "cjber/skillup-forever",
            "GITHUB_SHA": COMMIT,
            "GITHUB_REF": "refs/tags/v1.14.10",
            "GITHUB_REF_NAME": "v1.14.10",
            "CURSEFORGE_CORE_API_KEY": "test-key",
        }
        with (
            patch.dict("os.environ", environ),
            patch.object(release_check, "curseforge_projects", return_value=["1705762"]),
            patch.object(
                release_check,
                "curseforge_files",
                return_value=[{"fileName": name} for name in SKILLUP_FILES],
            ),
            patch.object(release_check, "store_hold", return_value=None),
            patch.object(release_check.subprocess, "check_output", side_effect=answers),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit) as refused,
        ):
            release_check.main([])
        self.assertIn("v1.14.10 is already on CurseForge project 1705762", refused.exception.code)

    def test_main_refuses_without_the_core_api_key_when_a_project_is_named(self):
        answers = [
            json.dumps([{"workflow_runs": [run()]}]),
            json.dumps([[{"context": "headless-smoke", "state": "success"}]]),
        ]
        environ = {
            "GITHUB_REPOSITORY": "cjber/skillup-forever",
            "GITHUB_SHA": COMMIT,
            "GITHUB_REF": "refs/tags/v1.14.11",
            "GITHUB_REF_NAME": "v1.14.11",
        }
        with (
            patch.dict("os.environ", environ, clear=True),
            patch.object(release_check, "curseforge_projects", return_value=["1705762"]),
            patch.object(release_check, "proof_refusal", return_value=NO_PROOF),
            patch.object(release_check, "store_hold", return_value=None),
            patch.object(release_check.subprocess, "check_output", side_effect=answers) as request,
            patch.object(release_check.urllib.request, "urlopen", side_effect=AssertionError) as urlopen,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as refused,
        ):
            release_check.main([])
        self.assertIn("Release blocked: CURSEFORGE_CORE_API_KEY is not set;", refused.exception.code)
        self.assertEqual(request.call_count, 2)
        urlopen.assert_not_called()

    def test_main_needs_no_core_api_key_without_a_curseforge_project(self):
        answers = [
            json.dumps([{"workflow_runs": [run()]}]),
            json.dumps([[{"context": "headless-smoke", "state": "success"}]]),
            json.dumps([[]]),
        ]
        environ = {
            "GITHUB_REPOSITORY": "cjber/skillup-forever",
            "GITHUB_SHA": COMMIT,
            "GITHUB_REF": "refs/tags/v1.14.11",
            "GITHUB_REF_NAME": "v1.14.11",
        }
        with (
            patch.dict("os.environ", environ, clear=True),
            patch.object(release_check, "curseforge_projects", return_value=[]),
            patch.object(release_check, "curseforge_files") as store_read,
            patch.object(release_check, "proof_refusal", return_value=NO_PROOF),
            patch.object(release_check, "store_hold", return_value=None),
            patch.object(release_check.subprocess, "check_output", side_effect=answers),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            release_check.main([])
        store_read.assert_not_called()

    def test_main_refuses_a_failed_store_read_without_printing_the_key(self):
        key = "super-secret-core-key"
        for error in (
            OSError(f"boom {key}"),
            TimeoutError(f"timeout {key}"),
            json.JSONDecodeError(f"bad json {key}", "", 0),
        ):
            with self.subTest(error=type(error).__name__):
                answers = [
                    json.dumps([{"workflow_runs": [run()]}]),
                    json.dumps([[{"context": "headless-smoke", "state": "success"}]]),
                ]
                environ = {
                    "GITHUB_REPOSITORY": "cjber/skillup-forever",
                    "GITHUB_SHA": COMMIT,
                    "GITHUB_REF": "refs/tags/v1.14.11",
                    "GITHUB_REF_NAME": "v1.14.11",
                    "CURSEFORGE_CORE_API_KEY": key,
                }
                with (
                    patch.dict("os.environ", environ, clear=True),
                    patch.object(release_check, "curseforge_projects", return_value=["1705762"]),
                    patch.object(release_check, "curseforge_files", side_effect=error),
                    patch.object(release_check, "proof_refusal", return_value=NO_PROOF),
                    patch.object(release_check, "store_hold", return_value=None),
                    patch.object(release_check.subprocess, "check_output", side_effect=answers),
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as refused,
                ):
                    release_check.main([])
                message = str(refused.exception.code)
                self.assertTrue(message.startswith("Release blocked:"), message)
                self.assertNotIn(key, message)

    def test_a_tag_below_one_is_refused(self):
        for tag in ("v0.9.0", "v0.1.20", "v0.2.0-beta.1"):
            self.assertIn("below 1.0.0", release_check.below_one(tag))
        for tag in ("v1.0.0", "v1.0.0-beta.1", "v10.0.0", "v1.23.4"):
            self.assertIsNone(release_check.below_one(tag))

    def test_main_refuses_a_tag_below_one(self):
        answers = [
            json.dumps([{"workflow_runs": [run()]}]),
            json.dumps([[{"context": "headless-smoke", "state": "success"}]]),
        ]
        environ = {
            "GITHUB_REPOSITORY": "cjber/a",
            "GITHUB_SHA": COMMIT,
            "GITHUB_REF": "refs/tags/v0.9.1",
            "GITHUB_REF_NAME": "v0.9.1",
        }
        with (
            patch.dict("os.environ", environ, clear=True),
            patch.object(release_check, "store_hold", return_value=None),
            patch.object(release_check.subprocess, "check_output", side_effect=answers),
            self.assertRaises(SystemExit) as refused,
        ):
            release_check.main([])
        self.assertIn("v0.9.1 is below 1.0.0", refused.exception.code)

    def test_main_refuses_a_run_that_names_no_version(self):
        answers = [
            json.dumps([{"workflow_runs": [run()]}]),
            json.dumps([[{"context": "headless-smoke", "state": "success"}]]),
        ]
        with (
            patch.dict("os.environ", {"GITHUB_REPOSITORY": "cjber/a", "GITHUB_SHA": COMMIT}, clear=True),
            patch.object(release_check, "store_hold", return_value=None),
            patch.object(release_check.subprocess, "check_output", side_effect=answers),
            self.assertRaises(SystemExit) as refused,
        ):
            release_check.main([])
        self.assertIn("names the release", refused.exception.code)


class CoreApi(BaseHTTPRequestHandler):
    """A stand-in Core API: one owner's projects over two games, listings paged like the real ones."""

    games = [432, 1]
    projects = {release_check.ACCOUNT_PROJECT: 1, 1879286: 432}
    files = {release_check.ACCOUNT_PROJECT: ["2026-11-01T00:00:00Z"], 1879286: ["2026-11-12T11:00:00.5Z"]}
    authors = {}
    statuses = {}
    broken = ()

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        query = {name: int(values[0]) for name, values in urllib.parse.parse_qs(url.query).items()}
        parts = url.path.strip("/").split("/")[1:]
        if url.path in self.broken or self.headers["x-api-key"] != "core-key":
            self.send_error(403)
            return
        if parts == ["games"]:
            return self.page([{"id": game} for game in self.games], query)
        if parts == ["mods", "search"]:
            found = [
                self.mod(project)
                for project, game in self.projects.items()
                if game == query["gameId"] and query["primaryAuthorId"] == 7
            ]
            return self.page(found, query)
        if len(parts) == 3:
            return self.page([{"fileDate": date} for date in self.files.get(int(parts[1]), [])], query)
        return self.send({"data": self.mod(int(parts[1]))})

    def mod(self, project):
        authors = self.authors.get(project, [{"id": 7}])
        return {"id": project, "authors": authors, "status": self.statuses.get(project, 4)}

    def page(self, items, query):
        start = query["index"]
        self.send({"data": items[start : start + 1], "pagination": {"totalCount": len(items)}})

    def send(self, body):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *args):
        pass


class AccountSpacingTest(unittest.TestCase):
    NOW = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)

    def setUp(self):
        self.api = type("Api", (CoreApi,), {})
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.api)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = patch.object(release_check, "CF_API", f"http://127.0.0.1:{server.server_port}/v1")
        base.start()
        self.addCleanup(base.stop)

    def refusal(self, now=NOW, own=()):
        return release_check.spacing_refusal("core-key", now, own)

    def test_the_owners_projects_are_found_across_every_game_and_page(self):
        self.api.projects = {**CoreApi.projects, 1879285: 432}
        self.assertEqual(sorted(release_check.account_projects("core-key")), [1796337, 1879285, 1879286])

    def test_another_games_recent_upload_blocks(self):
        self.assertIn("CurseForge project 1879286 has a file from 2026-11-12 11:00 UTC", self.refusal())

    def test_the_newest_file_2_hours_old_lets_the_upload_go(self):
        self.assertIsNone(self.refusal(datetime(2026, 11, 12, 13, 0, 1, tzinfo=timezone.utc)))

    def test_the_releasing_repositorys_project_counts_when_the_search_omits_it(self):
        self.api.files = {**CoreApi.files, 1705762: ["2026-11-12T11:30:00Z"]}
        self.assertIn("CurseForge project 1705762", self.refusal(own=["1705762"]))

    def test_a_project_with_hidden_files_raises(self):
        self.api.files = {release_check.ACCOUNT_PROJECT: CoreApi.files[release_check.ACCOUNT_PROJECT]}
        self.assertIsNone(self.refusal())
        self.api.statuses = {1879286: 10}
        with self.assertRaisesRegex(ValueError, "status 10 and lists no files"):
            self.refusal()

    def test_any_unreadable_read_raises(self):
        for path in (
            f"/v1/mods/{release_check.ACCOUNT_PROJECT}",
            "/v1/games",
            "/v1/mods/search",
            "/v1/mods/1879286/files",
        ):
            with self.subTest(path=path):
                self.api.broken = (path,)
                with self.assertRaisesRegex(ValueError, "cannot read the account's"):
                    self.refusal()

    def test_an_account_that_cannot_be_named_raises(self):
        self.api.authors = {release_check.ACCOUNT_PROJECT: [{"id": 7}, {"id": 8}]}
        with self.assertRaisesRegex(ValueError, "owner is unknown"):
            self.refusal()

    def test_a_search_that_is_not_the_owners_or_misses_the_account_raises(self):
        self.api.authors = {1879286: [{"id": 8}]}
        with self.assertRaises(ValueError):
            self.refusal()
        self.api.authors = {}
        self.api.projects = {1879286: 432}
        with self.assertRaises(ValueError):
            self.refusal()

    def test_main_refuses_a_hand_pushed_tag_beside_a_recent_upload_or_an_unreadable_one(self):
        answers = [
            json.dumps([{"workflow_runs": [run()]}]),
            json.dumps([[{"context": "headless-smoke", "state": "success"}]]),
            json.dumps([[]]),
        ]
        environ = {
            "GITHUB_REPOSITORY": "cjber/skillup-forever",
            "GITHUB_SHA": COMMIT,
            "GITHUB_REF": "refs/tags/v1.14.11",
            "GITHUB_REF_NAME": "v1.14.11",
            "CURSEFORGE_CORE_API_KEY": "core-key",
        }
        for broken, message in (((), "at least 2 hours apart"), (("/v1/games",), "cannot read the account's")):
            with self.subTest(broken=broken):
                self.api.broken = broken
                with (
                    patch.dict("os.environ", environ, clear=True),
                    patch.object(release_check, "curseforge_projects", return_value=["1705762"]),
                    patch.object(release_check, "proof_refusal", return_value=NO_PROOF),
                    patch.object(release_check, "store_hold", return_value=None),
                    patch.object(release_check.subprocess, "check_output", side_effect=list(answers)),
                    patch.object(release_check, "datetime", wraps=datetime) as clock,
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as refused,
                ):
                    clock.now.return_value = self.NOW
                    release_check.main([])
                self.assertIn(message, str(refused.exception.code))


class StoreHoldTest(unittest.TestCase):
    def hold(self, **answer):
        with patch.object(release_check.subprocess, "check_output", **answer):
            return release_check.store_hold()

    def test_only_an_explicit_false_releases(self):
        self.assertIsNone(self.hold(return_value='{"held": false}'))
        self.assertIn("moderation", self.hold(return_value='{"held": true, "reason": "moderation"}'))
        for body in ('{"held": "false", "reason": "x"}', '{"held": 0, "reason": "x"}', "{}", "[]", "nonsense"):
            with self.subTest(body=body):
                self.assertIsNotNone(self.hold(return_value=body))

    def test_an_unreadable_switch_holds(self):
        for error in (OSError("no gh"), release_check.subprocess.CalledProcessError(1, "gh")):
            with self.subTest(error=error):
                self.assertIn("cannot read store-hold.json", self.hold(side_effect=error))

    def test_main_refuses_a_held_release_before_reading_anything_else(self):
        environ = {"GITHUB_REPOSITORY": "cjber/a", "GITHUB_SHA": COMMIT}
        with (
            patch.dict("os.environ", environ),
            patch.object(
                release_check.subprocess, "check_output", return_value='{"held": true, "reason": "paused"}'
            ) as request,
            self.assertRaises(SystemExit) as refused,
        ):
            release_check.main([])
        self.assertEqual(refused.exception.code, "Release blocked: store releases are held: paused")
        self.assertEqual(request.call_count, 1)
