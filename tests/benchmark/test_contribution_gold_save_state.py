"""Synthetic Git-only tests for explicitly approved, uncommitted Gold saves."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stella.benchmark import contribution_gold_revision as revision
from stella.benchmark import contribution_gold_save_state as state
from stella.benchmark.hvs_contribution_gold import contribution_gold_json_document, validate_contribution_gold_annotation
from stella.benchmark.hvs_contribution_gold_form import save_draft
from stella.schema_registry import schema_ref
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload


PAPER = "2601.00001"
EXPERT = "expert-a"


class ContributionGoldSaveStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name) / "private"
        self.gold = self.repo / "gold"
        self.work = self.repo / "migration-work"
        self.gold.mkdir(parents=True)
        self.work.mkdir()
        (self.repo / ".gitignore").write_text("migration-work/\n")
        self.git("init", "-q")
        self.git("add", ".gitignore")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.active = self.gold / PAPER / f"annotation_{EXPERT}.json"
        self.draft = fictional_annotation_payload(version=schema_ref("benchmark.hvs_contribution_annotation")["version"])
        save_draft(self.draft, self.work)

    def git(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(["git", "-C", str(self.repo), *arguments], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def commit(self) -> None:
        self.git("-c", "user.name=Test User", "-c", "user.email=test@example.invalid", "commit", "-qm", "synthetic base")

    def prepare(self) -> dict:
        return state.prepare_save_context(gold_dir=self.gold, work_dir=self.work, targets=[(PAPER, EXPERT)], gold_private=True)

    def baseline(self) -> None:
        old = fictional_annotation_payload(version=2)
        document = contribution_gold_json_document(validate_contribution_gold_annotation(old))
        self.active.parent.mkdir(parents=True, exist_ok=True)
        self.active.write_text(json.dumps(document, indent=2) + "\n")
        self.git("add", "gold")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").stdout.strip()

    def args(self, context: dict, **updates) -> dict:
        arguments = dict(
            gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"],
            paper_id=PAPER, annotator=EXPERT, draft=self.draft,
            approved_payload_sha256=revision.contribution_approved_payload_sha256(self.draft),
            expected_current_sha256=context["targets"][f"{PAPER}/{EXPERT}"]["sha256"],
            expert_approved=True, gold_private=True, supersede=True, save_attempt_id="attempt-1",
        )
        arguments.update(updates)
        return arguments

    def save(self, context: dict, **updates) -> dict:
        return revision.save_contribution_annotation(**self.args(context, **updates))

    def changed_draft(self) -> dict:
        draft = copy.deepcopy(self.draft)
        draft["guideline_version"] += "-revision"
        save_draft(draft, self.work)
        return draft

    def test_create_then_revise_before_single_commit(self) -> None:
        context = self.prepare()
        first = self.save(context, supersede=False)
        first_bytes = self.active.read_bytes()
        draft = self.changed_draft()
        second = self.save(context, draft=draft, approved_payload_sha256=revision.contribution_approved_payload_sha256(draft), expected_current_sha256=first["replacement_sha256"], save_attempt_id="attempt-2")
        self.assertEqual(second["receipt"]["sequence"], 2)
        self.assertEqual(second["receipt"]["parent_receipt_sha256"], first["receipt"]["record_sha256"])
        self.assertNotEqual(self.active.read_bytes(), first_bytes)
        self.assertEqual(self.git("rev-parse", "HEAD").stdout.strip(), self.base)
        context, directory = state.load_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"])
        ledger, target = state.target_state(context, directory, PAPER, EXPERT)
        self.assertEqual(state.preserved_bytes(target, first["replacement_sha256"]), first_bytes)
        self.assertEqual(state.verify_chain(context, ledger, target), second["replacement_sha256"])
        self.assertEqual(second["receipt"]["approved_by"], EXPERT)
        self.assertEqual(second["receipt"]["source_schema"], self.draft["schema"])

    def test_committed_base_then_two_uncommitted_revisions(self) -> None:
        self.baseline()
        old = self.active.read_bytes()
        context = self.prepare()
        first = self.save(context)
        draft = self.changed_draft()
        self.save(context, draft=draft, approved_payload_sha256=revision.contribution_approved_payload_sha256(draft), expected_current_sha256=first["replacement_sha256"], save_attempt_id="attempt-2")
        self.assertEqual(self.git("show", f"HEAD:gold/{PAPER}/annotation_{EXPERT}.json").stdout.encode(), old)

    def test_no_receipt_dirty_or_untracked_canonical_cannot_be_adopted(self) -> None:
        self.active.parent.mkdir()
        self.active.write_text("untrusted bytes")
        with self.assertRaisesRegex(ValueError, "no trusted"):
            self.prepare()
        self.active.unlink()
        self.baseline()
        self.active.write_text("untrusted bytes")
        with self.assertRaisesRegex(ValueError, "match private Git HEAD"):
            self.prepare()

    def adopted_v3_bytes(self) -> bytes:
        payload = fictional_annotation_payload(version=3)
        payload["guideline_version"] = "currently-approved-starting-version"
        document = contribution_gold_json_document(validate_contribution_gold_annotation(payload))
        self.active.parent.mkdir(parents=True, exist_ok=True)
        # Deliberately retain noncanonical whitespace: adoption preserves bytes.
        raw = (json.dumps(document, indent=4) + "\n\n").encode()
        self.active.write_bytes(raw)
        return raw

    def adopt(self, **updates) -> dict:
        arguments = dict(gold_dir=self.gold, work_dir=self.work, targets=[(PAPER, EXPERT)], gold_private=True,
            approved_baseline_sha256={f"{PAPER}/{EXPERT}": state.digest_bytes(self.active.read_bytes())}, expert_approved=True)
        arguments.update(updates)
        return state.prepare_save_context(**arguments)

    def test_adopt_dirty_readable_baseline_preserves_git_and_requires_new_save_approval(self) -> None:
        self.baseline()
        git_sha = state.digest_bytes(self.active.read_bytes())
        raw = self.adopted_v3_bytes()
        context = self.adopt()
        target = context["targets"][f"{PAPER}/{EXPERT}"]
        self.assertEqual(target["baseline_kind"], "expert_adopted")
        self.assertEqual(target["original_git_sha256"], git_sha)
        self.assertEqual(target["source_schema"]["version"], 3)
        self.assertEqual(target["adoption_scope"], "current_starting_state")
        self.assertEqual(target["adopted_by"], EXPERT)
        self.assertEqual(self.active.read_bytes(), raw)
        self.assertEqual(self.git("rev-parse", "HEAD").stdout.strip(), self.base)
        self.assertEqual(self.git("diff", "--cached", "--name-only").stdout, "")
        _, directory = state.load_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"])
        ledger, target_dir = state.target_state(context, directory, PAPER, EXPERT)
        self.assertEqual(ledger["receipts"], [])
        self.assertFalse((target_dir / "state.json").exists())
        self.assertEqual(state.preserved_bytes(target_dir, target["sha256"]), raw)
        for updates in ({"expert_approved": False}, {"approved_payload_sha256": target["sha256"]}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.save(context, **updates)
        result = self.save(context)
        self.assertEqual(result["receipt"]["sequence"], 1)
        self.assertIsNone(result["receipt"]["parent_receipt_sha256"])
        self.assertEqual(result["previous_sha256"], state.digest_bytes(raw))
        self.assertEqual(self.receipt_gate(context, result), [])

    def test_adopt_untracked_baseline_records_absent_original_git_blob(self) -> None:
        raw = self.adopted_v3_bytes()
        context = self.adopt()
        target = context["targets"][f"{PAPER}/{EXPERT}"]
        self.assertIsNone(target["original_git_sha256"])
        self.assertEqual(target["sha256"], state.digest_bytes(raw))
        self.assertEqual(self.active.read_bytes(), raw)
        with self.assertRaisesRegex(ValueError, "supersede"):
            self.save(context, supersede=False)
        result = self.save(context)
        self.assertEqual(self.receipt_gate(context, result), [])

    def test_adoption_requires_approval_exact_mapping_and_exact_sha(self) -> None:
        self.adopted_v3_bytes()
        key = f"{PAPER}/{EXPERT}"
        for updates in ({"expert_approved": False}, {"approved_baseline_sha256": {key: "a" * 64}},
            {"approved_baseline_sha256": {key: state.digest_bytes(self.active.read_bytes()), "2601.00002/expert-a": "b" * 64}}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.adopt(**updates)
        self.active.unlink()
        for current_state in ("absent", "clean"):
            if current_state == "clean":
                self.baseline()
            with self.subTest(current_state=current_state), self.assertRaisesRegex(ValueError, "exactly cover"):
                state.prepare_save_context(gold_dir=self.gold, work_dir=self.work, targets=[(PAPER, EXPERT)], gold_private=True,
                    approved_baseline_sha256={key: "a" * 64}, expert_approved=True)

    def test_adoption_rejects_malformed_canary_identity_yaml_and_symlink(self) -> None:
        for invalid in ("malformed", "canary", "identity", "yaml", "symlink"):
            with self.subTest(invalid=invalid):
                self.active.unlink(missing_ok=True)
                self.active.with_suffix(".yaml").unlink(missing_ok=True)
                raw = self.adopted_v3_bytes()
                if invalid == "malformed":
                    self.active.write_bytes(b"malformed JSON")
                elif invalid in ("canary", "identity"):
                    value = json.loads(raw)
                    value["canary" if invalid == "canary" else "annotator"] = "incorrect"
                    self.active.write_text(json.dumps(value))
                elif invalid == "yaml":
                    self.active.with_suffix(".yaml").write_text("unresolved legacy twin")
                else:
                    target = self.repo / "linked-gold.json"
                    target.write_bytes(raw)
                    self.active.unlink()
                    self.active.symlink_to(target)
                with self.assertRaises(ValueError):
                    self.adopt()

    def test_adoption_detects_sha_drift_while_preparing(self) -> None:
        self.adopted_v3_bytes()
        real = state.read_active
        calls = 0
        def drift_on_second_read(path):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.active.write_bytes(b"outside change during preparation")
            return real(path)
        with patch.object(state, "read_active", side_effect=drift_on_second_read):
            with self.assertRaisesRegex(ValueError, "drifted"):
                self.adopt()
        self.assertEqual(self.active.read_bytes(), b"outside change during preparation")

    def test_receipt_gate_rechecks_retained_adopted_baseline_bytes(self) -> None:
        self.adopted_v3_bytes()
        context = self.adopt()
        result = self.save(context)
        _, directory = state.load_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"])
        ledger, target_dir = state.target_state(context, directory, PAPER, EXPERT)
        previous = context["targets"][ledger["target"]]["sha256"]
        (target_dir / "objects" / f"{previous}.json").write_bytes(b"corrupt adopted bytes")
        self.assertTrue(self.receipt_gate(context, result))
        with self.assertRaisesRegex(ValueError, "corrupt"):
            self.save(context)

    def test_authority_and_approval_fail_before_state_or_canonical_writes(self) -> None:
        context = self.prepare()
        for updates in ({"gold_private": False}, {"expert_approved": False}, {"approved_payload_sha256": "f" * 64}, {"approved_by": "other"}, {"retain_migration_work": False}, {"expected_current_sha256": "a" * 64}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.save(context, **updates)
            self.assertFalse(self.active.exists())
        with self.assertRaisesRegex(ValueError, "gold_private"):
            state.prepare_save_context(gold_dir=self.gold, work_dir=self.work, targets=[(PAPER, EXPERT)])

    def test_second_save_requires_fresh_approval_hash_and_expected_predecessor(self) -> None:
        context = self.prepare()
        first = self.save(context)
        before = self.active.read_bytes()
        draft = self.changed_draft()
        for updates in ({"expert_approved": False}, {"approved_payload_sha256": first["receipt"]["approved_payload_sha256"]}, {"expected_current_sha256": None}, {"supersede": False}):
            arguments = self.args(context, draft=draft, approved_payload_sha256=revision.contribution_approved_payload_sha256(draft), expected_current_sha256=first["replacement_sha256"], save_attempt_id="attempt-2")
            arguments.update(updates)
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                revision.save_contribution_annotation(**arguments)
            self.assertEqual(self.active.read_bytes(), before)

    def test_unknown_context_receipt_input_and_other_expert_rejected(self) -> None:
        context = self.prepare()
        for updates in ({"context_id": "a" * 32}, {"context_id": "../forged"}, {"annotator": "other"}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.save(context, **updates)
        with self.assertRaises(TypeError):
            self.save(context, receipt={"status": "approved"})
        self.assertFalse(self.active.exists())

    def test_idempotency_preserves_bytes_receipt_and_time(self) -> None:
        context = self.prepare()
        first = self.save(context)
        before = self.active.read_bytes()
        second = self.save(context)
        self.assertTrue(second["idempotent"])
        self.assertEqual(second["receipt"], first["receipt"])
        self.assertEqual(self.active.read_bytes(), before)
        draft = self.changed_draft()
        with self.assertRaisesRegex(ValueError, "attempt ID"):
            self.save(context, draft=draft, approved_payload_sha256=revision.contribution_approved_payload_sha256(draft))

    def test_old_attempt_retry_reports_current_successor_without_overwriting(self) -> None:
        context = self.prepare()
        first = self.save(context)
        draft = self.changed_draft()
        second = self.save(context, draft=draft, approved_payload_sha256=revision.contribution_approved_payload_sha256(draft), expected_current_sha256=first["replacement_sha256"], save_attempt_id="attempt-2")
        retry = self.save(context)
        self.assertFalse(retry["is_current"])
        self.assertEqual(retry["current_sha256"], second["replacement_sha256"])

    def receipt_gate(self, context: dict, summary: dict, **updates) -> list[str]:
        arguments = dict(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"],
            paper_id=PAPER, annotator=EXPERT, summary=summary,
            approved_payload_sha256=revision.contribution_approved_payload_sha256(self.draft),
            expected_current_sha256=context["targets"][f"{PAPER}/{EXPERT}"]["sha256"],
            save_attempt_id="attempt-1", gold_private=True)
        arguments.update(updates)
        return revision.validate_context_save_receipt(**arguments)

    def test_receipt_gate_is_read_only_and_accepts_old_success_with_new_successor(self) -> None:
        context = self.prepare()
        first = self.save(context)
        first.pop("lint_warnings")
        draft = self.changed_draft()
        self.save(context, draft=draft, approved_payload_sha256=revision.contribution_approved_payload_sha256(draft), expected_current_sha256=first["replacement_sha256"], save_attempt_id="attempt-2")
        snapshot = {p: p.read_bytes() for p in self.work.rglob("*") if p.is_file()}
        self.assertEqual(self.receipt_gate(context, first), [])
        self.assertEqual(snapshot, {p: p.read_bytes() for p in self.work.rglob("*") if p.is_file()})
        self.assertTrue(self.receipt_gate(context, first, context_id="a" * 32))
        self.assertEqual(snapshot, {p: p.read_bytes() for p in self.work.rglob("*") if p.is_file()})

    def test_receipt_gate_rejects_wrong_approval_output_and_drift(self) -> None:
        context = self.prepare()
        first = self.save(context)
        self.assertTrue(self.receipt_gate(context, first, approved_payload_sha256="a" * 64))
        self.assertTrue(self.receipt_gate(context, first, gold_private=False))
        false = copy.deepcopy(first)
        false["receipt"]["approved_by"] = "unapproved"
        self.assertTrue(self.receipt_gate(context, false))
        self.active.write_bytes(b"outside edit")
        self.assertTrue(self.receipt_gate(context, first))

    def test_receipt_gate_checks_idempotent_current_fields_against_latest_receipt(self) -> None:
        context = self.prepare()
        first = self.save(context)
        current_retry = self.save(context)
        self.assertEqual(self.receipt_gate(context, current_retry), [])
        draft = self.changed_draft()
        self.save(context, draft=draft, approved_payload_sha256=revision.contribution_approved_payload_sha256(draft),
            expected_current_sha256=first["replacement_sha256"], save_attempt_id="attempt-2")
        old_retry = self.save(context)
        self.assertFalse(old_retry["is_current"])
        self.assertEqual(self.receipt_gate(context, old_retry), [])
        for changes in ({"is_current": True}, {"current_sha256": first["replacement_sha256"]},
            {"is_current": True, "current_sha256": first["replacement_sha256"]}, {"is_current": 0}):
            forged = {**old_retry, **changes}
            with self.subTest(changes=changes):
                self.assertTrue(self.receipt_gate(context, forged))
        for removed in ("current_sha256", "is_current"):
            incomplete = dict(old_retry)
            incomplete.pop(removed)
            with self.subTest(removed=removed):
                self.assertTrue(self.receipt_gate(context, incomplete))

    def test_receipt_gate_rejects_inconsistent_target_and_source_baseline_metadata(self) -> None:
        self.adopted_v3_bytes()
        context = self.adopt()
        result = self.save(context)
        before = self.active.read_bytes()
        _, directory = state.load_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"])
        for changes in ({"baseline_kind": "unknown"}, {"baseline_kind": "git_committed"},
            {"relative_path": "gold/other/annotation_expert-a.json"},
            {"source_schema": {"name": "benchmark.hvs_contribution_annotation", "version": 1}},
            {"original_git_sha256": "a" * 64}, {"git_base_commit": "wrong"},
            {"adopted_at": "2026-09-08T12:00:00"}):
            corrupted = copy.deepcopy(context)
            corrupted["targets"][f"{PAPER}/{EXPERT}"].update(changes)
            state._write_record(directory / "context.json", corrupted)
            with self.subTest(changes=changes):
                self.assertTrue(self.receipt_gate(context, result))
                with self.assertRaises(ValueError):
                    self.save(context)
                self.assertEqual(self.active.read_bytes(), before)
        state._write_record(directory / "context.json", context)
        self.assertEqual(self.receipt_gate(context, result), [])

    def test_git_source_baseline_inspection_failure_is_read_only(self) -> None:
        self.adopted_v3_bytes()
        context = self.adopt()
        result = self.save(context)
        before = self.active.read_bytes()
        real_git = state._git
        def fail_tree(repo, *args):
            if args and args[0] == "ls-tree":
                return subprocess.CompletedProcess(args, 1, b"", b"synthetic source baseline inspection failure")
            return real_git(repo, *args)
        with patch.object(state, "_git", side_effect=fail_tree):
            self.assertTrue(self.receipt_gate(context, result))
            with self.assertRaisesRegex(ValueError, "Git baseline"):
                self.save(context)
        self.assertEqual(self.active.read_bytes(), before)

    def test_receipt_approval_pin_verified_against_preserved_content(self) -> None:
        context = self.prepare()
        self.save(context)
        _, directory = state.load_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"])
        ledger, target = state.target_state(context, directory, PAPER, EXPERT)
        # Even an internally rechecksummed inconsistent record is rejected.
        receipt = ledger["receipts"][0]
        receipt["approved_payload_sha256"] = "a" * 64
        receipt["record_sha256"] = state.record_digest(receipt)
        state.save_ledger(target, ledger)
        with self.assertRaisesRegex(ValueError, "approval payload"):
            self.save(context)

    def test_only_canary_and_legal_empty_normalization_are_excluded_from_approval(self) -> None:
        same = copy.deepcopy(self.draft)
        same["canary"] = "draft preview marker"
        same["annotation_process"]["process_note"] = ""
        expected = revision.contribution_approved_payload_sha256(self.draft)
        self.assertEqual(revision.contribution_approved_payload_sha256(same), expected)
        same["annotation_process"]["preannotation_model"] = "different source model"
        self.assertNotEqual(revision.contribution_approved_payload_sha256(same), expected)

    def test_head_and_index_drift_fail_closed(self) -> None:
        context = self.prepare()
        (self.repo / "unrelated").write_text("other commit")
        self.git("add", "unrelated")
        self.commit()
        with self.assertRaisesRegex(ValueError, "HEAD drifted"):
            self.save(context)
        context = self.prepare()
        self.active.parent.mkdir(exist_ok=True)
        self.active.write_text("staged")
        self.git("add", "gold")
        with self.assertRaisesRegex(ValueError, "index drifted"):
            self.save(context)

    def test_nonignored_or_symlink_work_tree_rejected(self) -> None:
        other = self.repo / "not-ignored"
        other.mkdir()
        with self.assertRaisesRegex(ValueError, "ignored"):
            state.prepare_save_context(gold_dir=self.gold, work_dir=other, targets=[(PAPER, EXPERT)], gold_private=True)
        linked = self.repo / "linked"
        linked.symlink_to(self.work)
        with self.assertRaisesRegex(ValueError, "symlink"):
            state.prepare_save_context(gold_dir=self.gold, work_dir=linked, targets=[(PAPER, EXPERT)], gold_private=True)

    def test_missing_or_tampered_receipt_and_preserved_bytes_rejected(self) -> None:
        context = self.prepare()
        first = self.save(context)
        _, root = state.load_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"])
        _, target = state.target_state(context, root, PAPER, EXPERT)
        record = target / "state.json"
        original = record.read_bytes()
        value = json.loads(original)
        value["receipts"][0]["approved_by"] = "forged"
        record.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.save(context)
        record.unlink()
        with self.assertRaisesRegex(ValueError, "trusted predecessor"):
            self.save(context)
        record.write_bytes(original)
        (target / "objects" / f"{first['replacement_sha256']}.json").unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.save(context)

    def test_audit_preflight_failure_precedes_canonical_write(self) -> None:
        context = self.prepare()
        with patch.object(revision, "_audit_snapshot", side_effect=OSError("audit refusal")):
            with self.assertRaisesRegex(OSError, "audit refusal"):
                self.save(context)
        self.assertFalse(self.active.exists())

    def test_postwrite_audit_failure_restores_exact_previous_bytes(self) -> None:
        self.baseline()
        before = self.active.read_bytes()
        context = self.prepare()
        real = revision._audit_snapshot
        calls = 0
        def fail_second(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("postwrite audit")
            return real(*args)
        with patch.object(revision, "_audit_snapshot", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "postwrite audit"):
                self.save(context)
        self.assertEqual(self.active.read_bytes(), before)

    def test_precommit_failure_after_create_restores_absent(self) -> None:
        context = self.prepare()
        real = revision._create_canonical_bytes
        def fail_after_create(*args):
            real(*args)
            raise OSError("after create")
        with patch.object(revision, "_create_canonical_bytes", side_effect=fail_after_create):
            with self.assertRaisesRegex(OSError, "after create"):
                self.save(context)
        self.assertFalse(self.active.exists())

    def test_postcommit_exception_does_not_roll_back(self) -> None:
        context = self.prepare()
        real = state.save_ledger
        def fail_after_commit(directory, ledger):
            real(directory, ledger)
            if ledger["receipts"]:
                raise OSError("cleanup failure after durable commit")
        with patch.object(state, "save_ledger", side_effect=fail_after_commit):
            result = self.save(context)
        self.assertTrue(self.active.is_file())
        self.assertTrue(result["warnings"])
        self.assertEqual(self.save(context)["receipt"], result["receipt"])

    def test_concurrent_third_party_bytes_are_not_rolled_back_over(self) -> None:
        context = self.prepare()
        real = revision._create_canonical_bytes
        def concurrent_write(*args):
            real(*args)
            self.active.write_bytes(b"third party")
        with patch.object(revision, "_create_canonical_bytes", side_effect=concurrent_write):
            with self.assertRaisesRegex(ValueError, "recovery_required"):
                self.save(context)
        self.assertEqual(self.active.read_bytes(), b"third party")

    def test_same_paper_lock_conflict_and_different_paper_independence(self) -> None:
        context = self.prepare()
        with state.held_save_lock(gold_dir=self.gold, work_dir=self.work, paper_id=PAPER, annotator=EXPERT):
            with self.assertRaisesRegex(ValueError, "paper lock"):
                self.save(context)
            with state.held_save_lock(gold_dir=self.gold, work_dir=self.work, paper_id="2601.00002", annotator=EXPERT):
                pass

    def crash(self, context: dict, stage: str) -> None:
        # Actual process death skips Python finally blocks and releases flock.
        arguments = self.args(context)
        for key in ("gold_dir", "work_dir"):
            arguments[key] = str(arguments[key])
        code = '''
import json, os, sys
from pathlib import Path
from stella.benchmark import contribution_gold_revision as revision
from stella.benchmark import contribution_gold_save_state as state
arguments = json.loads(sys.argv[1])
stage = sys.argv[2]
arguments['gold_dir'] = Path(arguments['gold_dir'])
arguments['work_dir'] = Path(arguments['work_dir'])
real_save = state.save_ledger
real_create = revision._create_canonical_bytes
real_replace = revision._atomic_replace_bytes
def save(directory, ledger):
    real_save(directory, ledger)
    if stage == 'prepared' and ledger['pending'] is not None: os._exit(91)
    if stage == 'committed' and ledger['receipts']: os._exit(91)
def create(*args):
    real_create(*args)
    if stage == 'canonical': os._exit(91)
def replace(path, payload):
    real_replace(path, payload)
    if stage == 'canonical' and path.name.startswith('annotation_'): os._exit(91)
state.save_ledger = save
revision._create_canonical_bytes = create
revision._atomic_replace_bytes = replace
revision.save_contribution_annotation(**arguments)
'''
        process = subprocess.run([sys.executable, "-c", code, json.dumps(arguments), stage], capture_output=True, text=True)
        self.assertEqual(process.returncode, 91, process.stderr)

    def test_crash_after_prepared_recovers_absent(self) -> None:
        context = self.prepare()
        self.crash(context, "prepared")
        with self.assertRaisesRegex(ValueError, "recovery_required"):
            self.save(context)
        outcome = revision.recover_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"], paper_id=PAPER, annotator=EXPERT, gold_private=True)
        self.assertEqual(outcome["status"], "rolled_back")
        self.assertFalse(self.active.exists())

    def test_crash_after_canonical_recovers_absent_and_requires_new_attempt(self) -> None:
        context = self.prepare()
        self.crash(context, "canonical")
        self.assertTrue(self.active.exists())
        revision.recover_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"], paper_id=PAPER, annotator=EXPERT, gold_private=True)
        self.assertFalse(self.active.exists())
        with self.assertRaisesRegex(ValueError, "new approval attempt"):
            self.save(context)
        self.save(context, save_attempt_id="fresh-approved-attempt")

    def test_crash_after_commit_is_idempotent(self) -> None:
        context = self.prepare()
        self.crash(context, "committed")
        before = self.active.read_bytes()
        self.assertTrue(self.save(context)["idempotent"])
        self.assertEqual(self.active.read_bytes(), before)

    def test_crash_after_replace_recovers_exact_committed_bytes(self) -> None:
        self.baseline()
        before = self.active.read_bytes()
        context = self.prepare()
        self.crash(context, "canonical")
        self.assertNotEqual(self.active.read_bytes(), before)
        revision.recover_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"], paper_id=PAPER, annotator=EXPERT, gold_private=True)
        self.assertEqual(self.active.read_bytes(), before)

    def test_corrupt_backup_blocks_recovery_and_preserves_canonical(self) -> None:
        self.baseline()
        context = self.prepare()
        self.crash(context, "canonical")
        current = self.active.read_bytes()
        _, directory = state.load_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"])
        ledger, target = state.target_state(context, directory, PAPER, EXPERT)
        previous = ledger["pending"]["previous_sha256"]
        (target / "objects" / f"{previous}.json").write_bytes(b"corrupt backup")
        with self.assertRaisesRegex(ValueError, "corrupt"):
            revision.recover_save_context(gold_dir=self.gold, work_dir=self.work, context_id=context["context_id"], paper_id=PAPER, annotator=EXPERT, gold_private=True)
        self.assertEqual(self.active.read_bytes(), current)


if __name__ == "__main__":
    unittest.main()
