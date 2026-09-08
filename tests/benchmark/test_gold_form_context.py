"""Synthetic controller and loopback tests for exact-snapshot Gold approval."""

from __future__ import annotations

import copy
import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from stella.benchmark import contribution_gold_save_state as state
from stella.benchmark.contribution_gold_revision import contribution_approved_payload_sha256
from stella.benchmark.gold_form_controller import GoldFormController, create_gold_form_server
from stella.benchmark.hvs_contribution_gold_form import save_draft
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload


PAPER = "2601.00001"
EXPERT = "expert-a"


class GoldFormContextTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.gold = self.root / "gold"
        self.work = self.root / "work"
        self.gold.mkdir()
        self.work.mkdir()
        (self.root / ".gitignore").write_text("work/\nliterature/\n")
        self.git("init", "-q")
        self.git("add", ".gitignore")
        self.git("-c", "user.name=Synthetic", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "synthetic base")
        self.base = self.git("rev-parse", "HEAD")
        self.pdf = self.root / "literature" / PAPER / "arxiv.pdf"
        self.pdf.parent.mkdir(parents=True)
        self.pdf.write_bytes(b"%PDF-1.4 synthetic")
        self.draft = fictional_annotation_payload(version=4)
        self.path = self.work / PAPER / f"draft_{EXPERT}.json"
        self.active = self.gold / PAPER / f"annotation_{EXPERT}.json"
        save_draft(self.draft, self.work)
        self.context = state.prepare_save_context(
            gold_dir=self.gold, work_dir=self.work, targets=[(PAPER, EXPERT)],
            gold_private=True,
        )

    def git(self, *arguments: str) -> str:
        result = subprocess.run(["git", "-C", str(self.root), *arguments],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def controller(self, *, context: bool = True, supersede: bool = True) -> GoldFormController:
        return GoldFormController(
            root=self.root, gold_dir=self.gold, work_dir=self.work, expert=EXPERT,
            save_context_id=self.context["context_id"] if context else None,
            supersede_authorized=supersede,
        )

    def request(self, controller, action: str, body: dict | None = None) -> tuple[int, dict]:
        return controller.handle_request("POST", f"/papers/{PAPER}/{action}", body)

    def approve(self, controller) -> dict:
        status, validation = self.request(controller, "validate")
        self.assertEqual(status, 200, validation)
        self.assertTrue(validation["ok"], validation)
        return {key: validation[key] for key in (
            "approved_payload_sha256", "expected_current_sha256", "save_attempt_id",
        )} | {"expert_approved": True}

    def test_reopen_preserves_existing_bytes_and_rejects_broken_artifacts(self) -> None:
        controller = self.controller()
        content = ("\n" + json.dumps(self.draft, indent=4) + "\n\n").encode()
        self.path.write_bytes(content)
        status, document = controller.handle_request("GET", f"/papers/{PAPER}")
        self.assertEqual(status, 200, document)
        self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual(document["draft"], self.draft)
        for damaged in (b'{"broken":', b"[]", b"\xff",
                        json.dumps({**self.draft, "annotator": "other"}).encode()):
            self.path.write_bytes(damaged)
            status, _ = controller.handle_request("GET", f"/papers/{PAPER}")
            self.assertEqual(status, 422)
            self.assertEqual(self.path.read_bytes(), damaged)
        self.path.unlink()
        outside = self.root / "outside.json"
        outside.write_bytes(content)
        self.path.symlink_to(outside)
        self.assertEqual(controller.handle_request("GET", f"/papers/{PAPER}")[0], 422)
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(outside.read_bytes(), content)

    def test_missing_pdf_blocks_open_before_creating_a_draft(self) -> None:
        self.path.unlink()
        self.pdf.unlink()
        status, _ = self.controller().handle_request("GET", f"/papers/{PAPER}")
        self.assertEqual(status, 422)
        self.assertFalse(self.path.exists())

    def test_draft_request_cannot_change_selected_paper_or_expert(self) -> None:
        controller = self.controller()
        original = self.path.read_bytes()
        for field, value in (("arxiv_id", "2601.00002"), ("annotator", "other")):
            status, _ = self.request(controller, "draft", {"draft": {**self.draft, field: value}})
            self.assertEqual(status, 422)
            self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse((self.work / "2601.00002").exists())

    def test_context_scope_is_checked_before_other_paper_access(self) -> None:
        controller = self.controller()
        status, response = controller.handle_request("GET", "/papers/2601.00002")
        self.assertEqual(status, 422)
        self.assertIn("outside", response["error"])
        self.assertFalse((self.work / "2601.00002").exists())
        with self.assertRaisesRegex(ValueError, "expert is outside"):
            GoldFormController(root=self.root, gold_dir=self.gold, work_dir=self.work,
                               expert="other", save_context_id=self.context["context_id"])

    def test_forged_approval_without_validation_is_rejected(self) -> None:
        controller = self.controller()
        status, response = self.request(controller, "save", {
            "expert_approved": True,
            "approved_payload_sha256": contribution_approved_payload_sha256(self.draft),
            "expected_current_sha256": None, "save_attempt_id": "forged",
        })
        self.assertEqual(status, 422)
        self.assertIn("validate", response["error"])
        self.assertFalse(self.active.exists())

    def test_save_requires_explicit_approval_and_all_snapshot_fields(self) -> None:
        controller = self.controller()
        approval = self.approve(controller)
        for omitted in approval:
            body = {key: value for key, value in approval.items() if key != omitted}
            self.assertEqual(self.request(controller, "save", body)[0], 422)
        self.assertFalse(self.active.exists())

    def test_draft_save_invalidates_the_old_validation_snapshot(self) -> None:
        controller = self.controller()
        approval = self.approve(controller)
        self.assertEqual(self.request(controller, "draft", {"draft": self.draft})[0], 200)
        self.assertEqual(self.request(controller, "save", approval)[0], 422)
        self.assertFalse(self.active.exists())

    def test_external_edit_requires_a_new_validation_and_approval(self) -> None:
        controller = self.controller()
        approval = self.approve(controller)
        changed = {**self.draft, "guideline_version": "new-synthetic-review"}
        save_draft(changed, self.work)
        status, response = self.request(controller, "save", approval)
        self.assertEqual(status, 422)
        self.assertIn("changed after validation", response["error"])
        self.assertFalse(self.active.exists())
        self.assertEqual(self.request(controller, "save", self.approve(controller))[0], 200)

    def test_validation_cannot_approve_a_draft_different_from_the_visible_editor(self) -> None:
        controller = self.controller()
        changed = {**self.draft, "guideline_version": "concurrent-editor-change"}
        save_draft(changed, self.work)
        status, validation = self.request(controller, "validate", {"draft": self.draft})
        self.assertEqual(status, 200)
        self.assertFalse(validation["ok"])
        self.assertIn("visible editor", json.dumps(validation))
        self.assertNotIn("approved_payload_sha256", validation)
        self.assertFalse(self.active.exists())

    def test_context_create_then_revise_before_commit_and_retry_exact_save(self) -> None:
        controller = self.controller()
        first_approval = self.approve(controller)
        self.assertIsNone(first_approval["expected_current_sha256"])
        status, first = self.request(controller, "save", first_approval)
        self.assertEqual(status, 200, first)
        first_bytes = self.active.read_bytes()
        self.assertTrue(self.path.exists())
        status, retry = self.request(controller, "save", first_approval)
        self.assertEqual(status, 200, retry)
        self.assertTrue(retry["idempotent"])
        changed = {**self.draft, "guideline_version": "approved-second-version"}
        self.assertEqual(self.request(controller, "draft", {"draft": changed})[0], 200)
        second_approval = self.approve(controller)
        self.assertEqual(second_approval["expected_current_sha256"], first["replacement_sha256"])
        status, second = self.request(controller, "save", second_approval)
        self.assertEqual(status, 200, second)
        self.assertEqual(second["receipt"]["sequence"], 2)
        self.assertNotEqual(self.active.read_bytes(), first_bytes)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_http_body_cannot_grant_supersede_or_replace_startup_context(self) -> None:
        controller = self.controller(supersede=False)
        first_approval = self.approve(controller)
        self.assertEqual(self.request(controller, "save", first_approval)[0], 200)
        first_bytes = self.active.read_bytes()
        changed = {**self.draft, "guideline_version": "not-yet-authorized"}
        self.request(controller, "draft", {"draft": changed})
        body = self.approve(controller) | {
            "supersede": True, "supersede_authorized": True,
            "authorities": {"supersede": True}, "save_context_id": "a" * 32,
        }
        status, response = self.request(controller, "save", body)
        self.assertEqual(status, 422)
        self.assertIn("supersede", response["error"])
        self.assertEqual(self.active.read_bytes(), first_bytes)

    def test_default_first_save_remains_no_clobber(self) -> None:
        controller = self.controller(context=False)
        status, response = self.request(controller, "save", self.approve(controller))
        self.assertEqual(status, 200, response)
        original = self.active.read_bytes()
        changed = {**self.draft, "guideline_version": "second-version"}
        self.request(controller, "draft", {"draft": changed})
        body = self.approve(controller) | {"save_context_id": self.context["context_id"],
                                          "supersede_authorized": True}
        status, response = self.request(controller, "save", body)
        self.assertEqual(status, 422)
        self.assertIn("already exists", response["error"])
        self.assertEqual(self.active.read_bytes(), original)

    def test_canonical_drift_after_validation_does_not_get_overwritten(self) -> None:
        controller = self.controller()
        approval = self.approve(controller)
        self.active.parent.mkdir(parents=True)
        content = b"unexpected synthetic canonical\n"
        self.active.write_bytes(content)
        status, _ = self.request(controller, "save", approval)
        self.assertEqual(status, 422)
        self.assertEqual(self.active.read_bytes(), content)

    def test_loopback_http_runs_the_validate_approve_snapshot_flow(self) -> None:
        controller = self.controller()
        server = create_gold_form_server(controller, paper_id=PAPER, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def post(action: str, body: dict | None = None) -> tuple[int, dict]:
            request = urllib.request.Request(
                f"{base}/api/papers/{PAPER}/{action}",
                data=json.dumps(body or {}).encode(),
                headers={"Content-Type": "application/json"}, method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=3) as response:
                    return response.status, json.loads(response.read())
            except urllib.error.HTTPError as response:
                return response.code, json.loads(response.read())

        try:
            with urllib.request.urlopen(f"{base}/papers/{PAPER}", timeout=3) as response:
                page = response.read().decode()
            self.assertIn('id="approve" disabled', page)
            self.assertIn("editor.addEventListener('input',clearApproval)", page)
            self.assertEqual(post("draft", {"draft": self.draft})[0], 200)
            status, validated = post("validate")
            self.assertEqual(status, 200)
            approval = {key: validated[key] for key in (
                "approved_payload_sha256", "expected_current_sha256", "save_attempt_id",
            )} | {"expert_approved": True}
            self.assertEqual(post("save", approval)[0], 200)
            changed = copy.deepcopy(self.draft)
            changed["guideline_version"] = "http-second-review"
            self.assertEqual(post("draft", {"draft": changed})[0], 200)
            self.assertEqual(post("save", approval)[0], 422)
            _, validated = post("validate")
            approval.update({key: validated[key] for key in approval if key != "expert_approved"})
            status, saved = post("save", approval)
            self.assertEqual(status, 200, saved)
            self.assertEqual(saved["receipt"]["sequence"], 2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
