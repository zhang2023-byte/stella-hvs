"""Generic submission integrity and concurrency, without real-paper answers."""
from collections import Counter
import json
import tempfile
import threading
import unittest
import urllib.error

from stella.lit.extraction import batched_roster as br
from stella.lit.extraction.method_config import BatchedRosterPolicy, HvsContributionMethodConfig
from stella.lit.extraction.paper_runner import run_contribution_paper
from stella.lit.extraction.roster_stage import run_contribution_roster_stage
from tests.hvs_contribution_fixtures import (
    make_workspace, frozen_contribution_config, fake_response, tool_name_of, RUN_ID, ARXIV_ID,
)


def ref(line):
    return {"path": "main.tex", "start_line": line, "end_line": line}


def inventory():
    return {"objects": [
        {"identifier": name, "range_notation": "", "source_refs": [ref(line)]}
        for name, line in [("HVS-9", 5), ("HVS-7", 4), ("J1234", 3)]
    ]}


def decision(cid):
    return {"candidate_id": cid, "identifiers": [{"value": {1: "HVS-9", 2: "HVS-7", 3: "J1234"}[cid], "source_refs": [ref({1: 5, 2: 4, 3: 3}[cid])]}], "final_result": "follow_up" if cid < 3 else "candidates_found",
            "contribution_summary": "Remeasures this object." if cid == 1 else
                "New spectroscopy; Galactic boundness was not assessed." if cid == 2 else "Selects a possible unbound candidate.",
            "source_refs": [ref({1: 5, 2: 4, 3: 3}[cid])],
            "paper_boundness": {"status": {1: "bound", 2: "not_assessed", 3: "possibly_unbound"}[cid],
                                "evidence": [ref({1: 5, 2: 4, 3: 3}[cid])]}}


def assigned(kwargs):
    return json.loads(kwargs["messages"][1]["content"].split("ASSIGNED CANDIDATE IDS\n")[1])


