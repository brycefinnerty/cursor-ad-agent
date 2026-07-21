#!/usr/bin/env python3
"""Offline contract tests for the competitor-ad-research skill."""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT_DIR = SKILL_DIR / "scripts"
REPO_ROOT = SKILL_DIR.parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

import _common  # noqa: E402
import extract_creatives  # noqa: E402
import rank_competitors  # noqa: E402
import research_competitors  # noqa: E402


class CliHelpTests(unittest.TestCase):
    def test_all_cli_help_contracts_are_offline(self) -> None:
        environment = dict(os.environ)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        for script_name in (
            "research_competitors.py",
            "extract_creatives.py",
            "rank_competitors.py",
        ):
            completed = subprocess.run(
                [sys.executable, str(SCRIPT_DIR / script_name), "--help"],
                cwd=str(REPO_ROOT),
                env=environment,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("usage:", completed.stdout.casefold())

    def test_scripts_are_executable(self) -> None:
        for script_name in (
            "_common.py",
            "research_competitors.py",
            "extract_creatives.py",
            "rank_competitors.py",
        ):
            self.assertTrue(os.access(SCRIPT_DIR / script_name, os.X_OK), script_name)


class PullContractTests(unittest.TestCase):
    def test_full_copy_is_preserved_and_snapshot_token_is_removed(self) -> None:
        source = {
            "id": "123",
            "page_id": "456",
            "page_name": "Example",
            "ad_snapshot_url": (
                "https://www.facebook.com/ads/archive/render_ad/"
                "?id=123&access_token=secret-value&other=kept"
            ),
            "ad_creative_bodies": ["  First body\nsecond line  ", "Second body"],
            "ad_creative_link_titles": ["Headline one", "Headline two"],
            "ad_creative_link_descriptions": ["Description"],
            "ad_creative_link_captions": ["example.com"],
        }
        normalized = research_competitors.normalize_ad(source, ["Example=456"])
        self.assertEqual(
            normalized["ad_creative_bodies"],
            ["  First body\nsecond line  ", "Second body"],
        )
        self.assertEqual(normalized["copy"]["headlines"], ["Headline one", "Headline two"])
        self.assertNotIn("secret-value", normalized["ad_snapshot_url"])
        self.assertIn("other=kept", normalized["ad_snapshot_url"])

    def test_deduplication_uses_ad_library_id_and_merges_copy(self) -> None:
        records = [
            {"ad_library_id": "123", "ad_creative_bodies": ["A"]},
            {"id": "123", "ad_creative_bodies": ["B"]},
            {"ad_library_id": "999", "ad_creative_bodies": ["A"]},
        ]
        deduped, missing = _common.dedupe_ads(records)
        self.assertEqual(missing, 0)
        self.assertEqual(len(deduped), 2)
        self.assertEqual(deduped[0]["ad_creative_bodies"], ["A", "B"])

    def test_page_resolution_accepts_only_unique_exact_name(self) -> None:
        records = [
            {"page_id": "1", "page_name": "Acme Labs", "id": "a"},
            {"page_id": "1", "page_name": "Acme Labs", "id": "b"},
            {"page_id": "2", "page_name": "Acme Labs UK", "id": "c"},
        ]
        selected, _candidates, reason = research_competitors.select_exact_candidate(
            "ACME LABS!", records
        )
        self.assertEqual(reason, "unique_exact_name")
        self.assertEqual(selected["page_id"], "1")

        selected, _candidates, reason = research_competitors.select_exact_candidate(
            "Acme", records
        )
        self.assertIsNone(selected)
        self.assertEqual(reason, "no_exact_name_match")

    def test_ambiguous_exact_page_name_is_refused(self) -> None:
        records = [
            {"page_id": "1", "page_name": "Same Brand"},
            {"page_id": "2", "page_name": "Same Brand"},
        ]
        selected, _candidates, reason = research_competitors.select_exact_candidate(
            "Same Brand", records
        )
        self.assertIsNone(selected)
        self.assertEqual(reason, "ambiguous_exact_name")

    def test_exact_match_is_checked_beyond_displayed_candidate_top_ten(self) -> None:
        records = []
        for index in range(10):
            records.extend(
                {"page_id": str(index), "page_name": "Popular {}".format(index)}
                for _repeat in range(2)
            )
        records.append({"page_id": "exact", "page_name": "Exact Small Page"})
        selected, candidates, reason = research_competitors.select_exact_candidate(
            "Exact Small Page", records
        )
        self.assertEqual(len(candidates), 10)
        self.assertEqual(reason, "unique_exact_name")
        self.assertEqual(selected["page_id"], "exact")

    def test_post_url_is_not_mistaken_for_page_id(self) -> None:
        page_id, handle, error = research_competitors._parse_facebook_url(
            "https://www.facebook.com/example/posts/123456789"
        )
        self.assertIsNone(page_id)
        self.assertIsNone(handle)
        self.assertEqual(error, "facebook_url_is_not_an_unambiguous_page_url")


class CreativeContractTests(unittest.TestCase):
    def test_candidate_filter_rejects_small_or_non_cdn_images(self) -> None:
        candidates = [
            {
                "url": "https://scontent.example.fbcdn.net/creative.jpg",
                "media_type": "image",
                "width": 1080,
                "height": 1080,
                "source": "snapshot_dom_img",
            },
            {
                "url": "https://scontent.example.fbcdn.net/icon.jpg",
                "media_type": "image",
                "width": 40,
                "height": 40,
            },
            {
                "url": "https://example.com/unrelated.jpg",
                "media_type": "image",
                "width": 1080,
                "height": 1080,
            },
        ]
        filtered = extract_creatives.filter_media_candidates(candidates)
        self.assertEqual(len(filtered), 1)
        self.assertIn("creative.jpg", filtered[0]["url"])

    def test_runtime_snapshot_auth_is_in_memory_and_scrubbable(self) -> None:
        runtime_url, secrets = extract_creatives._runtime_snapshot_url(
            "https://www.facebook.com/render?id=123", "very-secret"
        )
        self.assertIn("access_token=very-secret", runtime_url)
        self.assertIn("very-secret", secrets)
        self.assertNotIn("very-secret", _common.strip_sensitive_query(runtime_url))
        self.assertNotIn("very-secret", _common.redact_secrets(runtime_url, secrets))


class RankingContractTests(unittest.TestCase):
    def sample_ad(self) -> dict:
        return {
            "ad_library_id": "123",
            "ad_library_url": "https://www.facebook.com/ads/library/?id=123",
            "page_id": "456",
            "page_name": "Example Page",
            "ad_delivery_start_time": "2025-01-01",
            "ad_delivery_stop_time": None,
            "publisher_platforms": ["facebook", "instagram"],
            "ad_creative_bodies": ["Full body"],
            "ad_creative_link_titles": ["Headline"],
            "ad_creative_link_descriptions": ["Description"],
            "ad_creative_link_captions": ["example.com"],
            "ad_snapshot_url": "https://www.facebook.com/render?id=123",
        }

    def test_score_calls_longevity_a_proxy_not_performance(self) -> None:
        score = rank_competitors.score_ad(self.sample_ad(), date(2026, 1, 1))
        self.assertIn("commercial_longevity_proxy", score["score_components"])
        self.assertIn("not evidence", score["interpretation"])
        self.assertIn("performance", score["interpretation"])
        self.assertLessEqual(score["objective_leverage_score"], 100)

    def test_unannotated_brief_does_not_invent_a_motif(self) -> None:
        ranked = rank_competitors.rank_ads([self.sample_ad()], date(2026, 1, 1))
        brief_path = REPO_ROOT / "outputs" / "competitor-research" / "example" / "BRIEF.md"
        brief = rank_competitors.render_brief(
            ranked, {}, top=1, as_of=date(2026, 1, 1), brief_path=brief_path
        )
        self.assertIn("Motif:** Not annotated", brief)
        self.assertIn("**not performance**", brief)
        self.assertIn("Full body", brief)

    def test_motif_without_evidence_is_rejected(self) -> None:
        with self.assertRaisesRegex(_common.ContractError, "without both evidence"):
            rank_competitors.validate_annotations(
                {
                    "ads": {
                        "123": {
                            "motif": "Invented motif",
                            "observed_from": "outputs/example.jpg",
                        }
                    }
                },
                [self.sample_ad()],
            )

    def test_annotations_never_change_objective_score(self) -> None:
        score_before = rank_competitors.score_ad(self.sample_ad(), date(2026, 1, 1))
        annotated = dict(self.sample_ad())
        annotated["annotation"] = {
            "priority": "high",
            "why_relevant": "Subjective note",
        }
        score_after = rank_competitors.score_ad(annotated, date(2026, 1, 1))
        self.assertEqual(
            score_before["objective_leverage_score"],
            score_after["objective_leverage_score"],
        )


class SkillPackagingTests(unittest.TestCase):
    def test_skill_is_under_500_lines_and_has_third_person_triggers(self) -> None:
        lines = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(lines), 500)
        description = next(line for line in lines if line.startswith("description:"))
        self.assertTrue(description.startswith("description: Researches "))
        self.assertIn("Use when", description)
        self.assertIn("Does not trigger", description)

    def test_base_requirements_are_only_requests_and_dotenv(self) -> None:
        requirements = {
            line.strip()
            for line in (SKILL_DIR / "requirements.txt")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        self.assertEqual(requirements, {"requests", "python-dotenv"})

    def test_no_hard_coded_personal_paths(self) -> None:
        forbidden = ("/" + "Users" + "/", "/" + "Volumes" + "/")
        text_suffixes = {".md", ".py", ".txt", ".json"}
        for path in SKILL_DIR.rglob("*"):
            if not path.is_file() or path.suffix not in text_suffixes:
                continue
            text = path.read_text(encoding="utf-8")
            for needle in forbidden:
                self.assertNotIn(needle, text, str(path))

    def test_output_root_contract(self) -> None:
        expected = REPO_ROOT / "outputs" / "competitor-research"
        self.assertEqual(_common.OUTPUT_ROOT, expected)


if __name__ == "__main__":
    unittest.main()
