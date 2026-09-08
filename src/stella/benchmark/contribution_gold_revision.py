"""Transactional revisions for already-migrated contribution Gold."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from stella.benchmark.gold import validate_annotator_handle
from stella.benchmark.hvs_contribution_gold import (
    ContributionGoldAnnotation,
    contribution_gold_json_document,
    lint_contribution_annotation,
    validate_contribution_gold_annotation,
)
from stella.benchmark.paths import validate_path_segment


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ContributionGoldRevisionError(ValueError):
    """An existing contribution annotation cannot be revised safely."""


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            check=False,
            capture_output=True,
        )
    except OSError as error:
        raise ContributionGoldRevisionError(
            "private Gold revision requires a Git repository"
        ) from error


def _private_repo_root(gold_dir: Path) -> Path:
    result = _git(gold_dir, "rev-parse", "--show-toplevel")
    if result.returncode != 0:
        raise ContributionGoldRevisionError(
            "private Gold revision requires a Git repository"
        )
    repo = Path(result.stdout.decode().strip()).resolve()
    try:
        Path(gold_dir).expanduser().resolve().relative_to(repo)
    except ValueError as error:
        raise ContributionGoldRevisionError(
            "private Gold directory is outside its Git repository"
        ) from error
    return repo


def _validated_sha256(value: str, *, label: str) -> str:
    rendered = str(value or "").strip().lower()
    if not _SHA256_RE.fullmatch(rendered):
        raise ContributionGoldRevisionError(f"{label} must be a lowercase SHA256")
    return rendered


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _active_relative(paper_id: str, annotator: str) -> str:
    return f"{paper_id}/annotation_{annotator}.json"


def _active_path(gold_dir: Path, paper_id: str, annotator: str) -> Path:
    safe_paper = validate_path_segment(paper_id, "paper id")
    safe_expert = validate_annotator_handle(annotator)
    return Path(gold_dir).expanduser().resolve() / _active_relative(
        safe_paper, safe_expert
    )


def revision_lock_path(work_dir: Path, paper_id: str, annotator: str) -> Path:
    """Return the paper-scoped private work lock used by one revision."""

    safe_paper = validate_path_segment(paper_id, "paper id")
    safe_expert = validate_annotator_handle(annotator)
    return (
        Path(work_dir).expanduser().resolve()
        / safe_paper
        / "locks"
        / f"revision_{safe_expert}.lock"
    )


def revision_backup_path(work_dir: Path, paper_id: str, annotator: str) -> Path:
    """Return the ignored rollback backup path for one in-flight revision."""

    lock = revision_lock_path(work_dir, paper_id, annotator)
    return lock.with_suffix(".previous.json")


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _atomic_replace_bytes(path: Path, payload: bytes) -> None:
    """Replace one active file via same-directory temp, fsync, and rename."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _write_revision_backup_once(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as error:
        raise ContributionGoldRevisionError(
            "a prior revision rollback backup still exists"
        ) from error
    _fsync_directory(path.parent)


def _remove_revision_backup(path: Path) -> None:
    path.unlink(missing_ok=True)
    _fsync_directory(path.parent)


@contextmanager
def _held_revision_lock(
    *, work_dir: Path, gold_dir: Path, paper_id: str, annotator: str
) -> Iterator[Path]:
    repo = _private_repo_root(gold_dir)
    lock = revision_lock_path(work_dir, paper_id, annotator)
    try:
        relative = lock.relative_to(repo)
    except ValueError as error:
        raise ContributionGoldRevisionError(
            "revision lock must be inside the private Git repository"
        ) from error
    ignored = _git(repo, "check-ignore", "-q", "--", relative.as_posix())
    if ignored.returncode != 0:
        raise ContributionGoldRevisionError(
            "revision lock path must be inside a private Git-ignored work tree"
        )
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as error:
        raise ContributionGoldRevisionError(
            "another contribution revision holds the paper lock"
        ) from error
    try:
        os.fsync(descriptor)
        os.close(descriptor)
        yield lock
    finally:
        try:
            os.close(descriptor)
        except OSError:
            pass
        lock.unlink(missing_ok=True)


