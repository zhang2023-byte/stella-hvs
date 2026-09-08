"""V4 submission-to-canonical checks using only fictional source text/cells."""

from __future__ import annotations

import copy
import unittest

from stella.lit.extraction.core_document import build_contribution_document
from stella.lit.extraction.ecsv import EcsvStructure
from stella.lit.extraction.field_validate import FieldValidationContext
from stella.lit.extraction.quantity_schema import build_quantity_submission_schema
from stella.lit.extraction.quantity_validate import (
    DIRECT_EVIDENCE_COMPONENT_MISMATCH,
    DIRECT_EVIDENCE_OBJECT_UNBOUND,
    DIRECT_EVIDENCE_WRONG_OBJECT,
    REPORTED_VALUE_INVALID,
    hydrate_quantity_submission,
    normalize_quantity_submission,
    validate_quantity_submission,
)
from stella.lit.extraction.roster_stage import finalize_contribution_roster
from stella.lit.extraction.roster_validate import (
    DUPLICATE_IDENTIFIER_ACROSS_CONTRIBUTIONS,
    DUPLICATE_IDENTIFIER_WITHIN_CONTRIBUTION,
    validate_contribution_roster_submission,
)
from stella.lit.extraction.structured_output import (
    StructuredOutputError,
    validate_typed_payload,
)
from stella.lit.hvs_contribution_models import LiteratureHvsContributionsRecordV4, ReportedValueV4


TEX = (
    "FIC-1234 and fic-1234 have a follow-up distance measurement.\n"
    "FIC-1234: d=8.2 with 0.3 statistical and -0.2/+0.4 systematic errors in kpc.\n"
    "FIC-1234: interval [7,10] kpc, coverage 95 percent, quantiles 2.5 and 97.5 percent.\n"
    "FIC-9999: interval [6,12] kpc, coverage 68 percent, error 0.9 kpc.\n"
    "FIC-1234: a conflicting printing gives statistical error 0.6 kpc.\n"
)


def source(line: int, raw: str) -> dict:
    return {"kind": "text", "path": "main.tex", "start_line": line, "end_line": line, "raw_value": raw}


def direct(part: str, raw: str, line: int = 2) -> dict:
    return {"part": part, "source": source(line, raw)}


def level(number: str, line: int = 3) -> dict:
    return {"value": number, "unit": "%", "direct_evidence": [direct("value", number, line)]}


def scalar() -> dict:
    return {
        "value": "8.2", "error": None, "lower_error": None, "upper_error": None,
        "unit": "kpc", "limit_kind": "none", "range_lower": None, "range_upper": None,
        "condition": "Original named uncertainty components.", "source": "this_paper",
        "representation": "linear", "direct_evidence": [direct("value", "8.2")],
        "context_evidence": [],
        "error_components": [
            {"name": "statistical", "error": "0.3", "direct_evidence": [direct("error", "0.3")]},
            {"name": "systematic", "lower_error": "0.2", "upper_error": "0.4",
             "direct_evidence": [direct("lower_error", "0.2"), direct("upper_error", "0.4")]},
        ],
    }


def interval() -> dict:
    return {
        "value": None, "error": None, "lower_error": None, "upper_error": None,
        "unit": "kpc", "limit_kind": "range", "range_lower": "7", "range_upper": "10",
        "interval_kind": "credible", "representation": "linear",
        "condition": "Original printed interval.", "source": "this_paper",
        "direct_evidence": [direct("range_lower", "7", 3), direct("range_upper", "10", 3)],
        "context_evidence": [], "coverage": level("95"),
        "lower_quantile": level("2.5"), "upper_quantile": level("97.5"),
    }


def payload(*values: dict, quantity: str = "observed_phase_space.distance") -> dict:
    return {"quantities": [{"quantity": quantity, "values": list(values)}]}


def context() -> FieldValidationContext:
    return FieldValidationContext(
        tex_line_counts={"main.tex": 5}, tex_texts={"main.tex": TEX},
        ecsv_structures={}, ecsv_texts={},
    )


def roster() -> dict:
    ref = {"path": "main.tex", "start_line": 1, "end_line": 1}
    return {"object_contributions": [{
        "identifiers": [{"value": name, "source_refs": [copy.deepcopy(ref)]} for name in ("FIC-1234", "fic-1234")],
        "contribution_type": "follow_up", "contribution_summary": "No new boundness conclusion.",
        "contribution_evidence": [ref], "paper_boundness": {"status": "not_assessed", "evidence": []},
    }], "reviewed_exclusions": []}


