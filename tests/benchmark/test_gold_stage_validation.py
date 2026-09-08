"""Stage A work validation with fictional records and isolated work roots."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from stella.benchmark.hvs_contribution_gold import (
    HvsContributionGoldAnnotationV3,
    validate_contribution_gold_annotation,
)
from stella.benchmark.hvs_contribution_gold_form import (
    save_annotation,
    save_expert_annotation,
    validate_annotation,
    validate_draft_gate,
)
from stella.benchmark.hvs_contribution_stage_validation import (
    HvsContributionStageADraftV3,
    validate_stage_a_payload,
)
from stella.schema_registry import (
    MODELLED_ARTIFACTS,
    STAGE_A_VALIDATION_VIEW,
    check_views,
    generate_views,
    generated_schema_views,
)
from stella.workflows import GoldAnnotationRequest
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload


def stage_a_payload(*, version: int = 3) -> dict:
    document = fictional_annotation_payload(version=version)
    document["annotation_process"]["reconciliation_agent"] = ""
    document["annotation_process"]["reconciliation_model"] = ""
    return document


class StageAModelTest(unittest.TestCase):
    def test_valid_stage_a_preserves_input_and_fails_final_validation(self) -> None:
        document = stage_a_payload()
        before = copy.deepcopy(document)
        annotation = validate_stage_a_payload(document)
        self.assertEqual(annotation.annotation_process.reconciliation_agent, "")
        self.assertEqual(document, before)
        with self.assertRaises(ValidationError):
            HvsContributionGoldAnnotationV3.model_validate(document)

    def test_stage_a_requires_explicit_empty_reconciliation_fields(self) -> None:
        for field in ("reconciliation_agent", "reconciliation_model"):
            for invalid in (None, " ", "PENDING_STAGE_B", "reconciler"):
                with self.subTest(field=field, value=invalid):
                    document = stage_a_payload()
                    document["annotation_process"][field] = invalid
                    with self.assertRaises(ValidationError):
                        validate_stage_a_payload(document)
            document = stage_a_payload()
            del document["annotation_process"][field]
            with self.assertRaises(ValidationError):
                validate_stage_a_payload(document)

    def test_stage_a_requires_nonblank_preannotation_identity(self) -> None:
        for field in ("preannotation_agent", "preannotation_model"):
            for invalid in (None, "", " \t\n"):
                with self.subTest(field=field, value=invalid):
                    document = stage_a_payload()
                    document["annotation_process"][field] = invalid
                    with self.assertRaises(ValidationError):
                        validate_stage_a_payload(document)
            document = stage_a_payload()
            del document["annotation_process"][field]
            with self.assertRaises(ValidationError):
                validate_stage_a_payload(document)

    def test_stage_a_rejects_wrong_protocol_version_and_final_canary(self) -> None:
        for update in (
            {"schema": {"name": "benchmark.hvs_contribution_annotation", "version": 2}},
            {"canary": "a-final-canary"},
            {"annotation_process": {**stage_a_payload()["annotation_process"], "protocol": "other"}},
        ):
            with self.subTest(update=update):
                document = stage_a_payload()
                document.update(update)
                with self.assertRaises(ValidationError):
                    validate_stage_a_payload(document)

    def test_final_payload_validates_only_after_completed_reconciliation(self) -> None:
        document = fictional_annotation_payload(version=3)
        HvsContributionGoldAnnotationV3.model_validate(document)
        with self.assertRaises(ValidationError):
            validate_stage_a_payload(document)

    def test_stage_a_inherits_all_v3_scientific_fields_and_validators(self) -> None:
        for name, field in HvsContributionGoldAnnotationV3.model_fields.items():
            if name not in {"annotation_process", "canary"}:
                self.assertEqual(
                    HvsContributionStageADraftV3.model_fields[name].annotation,
                    field.annotation,
                )

    def test_semantic_failures_are_rejected_at_both_stages(self) -> None:
        for case in ("duplicate_identifier", "duplicate_quantity", "empty_value", "missing_evidence", "deferred_value"):
            with self.subTest(case=case):
                document = fictional_annotation_payload(version=3)
                contribution = document["contributions"][0]
                group = contribution["quantities"][0]
                if case == "duplicate_identifier":
                    document["contributions"].append(copy.deepcopy(contribution))
                elif case == "duplicate_quantity":
                    contribution["quantities"].append(copy.deepcopy(group))
                elif case == "empty_value":
                    group["values"][0]["value"] = ""
                elif case == "missing_evidence":
                    contribution["contribution_evidence"] = []
                else:
                    contribution["quantity_conflicts"] = [{
                        "quantity": group["quantity"],
                        "reason": "Two conflicting printings remain deferred.",
                        "evidence": [{"location": "Table 2"}, {"location": "Table 3"}],
                    }]
                with self.assertRaises(ValidationError):
                    HvsContributionGoldAnnotationV3.model_validate(document)
                document["annotation_process"]["reconciliation_agent"] = ""
                document["annotation_process"]["reconciliation_model"] = ""
                with self.assertRaises(ValidationError):
                    validate_stage_a_payload(document)

    def test_generated_view_is_work_only_and_exposes_process_requirements(self) -> None:
        view = generated_schema_views()[STAGE_A_VALIDATION_VIEW]
        metadata = view["_stella_generated"]
        self.assertTrue(metadata["private_work_only"])
        self.assertFalse(metadata["scoring_input"])
        self.assertNotIn(("benchmark.hvs_contribution_annotation.stage_a", 1), MODELLED_ARTIFACTS)
        process = view["$defs"]["StageAAnnotationProcess"]
        for field in ("reconciliation_agent", "reconciliation_model"):
            self.assertIn(field, process["required"])
            self.assertEqual(process["properties"][field]["const"], "")
            self.assertNotIn("default", process["properties"][field])
        for field in ("preannotation_agent", "preannotation_model"):
            self.assertIn(field, process["required"])
            self.assertEqual(process["properties"][field]["pattern"], r"\S")

    def test_stage_view_generation_and_drift_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            contracts = Path(tmp) / "contracts"
            generate_views(contracts_dir=contracts)
            path = contracts / STAGE_A_VALIDATION_VIEW.relative_to("contracts")
            self.assertTrue(path.is_file())
            self.assertEqual(check_views(contracts_dir=contracts)["drift"], [])
            self.assertEqual(generate_views(contracts_dir=contracts)["changed"], [])
            path.write_text("{}", encoding="utf-8")
            self.assertIn(
                STAGE_A_VALIDATION_VIEW.as_posix(),
                check_views(contracts_dir=contracts)["drift"],
            )
            self.assertEqual(path.read_text(encoding="utf-8"), "{}")


class StageValidationAdapterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.work = self.root / "work"
        self.gold = self.root / "gold"
        self.paper = "2601.00001"
        self.expert = "expert-a"
        self.directory = self.work / self.paper
        self.directory.mkdir(parents=True)
        self.preannotation = self.directory / "preannotation.json"
        self.draft = self.directory / f"draft_{self.expert}.json"
        env = patch.dict(os.environ, {
            "STELLA_GOLD_WORK_DIR": str(self.work),
            "STELLA_GOLD_DIR": str(self.gold),
        })
        env.start()
        self.addCleanup(env.stop)
        self.request = {
            "action": "validate", "validation_stage": "stage_a",
            "papers": [self.paper], "expert": self.expert,
            "authorities": {"gold_private": True},
        }

    def _write(self, path: Path, document: dict) -> bytes:
        raw = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()
        path.write_bytes(raw)
        return raw

    def _validate(self, request: dict | None = None) -> dict:
        return validate_annotation(request or self.request, root=self.root, paper_id=self.paper)

    def test_stage_a_reads_only_preannotation_and_binds_its_bytes(self) -> None:
        raw = self._write(self.preannotation, stage_a_payload())
        self.draft.write_bytes(b"invalid and unrelated")
        result = self._validate()
        self.assertEqual(result["status"], "complete")
        detail = result["detail"]
        self.assertEqual(detail["validation_stage"], "stage_a")
        self.assertFalse(detail["final_schema_validated"])
        self.assertEqual(detail["arxiv_id"], self.paper)
        self.assertEqual(detail["annotator"], self.expert)
        self.assertEqual(detail["artifact_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(validate_draft_gate(self.request, result, root=self.root), [])
        self.assertEqual(self.preannotation.read_bytes(), raw)
        self.assertEqual(self.draft.read_bytes(), b"invalid and unrelated")
        self.assertFalse(self.gold.exists())

    def test_final_default_reads_only_draft(self) -> None:
        self.preannotation.write_bytes(b"invalid and unrelated")
        raw = self._write(self.draft, fictional_annotation_payload(version=4))
        request = {k: v for k, v in self.request.items() if k != "validation_stage"}
        result = self._validate(request)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["detail"]["validation_stage"], "final")
        self.assertTrue(result["detail"]["final_schema_validated"])
        self.assertEqual(result["detail"]["artifact_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(validate_draft_gate(request, result, root=self.root), [])

    def test_final_validation_and_save_reject_stage_a(self) -> None:
        self._write(self.draft, stage_a_payload(version=4))
        request = {**self.request, "validation_stage": "final"}
        self.assertEqual(self._validate(request)["status"], "failed")
        with self.assertRaises(ValidationError):
            save_expert_annotation(stage_a_payload(version=4), self.gold, expert_approved=True)
        result = save_annotation(
            {**request, "action": "save", "expert_approved": True},
            root=self.root, paper_id=self.paper,
        )
        self.assertEqual(result["status"], "failed")
        self.assertFalse(self.gold.exists())

    def test_gate_rejects_even_semantically_equal_changed_bytes(self) -> None:
        self._write(self.preannotation, stage_a_payload())
        result = self._validate()
        self.preannotation.write_bytes(self.preannotation.read_bytes() + b"\n")
        self.assertTrue(validate_draft_gate(self.request, result, root=self.root))

    def test_gate_rejects_changed_stage_identity_path_hash_or_missing_receipt(self) -> None:
        self._write(self.preannotation, stage_a_payload())
        result = self._validate()
        for key, value in {
            "validation_stage": "final", "arxiv_id": "2601.00002",
            "annotator": "other", "artifact_path": str(self.draft),
            "artifact_sha256": "0" * 64, "final_schema_validated": True,
        }.items():
            with self.subTest(key=key):
                changed = copy.deepcopy(result)
                changed["detail"][key] = value
                self.assertTrue(validate_draft_gate(self.request, changed, root=self.root))
        self.assertTrue(validate_draft_gate(self.request, {"status": "complete"}, root=self.root))

    def test_gate_revalidates_semantics_even_with_a_matching_sha(self) -> None:
        self._write(self.preannotation, stage_a_payload())
        result = self._validate()
        invalid = stage_a_payload()
        invalid["contributions"][0]["contribution_evidence"] = []
        raw = self._write(self.preannotation, invalid)
        result["detail"]["artifact_sha256"] = hashlib.sha256(raw).hexdigest()
        self.assertTrue(validate_draft_gate(self.request, result, root=self.root))

    def test_missing_unsafe_wrong_identity_or_unselected_input_is_rejected(self) -> None:
        self.assertEqual(self._validate()["status"], "failed")
        for field, value in (("annotator", "other"), ("arxiv_id", "2601.00002")):
            document = stage_a_payload()
            document[field] = value
            self._write(self.preannotation, document)
            self.assertEqual(self._validate()["status"], "failed")
        self._write(self.preannotation, stage_a_payload())
        self.assertEqual(self._validate({**self.request, "papers": ["2601.00002"]})["status"], "failed")
        self.preannotation.unlink()
        outside = self.root / "outside.json"
        self._write(outside, stage_a_payload())
        self.preannotation.symlink_to(outside)
        self.assertEqual(self._validate()["status"], "failed")

    def test_validation_requires_private_authority(self) -> None:
        self._write(self.preannotation, stage_a_payload())
        result = self._validate({**self.request, "authorities": {}})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["blockers"], ["gold_private"])

    def test_errors_do_not_emit_rejected_scientific_values(self) -> None:
        document = stage_a_payload()
        document["contributions"][0]["quantities"][0]["values"][0]["source"] = "PRIVATE_FICTIONAL_SENTINEL"
        self._write(self.preannotation, document)
        result = self._validate()
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("PRIVATE_FICTIONAL_SENTINEL", json.dumps(result))


class StageValidationRequestTest(unittest.TestCase):
    def test_default_is_final_and_stage_a_is_explicit(self) -> None:
        kwargs = {"action": "validate", "papers": ["2601.00001"], "expert": "expert-a"}
        self.assertEqual(GoldAnnotationRequest(**kwargs).validation_stage, "final")
        for phases in (None, ["validate"]):
            request = GoldAnnotationRequest(**kwargs, validation_stage="stage_a", phases=phases)
            self.assertEqual(request.validation_stage, "stage_a")

    def test_stage_a_cannot_select_other_actions_or_phase_overrides(self) -> None:
        for action, phases in (
            ("save", None), ("open", None), ("queue", None),
            ("validate", ["save"]), ("validate", ["validate", "save"]),
            ("validate", ["validate", "validate"]), ("validate", []),
            ("save", ["validate"]),
        ):
            with self.subTest(action=action, phases=phases):
                with self.assertRaises(ValidationError):
                    GoldAnnotationRequest(
                        action=action, phases=phases, validation_stage="stage_a",
                        papers=["2601.00001"], expert="expert-a",
                    )


if __name__ == "__main__":
    unittest.main()
