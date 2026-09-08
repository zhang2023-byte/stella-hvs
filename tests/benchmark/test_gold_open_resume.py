"""Safe open/resume checks using synthetic, temporary annotation work only."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from stella.benchmark import hvs_contribution_gold_form as form
from stella import workflow_runtime
from stella.workflows import Authorities, GoldAnnotationRequest
from tests.benchmark.test_hvs_contribution_gold import fictional_annotation_payload


class GoldOpenResumeTest(unittest.TestCase):
    PAPER = "2601.08888"
    EXPERT = "expert-a"

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.work = self.root / "work"
        self.gold = self.root / "synthetic-gold"
        self.pdf = self.root / "literature" / self.PAPER / "arxiv.pdf"
        self.pdf.parent.mkdir(parents=True)
        self.pdf.write_bytes(b"%PDF-1.4 synthetic fixture")
        self.path = self.work / self.PAPER / f"draft_{self.EXPERT}.json"
        self.request = {
            "expert": self.EXPERT,
            "authorities": {"gold_private": True},
        }
        environment = patch.dict(os.environ, {
            "STELLA_GOLD_DIR": str(self.gold),
            "STELLA_GOLD_WORK_DIR": str(self.work),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def _open(self, request: dict | None = None, paper: str | None = PAPER) -> dict:
        return form.open_annotation(
            self.request if request is None else request,
            root=self.root, paper_id=paper,
        )

    def _seed(self, content: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(content)

    def _document(self) -> dict:
        document = form.build_empty_contribution_payload(
            arxiv_id=self.PAPER, annotator=self.EXPERT
        )
        document["annotation_process"]["process_note"] = "synthetic unfinished edits"
        return document

    def test_existing_unfinished_draft_is_resumed_byte_for_byte(self) -> None:
        # Formatting and unfilled scientific fields must survive reopening.
        content = (" \n" + json.dumps(self._document(), indent=4) + "\n\n").encode()
        self._seed(content)
        before = self.path.stat()
        result = self._open()
        self.assertEqual(result["status"], "complete", result)
        self.assertEqual(result["detail"]["draft_path"], str(self.path))
        self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual(self.path.stat().st_ino, before.st_ino)
        self.assertEqual(self.path.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertNotIn("synthetic unfinished edits", json.dumps(result))
        self.assertEqual(form.validate_open(self.request, result, root=self.root), [])
        self.assertFalse(self.gold.exists())

    def test_first_open_publishes_complete_draft_and_reopen_keeps_it(self) -> None:
        first = self._open()
        self.assertEqual(first["status"], "complete", first)
        content = self.path.read_bytes()
        self.assertEqual(json.loads(content)["arxiv_id"], self.PAPER)
        self.assertEqual(json.loads(content)["annotator"], self.EXPERT)
        self.assertEqual(self._open()["status"], "complete")
        self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_completed_synthetic_annotation_is_resumed_unchanged(self) -> None:
        document = fictional_annotation_payload(version=4)
        document["arxiv_id"] = self.PAPER
        document["annotator"] = self.EXPERT
        form.validate_contribution_payload(document)
        content = json.dumps(document, indent=4).encode()
        self._seed(content)
        self.assertEqual(self._open()["status"], "complete")
        self.assertEqual(self.path.read_bytes(), content)

    def test_workflow_reopen_passes_runtime_gate_and_preserves_edits(self) -> None:
        request = GoldAnnotationRequest(
            expert=self.EXPERT, papers=[self.PAPER], action="open",
            authorities=Authorities(execute=True, gold_private=True),
        )
        first = workflow_runtime.run_workflow(
            root=self.root, workflow_id="gold_annotation", request=request,
        )
        self.assertEqual(first["status"], "complete", first)
        content = json.dumps(self._document(), indent=4).encode()
        self.path.write_bytes(content)
        second = workflow_runtime.run_workflow(
            root=self.root, workflow_id="gold_annotation", request=request,
        )
        self.assertEqual(second["status"], "complete", second)
        self.assertEqual(self.path.read_bytes(), content)
        self.assertFalse(self.gold.exists())

    def test_damaged_or_non_object_draft_fails_without_overwrite(self) -> None:
        for content in (b'{"partial":', b"[]", b"null", b"\xff"):
            with self.subTest(content=content):
                self._seed(content)
                self.assertEqual(self._open()["status"], "failed")
                self.assertEqual(self.path.read_bytes(), content)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_wrong_or_missing_identity_fails_without_overwrite(self) -> None:
        for field, value in (
            ("arxiv_id", "2601.08889"), ("annotator", "expert-b"),
            ("arxiv_id", None), ("annotator", None),
        ):
            with self.subTest(field=field, value=value):
                document = self._document()
                document[field] = value
                content = json.dumps(document).encode()
                self._seed(content)
                self.assertEqual(self._open()["status"], "failed")
                self.assertEqual(self.path.read_bytes(), content)

    def test_authority_and_identity_fail_before_work_creation(self) -> None:
        for request, paper in (
            ({"expert": self.EXPERT}, self.PAPER),
            ({**self.request, "expert": ""}, self.PAPER),
            ({**self.request, "expert": "../escape"}, self.PAPER),
            (self.request, "../escape"),
            (self.request, "astro-ph/0601234"),
            (self.request, None),
        ):
            with self.subTest(request=request, paper=paper):
                self.assertEqual(self._open(request, paper)["status"], "failed")
                self.assertFalse(self.work.exists())

    def test_missing_pdf_and_gold_configuration_block_resume(self) -> None:
        self._seed(json.dumps(self._document()).encode())
        content = self.path.read_bytes()
        self.pdf.unlink()
        self.assertEqual(self._open()["status"], "failed")
        self.assertEqual(self.path.read_bytes(), content)
        self.pdf.write_bytes(b"%PDF-1.4 fixture")
        with patch.dict(os.environ, {"STELLA_GOLD_DIR": ""}):
            self.assertEqual(self._open()["status"], "failed")
        self.assertEqual(self.path.read_bytes(), content)

    def test_symlinked_file_even_if_dangling_is_not_replaced(self) -> None:
        self.path.parent.mkdir(parents=True)
        target = self.root / "outside.json"
        content = json.dumps(self._document()).encode()
        target.write_bytes(content)
        self.path.symlink_to(target)
        self.assertEqual(self._open()["status"], "failed")
        self.assertEqual(target.read_bytes(), content)
        self.assertTrue(self.path.is_symlink())
        target.unlink()
        self.assertEqual(self._open()["status"], "failed")
        self.assertTrue(self.path.is_symlink())
        self.assertFalse(target.exists())

    def test_symlinked_paper_directory_and_work_root_are_rejected(self) -> None:
        self.work.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        self.path.parent.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self._open()["status"], "failed")
        self.assertEqual(list(outside.iterdir()), [])
        self.path.parent.unlink()
        self.work.rmdir()
        self.work.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self._open()["status"], "failed")
        self.assertEqual(list(outside.iterdir()), [])

    def test_non_regular_draft_is_rejected(self) -> None:
        self.path.mkdir(parents=True)
        self.assertEqual(self._open()["status"], "failed")
        self.assertTrue(self.path.is_dir())

    def test_unreadable_draft_fails_without_writing(self) -> None:
        self._seed(json.dumps(self._document()).encode())
        content = self.path.read_bytes()
        original_open = os.open

        def deny_draft(path, *args, **kwargs):
            if path == self.path.name:
                raise PermissionError("synthetic denied read")
            return original_open(path, *args, **kwargs)

        with patch.object(form.os, "open", side_effect=deny_draft):
            self.assertEqual(self._open()["status"], "failed")
        self.assertEqual(self.path.read_bytes(), content)

    def test_gate_checks_draft_without_repair_or_creation(self) -> None:
        result = self._open()
        content = b'{"broken":'
        self.path.write_bytes(content)
        self.assertTrue(form.validate_open(self.request, result, root=self.root))
        self.assertEqual(self.path.read_bytes(), content)
        self.path.unlink()
        self.path.parent.rmdir()
        self.assertTrue(form.validate_open(self.request, result, root=self.root))
        self.assertFalse(self.path.parent.exists())

    def test_gate_rejects_wrong_identity_path_and_missing_authority(self) -> None:
        result = self._open()
        content = self.path.read_bytes()
        self.assertTrue(form.validate_open({}, result, root=self.root))
        result["detail"]["draft_path"] = str(self.root / "other.json")
        self.assertTrue(form.validate_open(self.request, result, root=self.root))
        self.assertEqual(self.path.read_bytes(), content)
        result["detail"]["draft_path"] = str(self.path)
        document = self._document()
        document["annotator"] = "expert-b"
        wrong = json.dumps(document).encode()
        self.path.write_bytes(wrong)
        self.assertTrue(form.validate_open(self.request, result, root=self.root))
        self.assertEqual(self.path.read_bytes(), wrong)

    def test_simultaneous_first_open_never_truncates_winner(self) -> None:
        barrier = threading.Barrier(2)
        original_link = os.link
        published: list[bytes] = []

        def publish(*args, **kwargs):
            # Both openers finish their private temporary file before either links.
            barrier.wait(timeout=10)
            original_link(*args, **kwargs)
            published.append(self.path.read_bytes())

        with patch.object(form.os, "link", side_effect=publish):
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(self._open) for _ in range(2)]
                results = [future.result(timeout=15) for future in futures]
        self.assertEqual([item["status"] for item in results], ["complete"] * 2, results)
        self.assertEqual(len(published), 1)
        self.assertEqual(self.path.read_bytes(), published[0])
        self.assertEqual(json.loads(published[0])["annotator"], self.EXPERT)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()