class V4QuantityRuntimeTest(unittest.TestCase):
    def validate(self, document: dict, ctx: FieldValidationContext | None = None):
        return validate_quantity_submission(
            document, ctx or context(), assigned_identifiers=("FIC-1234",), other_identifiers=("FIC-9999",),
        )

    def test_neutral_interval_survives_forced_schema_validation_and_hydration(self) -> None:
        value = interval()
        value["interval_kind"] = "statistical_interval"
        value.pop("coverage")
        value["condition"] = "Authors give quantile endpoints without a named interval method."
        submitted = payload(value)
        validate_typed_payload(submitted, build_quantity_submission_schema(["main.tex"], []))
        self.assertEqual(self.validate(submitted), [])
        normalized, _summary = normalize_quantity_submission(submitted)
        hydrated = hydrate_quantity_submission(normalized, context(), tex_sha256={"main.tex": "a" * 64})
        # Hydration adds source-resolution audit fields; the core builder later
        # strips those before model validation. Check the model at its input layer.
        result = ReportedValueV4.model_validate(normalized["quantities"][0]["values"][0])
        self.assertEqual(hydrated["quantities"][0]["values"][0]["interval_kind"], result.interval_kind)
        self.assertEqual(result.interval_kind, "statistical_interval")
        self.assertIsNone(result.coverage)
        self.assertEqual(result.lower_quantile.value, "2.5")
        self.assertEqual(result.upper_quantile.value, "97.5")
        self.assertEqual(result.condition, value["condition"])

    def test_schema_model_hydration_and_canonical_roundtrip_preserve_every_numeric_node(self) -> None:
        submitted = payload(scalar(), interval())
        before = copy.deepcopy(submitted)
        schema = build_quantity_submission_schema(["main.tex"], [])
        validate_typed_payload(submitted, schema)
        self.assertEqual(self.validate(submitted), [])
        normalized, summary = normalize_quantity_submission(submitted)
        self.assertEqual(summary["deduplicated_values"], 0)
        hydrated = hydrate_quantity_submission(normalized, context(), tex_sha256={"main.tex": "a" * 64})
        values = hydrated["quantities"][0]["values"]
        for node in [values[0], *values[0]["error_components"], values[1], values[1]["coverage"], values[1]["lower_quantile"], values[1]["upper_quantile"]]:
            for item in node["direct_evidence"]:
                self.assertIn("resolved_text", item["source"])
                self.assertEqual(item["source"]["source_sha256"], "a" * 64)
                self.assertEqual(item["source"]["quantity_raw_value"], item["source"]["raw_value"])
        contributions, exclusions, status = finalize_contribution_roster(
            roster(), original_texts={"main.tex": TEX}, file_sha256={"main.tex": "a" * 64},
        )
        paper_result = {
            "paper": {"arxiv_id": "2601.00001"}, "generated_at": "2026-09-08T00:00:00Z", "run_id": "fictional",
            "status": "complete", "roster_status": status,
            "roster": {"object_contributions": contributions, "reviewed_exclusions": exclusions},
            "object_quantities": [{"record_id": contributions[0]["record_id"], "status": "complete", **hydrated}],
        }
        canonical = build_contribution_document(paper_result)
        LiteratureHvsContributionsRecordV4.model_validate(canonical)
        self.assertEqual(canonical["object_contributions"][0]["quantities"], submitted["quantities"])
        self.assertEqual(submitted, before)

    def test_nullable_interval_metadata_agrees_with_model(self) -> None:
        value = scalar()
        value.update(coverage=None, lower_quantile=None, upper_quantile=None)
        validate_typed_payload(payload(value), build_quantity_submission_schema(["main.tex"], []))
        ReportedValueV4.model_validate(value)
        self.assertEqual(self.validate(payload(value)), [])

    def test_each_nested_numeric_locator_checks_its_own_submitted_value(self) -> None:
        for key in ("coverage", "lower_quantile", "upper_quantile", "component_error", "component_lower", "component_upper"):
            item = scalar() if key.startswith("component") else interval()
            if key.startswith("component"):
                component_index, part = {
                    "component_error": (0, "error"), "component_lower": (1, "lower_error"), "component_upper": (1, "upper_error"),
                }[key]
                item["error_components"][component_index][part] = "0.8"
            else:
                item[key]["value"] = {"coverage": "68", "lower_quantile": "3", "upper_quantile": "96"}[key]
            with self.subTest(key=key):
                issues = self.validate(payload(item))
                self.assertIn(DIRECT_EVIDENCE_COMPONENT_MISMATCH, {issue.code for issue in issues})

    def test_nested_locators_check_the_real_source_not_only_matching_raw_text(self) -> None:
        value = interval()
        value["coverage"] = level("68", line=3)
        issues = self.validate(payload(value))
        self.assertTrue(any("coverage.direct_evidence" in issue.path for issue in issues))

    def test_wrong_object_nested_text_evidence_is_rejected(self) -> None:
        for nested in ("coverage", "error_components"):
            value = interval() if nested == "coverage" else scalar()
            if nested == "coverage":
                value[nested] = level("68", line=4)
            else:
                value[nested][0] = {"name": "statistical", "error": "0.9", "direct_evidence": [direct("error", "0.9", 4)]}
            with self.subTest(nested=nested):
                self.assertIn(DIRECT_EVIDENCE_WRONG_OBJECT, {issue.code for issue in self.validate(payload(value))})

    def test_nested_ecsv_numbers_require_assigned_identity_and_preserve_hydration(self) -> None:
        for identity, should_pass in (("FIC-1234", True), ("FIC-9999", False)):
            ctx = context()
            ctx.ecsv_texts["table.ecsv"] = f"source_id level\n{identity} 95\n"
            ctx.ecsv_structures["table.ecsv"] = EcsvStructure(
                columns=("source_id", "level"), column_row_line=1, data_row_lines=(2,), line_count=2, sha256="b" * 64,
            )
            value = interval()
            value["coverage"]["direct_evidence"] = [{"part": "value", "source": {
                "kind": "ecsv_cell", "path": "table.ecsv", "line": 2, "column": "level", "component_raw_value": "95",
            }}]
            submitted = payload(value)
            validate_typed_payload(submitted, build_quantity_submission_schema(["main.tex"], ["table.ecsv"]))
            issues = self.validate(submitted, ctx)
            if should_pass:
                self.assertEqual(issues, [])
                hydrated = hydrate_quantity_submission(submitted, ctx, tex_sha256={"main.tex": "a" * 64})
                cell = hydrated["quantities"][0]["values"][0]["coverage"]["direct_evidence"][0]["source"]
                self.assertEqual(cell["cell_raw_value"], "95")
                self.assertEqual(cell["source_sha256"], "b" * 64)
            else:
                self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND, {issue.code for issue in issues})

    def test_deferred_conflicts_cannot_reappear_in_nested_numeric_nodes(self) -> None:
        for key in ("coverage", "lower_quantile", "upper_quantile", "error_components"):
            value = scalar() if key == "error_components" else interval()
            ref = (value[key][0] if key == "error_components" else value[key])["direct_evidence"][0]["source"]
            submitted = payload(value)
            submitted["quantity_conflicts"] = [{
                "quantity": "observed_phase_space.distance", "reason": "Competing printed results.",
                "evidence": [ref, source(5, "0.6")],
            }]
            with self.subTest(key=key):
                self.assertIn("quantity_conflict_value_included", {issue.code for issue in self.validate(submitted)})

    def test_normalization_preserves_interval_semantics_and_representation(self) -> None:
        values = []
        for kind in ("ordinary_range", "prior_support", "confidence", "credible", "statistical_interval"):
            value = interval()
            value["interval_kind"] = kind
            values.append(value)
        logged = copy.deepcopy(values[-1])
        logged["representation"] = "log10"
        values.append(logged)
        normalized, summary = normalize_quantity_submission(payload(*values))
        self.assertEqual(summary["deduplicated_values"], 0)
        self.assertEqual(normalized["quantities"][0]["values"], values)

    def test_semantic_guard_rejects_interval_errors_missing_evidence_and_wrong_representation(self) -> None:
        cases = []
        value = interval()
        value["error_components"] = scalar()["error_components"]
        cases.append(payload(value))
        value = interval()
        value["coverage"]["direct_evidence"] = []
        cases.append(payload(value))
        value = scalar()
        value["error_components"][0]["error"] = "not formally quantified"
        cases.append(payload(value))
        value = scalar()
        value["representation"] = "distance_modulus"
        cases.append(payload(value, quantity="observed_phase_space.parallax"))
        value = interval()
        value["interval_kind"] = None
        cases.append(payload(value))
        for index, submitted in enumerate(cases):
            with self.subTest(case=index):
                self.assertIn(REPORTED_VALUE_INVALID, {issue.code for issue in self.validate(submitted)})

    def test_nested_schema_parts_match_model_roles(self) -> None:
        for key in ("coverage", "error_components"):
            value = interval() if key == "coverage" else scalar()
            node = value[key][0] if key == "error_components" else value[key]
            node["direct_evidence"][0]["part"] = "range_lower"
            with self.subTest(key=key), self.assertRaises(StructuredOutputError):
                validate_typed_payload(payload(value), build_quantity_submission_schema(["main.tex"], []))


