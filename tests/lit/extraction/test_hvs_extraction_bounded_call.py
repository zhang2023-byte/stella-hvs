"""Bounded call machinery tests: transport, format, and evidence correction."""

from __future__ import annotations

import hashlib
import json
import unittest

from stella.lit.extraction.bounded_call import (
    CORRECTION_DRIFT,
    EVIDENCE_VALIDATION_FAILURE,
    INPUT_TOO_LARGE,
    OK,
    REQUEST_BUDGET_EXHAUSTED,
    REQUEST_REJECTED,
    SUBMISSION_FORMAT_FAILURE,
    TRANSPORT_FAILURE,
    ProviderRequestBudget,
    build_evidence_correction_message,
    drift_violations,
    project_allowed_corrections,
    execute_with_evidence_correction,
    execute_with_format_correction,
)
from stella.lit.extraction.roster_validate import EvidenceIssue
from stella.lit.llm_batch import LLMTransportError


TOOL = "submit_candidate_roster"
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["candidates"],
    "properties": {"candidates": {"type": "array"}},
}
MESSAGES = [{"role": "user", "content": "submit"}]


def fake_response(payload: dict | None, *, tool_name: str = TOOL, calls: int = 1) -> dict:
    tool_calls = []
    for index in range(calls):
        arguments = payload if isinstance(payload, str) else json.dumps(payload or {})
        tool_calls.append(
            {
                "id": f"call_{index}",
                "type": "function",
                "function": {"name": tool_name, "arguments": arguments},
            }
        )
    return {"choices": [{"index": 0, "message": {"role": "assistant", "tool_calls": tool_calls}}]}


def no_call_response() -> dict:
    return {"choices": [{"index": 0, "message": {"role": "assistant", "content": "thinking out loud"}}]}


def content_response(payload) -> dict:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return {"choices": [{"index": 0, "message": {"role": "assistant", "content": content}}]}


def with_usage(response: dict, tokens: int) -> dict:
    response["usage"] = {"total_tokens": tokens}
    return response


def script_transport(responses: list):
    state = {"calls": 0, "messages": []}

    def transport(**kwargs):
        state["calls"] += 1
        state["messages"].append(kwargs["messages"])
        item = responses[min(state["calls"] - 1, len(responses) - 1)]
        if isinstance(item, Exception):
            raise item
        return item

    return state, transport


def transport_error(category: str, status: int | None, retryable: bool) -> LLMTransportError:
    return LLMTransportError(
        f"boom {category}",
        category=category,
        http_status=status,
        automatic_retryable=retryable,
    )


def run(transport, sleep=lambda _: None, mode="tool_submission"):
    return execute_with_format_correction(
        transport=transport,
        transport_kwargs={"model": "fake"},
        tool_name=TOOL,
        schema=SCHEMA,
        messages=MESSAGES,
        sleep=sleep,
        mode=mode,
    )


class TransportBudgetTest(unittest.TestCase):
    def test_retryable_failures_are_retried_identically(self) -> None:
        sleeps: list[float] = []
        state, transport = script_transport(
            [
                transport_error("rate_limit", 429, True),
                transport_error("server", 503, True),
                fake_response({"candidates": []}),
            ]
        )
        result = run(transport, sleep=sleeps.append)
        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 3)
        self.assertEqual(len(sleeps), 2)
        self.assertTrue(all(delay > 0 for delay in sleeps))
        kinds = [record["kind"] for record in result.attempts]
        self.assertEqual(kinds, ["initial", "transport_retry", "transport_retry"])
        for attempt in result.attempts:
            self.assertTrue(attempt["started_at"].endswith("+00:00"))
            self.assertTrue(attempt["finished_at"].endswith("+00:00"))
            self.assertGreaterEqual(attempt["duration_ms"], 0)
            self.assertIn("transport_classification", attempt)
            self.assertIn("http_status", attempt)
            self.assertIn("retry_decision", attempt)
            self.assertIn("usage", attempt)

    def test_retry_after_header_delay_wins_over_local_backoff(self) -> None:
        sleeps: list[float] = []
        error = transport_error("rate_limit", 429, True)
        error.retry_after_seconds = 17.0
        state, transport = script_transport(
            [error, fake_response({"candidates": []})]
        )

        result = run(transport, sleep=sleeps.append)

        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 2)
        self.assertEqual(sleeps, [17.0])

    def test_request_rejected_is_not_resent(self) -> None:
        state, transport = script_transport(
            [transport_error("invalid_request", 400, False)]
        )
        result = run(transport)
        self.assertEqual(result.status, REQUEST_REJECTED)
        self.assertEqual(state["calls"], 1)
        self.assertEqual(result.transport_error["http_status"], 400)

    def test_transport_failure_exhausts_three_attempts(self) -> None:
        state, transport = script_transport(
            [transport_error("timeout", None, True)]
        )
        result = run(transport, sleep=lambda _: None)
        self.assertEqual(result.status, TRANSPORT_FAILURE)
        self.assertEqual(state["calls"], 3)

    def test_shared_budget_counts_transport_and_format_correction(self) -> None:
        state, transport = script_transport(
            [
                transport_error("timeout", None, True),
                no_call_response(),
                fake_response({"candidates": []}),
            ]
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=ProviderRequestBudget(limit=3),
        )
        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 3)

    def test_shared_budget_stops_before_fourth_physical_request(self) -> None:
        state, transport = script_transport(
            [
                transport_error("timeout", None, True),
                transport_error("timeout", None, True),
                no_call_response(),
                fake_response({"candidates": []}),
            ]
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=ProviderRequestBudget(limit=3),
        )
        self.assertEqual(result.status, REQUEST_BUDGET_EXHAUSTED)
        self.assertEqual(state["calls"], 3)

    def test_roster_style_logical_calls_keep_d020_transport_budget(self) -> None:
        state, transport = script_transport(
            [
                transport_error("timeout", None, True),
                transport_error("timeout", None, True),
                no_call_response(),
                fake_response({"candidates": []}),
            ]
        )
        result = run(transport, sleep=lambda _: None)
        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 4)
        self.assertEqual(
            [attempt["physical_request_index"] for attempt in result.attempts],
            [1, 2, 3, 4],
        )

    def test_full_serialized_request_limit_blocks_transport(self) -> None:
        state, transport = script_transport([fake_response({"candidates": []})])
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            input_token_budget=1,
        )
        self.assertEqual(result.status, INPUT_TOO_LARGE)
        self.assertEqual(state["calls"], 0)


