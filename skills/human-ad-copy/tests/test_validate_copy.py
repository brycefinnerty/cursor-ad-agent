#!/usr/bin/env python3
"""Offline tests for the human-ad-copy validator."""

from __future__ import annotations

import io
import json
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import validate_copy  # noqa: E402


class MetaJsonValidationTests(unittest.TestCase):
    def read_fixture(self, name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")

    def test_valid_fixture_has_no_findings(self) -> None:
        report = validate_copy.validate_meta_json(
            self.read_fixture("valid-copy.json"), "valid-copy.json"
        )

        self.assertEqual(report.hard_count, 0)
        self.assertEqual(report.review_count, 0)
        self.assertEqual(
            report.stats["variant_counts"],
            {"bodies": 5, "titles": 5, "descriptions": 3},
        )

    def test_supported_text_objects_for_titles_and_descriptions(self) -> None:
        data = json.loads(self.read_fixture("valid-copy.json"))
        data["titles"][0] = {"text": data["titles"][0]}
        data["descriptions"][0] = {"text": data["descriptions"][0]}

        report = validate_copy.validate_meta_data(data, "objects.json")

        self.assertEqual(report.hard_count, 0)
        self.assertEqual(len(report.units), 13)

    def test_body_objects_are_rejected_for_deployer_compatibility(self) -> None:
        data = json.loads(self.read_fixture("valid-copy.json"))
        data["bodies"][0] = {"text": data["bodies"][0]}

        report = validate_copy.validate_meta_data(data, "body-object.json")

        self.assertIn("ITEM_TYPE", {item.code for item in report.findings})
        self.assertGreater(report.hard_count, 0)

    def test_missing_wrong_and_empty_fields_are_hard(self) -> None:
        data = {
            "bodies": [42],
            "titles": "A title",
        }

        report = validate_copy.validate_meta_data(data, "bad-shape.json")
        codes = {item.code for item in report.findings}

        self.assertTrue({"ITEM_TYPE", "FIELD_TYPE", "MISSING_KEY"} <= codes)
        self.assertGreaterEqual(report.hard_count, 3)

    def test_invalid_json_is_hard(self) -> None:
        report = validate_copy.validate_meta_json(
            '{"bodies": ["missing close"]', "broken.json"
        )

        self.assertEqual(report.hard_count, 1)
        self.assertEqual(report.findings[0].code, "JSON_PARSE")

    def test_non_object_root_is_hard(self) -> None:
        report = validate_copy.validate_meta_json("[]", "array.json")

        self.assertEqual(report.hard_count, 1)
        self.assertEqual(report.findings[0].code, "ROOT_TYPE")

    def test_extra_key_is_review_only(self) -> None:
        data = json.loads(self.read_fixture("valid-copy.json"))
        data["campaign_note"] = "ignored"

        report = validate_copy.validate_meta_data(data, "extra.json")

        self.assertEqual(report.hard_count, 0)
        self.assertIn("EXTRA_KEY", {item.code for item in report.findings})


class EditorialScanTests(unittest.TestCase):
    def read_fixture(self, name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")

    def test_review_fixture_covers_heuristic_categories_without_failing(self) -> None:
        report = validate_copy.validate_meta_json(
            self.read_fixture("review-only-copy.json"), "review-only-copy.json"
        )
        codes = {item.code for item in report.findings}

        self.assertEqual(report.hard_count, 0)
        self.assertTrue(
            {
                "AI_PHRASE",
                "AI_VOCAB",
                "NEGATIVE_PARALLELISM",
                "VAGUE_CLAIM_CUE",
                "PARTICIPLE_TAIL",
                "RHETORICAL_PIVOT",
                "COPULA_AVOIDANCE",
            }
            <= codes
        )

    def test_em_dash_and_normalized_exact_duplicate_are_hard(self) -> None:
        report = validate_copy.validate_meta_json(
            self.read_fixture("hard-fail-copy.json"), "hard-fail-copy.json"
        )
        codes = {item.code for item in report.findings}

        self.assertIn("EM_DASH", codes)
        self.assertIn("EXACT_DUPLICATE", codes)
        self.assertGreaterEqual(report.hard_count, 2)

    def test_lexical_paraphrase_candidate_is_review_only(self) -> None:
        units = [
            validate_copy.TextUnit(
                "title", "titles[0]", "Build weekly reports in half the time"
            ),
            validate_copy.TextUnit(
                "title", "titles[1]", "Build your weekly reports in half the time"
            ),
        ]

        findings = validate_copy.duplicate_findings(units)

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].severity, "REVIEW")
        self.assertEqual(findings[0].code, "PARAPHRASE_CANDIDATE")

    def test_count_and_length_guidance_are_review_only(self) -> None:
        data = {
            "bodies": ["B" * 126],
            "titles": ["T" * 41],
            "descriptions": ["D" * 51],
        }

        report = validate_copy.validate_meta_data(data, "guidance.json")
        codes = {item.code for item in report.findings}

        self.assertEqual(report.hard_count, 0)
        self.assertTrue(
            {
                "VARIANT_COUNT",
                "PRIMARY_OPENING_LENGTH",
                "HEADLINE_LENGTH",
                "DESCRIPTION_LENGTH",
            }
            <= codes
        )

    def test_plain_text_em_dash_fails_but_vocabulary_does_not(self) -> None:
        hard_report = validate_copy.validate_text(
            "One source ID — beside every failed row.", "draft.txt"
        )
        review_report = validate_copy.validate_text(
            "Unlock a seamless reporting workflow.", "draft.txt"
        )

        self.assertEqual(hard_report.hard_count, 1)
        self.assertEqual(review_report.hard_count, 0)
        self.assertGreater(review_report.review_count, 0)

    def test_empty_text_is_hard(self) -> None:
        report = validate_copy.validate_text(" \n ", "empty.txt")

        self.assertEqual(report.hard_count, 1)
        self.assertEqual(report.findings[0].code, "EMPTY_INPUT")