class V4RosterRuntimeTest(unittest.TestCase):
    def check(self, submitted: dict):
        return validate_contribution_roster_submission(
            submitted, file_line_counts={"main.tex": 5}, original_texts={"main.tex": TEX}, cleaned_texts={"main.tex": TEX},
        )

    def test_same_object_raw_spellings_survive_and_exact_duplicates_are_rejected(self) -> None:
        submitted = roster()
        self.assertEqual(self.check(submitted), [])
        contributions, _, _ = finalize_contribution_roster(
            submitted, original_texts={"main.tex": TEX}, file_sha256={"main.tex": "a" * 64},
        )
        self.assertEqual([item["value"] for item in contributions[0]["identifiers"]], ["FIC-1234", "fic-1234"])
        submitted["object_contributions"][0]["identifiers"].append(copy.deepcopy(submitted["object_contributions"][0]["identifiers"][0]))
        self.assertIn(DUPLICATE_IDENTIFIER_WITHIN_CONTRIBUTION, {issue.code for issue in self.check(submitted)})

    def test_normalized_spellings_cannot_identify_two_roster_objects(self) -> None:
        submitted = roster()
        other = copy.deepcopy(submitted["object_contributions"][0])
        other["identifiers"] = [other["identifiers"][1]]
        submitted["object_contributions"].append(other)
        self.assertIn(DUPLICATE_IDENTIFIER_ACROSS_CONTRIBUTIONS, {issue.code for issue in self.check(submitted)})


if __name__ == "__main__":
    unittest.main()
