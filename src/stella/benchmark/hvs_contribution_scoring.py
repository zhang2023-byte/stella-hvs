"""Three-layer contribution-first benchmark scoring.

Layers, reported separately with no composite and no pass/fail verdict:

- L0: paper delivery, format validity, per-object quantity delivery.
- L1: paper-object contribution identification precision/recall/F1.
- L2: multivalue quantity completeness and agreement via deterministic,
  order-independent bipartite multiset matching.
- Diagnostics: contribution type, paper-boundness claim,
  source category, and required summary/evidence presence.

Public scorecards carry aggregates, rates, and hashes only; item rows live
in the private details artifact.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from pathlib import Path
from typing import Any

from stella.lit.identity import (
    CandidateIdentity,
    _unique_coordinate_degrees,
    identity_from_contribution,
    normalize_name,
    parse_gaia_id,
)
from stella.benchmark.scoring import (
    _coordinate_value_degrees,
    compare_quantity,
    match_gold_to_ai,
)
from stella.lit.schema_specs import (
    HVS_CONTRIBUTION_QUANTITIES,
    HVS_CONTRIBUTION_QUANTITIES_V1,
)

STRICT_STATUSES = ("value_match", "value_match_cross_format")
LENIENT_STATUSES = ("within_gold_error",)
CONTRIBUTION_TYPES = ("candidates_found", "follow_up")
BOUNDNESS_STATUSES = (
    "unbound",
    "possibly_unbound",
    "bound",
    "no_overall_conclusion",
    "not_assessed",
)
SOURCE_KINDS = ("this_paper", "prior_work", "unclear")

_VALUE_COMPONENTS = (
    "value",
    "error",
    "lower_error",
    "upper_error",
    "unit",
    "limit_kind",
    "range_lower",
    "range_upper",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rate(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _prf(tp: float, fp: float, fn: float) -> dict[str, float | None]:
    precision = _rate(tp, tp + fp)
    recall = _rate(tp, tp + fn)
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall > 0
        else None
    )
    return {"precision": precision, "recall": recall, "f1": f1}


# ---------------------------------------------------------------------------
# Identity adapters



def gold_contribution_identity(gold_contribution: dict[str, Any]) -> CandidateIdentity:
    return identity_from_contribution(gold_contribution)



def _value_fingerprint(value: dict[str, Any], *, schema_version: int = 3) -> str:
    components = {key: value.get(key) for key in _VALUE_COMPONENTS}
    if schema_version == 4:
        components.update(
            {key: value.get(key) for key in (
                "interval_kind", "representation", "coverage",
                "lower_quantile", "upper_quantile",
            )}
        )
        components["error_components"] = sorted(
            value.get("error_components") or [], key=lambda item: item["name"]
        )
    return json.dumps(
        components,
        ensure_ascii=False,
        sort_keys=True,
    )


def _value_tiebreak_fingerprint(value: dict[str, Any], *, schema_version: int = 3) -> str:
    """Canonical full-record ordering only; never a scientific match key."""

    ordering_record = {key: item for key, item in value.items() if key != "paper_preferred"}
    if schema_version == 4 and "error_components" in ordering_record:
        ordering_record["error_components"] = sorted(
            ordering_record["error_components"] or [], key=lambda item: item["name"]
        )
    return json.dumps(
        ordering_record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _reported_number_matches(left: Any, right: Any) -> bool:
    """Compare one printed scalar without inferring any uncertainty or scale."""

    left_missing = left is None or left == ""
    right_missing = right is None or right == ""
    if left_missing or right_missing:
        return left_missing and right_missing
    return compare_quantity(
        "reported_scalar", {"value": left}, {"value": right}
    ).get("status") == "value_match"


def _v4_structure_status(gold: dict, ai: dict) -> str | None:
    for key in ("coverage", "lower_quantile", "upper_quantile"):
        gold_metadata, ai_metadata = gold.get(key), ai.get(key)
        if gold_metadata is None or ai_metadata is None:
            if gold_metadata is not ai_metadata:
                return "interval_metadata_mismatch"
            continue
        if (
            gold_metadata.get("unit") != ai_metadata.get("unit")
            or not _reported_number_matches(
                gold_metadata.get("value"), ai_metadata.get("value")
            )
        ):
            return "interval_metadata_mismatch"

    gold_components = gold.get("error_components") or []
    ai_components = ai.get("error_components") or []
    gold_named = {item.get("name"): item for item in gold_components}
    ai_named = {item.get("name"): item for item in ai_components}
    if (
        len(gold_named) != len(gold_components)
        or len(ai_named) != len(ai_components)
        or gold_named.keys() != ai_named.keys()
    ):
        return "uncertainty_components_mismatch"
    for name, gold_component in gold_named.items():
        if any(
            not _reported_number_matches(gold_component.get(key), ai_named[name].get(key))
            for key in ("error", "lower_error", "upper_error")
        ):
            return "uncertainty_components_mismatch"
    return None


def _pair_outcome(
    quantity: str, gold_value: dict, ai_value: dict, *, schema_version: int = 3
) -> dict[str, Any]:
    status = compare_quantity(quantity, gold_value, ai_value).get("status")
    if schema_version == 4 and status in STRICT_STATUSES + LENIENT_STATUSES:
        status = _v4_structure_status(gold_value, ai_value) or status
    strict = status in STRICT_STATUSES
    lenient = status in LENIENT_STATUSES
    return {
        "status": status,
        "strict": strict,
        "lenient": lenient,
        "gold_fingerprint": _value_fingerprint(gold_value, schema_version=schema_version),
        "ai_fingerprint": _value_fingerprint(ai_value, schema_version=schema_version),
        "gold_tiebreak": _value_tiebreak_fingerprint(gold_value, schema_version=schema_version),
        "ai_tiebreak": _value_tiebreak_fingerprint(ai_value, schema_version=schema_version),
        "metadata_affinity": (
            _same_nonempty_text(gold_value.get("condition"), ai_value.get("condition")),
            _same_nonempty_text(gold_value.get("source_note"), ai_value.get("source_note")),
            int(
                bool(gold_value.get("source"))
                and gold_value.get("source") == ai_value.get("source")
            ),
        ),
    }


_LOG_REPRESENTATION_RE = re.compile(
    r"(?:\blog(?:arithm(?:ic)?)?\b|\blog\s*(?:_|\{)?10(?:\})?)",
    re.IGNORECASE,
)
_DISTANCE_MODULUS_RE = re.compile(r"\bdistance\s+modulus\b", re.IGNORECASE)


def _same_nonempty_text(left: Any, right: Any) -> int:
    left_text = " ".join(str(left or "").split()).casefold()
    right_text = " ".join(str(right or "").split()).casefold()
    return int(bool(left_text) and left_text == right_text)


def _limit_shape(value: dict[str, Any]) -> str:
    kind = str(value.get("limit_kind") or "").strip()
    return "exact" if kind in {"", "none"} else kind


def _scale_family(quantity: str, value: dict[str, Any], *, schema_version: int = 3) -> str:
    if schema_version == 4 and value.get("representation") is not None:
        representation = value["representation"]
        return "logarithmic" if representation == "log10" else representation
    description = " ".join(
        str(value.get(key) or "") for key in ("condition", "source_note", "notes")
    )
    unit = str(value.get("unit") or "").strip().casefold()
    if quantity == "observed_phase_space.distance" and (
        unit == "mag" or _DISTANCE_MODULUS_RE.search(description)
    ):
        return "distance_modulus"
    if unit == "dex" or _LOG_REPRESENTATION_RE.search(description):
        return "logarithmic"
    return "linear"


def _representation_compatible(
    quantity: str,
    gold_value: dict[str, Any],
    ai_value: dict[str, Any],
    *,
    schema_version: int = 3,
) -> bool:
    """Return whether two records can describe the same printed representation.

    Shape and linear/log scale are hard matching gates. Coordinate decimal and
    sexagesimal forms deliberately stay in one family because the scorer has a
    dedicated cross-format bridge; probability fraction/percent spellings also
    remain compatible under the existing comparison rule.
    """

    if _limit_shape(gold_value) != _limit_shape(ai_value):
        return False
    if schema_version == 4:
        if gold_value.get("interval_kind") != ai_value.get("interval_kind"):
            return False
        if _limit_shape(gold_value) == "range" and gold_value.get("interval_kind") not in {
            "ordinary_range", "prior_support", "confidence", "credible", "statistical_interval",
        }:
            return False
    if quantity in {"observed_phase_space.ra", "observed_phase_space.dec"}:
        return True
    return _scale_family(quantity, gold_value, schema_version=schema_version) == _scale_family(
        quantity, ai_value, schema_version=schema_version
    )


def match_value_multisets(
    quantity: str,
    gold_values: list[dict[str, Any]],
    ai_values: list[dict[str, Any]],
    *,
    schema_version: int = 3,
) -> dict[str, Any]:
    """Deterministic order-independent bipartite multiset matching.

    Builds only representation-compatible edges, then optimizes
    lexicographically: maximum paired values, maximum strict agreement,
    maximum lenient agreement, and metadata affinity. Final ties break on the
    sorted sequence of full-record fingerprints, independently of array order
    and any IDs.
    """

    if schema_version not in (1, 2, 3, 4):
        raise ValueError("unsupported contribution quantity scoring schema version")
    gold_count, ai_count = len(gold_values), len(ai_values)
    outcomes = [
        [
            _pair_outcome(quantity, gold, ai, schema_version=schema_version)
            if _representation_compatible(quantity, gold, ai, schema_version=schema_version)
            else None
            for ai in ai_values
        ]
        for gold in gold_values
    ]
    # State stores (objective, sorted pair fingerprints, index pairs). Skipping
    # a Gold value is always available, so incompatible representations can
    # remain gold_only/ai_only even when both multisets have the same size.
    memo: dict[
        tuple[int, int],
        tuple[tuple[int, ...], tuple[tuple[str, str], ...], tuple[tuple[int, int], ...]],
    ] = {}

    def solve(
        gold_index: int, ai_mask: int
    ) -> tuple[
        tuple[int, ...],
        tuple[tuple[str, str], ...],
        tuple[tuple[int, int], ...],
    ]:
        state = (gold_index, ai_mask)
        if state in memo:
            return memo[state]
        if gold_index >= gold_count:
            return (0, 0, 0, 0, 0, 0), (), ()

        candidates = [solve(gold_index + 1, ai_mask)]
        for ai_index, outcome in enumerate(outcomes[gold_index]):
            if outcome is None or ai_mask & (1 << ai_index):
                continue
            rest_objective, rest_keys, rest_pairs = solve(
                gold_index + 1, ai_mask | (1 << ai_index)
            )
            metadata = outcome["metadata_affinity"]
            objective = (
                rest_objective[0] + 1,
                rest_objective[1] + int(outcome["strict"]),
                rest_objective[2] + int(outcome["lenient"]),
                rest_objective[3] + metadata[0],
                rest_objective[4] + metadata[1],
                rest_objective[5] + metadata[2],
            )
            pair_key = (outcome["gold_tiebreak"], outcome["ai_tiebreak"])
            candidates.append(
                (
                    objective,
                    tuple(sorted(rest_keys + (pair_key,))),
                    ((gold_index, ai_index),) + rest_pairs,
                )
            )

        best_objective = max(item[0] for item in candidates)
        winner = min(
            (item for item in candidates if item[0] == best_objective),
            key=lambda item: (item[1], item[2]),
        )
        memo[state] = winner
        return winner

    _objective, _keys, matched_indices = solve(0, 0)
    pairs: list[dict[str, Any]] = []
    for gold_index, ai_index in matched_indices:
        outcome = outcomes[gold_index][ai_index]
        assert outcome is not None
        pairs.append(
            {
                "gold_index": gold_index,
                "ai_index": ai_index,
                "status": outcome["status"],
                "source_kind_gold": gold_values[gold_index].get("source"),
                "source_kind_ai": ai_values[ai_index].get("source"),
            }
        )

    paired_gold = {pair["gold_index"] for pair in pairs}
    paired_ai = {pair["ai_index"] for pair in pairs}
    return {
        "pairs": pairs,
        "gold_only": [index for index in range(gold_count) if index not in paired_gold],
        "ai_only": [index for index in range(ai_count) if index not in paired_ai],
    }


# ---------------------------------------------------------------------------
# Paper scoring


def _confusion(pairs: list[tuple[str, str]], labels: tuple[str, ...]) -> dict[str, int]:
    counts = {f"{gold}|{ai}": 0 for gold in labels for ai in labels}
    for gold, ai in pairs:
        key = f"{gold}|{ai}"
        if key in counts:
            counts[key] += 1
    return counts


def score_contribution_paper(
    gold_payload: dict[str, Any],
    ai_document: dict[str, Any] | None,
) -> dict[str, Any]:
    """Score one paper's contribution document against its gold annotation."""

    from stella.schema_registry import require_schema

    _name, gold_version = require_schema(
        gold_payload, "benchmark.hvs_contribution_annotation"
    )
    quantity_vocabulary = (
        HVS_CONTRIBUTION_QUANTITIES_V1
        if gold_version == 1
        else HVS_CONTRIBUTION_QUANTITIES
    )
    if ai_document is not None:
        try:
            _name, ai_version = require_schema(
                ai_document, "literature_hvs_contributions"
            )
        except ValueError:
            ai_version = None
        if gold_version == 4 and ai_version != 4:
            raise ValueError(
                "v4 contribution Gold requires an explicitly matching v4 extraction schema"
            )
        if ai_version is not None and ai_version != gold_version:
            raise ValueError(
                "contribution Gold and extraction schema versions must match"
            )

    gold_contributions = gold_payload.get("contributions") or []
    ai_contributions = (
        (ai_document or {}).get("object_contributions") or []
    )
    details: dict[str, Any] = {
        "arxiv_id": gold_payload.get("arxiv_id"),
        "l0": {
            "ai_document_delivered": ai_document is not None,
            "ai_schema_valid": False,
            "object_quantity_delivery": {
                "complete": 0,
                "partial": 0,
                "failed": 0,
            },
        },
    }
    if ai_document is not None:
        try:
            from stella.lit.hvs_contribution_models import (
                validate_literature_hvs_contributions_document,
            )

            validate_literature_hvs_contributions_document(ai_document)
            details["l0"]["ai_schema_valid"] = True
        except Exception:
            details["l0"]["ai_schema_valid"] = False
        for contribution in ai_contributions:
            status = contribution.get("quantity_extraction_status")
            key = status if status in ("complete", "partial") else "failed"
            details["l0"]["object_quantity_delivery"][key] += 1

    gold_identities = [gold_contribution_identity(item) for item in gold_contributions]
    ai_identities = [identity_from_contribution(item) for item in ai_contributions]
    matching = match_gold_to_ai(gold_identities, ai_identities)
    pairs = {item["gold_index"]: item["ai_index"] for item in matching["pairs"]}
    unmatched_gold = set(matching["unmatched_gold"])
    unmatched_ai = set(matching["unmatched_ai"])

    type_pairs: list[tuple[str, str]] = []
    status_pairs: list[tuple[str, str]] = []
    value_rows: list[dict[str, Any]] = []
    source_gold: list[Any] = []
    source_ai: list[Any] = []
    summary_audit = {"required_summary_present": 0, "required_evidence_present": 0, "matched": 0}

    l2_counts = {
        "gold_values": 0,
        "ai_values": 0,
        "paired": 0,
        "gold_only": 0,
        "ai_only": 0,
        "strict_agreement": 0,
        "lenient_agreement": 0,
        "mismatch": 0,
    }

    for gold_index, gold_contribution in enumerate(gold_contributions):
        gold_status = (gold_contribution.get("paper_boundness") or {}).get("status")
        if gold_index in unmatched_gold:
            status_pairs.append((gold_status, "gold_only"))
            for group in gold_contribution.get("quantities") or []:
                values = group.get("values") or []
                l2_counts["gold_values"] += len(values)
                l2_counts["gold_only"] += len(values)
            continue
        ai_contribution = ai_contributions[pairs[gold_index]]
        type_pairs.append(
            (
                gold_contribution.get("contribution_type") or "",
                ai_contribution.get("contribution_type") or "",
            )
        )
        status_pairs.append(
            (gold_status, (ai_contribution.get("paper_boundness") or {}).get("status"))
        )
        summary_audit["matched"] += 1
        if str(ai_contribution.get("contribution_summary") or "").strip():
            summary_audit["required_summary_present"] += 1
        if ai_contribution.get("contribution_evidence"):
            summary_audit["required_evidence_present"] += 1

        gold_groups = {item.get("quantity"): item for item in gold_contribution.get("quantities") or []}
        ai_groups = {item.get("quantity"): item for item in ai_contribution.get("quantities") or []}
        for quantity in quantity_vocabulary:
            gold_values = (gold_groups.get(quantity) or {}).get("values") or []
            ai_values = (ai_groups.get(quantity) or {}).get("values") or []
            if not gold_values and not ai_values:
                continue
            l2_counts["gold_values"] += len(gold_values)
            l2_counts["ai_values"] += len(ai_values)
            result = match_value_multisets(
                quantity, gold_values, ai_values, schema_version=gold_version
            )
            for pair in result["pairs"]:
                l2_counts["paired"] += 1
                if pair["status"] in STRICT_STATUSES:
                    l2_counts["strict_agreement"] += 1
                elif pair["status"] in LENIENT_STATUSES:
                    l2_counts["lenient_agreement"] += 1
                else:
                    l2_counts["mismatch"] += 1
                source_gold.append(pair["source_kind_gold"])
                source_ai.append(pair["source_kind_ai"])
                value_rows.append(
                    {
                        "quantity": quantity,
                        "status": pair["status"],
                        "source_kind_gold": pair["source_kind_gold"],
                        "source_kind_ai": pair["source_kind_ai"],
                    }
                )
            l2_counts["gold_only"] += len(result["gold_only"])
            l2_counts["ai_only"] += len(result["ai_only"])

    for ai_index in unmatched_ai:
        for group in ai_contributions[ai_index].get("quantities") or []:
            values = group.get("values") or []
            l2_counts["ai_values"] += len(values)
            l2_counts["ai_only"] += len(values)

    source_agreement = sum(
        1 for gold, ai in zip(source_gold, source_ai) if gold == ai
    )

    matched_count = len(gold_contributions) - len(unmatched_gold)
    type_correct = sum(1 for gold, ai in type_pairs if gold == ai)
    status_assigned = [pair for pair in status_pairs if pair[1] != "gold_only"]
    status_correct = sum(1 for gold, ai in status_assigned if gold == ai)

    details["l1"] = {
        "gold_contributions": len(gold_contributions),
        "ai_contributions": len(ai_contributions),
        "matched": matched_count,
        "gold_only": len(unmatched_gold),
        "ai_only": len(unmatched_ai),
        "match_methods": {
            method: sum(
                1 for item in matching["pairs"] if item.get("method") == method
            )
            for method in sorted(
                {str(item.get("method") or "") for item in matching["pairs"]}
            )
            if method
        },
    }
    details["l2"] = dict(l2_counts)
    details["diagnostics"] = {
        "contribution_type": {
            "matched": len(type_pairs),
            "correct": type_correct,
            "confusion": _confusion(type_pairs, CONTRIBUTION_TYPES),
        },
        "paper_boundness": {
            "gold_statuses": len(status_pairs),
            "assigned": len(status_assigned),
            "correct": status_correct,
            "confusion": _confusion(
                status_pairs, (*BOUNDNESS_STATUSES, "gold_only")
            ),
        },
        "source_kind": {
            "compared": len(source_gold),
            "agreement": source_agreement,
        },
        "summary_evidence": summary_audit,
    }
    details["value_rows"] = value_rows

    quantity_delivery = details["l0"]["object_quantity_delivery"]
    quantity_total = sum(quantity_delivery.values())
    aggregate = {
        "l0": {
            "document_delivery_rate": 1.0 if ai_document is not None else 0.0,
            "schema_valid_rate": (
                None
                if ai_document is None
                else (1.0 if details["l0"]["ai_schema_valid"] else 0.0)
            ),
            "object_quantity_complete_rate": _rate(
                quantity_delivery["complete"], quantity_total
            ),
        },
        "l1": {
            "matched": matched_count,
            "ai_only": len(unmatched_ai),
            "gold_only": len(unmatched_gold),
        }
        | _prf(matched_count, len(unmatched_ai), len(unmatched_gold)),
        "l2": dict(l2_counts)
        | {
            "value_recall": _rate(l2_counts["paired"], l2_counts["gold_values"]),
            "value_precision": _rate(l2_counts["paired"], l2_counts["ai_values"]),
            "strict_agreement_rate": _rate(
                l2_counts["strict_agreement"], l2_counts["paired"]
            ),
            "strict_end_to_end_rate": _rate(
                l2_counts["strict_agreement"], l2_counts["gold_values"]
            ),
        },
        "diagnostics": {
            "contribution_type": {
                "matched": len(type_pairs),
                "correct": type_correct,
                "accuracy": _rate(type_correct, len(type_pairs)),
                "confusion": _confusion(type_pairs, CONTRIBUTION_TYPES),
            },
            "paper_boundness": {
                "gold_statuses": len(status_pairs),
                "assigned": len(status_assigned),
                "correct": status_correct,
                "coverage": _rate(len(status_assigned), len(status_pairs)),
                "accuracy": _rate(status_correct, len(status_assigned)),
                "confusion": _confusion(
                    status_pairs, (*BOUNDNESS_STATUSES, "gold_only")
                ),
            },
            "source_kind": {
                "compared": len(source_gold),
                "agreement": source_agreement,
                "agreement_rate": _rate(source_agreement, len(source_gold)),
            },
            "summary_evidence": dict(summary_audit)
            | {
                "summary_presence_rate": _rate(
                    summary_audit["required_summary_present"],
                    summary_audit["matched"],
                ),
                "evidence_presence_rate": _rate(
                    summary_audit["required_evidence_present"],
                    summary_audit["matched"],
                ),
            },
        },
    }
    return {"details": details, "aggregate": aggregate}


