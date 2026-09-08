"""Synthetic version-boundary and conflict-delivery regressions."""
from __future__ import annotations

import copy
import json
import unittest

from pydantic import ValidationError

from stella.benchmark.hvs_contribution_gold import (
    HvsContributionGoldAnnotationV3,
    migrate_contribution_annotation_to_v3,
    validate_contribution_gold_annotation,
)
from stella.benchmark.hvs_contribution_scoring import (
    _value_tiebreak_fingerprint,
    score_contribution_paper,
    score_contribution_suite,
)
from stella.lit.hvs_contribution_models import (
    LiteratureHvsContributionsRecordV3,
    QuantityConflict,
    migrate_contribution_document_to_v3,
    validate_literature_hvs_contributions_document,
)
from stella.schema_registry import build_generated_schema_payload
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload
from tests.benchmark.test_hvs_contribution_scoring import (
    ai_document, gold_payload, public_scorecard, ARXIV,
)
from tests.lit.test_hvs_contribution_models import contributions_document, text_ref


class ContributionV3Test(unittest.TestCase):
    def test_old_readers_preserve_preference_new_contract_omits_it(self):
        for version in (1, 2):
            for preferred in (True, False, None):
                with self.subTest(version=version, preferred=preferred):
                    old = contributions_document()
                    old["schema"]["version"] = version
                    old["object_contributions"][0]["quantities"][0]["values"][0]["paper_preferred"] = preferred
                    before = copy.deepcopy(old)
                    validated = validate_literature_hvs_contributions_document(old)
                    self.assertIs(validated.object_contributions[0].quantities[0].values[0].paper_preferred, preferred)
                    with self.assertRaises(ValueError):
                        validate_literature_hvs_contributions_document(old, require_current=True)
                    migrated = migrate_contribution_document_to_v3(old)
                    self.assertEqual(old, before)
                    self.assertEqual(migrated["schema"]["version"], 3)
                    value = migrated["object_contributions"][0]["quantities"][0]["values"][0]
                    self.assertNotIn("paper_preferred", value)
                    self.assertEqual(value["source"], before["object_contributions"][0]["quantities"][0]["values"][0]["source"])
                    self.assertEqual(value["direct_evidence"], before["object_contributions"][0]["quantities"][0]["values"][0]["direct_evidence"])
                    value["paper_preferred"] = preferred
                    with self.assertRaises(ValidationError):
                        validate_literature_hvs_contributions_document(migrated)

    def test_gold_migration_is_explicit_and_preserves_historical_null(self):
        for version in (1, 2):
            old = fictional_annotation_payload(version=version)
            old["contributions"][0]["quantities"][0]["values"][0]["paper_preferred"] = None
            before = copy.deepcopy(old)
            self.assertIsNone(validate_contribution_gold_annotation(old).contributions[0].quantities[0].values[0].paper_preferred)
            with self.assertRaises(ValueError):
                validate_contribution_gold_annotation(old, require_current=True)
            new = migrate_contribution_annotation_to_v3(old)
            self.assertEqual(old, before)
            self.assertNotIn("paper_preferred", json.dumps(new))
            HvsContributionGoldAnnotationV3.model_validate(new)
            new["contributions"][0]["quantities"][0]["values"][0]["paper_preferred"] = None
            with self.assertRaises(ValidationError):
                validate_contribution_gold_annotation(new)

    def test_migration_refuses_records_that_collapse_after_preference_removal(self):
        old = contributions_document()
        old["schema"]["version"] = 2
        values = old["object_contributions"][0]["quantities"][0]["values"]
        values[1] = copy.deepcopy(values[0])
        values[1]["paper_preferred"] = False
        validate_literature_hvs_contributions_document(old)
        before = copy.deepcopy(old)
        with self.assertRaisesRegex(ValidationError, "duplicate reported value"):
            migrate_contribution_document_to_v3(old)
        self.assertEqual(old, before)
        gold = fictional_annotation_payload(version=2)
        values = gold["contributions"][0]["quantities"][0]["values"]
        values.append(copy.deepcopy(values[0]))
        values[1]["paper_preferred"] = False
        validate_contribution_gold_annotation(gold)
        before = copy.deepcopy(gold)
        with self.assertRaisesRegex(ValidationError, "duplicate reported value"):
            migrate_contribution_annotation_to_v3(gold)
        self.assertEqual(gold, before)

    def test_partial_objects_keep_other_validated_values(self):
        document = ai_document()
        document["extraction"]["status"] = "partial"
        contribution = document["object_contributions"][0]
        contribution["quantity_extraction_status"] = "partial"
        contribution["quantity_conflicts"] = [{
            "quantity": "observed_phase_space.radial_velocity",
            "reason": "Unresolved velocity uncertainty conflict.",
            "evidence": [text_ref(start=10, end=10), text_ref(start=20, end=20)],
        }]
        LiteratureHvsContributionsRecordV3.model_validate(document)
        result = score_contribution_paper(gold_payload(), document)
        self.assertEqual(result["details"]["l2"]["paired"], 2)
        self.assertEqual(result["details"]["l0"]["object_quantity_delivery"]["partial"], 1)
        document["extraction"]["status"] = "complete"
        with self.assertRaisesRegex(ValidationError, "complete paper extraction"):
            validate_literature_hvs_contributions_document(document)

    def test_generated_old_and_new_contracts_remain_distinct(self):
        for name in ("literature_hvs_contributions", "benchmark.hvs_contribution_annotation"):
            for version in (1, 2):
                self.assertIn('"paper_preferred"', json.dumps(build_generated_schema_payload(name, version)))
            self.assertNotIn('"paper_preferred"', json.dumps(build_generated_schema_payload(name, 3)))

    def test_conflict_delivery_is_partial_and_not_a_numeric_value(self):
        document = ai_document()
        contribution = document["object_contributions"][0]
        contribution["quantity_extraction_status"] = "partial"
        contribution["quantities"] = []
        contribution["quantity_conflicts"] = [{
            "quantity": "observed_phase_space.distance",
            "reason": "Text and table disagree for the same result.",
            "evidence": [text_ref(start=10, end=10), text_ref(start=20, end=20)],
        }]
        document["extraction"]["status"] = "partial"
        from stella.web.catalog_site import _timeline_html
        rendered = _timeline_html(contribution)
        self.assertIn("no resolved structured values", rendered)
        self.assertIn("Deferred quantity:", rendered)
        self.assertNotIn("no structured values reported", rendered)
        LiteratureHvsContributionsRecordV3.model_validate(document)
        result = score_contribution_paper(gold_payload(), document)
        self.assertEqual(result["details"]["l0"]["object_quantity_delivery"],
                         {"complete": 0, "partial": 1, "failed": 0})
        self.assertEqual(result["details"]["l1"]["matched"], 1)
        self.assertEqual(result["details"]["l2"]["paired"], 0)
        self.assertEqual(result["details"]["l2"]["gold_only"], 2)
        card = public_scorecard(score_contribution_suite([gold_payload()], {ARXIV: document}))
        self.assertEqual(card["l0"]["object_quantity_delivery"]["complete_rate"], 0)
        self.assertNotIn("paper_preferred", card["diagnostics"])
        for invalid_status in ("complete", "failed"):
            contribution["quantity_extraction_status"] = invalid_status
            with self.assertRaises(ValidationError):
                validate_literature_hvs_contributions_document(document)
        contribution["quantity_extraction_status"] = "partial"
        contribution["quantity_conflicts"] = []
        with self.assertRaises(ValidationError):
            validate_literature_hvs_contributions_document(document)

    def test_deferred_evidence_cannot_reappear_as_a_canonical_value(self):
        document = ai_document()
        document["extraction"]["status"] = "partial"
        contribution = document["object_contributions"][0]
        contribution["quantity_extraction_status"] = "partial"
        contribution["quantity_conflicts"] = [{
            "quantity": "observed_phase_space.distance", "reason": "Same result disagrees.",
            "evidence": [contribution["quantities"][0]["values"][0]["direct_evidence"][0]["source"],
                         text_ref(start=20, end=20)],
        }]
        with self.assertRaisesRegex(ValidationError, "deferred conflict printing"):
            validate_literature_hvs_contributions_document(document)
        gold = fictional_annotation_payload(version=3)
        gold["contributions"][0]["quantity_conflicts"] = [{
            "quantity": "observed_phase_space.distance", "reason": "Same result disagrees.",
            "evidence": [{"location": "Table 2"}, {"location": "Section 3"}],
        }]
        with self.assertRaisesRegex(ValidationError, "deferred conflict printing"):
            validate_contribution_gold_annotation(gold)

    def test_conflicts_require_two_evidence_locators_and_nonblank_reason(self):
        payload = {"quantity": "observed_phase_space.distance", "reason": "Disagreement", "evidence": [text_ref()]}
        with self.assertRaises(ValidationError):
            QuantityConflict.model_validate(payload)
        payload["evidence"].append(text_ref(start=20, end=20))
        payload["reason"] = " "
        with self.assertRaises(ValidationError):
            QuantityConflict.model_validate(payload)

    def test_legacy_preference_cannot_affect_final_pair_ordering(self):
        self.assertEqual(_value_tiebreak_fingerprint({"value": "8.2", "paper_preferred": True}),
                         _value_tiebreak_fingerprint({"value": "8.2", "paper_preferred": False}))
