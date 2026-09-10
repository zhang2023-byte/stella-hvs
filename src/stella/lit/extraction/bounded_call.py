"""Bounded model-call machinery: transport, format, and evidence correction.

Error classes stay mutually distinct: transport failures,
submission-format failures (bounded correction rounds), and evidence-validation
failures (at most one drift-guarded correction).
Nothing here extracts JSON from assistant prose, adds missing fields, deletes
unexpected fields, or coerces model values. The one
narrow exception is when the arguments string is one complete JSON
document followed by provider-appended trailing bytes, the first document is
accepted and the tail is discarded with an auditable attempt-record marker.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from stella.lit.extraction.schema_check import SchemaIssue, collect_schema_errors
from stella.lit.llm_batch import LLMTransportError

OK = "ok"
TRANSPORT_FAILURE = "transport_failure"
REQUEST_REJECTED = "request_rejected"
REQUEST_BUDGET_EXHAUSTED = "request_budget_exhausted"
INPUT_TOO_LARGE = "input_too_large"
SUBMISSION_FORMAT_FAILURE = "submission_format_failure"
EVIDENCE_VALIDATION_FAILURE = "evidence_validation_failure"
CORRECTION_DRIFT = "correction_drift"

MISSING_SUBMISSION_CALL = "missing_submission_call"
WRONG_FUNCTION = "wrong_function"
MULTIPLE_SUBMISSION_CALLS = "multiple_submission_calls"
MALFORMED_ARGUMENTS = "malformed_arguments"
ARGUMENTS_NOT_OBJECT = "arguments_not_object"

MAX_TRANSPORT_ATTEMPTS = 3  # initial attempt + two automatic retries

Transport = Callable[..., dict[str, Any]]
Progress = Callable[..., None]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _emit(
    progress: Progress | None,
    event: str,
    context: dict[str, Any] | None,
    **details: Any,
) -> None:
    if progress is not None:
        progress(event, **(context or {}), **details)


@dataclass
class ProviderRequestBudget:
    """Shared request allowance for one extraction unit (candidate or slot).

    ``limit`` counts scientific slots: one per logical submission (the
    initial request, each format-correction round, the evidence correction).
    ``transport_retry_limit`` is a per-logical-call allowance: every logical
    call gets its own full retry pool, so retries spent on one call never
    starve a later correction. ``transport_retries_used`` stays a cumulative
    ledger for audit records, and ``total_limit`` is the hard physical
    ceiling over the whole unit. Zero allowances (the defaults) preserve the
    legacy behavior where every physical request, transport retries
    included, consumes a scientific slot.
    """

    limit: int = 3
    used: int = 0
    transport_retry_limit: int = 0
    transport_retries_used: int = 0
    total_limit: int = 0
    total_used: int = 0
    blocked: str = ""

    @property
    def decoupled(self) -> bool:
        return self.transport_retry_limit > 0 or self.total_limit > 0

    @property
    def remaining(self) -> int:
        return max(self.limit - self.used, 0)

    def transport_retry_available(self, used_this_call: int = 0) -> bool:
        if not self.decoupled:
            return self.remaining > 0
        if used_this_call >= self.transport_retry_limit:
            return False
        return not (self.total_limit and self.total_used >= self.total_limit)

    def consume(self) -> int | None:
        if self.remaining <= 0:
            self.blocked = "scientific_slots_exhausted"
            return None
        if self.total_limit and self.total_used >= self.total_limit:
            self.blocked = "total_physical_requests_exhausted"
            return None
        self.used += 1
        self.total_used += 1
        return self.total_used

    def consume_transport_retry(self, used_this_call: int = 0) -> int | None:
        if not self.decoupled:
            return self.consume()
        if not self.transport_retry_available(used_this_call):
            self.blocked = (
                "total_physical_requests_exhausted"
                if self.total_limit and self.total_used >= self.total_limit
                else "transport_retry_allowance_exhausted"
            )
            return None
        self.transport_retries_used += 1
        self.total_used += 1
        return self.total_used

    def refund_scientific(self) -> None:
        """Return one scientific slot: the model never had a chance to answer."""

        if self.used > 0:
            self.used -= 1

    def blocked_message(self) -> str:
        if self.blocked == "total_physical_requests_exhausted":
            return f"the hard physical-request ceiling ({self.total_limit}) is reached"
        if self.blocked == "transport_retry_allowance_exhausted":
            return (
                "the per-call transport-retry allowance "
                f"({self.transport_retry_limit}) is exhausted"
            )
        return f"the shared {self.limit}-request scientific budget is exhausted"


def serialized_request_size(
    *,
    messages: list[dict[str, Any]],
    schema: dict[str, Any],
    tool_name: str,
    mode: str,
) -> dict[str, int]:
    """Exact serialized size plus the conservative extraction token estimate."""

    serialized = json.dumps(
        {
            "messages": messages,
            "schema": schema,
            "submission_name": tool_name,
            "structured_output_mode": mode,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    raw = serialized.encode("utf-8")
    return {
        "characters": len(serialized),
        "bytes": len(raw),
        "estimated_tokens": math.ceil(len(raw) / 3.0),
    }


class SubmissionProtocolError(ValueError):
    def __init__(
        self,
        code: str,
        detail: str,
        *,
        raw_arguments: str | None = None,
        parsed_arguments: dict[str, Any] | None = None,
        function_names: list[str] | None = None,
    ) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.raw_arguments = raw_arguments
        self.parsed_arguments = parsed_arguments
        self.function_names = function_names or []


def _recover_trailing_content(
    raw: str, error: json.JSONDecodeError
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """accept one complete JSON document before provider-appended bytes.

    Only a strict "Extra data" failure with a recoverable first JSON object
    qualifies; every other shape stays a malformed-arguments failure.
    """

    if "Extra data" not in str(error):
        return None, None
    start = len(raw) - len(raw.lstrip())
    try:
        document, end = json.JSONDecoder().raw_decode(raw, start)
    except json.JSONDecodeError:
        return None, None
    if not isinstance(document, dict) or end >= len(raw):
        return None, None
    tail = raw[end:]
    return document, {
        "kind": "trailing_content_after_json_document",
        "tail_length": len(tail),
        "tail_sha256": hashlib.sha256(tail.encode("utf-8")).hexdigest(),
    }


def extract_tool_payload(
    response: dict[str, Any], tool_name: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Extract exactly one target-function call without any salvage.

    Returns the payload and an optional salvage record describing any
    discarded provider-appended trailing bytes.
    """

    choice = (response.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    calls = message.get("tool_calls") or []
    names = [
        str((call.get("function") or {}).get("name") or "")
        for call in calls
        if isinstance(call, dict)
    ]
    target_calls = [
        call for call in calls if (call.get("function") or {}).get("name") == tool_name
    ]
    if not names:
        raise SubmissionProtocolError(
            MISSING_SUBMISSION_CALL,
            f"response contains no tool call; expected exactly one {tool_name} call",
        )
    if not target_calls:
        raise SubmissionProtocolError(
            WRONG_FUNCTION,
            f"expected tool {tool_name!r}, got {names!r}",
            function_names=names,
        )
    if len(target_calls) > 1:
        raise SubmissionProtocolError(
            MULTIPLE_SUBMISSION_CALLS,
            f"expected exactly one {tool_name} call, got {len(target_calls)}",
            function_names=names,
        )
    raw = (target_calls[0].get("function") or {}).get("arguments")
    if not isinstance(raw, str):
        raise SubmissionProtocolError(
            MALFORMED_ARGUMENTS, "tool arguments are not a JSON string"
        )
    try:
        payload = json.loads(raw)
        salvage = None
    except json.JSONDecodeError as exc:
        payload, salvage = _recover_trailing_content(raw, exc)
        if payload is None:
            raise SubmissionProtocolError(
                MALFORMED_ARGUMENTS, f"malformed tool arguments: {exc}", raw_arguments=raw
            ) from exc
    if not isinstance(payload, dict):
        raise SubmissionProtocolError(
            ARGUMENTS_NOT_OBJECT,
            f"tool arguments must be a JSON object, got {type(payload).__name__}",
            raw_arguments=raw,
        )
    return payload, salvage


def extract_content_payload(
    response: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """In json_object mode, extract the single JSON object from content.

    Same discipline as tool parsing: no fences or substring extraction;
    trailing-content recovery applies identically.
    """

    choice = (response.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    raw = message.get("content")
    if not isinstance(raw, str) or not raw.strip():
        raise SubmissionProtocolError(
            MISSING_SUBMISSION_CALL,
            "response contains no JSON content; expected exactly one JSON object",
        )
    try:
        payload = json.loads(raw)
        salvage = None
    except json.JSONDecodeError as exc:
        payload, salvage = _recover_trailing_content(raw, exc)
        if payload is None:
            raise SubmissionProtocolError(
                MALFORMED_ARGUMENTS, f"malformed JSON content: {exc}", raw_arguments=raw
            ) from exc
    if not isinstance(payload, dict):
        raise SubmissionProtocolError(
            ARGUMENTS_NOT_OBJECT,
            f"JSON content must be an object, got {type(payload).__name__}",
            raw_arguments=raw,
        )
    return payload, salvage


@dataclass
class CallOutcome:
    status: str
    payload: dict[str, Any] | None = None
    response: dict[str, Any] | None = None
    schema_issues: list[SchemaIssue] = field(default_factory=list)
    protocol_error: SubmissionProtocolError | None = None
    transport_error: LLMTransportError | None = None
    other_error: str = ""
    attempts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def usage(self) -> dict[str, Any] | None:
        """Token usage of the received response, if any (cost accounting)."""

        return (self.response or {}).get("usage")


def _retry_delay(attempt: int) -> float:
    # Increasing delay with bounded deterministic jitter.
    return min(2.0**attempt, 8.0) * (1.0 + ((attempt * 37) % 10) / 40.0)


def execute_model_call(
    *,
    transport: Transport,
    transport_kwargs: dict[str, Any],
    tool_name: str,
    schema: dict[str, Any],
    sleep: Callable[[float], None] = time.sleep,
    max_transport_attempts: int = MAX_TRANSPORT_ATTEMPTS,
    mode: str = "tool_submission",
    request_budget: ProviderRequestBudget | None = None,
    input_token_budget: int | None = None,
    request_kind: str = "initial",
    progress: Progress | None = None,
    progress_context: dict[str, Any] | None = None,
) -> CallOutcome:
    """Run one logical model call under the transport budget."""

    attempts: list[dict[str, Any]] = []
    response: dict[str, Any] | None = None
    request_size = serialized_request_size(
        messages=transport_kwargs.get("messages") or [],
        schema=schema,
        tool_name=tool_name,
        mode=mode,
    )
    if (
        input_token_budget is not None
        and request_size["estimated_tokens"] > input_token_budget
    ):
        _emit(
            progress,
            "api_request_blocked",
            progress_context,
            correction_type=request_kind,
            reason=INPUT_TOO_LARGE,
            estimated_tokens=request_size["estimated_tokens"],
        )
        return CallOutcome(
            status=INPUT_TOO_LARGE,
            other_error=(
                "serialized request is "
                f"{request_size['characters']} characters / "
                f"{request_size['bytes']} bytes / "
                f"{request_size['estimated_tokens']} estimated tokens, over "
                f"the input budget {input_token_budget}; no API request was made"
            ),
        )
    transport_retries_this_call = 0
    for index in range(1, max_transport_attempts + 1):
        if request_budget is None:
            physical_index = index
        elif index > 1 and request_budget.decoupled:
            physical_index = request_budget.consume_transport_retry(
                transport_retries_this_call
            )
            if physical_index is not None:
                transport_retries_this_call += 1
        else:
            physical_index = request_budget.consume()
        if physical_index is None:
            _emit(
                progress,
                "api_request_blocked",
                progress_context,
                correction_type=request_kind,
                reason=REQUEST_BUDGET_EXHAUSTED,
            )
            return CallOutcome(
                status=REQUEST_BUDGET_EXHAUSTED,
                other_error=(
                    request_budget.blocked_message()
                    if request_budget
                    else "the request budget is exhausted"
                ),
                attempts=attempts,
            )
        monotonic_started = time.monotonic()
        correction_type = request_kind if request_kind != "initial" else None
        record: dict[str, Any] = {
            "index": index,
            "physical_request_index": physical_index,
            "kind": "initial" if index == 1 else "transport_retry",
            "correction_type": correction_type,
            "started_at": _utc_now(),
            "request_size": request_size,
        }
        _emit(
            progress,
            "api_attempt_start",
            progress_context,
            attempt=physical_index,
            transport_attempt=index,
            correction_type=correction_type,
        )
        try:
            response = transport(**transport_kwargs)
            record.update(
                {
                    "outcome": "response_received",
                    "transport_classification": "success",
                    "http_status": None,
                    "retry_decision": "stop",
                    "usage": response.get("usage"),
                }
            )
            record["finished_at"] = _utc_now()
            record["duration_ms"] = round(
                (time.monotonic() - monotonic_started) * 1000, 3
            )
            attempts.append(record)
            usage = response.get("usage") or {}
            _emit(
                progress,
                "api_attempt_end",
                progress_context,
                attempt=physical_index,
                correction_type=correction_type,
                outcome="response_received",
                duration_ms=record["duration_ms"],
                tokens=usage.get("total_tokens", 0),
            )
            break
        except LLMTransportError as exc:
            record.update(
                {
                    "outcome": "transport_error",
                    "error_class": exc.category,
                    "transport_classification": exc.category,
                    "http_status": exc.http_status,
                    "retryable": exc.automatic_retryable,
                    "usage": None,
                }
            )
            record["finished_at"] = _utc_now()
            record["duration_ms"] = round(
                (time.monotonic() - monotonic_started) * 1000, 3
            )
            attempts.append(record)
            retry = (
                exc.automatic_retryable
                and index < max_transport_attempts
                and (
                    request_budget is None
                    or request_budget.transport_retry_available(
                        transport_retries_this_call
                    )
                )
            )
            record["retry_decision"] = "retry" if retry else "stop"
            _emit(
                progress,
                "api_attempt_end",
                progress_context,
                attempt=physical_index,
                correction_type=correction_type,
                outcome="transport_error",
                transport_classification=exc.category,
                http_status=exc.http_status,
                retry_decision=record["retry_decision"],
                duration_ms=record["duration_ms"],
                tokens=0,
            )
            if retry:
                _emit(
                    progress,
                    "api_retry",
                    progress_context,
                    after_attempt=physical_index,
                    correction_type=correction_type,
                    transport_classification=exc.category,
                )
                sleep(
                    max(
                        _retry_delay(index),
                        float(exc.retry_after_seconds or 0.0),
                    )
                )
                continue
            if (
                exc.automatic_retryable
                and request_budget is not None
                and not request_budget.decoupled
                and request_budget.remaining == 0
            ):
                record["retry_decision"] = "stop_request_budget_exhausted"
                return CallOutcome(
                    status=REQUEST_BUDGET_EXHAUSTED,
                    transport_error=exc,
                    attempts=attempts,
                )
            status = TRANSPORT_FAILURE if exc.automatic_retryable else REQUEST_REJECTED
            if (
                status == REQUEST_REJECTED
                and request_budget is not None
                and request_budget.decoupled
            ):
                request_budget.refund_scientific()
                record["scientific_slot_refunded"] = True
            return CallOutcome(
                status=status, transport_error=exc, attempts=attempts
            )
        except Exception as exc:  # noqa: BLE001 - unexpected transport defect
            record.update(
                {
                    "outcome": "transport_error",
                    "error_class": type(exc).__name__,
                    "transport_classification": "unexpected_exception",
                    "http_status": None,
                    "retryable": False,
                    "retry_decision": "stop",
                    "usage": None,
                }
            )
            record["finished_at"] = _utc_now()
            record["duration_ms"] = round(
                (time.monotonic() - monotonic_started) * 1000, 3
            )
            attempts.append(record)
            _emit(
                progress,
                "api_attempt_end",
                progress_context,
                attempt=physical_index,
                correction_type=correction_type,
                outcome="transport_error",
                transport_classification="unexpected_exception",
                retry_decision="stop",
                duration_ms=record["duration_ms"],
                tokens=0,
            )
            return CallOutcome(
                status=TRANSPORT_FAILURE,
                other_error=f"{type(exc).__name__}: {exc}",
                attempts=attempts,
            )

    assert response is not None
    try:
        if mode == "json_object":
            payload, salvage = extract_content_payload(response)
        else:
            payload, salvage = extract_tool_payload(response, tool_name)
    except SubmissionProtocolError as exc:
        return CallOutcome(
            status=SUBMISSION_FORMAT_FAILURE,
            response=response,
            protocol_error=exc,
            attempts=attempts,
        )
    if salvage:
        attempts[-1]["salvage"] = salvage
    issues = collect_schema_errors(payload, schema)
    if issues:
        return CallOutcome(
            status=SUBMISSION_FORMAT_FAILURE,
            payload=payload,
            response=response,
            schema_issues=issues,
            attempts=attempts,
        )
    return CallOutcome(
        status=OK, payload=payload, response=response, attempts=attempts
    )


def _error_lines(outcome: CallOutcome) -> list[str]:
    if outcome.protocol_error is not None:
        return [f"- {outcome.protocol_error.code}: {outcome.protocol_error.detail}"]
    return [f"- {issue.render()}" for issue in outcome.schema_issues]


def _previous_arguments_replay(outcome: CallOutcome) -> str:
    error = outcome.protocol_error
    if error is None and outcome.payload is not None:
        return (
            "Your previous function arguments were:\n"
            + json.dumps(outcome.payload, ensure_ascii=False, indent=2)
        )
    if error is None:
        return ""
    if error.code in (MALFORMED_ARGUMENTS, ARGUMENTS_NOT_OBJECT) and error.raw_arguments:
        return (
            "Your previous function arguments were rejected unparseable:\n"
            + error.raw_arguments
        )
    if error.code == MULTIPLE_SUBMISSION_CALLS:
        counts: dict[str, int] = {}
        for name in error.function_names:
            counts[name] = counts.get(name, 0) + 1
        return (
            "Your previous response made these function calls (name: count): "
            + json.dumps(counts, ensure_ascii=False)
        )
    return (
        "Your previous response did not make the required submission function "
        "call; no assistant text is replayed here."
    )


def _submission_action_sentence(tool_name: str, mode: str) -> str:
    if mode == "json_object":
        return (
            "as exactly one JSON object in your response content, with "
            "properties that satisfy the output contract JSON schema"
        )
    return (
        f"by calling {tool_name} exactly once, with arguments that satisfy "
        "the function parameter schema"
    )


CORRECTION_COMPLETENESS_INSTRUCTION = (
    "The corrected submission must remain one complete submission: every "
    "property required by the submission contract must still be present at "
    "every level, and no previously present property may be dropped. Remedy "
    "each stated error exactly as written, including replacing a field with "
    "an explicit null where an error says a value is absent."
)


def build_format_correction_message(
    outcome: CallOutcome,
    tool_name: str,
    *,
    mode: str = "tool_submission",
    replay_previous: bool = True,
) -> str:
    """Format correction context: exact errors, replay per policy, resubmit once."""

    parts = [
        "===== SUBMISSION CORRECTION =====",
        "",
        "Your previous submission did not satisfy the machine contract.",
        "",
        "Errors:",
        *_error_lines(outcome),
        "",
    ]
    replay = _previous_arguments_replay(outcome) if replay_previous else ""
    if replay:
        parts.extend([replay, ""])
    elif not replay_previous:
        parts.extend(
            [
                "The previous unparseable arguments are deliberately not replayed "
                "again. Regenerate the complete submission from the original "
                "paper context and schema instead of copying the malformed JSON.",
                "",
            ]
        )
    parts.append(
        "Submit the complete corrected submission once "
        + _submission_action_sentence(tool_name, mode)
        + ". Do not change your scientific decisions merely to repair "
        "structure. "
        + CORRECTION_COMPLETENESS_INSTRUCTION
    )
    return "\n".join(parts)


def build_evidence_correction_message(
    issues: list[Any],
    previous_payload: dict[str, Any],
    tool_name: str,
    *,
    mode: str = "tool_submission",
) -> str:
    """Evidence correction context: previous valid arguments plus exact errors."""

    lines = [
        "===== EVIDENCE CORRECTION =====",
        "",
        "Your previous submission was structurally valid, but deterministic "
        "source checks failed.",
        "",
        "Errors:",
    ]
    lines.extend(f"- {issue.render()}" for issue in issues)
    lines.extend(
        [
            "",
            "Your previous function arguments were:",
            json.dumps(previous_payload, ensure_ascii=False, indent=2),
            "",
            "Submit the complete corrected submission once "
            + _submission_action_sentence(tool_name, mode)
            + ". Change only the fields named by the "
            "errors above; preserve every unaffected value and array order. "
            + CORRECTION_COMPLETENESS_INSTRUCTION,
        ]
    )
    return "\n".join(lines)


@dataclass
class BoundedSubmission:
    """Result of one initial call plus at most one format correction."""

    status: str
    payload: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    initial_errors: list[str] = field(default_factory=list)
    correction_errors: list[str] = field(default_factory=list)
    transport_error: dict[str, Any] | None = None
    other_error: str = ""
    response: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    usages: list[dict[str, Any]] = field(default_factory=list)
    repair_history: list[dict[str, Any]] = field(default_factory=list)


def execute_with_format_correction(
    *,
    transport: Transport,
    transport_kwargs: dict[str, Any],
    tool_name: str,
    schema: dict[str, Any],
    messages: list[dict[str, str]],
    sleep: Callable[[float], None] = time.sleep,
    mode: str = "tool_submission",
    request_budget: ProviderRequestBudget | None = None,
    input_token_budget: int | None = None,
    max_correction_rounds: int = 1,
    initial_request_kind: str = "initial",
    progress: Progress | None = None,
    progress_context: dict[str, Any] | None = None,
) -> BoundedSubmission:
    """One initial submission plus up to ``max_correction_rounds`` corrections.

    A correction round that fails with format-class errors again does not
    terminate the submission while rounds and budget remain; each round is
    built from the latest failure so the error list never goes stale.
    """

    if max_correction_rounds < 1:
        raise ValueError("max_correction_rounds must be at least 1")
    # Roster calls do not have the field stage's scientific-slot limit, but
    # still need one counter across the initial and correction calls. The
    # spare unit preserves the pre-existing terminal transport classification
    # after the maximum possible six requests; the two logical loops remain
    # the actual call bound.
    effective_request_budget = request_budget or ProviderRequestBudget(
        limit=(2 * MAX_TRANSPORT_ATTEMPTS) + 1
    )
    thread: list[dict[str, str]] = list(messages)
    first = execute_model_call(
        transport=transport,
        transport_kwargs={**transport_kwargs, "messages": thread},
        tool_name=tool_name,
        schema=schema,
        sleep=sleep,
        mode=mode,
        request_budget=effective_request_budget,
        input_token_budget=input_token_budget,
        request_kind=initial_request_kind,
        progress=progress,
        progress_context=progress_context,
    )
    if first.status != SUBMISSION_FORMAT_FAILURE:
        return BoundedSubmission(
            status=first.status,
            payload=first.payload,
            attempts=first.attempts,
            transport_error=first.transport_error.to_dict()
            if first.transport_error
            else None,
            other_error=first.other_error,
            response=first.response,
            usage=first.usage,
            usages=[first.usage] if first.usage else [],
        )

    attempts = list(first.attempts)
    usages = [first.usage] if first.usage else []
    repair_history: list[dict[str, Any]] = []
    outcome = first
    for round_index in range(1, max_correction_rounds + 1):
        fresh_regeneration = bool(
            round_index > 1
            and outcome.protocol_error is not None
            and outcome.protocol_error.code
            in (MALFORMED_ARGUMENTS, ARGUMENTS_NOT_OBJECT)
        )
        correction_text = build_format_correction_message(
            outcome,
            tool_name,
            mode=mode,
            replay_previous=not fresh_regeneration,
        )
        thread = [*thread, {"role": "user", "content": correction_text}]
        nxt = execute_model_call(
            transport=transport,
            transport_kwargs={**transport_kwargs, "messages": thread},
            tool_name=tool_name,
            schema=schema,
            sleep=sleep,
            mode=mode,
            request_budget=effective_request_budget,
            input_token_budget=input_token_budget,
            request_kind="format_correction",
            progress=progress,
            progress_context=progress_context,
        )
        attempts.extend(
            {
                **record,
                "transport_attempt_kind": record["kind"],
                "kind": "format_correction",
            }
            for record in nxt.attempts
        )
        if nxt.usage:
            usages.append(nxt.usage)
        repair_history.append(
            {
                "type": "format_correction",
                "round": round_index,
                "strategy": (
                    "fresh_regeneration"
                    if fresh_regeneration
                    else "error_scoped_replay"
                ),
                "trigger_errors": _error_lines(outcome),
                "physical_requests_consumed": len(nxt.attempts),
                "final_status": nxt.status,
                "final_result": "accepted" if nxt.status == OK else "failed",
                "usage": [nxt.usage] if nxt.usage else [],
            }
        )
        outcome = nxt
        if outcome.status != SUBMISSION_FORMAT_FAILURE:
            break
    if outcome.status == OK:
        return BoundedSubmission(
            status=OK,
            payload=outcome.payload,
            attempts=attempts,
            response=outcome.response,
            usage=outcome.usage,
            usages=usages,
            repair_history=repair_history,
        )
    if outcome.status in (
        TRANSPORT_FAILURE,
        REQUEST_REJECTED,
        REQUEST_BUDGET_EXHAUSTED,
        INPUT_TOO_LARGE,
    ):
        return BoundedSubmission(
            status=outcome.status,
            attempts=attempts,
            transport_error=outcome.transport_error.to_dict()
            if outcome.transport_error
            else None,
            other_error=outcome.other_error,
            usages=usages,
            initial_errors=_error_lines(first),
            repair_history=repair_history,
        )
    return BoundedSubmission(
        status=SUBMISSION_FORMAT_FAILURE,
        attempts=attempts,
        initial_errors=_error_lines(first),
        correction_errors=_error_lines(outcome),
        usages=usages,
        repair_history=repair_history,
    )


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _allowed_element_indices(allowed_roots: set[str], path: str) -> set[int]:
    """Numeric child indices of ``path`` covered by allowed roots."""

    prefix = f"{path}["
    indices: set[int] = set()
    for root in allowed_roots:
        if not root.startswith(prefix):
            continue
        head = root[len(prefix):].split("]", 1)[0]
        if head.isdigit():
            indices.add(int(head))
    return indices


def drift_violations(
    previous: dict[str, Any],
    corrected: dict[str, Any],
    allowed_roots: set[str],
) -> list[str]:
    """Drift guard: nothing outside the error subtrees may change.

    An array may only shrink by deleting elements covered by allowed roots.
    Retained elements stay in their original order; only retained elements
    covered by allowed roots may also be corrected.
    """

    violations: list[str] = []
    if set(previous) != set(corrected):
        violations.append("top-level keys changed")

    def compare(old: Any, new: Any, path: str) -> list[str]:
        if path in allowed_roots:
            return []
        found: list[str] = []
        if type(old) is not type(new) and not (
            isinstance(old, (int, float))
            and isinstance(new, (int, float))
            and not isinstance(old, bool)
            and not isinstance(new, bool)
        ):
            return [f"{path} changed type"]
        if isinstance(old, dict):
            old_keys = set(old)
            new_keys = set(new)
            changed_keys = old_keys ^ new_keys
            if any(
                f"{path}.{key}" not in allowed_roots
                for key in changed_keys
            ):
                return [f"{path} changed keys"]
            for key in old_keys & new_keys:
                found.extend(compare(old[key], new[key], f"{path}.{key}"))
        elif isinstance(old, list):
            if len(new) > len(old):
                return [f"{path} changed length"]
            if len(old) != len(new):
                allowed = _allowed_element_indices(allowed_roots, path)
                memo: dict[tuple[int, int], bool] = {}

                def aligns(old_index: int, new_index: int) -> bool:
                    key = (old_index, new_index)
                    if key in memo:
                        return memo[key]
                    if new_index == len(new):
                        answer = all(
                            index in allowed
                            for index in range(old_index, len(old))
                        )
                    elif old_index == len(old):
                        answer = False
                    else:
                        answer = (
                            not compare(
                                old[old_index],
                                new[new_index],
                                f"{path}[{old_index}]",
                            )
                            and aligns(old_index + 1, new_index + 1)
                        ) or (
                            old_index in allowed
                            and aligns(old_index + 1, new_index)
                        )
                    memo[key] = answer
                    return answer

                return [] if aligns(0, 0) else [f"{path} changed length"]
            for index, (old_item, new_item) in enumerate(zip(old, new)):
                found.extend(compare(old_item, new_item, f"{path}[{index}]"))
        elif canonical_json(old) != canonical_json(new):
            found.append(f"{path} changed outside the permitted correction scope")
        return found

    for key in (
        "candidates",
        "object_contributions",
        "range_groups",
        "reviewed_exclusions",
    ):
        if key in previous and key in corrected and len(previous[key]) != len(corrected[key]):
            violations.append(
                f"{key} count changed from {len(previous[key])} to {len(corrected[key])}"
            )
    for key in sorted(set(previous) & set(corrected)):
        violations.extend(compare(previous[key], corrected[key], f"$.{key}"))
    return violations


def project_allowed_corrections(
    previous: dict[str, Any],
    corrected: dict[str, Any],
    allowed_roots: set[str],
) -> dict[str, Any] | None:
    """Project flagged repairs, retaining exact anchors across allowed deletions.

    A shrinking array requires a unique order-preserving alignment against
    the original indices. Unflagged retained elements must match exactly;
    unrelated scalar drift elsewhere is restored from the original payload.
    """

    def project(old: Any, new: Any, path: str) -> Any:
        if path in allowed_roots:
            return copy.deepcopy(new)
        if type(old) is not type(new) and not (
            isinstance(old, (int, float))
            and isinstance(new, (int, float))
            and not isinstance(old, bool)
            and not isinstance(new, bool)
        ):
            raise ValueError("changed type")
        if isinstance(old, dict):
            projected: dict[str, Any] = {}
            for key in old:
                child_path = f"{path}.{key}"
                if key not in new:
                    if child_path not in allowed_roots:
                        raise ValueError("changed keys")
                    continue
                projected[key] = project(old[key], new[key], child_path)
            for key in new:
                if key in old:
                    continue
                child_path = f"{path}.{key}"
                if child_path not in allowed_roots:
                    raise ValueError("changed keys")
                projected[key] = copy.deepcopy(new[key])
            return projected
        if isinstance(old, list):
            if len(new) > len(old):
                raise ValueError("changed length")
            if len(new) < len(old):
                allowed = _allowed_element_indices(allowed_roots, path)
                memo: dict[tuple[int, int], list[tuple[int, ...]]] = {}

                def align(i: int, j: int) -> list[tuple[int, ...]]:
                    if (i, j) in memo:
                        return memo[i, j]
                    if j == len(new):
                        return [()] if all(k in allowed for k in range(i, len(old))) else []
                    if i == len(old):
                        return []
                    child = f"{path}[{i}]"
                    child_roots = {
                        "$.item" + root[len(child):]
                        for root in allowed_roots
                        if root == child or root.startswith(child + ".") or root.startswith(child + "[")
                    }
                    matches: list[tuple[int, ...]] = []
                    if not drift_violations({"item": old[i]}, {"item": new[j]}, child_roots):
                        matches.extend((i, *tail) for tail in align(i + 1, j + 1))
                    if i in allowed:
                        matches.extend(align(i + 1, j))
                    memo[i, j] = matches[:2]
                    return memo[i, j]

                alignments = align(0, 0)
                if len(alignments) != 1:
                    raise ValueError("missing or ambiguous deletion alignment")
                return [
                    project(old[i], new[j], f"{path}[{i}]")
                    for j, i in enumerate(alignments[0])
                ]
            return [
                project(old_item, new_item, f"{path}[{index}]")
                for index, (old_item, new_item) in enumerate(zip(old, new))
            ]
        return copy.deepcopy(old)

    try:
        if set(previous) != set(corrected):
            return None
        return {
            key: project(previous[key], corrected[key], f"$.{key}")
            for key in previous
        }
    except ValueError:
        return None


@dataclass
class EvidenceCorrectionResult:
    status: str
    payload: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    initial_errors: list[str] = field(default_factory=list)
    correction_errors: list[str] = field(default_factory=list)
    unexpected_changes: list[str] = field(default_factory=list)
    transport_error: dict[str, Any] | None = None
    other_error: str = ""
    usage: dict[str, Any] | None = None
    usages: list[dict[str, Any]] = field(default_factory=list)
    repair_history: list[dict[str, Any]] = field(default_factory=list)


def execute_with_evidence_correction(
    *,
    transport: Transport,
    transport_kwargs: dict[str, Any],
    tool_name: str,
    schema: dict[str, Any],
    messages: list[dict[str, str]],
    previous_payload: dict[str, Any],
    issues: list[Any],
    validate_fn: Callable[[dict[str, Any]], list[Any]],
    sleep: Callable[[float], None] = time.sleep,
    allowed_roots_fn: Callable[[list[Any]], set[str]] | None = None,
    field_corrections: bool = False,
    splice_roots: tuple[str, ...] = (),
    mode: str = "tool_submission",
    request_budget: ProviderRequestBudget | None = None,
    input_token_budget: int | None = None,
    max_correction_rounds: int = 1,
    progress: Progress | None = None,
    progress_context: dict[str, Any] | None = None,
) -> EvidenceCorrectionResult:
    """One evidence correction, with bounded format recovery and a final drift guard."""

    if allowed_roots_fn is None:
        allowed_roots = {issue.path for issue in issues}
    else:
        allowed_roots = allowed_roots_fn(issues)
    correction_text = build_evidence_correction_message(
        issues, previous_payload, tool_name, mode=mode
    )
    correction_schema = schema
    correction_kwargs = transport_kwargs
    addresses = None
    if field_corrections:
        from stella.lit.extraction import field_patch
        try:
            correction_schema, addresses, instructions = field_patch.build(
                previous_payload, schema, allowed_roots, splice_roots=splice_roots)
        except (ValueError, KeyError, IndexError, TypeError) as error:
            # Retain the initial call and its usage in the caller's artifact;
            # an unsupported repair address must not abort the paper worker.
            return EvidenceCorrectionResult(
                status=EVIDENCE_VALIDATION_FAILURE, attempts=[],
                initial_errors=[issue.render() for issue in issues],
                correction_errors=[f"repair_contract_error: {error}"],
                repair_history=[{"type": "evidence_correction", "physical_requests_consumed": 0,
                                 "final_status": EVIDENCE_VALIDATION_FAILURE,
                                 "final_result": "failed", "usage": [],
                                 "mode": "program_addressed_fields"}])
        correction_kwargs = field_patch.transport_kwargs(transport_kwargs, correction_schema)
        correction_text = instructions + "\nVALIDATION ERRORS\n" + "\n".join(
            issue.render() for issue in issues)
        correction_text += "\nREPLACEMENT SCHEMA\n" + json.dumps(correction_schema, ensure_ascii=False)
    second = execute_with_format_correction(
        transport=transport,
        transport_kwargs=correction_kwargs,
        messages=[*messages, {"role": "user", "content": correction_text}],
        tool_name=tool_name,
        schema=correction_schema,
        sleep=sleep,
        mode=mode,
        request_budget=request_budget,
        input_token_budget=input_token_budget,
        initial_request_kind="evidence_correction",
        max_correction_rounds=max_correction_rounds,
        progress=progress,
        progress_context=progress_context,
    )
    attempts = [
        {
            **record,
            "transport_attempt_kind": record.get("transport_attempt_kind", record["kind"]),
            "kind": record["kind"] if record["kind"] == "format_correction" else "evidence_correction",
        }
        for record in second.attempts
    ]
    initial_errors = [issue.render() for issue in issues]
    usages = list(second.usages)
    format_usage_count = sum(len(item.get("usage") or []) for item in second.repair_history)
    repair_history = [
        {
            "type": "evidence_correction",
            "trigger_errors": initial_errors,
            "physical_requests_consumed": sum(record["kind"] != "format_correction" for record in second.attempts),
            "final_status": second.status,
            "final_result": "accepted" if second.status == OK else "failed",
            "usage": usages[:len(usages) - format_usage_count],
        },
        *second.repair_history,
    ]
    if second.status != OK:
        if second.status in (
            TRANSPORT_FAILURE,
            REQUEST_REJECTED,
            REQUEST_BUDGET_EXHAUSTED,
            INPUT_TOO_LARGE,
        ):
            return EvidenceCorrectionResult(
                status=second.status,
                attempts=attempts,
                transport_error=second.transport_error,
                other_error=second.other_error,
                usages=usages,
                initial_errors=initial_errors,
                repair_history=repair_history,
            )
        return EvidenceCorrectionResult(
            status=EVIDENCE_VALIDATION_FAILURE,
            attempts=attempts,
            initial_errors=initial_errors,
            correction_errors=second.correction_errors or second.initial_errors,
            usages=usages,
            repair_history=repair_history,
        )
    assert second.payload is not None
    if addresses is not None:
        repair_history[0]["mode"] = "program_addressed_fields"
        repair_history[0]["replacement_schema_sha256"] = hashlib.sha256(
            json.dumps(correction_schema, sort_keys=True).encode()).hexdigest()
        second.payload = field_patch.merge(previous_payload, second.payload, addresses)
    new_issues = list(collect_schema_errors(second.payload, schema))
    if not new_issues:
        new_issues = validate_fn(second.payload)
    violations = ([] if addresses is not None else
                  drift_violations(previous_payload, second.payload, allowed_roots))
    if violations:
        projected = project_allowed_corrections(
            previous_payload, second.payload, allowed_roots
        )
        projected_issues = validate_fn(projected) if projected is not None else []
        projected_violations = (
            drift_violations(previous_payload, projected, allowed_roots)
            if projected is not None
            else violations
        )
        if projected is not None and not projected_issues and not projected_violations:
            repair_history[0].update(
                {
                    "final_status": OK,
                    "final_result": "accepted_with_unrelated_changes_discarded",
                    "discarded_changes": violations,
                }
            )
            return EvidenceCorrectionResult(
                status=OK,
                payload=projected,
                attempts=attempts,
                initial_errors=initial_errors,
                unexpected_changes=violations,
                usage=second.usage,
                usages=usages,
                repair_history=repair_history,
            )
        repair_history[0].update(
            {
                "final_status": CORRECTION_DRIFT,
                "final_result": "failed",
                "result_errors": violations,
            }
        )
        return EvidenceCorrectionResult(
            status=CORRECTION_DRIFT,
            attempts=attempts,
            initial_errors=initial_errors,
            unexpected_changes=violations,
            usages=usages,
            repair_history=repair_history,
        )
    if new_issues:
        repair_history[0].update(
            {
                "final_status": EVIDENCE_VALIDATION_FAILURE,
                "final_result": "failed",
                "result_errors": [issue.render() for issue in new_issues],
            }
        )
        return EvidenceCorrectionResult(
            status=EVIDENCE_VALIDATION_FAILURE,
            attempts=attempts,
            initial_errors=initial_errors,
            correction_errors=[issue.render() for issue in new_issues],
            usages=usages,
            repair_history=repair_history,
        )
    return EvidenceCorrectionResult(
        status=OK,
        payload=second.payload,
        attempts=attempts,
        usage=second.usage,
        usages=usages,
        repair_history=repair_history,
    )
