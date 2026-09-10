"""Central schema and release registry for persisted Stella artifacts."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

DEFAULT_ROOT = Path(__file__).resolve().parents[2]

STELLA_RELEASE = "0.11.4"
ACTIVE_BENCHMARK_CAMPAIGN = "hvs-extraction-v6"
ACTIVE_BENCHMARK_PRICING_SNAPSHOT = "tokendance-2026-08-18-deepseek-peakvalley-v1"

Lifecycle = Literal["current", "read_only", "transient"]
CampaignLifecycle = Literal["active", "read_only"]


@dataclass(frozen=True)
class BenchmarkCampaignEntry:
    campaign_id: str
    lifecycle: CampaignLifecycle


BENCHMARK_CAMPAIGNS = {
    entry.campaign_id: entry
    for entry in (
        BenchmarkCampaignEntry("hvs-extraction-v1", "read_only"),
        BenchmarkCampaignEntry("hvs-extraction-v2", "read_only"),
        BenchmarkCampaignEntry("hvs-extraction-v3", "read_only"),
        BenchmarkCampaignEntry("hvs-extraction-scratch-legacy", "read_only"),
        BenchmarkCampaignEntry("hvs-extraction-v4", "read_only"),
        BenchmarkCampaignEntry("hvs-extraction-v5", "read_only"),
        BenchmarkCampaignEntry("hvs-extraction-v6", "active"),
    )
}
if [
    entry.campaign_id
    for entry in BENCHMARK_CAMPAIGNS.values()
    if entry.lifecycle == "active"
] != [ACTIVE_BENCHMARK_CAMPAIGN]:
    raise RuntimeError("benchmark campaign registry must have exactly one matching active campaign")


@dataclass(frozen=True)
class SchemaEntry:
    name: str
    current_version: int
    readable_versions: tuple[int, ...]
    lifecycle: Lifecycle = "current"
    legacy_aliases: tuple[str, ...] = ()
    model_key: str | None = None

    def __post_init__(self) -> None:
        if not self.name or self.current_version < 1:
            raise ValueError("schema entries require a name and a positive current version")
        if self.current_version not in self.readable_versions:
            raise ValueError(f"{self.name}: current version must be readable")
        if any(version < 1 for version in self.readable_versions):
            raise ValueError(f"{self.name}: readable versions must be positive")


def _entry(
    name: str,
    current: int,
    *,
    readable: tuple[int, ...] | None = None,
    lifecycle: Lifecycle = "current",
    aliases: tuple[str, ...] = (),
    model_key: str | None = None,
) -> SchemaEntry:
    return SchemaEntry(
        name=name,
        current_version=current,
        readable_versions=readable or (current,),
        lifecycle=lifecycle,
        legacy_aliases=aliases,
        model_key=model_key,
    )


SCHEMAS: tuple[SchemaEntry, ...] = (
    _entry("article_data_assets.review", 1, aliases=("stella.article_data_assets.review.v0.1",), model_key="catalog_review"),
    _entry("article_data_assets.extraction", 1, aliases=("stella.article_data_assets.extraction.v0.1",), model_key="catalog_extraction"),
    _entry("article_data_assets.inventory", 1, aliases=("stella.article_data_assets.inventory.v0.1",)),
    _entry("article_data_assets.index", 1, aliases=("stella.article_data_assets.index.v0.1",)),
    _entry("arxiv.metadata_report", 1, aliases=("stella.arxiv.metadata.report.v0.1",)),
    _entry("literature.month", 1, aliases=("stella.literature.month.v0.1",)),
    _entry("literature.index", 1, aliases=("stella.literature.index.v0.1",)),
    _entry("literature.title_triage", 1, aliases=("stella.literature.title_triage.v0.1",)),
    _entry("literature.assets_audit", 1, aliases=("stella.literature.assets_audit.v0.1",)),
    _entry("literature.catalog_assessment", 1, model_key="catalog_assessment"),
    _entry(
        "literature_hvs_candidates",
        3,
        readable=(1, 2, 3),
        lifecycle="read_only",
        aliases=(
            "stella.literature_hvs_candidates.v0.1",
            "stella.literature_hvs_candidates.v0.2",
            "stella.literature_hvs_candidates.v0.3",
        ),
        model_key="hvs_candidates",
    ),
    _entry("literature_hvs_candidates.index", 1, lifecycle="read_only", aliases=("stella.literature_hvs_candidates.index.v0.1",)),
    _entry("literature_hvs_contributions", 4, readable=(1, 2, 3, 4), model_key="hvs_contributions"),
    _entry("literature_hvs_contributions.index", 1),
    _entry("hvs_contribution_catalog.object", 1),
    _entry("hvs_contribution_catalog.index", 1),
    _entry("hvs_dynamics.input_selection", 1),
    _entry("hvs_candidate_catalog.object", 1, lifecycle="read_only", aliases=("stella.hvs_candidate_catalog.object.v0.1",)),
    _entry("hvs_candidate_catalog.index", 1, lifecycle="read_only", aliases=("stella.hvs_candidate_catalog.index.v0.1",)),
    _entry("hvs_catalog_site.snapshot", 1, lifecycle="read_only", aliases=("stella.hvs_catalog_site.snapshot.v0.1",)),
    _entry("benchmark.sampling_manifest", 2, aliases=("stella.benchmark_sampling_manifest.v0.2",)),
    _entry("benchmark.campaign", 1, aliases=("stella.benchmark_campaign.v0.1",)),
    _entry("benchmark.legacy_campaign", 1, lifecycle="read_only"),
    _entry("benchmark.gold_annotation", 1, aliases=("stella.benchmark_gold_annotation.v0.1",), model_key="gold_annotation"),
    _entry("benchmark.hvs_contribution_annotation", 4, readable=(1, 2, 3, 4), model_key="hvs_contribution_gold"),
    _entry("benchmark.hvs_contribution_gold_selection", 1),
    _entry("benchmark.hvs_contribution_form_draft", 1, lifecycle="transient"),
    _entry("benchmark.gold_form_draft", 1, lifecycle="transient", aliases=("stella.benchmark_gold_form_draft.v0.1",)),
    _entry("benchmark.gold_manifest", 1, aliases=("stella.benchmark_gold_manifest.v0.1",)),
    _entry("benchmark.gold_assignment", 1),
    _entry("benchmark.gold_selection", 1),
    _entry("benchmark.context_manifest", 1, aliases=("stella.benchmark_context_pack.v0.1",)),
    _entry("benchmark.agent_bundle", 1, lifecycle="read_only", aliases=("stella.benchmark_agent_bundle.v0.1",)),
    _entry("benchmark.coding_agent_bundle", 1, lifecycle="transient"),
    _entry("benchmark.archive_inventory", 1, lifecycle="read_only"),
    _entry("benchmark.leakage_audit", 1, aliases=("stella.benchmark_leakage_audit.v0.1",)),
    _entry(
        "benchmark.run_config",
        4,
        readable=(2, 3, 4),
        aliases=(
            "stella.benchmark_run_config.v0.2",
            "stella.benchmark_run_config.v0.3",
            "stella.benchmark_run_config.v0.4",
        ),
    ),
    _entry(
        "benchmark.run_manifest",
        6,
        readable=(1, 2, 3, 4, 5, 6),
        aliases=(
            "stella.benchmark_run_manifest.v0.1",
            "stella.benchmark_run_manifest.v0.2",
            "stella.benchmark_run_manifest.v0.3",
            "stella.benchmark_run_manifest.v0.4",
            "stella.benchmark_run_manifest.v0.5",
            "stella.benchmark_run_manifest.v0.6",
        ),
    ),
    _entry("benchmark.run_summary", 2, readable=(1, 2)),
    _entry("benchmark.run_cost", 1),
    _entry("benchmark.legacy_dev10_cost_inventory", 1),
    _entry("benchmark.run_event", 2, readable=(1, 2), lifecycle="transient"),
    _entry("benchmark.network_debug_config", 1),
    _entry("benchmark.network_debug_state", 1, lifecycle="transient"),
    _entry("benchmark.network_debug_result", 1),
    _entry("benchmark.network_debug_event", 1, lifecycle="transient"),
    _entry("benchmark.hvs_extraction_scratch.run_config", 2, readable=(1, 2), lifecycle="read_only"),
    _entry("benchmark.hvs_extraction_scratch.prepared_input", 1, lifecycle="read_only"),
    _entry("benchmark.hvs_extraction_scratch.roster_proposal", 2, readable=(1, 2), lifecycle="read_only"),
    _entry("benchmark.hvs_extraction_scratch.roster_final", 2, readable=(1, 2), lifecycle="read_only"),
    _entry("benchmark.hvs_extraction_scratch.candidate_fields", 2, readable=(1, 2), lifecycle="read_only"),
    _entry("benchmark.hvs_extraction_scratch.paper_result", 2, readable=(1, 2), lifecycle="read_only"),
    _entry("benchmark.hvs_extraction_scratch.run_summary", 2, readable=(1, 2), lifecycle="read_only"),
    _entry("benchmark.hvs_extraction_scratch.evaluation", 1, lifecycle="read_only"),
    _entry("hvs_extraction.method_config", 1, lifecycle="transient"),
    _entry("hvs_extraction.prepared_input", 1, lifecycle="transient"),
    _entry("hvs_extraction.roster_proposal", 1, lifecycle="transient"),
    _entry("hvs_extraction.roster_final", 1, lifecycle="transient"),
    _entry("hvs_extraction.candidate_fields", 1, lifecycle="transient"),
    _entry("hvs_extraction.paper_result", 1, lifecycle="transient"),
    _entry("hvs_extraction.run_summary", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.method_config", 4, readable=(1, 2, 3, 4), lifecycle="transient"),
    _entry("hvs_contribution_extraction.prepared_input", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_inventory", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_decisions", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_coverage_audit", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_decision_attempt", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_batch_plan", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_batch_results", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_proposal", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.roster_final", 2, readable=(1, 2), lifecycle="transient"),
    _entry("hvs_contribution_extraction.object_quantities", 3, readable=(1, 2, 3), lifecycle="transient"),
    _entry("hvs_contribution_extraction.paper_result", 1, lifecycle="transient"),
    _entry("hvs_contribution_extraction.run_summary", 1, lifecycle="transient"),
    _entry("full_fields_supplement", 1),
    _entry("method_chain_supplement", 1),
    _entry("benchmark.supplement_run_config", 1, lifecycle="transient"),
    _entry("benchmark.test_release", 1, aliases=("stella.benchmark_test_release.v0.1",)),
    _entry(
        "benchmark.scorecard",
        8,
        readable=(2, 3, 4, 5, 6, 7, 8),
        aliases=(
            "stella.benchmark_scorecard.v0.2",
            "stella.benchmark_scorecard.v0.3",
            "stella.benchmark_scorecard.v0.4",
            "stella.benchmark_scorecard.v0.5",
            "stella.benchmark_scorecard.v0.6",
            "stella.benchmark_scorecard.v0.7",
            # parity alias: keeps positional legacy mapping intact; no writer
            # emits this wire name.
            "stella.benchmark_scorecard.v0.8",
        ),
    ),
    _entry("benchmark.model_pricing_snapshot", 1),
    _entry("benchmark.hvs_contribution_scorecard", 4, readable=(1, 2, 3, 4)),
    _entry("benchmark.hvs_contribution_scoring_details", 4, readable=(1, 2, 3, 4)),
    _entry(
        "benchmark.scoring_details",
        5,
        readable=(2, 3, 4, 5),
        aliases=(
            "stella.benchmark_scoring_details.v0.2",
            "stella.benchmark_scoring_details.v0.3",
            "stella.benchmark_scoring_details.v0.4",
            "stella.benchmark_scoring_details.v0.5",
        ),
    ),
)

REGISTRY = {entry.name: entry for entry in SCHEMAS}
if len(REGISTRY) != len(SCHEMAS):
    raise RuntimeError("duplicate schema names in registry")

LEGACY_ALIASES: dict[str, tuple[str, int]] = {}
for _schema in SCHEMAS:
    for _position, _alias in enumerate(_schema.legacy_aliases):
        if _alias in LEGACY_ALIASES:
            raise RuntimeError(f"duplicate legacy schema alias: {_alias}")
        versions = _schema.readable_versions
        version = versions[_position] if len(versions) == len(_schema.legacy_aliases) else _schema.current_version
        LEGACY_ALIASES[_alias] = (_schema.name, version)


def schema_ref(name: str, version: int | None = None) -> dict[str, Any]:
    entry = REGISTRY.get(name)
    if entry is None:
        raise ValueError(f"unknown schema artifact: {name}")
    selected = entry.current_version if version is None else version
    if selected not in entry.readable_versions:
        raise ValueError(f"unsupported {name} schema version: {selected}")
    return {"name": name, "version": selected}


def require_campaign_writable(campaign_id: str) -> str:
    """Return the canonical id only for the single active campaign."""

    entry = BENCHMARK_CAMPAIGNS.get(str(campaign_id))
    if entry is None or entry.lifecycle != "active":
        raise ValueError(f"benchmark campaign {campaign_id!r} is not writable")
    return entry.campaign_id


def require_campaign_readable(campaign_id: str) -> str:
    """Return a registered active or read-only campaign id."""

    entry = BENCHMARK_CAMPAIGNS.get(str(campaign_id))
    if entry is None:
        raise ValueError(f"unknown benchmark campaign {campaign_id!r}")
    return entry.campaign_id


def require_schema(
    payload: Any,
    expected_name: str,
    *,
    require_current: bool = False,
) -> tuple[str, int]:
    if expected_name not in REGISTRY:
        raise ValueError(f"unknown schema artifact: {expected_name}")
    if not isinstance(payload, dict):
        raise ValueError("artifact must be a JSON object")
    ref = payload.get("schema")
    if not isinstance(ref, dict):
        raise ValueError("artifact must contain structured schema metadata")
    name = ref.get("name")
    version = ref.get("version")
    if name != expected_name:
        raise ValueError(f"expected schema {expected_name!r}, got {name!r}")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError("schema.version must be an integer")
    entry = REGISTRY[expected_name]
    allowed = (entry.current_version,) if require_current else entry.readable_versions
    if version not in allowed:
        qualifier = "current" if require_current else "readable"
        raise ValueError(f"schema {expected_name} version {version} is not {qualifier}")
    return name, version


def model_for(name: str, version: int) -> type[Any]:
    require_schema({"schema": {"name": name, "version": version}}, name)
    if name == "article_data_assets.review":
        from stella.lit.schema_models import CatalogReviewRecord
        return CatalogReviewRecord
    if name == "article_data_assets.extraction":
        from stella.lit.schema_models import CatalogExtractionRecord
        return CatalogExtractionRecord
    if name == "literature.catalog_assessment":
        from stella.lit.catalog_assessment import CatalogAssessmentArtifact
        return CatalogAssessmentArtifact
    if name == "literature_hvs_candidates":
        from stella.lit.schema_models import (
            LegacyLiteratureHvsCandidatesRecord,
            LiteratureHvsCandidatesRecord,
            LiteratureHvsCandidatesRecordV2,
        )
        if version == 1:
            return LegacyLiteratureHvsCandidatesRecord
        if version == 2:
            return LiteratureHvsCandidatesRecordV2
        return LiteratureHvsCandidatesRecord
    if name == "benchmark.gold_annotation":
        from stella.benchmark.gold import GoldAnnotation
        return GoldAnnotation
    if name == "literature_hvs_contributions":
        from stella.lit.hvs_contribution_models import (
            LiteratureHvsContributionsRecord,
            LiteratureHvsContributionsRecordV2,
            LiteratureHvsContributionsRecordV3,
            LiteratureHvsContributionsRecordV4,
        )
        return {
            1: LiteratureHvsContributionsRecord,
            2: LiteratureHvsContributionsRecordV2,
            3: LiteratureHvsContributionsRecordV3,
            4: LiteratureHvsContributionsRecordV4,
        }[version]
    if name == "benchmark.hvs_contribution_annotation":
        from stella.benchmark.hvs_contribution_gold import (
            HvsContributionGoldAnnotation,
            HvsContributionGoldAnnotationV2,
            HvsContributionGoldAnnotationV3,
            HvsContributionGoldAnnotationV4,
        )
        return {
            1: HvsContributionGoldAnnotation,
            2: HvsContributionGoldAnnotationV2,
            3: HvsContributionGoldAnnotationV3,
            4: HvsContributionGoldAnnotationV4,
        }[version]
    if name == "benchmark.hvs_contribution_scorecard":
        if version not in (2, 3, 4):
            raise ValueError(
                "historical contribution scorecard v1 has no writable model"
            )
        from stella.benchmark.hvs_contribution_scorecard import (
            HvsContributionScorecardV2,
            HvsContributionScorecardV3,
            HvsContributionScorecardV4,
        )
        return {2: HvsContributionScorecardV2, 3: HvsContributionScorecardV3, 4: HvsContributionScorecardV4}[version]
    if name == "benchmark.hvs_contribution_scoring_details":
        if version not in (2, 3, 4):
            raise ValueError(
                "historical contribution scoring details v1 have no writable model"
            )
        from stella.benchmark.hvs_contribution_scorecard import (
            HvsContributionScoringDetailsV2,
            HvsContributionScoringDetailsV3,
            HvsContributionScoringDetailsV4,
        )
        return {2: HvsContributionScoringDetailsV2, 3: HvsContributionScoringDetailsV3, 4: HvsContributionScoringDetailsV4}[version]
    raise ValueError(f"schema {name!r} has no registered model")


def list_schema_status() -> list[dict[str, Any]]:
    return [
        {
            "name": entry.name,
            "current_version": entry.current_version,
            "readable_versions": list(entry.readable_versions),
            "lifecycle": entry.lifecycle,
        }
        for entry in SCHEMAS
    ]


# --- Generated structural views ------------------------------------------------
#
# Pydantic models are the structural source of truth; the JSON Schema files
# under contracts/generated/ are derived views committed for Agents and
# external consumers. Regenerate them with `python -m stella schema
# generate`; `python -m stella schema check` fails on drift.

GENERATED_VIEWS_RELATIVE_DIR = Path("contracts/generated")
STAGE_A_VALIDATION_VIEW = (
    GENERATED_VIEWS_RELATIVE_DIR
    / "benchmark.hvs_contribution_annotation.v3.stage_a.schema.json"
)

MODELLED_ARTIFACTS: tuple[tuple[str, int], ...] = (
    ("article_data_assets.review", 1),
    ("article_data_assets.extraction", 1),
    ("literature.catalog_assessment", 1),
    # Candidate-era views survive only for the read-only V6 legacy reader:
    # every persisted historical document (the whole frozen literature
    # tree and the V6 releases) is v1; v2/v3 have no persisted instance.
    ("literature_hvs_candidates", 1),
    ("literature_hvs_contributions", 1),
    ("literature_hvs_contributions", 2),
    ("literature_hvs_contributions", 3),
    ("literature_hvs_contributions", 4),
    ("benchmark.gold_annotation", 1),
    ("benchmark.hvs_contribution_annotation", 1),
    ("benchmark.hvs_contribution_annotation", 2),
    ("benchmark.hvs_contribution_annotation", 3),
    ("benchmark.hvs_contribution_annotation", 4),
    ("benchmark.hvs_contribution_scorecard", 2),
    ("benchmark.hvs_contribution_scorecard", 3),
    ("benchmark.hvs_contribution_scorecard", 4),
    ("benchmark.hvs_contribution_scoring_details", 2),
    ("benchmark.hvs_contribution_scoring_details", 3),
    ("benchmark.hvs_contribution_scoring_details", 4),
)


def generated_view_relative_path(name: str, version: int) -> Path:
    return GENERATED_VIEWS_RELATIVE_DIR / f"{name}.v{version}.schema.json"


def build_generated_schema_payload(name: str, version: int) -> dict[str, Any]:
    model = model_for(name, version)
    payload: dict[str, Any] = dict(model.model_json_schema())
    payload["_stella_generated"] = {
        "source_model": f"{model.__module__}:{model.__qualname__}",
        "regenerate": "python -m stella schema generate",
    }
    return payload


def generated_schema_views() -> dict[Path, dict[str, Any]]:
    """Include the private Stage A work view without registering it as Gold."""

    from stella.benchmark.hvs_contribution_stage_validation import (
        HvsContributionStageADraftV3,
        HvsContributionStageADraftV4,
    )

    views = {
        generated_view_relative_path(name, version): build_generated_schema_payload(
            name, version
        )
        for name, version in MODELLED_ARTIFACTS
    }
    for version, model in ((3, HvsContributionStageADraftV3), (4, HvsContributionStageADraftV4)):
        stage_a = model.model_json_schema()
        stage_a["_stella_generated"] = {
            "source_model": f"{model.__module__}:{model.__qualname__}",
            "regenerate": "python -m stella schema generate",
            "validation_stage": "stage_a",
            "private_work_only": True,
            "scoring_input": False,
        }
        views[GENERATED_VIEWS_RELATIVE_DIR / f"benchmark.hvs_contribution_annotation.v{version}.stage_a.schema.json"] = stage_a
    return views


def _render_view_text(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_versions_markdown() -> str:
    """Render the human version table from the authoritative registry."""

    lines = [
        "# Version reference",
        "",
        "This page is generated from `src/stella/schema_registry.py`; do not edit its table by hand.",
        "",
        f"- Stella release: `{STELLA_RELEASE}`",
        f"- Active benchmark campaign: `{ACTIVE_BENCHMARK_CAMPAIGN}`",
        "",
        "| Artifact | Current | Readable | Lifecycle |",
        "|---|---:|---|---|",
    ]
    for entry in SCHEMAS:
        readable = ", ".join(str(version) for version in entry.readable_versions)
        lines.append(
            f"| `{entry.name}` | {entry.current_version} | {readable} | {entry.lifecycle} |"
        )
    return "\n".join(lines) + "\n"


def _contracts_root(root: Path | None, contracts_dir: Path | None) -> Path:
    if contracts_dir is not None:
        return Path(contracts_dir).resolve()
    base = Path(root).resolve() if root is not None else DEFAULT_ROOT
    return base / "contracts"


def check_views(
    root: Path | None = None, *, contracts_dir: Path | None = None
) -> dict[str, Any]:
    """Compare committed generated views against their model owners (read-only)."""

    from stella.lit.extraction_rules import stale_generated_rule_views

    contracts_root = _contracts_root(root, contracts_dir)
    drift: list[str] = []
    views = generated_schema_views()
    for relative, payload in views.items():
        path = contracts_root / relative.relative_to("contracts")
        expected = _render_view_text(payload)
        current = path.read_text(encoding="utf-8") if path.is_file() else ""
        if current != expected:
            drift.append(relative.as_posix())
    if root is not None:
        drift.extend(item.as_posix() for item in stale_generated_rule_views(root))
        versions_path = Path(root) / "docs" / "versions.md"
        current_versions = (
            versions_path.read_text(encoding="utf-8")
            if versions_path.is_file()
            else ""
        )
        if current_versions != render_versions_markdown():
            drift.append("docs/versions.md")
    return {"drift": drift, "checked": len(views)}


def generate_views(
    root: Path | None = None, *, contracts_dir: Path | None = None
) -> dict[str, Any]:
    """Regenerate schema views and rule view blocks from their owners."""

    from stella.lit.extraction_rules import write_generated_rule_views

    contracts_root = _contracts_root(root, contracts_dir)
    changed: list[str] = []
    for relative, payload in generated_schema_views().items():
        path = contracts_root / relative.relative_to("contracts")
        expected = _render_view_text(payload)
        current = path.read_text(encoding="utf-8") if path.is_file() else ""
        if current == expected:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(expected, encoding="utf-8")
        temporary.replace(path)
        changed.append(relative.as_posix())
    if root is not None:
        changed.extend(
            item.as_posix() for item in write_generated_rule_views(root)
        )
        versions_path = Path(root) / "docs" / "versions.md"
        expected_versions = render_versions_markdown()
        current_versions = (
            versions_path.read_text(encoding="utf-8")
            if versions_path.is_file()
            else ""
        )
        if current_versions != expected_versions:
            temporary = versions_path.with_name(versions_path.name + ".tmp")
            temporary.write_text(expected_versions, encoding="utf-8")
            temporary.replace(versions_path)
            changed.append("docs/versions.md")
    return {"changed": changed}