class SkillPackagingTests(unittest.TestCase):
    def test_skill_is_concise_and_has_third_person_meta_triggers(self) -> None:
        skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")

        self.assertLess(len(skill.splitlines()), 500)
        self.assertIn("  Writes and revises", skill)
        for trigger in (
            "Meta",
            "Facebook",
            "Instagram",
            "primary text",
            "headlines",
            "descriptions",
            "copy.json",
        ):
            self.assertIn(trigger, skill)

    def test_skill_links_directly_to_two_one_level_references(self) -> None:
        skill = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
        links = set(re.findall(r"\]\(([^)]+)\)", skill))

        self.assertEqual(
            links,
            {"references/frameworks.md", "references/ai-tells.md"},
        )
        for link in links:
            reference = (SKILL_ROOT / link).read_text(encoding="utf-8")
            self.assertNotRegex(reference, r"\]\([^)]+\)")

    def test_framework_reference_contains_exactly_fifteen_frameworks(self) -> None:
        frameworks = (SKILL_ROOT / "references" / "frameworks.md").read_text(
            encoding="utf-8"
        )
        headings = re.findall(r"^## (\d+)\. ", frameworks, flags=re.MULTILINE)

        self.assertEqual(headings, [str(number) for number in range(1, 16)])

    def test_docs_have_no_source_brand_or_voice_file_dependency(self) -> None:
        documents = [
            SKILL_ROOT / "SKILL.md",
            SKILL_ROOT / "references" / "frameworks.md",
            SKILL_ROOT / "references" / "ai-tells.md",
        ]
        combined = "\n".join(
            path.read_text(encoding="utf-8").casefold() for path in documents
        )

        for source_dependency in (
            "caleb",
            "skool",
            "mrpaidsocial",
            ".claude/",
            "voice/voice.md",
        ):
            self.assertNotIn(source_dependency, combined)


class CliTests(unittest.TestCase):
    def run_main(self, *args: str) -> tuple[int, str]:
        stream = io.StringIO()
        with redirect_stdout(stream):
            exit_code = validate_copy.main(list(args))
        return exit_code, stream.getvalue()

    def test_review_only_cli_returns_zero(self) -> None:
        exit_code, output = self.run_main(
            str(FIXTURES / "review-only-copy.json"), "--output", "json"
        )
        payload = json.loads(output)

        self.assertEqual(exit_code, 0)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["hard_count"], 0)
        self.assertGreater(payload["review_count"], 0)

    def test_hard_cli_returns_one(self) -> None:
        exit_code, output = self.run_main(
            str(FIXTURES / "hard-fail-copy.json"), "--output", "json"
        )
        payload = json.loads(output)

        self.assertEqual(exit_code, 1)
        self.assertEqual(payload["exit_code"], 1)
        self.assertGreater(payload["hard_count"], 0)

    def test_output_disclaims_detector_certainty(self) -> None:
        exit_code, output = self.run_main(
            str(FIXTURES / "valid-copy.json"), "--output", "json"
        )
        payload = json.loads(output)

        self.assertEqual(exit_code, 0)
        self.assertIn("not evidence of AI authorship", payload["disclaimer"])


if __name__ == "__main__":
    unittest.main()
