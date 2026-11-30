import importlib.util
import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

import pandas as pd

with patch.dict(os.environ, {"DB_BACKEND": "scraped"}):
    from server import app as server

from scripts import export_static_founders as exporter


class ScrapedProfileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name)
        self.repository = server.ScrapedProfileRepository(self.output)

    def write_profile(self, filename, name, url, **fields):
        profile = {
            "name": name,
            "linkedin_url": url,
            "experiences": [{"raw_text": "Founder at Example, Sydney"}],
            **fields,
        }
        path = self.output / filename
        path.write_text(json.dumps(profile), encoding="utf-8")
        return path

    def test_ids_survive_additions_renames_restarts_and_deletions(self):
        beta = self.write_profile(
            "profile_beta.json", "Beta", "https://www.linkedin.com/in/beta/"
        )
        beta_id = self.repository.get_all()[0]["id"]
        alpha = self.write_profile(
            "profile_alpha.json", "Alpha", "https://www.linkedin.com/in/alpha/"
        )
        alpha_id = next(
            profile["id"]
            for profile in self.repository.get_all()
            if profile["name"] == "Alpha"
        )
        self.assertEqual(self.repository.get_by_id(beta_id)["name"], "Beta")
        self.write_profile(
            beta.name, "Aardvark", "https://www.linkedin.com/in/beta/"
        )
        restarted = server.ScrapedProfileRepository(self.output)
        self.assertEqual(restarted.get_by_id(beta_id)["name"], "Aardvark")
        alpha.unlink()
        self.write_profile(
            "profile_gamma.json", "Gamma", "https://www.linkedin.com/in/gamma/"
        )
        gamma_id = next(
            profile["id"]
            for profile in restarted.get_all()
            if profile["name"] == "Gamma"
        )
        self.assertGreater(gamma_id, alpha_id)
        self.assertIsNone(restarted.get_by_id(alpha_id))

    def test_url_variants_and_concurrent_reads_keep_one_identity(self):
        path = self.write_profile(
            "profile_beta_old.json", "Beta", "https://linkedin.com/in/beta"
        )
        os.utime(path, (1, 1))
        self.write_profile(
            "profile_beta_new.json", "Beta Updated", "https://www.linkedin.com/in/beta/"
        )
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.repository.get_all(), range(4)))
        self.assertTrue(all(len(profiles) == 1 for profiles in results))
        self.assertEqual(len({profiles[0]["id"] for profiles in results}), 1)
        self.assertTrue(
            all(profiles[0]["name"] == "Beta Updated" for profiles in results)
        )

    def test_raw_profile_capabilities_do_not_claim_enriched_filters(self):
        self.write_profile(
            "profile_beta.json", "Beta", "https://www.linkedin.com/in/beta/"
        )
        with patch.object(server, "repository", self.repository):
            client = server.app.test_client()
            response = client.get("/api/search/capabilities")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.get_json(), {"mode": "scraped", "supported_filters": ["name"]}
            )
            self.assertEqual(client.get("/api/search?name=beta").get_json()[0]["name"], "Beta")

    def test_structured_filters_are_enabled_including_false_boolean(self):
        self.write_profile(
            "profile_beta.json",
            "Beta",
            "https://www.linkedin.com/in/beta/",
            city="Sydney",
            current_company="Example",
            migrant=0,
            tags=["Bachelor"],
        )
        self.assertEqual(
            self.repository.supported_filters(),
            ["name", "city", "startup", "migrant", "tags", "degree"],
        )
        self.assertEqual(len(self.repository.search({"city": "sydney", "migrant": "0"})), 1)
        self.assertEqual(len(self.repository.search({"tags": ["Bachelor"]})), 1)


