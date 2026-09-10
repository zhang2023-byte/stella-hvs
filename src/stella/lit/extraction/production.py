"""Immutable production freeze for archived-literature contribution runs."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from stella.lit.extraction.hashing import canonical_sha256
from stella.lit.extraction.method_config import HvsContributionMethodConfig
from stella.lit.extraction.run import freeze_contribution_components


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def production_run_dir(root: Path, payload: dict[str, Any]) -> Path:
    run_id = str(payload.get("run_id") or "")
    if not run_id:
        raise ValueError("literature production freeze requires the outer run id")
    return Path(root) / "runs" / "literature_pipeline" / run_id


def _runtime_hashes() -> dict[str, str]:
    package = Path(__file__).resolve().parents[2]
    names = (
        "lit/extraction/production.py",
        "lit/extraction/provider_execution.py",
        "lit/extraction/provider_rate_limit.py",
        "lit/extraction/runner.py",
        "lit/extraction/paper_runner.py",
        "lit/extraction/prepare.py",
        "lit/extraction/tex_graph.py",
        "workflow_runtime.py",
    )
    return {name: _sha256_file(package / name) for name in names}


def paper_input_record(root: Path, paper_id: str) -> dict[str, Any]:
    """Hash every archived file that can affect one production extraction."""

    paper_dir = Path(root) / "literature" / paper_id
    if not paper_dir.is_dir():
        raise ValueError(f"archived paper directory is missing: {paper_id}")
    paths: set[Path] = set()
    for name in (
        "arxiv.pdf",
        "audit.json",
        "catalog_review.json",
        "catalog_extraction.json",
        "paper_text.txt",
        "arxiv_text.txt",
    ):
        candidate = paper_dir / name
        if candidate.is_file():
            paths.add(candidate)
    for pattern in ("arxiv_source/**/*", "catalog_tables/**/*.ecsv"):
        paths.update(path for path in paper_dir.glob(pattern) if path.is_file())
    files = [
        {
            "path": path.relative_to(Path(root)).as_posix(),
            "sha256": _sha256_file(path),
            "bytes": path.stat().st_size,
        }
        for path in sorted(paths)
    ]
    if not files:
        raise ValueError(f"archived paper has no extractable inputs: {paper_id}")
    return {
        "arxiv_id": paper_id,
        "files": files,
        "input_sha256": canonical_sha256(files),
    }


def freeze_method(
    payload: dict[str, Any], *, root: Path, paper_id: str | None = None
) -> dict[str, Any]:
    """Freeze method, runtime, execution policy, and the exact paper inputs."""

    from stella.lit.session_injection import load_session, session_method_config
    from stella.workflows import operation_complete, operation_failed

    try:
        run_dir = production_run_dir(Path(root), payload)
        method_payload = payload.get("method")
        if method_payload is None:
            session = load_session()
            session_method = session_method_config(session)
            if session_method:
                method_payload = session_method
        if not method_payload and os.environ.get("STELLA_WORKER_METHOD_CONFIG"):
            method_payload = json.loads(
                Path(os.environ["STELLA_WORKER_METHOD_CONFIG"]).read_text(
                    encoding="utf-8"
                )
            )
        if not method_payload:
            raise ValueError(
                "production contribution extraction requires an explicit method"
            )
        config = HvsContributionMethodConfig.model_validate(method_payload)
        frozen = config.model_copy(
            update={
                "components": type(config.components)(
                    **freeze_contribution_components(Path(root))
                )
            }
        )
        frozen.assert_frozen()
        from stella.lit.extraction.structured_output import (
            resolve_structured_output_contract,
        )

        for route in (frozen.roster_model, frozen.quantity_model):
            resolve_structured_output_contract(
                model=str(route.model),
                provider={"only": [str(route.provider)]},
                mode=str(route.structured_output_mode),
            )
        papers = [str(item) for item in payload.get("papers") or []]
        input_records = []
        for item in papers:
            try:
                input_records.append(paper_input_record(Path(root), item))
            except ValueError as error:
                # A paper-local upstream failure must not prevent freezing the
                # valid papers in the same request. That paper remains
                # ineligible for extraction in the workflow runtime.
                input_records.append(
                    {
                        "arxiv_id": item,
                        "status": "input_unavailable",
                        "error": str(error),
                    }
                )
        manifest = {
            "schema": {"name": "literature_contribution_input_manifest", "version": 1},
            "generated_at": _utc_now(),
            "papers": input_records,
            "papers_sha256": canonical_sha256(input_records),
        }
        method_document = {
            "schema": {"name": "literature_contribution_method_config", "version": 1},
            "generated_at": _utc_now(),
            "method": frozen.model_dump(mode="json", by_alias=True),
            "method_fingerprint": frozen.method_fingerprint(),
            "execution_policy": payload.get("execution_policy") or {},
            "output_mode": payload.get("contribution_output", "canonical"),
            "stop_after": payload.get("contribution_stop_after", "quantities"),
            "runtime_implementation_sha256": _runtime_hashes(),
            "input_manifest_sha256": canonical_sha256(manifest),
        }
        _atomic_json(run_dir / "input_manifest.json", manifest)
        _atomic_json(run_dir / "method_config.json", method_document)
    except Exception as error:  # noqa: BLE001 - request-shaped validation error
        return operation_failed(
            f"production contribution freeze failed: {error}", kind="validation"
        )
    return operation_complete(
        artifacts=[
            str(run_dir / "method_config.json"),
            str(run_dir / "input_manifest.json"),
        ],
        method_fingerprint=frozen.method_fingerprint(),
        input_paper_count=len(input_records),
    )


def load_frozen_execution(
    root: Path, payload: dict[str, Any], paper_id: str
) -> tuple[HvsContributionMethodConfig, dict[str, Any]]:
    """Load and revalidate one production run before a provider call."""

    run_dir = production_run_dir(Path(root), payload)
    method_document = json.loads(
        (run_dir / "method_config.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(
        (run_dir / "input_manifest.json").read_text(encoding="utf-8")
    )
    if canonical_sha256(manifest) != method_document.get("input_manifest_sha256"):
        raise ValueError("frozen production input manifest changed after freeze")
    config = HvsContributionMethodConfig.model_validate(method_document["method"])
    if method_document.get("output_mode", "canonical") != payload.get("contribution_output", "canonical") or method_document.get("stop_after", "quantities") != payload.get("contribution_stop_after", "quantities"):
        raise ValueError("contribution output mode or stop position changed after freeze")
    if config.method_fingerprint() != method_document.get("method_fingerprint"):
        raise ValueError("frozen production method fingerprint mismatch")
    if config.components.model_dump() != freeze_contribution_components(Path(root)):
        raise ValueError("contribution method implementation changed after freeze")
    if method_document.get("runtime_implementation_sha256") != _runtime_hashes():
        raise ValueError("production runtime implementation changed after freeze")
    records = {
        str(item.get("arxiv_id")): item for item in manifest.get("papers") or []
    }
    if paper_id not in records:
        raise ValueError(f"paper {paper_id} is absent from the frozen input manifest")
    if records[paper_id].get("status") == "input_unavailable":
        raise ValueError(records[paper_id].get("error") or "paper input unavailable")
    if paper_input_record(Path(root), paper_id) != records[paper_id]:
        raise ValueError(f"paper {paper_id} inputs changed after freeze")
    return config, dict(method_document.get("execution_policy") or {})


def validate_freeze(payload: dict, result: dict, *, root: Path) -> list[str]:
    if result.get("status") != "complete":
        return []
    try:
        run_dir = production_run_dir(Path(root), payload)
        method = json.loads((run_dir / "method_config.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "input_manifest.json").read_text(encoding="utf-8"))
    except Exception as error:  # noqa: BLE001 - validator diagnostic
        return [f"production freeze artifacts are invalid: {error}"]
    if not method.get("method_fingerprint") or not manifest.get("papers"):
        return ["production freeze is incomplete"]
    return []