def score_contribution_suite(
    gold_payloads: list[dict[str, Any]],
    ai_documents: dict[str, dict[str, Any] | None],
) -> dict[str, Any]:
    """Score a suite; returns the aggregate view and per-paper details."""

    target_versions = {(payload.get("schema") or {}).get("version") for payload in gold_payloads}
    if 4 in target_versions and target_versions != {4}:
        raise ValueError("a v4 contribution scoring suite cannot mix target versions")
    per_paper = []
    totals = {
        "papers": 0,
        "l0": {
            "documents_expected": 0,
            "documents_delivered": 0,
            "documents_missing": 0,
            "schema_valid": 0,
            "schema_invalid": 0,
            "object_quantity_delivery": {"complete": 0, "partial": 0, "failed": 0},
        },
        "l1": {"matched": 0, "ai_only": 0, "gold_only": 0},
        "l2": dict.fromkeys(
            (
                "gold_values",
                "ai_values",
                "paired",
                "gold_only",
                "ai_only",
                "strict_agreement",
                "lenient_agreement",
                "mismatch",
            ),
            0,
        ),
        "diagnostics": {
            "contribution_type": {
                "matched": 0,
                "correct": 0,
                "confusion": _confusion([], CONTRIBUTION_TYPES),
            },
            "paper_boundness": {
                "gold_statuses": 0,
                "assigned": 0,
                "correct": 0,
                "confusion": _confusion([], (*BOUNDNESS_STATUSES, "gold_only")),
            },
            "source_kind": {"compared": 0, "agreement": 0},
            "summary_evidence": {
                "matched": 0,
                "required_summary_present": 0,
                "required_evidence_present": 0,
            },
        },
    }
    for gold_payload in gold_payloads:
        arxiv_id = gold_payload.get("arxiv_id")
        ai_document = ai_documents.get(arxiv_id)
        result = score_contribution_paper(gold_payload, ai_document)
        per_paper.append(result["details"])
        totals["papers"] += 1
        totals["l0"]["documents_expected"] += 1
        totals["l0"]["documents_delivered"] += int(
            result["details"]["l0"]["ai_document_delivered"]
        )
        if result["details"]["l0"]["ai_document_delivered"]:
            schema_key = (
                "schema_valid"
                if result["details"]["l0"]["ai_schema_valid"]
                else "schema_invalid"
            )
            totals["l0"][schema_key] += 1
        else:
            totals["l0"]["documents_missing"] += 1
        for key in ("complete", "partial", "failed"):
            totals["l0"]["object_quantity_delivery"][key] += result["details"][
                "l0"
            ]["object_quantity_delivery"][key]
        totals["l1"]["matched"] += result["details"]["l1"]["matched"]
        totals["l1"]["ai_only"] += result["details"]["l1"]["ai_only"]
        totals["l1"]["gold_only"] += result["details"]["l1"]["gold_only"]
        for key in totals["l2"]:
            totals["l2"][key] += result["details"]["l2"][key]
        type_details = result["details"]["diagnostics"]["contribution_type"]
        totals["diagnostics"]["contribution_type"]["matched"] += type_details[
            "matched"
        ]
        totals["diagnostics"]["contribution_type"]["correct"] += type_details[
            "correct"
        ]
        for key, count in type_details["confusion"].items():
            totals["diagnostics"]["contribution_type"]["confusion"][key] += count
        boundness = result["details"]["diagnostics"]["paper_boundness"]
        for source_key, total_key in (
            ("gold_statuses", "gold_statuses"),
            ("assigned", "assigned"),
            ("correct", "correct"),
        ):
            totals["diagnostics"]["paper_boundness"][total_key] += boundness[
                source_key
            ]
        for key, count in boundness["confusion"].items():
            totals["diagnostics"]["paper_boundness"]["confusion"][key] += count
        for key in ("compared", "agreement"):
            diagnostics = result["details"]["diagnostics"]
            totals["diagnostics"]["source_kind"][key] += diagnostics[
                "source_kind"
            ][key]
        for key in (
            "matched",
            "required_summary_present",
            "required_evidence_present",
        ):
            totals["diagnostics"]["summary_evidence"][key] += result["details"][
                "diagnostics"
            ]["summary_evidence"][key]

    quantity_delivery = totals["l0"]["object_quantity_delivery"]
    quantity_total = sum(quantity_delivery.values())
    aggregate = {
        "l0": {
            "document_delivery_rate": _rate(
                totals["l0"]["documents_delivered"],
                totals["l0"]["documents_expected"],
            ),
            "schema_valid_rate": _rate(
                totals["l0"]["schema_valid"], totals["l0"]["documents_delivered"]
            ),
            "object_quantity_complete_rate": _rate(
                quantity_delivery["complete"], quantity_total
            ),
        },
        "l1": dict(totals["l1"])
        | _prf(
            totals["l1"]["matched"],
            totals["l1"]["ai_only"],
            totals["l1"]["gold_only"],
        ),
        "l2": dict(totals["l2"])
        | {
            "value_recall": _rate(
                totals["l2"]["paired"], totals["l2"]["gold_values"]
            ),
            "value_precision": _rate(
                totals["l2"]["paired"], totals["l2"]["ai_values"]
            ),
            "strict_agreement_rate": _rate(
                totals["l2"]["strict_agreement"], totals["l2"]["paired"]
            ),
            "strict_end_to_end_rate": _rate(
                totals["l2"]["strict_agreement"], totals["l2"]["gold_values"]
            ),
        },
        "diagnostics": {
            "contribution_type": {
                "matched": totals["diagnostics"]["contribution_type"]["matched"],
                "correct": totals["diagnostics"]["contribution_type"]["correct"],
                "accuracy": _rate(
                    totals["diagnostics"]["contribution_type"]["correct"],
                    totals["diagnostics"]["contribution_type"]["matched"],
                ),
                "confusion": dict(
                    totals["diagnostics"]["contribution_type"]["confusion"]
                ),
            },
            "paper_boundness": {
                "gold_statuses": totals["diagnostics"]["paper_boundness"][
                    "gold_statuses"
                ],
                "assigned": totals["diagnostics"]["paper_boundness"]["assigned"],
                "correct": totals["diagnostics"]["paper_boundness"]["correct"],
                "coverage": _rate(
                    totals["diagnostics"]["paper_boundness"]["assigned"],
                    totals["diagnostics"]["paper_boundness"]["gold_statuses"],
                ),
                "accuracy": _rate(
                    totals["diagnostics"]["paper_boundness"]["correct"],
                    totals["diagnostics"]["paper_boundness"]["assigned"],
                ),
                "confusion": dict(
                    totals["diagnostics"]["paper_boundness"]["confusion"]
                ),
            },
            "source_kind": dict(totals["diagnostics"]["source_kind"])
            | {
                "agreement_rate": _rate(
                    totals["diagnostics"]["source_kind"]["agreement"],
                    totals["diagnostics"]["source_kind"]["compared"],
                )
            },
            "summary_evidence": dict(totals["diagnostics"]["summary_evidence"])
            | {
                "summary_presence_rate": _rate(
                    totals["diagnostics"]["summary_evidence"][
                        "required_summary_present"
                    ],
                    totals["diagnostics"]["summary_evidence"]["matched"],
                ),
                "evidence_presence_rate": _rate(
                    totals["diagnostics"]["summary_evidence"][
                        "required_evidence_present"
                    ],
                    totals["diagnostics"]["summary_evidence"]["matched"],
                ),
            },
        },
    }
    result = {"aggregate": aggregate, "totals": totals, "papers": per_paper}
    if target_versions == {4}:
        result["target_schema_version"] = 4
    return result


