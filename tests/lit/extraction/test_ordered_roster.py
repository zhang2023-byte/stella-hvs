"""Ordered-roster boundary and delivery regressions; fictional source fixtures."""
import copy
import json
import os
import tempfile
import unittest

from stella.lit.extraction import roster_decisions as rd
from stella.lit.extraction.method_config import OrderedRosterPolicy
from stella.lit.extraction.roster_stage import run_contribution_roster_stage
from stella.lit.extraction.paper_runner import run_contribution_paper
from stella.workflows import LiteraturePipelineRequest
from tests.hvs_contribution_fixtures import (
    make_workspace, frozen_contribution_config, manuscript_text,
    RecordingTransport, fake_response, tool_name_of, RUN_ID, ARXIV_ID,
)

def run_dir_for(workspace):
    return workspace / "runs" / "hvs-contribution-extraction" / RUN_ID


REF = {"path": "main.tex", "start_line": 5, "end_line": 5}
ITEM = {"identifiers": [{"value": "HVS-9", "source_refs": [REF]}],
        "range_notation": "", "source_refs": [REF], "group_labels": [],
        "observed_work": "Remeasures a historical unbound candidate."}
SCOPES = rd.source_scopes({"main.tex": manuscript_text()})
COVERAGE = [{"scope_id": s["scope_id"], "candidate_ids": [1],
             "explanation": "Checked all sample statements, members and exceptions.",
             "source_refs": s["source_refs"]} for s in SCOPES]
INVENTORY_ITEM = {k: copy.deepcopy(v) for k, v in ITEM.items() if k != "observed_work"}
INVENTORY_ITEM["identifiers"] = ["HVS-9"]
INVENTORY = {"candidates": [INVENTORY_ITEM], "coverage": COVERAGE}


def decision():
    yes = {"historical_preselection", "historical_anchor", "substantive_work"}
    return {"candidate_ids": [1], "facts": {
        k: {"value": "yes" if k in yes else "no", "rule_id": rule,
            "explanation": "Historical preselected star remeasured and found bound.",
            "source_refs": [REF]} for k, rule in rd.FACT_RULES.items()},
        "final_result": "follow_up", "reason_code": "included",
        "contribution_summary": "Remeasures the prior unbound object and finds it bound.",
        "source_refs": [REF], "paper_boundness": {"status": "bound", "evidence": [REF]}}


def submission(d=None):
    return {"additions": [], "decisions": [d or decision()], "coverage": copy.deepcopy(COVERAGE)}


