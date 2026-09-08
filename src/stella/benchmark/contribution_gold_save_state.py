"""Private, Git-rooted save contexts for explicitly approved Gold revisions.

These records provide local transaction provenance, not human authentication.
Only runtime-generated context IDs are accepted. Client receipts are never
imported. Exact intermediate bytes remain in the ignored private work tree.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from stella.benchmark.contribution_gold_revision import (
    ContributionGoldRevisionError,
    _active_path,
    _atomic_replace_bytes,
    _fsync_directory,
    _git,
    _private_repo_root,
    _validate_contribution_document,
    _validated_sha256,
)
from stella.benchmark.gold import validate_annotator_handle
from stella.benchmark.hvs_contribution_gold import contribution_annotation_canary
from stella.benchmark.paths import validate_path_segment


class ContributionGoldSaveStateError(ContributionGoldRevisionError):
    """The transaction state cannot establish a safe predecessor."""


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def json_bytes(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def record_digest(value: dict[str, Any]) -> str:
    body = {key: item for key, item in value.items() if key != "record_sha256"}
    return digest_bytes(json_bytes(body))


def _read_record(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ContributionGoldSaveStateError("trusted save record is missing or unsafe")
    try:
        value = json.loads(path.read_bytes())
    except (ValueError, OSError) as error:
        raise ContributionGoldSaveStateError("trusted save record is unreadable") from error
    if not isinstance(value, dict) or value.get("record_sha256") != record_digest(value):
        raise ContributionGoldSaveStateError("trusted save record checksum mismatch")
    return value


def _write_record(path: Path, value: dict[str, Any]) -> None:
    document = dict(value)
    document["record_sha256"] = record_digest(document)
    _atomic_replace_bytes(path, json_bytes(document))
    path.chmod(0o600)


def _no_symlinks(path: Path) -> Path:
    absolute = Path(os.path.abspath(Path(path).expanduser()))
    for part in (absolute, *absolute.parents):
        if part.is_symlink():
            # macOS exposes its temporary directories through these OS-owned
            # aliases. User-controlled links inside a repository stay banned.
            if str(part) in ("/var", "/tmp") and str(part.resolve()) == "/private" + str(part):
                continue
            raise ContributionGoldSaveStateError("save paths must not contain symlinks")
    return absolute.resolve()


def private_paths(gold_dir: Path, work_dir: Path) -> tuple[Path, Path, Path]:
    gold = _no_symlinks(gold_dir)
    work = _no_symlinks(work_dir)
    repo = _private_repo_root(gold)
    try:
        relative = work.relative_to(repo)
    except ValueError as error:
        raise ContributionGoldSaveStateError("save work tree must be inside private Git") from error
    if not relative.parts or work == gold or gold in work.parents or work in gold.parents:
        raise ContributionGoldSaveStateError("save work tree must be outside active Gold")
    probe = (relative / ".save-contexts" / "ignored-probe").as_posix()
    if _git(repo, "check-ignore", "-q", "--", probe).returncode != 0:
        raise ContributionGoldSaveStateError("save work tree must be private Git ignored")
    if _git(repo, "ls-files", "--", relative.as_posix()).stdout:
        raise ContributionGoldSaveStateError("save work tree contains Git-tracked files")
    return repo, gold, work


@contextmanager
def held_save_lock(*, gold_dir: Path, work_dir: Path, paper_id: str, annotator: str) -> Iterator[None]:
    """A persistent lock inode; OS releases its advisory lock after a crash."""

    _, _, work = private_paths(gold_dir, work_dir)
    paper = validate_path_segment(paper_id, "paper id")
    expert = validate_annotator_handle(annotator)
    path = _no_symlinks(work / paper / "locks" / f"save_{expert}.lock")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ContributionGoldSaveStateError("another Gold save holds the paper lock") from error
        yield
    finally:
        os.close(descriptor)


def git_head(repo: Path) -> str:
    result = _git(repo, "rev-parse", "--verify", "HEAD")
    if result.returncode:
        raise ContributionGoldSaveStateError("save context requires an existing private Git HEAD")
    return result.stdout.decode().strip()


def target_key(paper_id: str, annotator: str) -> str:
    return f"{validate_path_segment(paper_id, 'paper id')}/{validate_annotator_handle(annotator)}"


def check_git_base(repo: Path, head: str, relative: str) -> None:
    if git_head(repo) != head:
        raise ContributionGoldSaveStateError("private Git HEAD drifted from save context")
    if _git(repo, "diff", "--cached", "--quiet", head, "--", relative).returncode:
        raise ContributionGoldSaveStateError("canonical Git index drifted from save context")


def read_active(path: Path) -> bytes | None:
    _no_symlinks(path)
    if not path.exists():
        return None
    if not path.is_file():
        raise ContributionGoldSaveStateError("canonical path is not a regular file")
    return path.read_bytes()


def prepare_save_context(
    *, gold_dir: Path, work_dir: Path, targets: list[tuple[str, str]],
    gold_private: bool = False, approved_baseline_sha256: dict[str, str] | None = None,
    expert_approved: bool = False,
) -> dict[str, Any]:
    """Freeze Git/absent targets or explicitly adopt exact current bytes.

    Adoption records approval of the current starting state only. It neither
    invents historical save receipts nor approves any subsequent replacement.
    Active canonical files and the Git index/HEAD are never written here.
    """

    if gold_private is not True:
        raise ContributionGoldSaveStateError("preparing save context requires gold_private authority")
    if not targets:
        raise ContributionGoldSaveStateError("save context requires explicit targets")
    pins = dict(approved_baseline_sha256 or {})
    keys = [target_key(paper, expert) for paper, expert in targets]
    if len(keys) != len(set(keys)):
        raise ContributionGoldSaveStateError("duplicate save context target")
    if set(pins) - set(keys):
        raise ContributionGoldSaveStateError("adoption mapping contains targets outside the save context")
    if pins and expert_approved is not True:
        raise ContributionGoldSaveStateError("baseline adoption requires explicit expert approval")
    pins = {key: _validated_sha256(value, label="approved baseline SHA") for key, value in pins.items()}
    repo, gold, work = private_paths(gold_dir, work_dir)
    head = git_head(repo)
    baseline: dict[str, Any] = {}
    adopted_bytes: dict[str, bytes] = {}
    snapshots: dict[str, bytes | None] = {}
    with ExitStack() as locks:
        for paper, expert in sorted(targets):
            locks.enter_context(held_save_lock(gold_dir=gold, work_dir=work, paper_id=paper, annotator=expert))
        for paper, expert in targets:
            key = target_key(paper, expert)
            active = _active_path(gold, paper, expert)
            relative = active.relative_to(repo).as_posix()
            check_git_base(repo, head, relative)
            if active.with_suffix(".yaml").exists():
                raise ContributionGoldSaveStateError("canonical must not have a YAML twin")
            current = read_active(active)
            tree = _git(repo, "ls-tree", head, "--", relative)
            if tree.returncode:
                raise ContributionGoldSaveStateError("cannot inspect Git baseline target")
            committed_bytes = None
            if tree.stdout:
                committed = _git(repo, "show", f"{head}:{relative}")
                if committed.returncode:
                    raise ContributionGoldSaveStateError("cannot read Git baseline target")
                committed_bytes = committed.stdout
            needs_adoption = current != committed_bytes
            if needs_adoption and key not in pins:
                if committed_bytes is not None:
                    raise ContributionGoldSaveStateError("canonical must match private Git HEAD; no trusted receipt exists")
                raise ContributionGoldSaveStateError("uncommitted canonical has no trusted save receipt")
            if key in pins and (not needs_adoption or current is None):
                raise ContributionGoldSaveStateError("adoption mapping must exactly cover existing dirty/untracked targets")
            current_sha = digest_bytes(current) if current is not None else None
            entry = {
                "relative_path": relative, "sha256": current_sha,
                "baseline_kind": "git_committed" if current is not None else "absent",
                "original_git_sha256": digest_bytes(committed_bytes) if committed_bytes is not None else None,
                "git_base_commit": head,
            }
            if needs_adoption:
                if current_sha != pins[key]:
                    raise ContributionGoldSaveStateError("active canonical drifted from approved baseline SHA")
                assert current is not None
                document = _validated_adopted_document(current, paper, expert)
                entry.update({
                    "baseline_kind": "expert_adopted", "adopted_by": expert,
                    "expert_review_scope": "paper_level", "adoption_scope": "current_starting_state",
                    "adopted_at": datetime.now(timezone.utc).isoformat(),
                    "source_schema": document["schema"],
                })
                adopted_bytes[key] = current
            elif current is not None:
                _validate_contribution_document(json.loads(current), paper_id=paper, annotator=expert, label="baseline Gold")
            baseline[key] = entry
            snapshots[key] = current
        if set(adopted_bytes) != set(pins):
            raise ContributionGoldSaveStateError("adoption mapping does not exactly cover adopted targets")
        for paper, expert in targets:
            key = target_key(paper, expert)
            check_git_base(repo, head, baseline[key]["relative_path"])
            if read_active(_active_path(gold, paper, expert)) != snapshots[key]:
                raise ContributionGoldSaveStateError("active canonical drifted during context preparation")
        context_id = secrets.token_hex(16)
        directory = _no_symlinks(work / ".save-contexts" / context_id)
        directory.mkdir(parents=True, exist_ok=False, mode=0o700)
        for key, payload in adopted_bytes.items():
            paper, expert = key.split("/", 1)
            preserve_bytes(directory / paper / expert, payload)
        document = {"version": 1, "context_id": context_id, "repo": str(repo), "gold_dir": str(gold), "work_dir": str(work), "base_commit": head, "targets": baseline}
        _write_record(directory / "context.json", document)
    return document


def _validated_adopted_document(payload: bytes, paper_id: str, annotator: str) -> dict[str, Any]:
    try:
        document = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as error:
        raise ContributionGoldSaveStateError("adopted baseline is not valid JSON") from error
    _validate_contribution_document(document, paper_id=paper_id, annotator=annotator, label="adopted baseline Gold")
    if document.get("canary") != contribution_annotation_canary(document):
        raise ContributionGoldSaveStateError("adopted baseline canary does not match its exact document")
    return document


def _checked_baseline(context: dict[str, Any], key: str) -> dict[str, Any]:
    """Validate target metadata before using any declared path for Git IO."""

    baseline = context["targets"][key]
    if not isinstance(baseline, dict):
        raise ContributionGoldSaveStateError("invalid save target metadata")
    paper, expert = key.split("/", 1)
    expected = _active_path(Path(context["gold_dir"]), paper, expert).relative_to(Path(context["repo"])).as_posix()
    if baseline.get("relative_path") != expected:
        raise ContributionGoldSaveStateError("save target path does not match its paper/expert")
    kind = baseline.get("baseline_kind")
    if kind not in (None, "git_committed", "absent", "expert_adopted"):
        raise ContributionGoldSaveStateError("unknown save baseline kind")
    if baseline.get("git_base_commit", context["base_commit"]) != context["base_commit"]:
        raise ContributionGoldSaveStateError("save target Git baseline mismatch")
    adoption_fields = {"adopted_by", "expert_review_scope", "adoption_scope", "adopted_at", "source_schema"}
    if kind != "expert_adopted" and adoption_fields.intersection(baseline):
        raise ContributionGoldSaveStateError("adoption metadata requires an expert_adopted baseline")
    return baseline


def verify_adopted_baseline(context: dict[str, Any], key: str, directory: Path) -> None:
    """Read-only verification of the Git anchor and any current-state adoption."""

    baseline = _checked_baseline(context, key)
    paper, expert = key.split("/", 1)
    repo = Path(context["repo"])
    relative = baseline["relative_path"]
    tree = _git(repo, "ls-tree", context["base_commit"], "--", relative)
    if tree.returncode:
        raise ContributionGoldSaveStateError("cannot verify adoption Git baseline")
    original_sha = None
    if tree.stdout:
        committed = _git(repo, "show", f"{context['base_commit']}:{relative}")
        if committed.returncode:
            raise ContributionGoldSaveStateError("cannot verify adoption Git blob")
        original_sha = digest_bytes(committed.stdout)
    if baseline.get("original_git_sha256", original_sha) != original_sha:
        raise ContributionGoldSaveStateError("adopted baseline original Git SHA mismatch")
    kind = baseline.get("baseline_kind")
    if kind != "expert_adopted":
        if (baseline.get("sha256") != original_sha
            or kind == "absent" and original_sha is not None
            or kind == "git_committed" and original_sha is None):
            raise ContributionGoldSaveStateError("save baseline SHA does not match its Git anchor")
        return
    payload = preserved_bytes(directory, baseline.get("sha256"))
    document = _validated_adopted_document(payload, paper, expert)
    if (baseline.get("git_base_commit") != context["base_commit"]
        or "original_git_sha256" not in baseline
        or baseline.get("adopted_by") != expert
        or baseline.get("expert_review_scope") != "paper_level"
        or baseline.get("adoption_scope") != "current_starting_state"
        or baseline.get("source_schema") != document["schema"]):
        raise ContributionGoldSaveStateError("adopted baseline approval metadata mismatch")
    try:
        timestamp = datetime.fromisoformat(baseline["adopted_at"])
        if timestamp.utcoffset() != timezone.utc.utcoffset(timestamp):
            raise ValueError("adoption time must be UTC")
    except (KeyError, TypeError, ValueError) as error:
        raise ContributionGoldSaveStateError("adopted baseline timestamp is invalid") from error


def load_save_context(*, gold_dir: Path, work_dir: Path, context_id: str) -> tuple[dict[str, Any], Path]:
    repo, gold, work = private_paths(gold_dir, work_dir)
    if not re.fullmatch(r"[0-9a-f]{32}", context_id or ""):
        raise ContributionGoldSaveStateError("invalid runtime save context ID")
    directory = _no_symlinks(work / ".save-contexts" / context_id)
    value = _read_record(directory / "context.json")
    expected = {"version": 1, "context_id": context_id, "repo": str(repo), "gold_dir": str(gold), "work_dir": str(work)}
    if any(value.get(key) != item for key, item in expected.items()) or not isinstance(value.get("targets"), dict):
        raise ContributionGoldSaveStateError("save context identity mismatch")
    return value, directory


def target_state(context: dict[str, Any], directory: Path, paper_id: str, annotator: str) -> tuple[dict[str, Any], Path]:
    key = target_key(paper_id, annotator)
    if key not in context["targets"]:
        raise ContributionGoldSaveStateError("paper/expert is outside save context")
    _checked_baseline(context, key)
    target_dir = _no_symlinks(directory / paper_id / annotator)
    path = target_dir / "state.json"
    if path.exists():
        value = _read_record(path)
        if value.get("version") != 1 or value.get("context_id") != context["context_id"] or value.get("target") != key:
            raise ContributionGoldSaveStateError("save ledger identity mismatch")
    else:
        value = {"version": 1, "context_id": context["context_id"], "target": key, "receipts": [], "pending": None, "aborted": []}
    if not isinstance(value.get("receipts"), list) or not isinstance(value.get("aborted"), list):
        raise ContributionGoldSaveStateError("invalid save ledger")
    return value, target_dir


def save_ledger(directory: Path, ledger: dict[str, Any]) -> None:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_record(directory / "state.json", ledger)


def preserve_bytes(directory: Path, payload: bytes) -> str:
    sha = digest_bytes(payload)
    objects = _no_symlinks(directory / "objects")
    objects.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = objects / f"{sha}.json"
    if path.exists():
        if path.is_symlink() or path.read_bytes() != payload:
            raise ContributionGoldSaveStateError("preserved canonical bytes are corrupt")
        return sha
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    _fsync_directory(objects)
    return sha


def preserved_bytes(directory: Path, sha: str) -> bytes:
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ContributionGoldSaveStateError("invalid preserved SHA")
    path = _no_symlinks(directory / "objects" / f"{sha}.json")
    if not path.is_file():
        raise ContributionGoldSaveStateError("preserved canonical bytes are missing")
    payload = path.read_bytes()
    if digest_bytes(payload) != sha:
        raise ContributionGoldSaveStateError("preserved canonical bytes are corrupt")
    return payload


def verify_chain(context: dict[str, Any], ledger: dict[str, Any], directory: Path) -> str | None:
    from stella.benchmark.contribution_gold_revision import contribution_approved_payload_sha256

    verify_adopted_baseline(context, ledger["target"], directory)
    predecessor = context["targets"][ledger["target"]]["sha256"]
    parent = None
    seen = set()
    for sequence, receipt in enumerate(ledger["receipts"], 1):
        if not isinstance(receipt, dict) or receipt.get("record_sha256") != record_digest(receipt):
            raise ContributionGoldSaveStateError("receipt checksum mismatch")
        if (receipt.get("context_id") != context["context_id"] or receipt.get("target") != ledger["target"] or receipt.get("sequence") != sequence or receipt.get("parent_receipt_sha256") != parent or receipt.get("previous_sha256") != predecessor or receipt.get("save_attempt_id") in seen or receipt.get("expert_review_scope") != "paper_level" or receipt.get("approved_by") != ledger["target"].split("/", 1)[1]):
            raise ContributionGoldSaveStateError("receipt chain mismatch")
        if predecessor is not None:
            preserved_bytes(directory, predecessor)
        replacement = preserved_bytes(directory, receipt.get("replacement_sha256"))
        document = json.loads(replacement)
        paper, expert = ledger["target"].split("/", 1)
        _validate_contribution_document(document, paper_id=paper, annotator=expert, label="receipt Gold")
        if (receipt.get("base_commit") != context["base_commit"]
            or receipt.get("source_schema") != document["schema"]
            or receipt.get("approved_payload_sha256") != contribution_approved_payload_sha256(document, require_current=False)
            or not isinstance(receipt.get("approved_at"), str) or not receipt["approved_at"]):
            raise ContributionGoldSaveStateError("receipt approval payload mismatch")
        seen.add(receipt["save_attempt_id"])
        predecessor = receipt["replacement_sha256"]
        parent = receipt["record_sha256"]
    return predecessor
