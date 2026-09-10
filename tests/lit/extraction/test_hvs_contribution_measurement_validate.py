"""Deterministic grouped-measurement validation tests."""

from __future__ import annotations

import unittest
import copy
import tempfile
from pathlib import Path

from tests.hvs_contribution_fixtures import (
    MEASUREMENT_SUBMISSION,
    alternative_value,
    coordinate_value,
    measurement_manuscript_text,
    measurement_value,
    prior_adopted_value,
    probability_value,
    superseded_value,
)
from stella.lit.extraction.ecsv import EcsvStructure, parse_ecsv_structure
from stella.lit.extraction.field_validate import (
    COORDINATE_FORMAT_INCONSISTENT,
    ECSV_COMPONENT_NOT_FOUND,
    ECSV_COMPONENT_REQUIRED,
    FieldValidationContext,
)
from stella.lit.extraction.quantity_validate import (
    CONDITION_REQUIRED,
    COORDINATE_FORMAT_FORBIDDEN,
    DIRECT_EVIDENCE_MISSING,
    DIRECT_EVIDENCE_COMPONENT_MISMATCH,
    DIRECT_EVIDENCE_WRONG_OBJECT,
    DIRECT_EVIDENCE_OBJECT_UNBOUND,
    QUANTITY_DUPLICATE_GROUP,
    QUANTITY_NOT_IN_VOCABULARY,
    PROBABILITY_REPRESENTATION_INVALID,
    QUANTITY_UNIT_INCOMPATIBLE,
    REPORTED_VALUE_INVALID,
    SOURCE_KIND_INVALID,
    SOURCE_REQUIRED,
    VALUE_DUPLICATE,
    VALUES_EMPTY,
    hydrate_quantity_submission,
    normalize_quantity_submission,
    quantity_allowed_roots,
    validate_quantity_submission,
)


def context(tex: str | None = None) -> FieldValidationContext:
    text = tex if tex is not None else measurement_manuscript_text()
    return FieldValidationContext(
        tex_line_counts={"main.tex": text.count("\n")},
        tex_texts={"main.tex": text},
        ecsv_structures={},
        ecsv_texts={},
    )


def codes(issues) -> set[str]:
    return {issue.code for issue in issues}


