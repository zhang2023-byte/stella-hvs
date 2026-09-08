"""Fictional V4 uncertainty, identity and pure migration contract checks."""

from __future__ import annotations

import copy
import unittest

from pydantic import ValidationError

from stella.benchmark.hvs_contribution_gold import (
    HvsContributionGoldAnnotationV3,
    HvsContributionGoldAnnotationV4,
    migrate_contribution_annotation_to_v4,
)
from stella.benchmark.hvs_contribution_stage_validation import validate_stage_a_payload
from stella.lit.hvs_contribution_models import (
    LiteratureHvsContributionsRecordV3,
    LiteratureHvsContributionsRecordV4,
    migrate_contribution_document_to_v4,
)
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload
from tests.lit.test_hvs_contribution_models import contributions_document, text_ref


def evidence(side: str, values: dict[str, str], *, start: int = 20) -> dict:
    if side == "gold":
        return {"evidence": [{"location": f"Section {start}"}]}
    return {"direct_evidence": [
        {"part": part, "source": {**text_ref(start=start, end=start), "raw_value": value}}
        for part, value in values.items()
    ]}


def scalar(side: str, **changes) -> dict:
    item = {
        "value": "8.2", "unit": "kpc", "condition": "Printed model A.",
        "source": "this_paper", **evidence(side, {"value": "8.2"}),
    }
    item.update(changes)
    return item


def interval(side: str, **changes) -> dict:
    item = {
        "range_lower": "7", "range_upper": "10", "limit_kind": "range",
        "interval_kind": "credible", "unit": "kpc", "condition": "Printed interval.",
        "source": "this_paper", **evidence(side, {"range_lower": "7", "range_upper": "10"}),
    }
    item.update(changes)
    return item


def probability(side: str, value: str, unit: str = "%") -> dict:
    return {"value": value, "unit": unit, **evidence(side, {"value": value}, start=21)}


def component(side: str, name: str, **numbers: str) -> dict:
    return {"name": name, **numbers, **evidence(side, numbers, start=22)}


def document(side: str, item: dict | None = None, *, version: int = 4) -> dict:
    if side == "gold":
        doc = fictional_annotation_payload(version=3)
        key = "contributions"
    else:
        doc = contributions_document()
        key = "object_contributions"
        for contribution in doc[key]:
            for group in contribution["quantities"]:
                for value in group["values"]:
                    value.pop("paper_preferred", None)
    doc["schema"]["version"] = version
    doc[key] = doc[key][:1]
    doc[key][0]["quantities"] = [{
        "quantity": "observed_phase_space.distance", "values": [item or scalar(side)],
    }]
    return doc


MODELS = {"gold": HvsContributionGoldAnnotationV4, "ai": LiteratureHvsContributionsRecordV4}
OLD_MODELS = {"gold": HvsContributionGoldAnnotationV3, "ai": LiteratureHvsContributionsRecordV3}