class DecoupledBudgetTest(unittest.TestCase):
    def decoupled_budget(self) -> ProviderRequestBudget:
        return ProviderRequestBudget(
            limit=4,
            transport_retry_limit=2,
            total_limit=10,
        )

    def test_transport_retry_keeps_scientific_slots(self) -> None:
        state, transport = script_transport(
            [
                transport_error("timeout", None, True),
                fake_response({"candidates": []}),
            ]
        )
        budget = self.decoupled_budget()
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=budget,
        )
        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 2)
        self.assertEqual(budget.used, 1)
        self.assertEqual(budget.transport_retries_used, 1)
        self.assertEqual(
            [record["physical_request_index"] for record in result.attempts],
            [1, 2],
        )

    def test_transport_retry_allowance_ends_in_transport_failure(self) -> None:
        state, transport = script_transport(
            [transport_error("timeout", None, True)]
        )
        budget = ProviderRequestBudget(
            limit=4,
            transport_retry_limit=1,
            total_limit=10,
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=budget,
        )
        self.assertEqual(result.status, TRANSPORT_FAILURE)
        self.assertEqual(state["calls"], 2)
        self.assertEqual(budget.used, 1)
        self.assertEqual(budget.transport_retries_used, 1)

    def test_transport_retry_pool_resets_per_logical_call(self) -> None:
        state, transport = script_transport(
            [
                transport_error("timeout", None, True),
                no_call_response(),
                transport_error("timeout", None, True),
                fake_response({"candidates": []}),
            ]
        )
        budget = ProviderRequestBudget(
            limit=4,
            transport_retry_limit=1,
            total_limit=10,
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=budget,
        )
        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 4)
        self.assertEqual(budget.used, 2)
        self.assertEqual(budget.transport_retries_used, 2)
        self.assertEqual(budget.total_used, 4)
        self.assertEqual(
            [record["physical_request_index"] for record in result.attempts],
            [1, 2, 3, 4],
        )

    def test_total_ceiling_binds_across_logical_calls(self) -> None:
        state, transport = script_transport(
            [
                transport_error("timeout", None, True),
                no_call_response(),
                transport_error("timeout", None, True),
                transport_error("timeout", None, True),
            ]
        )
        budget = ProviderRequestBudget(
            limit=4,
            transport_retry_limit=2,
            total_limit=4,
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=budget,
        )
        self.assertEqual(result.status, TRANSPORT_FAILURE)
        self.assertEqual(state["calls"], 4)
        self.assertEqual(budget.used, 2)
        self.assertEqual(budget.transport_retries_used, 2)
        self.assertEqual(budget.total_used, 4)

    def test_total_physical_ceiling_blocks_new_submissions(self) -> None:
        state, transport = script_transport(
            [
                no_call_response(),
                no_call_response(),
                no_call_response(),
            ]
        )
        budget = ProviderRequestBudget(
            limit=4,
            transport_retry_limit=2,
            total_limit=2,
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=budget,
            max_correction_rounds=2,
        )
        self.assertEqual(result.status, REQUEST_BUDGET_EXHAUSTED)
        self.assertEqual(state["calls"], 2)
        self.assertIn("physical-request ceiling", result.other_error)

    def test_request_rejected_refunds_scientific_slot(self) -> None:
        state, transport = script_transport(
            [transport_error("invalid_request", 400, False)]
        )
        budget = self.decoupled_budget()
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=budget,
        )
        self.assertEqual(result.status, REQUEST_REJECTED)
        self.assertEqual(state["calls"], 1)
        self.assertEqual(budget.used, 0)
        self.assertEqual(budget.total_used, 1)
        self.assertTrue(result.attempts[0].get("scientific_slot_refunded"))