class FollowerMetricTests(unittest.TestCase):
    def test_company_followers_never_qualify_for_personal_visibility_cohorts(self):
        for followers in (None, 9000):
            with self.subTest(personal_followers=followers):
                profile = {
                    "is_current_founder": 1,
                    "ai_in_curr_startup": 1,
                    "time_in_current_role": "1 year",
                    "linkedin_follower_count": 10,
                    "linkedin_company_follower_count": 10,
                    "linkedin_personal_follower_count": followers,
                }
                exporter.add_cohort_signals(profile)
                self.assertFalse(profile["strict_hidden"])
                self.assertFalse(profile["emerging_founder"])
                self.assertNotIn("Hidden Founder", exporter.tags_for(profile))
                self.assertTrue(profile["stealth_early_founder"])

    def test_personal_follower_and_tenure_thresholds(self):
        cases = [
            (999, "2 years", True, True),
            (1000, "2 years", False, True),
            (4999, "4 years", False, True),
            (5000, "4 years", False, False),
            (999, "2 years 1 month", False, True),
            (999, "4 years 1 month", False, False),
            (999, None, False, False),
        ]
        for followers, tenure, strict, emerging in cases:
            with self.subTest(followers=followers, tenure=tenure):
                profile = {
                    "is_current_founder": 1,
                    "founder_persona": "Technical",
                    "linkedin_personal_follower_count": followers,
                    "time_in_current_role": tenure,
                }
                exporter.add_cohort_signals(profile)
                self.assertEqual(profile["strict_hidden"], strict)
                self.assertEqual(profile["emerging_founder"], emerging)

    def test_export_migrates_legacy_company_counts_and_preserves_personal_counts(self):
        for explicit_company_count in (False, True):
            with self.subTest(explicit_company_count=explicit_company_count):
                row = {
                    "name": "Example",
                    "linkedin_url": "https://www.linkedin.com/in/example/",
                    "is_founder": 1,
                    "ai_in_product_identity": 1,
                    "time_in_current_role": "1 year",
                    "linkedin_follower_count": 10,
                    "linkedin_personal_follower_count": 9000,
                }
                if explicit_company_count:
                    row["linkedin_company_follower_count"] = 20
                with tempfile.TemporaryDirectory() as directory:
                    output = Path(directory) / "founders.json"
                    with (
                        patch.object(exporter.pd, "read_excel", return_value=pd.DataFrame([row])),
                        patch.object(exporter, "OUTPUT", output),
                        patch.object(exporter, "DISCOVERED", Path(directory) / "absent.json"),
                    ):
                        exporter.main()
                    profile = json.loads(output.read_text(encoding="utf-8"))[0]
                self.assertNotIn("linkedin_follower_count", profile)
                self.assertEqual(profile["linkedin_company_follower_count"], 20 if explicit_company_count else 10)
                self.assertEqual(profile["linkedin_personal_follower_count"], 9000)
                self.assertFalse(profile["strict_hidden"])
                self.assertFalse(profile["emerging_founder"])

    def test_mysql_loader_prefers_explicit_company_count_over_legacy_column(self):
        database = Mock()
        mysql_module = ModuleType("mysqlSchema")
        mysql_module.FounderProfileDB = Mock(return_value=database)
        spec = importlib.util.spec_from_file_location(
            "test_insert_xlsx",
            Path(__file__).resolve().parents[1] / "server" / "insertXlsx.py",
        )
        loader = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"mysqlSchema": mysql_module}):
            spec.loader.exec_module(loader)
        frame = pd.DataFrame([{
            "name": "Example",
            "linkedin_follower_count": 10,
            "linkedin_company_follower_count": 20,
        }])
        with (
            patch.object(loader.pd, "read_excel", return_value=frame),
            patch.object(loader.os.path, "exists", return_value=True),
            patch.object(sys, "argv", ["insertXlsx.py", "example.xlsx"]),
        ):
            loader.main()
        self.assertEqual(database.insertFounder.call_args.kwargs["linkedin_follower_count"], 20)


if __name__ == "__main__":
    unittest.main()