class ContributionV4ModelsTest(unittest.TestCase):
    def test_final_v4_rejects_known_reconciliation_placeholders_but_v3_remains_readable(self) -> None:
        for field in ("reconciliation_agent", "reconciliation_model"):
            with self.subTest(field=field):
                old = document("gold", version=3)
                old["annotation_process"][field] = "PENDING_STAGE_B"
                before = copy.deepcopy(old)
                HvsContributionGoldAnnotationV3.model_validate(old)
                current = copy.deepcopy(old)
                current["schema"]["version"] = 4
                with self.assertRaisesRegex(ValidationError, "cannot be PENDING_STAGE_B"):
                    HvsContributionGoldAnnotationV4.model_validate(current)
                self.assertEqual(old, before)

    def test_v4_placeholder_check_does_not_parse_or_rewrite_process_notes(self) -> None:
        doc = document("gold")
        note = "Historical work used PENDING_STAGE_B; reconciliation subsequently completed."
        doc["annotation_process"]["process_note"] = note
        validated = HvsContributionGoldAnnotationV4.model_validate(doc)
        self.assertEqual(validated.annotation_process.process_note, note)

    def test_stage_a_v4_keeps_its_explicit_empty_reconciliation_process(self) -> None:
        doc = document("gold")
        doc["annotation_process"]["reconciliation_agent"] = ""
        doc["annotation_process"]["reconciliation_model"] = ""
        validated = validate_stage_a_payload(doc)
        self.assertEqual(validated.annotation_process.reconciliation_agent, "")
        self.assertEqual(validated.annotation_process.reconciliation_model, "")
        with self.assertRaises(ValidationError):
            HvsContributionGoldAnnotationV4.model_validate(doc)

    def test_raw_alias_variants_survive_with_original_evidence(self) -> None:
        for side, model in MODELS.items():
            with self.subTest(side=side):
                doc = document(side)
                key = "contributions" if side == "gold" else "object_contributions"
                identifiers = doc[key][0]["identifiers"]
                identifiers[0]["value"] = "FIC-1"
                variant = copy.deepcopy(identifiers[0])
                variant["value"] = "fic-1"
                identifiers.append(variant)
                before = copy.deepcopy(doc)
                model.model_validate(doc)
                self.assertEqual(doc, before)
                old = copy.deepcopy(doc)
                old["schema"]["version"] = 3
                with self.assertRaises(ValidationError):
                    OLD_MODELS[side].model_validate(old)
                identifiers.append(copy.deepcopy(variant))
                with self.assertRaisesRegex(ValidationError, "merge their evidence"):
                    model.model_validate(doc)

    def test_normalized_alias_conflicts_remain_cross_object_errors(self) -> None:
        for side, model in MODELS.items():
            doc = document(side)
            key = "contributions" if side == "gold" else "object_contributions"
            doc[key][0]["identifiers"][0]["value"] = "FIC-1"
            duplicate = copy.deepcopy(doc[key][0])
            duplicate["identifiers"][0]["value"] = "fic 1"
            if side == "ai":
                duplicate["record_id"] = "object-2"
            doc[key].append(duplicate)
            with self.subTest(side=side), self.assertRaisesRegex(ValidationError, "multiple objects"):
                model.model_validate(doc)

    def test_all_explicit_interval_kinds_preserve_printed_bounds(self) -> None:
        for side, model in MODELS.items():
            for kind in ("ordinary_range", "prior_support", "confidence", "credible", "statistical_interval"):
                with self.subTest(side=side, kind=kind):
                    doc = document(side, interval(side, interval_kind=kind))
                    before = copy.deepcopy(doc)
                    model.model_validate(doc)
                    self.assertEqual(doc, before)

    def test_quantiles_do_not_synthesize_coverage_or_errors(self) -> None:
        for side, model in MODELS.items():
            doc = document(side, interval(
                side, lower_quantile=probability(side, "16"), upper_quantile=probability(side, "84")
            ))
            validated = model.model_validate(doc)
            records = validated.contributions if side == "gold" else validated.object_contributions
            value = records[0].quantities[0].values[0]
            self.assertIsNone(value.coverage)
            self.assertFalse(value.value)
            self.assertFalse(value.error)
            self.assertFalse(value.lower_error)
            self.assertFalse(value.upper_error)
            self.assertEqual(value.lower_quantile.value, "16")
            self.assertEqual(value.upper_quantile.value, "84")

    def test_neutral_statistical_interval_preserves_quantiles_without_inference(self) -> None:
        for side, model in MODELS.items():
            with self.subTest(side=side):
                doc = document(side, interval(
                    side, interval_kind="statistical_interval",
                    condition="The authors report endpoint quantiles only.",
                    lower_quantile=probability(side, "10"),
                    upper_quantile=probability(side, "90"),
                ))
                before = copy.deepcopy(doc)
                result = model.model_validate(doc)
                records = result.contributions if side == "gold" else result.object_contributions
                value = records[0].quantities[0].values[0]
                self.assertEqual(value.interval_kind, "statistical_interval")
                self.assertIsNone(value.coverage)
                self.assertEqual(value.condition, before[
                    "contributions" if side == "gold" else "object_contributions"
                ][0]["quantities"][0]["values"][0]["condition"])
                self.assertEqual(doc, before)
                historical = copy.deepcopy(doc)
                historical["schema"]["version"] = 3
                with self.assertRaises(ValidationError):
                    OLD_MODELS[side].model_validate(historical)

    def test_reported_coverage_and_quantiles_are_independent(self) -> None:
        for side, model in MODELS.items():
            # Structural validation does not recompute the printed coverage.
            model.model_validate(document(side, interval(
                side, coverage=probability(side, "95"),
                lower_quantile=probability(side, "0.16", "fraction"),
                upper_quantile=probability(side, "84"),
            )))

    def test_intervals_require_type_and_cannot_be_attached_to_central_values(self) -> None:
        for side, model in MODELS.items():
            cases = [
                interval(side, interval_kind=None), interval(side, value="8.2"),
                interval(side, error="0.2"),
                scalar(side, interval_kind="credible"),
                scalar(side, coverage=probability(side, "68")),
                interval(side, lower_quantile=probability(side, "84"), upper_quantile=probability(side, "16")),
            ]
            for index, item in enumerate(cases):
                with self.subTest(side=side, case=index), self.assertRaises(ValidationError):
                    model.model_validate(document(side, item))

    def test_new_numeric_metadata_requires_explicit_units_bounds_and_evidence(self) -> None:
        for side, model in MODELS.items():
            for malformed in ({"value": "68"}, probability(side, "1.2", "fraction"), probability(side, "101"), probability(side, "68", "percent")):
                with self.subTest(side=side, metadata=malformed), self.assertRaises(ValidationError):
                    model.model_validate(document(side, interval(side, coverage=malformed)))
            without_evidence = {"value": "68", "unit": "%"}
            with self.assertRaises(ValidationError):
                model.model_validate(document(side, interval(side, coverage=without_evidence)))

    def test_named_uncertainties_preserve_symmetric_and_asymmetric_components(self) -> None:
        for side, model in MODELS.items():
            item = scalar(side, error_components=[
                component(side, "statistical", lower_error="0.2", upper_error="0.3"),
                component(side, "systematic", error="0.4"),
            ])
            doc = document(side, item)
            before = copy.deepcopy(doc)
            validated = model.model_validate(doc)
            self.assertEqual(doc, before)
            records = validated.contributions if side == "gold" else validated.object_contributions
            value = records[0].quantities[0].values[0]
            self.assertFalse(value.error)
            self.assertEqual(len(value.error_components), 2)

    def test_components_require_unique_names_shapes_and_own_evidence(self) -> None:
        for side, model in MODELS.items():
            invalid = [
                [component(side, "", error="0.2")],
                [component(side, "stat", error="0.2"), component(side, "stat", error="0.3")],
                [component(side, "stat", lower_error="0.2")],
                [component(side, "stat", error="0.1", lower_error="0.2", upper_error="0.3")],
                [{"name": "stat", "error": "0.2"}],
                [component(side, "stat", error="not a number")],
            ]
            for case in invalid:
                with self.subTest(side=side, components=case), self.assertRaises(ValidationError):
                    model.model_validate(document(side, scalar(side, error_components=case)))
            item = scalar(side, error="0.2", error_components=[component(side, "stat", error="0.3")])
            if side == "ai":
                item.update(evidence(side, {"value": "8.2", "error": "0.2"}))
            with self.assertRaisesRegex(ValidationError, "cannot coexist"):
                model.model_validate(document(side, item))

    def test_ai_requires_direct_evidence_for_each_component_number(self) -> None:
        entry = component("ai", "stat", lower_error="0.2", upper_error="0.3")
        entry["direct_evidence"].pop()
        with self.assertRaisesRegex(ValidationError, "exactly its numeric parts"):
            MODELS["ai"].model_validate(document("ai", scalar("ai", error_components=[entry])))

    def test_representation_is_optional_and_distance_modulus_is_distance_only(self) -> None:
        for side, model in MODELS.items():
            for representation in (None, "linear", "log10", "distance_modulus"):
                with self.subTest(side=side, representation=representation):
                    model.model_validate(document(side, scalar(side, representation=representation)))
            doc = document(side, scalar(side, representation="distance_modulus"))
            key = "contributions" if side == "gold" else "object_contributions"
            doc[key][0]["quantities"][0]["quantity"] = "observed_phase_space.parallax"
            with self.assertRaisesRegex(ValidationError, "only valid for distance"):
                model.model_validate(doc)

    def test_nested_metadata_cannot_reuse_deferred_numeric_printing(self) -> None:
        for side, model in MODELS.items():
            item = scalar(side, error_components=[component(side, "stat", error="0.3")])
            doc = document(side, item)
            key = "contributions" if side == "gold" else "object_contributions"
            if side == "gold":
                refs = [{"location": "Section 22"}, {"location": "Section 23"}]
            else:
                refs = [item["error_components"][0]["direct_evidence"][0]["source"], text_ref(start=23, end=23)]
                doc["extraction"]["status"] = "partial"
                doc[key][0]["quantity_extraction_status"] = "partial"
            doc[key][0]["quantity_conflicts"] = [{
                "quantity": "observed_phase_space.distance", "reason": "Competing printings.", "evidence": refs,
            }]
            with self.subTest(side=side), self.assertRaisesRegex(ValidationError, "deferred conflict printing"):
                model.model_validate(doc)