class FormatCorrectionLadderTest(unittest.TestCase):
    def test_second_round_recovers_double_format_failure(self) -> None:
        state, transport = script_transport(
            [
                no_call_response(),
                no_call_response(),
                fake_response({"candidates": []}),
            ]
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=ProviderRequestBudget(limit=4),
            max_correction_rounds=2,
        )
        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 3)
        self.assertEqual(
            [record["kind"] for record in result.attempts],
            ["initial", "format_correction", "format_correction"],
        )
        self.assertEqual(
            [entry["round"] for entry in result.repair_history],
            [1, 2],
        )
        self.assertEqual(result.repair_history[-1]["final_result"], "accepted")

    def test_ladder_round_two_reports_the_fresh_errors(self) -> None:
        state, transport = script_transport(
            [
                no_call_response(),
                fake_response({"candidates": []}, calls=2),
                fake_response({"unexpected": True}),
            ]
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=ProviderRequestBudget(limit=4),
            max_correction_rounds=2,
        )
        self.assertEqual(result.status, SUBMISSION_FORMAT_FAILURE)
        self.assertEqual(state["calls"], 3)
        self.assertTrue(result.repair_history[1]["trigger_errors"])
        self.assertTrue(result.correction_errors)

    def test_second_malformed_round_requests_fresh_regeneration(self) -> None:
        first_raw = '{"candidates":[{"identifier":"broken one"}'
        second_raw = '{"candidates":[{"identifier":"broken two"}'
        state, transport = script_transport(
            [
                fake_response(first_raw),
                fake_response(second_raw),
                fake_response({"candidates": []}),
            ]
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=ProviderRequestBudget(limit=4),
            max_correction_rounds=2,
        )

        self.assertEqual(result.status, OK)
        self.assertIn(first_raw, state["messages"][1][-1]["content"])
        final_correction = state["messages"][2][-1]["content"]
        self.assertNotIn(second_raw, final_correction)
        self.assertIn("regenerate", final_correction.casefold())

    def test_default_ladder_stays_single_round(self) -> None:
        state, transport = script_transport(
            [no_call_response(), no_call_response()]
        )
        result = execute_with_format_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            sleep=lambda _: None,
            request_budget=ProviderRequestBudget(limit=4),
        )
        self.assertEqual(result.status, SUBMISSION_FORMAT_FAILURE)
        self.assertEqual(state["calls"], 2)
        self.assertEqual(len(result.repair_history), 1)


class FormatCorrectionTest(unittest.TestCase):
    def test_missing_call_is_corrected_once(self) -> None:
        state, transport = script_transport(
            [no_call_response(), fake_response({"candidates": []})]
        )
        result = run(transport)
        self.assertEqual(result.status, OK)
        correction_messages = state["messages"][1]
        self.assertEqual(len(correction_messages), 2)
        self.assertEqual(correction_messages[0]["content"], "submit")
        correction = correction_messages[-1]["content"]
        self.assertIn("SUBMISSION CORRECTION", correction)
        self.assertIn("missing_submission_call", correction)
        # Assistant prose from the failed response is never replayed.
        self.assertNotIn("thinking out loud", correction)
        self.assertEqual(result.repair_history[0]["type"], "format_correction")
        self.assertEqual(result.repair_history[0]["final_status"], OK)
        self.assertEqual(result.repair_history[0]["physical_requests_consumed"], 1)

    def test_terminal_format_failure_records_both_error_sets(self) -> None:
        state, transport = script_transport([no_call_response(), no_call_response()])
        result = run(transport)
        self.assertEqual(result.status, SUBMISSION_FORMAT_FAILURE)
        self.assertEqual(state["calls"], 2)
        self.assertTrue(result.initial_errors)
        self.assertTrue(result.correction_errors)
        kinds = [record["kind"] for record in result.attempts]
        self.assertIn("format_correction", kinds)
        self.assertEqual(
            [record["physical_request_index"] for record in result.attempts],
            [1, 2],
        )

    def test_malformed_arguments_replay_raw_text(self) -> None:
        state, transport = script_transport(
            [fake_response("{not json", calls=1), fake_response({"candidates": []})]
        )
        result = run(transport)
        self.assertEqual(result.status, OK)
        correction = state["messages"][1][-1]["content"]
        self.assertIn("malformed_arguments", correction)
        self.assertIn("{not json", correction)

    def test_multiple_calls_report_names_and_counts_only(self) -> None:
        state, transport = script_transport(
            [fake_response({"candidates": []}, calls=2), fake_response({"candidates": []})]
        )
        result = run(transport)
        self.assertEqual(result.status, OK)
        correction = state["messages"][1][-1]["content"]
        self.assertIn("multiple_submission_calls", correction)
        self.assertIn("submit_candidate_roster", correction)
        self.assertNotIn('"candidates"', correction)

    def test_schema_errors_are_format_failures_with_paths(self) -> None:
        state, transport = script_transport(
            [fake_response({"wrong": 1}), fake_response({"candidates": []})]
        )
        result = run(transport)
        self.assertEqual(result.status, OK)
        correction = state["messages"][1][-1]["content"]
        self.assertIn("missing required property 'candidates'", correction)
        self.assertIn("unexpected property 'wrong'", correction)

    def test_correction_demands_one_complete_submission(self) -> None:
        state, transport = script_transport(
            [no_call_response(), fake_response({"candidates": []})]
        )
        result = run(transport)
        self.assertEqual(result.status, OK)
        correction = state["messages"][1][-1]["content"]
        self.assertIn("must remain one complete submission", correction)
        self.assertIn("no previously present property may be dropped", correction)
        self.assertIn("explicit null", correction)


