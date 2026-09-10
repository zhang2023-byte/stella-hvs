"""Deterministic grouped-quantity validation and hydration.

Reuses the neutral V6 quantity, coordinate, locator, and hydration
primitives without modification: their semantics are identical per value.
New checks cover the grouped-multiset contract (vocabulary, one group per
quantity, non-empty values, exact-duplicate rejection) and per-value
condition/preference/provenance presence. Code never guesses or corrects a
source attribution; the submitted source value remains unchanged.
"""

from __future__ import annotations

import copy
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from stella.lit.coordinates import (
    UNICODE_SIGN_TRANSLATION,
    _coordinate_value_degrees,
)
from stella.lit.extraction.ecsv_cells import EcsvRowParseError, parse_ecsv_row
from stella.lit.extraction.field_validate import (
    COORDINATE_FORMAT_INCONSISTENT,
    DEGREE_UNITS,
    DIRECT_EVIDENCE_MISSING,
    FieldIssue,
    FieldValidationContext,
    HOUR_UNITS,
    _SEXAGESIMAL_COLON_RE,
    _hydrate_source,
    _hydrate_text,
    _issues_for_coordinate,
    _issues_for_quantity,
    _validate_ecsv_locator,
    _validate_text_locator,
)

__all__ = [
    "DIRECT_EVIDENCE_MISSING",
    "DIRECT_EVIDENCE_COMPONENT_MISMATCH",
    "DIRECT_EVIDENCE_WRONG_OBJECT",
    "DIRECT_EVIDENCE_OBJECT_UNBOUND",
    "QUANTITY_NOT_IN_VOCABULARY",
    "QUANTITY_DUPLICATE_GROUP",
    "VALUES_EMPTY",
    "VALUE_DUPLICATE",
    "CONDITION_REQUIRED",
    "SOURCE_REQUIRED",
    "SOURCE_KIND_INVALID",
    "COORDINATE_FORMAT_REQUIRED",
    "COORDINATE_FORMAT_FORBIDDEN",
    "PROBABILITY_REPRESENTATION_INVALID",
    "QUANTITY_UNIT_INCOMPATIBLE",
    "REPORTED_VALUE_INVALID",
    "normalize_quantity_submission",
    "validate_quantity_submission",
    "hydrate_quantity_submission",
    "quantity_allowed_roots",
]
from stella.lit.extraction.quantity_schema import (
    COORDINATE_QUANTITY_PATHS,
    SOURCE_KINDS,
)
from stella.lit.schema_specs import HVS_CONTRIBUTION_QUANTITIES
from stella.lit.hvs_contribution_models import (
    ReportedValueV4,
    QuantityConflict,
    validate_contribution_probability_representation,
)

# Grouped-multiset invariant codes.
QUANTITY_NOT_IN_VOCABULARY = "quantity_not_in_vocabulary"
QUANTITY_DUPLICATE_GROUP = "quantity_duplicate_group"
VALUES_EMPTY = "values_empty"
VALUE_DUPLICATE = "value_duplicate"
CONDITION_REQUIRED = "condition_required"
SOURCE_REQUIRED = "source_required"
SOURCE_KIND_INVALID = "source_kind_invalid"
COORDINATE_FORMAT_REQUIRED = "coordinate_format_required"
COORDINATE_FORMAT_FORBIDDEN = "coordinate_format_forbidden"
PROBABILITY_REPRESENTATION_INVALID = "probability_representation_invalid"
QUANTITY_UNIT_INCOMPATIBLE = "quantity_unit_incompatible"
REPORTED_VALUE_INVALID = "reported_value_invalid"
DIRECT_EVIDENCE_COMPONENT_MISMATCH = "direct_evidence_component_mismatch"
DIRECT_EVIDENCE_WRONG_OBJECT = "direct_evidence_wrong_object"
DIRECT_EVIDENCE_OBJECT_UNBOUND = "direct_evidence_object_unbound"

