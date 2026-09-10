from __future__ import annotations

import unittest

from stella.schema_registry import (
    ACTIVE_BENCHMARK_CAMPAIGN,
    BENCHMARK_CAMPAIGNS,
    LEGACY_ALIASES,
    REGISTRY,
    require_campaign_writable,
    require_schema,
    schema_ref,
)


class SchemaRegistryTests(unittest.TestCase):
    def test_registry_is_unique_and_current_versions_are_readable(self):
        self.assertEqual(len(REGISTRY), len(set(REGISTRY)))
        for entry in REGISTRY.values():
            self.assertGreater(entry.current_version, 0)
            self.assertIn(entry.current_version, entry.readable_versions)

    def test_schema_ref_and_require_schema(self):
        payload = {"schema": schema_ref("literature_hvs_candidates", 1)}
        self.assertEqual(require_schema(payload, "literature_hvs_candidates"), ("literature_hvs_candidates", 1))
        with self.assertRaisesRegex(ValueError, "not current"):
            require_schema(payload, "literature_hvs_candidates", require_current=True)

    def test_normal_reader_rejects_legacy_wire_shape(self):
        payload = {"schema_version": "stella.literature_hvs_candidates.v0.1"}
        with self.assertRaisesRegex(ValueError, "structured schema"):
            require_schema(payload, "literature_hvs_candidates")

    def test_legacy_aliases_registry_keeps_pre_02_wire_names(self):
        self.assertIn("stella.literature_hvs_candidates.v0.1", LEGACY_ALIASES)
        self.assertEqual(
            LEGACY_ALIASES["stella.literature_hvs_candidates.v0.1"],
            ("literature_hvs_candidates", 1),
        )

    def test_v6_is_only_writable_campaign(self):
        self.assertEqual(ACTIVE_BENCHMARK_CAMPAIGN, "hvs-extraction-v6")
        self.assertEqual(
            {campaign_id: entry.lifecycle for campaign_id, entry in BENCHMARK_CAMPAIGNS.items()},
            {
                "hvs-extraction-v1": "read_only",
                "hvs-extraction-v2": "read_only",
                "hvs-extraction-v3": "read_only",
                "hvs-extraction-scratch-legacy": "read_only",
                "hvs-extraction-v4": "read_only",
                "hvs-extraction-v5": "read_only",
                "hvs-extraction-v6": "active",
            },
        )
        self.assertEqual(require_campaign_writable("hvs-extraction-v6"), "hvs-extraction-v6")
        for campaign_id in (
            "hvs-extraction-v1",
            "hvs-extraction-v2",
            "hvs-extraction-v3",
            "hvs-extraction-scratch-legacy",
            "hvs-extraction-v4",
            "hvs-extraction-v5",
            "unknown",
        ):
            with self.subTest(campaign_id=campaign_id):
                with self.assertRaisesRegex(ValueError, "not writable"):
                    require_campaign_writable(campaign_id)

    def test_current_persisted_contract_versions_are_current_and_old_versions_readable(self):
        expected = {
            "benchmark.gold_assignment": (1, (1,)),
            "benchmark.gold_selection": (1, (1,)),
            "benchmark.run_config": (4, (2, 3, 4)),
            "benchmark.run_manifest": (6, (1, 2, 3, 4, 5, 6)),
            "benchmark.run_summary": (2, (1, 2)),
            "benchmark.run_cost": (1, (1,)),
            "benchmark.legacy_dev10_cost_inventory": (1, (1,)),
            "benchmark.network_debug_config": (1, (1,)),
            "benchmark.network_debug_state": (1, (1,)),
            "benchmark.network_debug_result": (1, (1,)),
            "benchmark.network_debug_event": (1, (1,)),
            "benchmark.scorecard": (8, (2, 3, 4, 5, 6, 7, 8)),
            "benchmark.model_pricing_snapshot": (1, (1,)),
            "benchmark.scoring_details": (5, (2, 3, 4, 5)),
            "literature_hvs_candidates": (3, (1, 2, 3)),
            "literature_hvs_contributions": (4, (1, 2, 3, 4)),
            "literature_hvs_contributions.index": (1, (1,)),
            "hvs_contribution_catalog.object": (1, (1,)),
            "hvs_contribution_catalog.index": (1, (1,)),
            "hvs_dynamics.input_selection": (1, (1,)),
            "benchmark.hvs_contribution_annotation": (4, (1, 2, 3, 4)),
            "benchmark.hvs_contribution_form_draft": (1, (1,)),
            "benchmark.hvs_contribution_scorecard": (4, (1, 2, 3, 4)),
            "benchmark.hvs_contribution_scoring_details": (4, (1, 2, 3, 4)),
            "hvs_contribution_extraction.method_config": (4, (1, 2, 3, 4)),
            "hvs_contribution_extraction.prepared_input": (1, (1,)),
            "hvs_contribution_extraction.roster_proposal": (1, (1,)),
            "hvs_contribution_extraction.roster_final": (2, (1, 2)),
            "hvs_contribution_extraction.object_quantities": (3, (1, 2, 3)),
            "hvs_contribution_extraction.paper_result": (1, (1,)),
            "hvs_contribution_extraction.run_summary": (1, (1,)),
        }
        for name, (current, readable) in expected.items():
            with self.subTest(name=name):
                self.assertEqual(REGISTRY[name].current_version, current)
                self.assertEqual(REGISTRY[name].readable_versions, readable)
                self.assertEqual(schema_ref(name), {"name": name, "version": current})
                if readable[0] != current:
                    self.assertEqual(require_schema({"schema": schema_ref(name, readable[0])}, name), (name, readable[0]))
                    with self.assertRaisesRegex(ValueError, "not current"):
                        require_schema({"schema": schema_ref(name, readable[0])}, name, require_current=True)

    def test_legacy_experiment_v1_artifacts_remain_readable_only(self) -> None:
        name = "benchmark.hvs_extraction_" + "scratch.run_config"
        payload = {"schema": schema_ref(name, 1)}
        self.assertEqual(require_schema(payload, name), (name, 1))
        self.assertEqual(REGISTRY[name].lifecycle, "read_only")
        with self.assertRaisesRegex(ValueError, "not current"):
            require_schema(payload, name, require_current=True)

    def test_candidate_era_products_are_read_only_legacy_contracts(self) -> None:
        for name in (
            "literature_hvs_candidates",
            "literature_hvs_candidates.index",
            "hvs_candidate_catalog.object",
            "hvs_candidate_catalog.index",
            "hvs_catalog_site.snapshot",
        ):
            with self.subTest(name=name):
                self.assertEqual(REGISTRY[name].lifecycle, "read_only")


if __name__ == "__main__":
    unittest.main()