class EvidenceCorrectionTest(unittest.TestCase):
    ISSUES = [
        EvidenceIssue(
            "$.candidates[0].identifiers[0]",
            "identifier_not_verbatim",
            "identifier 'X' does not occur verbatim",
        )
    ]

    def run_evidence(self, transport, previous, issues=None, validate_fn=lambda payload: []):
        return execute_with_evidence_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            previous_payload=previous,
            issues=issues if issues is not None else self.ISSUES,
            validate_fn=validate_fn,
            sleep=lambda _: None,
        )

    def test_correction_message_carries_errors_and_previous_args(self) -> None:
        message = build_evidence_correction_message(
            self.ISSUES, {"candidates": [{"identifiers": []}]}, TOOL
        )
        self.assertIn("EVIDENCE CORRECTION", message)
        self.assertIn("identifier_not_verbatim", message)
        self.assertIn("$.candidates[0].identifiers[0]", message)
        self.assertIn('"candidates"', message)
        self.assertIn("preserve every unaffected value", message)
        self.assertIn("must remain one complete submission", message)
        self.assertIn("no previously present property may be dropped", message)

    def test_corrected_submission_dropping_required_property_is_terminal(self) -> None:
        previous = {
            "candidates": [
                {"identifiers": [{"value": "X"}], "qualification": {"reason": "r"}}
            ]
        }
        dropped = {"reviewed_exclusions": []}
        _, transport = script_transport([fake_response(dropped)])
        result = self.run_evidence(transport, previous)
        self.assertEqual(result.status, EVIDENCE_VALIDATION_FAILURE)
        rendered = "\n".join(result.correction_errors)
        self.assertIn("missing required property 'candidates'", rendered)

    def test_malformed_evidence_reply_recovers_with_shared_budget_and_usage(self) -> None:
        previous = {"candidates": [{"identifiers": [{"value": "X"}], "note": "keep"}]}
        corrected = {"candidates": [{"identifiers": [{"value": "Y"}], "note": "drift"}]}
        state, transport = script_transport([
            with_usage(fake_response("{broken"), 11),
            with_usage(fake_response(corrected), 13),
        ])
        budget = ProviderRequestBudget(limit=4, transport_retry_limit=2, total_limit=12)
        result = execute_with_evidence_correction(
            transport=transport, transport_kwargs={"model": "fake"},
            tool_name=TOOL, schema=SCHEMA, messages=MESSAGES,
            previous_payload=previous, issues=self.ISSUES, validate_fn=lambda _: [],
            request_budget=budget, sleep=lambda _: None,
        )
        self.assertEqual(result.status, OK)
        self.assertEqual(state["calls"], 2)
        self.assertEqual(result.payload["candidates"][0]["note"], "keep")
        self.assertEqual([u["total_tokens"] for u in result.usages], [11, 13])
        self.assertEqual([a["kind"] for a in result.attempts], ["evidence_correction", "format_correction"])
        self.assertEqual(sum(h["physical_requests_consumed"] for h in result.repair_history), 2)

    def test_evidence_format_recovery_cannot_exceed_existing_budget(self) -> None:
        state, transport = script_transport([fake_response("{broken"), fake_response({"candidates": []})])
        result = execute_with_evidence_correction(
            transport=transport, transport_kwargs={}, tool_name=TOOL, schema=SCHEMA,
            messages=MESSAGES, previous_payload={"candidates": []}, issues=self.ISSUES,
            validate_fn=lambda _: [], sleep=lambda _: None,
            request_budget=ProviderRequestBudget(limit=1, transport_retry_limit=2, total_limit=12),
        )
        self.assertEqual(result.status, REQUEST_BUDGET_EXHAUSTED)
        self.assertEqual(state["calls"], 1)
        self.assertIsNone(result.payload)

    def test_format_recovery_without_initial_usage_does_not_double_count(self) -> None:
        _, transport = script_transport([
            fake_response("{broken"), with_usage(fake_response({"candidates": []}), 13),
        ])
        result = self.run_evidence(transport, {"candidates": []})
        self.assertEqual(result.status, OK)
        self.assertEqual(result.repair_history[0]["usage"], [])
        self.assertEqual(result.repair_history[1]["usage"], [{"total_tokens": 13}])

    def test_evidence_format_recovery_stops_at_configured_rounds(self) -> None:
        state, transport = script_transport([fake_response("{broken")] * 4)
        result = execute_with_evidence_correction(
            transport=transport, transport_kwargs={}, tool_name=TOOL, schema=SCHEMA,
            messages=MESSAGES, previous_payload={"candidates": []}, issues=self.ISSUES,
            validate_fn=lambda _: [], sleep=lambda _: None, max_correction_rounds=2,
            request_budget=ProviderRequestBudget(limit=4, transport_retry_limit=2, total_limit=12),
        )
        self.assertEqual(result.status, EVIDENCE_VALIDATION_FAILURE)
        self.assertEqual(state["calls"], 3)
        self.assertTrue(result.correction_errors)
        self.assertIsNone(result.payload)

    def test_format_recovered_payload_still_cannot_change_membership(self) -> None:
        _, transport = script_transport([fake_response("{broken"), fake_response({"candidates": []})])
        result = self.run_evidence(transport, {"candidates": [{"identifiers": [{"value": "X"}]}]})
        self.assertEqual(result.status, CORRECTION_DRIFT)
        self.assertIsNone(result.payload)

    def test_projection_deletes_flagged_value_and_restores_sibling_bytes(self) -> None:
        previous = {"quantities": [
            {"quantity": "ra", "values": [{"value": "10.00"}, {"value": "-20"}]},
            {"quantity": "dec", "values": [{"value": "-20.00", "condition": "original"}]},
        ]}
        corrected = json.loads(json.dumps(previous))
        corrected["quantities"][0]["values"].pop()
        corrected["quantities"][1]["values"][0]["value"] = "-21"
        roots = {"$.quantities[0].values[1].value"}
        projected = project_allowed_corrections(previous, corrected, roots)
        self.assertIsNotNone(projected)
        self.assertEqual(drift_violations(previous, projected, roots), [])
        self.assertEqual(json.dumps(projected["quantities"][1]), json.dumps(previous["quantities"][1]))
        self.assertEqual(projected["quantities"][0]["values"], [{"value": "10.00"}])
        self.assertEqual(len(previous["quantities"][0]["values"]), 2)

    def test_projection_rejects_ambiguous_or_unflagged_deletion(self) -> None:
        previous = {"items": [{"value": "a"}, {"value": "b"}, {"value": "c"}]}
        for corrected, roots in [
            ({"items": [{"value": "a"}, {"value": "b"}]}, {"$.items[1]"}),
            ({"items": [{"value": "x"}, {"value": "c"}]}, {"$.items[0]", "$.items[1]"}),
            ({"items": [{"value": "c"}, {"value": "a"}]}, {"$.items[1]"}),
        ]:
            with self.subTest(corrected=corrected):
                self.assertIsNone(project_allowed_corrections(previous, corrected, roots))

    def test_accepted_when_repair_stays_in_scope(self) -> None:
        previous = {"candidates": [{"identifiers": [{"value": "X"}], "qualification": {"reason": "r"}}]}
        corrected = {"candidates": [{"identifiers": [{"value": "Y"}], "qualification": {"reason": "r"}}]}
        _, transport = script_transport([fake_response(corrected)])
        result = self.run_evidence(transport, previous)
        self.assertEqual(result.status, OK)
        self.assertEqual(result.payload, corrected)

    def test_drift_guard_discards_unrelated_scalar_change(self) -> None:
        previous = {"candidates": [{"identifiers": [{"value": "X"}], "qualification": {"reason": "r"}}]}
        corrected = {"candidates": [{"identifiers": [{"value": "Y"}], "qualification": {"reason": "rewritten"}}]}
        _, transport = script_transport([fake_response(corrected)])
        result = self.run_evidence(transport, previous)
        self.assertEqual(result.status, OK)
        self.assertEqual(result.payload["candidates"][0]["identifiers"][0]["value"], "Y")
        self.assertEqual(result.payload["candidates"][0]["qualification"]["reason"], "r")
        self.assertTrue(result.unexpected_changes)
        self.assertEqual(
            result.repair_history[0]["final_status"], OK
        )
        self.assertEqual(
            result.repair_history[0]["final_result"],
            "accepted_with_unrelated_changes_discarded",
        )

    def test_projection_can_discard_an_unrelated_change_that_is_itself_invalid(self) -> None:
        previous = {
            "candidates": [
                {"value": "bad", "unrelated": "valid"}
            ]
        }
        corrected = {
            "candidates": [
                {"value": "good", "unrelated": "invalid"}
            ]
        }
        issues = [EvidenceIssue("$.candidates[0].value", "bad_value", "repair value")]

        def validate(payload):
            if payload["candidates"][0]["unrelated"] == "invalid":
                return [
                    EvidenceIssue(
                        "$.candidates[0].unrelated",
                        "new_error",
                        "unrelated rewrite is invalid",
                    )
                ]
            return []

        _, transport = script_transport([fake_response(corrected)])
        result = self.run_evidence(
            transport,
            previous,
            issues=issues,
            validate_fn=validate,
        )

        self.assertEqual(result.status, OK)
        self.assertEqual(
            result.payload,
            {"candidates": [{"value": "good", "unrelated": "valid"}]},
        )
        self.assertEqual(
            result.repair_history[0]["final_result"],
            "accepted_with_unrelated_changes_discarded",
        )

    def test_exactly_allowed_missing_field_can_be_added(self) -> None:
        previous = {
            "candidates": [
                {"value": "09:05:35.55", "unit": "hourangle", "note": "keep"}
            ]
        }
        corrected = {
            "candidates": [
                {
                    "value": "09:05:35.55",
                    "unit": "hourangle",
                    "coordinate_format": "sexagesimal_colon",
                    "note": "rewritten",
                }
            ]
        }
        issues = [
            EvidenceIssue(
                "$.candidates[0].coordinate_format",
                "coordinate_format_required",
                "coordinate values require coordinate_format",
            )
        ]

        def validate(payload):
            if "coordinate_format" not in payload["candidates"][0]:
                return issues
            return []

        _, transport = script_transport([fake_response(corrected)])
        result = self.run_evidence(
            transport,
            previous,
            issues=issues,
            validate_fn=validate,
        )

        self.assertEqual(result.status, OK)
        self.assertEqual(
            result.payload,
            {
                "candidates": [
                    {
                        "value": "09:05:35.55",
                        "unit": "hourangle",
                        "coordinate_format": "sexagesimal_colon",
                        "note": "keep",
                    }
                ]
            },
        )

    def test_unflagged_missing_field_addition_remains_drift(self) -> None:
        previous = {"candidates": [{"value": "bad"}]}
        corrected = {
            "candidates": [{"value": "good", "invented": "not allowed"}]
        }
        _, transport = script_transport([fake_response(corrected)])

        result = self.run_evidence(transport, previous)

        self.assertEqual(result.status, CORRECTION_DRIFT)

    def test_drift_guard_rejects_membership_change(self) -> None:
        previous = {"candidates": [{"identifiers": [{"value": "X"}]}]}
        corrected = {"candidates": []}
        _, transport = script_transport([fake_response(corrected)])
        result = self.run_evidence(transport, previous)
        self.assertEqual(result.status, CORRECTION_DRIFT)
        self.assertTrue(any("count changed" in item for item in result.unexpected_changes))

    def test_new_evidence_error_is_terminal(self) -> None:
        corrected = {"candidates": []}
        _, transport = script_transport([fake_response(corrected)])
        lingering = [EvidenceIssue("$.candidates", "x", "still broken")]
        result = self.run_evidence(
            transport, {"candidates": []}, validate_fn=lambda payload: lingering
        )
        self.assertEqual(result.status, EVIDENCE_VALIDATION_FAILURE)
        self.assertTrue(result.initial_errors)
        self.assertTrue(result.correction_errors)
        self.assertEqual(
            result.repair_history[0]["final_status"],
            EVIDENCE_VALIDATION_FAILURE,
        )
        self.assertEqual(result.repair_history[0]["final_result"], "failed")

    def test_usage_recorded_on_accept(self) -> None:
        previous = {"candidates": [{"identifiers": [{"value": "X"}], "qualification": {"reason": "r"}}]}
        corrected = {"candidates": [{"identifiers": [{"value": "Y"}], "qualification": {"reason": "r"}}]}
        _, transport = script_transport([with_usage(fake_response(corrected), 11)])
        result = self.run_evidence(transport, previous)
        self.assertEqual(result.status, OK)
        self.assertEqual([usage["total_tokens"] for usage in result.usages], [11])
        self.assertEqual(result.usage["total_tokens"], 11)

    def test_usage_recorded_on_drift_and_transport_paths(self) -> None:
        previous = {"candidates": [{"identifiers": [{"value": "X"}]}]}
        corrected = {"candidates": []}
        _, transport = script_transport([with_usage(fake_response(corrected), 13)])
        result = self.run_evidence(transport, previous)
        self.assertEqual(result.status, CORRECTION_DRIFT)
        self.assertEqual([usage["total_tokens"] for usage in result.usages], [13])

        _, failing = script_transport([transport_error("timeout", None, True)])
        result = self.run_evidence(failing, previous)
        self.assertEqual(result.status, TRANSPORT_FAILURE)
        self.assertEqual(result.usages, [])

    def test_drift_violations_unit(self) -> None:
        old = {"candidates": [{"a": 1, "b": {"c": 2}}], "reviewed_exclusions": []}
        same = {"candidates": [{"a": 1, "b": {"c": 2}}], "reviewed_exclusions": []}
        self.assertEqual(drift_violations(old, same, set()), [])
        changed = {"candidates": [{"a": 1, "b": {"c": 3}}], "reviewed_exclusions": []}
        self.assertEqual(
            drift_violations(old, changed, {"$.candidates[0].b"}), []
        )
        self.assertTrue(drift_violations(old, changed, set()))


