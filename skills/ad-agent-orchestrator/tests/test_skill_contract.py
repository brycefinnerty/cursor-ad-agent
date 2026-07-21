import json
import re
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parents[1]
SKILL_PATH = SKILL_DIR / "SKILL.md"
RUN_CONTRACT_PATH = SKILL_DIR / "run-contract.md"
TEST_PLAN_PATH = SKILL_DIR / "test-plan.md"
DOC_PATHS = (SKILL_PATH, RUN_CONTRACT_PATH, TEST_PLAN_PATH)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def json_blocks(text: str):
    for match in re.finditer(r"```json\n(.*?)\n```", text, flags=re.DOTALL):
        yield json.loads(match.group(1))


class SkillContractTests(unittest.TestCase):
    def test_skill_is_concise_and_discoverable(self):
        text = read(SKILL_PATH)
        self.assertLess(len(text.splitlines()), 500)
        self.assertTrue(text.startswith("---\nname: ad-agent-orchestrator\n"))
        frontmatter = text.split("---", 2)[1]
        description = re.search(
            r"description:\s*>-\n(?P<body>(?:\s{2}.+\n)+)", frontmatter
        )
        self.assertIsNotNone(description)
        normalized = " ".join(
            line.strip() for line in description.group("body").splitlines()
        )
        self.assertTrue(normalized.startswith("Orchestrates "))
        self.assertIn("Applies when", normalized)

    def test_required_components_are_composed(self):
        text = read(SKILL_PATH)
        required = (
            "competitor-ad-research",
            "human-ad-copy",
            "chatgpt-image-ad",
            "nano-banana-image-ad",
            "image-ad-clone",
            "arcads-external-api",
            "clone-ad",
            "shared/skills/meta-ad-builder",
            "meta-performance-loop",
            "scripts/lib/ad_agent_lineage.py",
        )
        for value in required:
            with self.subTest(value=value):
                self.assertIn(value, text)

    def test_all_required_gates_are_explicit(self):
        text = read(SKILL_PATH)
        gates = (
            "G1 RESEARCH_SELECTION",
            "G2 TEST_MATRIX",
            "G3 DIALOGUE",
            "G4 ARCADS_CREDITS",
            "G5 ASSET_SELECTION",
            "G6 COPY_APPROVAL",
            "G7 META_DRY_RUN",
            "G8 PAUSED_DEPLOY",
            "G9 ACTIVATE",
            "G10 PERFORMANCE_THRESHOLDS",
        )
        for gate in gates:
            with self.subTest(gate=gate):
                self.assertIn(gate, text)

    def test_state_machine_has_all_states(self):
        text = read(SKILL_PATH)
        states = (
            "S0 `SCOPED`",
            "S1 `RESEARCHED`",
            "S2 `PLANNED`",
            "S3 `GENERATION_READY`",
            "S4 `ASSETS_READY`",
            "S5 `COPY_READY`",
            "S6 `META_PLAN_READY`",
            "S7 `DRY_RUN_REVIEWED`",
            "S8 `DEPLOYED_PAUSED`",
            "S9 `ACTIVATED`",
            "S10 `MEASURED`",
            "S11 `REVIEWED`",
        )
        for state in states:
            with self.subTest(state=state):
                self.assertIn(state, text)

    def test_exact_lineage_event_commands_are_documented(self):
        text = "\n".join(read(path) for path in DOC_PATHS)
        self.assertRegex(
            text,
            r"python3 scripts/lib/ad_agent_lineage\.py init\s+\\\n"
            r"(?:.*\n){0,5}?\s*--run-id ",
        )
        events = (
            "research.completed",
            "concept.created",
            "asset.generated",
            "copy.approved",
            "recommendation.created",
            "run.completed",
        )
        for event in events:
            with self.subTest(event=event):
                self.assertRegex(text, rf"--type {re.escape(event)}\s+\\")
        self.assertIn("appends `run.created`", text)
        self.assertIn("append `ad.deployed`", text)
        self.assertIn("append `performance.snapshot`", text)

    def test_safety_contract_is_explicit(self):
        text = read(SKILL_PATH)
        normalized = " ".join(text.split())
        required = (
            "bounded still-image QA-fix retries",
            "Disclose possible retry credit exposure at G4",
            "never unbounded auto-retry",
            "Deploy ads PAUSED",
            "requires the exact confirmation `ACTIVATE`",
            "Never invent a claim",
            "adaptation-readiness proxy only",
            "do not prove which creative element caused",
        )
        for value in required:
            with self.subTest(value=value):
                self.assertIn(value, normalized)

    def test_one_level_references_exist(self):
        text = read(SKILL_PATH)
        for filename in ("run-contract.md", "test-plan.md"):
            with self.subTest(filename=filename):
                self.assertIn(f"]({filename})", text)
                self.assertTrue((SKILL_DIR / filename).is_file())

    def test_all_json_examples_parse(self):
        count = 0
        for path in DOC_PATHS:
            for _ in json_blocks(read(path)):
                count += 1
        self.assertGreaterEqual(count, 10)

    def test_learning_matrix_changes_one_declared_variable(self):
        blocks = list(json_blocks(read(TEST_PLAN_PATH)))
        matrix = next(block for block in blocks if "matrix_id" in block)
        self.assertEqual(matrix["test_intent"], "learn")
        self.assertEqual(len(matrix["cells"]), 2)
        values = {cell["variable_value"] for cell in matrix["cells"]}
        self.assertEqual(
            values,
            {
                matrix["variable_under_test"]["control_value"],
                *matrix["variable_under_test"]["variant_values"],
            },
        )
        self.assertIn("held_constant", matrix)

    def test_contract_tests_are_offline(self):
        text = read(Path(__file__))
        forbidden = ("requests", "urllib", "http.client", "subprocess", "socket")
        for module in forbidden:
            with self.subTest(module=module):
                self.assertNotIn(f"import {module}", text)


if __name__ == "__main__":
    unittest.main()
