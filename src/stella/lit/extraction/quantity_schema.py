"""Strict grouped-quantity submission schema.

One forced function and one strict schema are the sole output contract. The
contract is a quantity-grouped multiset: each entry names one structured
quantity and has a non-empty values list. There is no value ID, sequence number,
scenarios array, and no scenario reference anywhere in this contract.
"""

from __future__ import annotations

from stella.lit.hvs_contribution_models import PLAIN_NUMBER_JSON_PATTERN
from stella.lit.schema_specs import HVS_CONTRIBUTION_QUANTITIES

SUBMIT_OBJECT_QUANTITIES = "submit_object_quantities"

QUANTITY_PARTS = (
    "value",
    "error",
    "lower_error",
    "upper_error",
    "range_lower",
    "range_upper",
)
COORDINATE_FORMATS = (
    "decimal_degrees",
    "sexagesimal_hms",
    "sexagesimal_dms",
    "sexagesimal_colon",
)
COORDINATE_QUANTITY_PATHS = ("observed_phase_space.ra", "observed_phase_space.dec")
SOURCE_KINDS = ("this_paper", "prior_work", "unclear")


def _string_or_null(*, pattern: str | None = None) -> dict:
    string_branch = {"type": "string"}
    if pattern is not None:
        string_branch["pattern"] = pattern
    return {"oneOf": [string_branch, {"type": "null"}]}


def _plain_number_or_null() -> dict:
    return _string_or_null(pattern=PLAIN_NUMBER_JSON_PATTERN)


def _text_locator_schema(tex_paths: list[str], *, with_raw_value: bool) -> dict:
    required = ["kind", "path", "start_line", "end_line"]
    properties: dict = {
        "kind": {"const": "text"},
        "path": {
            "type": "string",
            "enum": list(tex_paths),
            "description": "One TeX file block name visible in this request.",
        },
        "start_line": {"type": "integer", "minimum": 1},
        "end_line": {"type": "integer", "minimum": 1},
    }
    if with_raw_value:
        required.append("raw_value")
        properties["raw_value"] = {
            "type": "string",
            "minLength": 1,
            "description": (
                "The smallest exact source substring preserving the printed "
                "representation of the numeric component."
            ),
        }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": properties,
    }


def _ecsv_cell_schema(ecsv_paths: list[str]) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["kind", "path", "line", "column", "component_raw_value"],
        "properties": {
            "kind": {"const": "ecsv_cell"},
            "path": {
                "type": "string",
                "enum": list(ecsv_paths),
                "description": "One ECSV file block name visible in this request.",
            },
            "line": {
                "type": "integer",
                "minimum": 1,
                "description": "One-based physical ECSV data-row line.",
            },
            "column": {
                "type": "string",
                "minLength": 1,
                "description": "Exact machine column name.",
            },
            "component_raw_value": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "The smallest exact substring of the addressed cell "
                    "preserving the printed representation of this numeric "
                    "component; for a simple cell it is the entire cell content."
                ),
            },
        },
    }


def _direct_evidence_schema(
    tex_paths: list[str], ecsv_paths: list[str], *,
    parts: tuple[str, ...] = QUANTITY_PARTS,
    min_items: int = 0, max_items: int | None = None,
) -> dict:
    branches = [_text_locator_schema(tex_paths, with_raw_value=True)]
    if ecsv_paths:
        branches.append(_ecsv_cell_schema(ecsv_paths))
    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["part", "source"],
            "properties": {
                "part": {"enum": list(parts)},
                "source": {"oneOf": branches},
            },
        },
    }
    if min_items:
        schema["minItems"] = min_items
    if max_items is not None:
        schema["maxItems"] = max_items
    return schema


def _interval_probability_schema(tex_paths: list[str], ecsv_paths: list[str]) -> dict:
    return {
        "oneOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "required": ["value", "unit", "direct_evidence"],
                "properties": {
                    "value": {"type": "string", "pattern": PLAIN_NUMBER_JSON_PATTERN},
                    "unit": {"enum": ["fraction", "%"]},
                    "direct_evidence": _direct_evidence_schema(
                        tex_paths, ecsv_paths, parts=("value",), min_items=1, max_items=1,
                    ),
                },
            },
            {"type": "null"},
        ],
        "description": "Only if explicitly printed; never derive this number from endpoints or quantiles.",
    }