class DriftGuardDeletionTest(unittest.TestCase):
    """deletion-only repairs of flagged array elements are permitted."""

    @staticmethod
    def payload(identifiers: list[str]) -> dict:
        return {
            "candidates": [
                {"identifiers": [{"value": value} for value in identifiers]}
            ],
            "reviewed_exclusions": [],
        }

    def test_flagged_duplicate_deletion_accepted(self) -> None:
        old = self.payload(["X", "X", "X"])
        new = self.payload(["X"])
        allowed = {"$.candidates[0].identifiers[1]", "$.candidates[0].identifiers[2]"}
        self.assertEqual(drift_violations(old, new, allowed), [])

    def test_flagged_edit_and_flagged_deletion_are_both_accepted(self) -> None:
        old = self.payload(["X", "Y", "Z"])
        new = self.payload(["X-corrected", "Z"])
        allowed = {
            "$.candidates[0].identifiers[0]",
            "$.candidates[0].identifiers[1]",
        }
        self.assertEqual(drift_violations(old, new, allowed), [])

    def test_unflagged_element_deletion_rejected(self) -> None:
        old = self.payload(["X", "Y", "Z"])
        new = self.payload(["Y", "Z"])
        allowed = {"$.candidates[0].identifiers[1]"}
        self.assertTrue(drift_violations(old, new, allowed))

    def test_insertion_rejected(self) -> None:
        old = self.payload(["X", "Y"])
        new = self.payload(["X", "Y", "Z"])
        allowed = {"$.candidates[0].identifiers[1]"}
        violations = drift_violations(old, new, allowed)
        self.assertTrue(any("changed length" in item for item in violations))

    def test_reorder_rejected(self) -> None:
        old = self.payload(["X", "Y", "Z"])
        new = self.payload(["Z", "X"])
        allowed = {"$.candidates[0].identifiers[1]"}
        self.assertTrue(drift_violations(old, new, allowed))

    def test_retained_element_edit_rejected(self) -> None:
        old = self.payload(["X", "Y", "Z"])
        new = self.payload(["X", "Z2"])
        allowed = {"$.candidates[0].identifiers[1]"}
        self.assertTrue(drift_violations(old, new, allowed))

    def test_roster_level_counts_stay_frozen(self) -> None:
        old = self.payload(["X"]) | {"candidates": [{"identifiers": []}, {"identifiers": []}]}
        new = self.payload(["X"]) | {"candidates": [{"identifiers": []}]}
        violations = drift_violations(old, new, {"$.candidates[1]"})
        self.assertTrue(any("count changed" in item for item in violations))

    def test_contribution_range_group_count_stays_frozen(self) -> None:
        old = {
            "object_contributions": [],
            "range_groups": [{"range_notation": "OBJ1-3"}],
            "reviewed_exclusions": [],
        }
        new = {**old, "range_groups": []}
        violations = drift_violations(old, new, {"$.range_groups[0]"})
        self.assertTrue(any("range_groups count changed" in item for item in violations))

    def test_evidence_correction_accepts_duplicate_deletion(self) -> None:
        # Duplicate evidence items are flagged; the correction
        # deletes exactly the flagged duplicates and nothing else.
        previous = {
            "candidates": [
                {
                    "identifiers": [
                        {"value": "STAR-1"},
                        {"value": "STAR-1"},
                        {"value": "STAR-1"},
                    ],
                    "qualification": {"reason": "r"},
                }
            ]
        }
        corrected = {
            "candidates": [
                {"identifiers": [{"value": "STAR-1"}], "qualification": {"reason": "r"}}
            ]
        }
        issues = [
            EvidenceIssue(
                "$.candidates[0].identifiers[1]",
                "duplicate_identifier_within_candidate",
                "identifier 'STAR-1' repeats identifiers[0]",
            ),
            EvidenceIssue(
                "$.candidates[0].identifiers[2]",
                "duplicate_identifier_within_candidate",
                "identifier 'STAR-1' repeats identifiers[0]",
            ),
        ]
        _, transport = script_transport([fake_response(corrected)])
        result = execute_with_evidence_correction(
            transport=transport,
            transport_kwargs={"model": "fake"},
            tool_name=TOOL,
            schema=SCHEMA,
            messages=MESSAGES,
            previous_payload=previous,
            issues=issues,
            validate_fn=lambda payload: [],
            sleep=lambda _: None,
        )
        self.assertEqual(result.status, OK)
        self.assertEqual(result.payload, corrected)


