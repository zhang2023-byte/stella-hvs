# Version reference

This page is generated from `src/stella/schema_registry.py`; do not edit its table by hand.

- Stella release: `0.11.4`
- Active benchmark campaign: `hvs-extraction-v6`

| Artifact | Current | Readable | Lifecycle |
|---|---:|---|---|
| `article_data_assets.review` | 1 | 1 | current |
| `article_data_assets.extraction` | 1 | 1 | current |
| `article_data_assets.inventory` | 1 | 1 | current |
| `article_data_assets.index` | 1 | 1 | current |
| `arxiv.metadata_report` | 1 | 1 | current |
| `literature.month` | 1 | 1 | current |
| `literature.index` | 1 | 1 | current |
| `literature.title_triage` | 1 | 1 | current |
| `literature.assets_audit` | 1 | 1 | current |
| `literature.catalog_assessment` | 1 | 1 | current |
| `literature_hvs_candidates` | 3 | 1, 2, 3 | read_only |
| `literature_hvs_candidates.index` | 1 | 1 | read_only |
| `literature_hvs_contributions` | 4 | 1, 2, 3, 4 | current |
| `literature_hvs_contributions.index` | 1 | 1 | current |
| `hvs_contribution_catalog.object` | 1 | 1 | current |
| `hvs_contribution_catalog.index` | 1 | 1 | current |
| `hvs_dynamics.input_selection` | 1 | 1 | current |
| `hvs_candidate_catalog.object` | 1 | 1 | read_only |
| `hvs_candidate_catalog.index` | 1 | 1 | read_only |
| `hvs_catalog_site.snapshot` | 1 | 1 | read_only |
| `benchmark.sampling_manifest` | 2 | 2 | current |
| `benchmark.campaign` | 1 | 1 | current |
| `benchmark.legacy_campaign` | 1 | 1 | read_only |
| `benchmark.gold_annotation` | 1 | 1 | current |
| `benchmark.hvs_contribution_annotation` | 4 | 1, 2, 3, 4 | current |
| `benchmark.hvs_contribution_gold_selection` | 1 | 1 | current |
| `benchmark.hvs_contribution_form_draft` | 1 | 1 | transient |
| `benchmark.gold_form_draft` | 1 | 1 | transient |
| `benchmark.gold_manifest` | 1 | 1 | current |
| `benchmark.gold_assignment` | 1 | 1 | current |
| `benchmark.gold_selection` | 1 | 1 | current |
| `benchmark.context_manifest` | 1 | 1 | current |
| `benchmark.agent_bundle` | 1 | 1 | read_only |
| `benchmark.coding_agent_bundle` | 1 | 1 | transient |
| `benchmark.archive_inventory` | 1 | 1 | read_only |
| `benchmark.leakage_audit` | 1 | 1 | current |
| `benchmark.run_config` | 4 | 2, 3, 4 | current |
| `benchmark.run_manifest` | 6 | 1, 2, 3, 4, 5, 6 | current |
| `benchmark.run_summary` | 2 | 1, 2 | current |
| `benchmark.run_cost` | 1 | 1 | current |
| `benchmark.legacy_dev10_cost_inventory` | 1 | 1 | current |
| `benchmark.run_event` | 2 | 1, 2 | transient |
| `benchmark.network_debug_config` | 1 | 1 | current |
| `benchmark.network_debug_state` | 1 | 1 | transient |
| `benchmark.network_debug_result` | 1 | 1 | current |
| `benchmark.network_debug_event` | 1 | 1 | transient |
| `benchmark.hvs_extraction_scratch.run_config` | 2 | 1, 2 | read_only |
| `benchmark.hvs_extraction_scratch.prepared_input` | 1 | 1 | read_only |
| `benchmark.hvs_extraction_scratch.roster_proposal` | 2 | 1, 2 | read_only |
| `benchmark.hvs_extraction_scratch.roster_final` | 2 | 1, 2 | read_only |
| `benchmark.hvs_extraction_scratch.candidate_fields` | 2 | 1, 2 | read_only |
| `benchmark.hvs_extraction_scratch.paper_result` | 2 | 1, 2 | read_only |
| `benchmark.hvs_extraction_scratch.run_summary` | 2 | 1, 2 | read_only |
| `benchmark.hvs_extraction_scratch.evaluation` | 1 | 1 | read_only |
| `hvs_extraction.method_config` | 1 | 1 | transient |
| `hvs_extraction.prepared_input` | 1 | 1 | transient |
| `hvs_extraction.roster_proposal` | 1 | 1 | transient |
| `hvs_extraction.roster_final` | 1 | 1 | transient |
| `hvs_extraction.candidate_fields` | 1 | 1 | transient |
| `hvs_extraction.paper_result` | 1 | 1 | transient |
| `hvs_extraction.run_summary` | 1 | 1 | transient |
| `hvs_contribution_extraction.method_config` | 4 | 1, 2, 3, 4 | transient |
| `hvs_contribution_extraction.prepared_input` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_inventory` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_decisions` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_coverage_audit` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_decision_attempt` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_batch_plan` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_batch_results` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_proposal` | 1 | 1 | transient |
| `hvs_contribution_extraction.roster_final` | 2 | 1, 2 | transient |
| `hvs_contribution_extraction.object_quantities` | 3 | 1, 2, 3 | transient |
| `hvs_contribution_extraction.paper_result` | 1 | 1 | transient |
| `hvs_contribution_extraction.run_summary` | 1 | 1 | transient |
| `full_fields_supplement` | 1 | 1 | current |
| `method_chain_supplement` | 1 | 1 | current |
| `benchmark.supplement_run_config` | 1 | 1 | transient |
| `benchmark.test_release` | 1 | 1 | current |
| `benchmark.scorecard` | 8 | 2, 3, 4, 5, 6, 7, 8 | current |
| `benchmark.model_pricing_snapshot` | 1 | 1 | current |
| `benchmark.hvs_contribution_scorecard` | 4 | 1, 2, 3, 4 | current |
| `benchmark.hvs_contribution_scoring_details` | 4 | 1, 2, 3, 4 | current |
| `benchmark.scoring_details` | 5 | 2, 3, 4, 5 | current |