_LENGTH_QUANTITIES = {
    "observed_phase_space.distance",
    "derived_kinematics.galactocentric_x",
    "derived_kinematics.galactocentric_y",
    "derived_kinematics.galactocentric_z",
    "derived_kinematics.galactocentric_radius",
}
_VELOCITY_QUANTITIES = {
    "observed_phase_space.radial_velocity",
    "derived_kinematics.galactocentric_vx",
    "derived_kinematics.galactocentric_vy",
    "derived_kinematics.galactocentric_vz",
    "derived_kinematics.tangential_velocity",
    "derived_kinematics.galactic_rest_frame_velocity",
}
_ANGULAR_RATE_QUANTITIES = {
    "observed_phase_space.proper_motion_ra",
    "observed_phase_space.proper_motion_dec",
}


def _recognized_unit_family(unit: Any) -> str:
    """Classify only obvious physical dimensions; leave unfamiliar units open."""

    text = str(unit or "").casefold()
    text = text.translate(str.maketrans({"−": "-", "–": "-", "—": "-"}))
    compact = re.sub(r"[\s{}\\_()]+", "", text)
    if not compact:
        return "dimensionless"
    if compact == "%":
        return "percent"
    angular = any(token in compact for token in ("mas", "uas", "μas", "arcsec", "deg", "rad"))
    per_time = any(token in compact for token in ("/yr", "yr-1", "yr^-1", "/year", "year-1", "a-1"))
    if angular and per_time:
        return "angular_rate"
    if any(token in compact for token in ("kpc", "mpc", "pc")):
        return "length"
    if angular:
        return "angle"
    if re.search(r"(?:km|m)(?:/s|s-1|s\^-1)", compact):
        return "velocity"
    return "unknown"


def _expected_unit_family(quantity: str) -> str | None:
    if quantity in _LENGTH_QUANTITIES:
        return "length"
    if quantity in _VELOCITY_QUANTITIES:
        return "velocity"
    if quantity == "observed_phase_space.parallax":
        return "angle"
    if quantity in _ANGULAR_RATE_QUANTITIES:
        return "angular_rate"
    return None


def _unit_family_is_compatible(
    quantity: str, value: dict[str, Any], expected: str, actual: str
) -> bool:
    if value.get("representation") in ("log10", "distance_modulus"):
        if value["representation"] != "distance_modulus" or quantity == "observed_phase_space.distance":
            return actual in {expected, "dimensionless", "unknown"}
    if actual == expected or actual == "unknown":
        return True
    if (
        quantity == "observed_phase_space.distance"
        and actual == "dimensionless"
    ):
        description = " ".join(
            str(value.get(key) or "") for key in ("condition", "source_note")
        )
        if re.search(r"\b(?:log|log10|logarithm|distance\s+modulus)\b", description, re.I):
            return True
    return False