class JsonObjectModeTest(unittest.TestCase):
    """content-mode parsing mirrors tool parsing discipline."""

    def test_clean_content_json_accepted(self) -> None:
        _, transport = script_transport([content_response({"candidates": []})])
        result = run(transport, mode="json_object")
        self.assertEqual(result.status, OK)
        self.assertEqual(result.payload, {"candidates": []})

    def test_missing_content_is_format_failure(self) -> None:
        _, transport = script_transport([content_response("")])
        result = run(transport, mode="json_object")
        self.assertEqual(result.status, SUBMISSION_FORMAT_FAILURE)
        self.assertIn("missing_submission_call", result.initial_errors[0])

    def test_content_trailing_brace_recovers_via_d055(self) -> None:
        _, transport = script_transport(
            [content_response(json.dumps({"candidates": []}) + "}")]
        )
        result = run(transport, mode="json_object")
        self.assertEqual(result.status, OK)
        self.assertEqual(result.attempts[-1]["salvage"]["tail_length"], 1)

    def test_format_correction_uses_content_wording(self) -> None:
        state, transport = script_transport(
            [content_response("{not json"), content_response({"candidates": []})]
        )
        result = run(transport, mode="json_object")
        self.assertEqual(result.status, OK)
        correction = state["messages"][1][-1]["content"]
        self.assertIn("as exactly one JSON object in your response content", correction)
        self.assertNotIn("by calling submit_candidate_roster", correction)

    def test_evidence_correction_uses_content_wording(self) -> None:
        issues = [
            EvidenceIssue(
                "$.candidates[0].identifiers[0]",
                "identifier_not_verbatim",
                "identifier 'X' does not occur verbatim",
            )
        ]
        message = build_evidence_correction_message(
            issues, {"candidates": [{"identifiers": []}]}, TOOL, mode="json_object"
        )
        self.assertIn("as exactly one JSON object in your response content", message)
        self.assertNotIn("by calling submit_candidate_roster", message)