def _reported_value_schema(tex_paths: list[str], ecsv_paths: list[str]) -> dict:
    required = [
        "value",
        "error",
        "lower_error",
        "upper_error",
        "unit",
        "limit_kind",
        "range_lower",
        "range_upper",
        "condition",
        "source",
        "direct_evidence",
        "context_evidence",
    ]
    properties: dict = {
        "value": _string_or_null(),
        "error": _plain_number_or_null(),
        "lower_error": _plain_number_or_null(),
        "upper_error": _plain_number_or_null(),
        "unit": {
            **_string_or_null(),
            "description": (
                "Reported unit. Bound/unbound probabilities accept either an "
                "empty unit with a 0--1 fraction or '%' with a 0--100 value."
            ),
        },
        "limit_kind": {"enum": ["none", "lower_limit", "upper_limit", "range"]},
        "range_lower": _plain_number_or_null(),
        "range_upper": _plain_number_or_null(),
        "interval_kind": {
            "enum": ["ordinary_range", "prior_support", "confidence", "credible", "statistical_interval", None],
            "description": (
                "Required for range endpoints; preserve their stated meaning. "
                "statistical_interval means an explicitly reported statistical or "
                "quantile interval with unspecified confidence/credible semantics; "
                "do not infer a statistical method or coverage."
            ),
        },
        "representation": {
            "enum": ["linear", "log10", "distance_modulus", None],
            "description": "Printed representation; distance_modulus applies only to distance.",
        },
        **{
            key: _interval_probability_schema(tex_paths, ecsv_paths)
            for key in ("coverage", "lower_quantile", "upper_quantile")
        },
        "error_components": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "direct_evidence"],
                "properties": {
                    "name": {"type": "string", "minLength": 1, "pattern": r"\S"},
                    "error": _plain_number_or_null(),
                    "lower_error": _plain_number_or_null(),
                    "upper_error": _plain_number_or_null(),
                    "direct_evidence": _direct_evidence_schema(
                        tex_paths, ecsv_paths,
                        parts=("error", "lower_error", "upper_error"), min_items=1, max_items=2,
                    ),
                },
            },
            "description": "Separately named author-reported errors; mutually exclusive with simple errors. Do not combine components.",
        },
        "coordinate_format": {
            "enum": [*COORDINATE_FORMATS, None],
            "_applies_to": list(COORDINATE_QUANTITY_PATHS),
            "description": (
                "Required only for ra and dec values; deterministic validation "
                "rejects a coordinate value without its format. Omit or use null for other quantities."
            ),
        },
        "condition": {
            "type": "string",
            "description": (
                "The potential, prior, method, epoch, data release, frame, "
                "convention, or other condition this value belongs to; empty only "
                "when the paper states no condition or distinction."
            ),
        },
        "source": {
            "enum": list(SOURCE_KINDS),
            "description": (
                "Provenance of the value: this paper's new result, an unchanged "
                "prior-work value, or unclear. Adoption does not change origin."
            ),
        },
        "direct_evidence": _direct_evidence_schema(tex_paths, ecsv_paths),
        "context_evidence": {
            "type": "array",
            "items": _text_locator_schema(tex_paths, with_raw_value=False),
        },
        "source_note": {
            "type": "string",
            "description": (
                "Optional paper-visible source or citation detail that refines the "
                "three-way source category; use an empty string when none is needed."
            ),
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": properties,
    }


def build_quantity_submission_schema(
    tex_paths: list[str], ecsv_paths: list[str]
) -> dict:
    """Compile the submit_object_quantities parameter schema."""

    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["quantities"],
        "properties": {
            "quantity_conflicts": {
                "type": "array",
                "description": "Unresolved conflicting printings of the same result. Omit those results from quantities; preserve other supported results.",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["quantity", "reason", "evidence"],
                    "properties": {
                        "quantity": {"enum": list(HVS_CONTRIBUTION_QUANTITIES)},
                        "reason": {"type": "string", "minLength": 1},
                        "evidence": {
                            "type": "array", "minItems": 2,
                            "items": _text_locator_schema(tex_paths, with_raw_value=True),
                        },
                    },
                },
            },
            "quantities": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["quantity", "values"],
                    "properties": {
                        "quantity": {
                            "enum": list(HVS_CONTRIBUTION_QUANTITIES),
                            "description": (
                                "One of the structured quantities; each quantity "
                                "occurs at most once per object."
                            ),
                        },
                        "values": {
                            "type": "array",
                            "minItems": 1,
                            "items": _reported_value_schema(tex_paths, ecsv_paths),
                            "description": (
                                "Every explicitly object-attributed value of this "
                                "quantity as an unordered multiset; array order is never "
                                "scored."
                            ),
                        },
                    },
                },
                "description": (
                    "All structured quantities reported or adopted by the current paper "
                    "for the assigned contribution."
                ),
            }
        },
    }
