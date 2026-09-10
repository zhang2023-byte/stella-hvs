"""Bounded inventory -> decisions -> optional review orchestration."""
from __future__ import annotations

import json
from stella.lit.extraction import roster_decisions as rd
from stella.lit.extraction.bounded_call import (
    OK, ProviderRequestBudget, execute_with_format_correction, execute_with_evidence_correction,
)
from stella.lit.extraction.roster_stage import (
    _atomic_write_json, _route_kwargs, _slot_failure, _sha256_text, _utc_now,
    finalize_contribution_roster, ROSTER_COMPLETE,
)
from stella.schema_registry import schema_ref


def call_stage(stage, name, schema, *, scopes, inventory=None, previous=None, issues=None,
               prompts=None, artifact_name=None, validate_fn=None):
    policy = getattr(stage.config.ordered_roster, name)
    tool = "submit_roster_inventory" if name == "inventory" else "submit_roster_decisions"
    mode = str(stage.config.roster_model.structured_output_mode)
    prompts = prompts or rd.prompts(stage.workspace, stage.manuscript_view, stage=name,
                         schema=schema, scopes=scopes, inventory=inventory,
                         previous=previous, issues=issues, mode=mode)
    schema_hash = _sha256_text(json.dumps(schema, ensure_ascii=False, sort_keys=True))
    artifact_name = artifact_name or name
    validate_fn = validate_fn or (lambda payload: rd.evidence_issues(payload, stage))
    provenance = stage.provenance(stage.config.roster_model, prompts, tool)
    provenance["submission_schema_sha256"] = schema_hash
    provenance["request_policy"] = policy.model_dump(mode="json")
    artifact = {"schema": schema_ref("hvs_contribution_extraction.roster_decision_attempt"),
                "stage": name, "generated_at": _utc_now(), "provenance": provenance,
                "status": "failed", "submission": None, "attempts": [], "usages": []}
    oversize = stage.request_oversize(prompts, name)
    if oversize:
        artifact["failure"] = oversize
    else:
        budget = ProviderRequestBudget(limit=policy.max_scientific_requests,
                                       transport_retry_limit=policy.max_transport_retries_per_call,
                                       total_limit=policy.max_total_physical_requests)
        kwargs = _route_kwargs(stage.config.roster_model, tool_name=tool, schema=schema,
                               api_key=stage.api_key, base_url=stage.base_url, seed=None,
                               max_tokens=stage.config.roster_context_budget.reserve_output)
        messages = [{"role": "system", "content": prompts["system"]},
                    {"role": "user", "content": prompts["user"]}]
        physical_index = 0
        def recorded_transport(**request):
            nonlocal physical_index
            physical_index += 1
            prefix = stage.paper_dir / f"roster_{artifact_name}_physical-{physical_index:03d}"
            request_path = prefix.with_name(prefix.name + "-request.json")
            if request_path.exists():
                raise FileExistsError("refusing to overwrite a saved physical request")
            requested_tools = (request.get("extra_body") or {}).get("tools") or []
            requested_schema = requested_tools[0]["function"]["parameters"] if requested_tools else schema
            _atomic_write_json(request_path, {
                "stage": name, "started_at": _utc_now(), "tool_name": tool,
                "schema_sha256": _sha256_text(json.dumps(requested_schema, sort_keys=True)),
                "submission_schema": requested_schema, "messages": request.get("messages"),
                "model": request.get("model"), "max_tokens": request.get("max_tokens"),
            })
            try:
                response = stage.transport(**request)
            except Exception as error:
                _atomic_write_json(prefix.with_name(prefix.name + "-error.json"), {
                    "finished_at": _utc_now(), "error_type": type(error).__name__})
                raise
            # Keep exact returned submissions for replay, without copying the
            # provider's hidden reasoning text or any transport credentials.
            saved = {key: response[key] for key in ("id", "created", "model", "usage") if key in response}
            saved["choices"] = [{"finish_reason": choice.get("finish_reason"),
                "message": {k: v for k, v in (choice.get("message") or {}).items()
                            if k in ("role", "content", "tool_calls", "function_call")}}
                for choice in response.get("choices", [])]
            _atomic_write_json(prefix.with_name(prefix.name + "-response.json"), saved)
            return response

        common = dict(transport=recorded_transport, transport_kwargs=kwargs, tool_name=tool,
                      schema=schema, messages=messages, sleep=stage.sleep, mode=mode,
                      request_budget=budget, max_correction_rounds=policy.max_format_correction_rounds,
                      input_token_budget=stage.config.roster_context_budget.input_budget(),
                      progress=stage.progress, progress_context={"arxiv_id": stage.arxiv_id, "stage": f"roster_{artifact_name}"})
        response = execute_with_format_correction(**common)
        artifact.update(attempts=list(response.attempts), usages=list(response.usages),
                        repair_history=list(response.repair_history), submission=response.payload)
        if response.status == OK:
            errors = validate_fn(response.payload)
            if errors:
                repaired = execute_with_evidence_correction(
                    **common, previous_payload=response.payload, issues=errors,
                    validate_fn=validate_fn,
                    field_corrections=stage.config.field_corrections,
                    splice_roots=("$.objects",) if artifact_name == "batch_inventory" else ())
                artifact["attempts"].extend(repaired.attempts)
                artifact["usages"].extend(repaired.usages)
                artifact["repair_history"].extend(repaired.repair_history)
                if repaired.payload is not None:
                    artifact["submission"] = repaired.payload
                response = repaired
        artifact["status"] = "valid" if response.status == OK else "failed"
        artifact["failure"] = None if response.status == OK else _slot_failure(response, response.status)
    _atomic_write_json(stage.paper_dir / f"roster_{artifact_name}_attempt.json", artifact)
    return artifact


