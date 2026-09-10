"""Operation adapter for the unified workflow runtime.

``run_paper`` executes the contribution chain for one paper inside one fresh
worker process, publishes the canonical document under ``literature/``
atomically, and enforces the explicit supersede authority for replacing an
existing canonical artifact. Provider transports are injected: a scripted
transcript (``STELLA_WORKER_TRANSCRIPT``) is the offline/testing path; no
provider-specific behavior is hard-coded here.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from stella.lit.extraction.method_config import HvsContributionMethodConfig
from stella.lit.extraction.paper_runner import run_contribution_paper
from stella.lit.extraction.provider_execution import (
    ObservingTransport,
    build_execution_transports,
)
from stella.lit.extraction.production import load_frozen_execution
from stella.lit.extraction.run_policy import (
    new_contribution_run_id,
    reserve_contribution_run_dir,
    reserve_workflow_contribution_run_dir,
)
from stella.lit.extraction.transport import (
    TransportExhausted,
)
from stella.lit.hvs_contribution_models import (
    validate_literature_hvs_contributions_document,
)

CANONICAL_FILENAME = "literature_hvs_contributions.json"


def canonical_path(root: Path, paper_id: str) -> Path:
    return Path(root) / "literature" / paper_id / CANONICAL_FILENAME


def supersede_guard(
    root: Path, paper_id: str, payload: dict[str, Any]
) -> str | None:
    """Return the previous canonical hash, or fail closed without authority."""

    target = canonical_path(root, paper_id)
    if not target.exists():
        return None
    authorities = (payload.get("authorities") or {}).get("supersede", False)
    if not authorities:
        raise PermissionError(
            f"replacing {target} requires explicit supersede authority"
        )
    return hashlib.sha256(target.read_bytes()).hexdigest()


def publish_canonical_document(
    root: Path, paper_id: str, source: Path, *, allow_replace: bool = False
) -> str:
    """Validate and atomically publish the canonical contribution document."""

    payload = json.loads(Path(source).read_text(encoding="utf-8"))
    validate_literature_hvs_contributions_document(payload, require_current=True)
    target = canonical_path(root, paper_id)
    if target.exists() and not allow_replace:
        raise PermissionError(
            f"canonical document already exists at {target}; supersede authority "
            "is enforced by supersede_guard before publication"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    temporary.replace(target)
    return str(target)


def run_paper(
    payload: dict[str, Any],
    *,
    root: Path,
    paper_id: str | None = None,
) -> dict[str, Any]:
    """One-paper contribution extraction operation adapter."""

    from stella.workflows import operation_failed

    if paper_id is None:
        return operation_failed(
            "run_paper requires a paper-scoped worker", kind="precondition"
        )
    authorities = payload.get("authorities") or {}
    if not authorities.get("llm"):
        return operation_failed(
            "contribution extraction requires the llm authority",
            kind="authority",
            blockers=["llm"],
        )
    output_mode = payload.get("contribution_output", "canonical")
    stop_after = payload.get("contribution_stop_after", "quantities")
    if output_mode not in ("canonical", "run_only") or stop_after not in ("roster", "quantities"):
        return operation_failed("invalid contribution execution mode", kind="validation")
    if stop_after == "roster" and output_mode != "run_only":
        return operation_failed("roster-only requires run_only", kind="validation")
    try:
        previous_sha256 = supersede_guard(root, paper_id, payload) if output_mode == "canonical" else None
    except PermissionError as error:
        return operation_failed(
            str(error), kind="authority", blockers=["supersede"]
        )
    from stella.lit.session_injection import (
        load_session,
        session_method_config,
        session_model_responses,
    )

    # Unified production workflows load only their parent-side freeze. The
    # environment config remains as a direct-adapter test compatibility path.
    config_payload = payload.get("method")
    config_path = os.environ.get("STELLA_WORKER_METHOD_CONFIG")
    transcript_path = os.environ.get("STELLA_WORKER_TRANSCRIPT")
    try:
        session = load_session()
    except (OSError, ValueError) as error:
        return operation_failed(
            f"invalid test session: {error}", kind="validation"
        )
    transcript_file = Path(transcript_path) if transcript_path else None
    if transcript_file is not None and transcript_file.is_dir():
        transcript_file = transcript_file / f"{paper_id}.json"
    outer_run_id = str(payload.get("run_id") or "")
    frozen_path = (
        Path(root)
        / "runs"
        / "literature_pipeline"
        / outer_run_id
        / "method_config.json"
    )
    try:
        if outer_run_id and frozen_path.is_file():
            config, execution_policy = load_frozen_execution(
                Path(root), payload, paper_id
            )
        else:
            if config_payload is None:
                session_method = session_method_config(session)
                if session_method:
                    config_payload = session_method
            if config_payload is None and not config_path:
                raise ValueError(
                    "the production method must be frozen before extraction"
                )
            execution_policy = payload.get("execution_policy") or {}
        if outer_run_id and frozen_path.is_file():
            pass
        elif config_payload is not None:
            config = HvsContributionMethodConfig.model_validate(config_payload)
        else:
            config = HvsContributionMethodConfig.model_validate(
                json.loads(Path(config_path).read_text(encoding="utf-8"))
            )
    except Exception as error:  # noqa: BLE001 - surfaced as structured failure
        return operation_failed(
            f"invalid frozen method configuration: {error}", kind="validation"
        )
    try:
        responses = (
            session_model_responses(session, paper_id)
            if session is not None
            else None
        )
        bundle = build_execution_transports(
            config,
            execution_policy,
            root=Path(root),
            session_model_responses=responses,
            transcript_path=str(transcript_file) if transcript_file else None,
        )
        transport = bundle.transport
    except Exception as error:  # noqa: BLE001
        return operation_failed(
            f"transport construction failed: {error}", kind="precondition"
        )
    run_id = os.environ.get("STELLA_WORKER_CONTRIBUTION_RUN_ID") or (
        f"production-{outer_run_id}-{paper_id}" if outer_run_id and frozen_path.is_file()
        else new_contribution_run_id()
    )
    try:
        if outer_run_id and frozen_path.is_file():
            run_dir = reserve_workflow_contribution_run_dir(
                Path(root), "literature_pipeline", outer_run_id, run_id
            )
        else:
            run_dir = reserve_contribution_run_dir(Path(root), run_id)
        method_copy = run_dir / "method_config.json"
        method_copy.write_text(
            json.dumps(
                config.model_dump(mode="json", by_alias=True)
                | {"method_fingerprint": config.method_fingerprint()},
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        result = run_contribution_paper(
            Path(root),
            run_id,
            paper_id,
            stop_after=stop_after,
            config=config,
            transport=transport,
            sleep=(lambda _: None)
            if responses is not None or transcript_file is not None
            else time.sleep,
            quantity_transport_factory=bundle.quantity_transport_factory,
            quantity_concurrency=bundle.quantity_concurrency,
            run_dir=run_dir,
        )
    except TransportExhausted as error:
        # The provider session ran out of answers (quota/exhaustion in the
        # injected transport): a resumable network failure, not a scientific
        # rejection.
        return operation_failed(
            f"provider transport exhausted: {error}", kind="network"
        )
    except Exception as error:  # noqa: BLE001 - one paper never aborts the run
        return operation_failed(
            f"contribution extraction failed: {error}", kind="internal"
        )
    if result["status"] not in ("complete", "partial"):
        if transport.network_failures:
            return operation_failed(
                "provider transport failed: "
                + "; ".join(transport.network_failures[:3]),
                kind="network",
                paper_id=paper_id,
                next_action="resume the run after the provider recovers",
            )
    if output_mode == "run_only":
        artifact_path = result.get("roster_path") if stop_after == "roster" else result.get("canonical_path")
        if result["status"] in ("complete", "partial") and artifact_path and Path(artifact_path).is_file():
            return {
                "status": result["status"], "paper_id": paper_id,
                "artifacts": [artifact_path],
                "detail": {"contribution_run_id": run_id, "output_mode": "run_only",
                           "completed_through": stop_after},
            }
        return operation_failed("diagnostic extraction did not complete; inspect saved run artifacts",
                                kind="validation", paper_id=paper_id, artifacts=[str(run_dir)])
    source = Path(result["canonical_path"])
    if result["status"] in ("complete", "partial") and source.is_file():
        try:
            published = publish_canonical_document(
                root, paper_id, source, allow_replace=previous_sha256 is not None
            )
        except PermissionError as error:
            return operation_failed(str(error), kind="authority")
        outcome: dict[str, Any] = {
            "status": result["status"],
            "paper_id": paper_id,
            "artifacts": [published],
            "detail": {
                "superseded_previous_sha256": previous_sha256,
                "contribution_run_id": run_id,
            },
        }
        return outcome
    return operation_failed(
        f"no validated canonical document was produced ({result['status']})",
        kind="internal",
        paper_id=paper_id,
    )


def validate_paper_result(
    payload: dict[str, Any], result: dict[str, Any], *, root: Path
) -> list[str]:
    """A completed extraction must publish a valid canonical document."""

    if result.get("status") not in ("complete", "partial"):
        return []
    if payload.get("contribution_output", "canonical") == "run_only":
        artifacts = result.get("artifacts") or []
        if len(artifacts) != 1:
            return ["run_only extraction must identify one result artifact"]
        path = Path(artifacts[0]).resolve()
        expected_root = (Path(root) / "runs" / "literature_pipeline" / str(payload.get("run_id"))).resolve()
        if not path.is_relative_to(expected_root):
            return ["run_only artifact escaped the frozen workflow run"]
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("contribution_stop_after", "quantities") == "roster":
                from stella.schema_registry import require_schema
                require_schema(document, "hvs_contribution_extraction.roster_final", require_current=True)
                if document.get("status") != "roster_complete":
                    return ["roster-only success requires a complete validated roster"]
            else:
                validate_literature_hvs_contributions_document(document, require_current=True)
        except (OSError, ValueError) as error:
            return [f"invalid run_only artifact: {error}"]
        return []
    paper_id = result.get("paper_id")
    if paper_id is None:
        return ["contribution result does not identify its paper"]
    path = canonical_path(Path(root), paper_id)
    if not path.is_file():
        return [f"extraction reported success but {path} is missing"]
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        return [f"canonical document is not parseable: {error}"]
    try:
        validate_literature_hvs_contributions_document(
            document, require_current=True
        )
    except Exception as error:  # noqa: BLE001 - validator contract
        return [f"canonical document failed schema validation: {error}"]
    return []