def _normalized_identifier(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", value.casefold())


def _identifier_occurs(value: str, source_text: str) -> bool:
    token = _normalized_identifier(value)
    if len(token) < 4:
        return False
    parts = re.findall(r"[0-9]+|[a-z]+", value.casefold())
    if not parts:
        return False
    pattern = r"(?<![0-9a-z])" + r"[^0-9a-z]*".join(
        re.escape(part) for part in parts
    ) + r"(?![0-9a-z])"
    return re.search(pattern, source_text.casefold()) is not None


def _locator_source_text(source: dict[str, Any], ctx: FieldValidationContext) -> str:
    path = str(source.get("path") or "")
    if source.get("kind") == "text" and path in ctx.tex_texts:
        lines = ctx.tex_lines(path)
        start = source.get("start_line")
        end = source.get("end_line")
        if (
            isinstance(start, int)
            and isinstance(end, int)
            and 1 <= start <= end <= len(lines)
        ):
            return "\n".join(lines[start - 1 : end])
    if source.get("kind") == "ecsv_cell" and path in ctx.ecsv_texts:
        lines = ctx.ecsv_lines(path)
        line = source.get("line")
        if isinstance(line, int) and 1 <= line <= len(lines):
            return lines[line - 1]
    return ""


_IDENTITY_COLUMNS = {
    "id", "identifier", "name", "object", "objectid", "objectname",
    "star", "starid", "source", "sourceid", "designation", "gaiaid",
    "notation", "shortname", "no", "apogeeid", "2massid", "sdssid", "lamostid",
}


def _is_identity_column(column: str, headers: dict[str, str]) -> bool:
    """Use the original author header for neutral converter column names.

    Header labels, not cell contents, establish the column's role. An exact
    identifier appearing in a measurement or note never establishes identity.
    Pipe-separated labels represent stacked headers in converted tables.
    """
    header = headers.get(column, column)
    for label in header.split("|"):
        # Converter header text may retain a flattened TeX multirow wrapper.
        label = re.sub(r"\\multirow\s*\{?\d+\}?\s*\{?\*\}?\s*", "", label)
        normalized = _normalized_identifier(label)
        if normalized in _IDENTITY_COLUMNS or re.fullmatch(
            r"gaia(?:e?dr\d+)?(?:source)?id", normalized
        ):
            return True
    return False


def _identity_cell_text(value: str) -> str:
    """Remove a converter-preserved multirow wrapper, retaining the full ID.

    No substring matching, punctuation folding, numeric coercion, or carry
    from an adjacent row is allowed. Those transformations can merge objects.
    """
    return re.sub(
        r"^\\+multirow\s*(?:\{\d+\}|\d+)\s*(?:\{\*\}|\*)\s*",
        "", value.strip(),
    ).strip().casefold()


def _has_positive_ecsv_binding(
    source: dict[str, Any],
    context_refs: list[dict[str, Any]],
    ctx: FieldValidationContext,
    assigned: tuple[str, ...],
) -> bool:
    """Bind a row by an exact identity cell or a cited, explicit alias mapping.

    This deliberately does not impose a natural-language ownership rule on
    text evidence: paper-defined object/group scopes need a separate design.
    """
    structure = ctx.ecsv_structures.get(source.get("path"))
    if structure is None or source.get("line") not in structure.data_row_lines:
        return False
    try:
        cells = parse_ecsv_row(_locator_source_text(source, ctx))
    except EcsvRowParseError:
        return False
    if len(cells) != len(structure.columns):
        return False
    identities = [
        cell for column, cell in zip(structure.columns, cells)
        if _is_identity_column(column, structure.column_headers) and cell.strip()
    ]
    if any(
        _identity_cell_text(cell) == _identity_cell_text(name)
        for cell in identities for name in assigned
    ):
        return True
    # Identity grammar is required. Bare "is 42" or "corresponds to 42"
    # may describe a measurement and cannot establish an alias.
    relation = (
        r"\s+(?:"
        r"(?:is\s+)?(?:identified as|also (?:named|known as))\s+(?:(?:source|object|star|id)\s+)?"
        r"|(?:corresponds to|is)\s+(?:source|object|star|id)\s+"
        r"|has\s+(?:(?:source|object|star)\s+)?(?:id|identifier)\s+"
        r")"
    )
    for ref in context_refs:
        if _validate_text_locator("$", ref, ctx, require_raw_value=False):
            continue
        scope = _locator_source_text({**ref, "kind": "text"}, ctx)
        for sentence in re.split(r"[.;\n]", scope):
            for name in assigned:
                for cell in identities:
                    pattern = (
                        r"(?<![\w])" + re.escape(name) + relation
                        + re.escape(cell.strip()) + r"(?![\w])"
                    )
                    if re.search(pattern, sentence, re.I):
                        return True
    return False


def _decimal_component(value: Any) -> Decimal | None:
    text = str(value or "").translate(UNICODE_SIGN_TRANSLATION).strip()
    text = text.replace("\\(", "").replace("\\)", "").replace("$", "")
    text = text.replace("\\pm", "").replace("±", "")
    text = re.sub(r"^(?:[~≈∼<>≤≥]|\\lesssim|\\gtrsim)+", "", text).strip()
    text = text.rstrip("%").replace(",", "").strip()
    text = text.replace("{", "").replace("}", "")
    text = re.sub(
        r"(?:\\times|×)\s*10\s*\^\s*([+-]?\d+)$",
        r"e\1",
        text,
    )
    text = re.sub(r"(?<=\d)[dD](?=[+-]?\d+$)", "e", text)
    text = re.sub(r"\s+", "", text)
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


_NUMBER_TOKEN_RE = re.compile(
    r"[+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eEdD][+-]?\d+)?"
)
_SCIENTIFIC_TOKEN_RE = re.compile(
    r"([+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+)))\s*"
    r"(?:\\times|×)\s*10\s*\^\s*\{?([+-]?\d+)\}?"
)


def _numeric_tokens(value: Any) -> list[Decimal]:
    text = str(value or "").translate(UNICODE_SIGN_TRANSLATION)
    text = text.replace("$", "").replace("{", "").replace("}", "")
    text = re.sub(r"([+-])\s+(?=\d|\.)", r"\1", text)
    tokens: list[Decimal] = []

    def replace_scientific(match: re.Match[str]) -> str:
        coefficient, exponent = match.groups()
        try:
            tokens.append(Decimal(coefficient) * (Decimal(10) ** int(exponent)))
        except (InvalidOperation, ValueError):
            pass
        return " "

    text = _SCIENTIFIC_TOKEN_RE.sub(replace_scientific, text)
    for match in _NUMBER_TOKEN_RE.finditer(text):
        try:
            tokens.append(
                Decimal(match.group(0).replace("D", "e").replace("d", "e"))
            )
        except InvalidOperation:
            pass
    return tokens


def _component_matches_raw(
    quantity: str,
    value: dict[str, Any],
    part: str,
    raw: Any,
) -> bool:
    submitted = value.get(part)
    if submitted is None:
        return False
    submitted_text = str(submitted).translate(UNICODE_SIGN_TRANSLATION).strip()
    raw_text = str(raw or "").translate(UNICODE_SIGN_TRANSLATION).strip()
    if submitted_text == raw_text:
        return True

    submitted_number = _decimal_component(submitted_text)
    raw_numbers = _numeric_tokens(raw_text)
    if submitted_number is not None and raw_numbers:
        if part in {"error", "lower_error", "upper_error"}:
            return any(abs(submitted_number) == abs(item) for item in raw_numbers)
        return any(submitted_number == item for item in raw_numbers)

    if part == "value" and quantity in COORDINATE_QUANTITY_PATHS:
        coordinate_format = str(value.get("coordinate_format") or "")
        if coordinate_format == "decimal_degrees":
            hint = "deg"
        elif coordinate_format == "sexagesimal_hms":
            hint = "hms"
        elif coordinate_format == "sexagesimal_dms":
            hint = "dms"
        else:
            hint = str(value.get("unit") or "")
        submitted_degrees = _coordinate_value_degrees(
            quantity, submitted_text, hint
        )
        raw_coordinate = (
            raw_text.replace("$", "").replace("{", "").replace("}", "")
        )
        raw_coordinate = re.sub(r"([+-])\s+(?=\d|\.)", r"\1", raw_coordinate)
        raw_degrees = _coordinate_value_degrees(quantity, raw_coordinate, hint)
        return (
            submitted_degrees is not None
            and raw_degrees is not None
            and abs(submitted_degrees - raw_degrees) <= 1e-12
        )

    submitted_compact = re.sub(r"[\s${}]+", "", submitted_text.casefold())
    raw_compact = re.sub(r"[\s${}]+", "", raw_text.casefold())
    return bool(submitted_compact) and submitted_compact in raw_compact


def _value_key(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _scientific_value_key(value: dict[str, Any]) -> str:
    """Fingerprint scientific content while ignoring duplicate locators.

    TeX prose and a converted ECSV cell can legitimately cite the same printed
    value through different evidence records. Those are not two measurements.
    All representation and provenance fields remain in the key, so different
    values, uncertainty, conditions, preferences, sources, or source notes are
    never collapsed deterministically.
    """

    scientific = {
        key: item
        for key, item in value.items()
        if key not in {"direct_evidence", "context_evidence"}
    }
    for key in ("condition", "source_note"):
        if key in scientific and isinstance(scientific[key], str):
            scientific[key] = " ".join(scientific[key].split())
    return json.dumps(scientific, ensure_ascii=False, sort_keys=True)


def normalize_quantity_submission(
    payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Normalize syntax metadata, groups, and exact duplicates without guessing.

    Group order and first-seen value order are retained. Only byte-equivalent
    scientific records are deduplicated after ignoring their evidence locators;
    scientifically distinct alternatives remain separate multiset members.
    Colon-form coordinates retain their printed value and evidence while their
    representation metadata is made consistent with that unambiguous syntax.
    """

    normalized = copy.deepcopy(payload)
    groups: list[dict[str, Any]] = []
    group_by_quantity: dict[Any, dict[str, Any]] = {}
    seen_value_keys: dict[Any, set[str]] = {}
    merged_duplicate_groups = 0
    deduplicated_values = 0
    normalized_coordinate_values = 0

    for source_group in normalized.get("quantities") or []:
        quantity = source_group.get("quantity")
        if quantity in group_by_quantity:
            target = group_by_quantity[quantity]
            merged_duplicate_groups += 1
        else:
            target = {**source_group, "values": []}
            groups.append(target)
            group_by_quantity[quantity] = target
            seen_value_keys[quantity] = set()

        for value in source_group.get("values") or []:
            raw_value = value.get("value")
            if (
                quantity in COORDINATE_QUANTITY_PATHS
                and isinstance(raw_value, str)
                and _SEXAGESIMAL_COLON_RE.fullmatch(raw_value.strip())
            ):
                changed = value.get("coordinate_format") != "sexagesimal_colon"
                value["coordinate_format"] = "sexagesimal_colon"
                field = str(quantity).rsplit(".", 1)[-1]
                unit = str(value.get("unit") or "").strip().lower()
                allowed_units = HOUR_UNITS if field == "ra" else DEGREE_UNITS
                if unit not in allowed_units:
                    value["unit"] = "hourangle" if field == "ra" else "deg"
                    changed = True
                if changed:
                    normalized_coordinate_values += 1
            key = _scientific_value_key(value)
            if key in seen_value_keys[quantity]:
                deduplicated_values += 1
                continue
            seen_value_keys[quantity].add(key)
            target["values"].append(value)

    normalized["quantities"] = groups
    return normalized, {
        "merged_duplicate_groups": merged_duplicate_groups,
        "deduplicated_values": deduplicated_values,
        "normalized_coordinate_values": normalized_coordinate_values,
    }


def _numeric_records(path: str, value: dict, quantity: str):
    """Visit all independently evidenced numbers, retaining parent object context."""
    yield path, value, quantity
    for key in ("coverage", "lower_quantile", "upper_quantile"):
        item = value.get(key)
        if isinstance(item, dict):
            yield f"{path}.{key}", {
                **item, "context_evidence": value.get("context_evidence") or []
            }, "statistical_level"
    for index, item in enumerate(value.get("error_components") or []):
        if isinstance(item, dict):
            yield f"{path}.error_components[{index}]", {
                **item, "unit": value.get("unit"),
                "context_evidence": value.get("context_evidence") or []
            }, quantity


def validate_quantity_submission(
    payload: dict[str, Any],
    ctx: FieldValidationContext,
    *,
    assigned_identifiers: tuple[str, ...] = (),
    other_identifiers: tuple[str, ...] = (),
) -> list[FieldIssue]:
    """Run every deterministic structural, locator, and multiset check."""

    issues: list[FieldIssue] = []
    for ci, conflict in enumerate(payload.get("quantity_conflicts") or []):
        path = f"$.quantity_conflicts[{ci}]"
        try:
            QuantityConflict.model_validate(conflict)
        except ValidationError as exc:
            issues.append(FieldIssue(path, "quantity_conflict_invalid", str(exc)))
            continue
        refs = conflict["evidence"]
        if len({json.dumps(ref, sort_keys=True) for ref in refs}) < 2:
            issues.append(FieldIssue(path, "quantity_conflict_invalid", "cite at least two distinct conflicting print locations"))
        for ri, ref in enumerate(refs):
            issues.extend(_validate_text_locator(
                f"{path}.evidence[{ri}]", ref, ctx, require_raw_value=True,
            ))
        for group in payload.get("quantities") or []:
            if group.get("quantity") != conflict["quantity"]:
                continue
            if any(
                item.get("source") in refs
                for value in group.get("values") or []
                for _numeric_path, numeric_value, _quantity in _numeric_records(
                    path, value, str(group.get("quantity") or "")
                )
                for item in numeric_value.get("direct_evidence") or []
            ):
                issues.append(FieldIssue(path, "quantity_conflict_value_included", "a deferred conflict printing is also submitted as a numerical result"))
    seen_quantities: dict[str, int] = {}
    for gi, group in enumerate(payload.get("quantities") or []):
        base = f"$.quantities[{gi}]"
        quantity = group.get("quantity")
        if quantity not in HVS_CONTRIBUTION_QUANTITIES:
            issues.append(
                FieldIssue(
                    f"{base}.quantity",
                    QUANTITY_NOT_IN_VOCABULARY,
                    f"quantity {quantity!r} is not in the structured quantity vocabulary",
                )
            )
        elif quantity in seen_quantities:
            issues.append(
                FieldIssue(
                    f"{base}.quantity",
                    QUANTITY_DUPLICATE_GROUP,
                    f"quantity {quantity!r} already has a group at index {seen_quantities[quantity]}",
                )
            )
        else:
            seen_quantities[quantity] = gi

        values = group.get("values") or []
        if not values:
            issues.append(
                FieldIssue(f"{base}.values", VALUES_EMPTY, "each quantity group needs at least one value")
            )
        seen_value_keys: set[str] = set()
        expected_unit_family = _expected_unit_family(str(quantity or ""))
        for vi, value in enumerate(values):
            value_path = f"{base}.values[{vi}]"
            key = _value_key(value)
            if key in seen_value_keys:
                issues.append(
                    FieldIssue(
                        value_path,
                        VALUE_DUPLICATE,
                        "an exactly identical value record was already submitted in this quantity group",
                    )
                )
            seen_value_keys.add(key)

            unit_family = _recognized_unit_family(value.get("unit"))
            if expected_unit_family is not None and not _unit_family_is_compatible(
                str(quantity or ""), value, expected_unit_family, unit_family
            ):
                issues.append(
                    FieldIssue(
                        f"{base}.quantity",
                        QUANTITY_UNIT_INCOMPATIBLE,
                        f"value index {vi} has unit {value.get('unit')!r} "
                        f"({unit_family}), incompatible with quantity {quantity!r} "
                        f"({expected_unit_family}); move or remove the value rather "
                        "than relabeling its printed unit",
                    )
                )

            try:
                ReportedValueV4.model_validate(value)
            except ValidationError as exc:
                details = "; ".join(
                    str(error.get("msg") or "invalid reported value")
                    for error in exc.errors(include_url=False)
                )
                issues.append(
                    FieldIssue(
                        value_path,
                        REPORTED_VALUE_INVALID,
                        details,
                    )
                )

            if "condition" not in value:
                issues.append(
                    FieldIssue(f"{value_path}.condition", CONDITION_REQUIRED, "condition is required on every value")
                )
            source = value.get("source")
            if source is None:
                issues.append(
                    FieldIssue(f"{value_path}.source", SOURCE_REQUIRED, "source is required on every value")
                )
            elif not isinstance(source, str) or source not in SOURCE_KINDS:
                issues.append(
                    FieldIssue(
                        f"{value_path}.source",
                        SOURCE_KIND_INVALID,
                        f"source must be one of {SOURCE_KINDS}",
                    )
                )

            if value.get("representation") == "distance_modulus" and quantity != "observed_phase_space.distance":
                issues.append(FieldIssue(value_path, REPORTED_VALUE_INVALID, "distance_modulus applies only to distance"))
            issues.extend(_issues_for_quantity(value_path, value))
            try:
                validate_contribution_probability_representation(
                    str(quantity or ""),
                    unit=value.get("unit"),
                    value=value.get("value"),
                    range_lower=value.get("range_lower"),
                    range_upper=value.get("range_upper"),
                )
            except ValueError as exc:
                issues.append(
                    FieldIssue(
                        value_path,
                        PROBABILITY_REPRESENTATION_INVALID,
                        str(exc),
                    )
                )
            if quantity in COORDINATE_QUANTITY_PATHS:
                coordinate_name = quantity.rsplit(".", 1)[1]
                if value.get("coordinate_format") is None:
                    issues.append(
                        FieldIssue(
                            f"{value_path}.coordinate_format",
                            COORDINATE_FORMAT_REQUIRED,
                            "coordinate values require coordinate_format",
                        )
                    )
                else:
                    issues.extend(_issues_for_coordinate(value_path, coordinate_name, value))
            elif value.get("coordinate_format") is not None:
                issues.append(
                    FieldIssue(
                        f"{value_path}.coordinate_format",
                        COORDINATE_FORMAT_FORBIDDEN,
                        "coordinate_format is only valid for RA and Dec",
                    )
                )

            for numeric_path, numeric_value, numeric_quantity in _numeric_records(
                value_path, value, str(quantity or "")
            ):
                for di, item in enumerate(numeric_value.get("direct_evidence") or []):
                    source_ref = item.get("source") or {}
                    source_path = f"{numeric_path}.direct_evidence[{di}].source"
                    part = str(item.get("part") or "")
                    raw_component = (
                        source_ref.get("raw_value")
                        if source_ref.get("kind") == "text"
                        else source_ref.get("component_raw_value")
                    )
                    if raw_component is not None and not _component_matches_raw(
                        numeric_quantity, numeric_value, part, raw_component
                    ):
                        issues.append(
                            FieldIssue(
                                source_path,
                                DIRECT_EVIDENCE_COMPONENT_MISMATCH,
                                "direct evidence raw component "
                                f"{raw_component!r} does not support submitted "
                                f"{part}={numeric_value.get(part)!r}",
                            )
                        )
                    source_text = _locator_source_text(source_ref, ctx)
                    assigned_present = any(
                        _identifier_occurs(identifier, source_text)
                        for identifier in assigned_identifiers
                    )
                    other_present = [
                        identifier
                        for identifier in other_identifiers
                        if _identifier_occurs(identifier, source_text)
                    ]
                    if other_present and not assigned_present:
                        issues.append(
                            FieldIssue(
                                source_path,
                                DIRECT_EVIDENCE_WRONG_OBJECT,
                                "direct evidence names a different roster object but not the assigned object",
                            )
                        )
                    if (
                        source_ref.get("kind") == "ecsv_cell"
                        and assigned_identifiers
                        and not _has_positive_ecsv_binding(
                            source_ref, numeric_value.get("context_evidence") or [], ctx, assigned_identifiers
                        )
                    ):
                        issues.append(
                            FieldIssue(
                                source_path,
                                DIRECT_EVIDENCE_OBJECT_UNBOUND,
                                "ECSV direct evidence lacks positive assigned-object identity: "
                                "cite an exact identity cell or an explicit manuscript alias mapping",
                            )
                        )
                    if source_ref.get("kind") == "text":
                        issues.extend(_validate_text_locator(source_path, source_ref, ctx, require_raw_value=True))
                    elif source_ref.get("kind") == "ecsv_cell":
                        issues.extend(
                            _validate_ecsv_locator(
                                source_path,
                                source_ref,
                                ctx,
                                allow_component=True,
                                require_component=True,
                            )
                        )
            for ci, ref in enumerate(value.get("context_evidence") or []):
                issues.extend(
                    _validate_text_locator(f"{value_path}.context_evidence[{ci}]", ref, ctx, require_raw_value=False)
                )
    return issues


def hydrate_quantity_submission(
    payload: dict[str, Any],
    ctx: FieldValidationContext,
    *,
    tex_sha256: dict[str, str],
) -> dict[str, Any]:
    """Hydrate source representations; model-submitted values stay untouched."""

    def hydrate_text(ref: dict[str, Any]) -> dict[str, Any]:
        return _hydrate_text(ref, ctx, tex_sha256)

    def hydrate_direct(item: dict[str, Any]) -> dict[str, Any]:
        source = item["source"]
        if source.get("kind") == "text":
            hydrated = hydrate_text(source)
            hydrated["quantity_raw_value"] = source["raw_value"]
            return {"part": item["part"], "source": hydrated}
        return {"part": item["part"], "source": _hydrate_source(source, ctx)}

    def hydrate_value(value: dict[str, Any]) -> dict[str, Any]:
        nested = {}
        for key in ("coverage", "lower_quantile", "upper_quantile"):
            item = value.get(key)
            if isinstance(item, dict):
                nested[key] = {**item, "direct_evidence": [
                    hydrate_direct(ref) for ref in item.get("direct_evidence") or []
                ]}
        if value.get("error_components"):
            nested["error_components"] = [
                {**item, "direct_evidence": [
                    hydrate_direct(ref) for ref in item.get("direct_evidence") or []
                ]}
                for item in value["error_components"]
            ]
        return {
            **value,
            **nested,
            "direct_evidence": [hydrate_direct(item) for item in value.get("direct_evidence") or []],
            "context_evidence": [hydrate_text(ref) for ref in value.get("context_evidence") or []],
        }

    return {
        "quantity_conflicts": [
            {**conflict, "evidence": [hydrate_text(ref) for ref in conflict["evidence"]]}
            for conflict in payload.get("quantity_conflicts") or []
        ],
        "quantities": [
            {
                "quantity": group["quantity"],
                "values": [hydrate_value(value) for value in group.get("values") or []],
            }
            for group in payload.get("quantities") or []
        ]
    }


def quantity_allowed_roots(issues: list[Any]) -> set[str]:
    """Smallest replaceable subtree per issue: one value, one group, or the list.

    Multiset semantics make the individual value the natural replacement
    unit; a whole quantity group may also be replaced when its identity itself
    is wrong.
    """

    roots: set[str] = set()
    for issue in issues:
        path = issue.path
        if path.startswith("$.quantity_conflicts["):
            roots.add(path.split("]", 1)[0] + "]")
        elif issue.code in {
            COORDINATE_FORMAT_REQUIRED,
            COORDINATE_FORMAT_FORBIDDEN,
            COORDINATE_FORMAT_INCONSISTENT,
        }:
            roots.add(path)
        elif path.startswith("$.quantities[") and ".values[" in path:
            head = path.split(".values[", 1)[0]
            value_index = path.split(".values[", 1)[1].split("]", 1)[0]
            roots.add(f"{head}.values[{value_index}]")
        elif path.startswith("$.quantities["):
            roots.add(path.split("].", 1)[0] + "]")
        else:
            roots.add(path)
    return roots