def _load_json_bytes(payload: bytes, *, label: str) -> dict[str, Any]:
    try:
        document = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ContributionGoldRevisionError(f"{label} is not valid JSON") from error
    if not isinstance(document, dict):
        raise ContributionGoldRevisionError(f"{label} must be a JSON object")
    return document


def _validate_contribution_document(
    document: dict[str, Any], *, paper_id: str, annotator: str, label: str
) -> ContributionGoldAnnotation:
    try:
        annotation = validate_contribution_gold_annotation(document)
    except Exception as error:
        raise ContributionGoldRevisionError(
            f"{label} is not valid contribution Gold"
        ) from error
    if annotation.arxiv_id != paper_id or annotation.annotator != annotator:
        raise ContributionGoldRevisionError(f"{label} identity mismatch")
    return annotation


def _require_active_in_private_head(
    repo: Path, active: Path, active_bytes: bytes
) -> str:
    try:
        relative = active.resolve().relative_to(repo).as_posix()
    except ValueError as error:
        raise ContributionGoldRevisionError(
            "active contribution Gold is outside its private Git repository"
        ) from error
    clean = _git(repo, "diff", "--quiet", "HEAD", "--", relative)
    if clean.returncode != 0:
        raise ContributionGoldRevisionError(
            "active contribution Gold must match private Git HEAD before revision"
        )
    committed = _git(repo, "show", f"HEAD:{relative}")
    if committed.returncode != 0 or committed.stdout != active_bytes:
        raise ContributionGoldRevisionError(
            "active contribution Gold must already be committed in private Git HEAD"
        )
    head = _git(repo, "rev-parse", "HEAD")
    if head.returncode != 0:
        raise ContributionGoldRevisionError(
            "private Gold revision could not resolve Git HEAD"
        )
    return head.stdout.decode().strip()


def load_selected_contribution_annotation(
    gold_dir: Path, entry: dict[str, Any]
) -> dict[str, Any]:
    """Resolve one contribution selection from the active canonical only."""

    paper_id = validate_path_segment(str(entry.get("arxiv_id") or ""), "paper id")
    annotator = validate_annotator_handle(
        str(entry.get("selected_expert") or "")
    )
    expected_file = f"annotation_{annotator}.json"
    if entry.get("annotation_file") != expected_file:
        raise ContributionGoldRevisionError(
            f"selected annotation path must be {expected_file}"
        )
    declared_sha = _validated_sha256(
        str(entry.get("sha256") or ""), label="selected annotation SHA"
    )
    active = _active_path(gold_dir, paper_id, annotator)
    if not active.is_file():
        raise ContributionGoldRevisionError(
            f"selected active canonical is missing: {paper_id}/{annotator}"
        )
    payload = active.read_bytes()
    if _sha256_bytes(payload) != declared_sha:
        raise ContributionGoldRevisionError(
            f"selected Gold hash mismatch with active canonical: {paper_id}/{annotator}"
        )
    document = _load_json_bytes(payload, label="selected contribution Gold")
    _validate_contribution_document(
        document,
        paper_id=paper_id,
        annotator=annotator,
        label="selected contribution Gold",
    )
    return document