class ContributionV4MigrationTest(unittest.TestCase):
    def test_migration_preserves_prose_and_does_not_default_representation(self) -> None:
        for side, migrate in (("gold", migrate_contribution_annotation_to_v4), ("ai", migrate_contribution_document_to_v4)):
            doc = document(side, scalar(side, condition="log10 distance under model A"), version=3)
            before = copy.deepcopy(doc)
            result = migrate(doc)
            self.assertEqual(doc, before)
            key = "contributions" if side == "gold" else "object_contributions"
            value = result[key][0]["quantities"][0]["values"][0]
            self.assertIsNone(value.get("representation"))
            self.assertEqual(value["condition"], "log10 distance under model A")
            self.assertEqual(value["value"], "8.2")

    def test_historical_ranges_require_explicit_classification_without_inference(self) -> None:
        for side, migrate in (("gold", migrate_contribution_annotation_to_v4), ("ai", migrate_contribution_document_to_v4)):
            item = interval(side)
            item.pop("interval_kind")
            doc = document(side, item, version=3)
            before = copy.deepcopy(doc)
            with self.assertRaisesRegex(ValueError, "explicit interval classification"):
                migrate(doc)
            key = "contributions" if side == "gold" else "object_contributions"
            pointer = f"/{key}/0/quantities/0/values/0"
            result = migrate(doc, range_interval_kinds={pointer: "ordinary_range"})
            self.assertEqual(doc, before)
            value = result[key][0]["quantities"][0]["values"][0]
            self.assertEqual(value["interval_kind"], "ordinary_range")
            self.assertIsNone(value.get("coverage"))
            self.assertFalse(value.get("error"))
            with self.assertRaisesRegex(ValueError, "exactly"):
                migrate(doc, range_interval_kinds={pointer: "ordinary_range", "/extra": "confidence"})

    def test_stage_a_v4_keeps_final_process_incomplete_and_all_scientific_checks(self) -> None:
        doc = document("gold", interval("gold"))
        doc["annotation_process"]["reconciliation_agent"] = ""
        doc["annotation_process"]["reconciliation_model"] = ""
        before = copy.deepcopy(doc)
        validate_stage_a_payload(doc)
        self.assertEqual(doc, before)
        with self.assertRaises(ValidationError):
            HvsContributionGoldAnnotationV4.model_validate(doc)
        doc["contributions"][0]["quantities"][0]["values"][0].pop("interval_kind")
        with self.assertRaisesRegex(ValidationError, "interval_kind"):
            validate_stage_a_payload(doc)


if __name__ == "__main__":
    unittest.main()