class TrailingContentRecoveryTest(unittest.TestCase):
    """provider-appended trailing bytes are discarded with an audit trail."""

    def test_extra_closing_brace_recovers_with_record(self) -> None:
        arguments = json.dumps({"candidates": []}) + "}"
        state, transport = script_transport([fake_response(arguments)])
        result = run(transport)
        self.assertEqual(result.status, OK)
        self.assertEqual(result.payload, {"candidates": []})
        self.assertEqual(state["calls"], 1)  # no correction round needed
        salvage = result.attempts[-1]["salvage"]
        self.assertEqual(salvage["kind"], "trailing_content_after_json_document")
        self.assertEqual(salvage["tail_length"], 1)
        self.assertEqual(
            salvage["tail_sha256"], hashlib.sha256("}".encode("utf-8")).hexdigest()
        )

    def test_trailing_prose_recovers(self) -> None:
        tail = " } extra provider bytes"
        arguments = json.dumps({"candidates": []}) + tail
        _, transport = script_transport([fake_response(arguments)])
        result = run(transport)
        self.assertEqual(result.status, OK)
        self.assertEqual(result.attempts[-1]["salvage"]["tail_length"], len(tail))

    def test_non_object_first_document_is_not_recovered(self) -> None:
        _, transport = script_transport([fake_response("[1, 2]]")])
        result = run(transport)
        self.assertEqual(result.status, SUBMISSION_FORMAT_FAILURE)
        self.assertIn("malformed_arguments", result.initial_errors[0])

    def test_genuinely_malformed_arguments_are_not_recovered(self) -> None:
        _, transport = script_transport([fake_response('{"candidates": [')])
        result = run(transport)
        self.assertEqual(result.status, SUBMISSION_FORMAT_FAILURE)


