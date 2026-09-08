"""Synthetic CLI workflow coverage for preparation and sequential approved saves."""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stella.benchmark.hvs_contribution_gold_form import save_draft, validate_annotation, validate_draft_gate
from stella.benchmark.hvs_contribution_gold import contribution_gold_json_document, validate_contribution_gold_annotation
from pydantic import ValidationError
from stella.benchmark.contribution_gold_revision import contribution_approved_payload_sha256
from stella.workflows import Authorities, GoldAnnotationRequest
from stella.workflow_runtime import run_workflow, plan_workflow
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload

PAPER = "2601.00001"
EXPERT = "expert-a"


class GoldSaveContextWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "private"
        self.gold = self.repo / "gold"
        self.work = self.repo / "migration-work"
        self.gold.mkdir(parents=True)
        self.work.mkdir()
        (self.repo / ".gitignore").write_text("migration-work/\n")
        for args in (("init", "-q"), ("add", ".gitignore"), ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "synthetic")):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)
        self.env = {"STELLA_GOLD_DIR": str(self.gold), "STELLA_GOLD_WORK_DIR": str(self.work)}
        self.patch = patch.dict("os.environ", self.env)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.draft = fictional_annotation_payload(version=4)
        save_draft(self.draft, self.work)

    def run_action(self, action, *, execute=True, **kwargs):
        request = GoldAnnotationRequest(
            expert=EXPERT, papers=[PAPER], action=action,
            authorities=Authorities(execute=execute, gold_private=True, supersede=True), **kwargs,
        )
        if not execute:
            return plan_workflow(root=Path(__file__).resolve().parents[2], workflow_id="gold_annotation", request=request)
        return run_workflow(root=self.root, workflow_id="gold_annotation", request=request, env_extra=self.env)

    def detail(self, result):
        # Runtime keeps each value-free operation result under the paper or workflow phase.
        entries = []
        for path in Path(result["run_dir"]).rglob("*.json"):
            try:
                item = json.loads(path.read_text())
            except ValueError:
                continue
            def visit(value):
                if isinstance(value, dict):
                    if isinstance(value.get("detail"), dict):
                        entries.append(value["detail"])
                    for child in value.values():
                        visit(child)
                elif isinstance(value, list):
                    for child in value:
                        visit(child)
            visit(item)
        return entries

    def prepare(self):
        result = self.run_action("prepare_save_context")
        self.assertEqual(result["status"], "complete", result)
        return next(item["save_context_id"] for item in self.detail(result) if "save_context_id" in item)

    def test_plan_does_not_create_private_context(self):
        result = self.run_action("prepare_save_context", execute=False)
        self.assertEqual(result["status"], "planned")
        self.assertFalse((self.work / ".save-contexts").exists())

    def test_two_saves_and_exact_retry_use_one_private_baseline(self):
        context = self.prepare()
        pin = contribution_approved_payload_sha256(self.draft)
        kwargs = dict(save_context_id=context, save_attempt_id="first", approved_payload_sha256=pin, expert_approved=True, retain_migration_work=True)
        first = self.run_action("save", **kwargs)
        self.assertEqual(first["status"], "complete", first)
        saved = next(item["save"] for item in self.detail(first) if "save" in item)
        retry = self.run_action("save", **kwargs)
        self.assertEqual(retry["status"], "complete", retry)
        changed = copy.deepcopy(self.draft)
        changed["guideline_version"] = "synthetic-revision"
        save_draft(changed, self.work)
        stale = self.run_action("save", **kwargs)
        self.assertEqual(stale["status"], "failed")
        second = self.run_action("save", save_context_id=context, save_attempt_id="second", approved_payload_sha256=contribution_approved_payload_sha256(changed), expected_current_sha256=saved["replacement_sha256"], expert_approved=True, retain_migration_work=True)
        self.assertEqual(second["status"], "complete", second)
        output = json.loads((self.gold / PAPER / f"annotation_{EXPERT}.json").read_text())
        self.assertEqual(output["guideline_version"], "synthetic-revision")

    def test_preparation_is_not_save_approval(self):
        context = self.prepare()
        result = self.run_action("save", save_context_id=context, save_attempt_id="unapproved", approved_payload_sha256=contribution_approved_payload_sha256(self.draft), retain_migration_work=True)
        self.assertEqual(result["status"], "failed")
        self.assertFalse((self.gold / PAPER).exists())

    def test_explicit_adoption_preserves_existing_approved_starting_bytes(self):
        path = self.gold / PAPER / f"annotation_{EXPERT}.json"
        path.parent.mkdir()
        previous = contribution_gold_json_document(validate_contribution_gold_annotation(fictional_annotation_payload(version=3)))
        raw = (json.dumps(previous, indent=3) + "\n").encode()
        path.write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        blocked = self.run_action("prepare_save_context", approved_baseline_sha256={PAPER: digest})
        self.assertEqual(blocked["status"], "failed")
        prepared = self.run_action("prepare_save_context", approved_baseline_sha256={PAPER: digest}, expert_approved=True)
        self.assertEqual(prepared["status"], "complete", prepared)
        self.assertEqual(path.read_bytes(), raw)
        handle = next(item["save_context_id"] for item in self.detail(prepared) if "save_context_id" in item)
        saved = self.run_action("save", save_context_id=handle, save_attempt_id="new-v4", approved_payload_sha256=contribution_approved_payload_sha256(self.draft), expected_current_sha256=digest, expert_approved=True, retain_migration_work=True)
        self.assertEqual(saved["status"], "complete", saved)
        self.assertEqual(json.loads(path.read_text())["schema"]["version"], 4)

    def test_phase_override_cannot_broadcast_context_approval(self):
        for changes in ({}, {"save_attempt_id": "a", "approved_payload_sha256": "0" * 64}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                GoldAnnotationRequest(expert=EXPERT, papers=[PAPER, "2601.00002"], action="queue", phases=["save"], save_context_id="a" * 32, **changes)

    def test_validate_receipt_rechecks_approval_digest(self):
        payload = {"expert": EXPERT, "papers": [PAPER], "action": "validate", "authorities": {"gold_private": True}}
        result = validate_annotation(payload, root=self.root, paper_id=PAPER)
        self.assertEqual(result["status"], "complete")
        result["paper_id"] = PAPER
        self.assertEqual(validate_draft_gate(payload, result, root=self.root), [])
        result["detail"]["approved_payload_sha256"] = "0" * 64
        self.assertTrue(validate_draft_gate(payload, result, root=self.root))

    def test_explicit_recovery_without_pending_save_is_readable(self):
        context = self.prepare()
        result = self.run_action("recover_save_context", save_context_id=context)
        self.assertEqual(result["status"], "complete", result)
        self.assertFalse((self.gold / PAPER).exists())
