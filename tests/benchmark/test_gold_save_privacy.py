"""Public save failures expose stable stages and types, never private values."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from stella.benchmark import hvs_contribution_gold_form as form
from stella.benchmark.hvs_contribution_gold import HvsContributionGoldAnnotationV4
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload


PRIVATE_SENTINEL = "SYNTHETIC_PRIVATE_VALUE_93817"


class GoldSavePublicFailurePrivacyTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.gold = self.root / "synthetic-gold"
        self.work = self.root / "synthetic-work"
        self.gold.mkdir()
        self.work.mkdir()
        self.document = fictional_annotation_payload(version=4)
        self.paper = self.document["arxiv_id"]
        self.expert = self.document["annotator"]
        self.active = self.gold / self.paper / f"annotation_{self.expert}.json"
        self.draft = self.work / self.paper / f"draft_{self.expert}.json"
        form.save_draft(self.document, self.work)
        self.request = {
            "action": "save", "expert": self.expert, "papers": [self.paper],
            "expert_approved": True, "retain_migration_work": True,
            "expected_current_sha256": "a" * 64,
            "authorities": {"gold_private": True, "supersede": True},
            "legacy_selection_id": "synthetic-selection",
            "legacy_preservation_ref": "synthetic-ref",
        }
        environment = patch.dict(os.environ, {
            "STELLA_GOLD_DIR": str(self.gold), "STELLA_GOLD_WORK_DIR": str(self.work),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def private_validation_error(self) -> ValidationError:
        invalid = fictional_annotation_payload(version=4)
        invalid["contributions"][0]["contribution_type"] = PRIVATE_SENTINEL
        try:
            HvsContributionGoldAnnotationV4.model_validate(invalid)
        except ValidationError as error:
            self.assertIn(PRIVATE_SENTINEL, str(error))
            return error
        self.fail("synthetic invalid literal must fail validation")

    def seed_active(self, *, legacy: bool = False) -> None:
        self.active.parent.mkdir(parents=True)
        self.active.write_text(json.dumps({"schema": "synthetic-legacy"} if legacy else self.document))
        if legacy:
            self.active.with_suffix(".yaml").write_text("synthetic: legacy\n")

    def assert_private_failure(self, target: str, stage: str, error: Exception) -> None:
        before = {path: path.read_bytes() for path in (self.active, self.active.with_suffix(".yaml"),
                                                      self.draft) if path.exists()}
        patch_options = {}
        effect = error
        if target == "pathlib.Path.read_text":
            original_read = Path.read_text

            def fail_active_read(path, *args, **kwargs):
                if path == self.active:
                    raise error
                return original_read(path, *args, **kwargs)

            effect = fail_active_read
            patch_options["autospec"] = True
        with patch(target, side_effect=effect, **patch_options):
            result = form.save_annotation(self.request, root=self.root, paper_id=self.paper)
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual(result["detail"]["errors"], [{"stage": stage, "type": type(error).__name__}])
        rendered = json.dumps(result)
        self.assertNotIn(PRIVATE_SENTINEL, rendered)
        self.assertNotIn("input_value", rendered)
        self.assertNotIn("input_type", rendered)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        if self.active not in before:
            self.assertFalse(self.active.exists())

    def test_validation_gate_exception_cannot_escape_to_public_runtime(self) -> None:
        self.assert_private_failure(
            "stella.benchmark.hvs_contribution_gold_form.validate_annotation",
            "save_validation", self.private_validation_error(),
        )

    def test_changed_draft_read_exception_is_redacted(self) -> None:
        self.assert_private_failure(
            "stella.benchmark.hvs_contribution_gold_form.load_draft", "draft_read",
            RuntimeError(f"wrapped draft validator: {self.private_validation_error()}"),
        )

    def test_canonical_read_exception_is_redacted(self) -> None:
        self.seed_active()
        self.assert_private_failure(
            "pathlib.Path.read_text", "canonical_read", OSError(PRIVATE_SENTINEL),
        )

    def test_retained_inspection_exception_is_redacted(self) -> None:
        self.seed_active()
        self.assert_private_failure(
            "stella.benchmark.hvs_contribution_gold_form.existing_migration_artifacts",
            "retained_migration_inspection", OSError(PRIVATE_SENTINEL),
        )

    def test_revision_wrapped_validation_exception_is_redacted(self) -> None:
        self.seed_active()
        self.assert_private_failure(
            "stella.benchmark.contribution_gold_revision.revise_contribution_annotation",
            "contribution_revision",
            RuntimeError(f"revision rejected scientific content: {self.private_validation_error()}"),
        )

    def test_legacy_archive_exception_is_redacted(self) -> None:
        self.seed_active(legacy=True)
        self.assert_private_failure(
            "stella.benchmark.legacy_gold_archive.resolve_legacy_gold_archive_plan",
            "legacy_archive_replacement", ValueError(PRIVATE_SENTINEL),
        )

    def test_first_publication_validation_exception_is_redacted(self) -> None:
        self.assert_private_failure(
            "stella.benchmark.hvs_contribution_gold_form._expert_save_annotation",
            "annotation_publication", self.private_validation_error(),
        )


if __name__ == "__main__":
    unittest.main()
