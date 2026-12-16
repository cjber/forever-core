"""The live Forever build selector: wowf only, numerically, and fail-closed."""

import json
import unittest
from unittest import mock

from forever_tools import latest_build


def records(*versions):
    return [{"version": version} for version in versions]


class LatestBuildTest(unittest.TestCase):
    def fetch(self, builds):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(builds).encode()
        return mock.patch("urllib.request.urlopen", return_value=response)

    def test_selects_the_numerical_max_from_wowf_only(self):
        builds = {
            "wowf": records("1.60.1.9999", "1.60.1.10000"),
            "wow_classic_beta": records("9.0.0.99999"),
        }
        with self.fetch(builds):
            self.assertEqual(latest_build.latest("Test/1.0"), "1.60.1.10000")

    def test_all_wowf_versions_count_regardless_of_prefix(self):
        builds = {"wowf": records("1.60.1.71427", "2.0.0.1")}
        with self.fetch(builds):
            self.assertEqual(latest_build.latest("Test/1.0"), "2.0.0.1")

    def test_a_newer_classic_beta_does_not_win_over_live_forever(self):
        builds = {
            "wowf": records("1.60.1.71427"),
            "wow_classic_beta": records("1.60.2.71347"),
        }
        with self.fetch(builds):
            self.assertEqual(latest_build.latest("Test/1.0"), "1.60.1.71427")

    def test_beta_only_missing_or_empty_wowf_fails_closed(self):
        for builds in (
            {"wow_classic_beta": records("1.60.2.71347")},
            {"wowf": [], "wow_classic_beta": records("1.60.2.71347")},
            {},
            {"wowf": []},
        ):
            with self.subTest(builds=builds), self.fetch(builds), self.assertRaises(SystemExit):
                latest_build.latest("Test/1.0")

    def test_select_reads_the_supplied_catalogue_without_a_request(self):
        builds = {
            "wowf": records("1.60.1.71427", "1.60.1.71346"),
            "wow_classic_beta": records("1.60.2.71347"),
            "wow_classic_era": records("1.15.9.70003"),
        }
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("no request")):
            self.assertEqual(latest_build.select(builds), "1.60.1.71427")

    def test_select_rejects_a_missing_or_empty_live_product(self):
        for builds in (
            {"wow_classic_beta": records("1.60.2.71347")},
            {"wow_classic_era": records("1.15.9.70003")},
            {"wowf": []},
            {},
        ):
            with self.subTest(builds=builds), self.assertRaises(SystemExit):
                latest_build.select(builds)

    def test_one_catalogue_serves_live_and_classic_era_selection(self):
        builds = {
            "wowf": records("1.60.1.71427"),
            "wow_classic_beta": records("1.60.2.71347"),
            "wow_classic_era": records("1.15.9.70003", "1.15.9.69722"),
        }
        with self.fetch(builds) as fetch:
            self.assertEqual(latest_build.latest("Test/1.0"), "1.60.1.71427")
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(latest_build.select(builds), "1.60.1.71427")
        era = [build["version"] for build in builds["wow_classic_era"] if build["version"].startswith("1.15.")]
        self.assertEqual(max(era, key=latest_build.version_key), "1.15.9.70003")

    def test_version_key_orders_segments_numerically(self):
        self.assertGreater(latest_build.version_key("1.60.1.10000"), latest_build.version_key("1.60.1.9999"))


if __name__ == "__main__":
    unittest.main()
