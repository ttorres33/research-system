"""Tests for the settings helpers in scripts/automation/config.py."""

import unittest

from tests.support import fixture  # noqa: F401  (puts scripts/automation on sys.path)

import config as cf


class ScholarSettingsTests(unittest.TestCase):
    def test_defaults_without_a_google_scholar_block(self):
        for config in ({}, {"google_scholar": None}, None):
            with self.subTest(config=config):
                self.assertEqual(cf.scholar_settings(config), cf.ScholarSettings(20, 50, 7, []))

    def test_configured_values_are_used(self):
        settings = cf.scholar_settings({"google_scholar": {"max_results": 10, "searches_per_sunday": 40, "search_days": 14}})
        self.assertEqual(settings, cf.ScholarSettings(10, 40, 14, []))

    def test_max_results_is_capped_at_serpapi_limit(self):
        settings = cf.scholar_settings({"google_scholar": {"max_results": 50}})
        self.assertEqual(settings.num, 20)
        self.assertEqual(settings.warnings, ["google_scholar.max_results 50 is above SerpAPI's limit; using 20"])

    def test_bad_values_fall_back_with_a_warning(self):
        settings = cf.scholar_settings({"google_scholar": {"max_results": "ten", "searches_per_sunday": 0, "search_days": True}})
        self.assertEqual(settings[:3], (20, 50, 7))
        self.assertEqual(len(settings.warnings), 3)
        self.assertIn("google_scholar.searches_per_sunday 0 is not a whole number of 1 or more; using 50", settings.warnings)


if __name__ == "__main__":
    unittest.main()
