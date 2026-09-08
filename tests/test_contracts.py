"""Tests for the neutral scientific contracts under ``contracts/``.

Pydantic models are the structural source of the generated JSON Schema
views; the YAML files under ``contracts/`` own the scientific rules. The
contribution rule profile is served from ``contracts/hvs-contributions``
only, while candidate-only rules stay in the legacy skills directory until
their execution surface is removed.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
CONTRIBUTION_RULES = CONTRACTS / "hvs-contributions" / "rules"
GENERATED = CONTRACTS / "generated"
SKILLS_RULES = ROOT / "skills" / "hvs-candidates-extraction" / "rules"


class ContributionRulesLocationTest(unittest.TestCase):
    def test_decision_sections_are_shared_ordered_and_stage_filtered(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog, render_rule_profile
        from stella.lit.extraction.roster_prompts import render_contribution_roster_rules
        from stella.lit.extraction.quantity_prompts import render_contribution_quantity_rules

        catalog = load_contribution_rule_catalog(ROOT)
        profile_id = "hvs_contribution_v1"
        rules = catalog.profile_rules(profile_id)
        self.assertEqual(len(rules), 26)
        headings = list(catalog.sections[profile_id].values())
        self.assertEqual(len(headings), 8)
        rendered = render_rule_profile(ROOT, profile_id)
        self.assertEqual([rendered.index("STEP " + h) for h in headings],
                         sorted(rendered.index("STEP " + h) for h in headings))
        roster = render_contribution_roster_rules(ROOT)
        quantities = render_contribution_quantity_rules(ROOT)
        self.assertLess(roster.index("hvs.contrib.substantive_object_work"),
                        roster.index("hvs.contrib.follow_up"))
        self.assertLess(roster.index("hvs.contrib.follow_up"),
                        roster.index("hvs.contrib.candidates_found"))
        self.assertLess(quantities.index("hvs.contrib.source_authority"),
                        quantities.index("hvs.contrib.all_values_after_l1"))
        self.assertNotIn("STEP 6.", roster)
        self.assertNotIn("STEP 4.", quantities)
        self.assertNotIn("paper_preferred", rendered)

    def test_section_changes_are_fingerprinted_and_invalid_order_is_rejected(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog, rule_profile_sha256
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            destination = root / "contracts/hvs-contributions/rules"
            shutil.copytree(CONTRIBUTION_RULES, destination)
            before = rule_profile_sha256(root, "hvs_contribution_v1")
            path = destination / "profiles.yaml"
            payload = yaml.safe_load(path.read_text())
            sections = payload["sections"]["hvs_contribution_v1"]
            sections[0]["title"] = "1. Revised evidence heading"
            path.write_text(yaml.safe_dump(payload, sort_keys=False))
            self.assertNotEqual(before, rule_profile_sha256(root, "hvs_contribution_v1"))
            sections.reverse()
            path.write_text(yaml.safe_dump(payload, sort_keys=False))
            with self.assertRaises(ValueError):
                load_contribution_rule_catalog(root)

    def test_approved_scientific_boundaries_and_conflict_deferral_are_present(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog
        rules = load_contribution_rule_catalog(ROOT).rules
        self.assertIn("authors explicitly retain", rules["hvs.contrib.candidates_found"].text)
        self.assertIn("without a new per-object value", rules["hvs.contrib.substantive_object_work"].text)
        self.assertIn("Repeating an entry criterion", rules["hvs.contrib.group_level_values"].text)
        multivalue = rules["hvs.contrib.grouped_multivalue"].text
        self.assertIn("quantity_conflicts", multivalue)
        self.assertIn("both evidence", multivalue)
        self.assertIn("Other supported results remain eligible", multivalue)
        self.assertNotIn("preference", multivalue)

    def test_contribution_rule_modules_live_in_contracts(self) -> None:
        for name in (
            "paper-claims.yaml",
            "hvs-contributions-roster.yaml",
            "hvs-contributions-quantities.yaml",
            "profiles.yaml",
        ):
            self.assertTrue(
                (CONTRIBUTION_RULES / name).is_file(), f"missing {name}"
            )

    def test_contribution_profiles_declare_only_the_contribution_profile(self) -> None:
        payload = yaml.safe_load(
            (CONTRIBUTION_RULES / "profiles.yaml").read_text(encoding="utf-8")
        )
        self.assertEqual(set(payload["profiles"]), {"hvs_contribution_v1"})

    def test_contribution_catalog_excludes_candidate_rules(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog

        catalog = load_contribution_rule_catalog(ROOT)
        rule_ids = list(catalog.rules)
        self.assertIn("hvs.contrib.paper_boundness", rule_ids)
        self.assertIn("hvs.contrib.deterministic_range_groups", rule_ids)
        self.assertIn("hvs.contrib.structured_quantity_scope", rule_ids)
        self.assertNotIn("hvs.contrib.paper_local_boundary", rule_ids)
        self.assertNotIn("hvs.contrib.nineteen_quantities", rule_ids)
        roster_rules = [
            rule for rule in catalog.rules.values()
            if rule.module_id == "hvs_contribution_roster"
        ]
        self.assertEqual(len(roster_rules), 13)
        profile = catalog.profile_rules("hvs_contribution_v1")
        for rule in profile:
            self.assertFalse(
                rule.id.startswith(("hvs.roster.", "hvs.field.")),
                f"contribution profile leaks V6 rule {rule.id}",
            )

    def test_hvs_class_anchor_requires_definition_and_application(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog

        catalog = load_contribution_rule_catalog(ROOT)
        rule = " ".join(
            catalog.rules["hvs.contrib.no_proxy_anchor"].text.split()
        )
        self.assertIn("meaning varies across papers", rule)
        self.assertIn(
            "explicitly defines that class as unbound from or escaping the Milky Way",
            rule,
        )
        self.assertIn("clearly applies that defined classification", rule)
        self.assertIn("Proper names, catalogue or sample membership", rule)
        self.assertIn("remain insufficient by themselves", rule)
        group_rule = " ".join(
            catalog.rules["hvs.contrib.group_level_anchor"].text.split()
        )
        self.assertIn(
            "HVS-labelled headings or tables by themselves do not propagate an anchor",
            group_rule,
        )

    def test_quantity_rules_match_the_approved_concise_boundaries(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog

        catalog = load_contribution_rule_catalog(ROOT)
        expected = {
            "hvs.contrib.structured_quantity_scope": """
                Use only quantity paths declared by the submission schema. Preserve
                scientifically material results outside that vocabulary concisely in
                contribution_summary, not as structured quantities.
            """,
            "hvs.contrib.coordinate_and_frame_mapping": """
                Map observed_phase_space only to reported or adopted observer-centred values at
                a stated observational or catalogue epoch; a paper-reported propagation to
                another epoch is eligible. Distance is heliocentric. Parallax includes
                explicitly reported astrometric measurements (including zero or negative
                values), model inferences or predictions, and object-specific conditions,
                ranges, or prior features actually used in the analysis. State the method and
                use concisely in condition. A conditional or prior value is not a new
                measurement or a hard bound unless the author says so. Calibration offsets,
                general selection thresholds, and plot ticks are not object parallax values.
                Proper-motion paths are equatorial
                components with the reported mu-alpha versus mu-alpha-star convention; and
                radial_velocity is heliocentric or barycentric, not LSR/GSR.

                Map Galactocentric quantities only to the current, integration-t=0, or stated
                reference-epoch state, including such values reported by an orbit workflow.
                galactocentric_radius is the three-dimensional spherical radius, not cylindrical
                R; if the meaning is unresolved, do not submit it. Exclude values at other orbit
                times or events. Group by physical meaning rather than by a compatible-looking
                unit: heliocentric distance belongs under distance, Galactocentric r or r_g under
                galactocentric_radius, and a velocity or probability never belongs under distance.
            """,
            "hvs.contrib.velocity_mapping": """
                Use tangential_velocity only for a current/reference-state heliocentric
                sky-plane speed magnitude, and galactic_rest_frame_velocity only for a
                current/reference-state three-dimensional total-speed magnitude in the Galactic
                or Galactocentric rest frame. Do not substitute components, one-dimensional
                LSR/GSR line-of-sight velocities, escape quantities, or velocities at other
                orbit times or events. Galactocentric tangential or cylindrical velocities are
                unstructured and belong in contribution_summary only when scientifically
                material.
            """,
            "hvs.contrib.no_derivation": """
                Preserve reported numeric content, precision, and unit; do not calculate, infer,
                round, convert, average, or combine values. Do not propagate values unless the
                paper reports the propagated result, convert between distance and parallax, or
                synthesize radii or velocity magnitudes. Preserve boundness probabilities in
                their reported fraction or percent form; do not infer boundness or create
                cross-quantity scenario joins. Preserve an explicitly printed logarithmic
                quantity as its own representation with an explicit representation marker
                and the scale stated in condition; use distance_modulus for a printed distance
                modulus. Do not infer a representation from its numerical size. Never
                exponentiate it into a linear value or substitute a linear value for it. A prose
                word such as "zero" is not a printed numeric zero, and an event count such as
                "609 realisations out of 1000" is not a probability value unless the paper also
                reports that probability numerically.
            """,
        }
        for rule_id, text in expected.items():
            with self.subTest(rule=rule_id):
                self.assertEqual(
                    " ".join(catalog.rules[rule_id].text.split()),
                    " ".join(text.split()),
                )
        self.assertEqual(
            catalog.rules["hvs.contrib.coordinate_and_frame_mapping"].title,
            "Define frame and state boundaries",
        )

    def test_quantity_rules_do_not_propagate_sample_entry_thresholds(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog

        catalog = load_contribution_rule_catalog(ROOT)
        all_values = " ".join(
            catalog.rules["hvs.contrib.all_values_after_l1"].text.split()
        )
        group_values = " ".join(
            catalog.rules["hvs.contrib.group_level_values"].text.split()
        )
        self.assertIn(
            "Passing a sample-selection or quality-control criterion does not "
            "make that criterion an object-attributed reported value",
            all_values,
        )
        self.assertIn(
            "Selection, query, quality-control, or sample-entry thresholds are "
            "not object-attributed reported values",
            group_values,
        )
        self.assertIn(
            "only when the paper separately reports or adopts it as a scientific "
            "object-level result, bound, or constraint",
            group_values,
        )

    def test_roster_rules_encode_final_disposition_and_anchor_boundaries(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog

        catalog = load_contribution_rule_catalog(ROOT)
        no_proxy = " ".join(catalog.rules["hvs.contrib.no_proxy_anchor"].text.split())
        candidates = " ".join(catalog.rules["hvs.contrib.candidates_found"].text.split())
        follow_up = " ".join(catalog.rules["hvs.contrib.follow_up"].text.split())
        group_anchor = " ".join(catalog.rules["hvs.contrib.group_level_anchor"].text.split())
        self.assertIn("LMC or a star cluster is not Milky-Way unboundness", no_proxy)
        self.assertIn("later analysis in the same paper explicitly rejects", candidates)
        self.assertIn("may be unreliable is not by itself an explicit rejection", candidates)
        self.assertIn("Historical preselection takes precedence", follow_up)
        self.assertIn("never carry that definition across a different label", group_anchor)
        synthesis = " ".join(
            catalog.rules["hvs.contrib.boundness_synthesis"].text.split()
        )
        self.assertIn("every member is unbound", synthesis)
        self.assertIn("high probability of being unbound", synthesis)
        self.assertIn("selection threshold", synthesis)

    def test_quantity_rules_encode_representation_and_evidence_boundaries(self) -> None:
        from stella.lit.extraction_rules import load_contribution_rule_catalog

        catalog = load_contribution_rule_catalog(ROOT)
        all_values = " ".join(catalog.rules["hvs.contrib.all_values_after_l1"].text.split())
        uncertainty = " ".join(catalog.rules["hvs.contrib.uncertainty_limits"].text.split())
        evidence = " ".join(catalog.rules["hvs.contrib.value_evidence"].text.split())
        provenance = " ".join(catalog.rules["hvs.contrib.source_provenance"].text.split())
        self.assertIn("posterior modes, medians, and intervals", all_values)
        self.assertIn("scan every accessible table column", all_values)
        self.assertIn("adopted as an analysis prior or support constraint", uncertainty)
        self.assertIn("assigned object's exact row", evidence)
        self.assertNotIn("hvs.contrib.paper_preferred", catalog.rules)
        self.assertIn("reproduced unchanged", provenance)
        self.assertIn("newly measured, fitted, or computed", provenance)


class GeneratedSchemaViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from stella import schema_registry

        cls.registry = schema_registry
        cls.artifacts = schema_registry.MODELLED_ARTIFACTS

    def test_modelled_artifacts_cover_the_contribution_contract(self) -> None:
        by_name = {name for name, _version in self.artifacts}
        self.assertIn("literature_hvs_contributions", by_name)
        self.assertIn("article_data_assets.review", by_name)
        self.assertIn("literature.catalog_assessment", by_name)
        self.assertIn("benchmark.hvs_contribution_annotation", by_name)

    def test_generated_views_match_pydantic_models(self) -> None:
        for name, version in self.artifacts:
            with self.subTest(artifact=f"{name}.v{version}"):
                path = GENERATED / f"{name}.v{version}.schema.json"
                self.assertTrue(path.is_file(), f"missing generated view {path}")
                payload = json.loads(path.read_text(encoding="utf-8"))
                model = self.registry.model_for(name, version)
                expected = model.model_json_schema()
                for key in ("$schema", "title", "type", "properties", "required", "$defs"):
                    if key in expected:
                        self.assertEqual(
                            payload[key],
                            expected[key],
                            f"generated view {path.name} drifted on {key}",
                        )

    def test_generated_views_carry_regeneration_header(self) -> None:
        path = GENERATED / "literature_hvs_contributions.v1.schema.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        header = payload["_stella_generated"]
        self.assertIn("python -m stella schema generate", header["regenerate"])
        self.assertIn("stella.lit.hvs_contribution_models", header["source_model"])

    def test_gold_quantity_schema_exposes_versioned_allowed_paths(self) -> None:
        from stella.lit.schema_specs import (
            HVS_CONTRIBUTION_QUANTITIES,
            HVS_CONTRIBUTION_QUANTITIES_V1,
        )

        legacy = json.loads(
            (GENERATED / "benchmark.hvs_contribution_annotation.v1.schema.json")
            .read_text(encoding="utf-8")
        )
        current = json.loads(
            (GENERATED / "benchmark.hvs_contribution_annotation.v2.schema.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(
            legacy["$defs"]["GoldQuantityGroup"]["properties"]["quantity"]["enum"],
            list(HVS_CONTRIBUTION_QUANTITIES_V1),
        )
        self.assertEqual(
            current["$defs"]["GoldQuantityGroupV2"]["properties"]["quantity"]["enum"],
            list(HVS_CONTRIBUTION_QUANTITIES),
        )

    def test_check_views_reports_no_drift_for_committed_views(self) -> None:
        result = self.registry.check_views(ROOT)
        self.assertEqual(result["drift"], [])

    def test_check_views_detects_drift_and_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copied = Path(tmp) / "contracts"
            shutil.copytree(CONTRACTS, copied)
            target = copied / "generated" / "literature_hvs_contributions.v1.schema.json"
            before = target.read_bytes()
            payload = json.loads(target.read_text(encoding="utf-8"))
            payload["properties"]["generated_at"]["type"] = "integer"
            target.write_text(
                json.dumps(payload, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            result = self.registry.check_views(Path(tmp), contracts_dir=copied)
            self.assertIn(
                "contracts/generated/literature_hvs_contributions.v1.schema.json",
                result["drift"],
            )
            self.assertEqual(target.read_bytes()[:0], before[:0])
            self.assertNotEqual(target.read_bytes(), before)


class DynamicsRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.payload = yaml.safe_load(
            (CONTRACTS / "hvs-dynamics" / "calculation-rules.yaml").read_text(
                encoding="utf-8"
            )
        )

    def test_solar_parameters_match_implementation(self) -> None:
        from stella.dyn.dynamics import SOLAR_PROVENANCE

        solar = self.payload["solar_parameters"]
        self.assertEqual(
            solar["galcen_distance_kpc"], SOLAR_PROVENANCE["galcen_distance_kpc"]
        )
        self.assertEqual(solar["z_sun_kpc"], SOLAR_PROVENANCE["z_sun_kpc"])
        self.assertEqual(
            solar["galcen_v_sun_kms"], SOLAR_PROVENANCE["galcen_v_sun_kms"]
        )

    def test_defaults_match_implementation(self) -> None:
        from stella.dyn import dynamics

        defaults = self.payload["defaults"]
        self.assertEqual(defaults["mcmc_samples"], dynamics.DEFAULT_MCMC_SAMPLES)
        self.assertEqual(defaults["hp_level"], dynamics.DEFAULT_HP_LEVEL)

    def test_potential_policy_is_declared(self) -> None:
        from stella.dyn.dynamics import (
            MCMILLAN17_RO_KPC,
            MCMILLAN17_VO_KMS,
            POTENTIAL_PROVENANCE,
        )

        potential = self.payload["potential"]
        self.assertEqual(potential["name"], POTENTIAL_PROVENANCE["name"])
        self.assertEqual(potential["implementation"], POTENTIAL_PROVENANCE["implementation"])
        self.assertEqual(potential["ro_kpc"], MCMILLAN17_RO_KPC)
        self.assertEqual(potential["vo_kms"], MCMILLAN17_VO_KMS)

    def test_selection_policy_is_fail_closed(self) -> None:
        policy = self.payload["input_selection"]
        self.assertTrue(policy["requires_human_approved_snapshot"])
        self.assertIn("never-automatic", policy["mode"])


class SchemaViewsCliTest(unittest.TestCase):
    def test_cli_schema_check_passes(self) -> None:
        from tests.test_cli import run_cli

        code, payload = run_cli("schema", "check", "--json")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["data"]["drift"], [])

    def test_cli_schema_generate_is_idempotent(self) -> None:
        from tests.test_cli import run_cli

        code, payload = run_cli("schema", "generate", "--json")
        self.assertEqual(code, 0, payload)
        code, payload = run_cli("schema", "check", "--json")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["data"]["drift"], [])


if __name__ == "__main__":
    unittest.main()
