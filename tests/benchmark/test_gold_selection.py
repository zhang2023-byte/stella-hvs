"""The public gold selection consumes JSON annotations only.

Selection preparation and validation require no YAML twin: the manifest
carries paper ids, experts, and hashes, and never a gold value.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stella.benchmark.gold_selection import (
    contribution_selection_path,
    prepare_selection,
    validate_selection,
)
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload
from stella.benchmark.hvs_contribution_gold_form import save_expert_annotation

EXPERT = "expert-a"
EXPERT_B = "expert-b"
PAPER = "2601.00001"
PAPER_B = "2601.00002"
ROOT = Path(__file__).resolve().parents[2]


def _seed_gold(gold_dir: Path) -> None:
    save_expert_annotation(
        fictional_annotation_payload(version=3), gold_dir, expert_approved=True
    )


def _seed_second_gold(gold_dir: Path, *, expert: str = EXPERT) -> None:
    payload = fictional_annotation_payload(version=3)
    payload["arxiv_id"] = PAPER_B
    payload["annotator"] = expert
    save_expert_annotation(payload, gold_dir, expert_approved=True)


class GoldSelectionJsonOnlyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.gold_dir = self.root / "private-gold"
        self.gold_dir.mkdir()
        _seed_gold(self.gold_dir)
        self._old = os.environ.get("STELLA_GOLD_DIR")
        os.environ["STELLA_GOLD_DIR"] = str(self.gold_dir)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("STELLA_GOLD_DIR", None)
        else:
            os.environ["STELLA_GOLD_DIR"] = self._old
        self._tmp.cleanup()

    def test_selection_consumes_json_without_requiring_a_twin(self) -> None:
        result = prepare_selection(
            {"expert": EXPERT, "papers": [PAPER]}, root=self.root
        )
        self.assertEqual(result["status"], "complete")
        selection_path = contribution_selection_path(self.root, {})
        self.assertTrue(selection_path.is_file())
        selection = json.loads(selection_path.read_text(encoding="utf-8"))
        entry = selection["papers"][0]
        self.assertEqual(entry["arxiv_id"], PAPER)
        self.assertEqual(entry["selected_expert"], EXPERT)
        self.assertTrue(entry["sha256"])
        # No gold values leak into the public artifact.
        rendered = json.dumps(selection)
        for forbidden in ("object_contributions", "quantities", "values"):
            self.assertNotIn(forbidden, rendered)
        # No YAML twin was ever required or produced.
        self.assertEqual(
            [], list((self.gold_dir / PAPER).glob("*.yaml"))
        )

    def test_selection_expands_the_configured_gold_directory(self) -> None:
        with patch.dict(
            os.environ,
            {
                "HOME": str(self.root),
                "STELLA_GOLD_DIR": "~/private-gold",
            },
        ):
            result = prepare_selection(
                {"expert": EXPERT, "papers": [PAPER]}, root=self.root
            )

        self.assertEqual(result["status"], "complete", result)

    def test_validator_accepts_the_json_only_selection(self) -> None:
        result = prepare_selection(
            {"expert": EXPERT, "papers": [PAPER]}, root=self.root
        )
        errors = validate_selection({}, result, root=self.root)
        self.assertEqual([], errors)

    def test_every_paper_gets_its_own_hash_and_selection_is_write_once(self) -> None:
        _seed_second_gold(self.gold_dir)
        first = prepare_selection(
            {"expert": EXPERT, "papers": [PAPER, PAPER_B]}, root=self.root
        )
        self.assertEqual(first["status"], "complete", first)
        entries = (first.get("detail") or {})["selection"]["papers"]
        self.assertEqual([bool(entry.get("sha256")) for entry in entries], [True, True])
        self.assertNotEqual(entries[0]["sha256"], entries[1]["sha256"])
        second = prepare_selection(
            {"expert": EXPERT, "papers": [PAPER, PAPER_B]}, root=self.root
        )
        self.assertEqual(second["status"], "failed")

    def test_selection_supports_an_explicit_expert_per_paper(self) -> None:
        _seed_second_gold(self.gold_dir, expert=EXPERT_B)

        result = prepare_selection(
            {
                "papers": [PAPER, PAPER_B],
                "selected_experts": {PAPER: EXPERT, PAPER_B: EXPERT_B},
            },
            root=self.root,
        )

        self.assertEqual(result["status"], "complete", result)
        entries = (result.get("detail") or {})["selection"]["papers"]
        self.assertEqual(
            [entry["selected_expert"] for entry in entries],
            [EXPERT, EXPERT_B],
        )

    def test_per_paper_expert_map_must_exactly_cover_the_selection(self) -> None:
        _seed_second_gold(self.gold_dir, expert=EXPERT_B)

        result = prepare_selection(
            {
                "papers": [PAPER, PAPER_B],
                "selected_experts": {PAPER: EXPERT},
            },
            root=self.root,
        )

        self.assertEqual(result["status"], "failed")
        self.assertIn("exactly cover", result["failure"]["detail"])

    def test_selection_rejects_ambiguous_global_and_per_paper_experts(self) -> None:
        result = prepare_selection(
            {
                "expert": EXPERT,
                "papers": [PAPER],
                "selected_experts": {PAPER: EXPERT},
            },
            root=self.root,
        )

        self.assertEqual(result["status"], "failed")
        self.assertIn(
            "either expert or selected_experts", result["failure"]["detail"]
        )

    def test_validator_rejects_a_selection_with_gold_values(self) -> None:
        selection_path = contribution_selection_path(self.root, {})
        selection_path.parent.mkdir(parents=True)
        selection_path.write_text(
            json.dumps(
                {
                    "papers": [
                        {
                            "arxiv_id": PAPER,
                            "selected_expert": EXPERT,
                            "sha256": "0" * 64,
                            "quantities": [{"value": 1.0}],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        result = {"status": "complete"}
        errors = validate_selection({}, result, root=self.root)
        self.assertTrue(errors)


class PublishedContributionSelectionTest(unittest.TestCase):
    def test_historical_selections_remain_split_exact_value_free_and_v2(self) -> None:
        campaign = json.loads(
            (
                ROOT
                / "benchmark/campaigns/hvs-extraction-v6/manifest/campaign_manifest.json"
            ).read_text()
        )
        all_papers = [paper["arxiv_id"] for paper in campaign["papers"]]
        expected = {
            "contribution-dev-primary-v3": [
                paper["arxiv_id"]
                for paper in campaign["papers"]
                if paper["split"] == "dev"
            ],
            "contribution-test-primary-v1": [
                paper["arxiv_id"]
                for paper in campaign["papers"]
                if paper["split"] == "test"
            ],
            "contribution-full-primary-v1": all_papers,
        }

        selections = {}
        for selection_id, roster in expected.items():
            path = ROOT / "benchmark" / "gold_selections" / f"{selection_id}.json"
            document = json.loads(path.read_text())
            selections[selection_id] = document
            self.assertEqual(document["selection_id"], selection_id)
            self.assertEqual(
                document["target_schema"],
                {"name": "benchmark.hvs_contribution_annotation", "version": 2},
            )
            self.assertEqual(
                [entry["arxiv_id"] for entry in document["papers"]], roster
            )
            rendered = json.dumps(document)
            for forbidden in ("object_contributions", "quantities", "values"):
                self.assertNotIn(forbidden, rendered)
            self.assertTrue(
                all(len(entry.get("sha256", "")) == 64 for entry in document["papers"])
            )

        full_by_paper = {
            entry["arxiv_id"]: entry
            for entry in selections["contribution-full-primary-v1"]["papers"]
        }
        for split_id in (
            "contribution-dev-primary-v3",
            "contribution-test-primary-v1",
        ):
            for entry in selections[split_id]["papers"]:
                self.assertEqual(entry, full_by_paper[entry["arxiv_id"]])


if __name__ == "__main__":
    unittest.main()