class OrderedRosterTests(unittest.TestCase):
    def errors(self, d):
        return rd.decision_issues(submission(d), [ITEM], SCOPES)

    def test_historical_bound_followup_needs_no_new_boundness_confirmation(self):
        self.assertEqual(self.errors(decision()), [])

    def test_substantive_work_cannot_be_excluded_as_reference_only(self):
        d = decision(); d.update(final_result="exclude", reason_code="reference_only")
        self.assertTrue(any("exclusion contradicts" in e for e in self.errors(d)))

    def test_pure_reference_is_excluded(self):
        d = decision(); d.update(final_result="exclude", reason_code="reference_only")
        d["facts"]["substantive_work"]["value"] = "no"
        self.assertEqual(self.errors(d), [])

    def current(self):
        d = decision(); d.update(final_result="candidates_found")
        for k in ("historical_preselection", "historical_anchor"):
            d["facts"][k]["value"] = "no"
        for k in ("current_search", "current_anchor", "conditional_anchor_retained"):
            d["facts"][k]["value"] = "yes"
        d["paper_boundness"]["status"] = "no_overall_conclusion"
        return d

    def test_conditional_anchor_without_synthesis_is_retained(self):
        self.assertEqual(self.errors(self.current()), [])

    def test_withdrawal_conflicts_with_retained_alternative(self):
        d = self.current(); d.update(final_result="exclude", reason_code="anchor_withdrawn")
        d["facts"]["anchor_withdrawn"]["value"] = "yes"
        self.assertTrue(any("retained viable" in e for e in self.errors(d)))

    def test_actual_withdrawal_can_exclude(self):
        d = self.current(); d.update(final_result="exclude", reason_code="anchor_withdrawn")
        d["facts"]["anchor_withdrawn"]["value"] = "yes"
        d["facts"]["conditional_anchor_retained"]["value"] = "no"
        self.assertEqual(self.errors(d), [])

    def test_label_only_missing_anchor_is_excluded(self):
        d = self.current(); d.update(final_result="exclude", reason_code="missing_anchor")
        d["facts"]["current_anchor"]["value"] = "no"
        d["facts"]["conditional_anchor_retained"]["value"] = "no"
        self.assertEqual(self.errors(d), [])

    def test_unknown_is_not_a_negative_or_a_valid_candidate(self):
        d = self.current(); d["facts"]["current_anchor"]["value"] = "unknown"
        self.assertTrue(self.errors(d))
        d.update(final_result="exclude", reason_code="missing_anchor")
        self.assertTrue(self.errors(d))

    def test_unknown_entry_does_not_select_current_search_or_demand_a_current_anchor(self):
        d = decision()
        d["facts"]["historical_preselection"]["value"] = "unknown"
        d["facts"]["current_anchor"]["value"] = "no"
        errors = self.errors(d)
        self.assertEqual(len(errors), 1)
        self.assertIn("sample-entry chronology unresolved", errors[0])

    def test_missing_group_member_and_duplicate_are_detected(self):
        p = submission(); p["additions"] = [{**ITEM, "identifiers": [{"value": "Other", "source_refs": [REF]}]}]
        self.assertTrue(any("exactly once" in e for e in rd.decision_issues(p, [ITEM], SCOPES)))
        p = submission(); p["decisions"].append(decision())
        self.assertTrue(any("exactly once" in e for e in rd.decision_issues(p, [ITEM], SCOPES)))
        self.assertTrue(rd.identity_issues([ITEM, ITEM]))

    def test_all_source_scopes_must_be_covered(self):
        p = submission(); p["coverage"] = []
        self.assertTrue(rd.decision_issues(p, [ITEM], SCOPES))

    def test_partial_group_eligibility_keeps_the_exception_separate(self):
        other = copy.deepcopy(ITEM)
        other["identifiers"][0]["value"] = "HVS-10"
        excluded = decision()
        excluded.update(candidate_ids=[2], final_result="exclude", reason_code="reference_only")
        excluded["facts"]["substantive_work"]["value"] = "no"
        p = submission()
        p["additions"] = [other]
        p["decisions"].append(excluded)
        for scope in p["coverage"]:
            scope["candidate_ids"] = [1, 2]
        self.assertEqual(rd.decision_issues(p, [ITEM], SCOPES), [])
        projected = rd.to_roster(p, [ITEM])
        self.assertEqual(len(projected["object_contributions"]), 1)
        self.assertIn("HVS-10", projected["reviewed_exclusions"][0]["reason"])

    def test_compact_identity_binds_only_the_ranges_containing_that_identifier(self):
        unrelated = {**REF, "start_line": 1, "end_line": 1}
        item = {**INVENTORY_ITEM, "source_refs": [unrelated, REF]}
        numbered = rd.number_candidates([item], {"main.tex": manuscript_text()})
        self.assertEqual(numbered[0]["candidate_id"], 1)
        self.assertEqual(numbered[0]["identifiers"], ITEM["identifiers"])

    def test_archived_method_fingerprint_and_roster_schema_remain_readable(self):
        from stella.lit.extraction.method_config import HvsContributionMethodConfig, canonical_sha256
        from stella.schema_registry import require_schema
        payload = frozen_contribution_config().model_dump(mode="json", by_alias=True)
        payload["schema"]["version"] = 1
        payload.pop("ordered_roster")
        payload.pop("field_corrections")
        self.assertEqual(HvsContributionMethodConfig.model_validate(payload).method_fingerprint(),
                         canonical_sha256(payload))
        require_schema({"schema": {"name": "hvs_contribution_extraction.roster_final", "version": 1}},
                       "hvs_contribution_extraction.roster_final")

    def transport(self, responses):
        iterator = iter(responses)
        return RecordingTransport(lambda kw: fake_response(next(iterator), tool_name=tool_name_of(kw)))

    def test_inventory_then_decisions_and_diagnostic_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(tmp); run_dir = run_dir_for(workspace)
            config = frozen_contribution_config().model_copy(update={"ordered_roster": OrderedRosterPolicy()})
            transport = self.transport([INVENTORY, submission()])
            result = run_contribution_roster_stage(workspace, RUN_ID, ARXIV_ID, config=config,
                transport=transport, sleep=lambda _: None, run_dir=run_dir)
            self.assertEqual(result["status"], "roster_complete")
            self.assertEqual([tool_name_of(x) for x in transport.calls], ["submit_roster_inventory", "submit_roster_decisions"])
            self.assertEqual(result["object_contributions"][0]["contribution_type"], "follow_up")
            self.assertEqual(result["object_contributions"][0]["paper_boundness"]["status"], "bound")
            self.assertTrue((run_dir / "papers" / ARXIV_ID / "roster_coverage_audit.json").is_file())
            raw = json.loads((run_dir / "papers" / ARXIV_ID / "roster_inventory_physical-001-response.json").read_text())
            self.assertEqual(json.loads(raw["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]), INVENTORY)
            first_system = transport.calls[0]["messages"][0]["content"]
            self.assertNotIn("[hvs.contrib.follow_up]", first_system)
            self.assertIn("[hvs.contrib.follow_up]", transport.calls[1]["messages"][0]["content"])
            for call in transport.calls:
                self.assertNotIn(ARXIV_ID, json.dumps(call["messages"]))

    def test_unresolved_review_blocks_quantities_and_preserves_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(tmp); run_dir = run_dir_for(workspace)
            config = frozen_contribution_config().model_copy(update={"ordered_roster": OrderedRosterPolicy()})
            bad = decision(); bad.update(final_result="exclude", reason_code="reference_only")
            transport = self.transport([INVENTORY, submission(bad), submission(bad)])
            result = run_contribution_paper(workspace, RUN_ID, ARXIV_ID, config=config,
                transport=transport, sleep=lambda _: None, run_dir=run_dir, stop_after="roster")
            self.assertEqual(result["status"], "failed")
            self.assertEqual(len(transport.calls), 3)
            self.assertTrue((run_dir / "papers" / ARXIV_ID / "roster_review_attempt.json").is_file())
            self.assertFalse((run_dir / "papers" / ARXIV_ID / "object_quantities").exists())

    def test_one_review_can_repair_scientific_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(tmp); run_dir = run_dir_for(workspace)
            config = frozen_contribution_config().model_copy(update={"ordered_roster": OrderedRosterPolicy()})
            bad = decision(); bad.update(final_result="exclude", reason_code="reference_only")
            transport = self.transport([INVENTORY, submission(bad), submission()])
            result = run_contribution_roster_stage(workspace, RUN_ID, ARXIV_ID, config=config,
                transport=transport, sleep=lambda _: None, run_dir=run_dir)
            self.assertEqual(result["status"], "roster_complete")
            self.assertEqual(len(transport.calls), 3)

    def test_run_only_workflow_adapter_preserves_existing_canonical(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from stella.lit.extraction.production import freeze_method, load_frozen_execution
        from stella.lit.extraction.runner import run_paper, validate_paper_result
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(tmp)
            canonical = workspace / "literature" / ARXIV_ID / "literature_hvs_contributions.json"
            canonical.write_text("existing canonical sentinel")
            config = frozen_contribution_config().model_copy(update={"ordered_roster": OrderedRosterPolicy()})
            payload = {"run_id": "isolated-test", "papers": [ARXIV_ID], "phases": ["contributions"],
                       "contribution_output": "run_only", "contribution_stop_after": "roster",
                       "authorities": {"llm": True, "network": True},
                       "method": config.model_dump(mode="json", by_alias=True)}
            self.assertEqual(freeze_method(payload, root=workspace)["status"], "complete")
            changed = {**payload, "contribution_stop_after": "quantities"}
            with self.assertRaisesRegex(ValueError, "stop position"):
                load_frozen_execution(workspace, changed, ARXIV_ID)
            transport = self.transport([INVENTORY, submission()])
            with patch.dict(os.environ, {"STELLA_WORKER_RUN_ID": "isolated-test", "STELLA_WORKER_WORKFLOW_ID": "literature_pipeline"}), patch("stella.lit.extraction.runner.build_execution_transports", return_value=SimpleNamespace(
                    transport=transport, quantity_transport_factory=None, quantity_concurrency=1)):
                result = run_paper(payload, root=workspace, paper_id=ARXIV_ID)
            self.assertEqual(result["status"], "complete", result)
            self.assertEqual(validate_paper_result(payload, result, root=workspace), [])
            self.assertEqual(canonical.read_text(), "existing canonical sentinel")
            self.assertEqual(len(transport.calls), 2)
            self.assertEqual(result["detail"]["completed_through"], "roster")

    def test_format_and_transport_failures_are_bounded_and_preserved(self):
        import urllib.error
        for network in (False, True):
            with self.subTest(network=network), tempfile.TemporaryDirectory() as tmp:
                workspace = make_workspace(tmp); run_dir = run_dir_for(workspace)
                config = frozen_contribution_config().model_copy(update={"ordered_roster": OrderedRosterPolicy()})
                def answer(kw):
                    if network:
                        raise urllib.error.URLError("offline test failure")
                    return fake_response({}, tool_name=tool_name_of(kw))
                transport = RecordingTransport(answer)
                result = run_contribution_roster_stage(workspace, RUN_ID, ARXIV_ID, config=config,
                    transport=transport, sleep=lambda _: None, run_dir=run_dir)
                self.assertEqual(result["status"], "roster_failed")
                self.assertLessEqual(len(transport.calls), 3)
                attempt = json.loads((run_dir / "papers" / ARXIV_ID / "roster_inventory_attempt.json").read_text())
                self.assertTrue(attempt["failure"])
                self.assertTrue(attempt["attempts"])
                self.assertFalse((run_dir / "papers" / ARXIV_ID / "roster_decisions_attempt.json").exists())

    def test_combined_format_and_evidence_repairs_exhaust_the_shared_stage_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(tmp); run_dir = run_dir_for(workspace)
            config = frozen_contribution_config().model_copy(update={"ordered_roster": OrderedRosterPolicy()})
            bad_evidence = copy.deepcopy(INVENTORY)
            bad_evidence["candidates"][0]["source_refs"] = [{**REF, "start_line": 900, "end_line": 900}]
            transport = self.transport([{}, bad_evidence, {}])
            result = run_contribution_roster_stage(workspace, RUN_ID, ARXIV_ID, config=config,
                transport=transport, sleep=lambda _: None, run_dir=run_dir)
            self.assertEqual(result["status"], "roster_failed")
            self.assertEqual(len(transport.calls), 3)
            saved = json.loads((run_dir / "papers" / ARXIV_ID / "roster_inventory_attempt.json").read_text())
            self.assertEqual(saved["failure"]["status"], "request_budget_exhausted")
            self.assertEqual(len(list((run_dir / "papers" / ARXIV_ID).glob("roster_inventory_physical-*-response.json"))), 3)

    def test_roster_stop_cannot_publish_or_schedule_other_phases(self):
        with self.assertRaises(ValueError):
            LiteraturePipelineRequest(papers=[ARXIV_ID], contribution_stop_after="roster")
        with self.assertRaises(ValueError):
            LiteraturePipelineRequest(papers=[ARXIV_ID], contribution_output="run_only")
        request = LiteraturePipelineRequest(papers=[ARXIV_ID], phases=["contributions"],
            contribution_output="run_only", contribution_stop_after="roster")
        self.assertEqual(request.contribution_output, "run_only")
