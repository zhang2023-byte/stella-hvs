"""Value-free workflow adapters for private controlled Gold save contexts."""

from __future__ import annotations

import os
import json
import re
from pathlib import Path

from stella.workflows import operation_complete, operation_failed


def _paths():
    from stella.benchmark.hvs_contribution_gold_form import _annotation_work_dir

    configured = os.environ.get("STELLA_GOLD_DIR")
    if not configured:
        raise ValueError("STELLA_GOLD_DIR is required")
    return Path(configured).expanduser(), _annotation_work_dir()


def prepare_context(payload: dict, *, root: Path, paper_id: str | None = None) -> dict:
    """Freeze an explicit cohort baseline; context preparation is not approval."""
    if not (payload.get("authorities") or {}).get("gold_private"):
        return operation_failed("save context requires private Gold authority", kind="authority", blockers=["gold_private"])
    from stella.benchmark.contribution_gold_save_state import prepare_save_context, target_key

    try:
        gold, work = _paths()
        run_id = str(payload.get("run_id") or "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", run_id):
            raise ValueError("a workflow-owned run ID is required")
        context = prepare_save_context(
            gold_dir=gold, work_dir=work,
            targets=[(paper, payload.get("expert", "")) for paper in payload.get("papers") or []],
            gold_private=True,
            approved_baseline_sha256={
                target_key(paper, payload.get("expert", "")): sha
                for paper, sha in (payload.get("approved_baseline_sha256") or {}).items()
            },
            expert_approved=payload.get("expert_approved") is True,
        )
    except (OSError, ValueError):
        return operation_failed("save context requires safe private paths and a verified baseline; uncommitted targets additionally require explicit starting-state approval and exact hashes", kind="precondition")
    result = operation_complete(
        save_context_id=context["context_id"], base_commit=context["base_commit"],
        targets=context["targets"],
    )
    # Workflow-scoped results are otherwise reduced to a status in the runtime
    # event stream. Preserve the value-free handle for the next invocation.
    receipt = Path(root) / "runs" / "gold_annotation" / run_id / "save_context.json"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    with receipt.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return result


def validate_context(payload: dict, result: dict, *, root: Path) -> list[str]:
    if result.get("status") != "complete":
        return []
    if not (payload.get("authorities") or {}).get("gold_private"):
        return ["private Gold authority is required to verify a context"]
    from stella.benchmark.contribution_gold_save_state import load_save_context, target_key, verify_adopted_baseline

    detail = result.get("detail") or {}
    try:
        gold, work = _paths()
        context, directory = load_save_context(gold_dir=gold, work_dir=work, context_id=detail["save_context_id"])
        expected = {target_key(paper, payload["expert"]) for paper in payload["papers"]}
        if (context["base_commit"] != detail.get("base_commit")
            or context["targets"] != detail.get("targets")
            or set(context["targets"]) != expected):
            return ["save context receipt does not match the requested baseline and targets"]
        for key in expected:
            verify_adopted_baseline(context, key, directory / key)
    except (KeyError, OSError, ValueError):
        return ["save context receipt cannot be verified"]
    return []


def save_in_context(payload: dict, *, paper_id: str, draft: dict) -> dict:
    from stella.benchmark.contribution_gold_revision import save_contribution_annotation

    try:
        gold, work = _paths()
        authorities = payload.get("authorities") or {}
        summary = save_contribution_annotation(
            gold_dir=gold, work_dir=work,
            context_id=payload["save_context_id"],
            paper_id=paper_id, annotator=payload["expert"], draft=draft,
            approved_payload_sha256=payload.get("approved_payload_sha256") or "",
            expected_current_sha256=payload.get("expected_current_sha256"),
            expert_approved=payload.get("expert_approved") is True,
            gold_private=authorities.get("gold_private") is True,
            supersede=authorities.get("supersede") is True,
            save_attempt_id=payload.get("save_attempt_id") or "",
            retain_migration_work=payload.get("retain_migration_work") is True,
        )
    except (OSError, ValueError):
        return operation_failed("controlled save rejected; verify the approved payload, current SHA, context baseline and private transaction state", kind="validation")
    # Lint text may contain private object names; keep it in the private receipt.
    summary.pop("lint_warnings", None)
    if isinstance(summary.get("receipt"), dict):
        summary["receipt"] = dict(summary["receipt"])
        summary["receipt"].pop("lint_warnings", None)
    return operation_complete(save=summary)


def recover_context(payload: dict, *, root: Path, paper_id: str | None = None) -> dict:
    """Explicitly restore the predecessor of an interrupted prepared save."""
    from stella.benchmark.contribution_gold_revision import recover_save_context

    if not paper_id or not (payload.get("authorities") or {}).get("gold_private"):
        return operation_failed("recovery requires one paper and private Gold authority", kind="authority")
    try:
        gold, work = _paths()
        result = recover_save_context(
            gold_dir=gold, work_dir=work, context_id=payload.get("save_context_id") or "",
            paper_id=paper_id, annotator=payload.get("expert") or "", gold_private=True,
        )
    except (OSError, ValueError):
        return operation_failed("private save recovery needs state inspection; no new content was approved", kind="validation")
    return operation_complete(recovery=result)


def validate_recovery(payload: dict, result: dict, *, root: Path) -> list[str]:
    if result.get("status") != "complete":
        return []
    if not (payload.get("authorities") or {}).get("gold_private"):
        return ["private Gold authority is required to verify recovery"]
    from stella.benchmark import contribution_gold_save_state as state

    try:
        gold, work = _paths()
        paper = result.get("paper_id") or payload["papers"][0]
        expert = payload["expert"]
        context, directory = state.load_save_context(gold_dir=gold, work_dir=work, context_id=payload["save_context_id"])
        key = state.target_key(paper, expert)
        ledger, target_dir = state.target_state(context, directory, paper, expert)
        state.check_git_base(Path(context["repo"]), context["base_commit"], context["targets"][key]["relative_path"])
        expected = state.verify_chain(context, ledger, target_dir)
        actual = state.read_active(gold / paper / f"annotation_{expert}.json")
        summary = (result.get("detail") or {}).get("recovery") or {}
        if (ledger.get("pending") is not None
            or summary.get("context_id") != context["context_id"]
            or summary.get("current_sha256") != expected
            or (state.digest_bytes(actual) if actual is not None else None) != expected):
            return ["recovered canonical does not match the trusted predecessor"]
    except (KeyError, OSError, ValueError):
        return ["private recovery receipt cannot be verified"]
    return []