def execute_ordered(stage):
    paths = list(stage.original_texts)
    scopes = rd.source_scopes(stage.cleaned_texts)
    attempts = []
    discovery = call_stage(stage, "inventory", rd.inventory_schema(paths), scopes=scopes)
    attempts.append(discovery)
    if discovery["status"] != "valid":
        return stage.failure_artifact("inventory_failed", "inventory could not be validated", stage_attempts=attempts)
    payload = discovery["submission"]
    inventory = rd.number_candidates(payload["candidates"], stage.original_texts)
    inventory_errors = rd.identity_issues(inventory) + rd.coverage_issues(payload["coverage"], inventory, scopes)
    _atomic_write_json(stage.paper_dir / "roster_inventory.json", {
        "schema": schema_ref("hvs_contribution_extraction.roster_inventory"),
        "candidates": inventory, "coverage": payload["coverage"], "source_scopes": scopes,
        "issues": inventory_errors,
    })
    # Missing source coverage can be recovered during the independent full-source
    # decision pass. Identity conflicts cannot be silently merged or renumbered.
    decisions = call_stage(stage, "decisions", rd.decisions_schema(paths), scopes=scopes, inventory=inventory)
    attempts.append(decisions)
    if decisions["status"] != "valid":
        return stage.failure_artifact("decisions_failed", "decision evidence could not be validated", stage_attempts=attempts)
    payload = decisions["submission"]

    def check(value):
        problems = rd.decision_issues(value, inventory, scopes)
        if not problems:
            problems += [issue.render() for issue in stage.validate(rd.to_roster(value, inventory))]
        return problems

    issues = check(payload)
    initial_issues = list(issues)
    if issues:
        reviewed = call_stage(stage, "review", rd.decisions_schema(paths), scopes=scopes,
                              inventory=inventory, previous=payload, issues=issues)
        attempts.append(reviewed)
        if reviewed["status"] == "valid":
            original_additions = payload["additions"]
            payload = reviewed["submission"]
            issues = check(payload)
            if payload["additions"][:len(original_additions)] != original_additions:
                issues.append("review changed or removed an existing addition; candidate IDs must remain stable")
        else:
            issues = [*issues, "targeted review failed evidence/format/transport validation"]
    audit = {"schema": schema_ref("hvs_contribution_extraction.roster_decisions"),
             "submission": payload, "initial_issues": initial_issues,
             "issues": issues, "review_count": len(attempts)-2,
             "status": "unresolved" if issues else "resolved"}
    _atomic_write_json(stage.paper_dir / "roster_decisions.json", audit)
    _atomic_write_json(stage.paper_dir / "roster_coverage_audit.json", {
        "schema": schema_ref("hvs_contribution_extraction.roster_coverage_audit"),
        "source_scopes": scopes, "inventory_issues": inventory_errors,
        "coverage": payload["coverage"], "issues": issues,
    })
    if issues:
        return stage.failure_artifact("roster_decisions_unresolved", "bounded review did not resolve all roster decisions",
                                      issues=issues, stage_attempts=attempts)
    contributions, exclusions, roster_status = finalize_contribution_roster(
        rd.to_roster(payload, inventory), original_texts=stage.original_texts, file_sha256=stage.file_sha256)
    artifact = {"schema": schema_ref("hvs_contribution_extraction.roster_final"),
                "generated_at": _utc_now(), "paper": {"arxiv_id": stage.arxiv_id}, "run_id": stage.run_id,
                "status": ROSTER_COMPLETE, "roster_status": roster_status, "failure": None,
                "object_contributions": contributions, "reviewed_exclusions": exclusions,
                "proposals": {"slots": [{"slot": i, "status": a["status"], "stage": a["stage"]} for i, a in enumerate(attempts)]},
                "provenance": {"extractor": attempts[-1]["provenance"],
                               "extractor_attempts": [{"slot": i, "attempts": a["attempts"]} for i, a in enumerate(attempts)],
                               "extractor_usages": [{"slot": i, "usages": a["usages"]} for i, a in enumerate(attempts)],
                               "ordered_roster": stage.config.ordered_roster.model_dump(mode="json")}}
    _atomic_write_json(stage.paper_dir / "contribution_roster_final.json", artifact)
    return artifact
