"""Read-only validation of independent Stage A work against versioned science.

The work payload keeps its annotation-shaped schema header. This model is a
validation view, never a canonical Gold model or a scoring input. Final Gold
validation continues to require the completed reconciliation process.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from stella.benchmark.hvs_contribution_gold import (
    CONTRIBUTION_MIGRATION_PROTOCOL,
    HvsContributionGoldAnnotationV3,
    HvsContributionGoldAnnotationV4,
)
from stella.lit.schema_models import StrictModel


class StageAAnnotationProcess(StrictModel):
    """Explicitly incomplete reconciliation in an independent PDF draft."""

    protocol: Literal[CONTRIBUTION_MIGRATION_PROTOCOL]
    preannotation_agent: Annotated[str, Field(pattern=r"\S")]
    preannotation_model: Annotated[str, Field(pattern=r"\S")]
    reconciliation_agent: Literal[""]
    reconciliation_model: Literal[""]
    expert_review_scope: Literal["paper_level"] = "paper_level"
    process_note: str = ""


class HvsContributionStageADraftV3(HvsContributionGoldAnnotationV3):
    """Private Stage A work: all V3 scientific validators, pending Stage B.

    The inherited schema header describes the intended scientific format. It
    does not turn this unfinished work into a valid final Gold annotation.
    """

    annotation_process: StageAAnnotationProcess
    canary: Literal[""] = ""


class HvsContributionStageADraftV4(HvsContributionGoldAnnotationV4):
    """Private Stage A work with the complete V4 scientific constraints."""

    annotation_process: StageAAnnotationProcess
    canary: Literal[""] = ""


def validate_stage_a_payload(
    payload: dict,
) -> HvsContributionStageADraftV3 | HvsContributionStageADraftV4:
    """Validate without replacing process identities or mutating input data."""

    header = payload.get("schema")
    version = header.get("version") if isinstance(header, dict) else None
    model = HvsContributionStageADraftV4 if version == 4 else HvsContributionStageADraftV3
    return model.model_validate(payload)