class UsageAccountingTest(unittest.TestCase):
    """Every received response's usage must reach the cost ledger."""

    def test_initial_success_records_single_usage(self) -> None:
        _, transport = script_transport(
            [with_usage(fake_response({"candidates": []}), 5)]
        )
        result = run(transport)
        self.assertEqual(result.status, OK)
        self.assertEqual([usage["total_tokens"] for usage in result.usages], [5])
        self.assertEqual(result.usage["total_tokens"], 5)

    def test_format_correction_records_both_usages(self) -> None:
        _, transport = script_transport(
            [
                with_usage(no_call_response(), 3),
                with_usage(fake_response({"candidates": []}), 7),
            ]
        )
        result = run(transport)
        self.assertEqual(result.status, OK)
        self.assertEqual([usage["total_tokens"] for usage in result.usages], [3, 7])
        self.assertEqual(result.usage["total_tokens"], 7)

    def test_terminal_format_failure_keeps_both_usages(self) -> None:
        _, transport = script_transport(
            [with_usage(no_call_response(), 3), with_usage(no_call_response(), 4)]
        )
        result = run(transport)
        self.assertEqual(result.status, SUBMISSION_FORMAT_FAILURE)
        self.assertEqual([usage["total_tokens"] for usage in result.usages], [3, 4])

    def test_transport_only_path_has_no_usage(self) -> None:
        _, transport = script_transport([transport_error("timeout", None, True)])
        result = run(transport, sleep=lambda _: None)
        self.assertEqual(result.status, TRANSPORT_FAILURE)
        self.assertEqual(result.usages, [])


if __name__ == "__main__":
    unittest.main()
