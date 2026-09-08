"""Synthetic v4 quantity-structure scoring and historical compatibility."""

from __future__ import annotations

import copy
import unittest

from pydantic import ValidationError

from stella.benchmark.hvs_contribution_scoring import (
    build_private_details, build_public_scorecard, match_value_multisets,
    score_contribution_paper, score_contribution_suite,
)
from tests.benchmark.test_hvs_contribution_scoring import (
    ARXIV, ai_document, ai_identifier, ai_value, gold_identifier, gold_payload,
    gold_value, input_hashes, scoring_contract,
)


QUANTITY = "observed_phase_space.distance"


def match(gold: dict, ai: dict, *, version: int = 4) -> dict:
    return match_value_multisets(QUANTITY, [gold], [ai], schema_version=version)


def interval(kind: str = "credible") -> tuple[dict, dict]:
    gold, ai = gold_value(""), ai_value("")
    for value in (gold, ai):
        value.update(
            limit_kind="range", range_lower="7", range_upper="9",
            interval_kind=kind,
        )
    return gold, ai


def component(name: str, **numbers: str) -> dict:
    return {"name": name, **numbers}


class V4QuantityStructureTest(unittest.TestCase):
    def assert_status(self, gold: dict, ai: dict, status: str) -> None:
        result = match(gold, ai)
        self.assertEqual(len(result["pairs"]), 1, result)
        self.assertEqual(result["pairs"][0]["status"], status, result)

    def test_equal_endpoints_with_distinct_interval_kinds_do_not_pair(self) -> None:
        kinds = ("ordinary_range", "prior_support", "confidence", "credible", "statistical_interval")
        for gold_kind in kinds:
            for ai_kind in kinds:
                with self.subTest(gold=gold_kind, ai=ai_kind):
                    gold, ai = interval(gold_kind)
                    ai["interval_kind"] = ai_kind
                    result = match(gold, ai)
                    if gold_kind == ai_kind:
                        self.assertEqual(result["pairs"][0]["status"], "value_match")
                    else:
                        self.assertEqual(result["pairs"], [])
                        self.assertEqual(result["gold_only"], [0])
                        self.assertEqual(result["ai_only"], [0])

    def test_v4_range_without_interval_kind_does_not_pair(self) -> None:
        gold, ai = interval()
        del gold["interval_kind"]
        del ai["interval_kind"]
        self.assertEqual(match(gold, ai)["pairs"], [])

    def test_coverage_and_quantiles_compare_printed_numbers_and_units(self) -> None:
        for field in ("coverage", "lower_quantile", "upper_quantile"):
            for changed in (None, {"value": "90", "unit": "%"},
                            {"value": "0.95", "unit": "fraction"}):
                with self.subTest(field=field, changed=changed):
                    gold, ai = interval()
                    gold[field] = {"value": "95", "unit": "%"}
                    ai[field] = changed
                    self.assert_status(gold, ai, "interval_metadata_mismatch")
            gold, ai = interval()
            gold[field] = {"value": "95", "unit": "%", "evidence": ["gold"]}
            ai[field] = {"value": "95.0", "unit": "%", "direct_evidence": ["ai"]}
            self.assert_status(gold, ai, "value_match")

    def test_coverage_is_never_derived_from_quantile_endpoints(self) -> None:
        gold, ai = interval()
        gold["coverage"] = {"value": "0.9", "unit": "fraction"}
        ai["lower_quantile"] = {"value": "0.05", "unit": "fraction"}
        ai["upper_quantile"] = {"value": "0.95", "unit": "fraction"}
        self.assert_status(gold, ai, "interval_metadata_mismatch")

    def test_named_components_match_without_scoring_order_or_evidence_text(self) -> None:
        gold, ai = gold_value("8.2"), ai_value("8.2")
        gold["error_components"] = [
            component("statistical", error="0.2", evidence="PDF table"),
            component("systematic", lower_error="0.3", upper_error="0.4"),
        ]
        ai["error_components"] = [
            component("systematic", lower_error="0.30", upper_error="0.4"),
            component("statistical", error="0.20", direct_evidence="different locator"),
        ]
        self.assert_status(gold, ai, "value_match")

    def test_missing_extra_renamed_or_changed_component_never_hits_strict(self) -> None:
        gold, ai = gold_value("8.2"), ai_value("8.2")
        gold["error_components"] = [
            component("statistical", error="0.2"),
            component("systematic", error="0.3"),
        ]
        variants = [
            [], [component("statistical", error="0.2")],
            [component("statistical", error="0.2"), component("systematic", error="0.4")],
            [component("stat", error="0.2"), component("systematic", error="0.3")],
            gold["error_components"] + [component("other", error="0.1")],
        ]
        for components in variants:
            with self.subTest(components=components):
                ai["error_components"] = components
                self.assert_status(gold, ai, "uncertainty_components_mismatch")

    def test_component_shape_is_not_collapsed_or_combined(self) -> None:
        gold, ai = gold_value("8.2"), ai_value("8.2", error="0.5")
        gold["error_components"] = [
            component("statistical", error="0.3"),
            component("systematic", error="0.4"),
        ]
        self.assert_status(gold, ai, "uncertainty_components_mismatch")
        ai["error"] = None
        ai["error_components"] = [
            component("statistical", lower_error="0.3", upper_error="0.3"),
            component("systematic", error="0.4"),
        ]
        self.assert_status(gold, ai, "uncertainty_components_mismatch")

    def test_components_are_not_combined_to_create_a_lenient_numeric_match(self) -> None:
        gold, ai = gold_value("8.2"), ai_value("8.3")
        gold["error_components"] = [component("statistical", error="0.5")]
        ai["error_components"] = copy.deepcopy(gold["error_components"])
        self.assert_status(gold, ai, "value_mismatch")

    def test_explicit_representation_takes_precedence_over_prose(self) -> None:
        gold, ai = gold_value("8.2"), ai_value("8.2")
        gold.update(representation="linear", condition="not logarithmic")
        ai.update(representation="linear", condition="different explanation")
        self.assert_status(gold, ai, "value_match")
        ai["representation"] = "log10"
        self.assertEqual(match(gold, ai)["pairs"], [])
        ai["representation"] = "distance_modulus"
        self.assertEqual(match(gold, ai)["pairs"], [])

    def test_explicit_log10_matches_legacy_inference_when_unspecified(self) -> None:
        gold, ai = gold_value("8.2"), ai_value("8.2")
        gold["representation"] = "log10"
        ai["condition"] = "log10 distance"
        self.assert_status(gold, ai, "value_match")

    def test_condition_wording_is_not_a_hard_match_requirement(self) -> None:
        gold, ai = interval()
        gold["condition"] = "model A fit"
        ai["condition"] = "entirely different prose"
        self.assert_status(gold, ai, "value_match")

    def test_historical_versions_keep_pre_v4_structure_behavior(self) -> None:
        gold, ai = interval("confidence")
        gold["coverage"] = {"value": "95", "unit": "%"}
        gold["error_components"] = [component("statistical", error="0.2")]
        ai["interval_kind"] = "prior_support"
        for version in (1, 2, 3):
            with self.subTest(version=version):
                self.assertEqual(match(gold, ai, version=version)["pairs"][0]["status"],
                                 "value_match")

    def test_multiset_pairing_prefers_equal_named_component_sets(self) -> None:
        gold = [gold_value("8.2"), gold_value("8.2")]
        ai = [ai_value("8.2"), ai_value("8.2")]
        for index, name in enumerate(("statistical", "systematic")):
            gold[index]["error_components"] = [component(name, error="0.2")]
            ai[1 - index]["error_components"] = [component(name, error="0.2")]
        result = match_value_multisets(QUANTITY, gold, ai, schema_version=4)
        self.assertEqual([pair["status"] for pair in result["pairs"]], ["value_match"] * 2)
        self.assertEqual({(pair["gold_index"], pair["ai_index"]) for pair in result["pairs"]},
                         {(0, 1), (1, 0)})