class BatchedRosterTests(unittest.TestCase):
    def test_addressed_inventory_repair_can_split_one_invalid_member(self):
        calls = Counter()
        def transport(**kw):
            name = tool_name_of(kw)
            calls[name] += 1
            if name == "submit_roster_inventory":
                if calls[name] == 1:
                    p = {"objects": [{"identifier": "combined nonexistent name", "source_refs": [ref(5)]}, inventory()["objects"][2]]}
                else:
                    p = {"repair_001": inventory()["objects"][:2]}
            else:
                p = {"decisions": [decision(cid) for cid in assigned(kw)]}
            return fake_response(p, tool_name=name)
        with tempfile.TemporaryDirectory() as tmp:
            result, _ = self.run_roster(make_workspace(tmp), transport, field_corrections=True)
            self.assertEqual(result["status"], "roster_complete", result)
            self.assertEqual(calls["submit_roster_inventory"], 2)

    def test_alias_verbatim_correction_maps_to_the_submitted_identifiers(self):
        counts = Counter()
        def transport(**kw):
            if tool_name_of(kw) == "submit_roster_inventory":
                p = inventory()
            else:
                cid = assigned(kw)[0]; counts[cid] += 1
                d = decision(cid)
                if cid == 1 and counts[cid] == 1:
                    d["identifiers"].append({"value": "HVS 9", "source_refs": [ref(5)]})
                p = {"decisions": [d]}
            return fake_response(p, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            result, _ = self.run_roster(make_workspace(tmp), transport)
            self.assertEqual(result["status"], "roster_complete", result)
            self.assertEqual(counts, {1: 2, 2: 1, 3: 1})

    def test_production_evidence_errors_repair_the_compact_decision_path(self):
        counts = Counter()
        def transport(**kw):
            if tool_name_of(kw) == "submit_roster_inventory":
                p = inventory()
            else:
                cid = assigned(kw)[0]; counts[cid] += 1
                d = decision(cid)
                if cid == 1 and counts[cid] == 1:
                    d["identifiers"].append(d["identifiers"][0])
                p = {"decisions": [d]}
            return fake_response(p, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            result, _ = self.run_roster(make_workspace(tmp), transport)
            self.assertEqual(result["status"], "roster_complete", result)
            self.assertEqual(counts, {1: 2, 2: 1, 3: 1})

    def test_alias_collision_across_batches_is_detected_at_assembly(self):
        def transport(**kw):
            if tool_name_of(kw) == "submit_roster_inventory":
                p = inventory()
            else:
                ds = [decision(cid) for cid in assigned(kw)]
                for d in ds:
                    if d["candidate_id"] == 3:
                        d["identifiers"].append({"value": "HVS-9", "source_refs": [ref(5)]})
                p = {"decisions": ds}
            return fake_response(p, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            result, directory = self.run_roster(make_workspace(tmp), transport)
            self.assertEqual(result["status"], "roster_failed")
            audit = json.loads((directory / "roster_batch_results.json").read_text())
            self.assertEqual(audit["failed_batch_ids"], [])
            self.assertTrue(audit["assembly_issues"])
            self.assertEqual(len(audit["decisions"]), 3)

    def test_inventory_collision_uses_existing_bounded_repair_without_automatic_merge(self):
        inventory_calls = 0
        def transport(**kw):
            nonlocal inventory_calls
            if tool_name_of(kw) == "submit_roster_inventory":
                inventory_calls += 1
                p = inventory()
                if inventory_calls == 1:
                    p["objects"].append(p["objects"][0])
            else:
                p = {"decisions": [decision(cid) for cid in assigned(kw)]}
            return fake_response(p, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            result, directory = self.run_roster(make_workspace(tmp), transport)
            self.assertEqual(result["status"], "roster_complete", result)
            self.assertEqual(inventory_calls, 2)
            first = json.loads((directory / "roster_batch_inventory_physical-001-response.json").read_text())
            original = json.loads(first["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
            self.assertEqual(len(original["objects"]), 4)
            plan = json.loads((directory / "roster_batch_plan.json").read_text())
            self.assertEqual(len(plan["candidates"]), 3)

    def test_compact_roster_projects_into_existing_quantity_and_document_pipeline(self):
        from tests.hvs_contribution_fixtures import (
            make_measurement_workspace, MEASUREMENT_ROSTER_SUBMISSION, MEASUREMENT_SUBMISSION,
            MEASUREMENT_ARXIV_ID,
        )
        from stella.lit.extraction.run import run_local_contribution_extraction
        from stella.lit.extraction.schema_check import validate_contribution_document_file
        from pathlib import Path
        obj = MEASUREMENT_ROSTER_SUBMISSION["object_contributions"][0]
        def transport(**kw):
            name = tool_name_of(kw)
            if name == "submit_roster_inventory":
                p = {"objects": [{"identifier": obj["identifiers"][0]["value"],
                    "range_notation": "", "source_refs": obj["identifiers"][0]["source_refs"]}]}
            elif name == "submit_roster_decisions":
                p = {"decisions": [{"candidate_id": 1, "identifiers": obj["identifiers"], "final_result": obj["contribution_type"],
                    "contribution_summary": obj["contribution_summary"], "source_refs": obj["contribution_evidence"],
                    "paper_boundness": obj["paper_boundness"]}]}
            else:
                p = MEASUREMENT_SUBMISSION
            return fake_response(p, tool_name=name)
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_measurement_workspace(tmp)
            config = frozen_contribution_config().model_copy(update={"ordered_roster": BatchedRosterPolicy()})
            result = run_local_contribution_extraction(workspace, [MEASUREMENT_ARXIV_ID], config=config,
                transport=transport, run_id="batch-quantity-test", sleep=lambda _: None)
            self.assertEqual(result["status"], "complete", result)
            doc = validate_contribution_document_file(Path(result["papers"][MEASUREMENT_ARXIV_ID]["canonical_path"]))
            self.assertEqual(len(doc.object_contributions), 1)
            self.assertEqual(len(doc.object_contributions[0].quantities[0].values), 4)

    def test_batched_run_only_adapter_keeps_canonical_and_stops_before_quantities(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from stella.lit.extraction.production import freeze_method
        from stella.lit.extraction.runner import run_paper, validate_paper_result
        def transport(**kw):
            p = inventory() if tool_name_of(kw) == "submit_roster_inventory" else {
                "decisions": [decision(cid) for cid in assigned(kw)]}
            return fake_response(p, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(tmp)
            canonical = workspace / "literature" / ARXIV_ID / "literature_hvs_contributions.json"
            canonical.write_text("canonical sentinel")
            config = frozen_contribution_config().model_copy(update={"ordered_roster": BatchedRosterPolicy()})
            payload = {"run_id": "batched-isolated-test", "papers": [ARXIV_ID], "phases": ["contributions"],
                       "contribution_output": "run_only", "contribution_stop_after": "roster",
                       "authorities": {"llm": True, "network": True},
                       "method": config.model_dump(mode="json", by_alias=True)}
            self.assertEqual(freeze_method(payload, root=workspace)["status"], "complete")
            with patch.dict(os.environ, {"STELLA_WORKER_RUN_ID": payload["run_id"],
                    "STELLA_WORKER_WORKFLOW_ID": "literature_pipeline"}), patch(
                    "stella.lit.extraction.runner.build_execution_transports", return_value=SimpleNamespace(
                        transport=transport, quantity_transport_factory=None, quantity_concurrency=1)):
                result = run_paper(payload, root=workspace, paper_id=ARXIV_ID)
            self.assertEqual(result["status"], "complete", result)
            self.assertEqual(validate_paper_result(payload, result, root=workspace), [])
            self.assertEqual(canonical.read_text(), "canonical sentinel")
            self.assertEqual(result["detail"]["completed_through"], "roster")

    def test_existing_range_expansion_is_preserved(self):
        def transport(**kw):
            if tool_name_of(kw) == "submit_roster_inventory":
                p = {"objects": [{"identifier": "", "range_notation": "J10-13",
                                     "source_refs": [ref(11)]}]}
            else:
                d = decision(3)
                d.update(candidate_id=1, identifiers=[], source_refs=[ref(11)],
                         paper_boundness={"status": "possibly_unbound", "evidence": [ref(11)]})
                p = {"decisions": [d]}
            return fake_response(p, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            result, _ = self.run_roster(make_workspace(tmp), transport)
            self.assertEqual(result["status"], "roster_complete", result)
            self.assertEqual(len(result["object_contributions"]), 4)

    def run_roster(self, workspace, transport, **policy):
        config = frozen_contribution_config().model_copy(update={
            "field_corrections": policy.pop("field_corrections", False),
            "ordered_roster": BatchedRosterPolicy(batch_size=1, max_workers=2, **policy)})
        run_dir = workspace / "runs" / "hvs-contribution-extraction" / RUN_ID
        result = run_contribution_roster_stage(workspace, RUN_ID, ARXIV_ID, config=config,
            transport=transport, sleep=lambda _: None, run_dir=run_dir)
        return result, run_dir / "papers" / ARXIV_ID

    def test_parallel_calls_share_prefix_and_merge_in_inventory_order(self):
        barrier = threading.Barrier(2)
        second_finished = threading.Event()
        calls, finished = [], []
        lock = threading.Lock()
        active = peak = 0
        def transport(**kw):
            nonlocal active, peak
            if tool_name_of(kw) == "submit_roster_inventory":
                return fake_response(inventory(), tool_name=tool_name_of(kw))
            cid = assigned(kw)[0]
            with lock:
                calls.append(kw); active += 1; peak = max(peak, active)
            if cid in (1, 2):
                barrier.wait(timeout=5)
                if cid == 1:
                    self.assertTrue(second_finished.wait(timeout=5))
                else:
                    second_finished.set()
            with lock:
                finished.append(cid); active -= 1
            return fake_response({"decisions": [decision(cid)]}, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            result, directory = self.run_roster(make_workspace(tmp), transport)
            self.assertEqual(result["status"], "roster_complete", result)
            self.assertEqual(peak, 2)
            self.assertLess(finished.index(2), finished.index(1))
            audit = json.loads((directory / "roster_batch_results.json").read_text())
            self.assertEqual([d["candidate_id"] for d in audit["decisions"]], [1, 2, 3])
            prefixes = {kw["messages"][1]["content"].split("ASSIGNED CANDIDATE IDS\n")[0] for kw in calls}
            self.assertEqual(len(prefixes), 1)
            for kw in calls:
                self.assertNotIn("PREVIOUS SUBMISSION", json.dumps(kw["messages"]))
                self.assertNotIn("See source coverage records", json.dumps(kw["messages"]))
                self.assertNotIn("facts", kw["extra_body"]["tools"][0]["function"]["parameters"]["properties"])
            self.assertEqual(len(list(directory.glob("roster_batch-*-response.json"))), 3)
            hashes = {json.loads(p.read_text())["provenance"]["submission_schema_sha256"]
                      for p in directory.glob("roster_batch-*_attempt.json")}
            self.assertEqual(len(hashes), 1)

    def test_bad_membership_repairs_only_the_affected_batch(self):
        counts = Counter()
        def transport(**kw):
            if tool_name_of(kw) == "submit_roster_inventory":
                return fake_response(inventory(), tool_name=tool_name_of(kw))
            cid = assigned(kw)[0]; counts[cid] += 1
            payload = {"decisions": [] if cid == 2 and counts[cid] == 1 else [decision(cid)]}
            return fake_response(payload, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            result, directory = self.run_roster(make_workspace(tmp), transport)
            self.assertEqual(result["status"], "roster_complete", result)
            self.assertEqual(counts, {1: 1, 2: 2, 3: 1})
            self.assertFalse((directory / "roster_review_attempt.json").exists())

    def test_unresolved_is_preserved_without_scientific_repair_and_blocks_quantities(self):
        calls = []
        def transport(**kw):
            calls.append(tool_name_of(kw))
            if tool_name_of(kw) == "submit_roster_inventory":
                return fake_response(inventory(), tool_name=tool_name_of(kw))
            ds = [decision(cid) for cid in assigned(kw)]
            for d in ds:
                if d["candidate_id"] == 2:
                    d.update(final_result="unresolved", paper_boundness=None)
            return fake_response({"decisions": ds}, tool_name=tool_name_of(kw))
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(tmp)
            config = frozen_contribution_config().model_copy(update={"ordered_roster": BatchedRosterPolicy()})
            run_dir = workspace / "runs" / "hvs-contribution-extraction" / RUN_ID
            result = run_contribution_paper(workspace, RUN_ID, ARXIV_ID, config=config,
                transport=transport, sleep=lambda _: None, run_dir=run_dir)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(calls, ["submit_roster_inventory", "submit_roster_decisions"])
            audit = json.loads((run_dir / "papers" / ARXIV_ID / "roster_batch_results.json").read_text())
            self.assertEqual(audit["unresolved_ids"], [2])
            self.assertEqual(len(audit["decisions"]), 3)
            self.assertFalse((run_dir / "papers" / ARXIV_ID / "object_quantities").exists())

    def test_network_and_format_failure_preserve_siblings_and_budgets(self):
        for network in (False, True):
            counts = Counter()
            def transport(**kw):
                if tool_name_of(kw) == "submit_roster_inventory":
                    return fake_response(inventory(), tool_name=tool_name_of(kw))
                cid = assigned(kw)[0]; counts[cid] += 1
                if cid == 2:
                    if network:
                        raise urllib.error.URLError("offline test")
                    return fake_response({}, tool_name=tool_name_of(kw))
                return fake_response({"decisions": [decision(cid)]}, tool_name=tool_name_of(kw))
            with self.subTest(network=network), tempfile.TemporaryDirectory() as tmp:
                result, directory = self.run_roster(make_workspace(tmp), transport)
                self.assertEqual(result["status"], "roster_failed")
                self.assertLessEqual(counts[2], 3)
                self.assertEqual((counts[1], counts[3]), (1, 1))
                audit = json.loads((directory / "roster_batch_results.json").read_text())
                self.assertEqual(audit["failed_batch_ids"], [2])
                self.assertEqual([d["candidate_id"] for d in audit["decisions"]], [1, 3])

    def test_generic_duplicate_and_unknown_ids_are_invalid(self):
        from types import SimpleNamespace
        stage = SimpleNamespace(file_line_counts={"main.tex": 12}, cleaned_texts={"main.tex": "\n" * 12}, original_texts={"main.tex": "\n" * 12},
                                validate=lambda p: [])
        for ids in ([1, 1], [1, 3], []):
            payload = {"decisions": [decision(cid) for cid in ids]}
            self.assertTrue(any(i.code == "batch_membership" for i in br.batch_issues(payload, stage, [{"identifiers": [], "range_notation": ""}]*3, [1, 2])))

    def test_legacy_v2_fingerprint_is_unchanged_and_new_policy_requires_v3(self):
        from stella.lit.extraction.hashing import canonical_sha256
        from stella.lit.extraction.method_config import OrderedRosterPolicy
        payload = frozen_contribution_config().model_dump(mode="json", by_alias=True)
        payload["schema"]["version"] = 2
        payload.pop("field_corrections", None)
        payload["ordered_roster"] = OrderedRosterPolicy().model_dump(mode="json")
        self.assertEqual(HvsContributionMethodConfig.model_validate(payload).method_fingerprint(), canonical_sha256(payload))
        payload["ordered_roster"] = BatchedRosterPolicy().model_dump(mode="json")
        with self.assertRaisesRegex(ValueError, "v3"):
            HvsContributionMethodConfig.model_validate(payload)
        for key in ("batch_size", "max_workers"):
            with self.assertRaises(ValueError):
                BatchedRosterPolicy(**{key: 0})