def _score_output_version(suite_result: dict, scoring_contract: dict) -> int:
    target = scoring_contract.get("target") or {}
    gold = target.get("gold_schema") or {}
    ai = target.get("ai_schema") or {}
    version = gold.get("version")
    if (
        gold.get("name") != "benchmark.hvs_contribution_annotation"
        or ai.get("name") != "literature_hvs_contributions"
        or version not in (3, 4)
        or ai.get("version") != version
    ):
        raise ValueError("score output requires matching v3 or v4 contribution targets")
    if (version == 4) != (suite_result.get("target_schema_version") == 4):
        raise ValueError("scoring contract target does not match the scored suite")
    return version


def build_public_scorecard(
    suite_result: dict[str, Any],
    *,
    run_id: str,
    paper_delivery: dict[str, int],
    input_hashes: dict[str, Any],
    scoring_contract: dict[str, Any],
) -> dict[str, Any]:
    """Build the scorecard for the explicitly bound contribution target."""

    from stella.benchmark.hvs_contribution_scorecard import validate_scorecard_v3
    from stella.schema_registry import schema_ref

    version = _score_output_version(suite_result, scoring_contract)
    l0_totals = suite_result["totals"]["l0"]
    l0 = {
        "paper_delivery": paper_delivery,
        "documents": {
            key: l0_totals[key]
            for key in (
                "documents_expected",
                "documents_delivered",
                "documents_missing",
                "schema_valid",
                "schema_invalid",
            )
        }
        | {
            "delivery_rate": suite_result["aggregate"]["l0"][
                "document_delivery_rate"
            ],
            "schema_valid_rate": suite_result["aggregate"]["l0"][
                "schema_valid_rate"
            ],
        },
        "object_quantity_delivery": dict(l0_totals["object_quantity_delivery"])
        | {
            "complete_rate": suite_result["aggregate"]["l0"][
                "object_quantity_complete_rate"
            ]
        },
    }
    scorecard = {
        "schema": schema_ref("benchmark.hvs_contribution_scorecard", version),
        "run_id": run_id,
        "l0": l0,
        "l1": suite_result["aggregate"]["l1"],
        "l2": suite_result["aggregate"]["l2"],
        "diagnostics": suite_result["aggregate"]["diagnostics"],
        "papers_scored": suite_result["totals"]["papers"],
        "input_hashes": input_hashes,
        "scoring_contract": scoring_contract,
        "contract_note": "three quality layers and diagnostics; no fused score",
    }
    if version == 4:
        from stella.benchmark.hvs_contribution_scorecard import validate_scorecard_v4

        return validate_scorecard_v4(scorecard)
    return validate_scorecard_v3(scorecard)


def build_private_details(
    suite_result: dict[str, Any],
    *,
    input_hashes: dict[str, Any],
    scoring_contract: dict[str, Any],
) -> dict[str, Any]:
    from stella.benchmark.hvs_contribution_scorecard import (
        HvsContributionScoringDetailsV3,
    )
    from stella.schema_registry import schema_ref

    version = _score_output_version(suite_result, scoring_contract)
    details_model = HvsContributionScoringDetailsV3
    if version == 4:
        from stella.benchmark.hvs_contribution_scorecard import HvsContributionScoringDetailsV4

        details_model = HvsContributionScoringDetailsV4
    details = {
        "schema": schema_ref("benchmark.hvs_contribution_scoring_details", version),
        "input_hashes": input_hashes,
        "scoring_contract": scoring_contract,
        "papers": suite_result["papers"],
    }
    return details_model.model_validate(details).model_dump(
        mode="json", by_alias=True
    )


def leak_guard(payload: dict[str, Any], forbidden_strings: set[str]) -> list[str]:
    """Return the JSON paths where any forbidden private string appears."""

    hits: list[str] = []

    def walk(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")
        elif isinstance(value, str) and value in forbidden_strings:
            hits.append(path)

    walk(payload, "$")
    return hits