class MeasurementValidateTest(unittest.TestCase):
    def test_nullable_format_preserves_the_locator_only_context_contract(self):
        from stella.lit.extraction.quantity_schema import build_quantity_submission_schema
        from stella.lit.extraction.schema_check import collect_schema_errors
        value = measurement_value(coordinate_format=None)
        payload = {'quantities': [{'quantity': 'observed_phase_space.distance', 'values': [value]}]}
        self.assertFalse(collect_schema_errors(payload, build_quantity_submission_schema(['main.tex'], [])))
        self.assertFalse(validate_quantity_submission(payload, context()))
        value['context_evidence'][0]['raw_value'] = 'redundant contextual quote'
        self.assertTrue(collect_schema_errors(payload, build_quantity_submission_schema(['main.tex'], [])))
        del value['context_evidence'][0]['raw_value']
        value['direct_evidence'][0]['source']['raw_value'] = 'not printed in this manuscript'
        self.assertIn('text_raw_value_not_found', codes(validate_quantity_submission(payload, context())))

    def test_converted_identity_column_requires_exact_identity_in_the_same_row(self):
        def check(identity_header, row, assigned='HVS24'):
            text = (
                '# %ECSV 1.0\n# ---\n# datatype:\n'
                f'# - {{name: col_001, datatype: string, description: {identity_header}}}\n'
                '# - name: col_002\n#   datatype: string\n#   description: distance\n'
                '# - {name: col_003, datatype: string, description: note}\n'
                f'col_001 col_002 col_003\n{row}\n'
            )
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'table.ecsv'
                path.write_text(text)
                structure = parse_ecsv_structure(path)
            ctx = context()
            ctx.ecsv_texts['table.ecsv'] = text
            ctx.ecsv_structures['table.ecsv'] = structure
            value = measurement_value(error=None, direct_evidence=[{
                'part': 'value', 'source': {'kind': 'ecsv_cell', 'path': 'table.ecsv',
                'line': structure.data_row_lines[0], 'column': 'col_002', 'component_raw_value': '8.2'},
            }])
            return codes(validate_quantity_submission(
                {'quantities': [{'quantity': 'observed_phase_space.distance', 'values': [value]}]},
                ctx, assigned_identifiers=(assigned,),
            ))
        for header in ['ID', 'Name', 'Notation', 'Gaia DR3 source_id', 'Gaia ID', 'APOGEE ID', 'no.']:
            with self.subTest(header=header):
                self.assertEqual(check(header, 'HVS24 8.2 none'), set())
        self.assertEqual(check('Notation', '"\\\\multirow1* HVS24" 8.2 none'), set())
        self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND,
                      check('Notation', '"\\\\multirow1* HVS240" 8.2 none'))
        self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND,
                      check('ID', '2M15180013-0209292 8.2 none', assigned='2M15180013+0209292'))
        for header, row in [('ID', 'HVS240 8.2 none'), ('ID', 'HVS25 8.2 HVS24'),
                            ('note', 'HVS24 8.2 none'), ('distance', 'HVS24 8.2 none'),
                            ('ID', '-- 8.2 HVS24'), ('col_001', 'HVS24 8.2 none')]:
            with self.subTest(header=header, row=row):
                self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND, check(header, row))

    def test_conflict_requires_two_real_printings_and_withholds_the_numeric_item(self) -> None:
        ctx = context("J1234 has distance 8.2 +/- 0.3 kpc.\nTable 2 repeats this measurement as 8.2 +/- 0.4 kpc.\n")
        refs = [{"kind": "text", "path": "main.tex", "start_line": i,
                 "end_line": i, "raw_value": raw}
                for i, raw in ((1, "0.3"), (2, "0.4"))]
        payload = {"quantities": [], "quantity_conflicts": [{
            "quantity": "observed_phase_space.distance",
            "reason": "The same measurement has conflicting uncertainties with no correction.",
            "evidence": refs,
        }]}
        self.assertEqual(validate_quantity_submission(payload, ctx), [])
        normalized, _ = normalize_quantity_submission(payload)
        hydrated = hydrate_quantity_submission(normalized, ctx, tex_sha256={"main.tex": "a" * 64})
        self.assertEqual(hydrated["quantities"], [])
        self.assertEqual(len(hydrated["quantity_conflicts"][0]["evidence"]), 2)
        self.assertIn("resolved_text", hydrated["quantity_conflicts"][0]["evidence"][0])
        for mutate in ("duplicate", "missing", "invented", "double_count"):
            broken = copy.deepcopy(payload)
            if mutate == "duplicate":
                broken["quantity_conflicts"][0]["evidence"] = [refs[0], refs[0]]
            elif mutate == "missing":
                broken["quantity_conflicts"][0]["evidence"] = [refs[0]]
            elif mutate == "invented":
                broken["quantity_conflicts"][0]["evidence"][1]["raw_value"] = "0.9"
            else:
                value = measurement_value(direct_evidence=[
                    {"part": "value", "source": {**refs[0], "raw_value": "8.2"}},
                    {"part": "error", "source": refs[0]},
                ], context_evidence=[])
                broken["quantities"] = [{"quantity": "observed_phase_space.distance", "values": [value]}]
            with self.subTest(case=mutate):
                self.assertTrue(validate_quantity_submission(broken, ctx))

    def test_full_submission_passes(self) -> None:
        issues = validate_quantity_submission(MEASUREMENT_SUBMISSION, context())
        self.assertEqual(issues, [])

    def test_field_vocabulary_and_duplicate_groups(self) -> None:
        payload = {
            "quantities": [
                {"quantity": "spectroscopy.teff", "values": [measurement_value()]},
            ]
        }
        issues = validate_quantity_submission(payload, context())
        self.assertIn(QUANTITY_NOT_IN_VOCABULARY, codes(issues))

        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.distance", "values": [measurement_value()]},
                {"quantity": "observed_phase_space.distance", "values": [alternative_value()]},
            ]
        }
        issues = validate_quantity_submission(payload, context())
        self.assertIn(QUANTITY_DUPLICATE_GROUP, codes(issues))

        payload = {"quantities": [{"quantity": "observed_phase_space.distance", "values": []}]}
        issues = validate_quantity_submission(payload, context())
        self.assertIn(VALUES_EMPTY, codes(issues))

    def test_exact_duplicate_values_rejected_distinct_retained(self) -> None:
        payload = {
            "quantities": [
                {
                    "quantity": "observed_phase_space.distance",
                    "values": [measurement_value(), measurement_value()],
                }
            ]
        }
        issues = validate_quantity_submission(payload, context())
        self.assertIn(VALUE_DUPLICATE, codes(issues))

        payload = {
            "quantities": [
                {
                    "quantity": "observed_phase_space.distance",
                    "values": [
                        measurement_value(),
                        alternative_value(),
                        prior_adopted_value(),
                        superseded_value(),
                    ],
                }
            ]
        }
        issues = validate_quantity_submission(payload, context())
        self.assertEqual(issues, [])

    def test_duplicate_groups_are_deterministically_merged_and_deduplicated(self) -> None:
        duplicate_with_another_locator = measurement_value()
        duplicate_with_another_locator["context_evidence"] = [
            {"kind": "text", "path": "main.tex", "start_line": 2, "end_line": 3}
        ]
        payload = {
            "quantities": [
                {
                    "quantity": "observed_phase_space.distance",
                    "values": [measurement_value()],
                },
                {
                    "quantity": "observed_phase_space.distance",
                    "values": [duplicate_with_another_locator, alternative_value()],
                },
            ]
        }

        normalized, stats = normalize_quantity_submission(payload)

        self.assertEqual(len(payload["quantities"]), 2, "input must remain immutable")
        self.assertEqual(stats["merged_duplicate_groups"], 1)
        self.assertEqual(stats["deduplicated_values"], 1)
        self.assertEqual(len(normalized["quantities"]), 1)
        self.assertEqual(len(normalized["quantities"][0]["values"]), 2)
        self.assertEqual(validate_quantity_submission(normalized, context()), [])

    def test_colon_coordinates_are_deterministically_normalized_without_value_drift(self) -> None:
        ra_printed = "09:05:35.55"
        dec_printed = "+10:20:30"
        tex = measurement_manuscript_text().replace(
            "09h05m35.55s, Dec +10d20m30s",
            f"{ra_printed}, Dec {dec_printed}",
        )
        ra = coordinate_value(
            value=ra_printed,
            unit="deg",
            coordinate_format="sexagesimal_hms",
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 8,
                        "end_line": 8,
                        "raw_value": ra_printed,
                    },
                }
            ],
        )
        dec = coordinate_value(
            value=dec_printed,
            unit="hourangle",
            coordinate_format="sexagesimal_dms",
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 8,
                        "end_line": 8,
                        "raw_value": dec_printed,
                    },
                }
            ],
        )
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.ra", "values": [ra]},
                {"quantity": "observed_phase_space.dec", "values": [dec]},
            ]
        }

        normalized, stats = normalize_quantity_submission(payload)

        ra_normalized = normalized["quantities"][0]["values"][0]
        dec_normalized = normalized["quantities"][1]["values"][0]
        self.assertEqual(ra_normalized["value"], ra_printed)
        self.assertEqual(dec_normalized["value"], dec_printed)
        self.assertEqual(ra_normalized["direct_evidence"], ra["direct_evidence"])
        self.assertEqual(dec_normalized["direct_evidence"], dec["direct_evidence"])
        self.assertEqual(ra_normalized["coordinate_format"], "sexagesimal_colon")
        self.assertEqual(dec_normalized["coordinate_format"], "sexagesimal_colon")
        self.assertEqual(ra_normalized["unit"], "hourangle")
        self.assertEqual(dec_normalized["unit"], "deg")
        self.assertEqual(stats["normalized_coordinate_values"], 2)
        self.assertEqual(validate_quantity_submission(normalized, context(tex)), [])

    def test_coordinate_correction_roots_are_field_exact(self) -> None:
        printed = "09:05:35.55"
        tex = measurement_manuscript_text().replace("09h05m35.55s", printed)
        value = coordinate_value(
            value=printed,
            unit="deg",
            coordinate_format="sexagesimal_hms",
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 8,
                        "end_line": 8,
                        "raw_value": printed,
                    },
                }
            ],
        )
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.ra", "values": [value]}
            ]
        }
        coordinate_issues = [
            issue
            for issue in validate_quantity_submission(payload, context(tex))
            if issue.code == COORDINATE_FORMAT_INCONSISTENT
        ]

        self.assertEqual(
            quantity_allowed_roots(coordinate_issues),
            {
                "$.quantities[0].values[0].coordinate_format",
                "$.quantities[0].values[0].unit",
            },
        )

    def test_required_per_value_fields(self) -> None:
        no_condition = measurement_value()
        del no_condition["condition"]
        no_preferred = measurement_value()
        no_preferred["paper_preferred"] = None
        no_source = measurement_value()
        del no_source["source"]
        bad_kind = measurement_value(source="external")
        legacy_source = measurement_value(source={"kind": "this_paper"})
        for value in (no_condition, no_preferred, no_source, bad_kind, legacy_source):
            payload = {
                "quantities": [
                    {"quantity": "observed_phase_space.distance", "values": [value]}
                ]
            }
            issues = validate_quantity_submission(payload, context())
            self.assertTrue(issues, "expected at least one issue")

        payload = {
            "quantities": [{"quantity": "observed_phase_space.distance", "values": [no_condition]}]
        }
        self.assertIn(CONDITION_REQUIRED, codes(validate_quantity_submission(payload, context())))
        payload = {
            "quantities": [{"quantity": "observed_phase_space.distance", "values": [no_preferred]}]
        }
        self.assertIn("reported_value_invalid", codes(validate_quantity_submission(payload, context())))
        payload = {
            "quantities": [{"quantity": "observed_phase_space.distance", "values": [no_source]}]
        }
        self.assertIn(SOURCE_REQUIRED, codes(validate_quantity_submission(payload, context())))
        payload = {
            "quantities": [{"quantity": "observed_phase_space.distance", "values": [bad_kind]}]
        }
        self.assertIn(SOURCE_KIND_INVALID, codes(validate_quantity_submission(payload, context())))
        payload = {
            "quantities": [{"quantity": "observed_phase_space.distance", "values": [legacy_source]}]
        }
        self.assertIn(SOURCE_KIND_INVALID, codes(validate_quantity_submission(payload, context())))

    def test_populated_component_requires_direct_evidence(self) -> None:
        value = measurement_value()
        value["direct_evidence"] = [value["direct_evidence"][0]]  # drop the error part
        payload = {
            "quantities": [{"quantity": "observed_phase_space.distance", "values": [value]}]
        }
        issues = validate_quantity_submission(payload, context())
        self.assertIn(DIRECT_EVIDENCE_MISSING, codes(issues))

    def test_descriptive_uncertainty_is_rejected_before_document_assembly(self) -> None:
        value = measurement_value(error="not formally quantified")
        value["direct_evidence"][1]["source"]["raw_value"] = "not formally quantified"
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.distance", "values": [value]}
            ]
        }

        issues = validate_quantity_submission(payload, context())

        self.assertIn(REPORTED_VALUE_INVALID, codes(issues))

    def test_direct_evidence_must_support_the_submitted_component(self) -> None:
        tex = measurement_manuscript_text().replace("8.2", "44.20", 1)
        value = measurement_value(value="45")
        value["direct_evidence"][0]["source"]["raw_value"] = "44.20"
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.distance", "values": [value]}
            ]
        }

        issues = validate_quantity_submission(payload, context(tex))

        self.assertIn(DIRECT_EVIDENCE_COMPONENT_MISMATCH, codes(issues))

        value["value"] = "44.2"
        self.assertNotIn(
            DIRECT_EVIDENCE_COMPONENT_MISMATCH,
            codes(validate_quantity_submission(payload, context(tex))),
        )

    def test_compound_raw_fragment_supports_value_and_error_components(self) -> None:
        raw = "8.2 $\\pm$ 0.3"
        value = measurement_value()
        for item in value["direct_evidence"]:
            item["source"]["raw_value"] = raw
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.distance", "values": [value]}
            ]
        }

        self.assertNotIn(
            DIRECT_EVIDENCE_COMPONENT_MISMATCH,
            codes(validate_quantity_submission(payload, context())),
        )

    def test_written_zero_is_not_numeric_component_evidence(self) -> None:
        tex = "The fitted radial velocity is zero RV in this convention.\n"
        value = measurement_value(
            value="0",
            error=None,
            unit="km/s",
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 1,
                        "end_line": 1,
                        "raw_value": "zero RV",
                    },
                }
            ],
            context_evidence=[],
        )
        payload = {
            "quantities": [
                {
                    "quantity": "observed_phase_space.radial_velocity",
                    "values": [value],
                }
            ]
        }

        self.assertIn(
            DIRECT_EVIDENCE_COMPONENT_MISMATCH,
            codes(validate_quantity_submission(payload, context(tex))),
        )

    def test_probability_component_rejects_unreported_conversion(self) -> None:
        cases = (
            ("0.609", None, "609 realisations out of 1000"),
            ("0.92", None, "92%"),
            ("92", "%", "0.92"),
        )
        for submitted, unit, raw in cases:
            with self.subTest(submitted=submitted, unit=unit, raw=raw):
                tex = f"The reported unbound probability is {raw}.\n"
                value = probability_value(
                    value=submitted,
                    unit=unit,
                    direct_evidence=[
                        {
                            "part": "value",
                            "source": {
                                "kind": "text",
                                "path": "main.tex",
                                "start_line": 1,
                                "end_line": 1,
                                "raw_value": raw,
                            },
                        }
                    ],
                    context_evidence=[],
                )
                payload = {
                    "quantities": [
                        {
                            "quantity": "bound_assessment.unbound_probability",
                            "values": [value],
                        }
                    ]
                }
                self.assertIn(
                    DIRECT_EVIDENCE_COMPONENT_MISMATCH,
                    codes(validate_quantity_submission(payload, context(tex))),
                )

    def test_scientific_notation_is_one_component_not_exponent_tokens(self) -> None:
        raw = r"1.2 \times 10^{3}"
        tex = rf"J1234 has radial velocity ${raw}$ km/s.\n"
        value = measurement_value(
            value="1200",
            error=None,
            unit="km/s",
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 1,
                        "end_line": 1,
                        "raw_value": raw,
                    },
                }
            ],
            context_evidence=[],
        )
        payload = {
            "quantities": [
                {
                    "quantity": "observed_phase_space.radial_velocity",
                    "values": [value],
                }
            ]
        }

        self.assertNotIn(
            DIRECT_EVIDENCE_COMPONENT_MISMATCH,
            codes(validate_quantity_submission(payload, context(tex))),
        )
        value["value"] = "10"
        self.assertIn(
            DIRECT_EVIDENCE_COMPONENT_MISMATCH,
            codes(validate_quantity_submission(payload, context(tex))),
        )

    def test_direct_evidence_rejects_a_different_roster_object_row(self) -> None:
        tex = "J9999 has distance 8.2 kpc.\n"
        value = measurement_value(
            error=None,
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 1,
                        "end_line": 1,
                        "raw_value": "8.2",
                    },
                }
            ],
            context_evidence=[],
        )
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.distance", "values": [value]}
            ]
        }

        issues = validate_quantity_submission(
            payload,
            context(tex),
            assigned_identifiers=("J1234",),
            other_identifiers=("J9999",),
        )

        self.assertIn(DIRECT_EVIDENCE_WRONG_OBJECT, codes(issues))

    def test_object_identity_matching_does_not_use_identifier_prefixes(self) -> None:
        tex = "HVS10 has distance 8.2 kpc.\n"
        value = measurement_value(
            error=None,
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 1,
                        "end_line": 1,
                        "raw_value": "8.2",
                    },
                }
            ],
            context_evidence=[],
        )
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.distance", "values": [value]}
            ]
        }

        issues = validate_quantity_submission(
            payload,
            context(tex),
            assigned_identifiers=("J1234",),
            other_identifiers=("HVS1",),
        )

        self.assertNotIn(DIRECT_EVIDENCE_WRONG_OBJECT, codes(issues))

    def test_ecsv_binding_uses_identity_cells_and_explicit_paper_mapping(self) -> None:
        def check(row, tex="No mapping.\n", column="source_id", assigned="J1234"):
            ctx = context(tex)
            ctx.ecsv_texts["table.ecsv"] = f"{column} distance note\n{row}\n"
            ctx.ecsv_structures["table.ecsv"] = EcsvStructure(
                columns=(column, "distance", "note"), column_row_line=1,
                data_row_lines=(2,), line_count=2, sha256="synthetic",
            )
            value = measurement_value(error=None, direct_evidence=[{
                "part": "value", "source": {"kind": "ecsv_cell", "path": "table.ecsv",
                "line": 2, "column": "distance", "component_raw_value": "8.2"},
            }], context_evidence=[{"kind": "text", "path": "main.tex", "start_line": 1, "end_line": 1}])
            return codes(validate_quantity_submission(
                {"quantities": [{"quantity": "observed_phase_space.distance", "values": [value]}]},
                ctx, assigned_identifiers=(assigned,),
            ))
        self.assertEqual(check('J1234 8.2 "none"'), set())
        for row in ['J12340 8.2 "none"', 'J9999 8.2 "J1234"', '42 8.2 "none"']:
            self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND, check(row))
        self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND, check('J1234 8.2 "none"', column="note_id"))
        self.assertEqual(check('42 8.2 "none"', "J1234 corresponds to source 42.\n"), set())
        self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND, check('43 8.2 "none"', "J1234 corresponds to source 42.\n"))
        self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND, check('42 8.2 "none"', "J1234 is discussed with 42 stars.\n"))
        for text in ["J1234 is 42 km/s.\n", "J1234 corresponds to 42 km/s.\n",
                     "J1234 is discussed. Another object is source 42.\n"]:
            self.assertIn(DIRECT_EVIDENCE_OBJECT_UNBOUND, check('42 8.2 "none"', text))
        self.assertEqual(check('42 8.2 "none"', "J1234 has source id 42.\n"), set())
        self.assertEqual(check('42 8.2 "none"', "B-2 is identified as source 42.\n", assigned="B-2"), set())
        self.assertEqual(check('B-2 8.2 "none"', assigned="B-2"), set())


    def test_unstructured_source_note_needs_no_extra_citation_contract(self) -> None:
        value = prior_adopted_value(
            source_note="The paper attributes this value to Smith et al. (2020)."
        )
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.distance", "values": [value]}
            ]
        }
        self.assertEqual(validate_quantity_submission(payload, context()), [])

    def test_coordinate_invariants_reused(self) -> None:
        bad_coordinate = coordinate_value(
            coordinate_format="decimal_degrees",
        )
        payload = {
            "quantities": [{"quantity": "observed_phase_space.ra", "values": [bad_coordinate]}]
        }
        issues = validate_quantity_submission(payload, context())
        self.assertTrue(issues)
        joined = " ".join(issue.code for issue in issues)
        self.assertIn("coordinate_format_inconsistent", joined)

    def test_equatorial_coordinate_ranges_reject_swapped_negative_ra(self) -> None:
        printed = "-0.088"
        tex = measurement_manuscript_text().replace("09h05m35.55s", printed)
        value = coordinate_value(
            value=printed,
            unit="deg",
            coordinate_format="decimal_degrees",
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 8,
                        "end_line": 8,
                        "raw_value": printed,
                    },
                }
            ],
        )
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.ra", "values": [value]}
            ]
        }

        issues = validate_quantity_submission(payload, context(tex))
        self.assertIn("coordinate_format_inconsistent", codes(issues))

    def test_quantity_path_rejects_incompatible_physical_units(self) -> None:
        cases = (
            ("observed_phase_space.distance", "km/s"),
            ("observed_phase_space.distance", None),
            ("observed_phase_space.radial_velocity", "kpc"),
            ("observed_phase_space.parallax", "km/s"),
            ("observed_phase_space.proper_motion_ra", "kpc"),
            ("derived_kinematics.galactocentric_radius", "km/s"),
        )
        for quantity, unit in cases:
            with self.subTest(quantity=quantity, unit=unit):
                value = measurement_value(unit=unit)
                payload = {"quantities": [{"quantity": quantity, "values": [value]}]}
                self.assertIn(
                    QUANTITY_UNIT_INCOMPATIBLE,
                    codes(validate_quantity_submission(payload, context())),
                )

        logarithmic = measurement_value(
            unit=None,
            condition="Reported log10(D_hel/1 kpc) distance.",
        )
        payload = {
            "quantities": [
                {
                    "quantity": "observed_phase_space.distance",
                    "values": [logarithmic],
                }
            ]
        }
        self.assertNotIn(
            QUANTITY_UNIT_INCOMPATIBLE,
            codes(validate_quantity_submission(payload, context())),
        )

    def test_quantity_path_accepts_supported_unit_spellings(self) -> None:
        cases = (
            ("observed_phase_space.distance", "log(D/kpc)"),
            ("observed_phase_space.radial_velocity", "km s−1"),
            ("observed_phase_space.parallax", "mas"),
            ("observed_phase_space.proper_motion_dec", "mas yr^-1"),
            ("derived_kinematics.galactocentric_z", "kpc"),
        )
        for quantity, unit in cases:
            with self.subTest(quantity=quantity, unit=unit):
                value = measurement_value(unit=unit)
                payload = {"quantities": [{"quantity": quantity, "values": [value]}]}
                self.assertNotIn(
                    QUANTITY_UNIT_INCOMPATIBLE,
                    codes(validate_quantity_submission(payload, context())),
                )

    def test_space_separated_hourangle_coordinate_is_valid(self) -> None:
        printed = "09 05 35.55"
        tex = measurement_manuscript_text().replace("09h05m35.55s", printed)
        value = coordinate_value(
            value=printed,
            unit="hourangle",
            direct_evidence=[
                {
                    "part": "value",
                    "source": {
                        "kind": "text",
                        "path": "main.tex",
                        "start_line": 8,
                        "end_line": 8,
                        "raw_value": printed,
                    },
                }
            ],
        )
        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.ra", "values": [value]}
            ]
        }

        self.assertEqual(validate_quantity_submission(payload, context(tex)), [])

    def test_probability_fraction_and_percent_forms(self) -> None:
        percent_text = measurement_manuscript_text().replace("0.92", "92%")
        for value, validation_context in (
            (probability_value(), context()),
            (
                probability_value(
                    value="92",
                    unit="%",
                    direct_evidence=[
                        {
                            "part": "value",
                            "source": {
                                "kind": "text",
                                "path": "main.tex",
                                "start_line": 7,
                                "end_line": 7,
                                "raw_value": "92%",
                            },
                        }
                    ],
                ),
                context(percent_text),
            ),
        ):
            payload = {
                "quantities": [
                    {
                        "quantity": "bound_assessment.unbound_probability",
                        "values": [value],
                    }
                ]
            }
            with self.subTest(value=value["value"], unit=value["unit"]):
                self.assertEqual(
                    validate_quantity_submission(payload, validation_context), []
                )

        for value in (
            probability_value(value="92", unit=None),
            probability_value(unit="km/s"),
            probability_value(value="101", unit="%"),
        ):
            payload = {
                "quantities": [
                    {
                        "quantity": "bound_assessment.unbound_probability",
                        "values": [value],
                    }
                ]
            }
            self.assertIn(
                PROBABILITY_REPRESENTATION_INVALID,
                codes(validate_quantity_submission(payload, context())),
            )

    def test_hydration_adds_resolved_text_and_hash(self) -> None:
        hydrated = hydrate_quantity_submission(
            MEASUREMENT_SUBMISSION,
            context(),
            tex_sha256={"main.tex": "1" * 64},
        )
        group = next(
            item
            for item in hydrated["quantities"]
            if item["quantity"] == "observed_phase_space.distance"
        )
        first = group["values"][0]
        direct = first["direct_evidence"][0]["source"]
        self.assertEqual(direct["source_sha256"], "1" * 64)
        self.assertIn("resolved_text", direct)
        self.assertIn("8.2", direct["resolved_text"])
        prior = group["values"][2]
        self.assertEqual(prior["source"], "prior_work")
        self.assertIn("Smith et al. (2020)", prior["source_note"])

    def test_coordinate_format_forbidden_on_non_coordinate_quantity(self) -> None:
        payload = {
            "quantities": [
                {
                    "quantity": "observed_phase_space.distance",
                    "values": [
                        measurement_value(coordinate_format="decimal_degrees"),
                    ],
                }
            ]
        }
        issues = validate_quantity_submission(payload, context())
        self.assertIn(COORDINATE_FORMAT_FORBIDDEN, codes(issues))

    def test_ecsv_direct_evidence_requires_component_raw_value(self) -> None:
        structure = EcsvStructure(
            columns=("obj", "rv"),
            column_row_line=2,
            data_row_lines=(3,),
            line_count=3,
            sha256="0" * 64,
        )
        ecsv_context = FieldValidationContext(
            tex_line_counts={"main.tex": measurement_manuscript_text().count("\n")},
            tex_texts={"main.tex": measurement_manuscript_text()},
            ecsv_structures={"table.ecsv": structure},
            ecsv_texts={"table.ecsv": "# %ECSV 1.0\n# obj rv\nJ1234 553.1"},
        )

        def ecsv_value(**source_overrides) -> dict:
            source = {
                "kind": "ecsv_cell",
                "path": "table.ecsv",
                "line": 3,
                "column": "rv",
            }
            source.update(source_overrides)
            return measurement_value(
                value="553.1",
                error=None,
                unit="km/s",
                condition="ECSV row.",
                direct_evidence=[
                    {"part": "value", "source": source},
                ],
                context_evidence=[],
            )

        payload = {
            "quantities": [
                {"quantity": "observed_phase_space.radial_velocity", "values": [ecsv_value()]}
            ]
        }
        issues = validate_quantity_submission(payload, ecsv_context)
        self.assertIn(ECSV_COMPONENT_REQUIRED, codes(issues))

        payload["quantities"][0]["values"] = [
            ecsv_value(component_raw_value="553.1")
        ]
        issues = validate_quantity_submission(payload, ecsv_context)
        self.assertNotIn(ECSV_COMPONENT_REQUIRED, codes(issues))
        self.assertNotIn(ECSV_COMPONENT_NOT_FOUND, codes(issues))


if __name__ == "__main__":
    unittest.main()
