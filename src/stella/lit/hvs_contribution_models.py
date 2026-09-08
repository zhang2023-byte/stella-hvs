"""Pydantic models for the contribution-first HVS literature artifact.

The canonical unit is one current-paper/object contribution record: what the
current paper actually did to each identifiable object with a paper-supported
Galactic-unbound anchor. This
artifact family is parallel to ``literature_hvs_candidates`` (V6) and does
not replace it; V6 readers and writers stay unchanged.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Union

from pydantic import Field, model_validator

from .schema_models import StrictModel
from .schema_specs import (
    HVS_CONTRIBUTION_TYPES,
    HVS_PAPER_BOUNDNESS_STATUSES,
    HVS_CONTRIBUTION_QUANTITIES,
    HVS_CONTRIBUTION_QUANTITIES_V1,
)
from stella.schema_registry import require_schema

_PLAIN_NUMBER_RE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")
# JSON Schema sees the raw model submission, whereas the canonical model below
# normalizes surrounding whitespace and the common Unicode signs first.
PLAIN_NUMBER_JSON_PATTERN = (
    r"^\s*[+\-−﹣－＋]?(?:\d+\.?\d*|\.\d+)"
    r"(?:[eE][+\-−﹣－＋]?\d+)?\s*$"
)
_UNICODE_SIGN_TRANSLATION = str.maketrans(
    {"−": "-", "﹣": "-", "－": "-", "＋": "+"}
)


def _normalize_number(text: str) -> str:
    return str(text).translate(_UNICODE_SIGN_TRANSLATION).strip()


def _valid_sexagesimal(text: str) -> bool:
    normalized = _normalize_number(text)
    if not normalized:
        return False
    if normalized[0] in "+-":
        normalized = normalized[1:]
    for marker in ("h", "H", "d", "D", "m", "M", "°", "'"):
        normalized = normalized.replace(marker, ":")
    normalized = normalized.replace('"', "").replace("s", "").replace("S", "")
    normalized = re.sub(r"\s+", ":", normalized)
    normalized = re.sub(r":+", ":", normalized).strip(":")
    parts = normalized.split(":")
    if len(parts) not in (2, 3):
        return False
    if not all(re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)", part) for part in parts):
        return False
    values = [float(part) for part in parts]
    return values[1] < 60 and (len(values) == 2 or values[2] < 60)

# Evidence locators point into the frozen current-paper source graph. The
# contribution contract owns its locator shapes (TeX line ranges and ECSV
# cells, with an optional raw-value fragment for direct numeric evidence);
# hydration detail such as resolved_text stays in the operational run
# artifacts, never in the canonical document.
class TextEvidence(StrictModel):
    kind: Literal["text"] = "text"
    path: str
    start_line: int
    end_line: int
    raw_value: str | None = None

    @model_validator(mode="after")
    def valid_locator(self) -> "TextEvidence":
        if not self.path.strip():
            raise ValueError("text evidence path is required")
        if self.start_line < 1 or self.end_line < self.start_line:
            raise ValueError("text evidence needs a positive inclusive line range")
        return self


class EcsvCellEvidence(StrictModel):
    kind: Literal["ecsv_cell"]
    path: str
    line: int
    column: str
    component_raw_value: str | None = None

    @model_validator(mode="after")
    def valid_locator(self) -> "EcsvCellEvidence":
        if not self.path.strip() or not self.column.strip() or self.line < 1:
            raise ValueError("ECSV evidence needs path, positive line, and column")
        return self


ContributionEvidenceRef = Union[TextEvidence, EcsvCellEvidence]

CoordinateFormat = Literal[
    "decimal_degrees",
    "sexagesimal_hms",
    "sexagesimal_dms",
    "sexagesimal_colon",
]


def validate_contribution_probability_representation(
    quantity: str,
    *,
    unit: str | None,
    value: str | None,
    range_lower: str | None,
    range_upper: str | None,
) -> None:
    """Accept contribution probabilities as fractions or explicit percents.

    Fractions use no unit and stay within 0--1. Percent values use the
    canonical ``%`` unit and stay within 0--100. Conversion, when needed by a
    consumer such as scoring, is program-owned rather than serialized back
    into the scientific record.
    """

    if quantity not in (
        "bound_assessment.bound_probability",
        "bound_assessment.unbound_probability",
    ):
        return
    normalized_unit = str(unit or "").strip()
    if normalized_unit not in ("", "%"):
        raise ValueError("probability unit must be empty for a fraction or '%' for a percent")
    upper = 100.0 if normalized_unit == "%" else 1.0
    for part, text in (
        ("value", value),
        ("range_lower", range_lower),
        ("range_upper", range_upper),
    ):
        if text is None or not str(text).strip():
            continue
        try:
            number = float(_normalize_number(str(text)))
        except ValueError:
            continue
        if not 0.0 <= number <= upper:
            scale = "0--100 percent" if normalized_unit == "%" else "0--1 fraction"
            raise ValueError(f"probability {part} must be a {scale}")


class HvsContributionsSchema(StrictModel):
    name: Literal["literature_hvs_contributions"]
    version: Literal[1]


class HvsContributionsSchemaV2(StrictModel):
    name: Literal["literature_hvs_contributions"]
    version: Literal[2]


class ContributionPaper(StrictModel):
    arxiv_id: str


class ContributionInputs(StrictModel):
    source_run_id: str
    paper_context_sha256: str


class ContributionProduction(StrictModel):
    producer: Literal["hvs_contribution_extraction"]
    method_fingerprint: str
    component_hashes: dict[str, dict[str, str]] = Field(default_factory=dict)


class ContributionExtraction(StrictModel):
    status: Literal["complete", "partial", "failed"]
    roster_status: Literal["contributions_found", "no_contributions"] | None = None


class ContributionIdentifierItem(StrictModel):
    value: str
    evidence: list[ContributionEvidenceRef] = Field(min_length=1)

    @model_validator(mode="after")
    def value_required(self) -> "ContributionIdentifierItem":
        if not self.value.strip():
            raise ValueError("identifier value is required")
        return self


def derived_identifier_display_name(
    identifiers: list[Any],
    *,
    fallback: str,
) -> str:
    """Choose an order-independent display label without scientific preference."""

    values: list[str] = []
    for item in identifiers:
        value = (
            getattr(item, "value", None)
            if not isinstance(item, dict)
            else item.get("value")
        )
        text = str(value or "").strip()
        if text:
            values.append(text)
    if not values:
        return fallback
    return min(values, key=lambda value: (len(value), value.casefold(), value))


class PaperBoundness(StrictModel):
    """The current paper's own object-level boundness summary.

    The status is never derived from a probability, threshold, or a model
    chosen by Stella. ``not_assessed`` describes the absence of a new
    boundness assessment and needs no dedicated positive quote.
    """

    status: Literal[HVS_PAPER_BOUNDNESS_STATUSES]
    evidence: list[ContributionEvidenceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def assessed_statuses_need_evidence(self) -> "PaperBoundness":
        if self.status != "not_assessed" and not self.evidence:
            raise ValueError(
                "paper_boundness evidence is required unless status is not_assessed"
            )
        return self


class QuantityDirectEvidence(StrictModel):
    """One part-labelled direct source for one numeric component."""

    part: Literal["value", "error", "lower_error", "upper_error", "range_lower", "range_upper"]
    source: ContributionEvidenceRef

    @model_validator(mode="after")
    def raw_numeric_fragment_required(self) -> "QuantityDirectEvidence":
        if isinstance(self.source, TextEvidence):
            if not str(self.source.raw_value or "").strip():
                raise ValueError("text direct evidence requires raw_value")
        elif not str(self.source.component_raw_value or "").strip():
            raise ValueError("ECSV direct evidence requires component_raw_value")
        return self


class ReportedValue(StrictModel):
    """One explicitly object-attributed value of one structured quantity.

    ``condition`` records the potential, prior, method, epoch, data release,
    frame, or convention the value belongs to. ``paper_preferred`` is the
    paper's explicit preference only; null means the paper states none.
    ``source`` is the provenance category and is orthogonal to preference.
    """

    value: str | None = None
    error: str | None = None
    lower_error: str | None = None
    upper_error: str | None = None
    unit: str | None = None
    limit_kind: Literal["none", "lower_limit", "upper_limit", "range"] = "none"
    range_lower: str | None = None
    range_upper: str | None = None
    coordinate_format: CoordinateFormat | None = None
    condition: str
    paper_preferred: bool | None = Field(strict=True)
    source: Literal["this_paper", "prior_work", "unclear"]
    direct_evidence: list[QuantityDirectEvidence] = Field(default_factory=list)
    context_evidence: list[TextEvidence] = Field(default_factory=list)
    source_note: str = ""

    @model_validator(mode="after")
    def value_and_limit_shape(self) -> "ReportedValue":
        if self.error is not None and self.error.strip() and (
            (self.lower_error is not None and self.lower_error.strip())
            or (self.upper_error is not None and self.upper_error.strip())
        ):
            raise ValueError("symmetric and asymmetric uncertainties cannot be mixed")
        has_lower = self.lower_error is not None and bool(self.lower_error.strip())
        has_upper = self.upper_error is not None and bool(self.upper_error.strip())
        if has_lower != has_upper:
            raise ValueError("asymmetric uncertainty requires both lower and upper errors")
        if self.limit_kind == "range":
            if self.value is not None and self.value.strip():
                raise ValueError("range values keep value empty")
            if (
                self.range_lower is None
                or not self.range_lower.strip()
                or self.range_upper is None
                or not self.range_upper.strip()
            ):
                raise ValueError("range values need both range bounds")
        else:
            if self.value is None or not self.value.strip():
                raise ValueError("non-range values need a value")
            if (self.range_lower is not None and self.range_lower.strip()) or (
                self.range_upper is not None and self.range_upper.strip()
            ):
                raise ValueError("range bounds require limit_kind 'range'")
        numeric_parts = (
            "value",
            "error",
            "lower_error",
            "upper_error",
            "range_lower",
            "range_upper",
        )
        for part in numeric_parts:
            text = getattr(self, part)
            if text is None or not text.strip():
                continue
            if part == "value" and self.coordinate_format not in (
                None,
                "decimal_degrees",
            ):
                if not _valid_sexagesimal(text):
                    raise ValueError(f"{part} is not valid sexagesimal numeric text")
            elif not _PLAIN_NUMBER_RE.fullmatch(_normalize_number(text)):
                raise ValueError(f"{part} must be a plain numeric string")

        populated = {
            part
            for part in numeric_parts
            if (getattr(self, part) is not None and getattr(self, part).strip())
        }
        evidence_parts = [item.part for item in self.direct_evidence]
        if len(evidence_parts) != len(set(evidence_parts)):
            raise ValueError("each numeric component has at most one direct evidence item")
        if set(evidence_parts) != populated:
            missing = sorted(populated - set(evidence_parts))
            unexpected = sorted(set(evidence_parts) - populated)
            raise ValueError(
                "direct evidence must cover exactly the populated numeric components; "
                f"missing={missing}, unexpected={unexpected}"
            )
        return self


class QuantityGroup(StrictModel):
    """All reported values of one structured quantity, as an unordered multiset.

    Array order and any display-only ordinal are not canonical and are never
    scored. Values are deduplicated only when the complete record (value,
    condition, provenance, and evidence) is identical.
    """

    quantity: Literal[HVS_CONTRIBUTION_QUANTITIES_V1]
    values: list[ReportedValue] = Field(min_length=1)

    @model_validator(mode="after")
    def reject_exact_duplicate_values(self) -> "QuantityGroup":
        seen: set[str] = set()
        for item in self.values:
            key = json.dumps(
                item.model_dump(mode="json"), sort_keys=True, ensure_ascii=False
            )
            if key in seen:
                raise ValueError(
                    f"duplicate reported value for quantity {self.quantity}"
                )
            seen.add(key)
        coordinate_quantity = self.quantity in (
            "observed_phase_space.ra",
            "observed_phase_space.dec",
        )
        for item in self.values:
            if coordinate_quantity and item.coordinate_format is None:
                raise ValueError("coordinate values require coordinate_format")
            if not coordinate_quantity and item.coordinate_format is not None:
                raise ValueError("coordinate_format is only valid for RA and Dec")
            if self.quantity.endswith(".ra") and item.coordinate_format == "sexagesimal_dms":
                raise ValueError("RA cannot use sexagesimal_dms")
            if self.quantity.endswith(".dec") and item.coordinate_format == "sexagesimal_hms":
                raise ValueError("Dec cannot use sexagesimal_hms")
            validate_contribution_probability_representation(
                self.quantity,
                unit=item.unit,
                value=item.value,
                range_lower=item.range_lower,
                range_upper=item.range_upper,
            )
        return self


class QuantityGroupV2(QuantityGroup):
    """Current structured quantity group with the eighteen-path vocabulary."""

    quantity: Literal[HVS_CONTRIBUTION_QUANTITIES]


class QuantityExtractionFailure(StrictModel):
    """Explicit delivery failure for the quantity stage of one object."""

    code: str
    detail: str = ""

    @model_validator(mode="after")
    def error_required(self) -> "QuantityExtractionFailure":
        if not self.code.strip():
            raise ValueError("failure code is required")
        return self


class ObjectContribution(StrictModel):
    """One current-paper/object contribution record.

    ``record_id`` is a program-generated document-local technical handle; it
    is never model-authored and never a scientific matching or scoring key. A
    roster-success/quantity-failure object survives with its contribution
    identity intact, empty quantities, and ``quantity_extraction_status=failed``.
    """

    record_id: str
    identifiers: list[ContributionIdentifierItem] = Field(min_length=1)
    contribution_type: Literal[HVS_CONTRIBUTION_TYPES]
    contribution_summary: str
    contribution_evidence: list[ContributionEvidenceRef] = Field(min_length=1)
    paper_boundness: PaperBoundness
    quantity_extraction_status: Literal["complete", "failed"]
    quantities: list[QuantityGroup] = Field(default_factory=list)
    failure: QuantityExtractionFailure | None = None

    @model_validator(mode="after")
    def check_contribution(self) -> "ObjectContribution":
        if not self.record_id.strip():
            raise ValueError("record_id is required")
        normalized_identifiers = [item.value.strip().casefold() for item in self.identifiers]
        if len(normalized_identifiers) != len(set(normalized_identifiers)):
            raise ValueError("identifiers must be unique within one contribution")
        if not self.contribution_summary.strip():
            raise ValueError("contribution_summary is required")
        if self.contribution_type == "candidates_found" and self.paper_boundness.status in (
            "bound",
            "not_assessed",
        ):
            raise ValueError(
                "candidates_found cannot use paper_boundness bound or not_assessed"
            )
        quantities = [group.quantity for group in self.quantities]
        if len(quantities) != len(set(quantities)):
            raise ValueError("each structured quantity occurs at most once")
        if self.quantity_extraction_status == "complete":
            if self.failure is not None:
                raise ValueError(
                    "failure is only allowed when quantity extraction failed"
                )
        else:
            if self.quantities:
                raise ValueError(
                    "failed quantity extraction emits no quantities"
                )
            if self.failure is None:
                raise ValueError(
                    "failed quantity extraction requires a failure object"
                )
        return self


class ObjectContributionV2(ObjectContribution):
    """Current contribution record using v2 quantity groups."""

    quantities: list[QuantityGroupV2] = Field(default_factory=list)


class ReviewedExclusion(StrictModel):
    """Paper-level exclusion preserved for scientific transparency."""

    reason: str
    evidence: list[ContributionEvidenceRef] = Field(min_length=1)

    @model_validator(mode="after")
    def reason_required(self) -> "ReviewedExclusion":
        if not self.reason.strip():
            raise ValueError("reviewed exclusion reason is required")
        return self


class LiteratureHvsContributionsRecord(StrictModel):
    """Canonical contribution-first literature artifact (v1)."""

    schema_: HvsContributionsSchema = Field(alias="schema")
    generated_at: str
    paper: ContributionPaper
    inputs: ContributionInputs
    production: ContributionProduction
    extraction: ContributionExtraction
    reviewed_exclusions: list[ReviewedExclusion] = Field(default_factory=list)
    object_contributions: list[ObjectContribution] = Field(default_factory=list)

    @model_validator(mode="after")
    def roster_status_matches_contributions(self) -> "LiteratureHvsContributionsRecord":
        roster_status = self.extraction.roster_status
        if self.extraction.status == "complete" and roster_status is None:
            raise ValueError("a complete extraction must state its roster_status")
        if roster_status == "contributions_found" and not self.object_contributions:
            raise ValueError(
                "roster_status contributions_found requires object contributions"
            )
        if roster_status == "no_contributions" and self.object_contributions:
            raise ValueError(
                "roster_status no_contributions forbids object contributions"
            )
        if roster_status is None and self.object_contributions:
            raise ValueError(
                "contributions require a successful roster_status"
            )
        record_ids = [item.record_id for item in self.object_contributions]
        if len(record_ids) != len(set(record_ids)):
            raise ValueError("record_id values must be unique within the paper")
        return self


class LiteratureHvsContributionsRecordV2(LiteratureHvsContributionsRecord):
    """Canonical contribution-first literature artifact (v2)."""

    schema_: HvsContributionsSchemaV2 = Field(alias="schema")
    object_contributions: list[ObjectContributionV2] = Field(default_factory=list)


class HvsContributionsSchemaV3(StrictModel):
    name: Literal["literature_hvs_contributions"]
    version: Literal[3]


class ReportedValueV3(StrictModel):
    """One attributed numeric result with condition, provenance and evidence."""

    value: str | None = None
    error: str | None = None
    lower_error: str | None = None
    upper_error: str | None = None
    unit: str | None = None
    limit_kind: Literal["none", "lower_limit", "upper_limit", "range"] = "none"
    range_lower: str | None = None
    range_upper: str | None = None
    coordinate_format: CoordinateFormat | None = None
    condition: str
    source: Literal["this_paper", "prior_work", "unclear"]
    direct_evidence: list[QuantityDirectEvidence] = Field(default_factory=list)
    context_evidence: list[TextEvidence] = Field(default_factory=list)
    source_note: str = ""

    @model_validator(mode="after")
    def value_and_limit_shape(self) -> "ReportedValueV3":
        if self.error is not None and self.error.strip() and (
            (self.lower_error is not None and self.lower_error.strip())
            or (self.upper_error is not None and self.upper_error.strip())
        ):
            raise ValueError("symmetric and asymmetric uncertainties cannot be mixed")
        has_lower = self.lower_error is not None and bool(self.lower_error.strip())
        has_upper = self.upper_error is not None and bool(self.upper_error.strip())
        if has_lower != has_upper:
            raise ValueError("asymmetric uncertainty requires both lower and upper errors")
        if self.limit_kind == "range":
            if self.value is not None and self.value.strip():
                raise ValueError("range values keep value empty")
            if (
                self.range_lower is None
                or not self.range_lower.strip()
                or self.range_upper is None
                or not self.range_upper.strip()
            ):
                raise ValueError("range values need both range bounds")
        else:
            if self.value is None or not self.value.strip():
                raise ValueError("non-range values need a value")
            if (self.range_lower is not None and self.range_lower.strip()) or (
                self.range_upper is not None and self.range_upper.strip()
            ):
                raise ValueError("range bounds require limit_kind 'range'")
        numeric_parts = (
            "value",
            "error",
            "lower_error",
            "upper_error",
            "range_lower",
            "range_upper",
        )
        for part in numeric_parts:
            text = getattr(self, part)
            if text is None or not text.strip():
                continue
            if part == "value" and self.coordinate_format not in (
                None,
                "decimal_degrees",
            ):
                if not _valid_sexagesimal(text):
                    raise ValueError(f"{part} is not valid sexagesimal numeric text")
            elif not _PLAIN_NUMBER_RE.fullmatch(_normalize_number(text)):
                raise ValueError(f"{part} must be a plain numeric string")

        populated = {
            part
            for part in numeric_parts
            if (getattr(self, part) is not None and getattr(self, part).strip())
        }
        evidence_parts = [item.part for item in self.direct_evidence]
        if len(evidence_parts) != len(set(evidence_parts)):
            raise ValueError("each numeric component has at most one direct evidence item")
        if set(evidence_parts) != populated:
            missing = sorted(populated - set(evidence_parts))
            unexpected = sorted(set(evidence_parts) - populated)
            raise ValueError(
                "direct evidence must cover exactly the populated numeric components; "
                f"missing={missing}, unexpected={unexpected}"
            )
        return self


class QuantityGroupV3(QuantityGroupV2):
    """Current quantity group without paper preference metadata."""

    values: list[ReportedValueV3] = Field(min_length=1)


class QuantityConflict(StrictModel):
    """Unresolved competing evidence for one result, deferred from quantities."""

    quantity: Literal[HVS_CONTRIBUTION_QUANTITIES]
    reason: str = Field(min_length=1)
    evidence: list[ContributionEvidenceRef] = Field(min_length=2)

    @model_validator(mode="after")
    def reason_required(self) -> "QuantityConflict":
        if not self.reason.strip():
            raise ValueError("quantity conflict reason is required")
        locators = {
            json.dumps(item.model_dump(mode="json"), sort_keys=True)
            for item in self.evidence
        }
        if len(locators) < 2:
            raise ValueError("quantity conflict requires two distinct evidence locators")
        return self


class ObjectContributionV3(ObjectContributionV2):
    quantities: list[QuantityGroupV3] = Field(default_factory=list)
    quantity_conflicts: list[QuantityConflict] = Field(default_factory=list)
    quantity_extraction_status: Literal["complete", "partial", "failed"]

    @model_validator(mode="after")
    def check_contribution(self) -> "ObjectContributionV3":
        # Reuse historical identity checks without changing historical semantics.
        status = self.quantity_extraction_status
        if status == "partial":
            self.quantity_extraction_status = "complete"
        try:
            super().check_contribution()
        finally:
            self.quantity_extraction_status = status
        if status == "partial":
            if not self.quantity_conflicts:
                raise ValueError("partial quantity extraction requires quantity_conflicts")
        elif self.quantity_conflicts:
            raise ValueError("quantity_conflicts require partial quantity extraction")
        for conflict in self.quantity_conflicts:
            deferred = {item.model_dump_json() for item in conflict.evidence}
            if any(
                evidence.source.model_dump_json() in deferred
                for group in self.quantities if group.quantity == conflict.quantity
                for value in group.values for evidence in value.direct_evidence
            ):
                raise ValueError("a deferred conflict printing cannot also be a numeric result")
        return self


class LiteratureHvsContributionsRecordV3(LiteratureHvsContributionsRecord):
    """Canonical contribution artifact v3; v1/v2 remain read-only history."""

    schema_: HvsContributionsSchemaV3 = Field(alias="schema")
    object_contributions: list[ObjectContributionV3] = Field(default_factory=list)

    @model_validator(mode="after")
    def quantity_delivery_matches_paper_status(self) -> "LiteratureHvsContributionsRecordV3":
        if self.extraction.status == "complete" and any(
            item.quantity_extraction_status != "complete"
            for item in self.object_contributions
        ):
            raise ValueError("complete paper extraction requires complete object quantities")
        return self


IntervalKind = Literal["ordinary_range", "prior_support", "confidence", "credible", "statistical_interval"]
ValueRepresentation = Literal["linear", "log10", "distance_modulus"]


class IntervalProbabilityNumbers(StrictModel):
    """An explicitly printed coverage or quantile, never inferred from peers."""

    value: str = Field(pattern=PLAIN_NUMBER_JSON_PATTERN)
    unit: Literal["fraction", "%"]

    @model_validator(mode="after")
    def probability_scale(self) -> "IntervalProbabilityNumbers":
        number = float(_normalize_number(self.value))
        if not 0 <= number <= (1 if self.unit == "fraction" else 100):
            raise ValueError("coverage and quantiles must use their stated probability scale")
        return self


class IntervalProbability(IntervalProbabilityNumbers):
    direct_evidence: list[QuantityDirectEvidence] = Field(min_length=1)

    @model_validator(mode="after")
    def value_has_direct_evidence(self) -> "IntervalProbability":
        if [item.part for item in self.direct_evidence] != ["value"]:
            raise ValueError("coverage or quantile needs exactly one value direct evidence")
        return self


class ErrorComponentNumbers(StrictModel):
    """One named, original uncertainty component; no combined error is derived."""

    name: str = Field(pattern=r"\S")
    error: str | None = None
    lower_error: str | None = None
    upper_error: str | None = None

    @model_validator(mode="after")
    def component_shape(self) -> "ErrorComponentNumbers":
        populated = {
            part for part in ("error", "lower_error", "upper_error")
            if str(getattr(self, part) or "").strip()
        }
        if populated not in ({"error"}, {"lower_error", "upper_error"}):
            raise ValueError("error component needs symmetric error or both asymmetric errors")
        for part in populated:
            if not _PLAIN_NUMBER_RE.fullmatch(_normalize_number(getattr(self, part))):
                raise ValueError("error component must contain plain numeric strings")
        return self


class ErrorComponent(ErrorComponentNumbers):
    direct_evidence: list[QuantityDirectEvidence] = Field(min_length=1)

    @model_validator(mode="after")
    def components_have_direct_evidence(self) -> "ErrorComponent":
        populated = {
            part for part in ("error", "lower_error", "upper_error")
            if str(getattr(self, part) or "").strip()
        }
        parts = [item.part for item in self.direct_evidence]
        if len(parts) != len(set(parts)) or set(parts) != populated:
            raise ValueError("error component direct evidence must cover exactly its numeric parts")
        return self


def validate_v4_value_extensions(item: Any) -> None:
    """Shared Gold/AI interval and component semantics without rewriting values."""

    simple_errors = any(
        str(getattr(item, part) or "").strip()
        for part in ("error", "lower_error", "upper_error")
    )
    if item.limit_kind == "range":
        if item.interval_kind is None:
            raise ValueError("range values require interval_kind")
        if simple_errors or item.error_components:
            raise ValueError("standalone intervals cannot carry central-value errors")
    elif any(
        getattr(item, part) is not None
        for part in ("interval_kind", "coverage", "lower_quantile", "upper_quantile")
    ):
        raise ValueError("interval metadata requires limit_kind range")
    if simple_errors and item.error_components:
        raise ValueError("simple errors and named error_components cannot coexist")
    names = [component.name.strip() for component in item.error_components]
    if len(names) != len(set(names)):
        raise ValueError("error component names must be unique")
    # Ordering is checked on the supplied scales, without deriving a coverage
    # or changing either printed quantile or endpoint.
    if item.lower_quantile is not None and item.upper_quantile is not None:
        def fraction(value: Any) -> float:
            return float(_normalize_number(value.value)) / (100 if value.unit == "%" else 1)
        if fraction(item.lower_quantile) >= fraction(item.upper_quantile):
            raise ValueError("lower quantile must be below upper quantile")


def validate_v4_quantity_representation(quantity: str, values: list[Any]) -> None:
    for value in values:
        if value.representation == "distance_modulus" and quantity != "observed_phase_space.distance":
            raise ValueError("distance_modulus representation is only valid for distance")


def validate_raw_contribution_identifiers(identifiers: list[Any]) -> None:
    raw = [item.value for item in identifiers]
    if len(raw) != len(set(raw)):
        raise ValueError("identical raw identifiers must merge their evidence")


def validate_cross_object_identifiers(contributions: list[Any]) -> None:
    from stella.lit.identity import normalize_name

    owner: dict[str, int] = {}
    for index, contribution in enumerate(contributions):
        for identifier in contribution.identifiers:
            key = normalize_name(identifier.value)
            if key in owner and owner[key] != index:
                raise ValueError("normalized identifier occurs in multiple objects")
            owner[key] = index


def v4_numeric_evidence(item: Any) -> list[Any]:
    """Direct numeric sources, including new nested printed metadata."""

    nodes = [item, *item.error_components]
    nodes.extend(
        value for value in (item.coverage, item.lower_quantile, item.upper_quantile)
        if value is not None
    )
    sources: list[Any] = []
    for node in nodes:
        if hasattr(node, "direct_evidence"):
            sources.extend(entry.source for entry in node.direct_evidence)
        else:
            sources.extend(node.evidence)
    return sources


class ReportedValueV4(ReportedValueV3):
    interval_kind: IntervalKind | None = None
    coverage: IntervalProbability | None = None
    lower_quantile: IntervalProbability | None = None
    upper_quantile: IntervalProbability | None = None
    error_components: list[ErrorComponent] = Field(default_factory=list)
    # Absence preserves the need to inspect the paper's prose/convention. It
    # must not silently relabel an old logarithmic value as linear.
    representation: ValueRepresentation | None = None

    @model_validator(mode="after")
    def validate_extensions(self) -> "ReportedValueV4":
        validate_v4_value_extensions(self)
        return self


class QuantityGroupV4(QuantityGroupV3):
    values: list[ReportedValueV4] = Field(min_length=1)

    @model_validator(mode="after")
    def representation_matches_quantity(self) -> "QuantityGroupV4":
        validate_v4_quantity_representation(self.quantity, self.values)
        return self


class ObjectContributionV4(ObjectContributionV3):
    quantities: list[QuantityGroupV4] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_contribution(self) -> "ObjectContributionV4":
        # Override only the new version's identity rule; retain delivery and
        # conflict semantics without mutating status or identifier spellings.
        if not self.record_id.strip():
            raise ValueError("record_id is required")
        validate_raw_contribution_identifiers(self.identifiers)
        if not self.contribution_summary.strip():
            raise ValueError("contribution_summary is required")
        if self.contribution_type == "candidates_found" and self.paper_boundness.status in ("bound", "not_assessed"):
            raise ValueError("candidates_found cannot use paper_boundness bound or not_assessed")
        quantities = [group.quantity for group in self.quantities]
        if len(quantities) != len(set(quantities)):
            raise ValueError("each structured quantity occurs at most once")
        if self.quantity_extraction_status == "failed":
            if self.quantities or self.failure is None:
                raise ValueError("failed quantity extraction requires a failure and no quantities")
        elif self.failure is not None:
            raise ValueError("failure is only allowed when quantity extraction failed")
        if self.quantity_extraction_status == "partial":
            if not self.quantity_conflicts:
                raise ValueError("partial quantity extraction requires quantity_conflicts")
        elif self.quantity_conflicts:
            raise ValueError("quantity_conflicts require partial quantity extraction")
        for conflict in self.quantity_conflicts:
            deferred = {item.model_dump_json() for item in conflict.evidence}
            if any(
                evidence.model_dump_json() in deferred
                for group in self.quantities if group.quantity == conflict.quantity
                for value in group.values for evidence in v4_numeric_evidence(value)
            ):
                raise ValueError("a deferred conflict printing cannot also be a numeric result")
        return self


class HvsContributionsSchemaV4(StrictModel):
    name: Literal["literature_hvs_contributions"]
    version: Literal[4]


class LiteratureHvsContributionsRecordV4(LiteratureHvsContributionsRecordV3):
    """Raw aliases and explicitly typed original uncertainty structures."""

    schema_: HvsContributionsSchemaV4 = Field(alias="schema")
    object_contributions: list[ObjectContributionV4] = Field(default_factory=list)

    @model_validator(mode="after")
    def identifiers_belong_to_one_object(self) -> "LiteratureHvsContributionsRecordV4":
        validate_cross_object_identifiers(self.object_contributions)
        return self


def validate_literature_hvs_contributions_document(
    payload: Any, *, require_current: bool = False
) -> StrictModel:
    """Validate a literature_hvs_contributions document."""

    _name, version = require_schema(
        payload,
        "literature_hvs_contributions",
        require_current=require_current,
    )
    model = {
        1: LiteratureHvsContributionsRecord,
        2: LiteratureHvsContributionsRecordV2,
        3: LiteratureHvsContributionsRecordV3,
        4: LiteratureHvsContributionsRecordV4,
    }[version]
    return model.model_validate(payload)


def migrate_contribution_document_to_v3(payload: dict) -> dict:
    """Explicit pure migration; never overwrites or silently adapts old records.

    Validation of obsolete vocabulary may require new scientific extraction.
    This helper carries no publication or replacement authority.
    """
    document = validate_literature_hvs_contributions_document(payload).model_dump(
        mode="json", by_alias=True
    )
    for contribution in document["object_contributions"]:
        for group in contribution["quantities"]:
            for value in group["values"]:
                value.pop("paper_preferred", None)
    document["schema"]["version"] = 3
    return LiteratureHvsContributionsRecordV3.model_validate(document).model_dump(
        mode="json", by_alias=True
    )


def classify_v4_migration_ranges(
    document: dict, *, object_key: str, range_interval_kinds: dict[str, str] | None
) -> None:
    """Apply explicit per-value interval classifications to a new in-memory copy.

    Keys are JSON-pointer-shaped paths to values. No historical range is
    silently called ordinary, confidence or credible. This mechanical helper
    neither reconstructs omitted results nor provides scientific approval.
    """

    classifications = dict(range_interval_kinds or {})
    consumed: set[str] = set()
    for object_index, contribution in enumerate(document[object_key]):
        for group_index, group in enumerate(contribution["quantities"]):
            for value_index, value in enumerate(group["values"]):
                value.pop("paper_preferred", None)
                if value.get("limit_kind") != "range":
                    continue
                pointer = f"/{object_key}/{object_index}/quantities/{group_index}/values/{value_index}"
                if pointer not in classifications:
                    raise ValueError(f"v4 migration requires explicit interval classification: {pointer}")
                value["interval_kind"] = classifications[pointer]
                consumed.add(pointer)
    if consumed != set(classifications):
        raise ValueError("interval classifications must identify exactly the migrated ranges")


def migrate_contribution_document_to_v4(
    payload: dict, *, range_interval_kinds: dict[str, str] | None = None
) -> dict:
    """Pure explicit migration; preserve prose and leave representation unset."""

    header = payload.get("schema")
    if isinstance(header, dict) and header.get("version") == 4:
        raise ValueError("v4 migration requires a historical source document")
    document = validate_literature_hvs_contributions_document(payload).model_dump(
        mode="json", by_alias=True
    )
    classify_v4_migration_ranges(
        document, object_key="object_contributions", range_interval_kinds=range_interval_kinds
    )
    document["schema"]["version"] = 4
    return LiteratureHvsContributionsRecordV4.model_validate(document).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