class V4ScoringContractTest(unittest.TestCase):
    def documents(self) -> tuple[dict, dict]:
        gold, ai = gold_payload(), ai_document()
        gold["schema"]["version"] = ai["schema"]["version"] = 4
        return gold, ai

    def contract(self, version: int = 4) -> dict:
        contract = scoring_contract()
        for target in contract["target"].values():
            target["version"] = version
        contract["score_spec"]["version"] = "4.0.0" if version == 4 else "3.2.0"
        return contract

    def test_v4_document_routes_extended_components_into_scoring(self) -> None:
        gold, ai = self.documents()
        gold["contributions"][0]["quantities"][0]["values"][0]["error_components"] = [
            {"name": "statistical", "error": "0.2", "evidence": [{"location": "Table 2"}]}
        ]
        from stella.benchmark.hvs_contribution_gold import validate_contribution_gold_annotation
        from stella.lit.hvs_contribution_models import validate_literature_hvs_contributions_document

        validate_contribution_gold_annotation(gold)
        validate_literature_hvs_contributions_document(ai)
        result = score_contribution_paper(gold, ai)
        self.assertTrue(result["details"]["l0"]["ai_schema_valid"])
        self.assertEqual(result["details"]["l2"]["strict_agreement"], 1)
        self.assertEqual(result["details"]["l2"]["mismatch"], 1)

    def test_v4_raw_identifier_variants_share_normalized_object_identity(self) -> None:
        gold, ai = self.documents()
        gold["contributions"][0]["identifiers"] = [
            gold_identifier("FIC-1"), gold_identifier("FIC–1"),
        ]
        ai["object_contributions"][0]["identifiers"] = [ai_identifier("FIC−1")]
        from stella.benchmark.hvs_contribution_gold import validate_contribution_gold_annotation
        from stella.lit.hvs_contribution_models import validate_literature_hvs_contributions_document

        validate_contribution_gold_annotation(gold)
        validate_literature_hvs_contributions_document(ai)
        self.assertEqual(score_contribution_paper(gold, ai)["details"]["l1"]["matched"], 1)

    def test_v4_rejects_different_missing_or_unknown_ai_target_versions(self) -> None:
        gold, ai = self.documents()
        for version in (1, 2, 3, 99, None):
            with self.subTest(version=version):
                ai["schema"]["version"] = version
                with self.assertRaisesRegex(ValueError, "matching v4"):
                    score_contribution_paper(gold, ai)

    def test_v4_suite_cannot_mix_legacy_targets(self) -> None:
        gold, _ai = self.documents()
        with self.assertRaisesRegex(ValueError, "cannot mix"):
            score_contribution_suite([gold, gold_payload()], {})

    def test_output_builders_bind_exact_v4_targets_and_schema(self) -> None:
        gold, ai = self.documents()
        suite = score_contribution_suite([gold], {ARXIV: ai})
        kwargs = {"input_hashes": input_hashes(), "scoring_contract": self.contract()}
        details = build_private_details(suite, **kwargs)
        public = build_public_scorecard(
            suite, run_id="synthetic-v4",
            paper_delivery={key: int(key == "complete") for key in (
                "complete", "partial", "failed", "network_failed", "interrupted",
                "pending", "running", "skipped",
            )}, **kwargs,
        )
        self.assertEqual(details["schema"]["version"], 4)
        self.assertEqual(public["schema"]["version"], 4)
        self.assertEqual(details["scoring_contract"]["target"]["gold_schema"]["version"], 4)
        self.assertEqual(public["scoring_contract"]["score_spec"]["version"], "4.0.0")
        for version in (3,):
            with self.assertRaisesRegex(ValueError, "does not match"):
                build_private_details(suite, input_hashes=input_hashes(),
                                      scoring_contract=self.contract(version))

    def test_historical_v3_builders_keep_v3_when_registry_current_is_v4(self) -> None:
        suite = score_contribution_suite([gold_payload()], {ARXIV: ai_document()})
        details = build_private_details(
            suite, input_hashes=input_hashes(), scoring_contract=self.contract(3),
        )
        self.assertEqual(details["schema"]["version"], 3)
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_private_details(
                suite, input_hashes=input_hashes(), scoring_contract=self.contract(4),
            )

    def test_v4_details_reject_v3_spec_and_v3_validator_rejects_v4(self) -> None:
        gold, ai = self.documents()
        suite = score_contribution_suite([gold], {ARXIV: ai})
        wrong = self.contract()
        wrong["score_spec"]["version"] = "3.2.0"
        with self.assertRaises(ValidationError):
            build_private_details(suite, input_hashes=input_hashes(), scoring_contract=wrong)
        details = build_private_details(
            suite, input_hashes=input_hashes(), scoring_contract=self.contract(),
        )
        from stella.benchmark.hvs_contribution_scorecard import HvsContributionScoringDetailsV3

        with self.assertRaises(ValidationError):
            HvsContributionScoringDetailsV3.model_validate(details)


if __name__ == "__main__":
    unittest.main()