def _revise_contribution_annotation_legacy(
    *,
    root: Path,
    gold_dir: Path,
    work_dir: Path,
    paper_id: str,
    annotator: str,
    draft: dict[str, Any],
    expected_current_sha256: str,
    expert_approved: bool,
) -> dict[str, Any]:
    """Revise active Gold after verifying its committed private-Git base."""

    del root
    if not expert_approved:
        raise ContributionGoldRevisionError(
            "final revision requires explicit paper-level expert approval"
        )
    safe_paper = validate_path_segment(paper_id, "paper id")
    safe_expert = validate_annotator_handle(annotator)
    expected_sha = _validated_sha256(
        expected_current_sha256, label="expected current SHA"
    )
    active = _active_path(gold_dir, safe_paper, safe_expert)
    if not active.is_file():
        raise ContributionGoldRevisionError("active contribution Gold is missing")
    try:
        annotation = validate_contribution_gold_annotation(
            draft, require_current=True
        )
    except Exception as error:
        raise ContributionGoldRevisionError("revision draft is invalid") from error
    if annotation.arxiv_id != safe_paper or annotation.annotator != safe_expert:
        raise ContributionGoldRevisionError("revision draft identity mismatch")
    replacement_document = contribution_gold_json_document(annotation)
    replacement = (
        json.dumps(replacement_document, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    replacement_sha = _sha256_bytes(replacement)
    lint_warnings = lint_contribution_annotation(annotation)

    previous: bytes | None = None
    replacement_started = False
    backup = revision_backup_path(work_dir, safe_paper, safe_expert)
    backup_created = False
    previous_git_commit = ""

    def rollback_replacement(error: Exception) -> None:
        nonlocal replacement_started
        if not replacement_started:
            return
        if previous is None:
            raise ContributionGoldRevisionError(
                "contribution revision failed without rollback material"
            ) from error
        try:
            rollback_bytes = backup.read_bytes() if backup.is_file() else previous
            _atomic_replace_bytes(active, rollback_bytes)
        except Exception as rollback_error:
            raise ContributionGoldRevisionError(
                "contribution revision failed and canonical rollback failed"
            ) from rollback_error
        if rollback_bytes != previous or active.read_bytes() != previous:
            raise ContributionGoldRevisionError(
                "contribution revision rollback did not restore exact bytes"
            ) from error
        replacement_started = False

    def cleanup_backup() -> None:
        nonlocal backup_created
        if backup_created:
            _remove_revision_backup(backup)
            backup_created = False

    try:
        with _held_revision_lock(
            work_dir=work_dir,
            gold_dir=gold_dir,
            paper_id=safe_paper,
            annotator=safe_expert,
        ):
            previous = active.read_bytes()
            if _sha256_bytes(previous) != expected_sha:
                raise ContributionGoldRevisionError(
                    "active contribution Gold drifted from expected current SHA"
                )
            previous_document = _load_json_bytes(
                previous, label="active contribution Gold"
            )
            _validate_contribution_document(
                previous_document,
                paper_id=safe_paper,
                annotator=safe_expert,
                label="active contribution Gold",
            )
            repo = _private_repo_root(gold_dir)
            previous_git_commit = _require_active_in_private_head(
                repo, active, previous
            )
            _write_revision_backup_once(backup, previous)
            backup_created = True
            if active.read_bytes() != previous:
                raise ContributionGoldRevisionError(
                    "active contribution Gold drifted while the revision lock was held"
                )
            replacement_started = True
            _atomic_replace_bytes(active, replacement)
            if active.read_bytes() != replacement:
                raise ContributionGoldRevisionError(
                    "active contribution replacement did not persist exact bytes"
                )
        cleanup_backup()
    except Exception as error:
        try:
            rollback_replacement(error)
        finally:
            try:
                cleanup_backup()
            except Exception:
                pass
        raise

    return {
        "status": "annotation_revised",
        "annotation_path": str(active),
        "json_path": str(active),
        "previous_sha256": expected_sha,
        "replacement_sha256": replacement_sha,
        "previous_git_commit": previous_git_commit,
        "lint_warnings": lint_warnings,
    }


def revise_contribution_annotation(**kwargs: Any) -> dict[str, Any]:
    """Keep the committed-base legacy interface under the shared save lock."""

    from stella.benchmark.contribution_gold_save_state import held_save_lock

    with held_save_lock(
        gold_dir=kwargs["gold_dir"], work_dir=kwargs["work_dir"],
        paper_id=kwargs["paper_id"], annotator=kwargs["annotator"],
    ):
        return _revise_contribution_annotation_legacy(**kwargs)


def contribution_approved_payload_sha256(draft: dict[str, Any], *, require_current: bool = True) -> str:
    """Hash the validated, compact full payload, excluding only its canary."""

    annotation = validate_contribution_gold_annotation(draft, require_current=require_current)
    document = contribution_gold_json_document(annotation)
    document.pop("canary", None)
    canonical = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha256_bytes(canonical.encode("utf-8"))


def _audit_snapshot(work_dir: Path, paper_id: str, annotator: str) -> dict[str, str]:
    from stella.benchmark.contribution_gold_save_state import _no_symlinks
    from stella.benchmark.hvs_contribution_gold_form import existing_migration_artifacts

    paths = existing_migration_artifacts(work_dir, paper_id, annotator)
    if not paths:
        raise ContributionGoldRevisionError("retained migration audit must not be empty")
    return {str(path): _sha256_bytes(_no_symlinks(Path(path)).read_bytes()) for path in paths}


def _create_canonical_bytes(path: Path, payload: bytes) -> None:
    """No-clobber publication for an explicitly absent predecessor."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
        _fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _recover_pending(
    *, context: dict[str, Any], ledger: dict[str, Any], directory: Path, active: Path
) -> dict[str, Any]:
    from stella.benchmark import contribution_gold_save_state as state

    previous_sha = state.verify_chain(context, ledger, directory)
    pending = ledger.get("pending")
    if pending is None:
        return ledger
    parent = ledger["receipts"][-1]["record_sha256"] if ledger["receipts"] else None
    if (not isinstance(pending, dict) or pending.get("record_sha256") != state.record_digest(pending)
        or pending.get("context_id") != context["context_id"] or pending.get("target") != ledger["target"]
        or pending.get("previous_sha256") != previous_sha or pending.get("parent_receipt_sha256") != parent
        or pending.get("sequence") != len(ledger["receipts"]) + 1):
        raise state.ContributionGoldSaveStateError("recovery_required: pending receipt mismatch")
    old = state.preserved_bytes(directory, previous_sha) if previous_sha is not None else None
    new = state.preserved_bytes(directory, pending["replacement_sha256"])
    current = state.read_active(active)
    if current != old and current != new:
        raise state.ContributionGoldSaveStateError("recovery_required: active canonical has an unknown SHA")
    if current == new:
        if old is None:
            active.unlink()
            _fsync_directory(active.parent)
        else:
            _atomic_replace_bytes(active, old)
        if state.read_active(active) != old:
            raise state.ContributionGoldSaveStateError("recovery_required: exact rollback failed")
    restored = dict(ledger)
    restored["pending"] = None
    restored["aborted"] = [*ledger["aborted"], pending["save_attempt_id"]]
    state.save_ledger(directory, restored)
    return restored


def recover_save_context(
    *, gold_dir: Path, work_dir: Path, context_id: str, paper_id: str,
    annotator: str, gold_private: bool = False,
) -> dict[str, Any]:
    """Roll an interrupted prepared attempt back; never approve new content."""

    from stella.benchmark import contribution_gold_save_state as state

    if gold_private is not True:
        raise state.ContributionGoldSaveStateError("recovery requires gold_private authority")
    with state.held_save_lock(gold_dir=gold_dir, work_dir=work_dir, paper_id=paper_id, annotator=annotator):
        context, directory = state.load_save_context(gold_dir=gold_dir, work_dir=work_dir, context_id=context_id)
        ledger, target_dir = state.target_state(context, directory, paper_id, annotator)
        active = _active_path(gold_dir, paper_id, annotator)
        state.check_git_base(Path(context["repo"]), context["base_commit"], context["targets"][ledger["target"]]["relative_path"])
        had_pending = ledger.get("pending") is not None
        ledger = _recover_pending(context=context, ledger=ledger, directory=target_dir, active=active)
        expected = state.verify_chain(context, ledger, target_dir)
        current = state.read_active(active)
        if (state.digest_bytes(current) if current is not None else None) != expected:
            raise state.ContributionGoldSaveStateError("recovery_required: active canonical differs from trusted predecessor")
        return {"status": "rolled_back" if had_pending else "recovered", "context_id": context_id, "current_sha256": expected}


def _receipt_summary(receipt: dict[str, Any], active: Path, *, idempotent: bool = False, lint_warnings: list[str] | None = None) -> dict[str, Any]:
    return {
        "status": "annotation_saved" if receipt["previous_sha256"] is None else "annotation_revised",
        "annotation_path": str(active), "json_path": str(active),
        "previous_sha256": receipt["previous_sha256"],
        "replacement_sha256": receipt["replacement_sha256"],
        "previous_git_commit": receipt["base_commit"],
        "receipt": receipt, "idempotent": idempotent,
        "retained_migration_artifacts": list(receipt["retained_audit_sha256"]),
        "deleted_temporary_artifacts": [], "lint_warnings": list(lint_warnings or []),
    }


def validate_context_save_receipt(
    *, gold_dir: Path, work_dir: Path, context_id: str, paper_id: str, annotator: str,
    summary: dict[str, Any], approved_payload_sha256: str,
    expected_current_sha256: str | None, save_attempt_id: str, gold_private: bool = False,
) -> list[str]:
    """Read-only output gate; an older receipt may have a valid successor.

    No context, ledger, lock, backup, or approval is created here. The caller
    must not infer current canonical bytes from an older idempotent receipt.
    """

    from stella.benchmark import contribution_gold_save_state as state

    if gold_private is not True:
        return ["receipt validation requires gold_private authority"]
    try:
        approved_sha = _validated_sha256(approved_payload_sha256, label="approved payload SHA")
        expected_sha = _validated_sha256(expected_current_sha256, label="expected current SHA") if expected_current_sha256 is not None else None
        context, context_dir = state.load_save_context(gold_dir=gold_dir, work_dir=work_dir, context_id=context_id)
        ledger, directory = state.target_state(context, context_dir, paper_id, annotator)
        if ledger.get("pending") is not None:
            return ["receipt validation requires recovery of a pending save"]
        target = context["targets"][ledger["target"]]
        state.check_git_base(Path(context["repo"]), context["base_commit"], target["relative_path"])
        latest_sha = state.verify_chain(context, ledger, directory)
        receipt = next((item for item in ledger["receipts"] if item["save_attempt_id"] == save_attempt_id), None)
        if (receipt is None or summary.get("receipt") != receipt
            or receipt["approved_payload_sha256"] != approved_sha
            or receipt["previous_sha256"] != expected_sha):
            return ["save summary does not match the trusted approved receipt"]
        if summary.get("idempotent") is True or "current_sha256" in summary or "is_current" in summary:
            if (summary.get("current_sha256") != latest_sha
                or summary.get("is_current") is not (receipt["replacement_sha256"] == latest_sha)):
                return ["idempotent save summary does not match the latest canonical state"]
        active = _active_path(gold_dir, paper_id, annotator)
        if summary.get("annotation_path") != str(active) or summary.get("replacement_sha256") != receipt["replacement_sha256"]:
            return ["save summary path or SHA differs from its receipt"]
        current = state.read_active(active)
        if current is None or state.digest_bytes(current) != latest_sha or active.with_suffix(".yaml").exists():
            return ["current canonical does not match the latest trusted receipt"]
        latest_document = _load_json_bytes(current, label="current saved Gold")
        model = _validate_contribution_document(latest_document, paper_id=paper_id, annotator=annotator, label="current saved Gold")
        if contribution_gold_json_document(model) != latest_document:
            return ["current canonical does not pass normalization/canary validation"]
        reread, _ = state.target_state(context, context_dir, paper_id, annotator)
        if reread != ledger:
            return ["save ledger changed during receipt validation; retry verification"]
        return []
    except Exception as error:
        return [f"save receipt failed validation: {type(error).__name__}: {error}"]


def save_contribution_annotation(
    *, gold_dir: Path, work_dir: Path, context_id: str, paper_id: str, annotator: str,
    draft: dict[str, Any], approved_payload_sha256: str, expected_current_sha256: str | None,
    expert_approved: bool, gold_private: bool, supersede: bool, save_attempt_id: str,
    approved_by: str | None = None, retain_migration_work: bool = True,
) -> dict[str, Any]:
    """Save one exact approved snapshot using a runtime-owned receipt chain.

    ``None`` is the explicit absent predecessor for a first create only.
    A receipt is provenance, never authorization for a later draft. Prepared
    attempts roll back on recovery; committed attempts are idempotent. Neither
    saved intermediate bytes nor receipts are automatically cleaned up.
    """

    from datetime import datetime, timezone
    from stella.benchmark import contribution_gold_save_state as state

    if gold_private is not True or expert_approved is not True:
        raise state.ContributionGoldSaveStateError("save requires gold_private and explicit expert approval")
    if not retain_migration_work:
        raise state.ContributionGoldSaveStateError("save context requires retained migration work")
    if approved_by is not None and approved_by != annotator:
        raise state.ContributionGoldSaveStateError("approved expert does not match annotation expert")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", save_attempt_id or ""):
        raise state.ContributionGoldSaveStateError("save attempt ID must be an explicit safe identifier")
    approved_sha = _validated_sha256(approved_payload_sha256, label="approved payload SHA")
    expected_sha = _validated_sha256(expected_current_sha256, label="expected current SHA") if expected_current_sha256 is not None else None
    annotation = validate_contribution_gold_annotation(draft, require_current=True)
    if annotation.arxiv_id != paper_id or annotation.annotator != annotator:
        raise state.ContributionGoldSaveStateError("approved draft identity mismatch")
    document = contribution_gold_json_document(annotation)
    if contribution_approved_payload_sha256(document) != approved_sha:
        raise state.ContributionGoldSaveStateError("approved payload SHA does not match the current draft")
    replacement = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    replacement_sha = _sha256_bytes(replacement)
    lint_warnings = lint_contribution_annotation(annotation)
    committed_summary: dict[str, Any] | None = None
    try:
        with state.held_save_lock(gold_dir=gold_dir, work_dir=work_dir, paper_id=paper_id, annotator=annotator):
            context, context_dir = state.load_save_context(gold_dir=gold_dir, work_dir=work_dir, context_id=context_id)
            ledger, target_dir = state.target_state(context, context_dir, paper_id, annotator)
            target = context["targets"][ledger["target"]]
            repo = Path(context["repo"])
            active = _active_path(gold_dir, paper_id, annotator)
            state.check_git_base(repo, context["base_commit"], target["relative_path"])
            if active.with_suffix(".yaml").exists():
                raise state.ContributionGoldSaveStateError("canonical must not have a YAML twin")
            predecessor = state.verify_chain(context, ledger, target_dir)
            if ledger.get("pending") is not None:
                raise state.ContributionGoldSaveStateError("recovery_required: prior prepared attempt must be recovered")
            current = state.read_active(active)
            current_sha = _sha256_bytes(current) if current is not None else None
            if current_sha != predecessor:
                raise state.ContributionGoldSaveStateError("active canonical differs from trusted predecessor; no matching receipt")
            matching = next((r for r in ledger["receipts"] if r["save_attempt_id"] == save_attempt_id), None)
            if matching is not None:
                if (matching["approved_payload_sha256"] != approved_sha or matching["previous_sha256"] != expected_sha or matching["replacement_sha256"] != replacement_sha):
                    raise state.ContributionGoldSaveStateError("save attempt ID was already used for different approved content")
                if matching["previous_sha256"] is not None and supersede is not True:
                    raise state.ContributionGoldSaveStateError("revision requires supersede authority")
                committed_summary = _receipt_summary(matching, active, idempotent=True, lint_warnings=lint_warnings)
                committed_summary["current_sha256"] = current_sha
                committed_summary["is_current"] = current_sha == matching["replacement_sha256"]
                return committed_summary
            if save_attempt_id in ledger["aborted"]:
                raise state.ContributionGoldSaveStateError("rolled-back attempt requires a new approval attempt ID")
            if expected_sha != predecessor:
                raise state.ContributionGoldSaveStateError("expected current SHA differs from trusted predecessor")
            if predecessor is not None and supersede is not True:
                raise state.ContributionGoldSaveStateError("revision requires supersede authority")
            if replacement == current:
                raise state.ContributionGoldSaveStateError("approved content is unchanged; no new save was made")
            audit = _audit_snapshot(Path(context["work_dir"]), paper_id, annotator)
            if current is not None:
                state.preserve_bytes(target_dir, current)
            state.preserve_bytes(target_dir, replacement)
            receipt = {
                "version": 1, "context_id": context_id, "target": ledger["target"],
                "save_attempt_id": save_attempt_id, "sequence": len(ledger["receipts"]) + 1,
                "base_commit": context["base_commit"], "previous_sha256": predecessor,
                "replacement_sha256": replacement_sha, "approved_payload_sha256": approved_sha,
                "approved_by": annotator, "expert_review_scope": "paper_level",
                "approved_at": datetime.now(timezone.utc).isoformat(), "source_schema": document["schema"],
                "parent_receipt_sha256": ledger["receipts"][-1]["record_sha256"] if ledger["receipts"] else None,
                "retained_audit_sha256": audit,
            }
            receipt["record_sha256"] = state.record_digest(receipt)
            prepared = {**ledger, "pending": receipt}
            state.save_ledger(target_dir, prepared)
            try:
                state.check_git_base(repo, context["base_commit"], target["relative_path"])
                if state.read_active(active) != current:
                    raise state.ContributionGoldSaveStateError("active canonical drifted before replacement")
                if current is None:
                    _create_canonical_bytes(active, replacement)
                else:
                    _atomic_replace_bytes(active, replacement)
                if state.read_active(active) != replacement:
                    raise state.ContributionGoldSaveStateError("replacement did not persist exact bytes")
                saved_document = _load_json_bytes(active.read_bytes(), label="saved Gold")
                saved_model = _validate_contribution_document(saved_document, paper_id=paper_id, annotator=annotator, label="saved Gold")
                if (contribution_gold_json_document(saved_model) != document
                    or contribution_approved_payload_sha256(saved_document) != approved_sha
                    or active.with_suffix(".yaml").exists()
                    or _audit_snapshot(Path(context["work_dir"]), paper_id, annotator) != audit):
                    raise state.ContributionGoldSaveStateError("saved annotation failed its approval/audit gate")
                state.check_git_base(repo, context["base_commit"], target["relative_path"])
                committed = {**ledger, "pending": None, "receipts": [*ledger["receipts"], receipt]}
                state.save_ledger(target_dir, committed)
                committed_summary = _receipt_summary(receipt, active, lint_warnings=lint_warnings)
            except Exception as error:
                # A post-rename exception may occur after the durable ledger
                # commit. Never overwrite that committed state during cleanup.
                disk, _ = state.target_state(context, context_dir, paper_id, annotator)
                if any(item.get("record_sha256") == receipt["record_sha256"] for item in disk["receipts"]):
                    state.verify_chain(context, disk, target_dir)
                    committed_summary = _receipt_summary(receipt, active, lint_warnings=lint_warnings)
                    committed_summary["warnings"] = [f"committed save needs state inspection: {type(error).__name__}"]
                else:
                    _recover_pending(context=context, ledger=disk, directory=target_dir, active=active)
                    raise
        assert committed_summary is not None
        return committed_summary
    except Exception as error:
        if committed_summary is not None:
            committed_summary.setdefault("warnings", []).append(f"committed save cleanup pending: {type(error).__name__}")
            return committed_summary
        raise
