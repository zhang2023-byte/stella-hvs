# Stella Data and Version Contract

This document owns artifact paths, mutability, privacy, lifecycle, and version
boundaries. Commands belong to the workflow catalogs and exact fields belong to
Pydantic models. Current versions and lifecycle states come only from
[`src/stella/schema_registry.py`](../src/stella/schema_registry.py);
[`versions.md`](versions.md) is its generated view.

## 1. Data roles

- **Canonical record:** maintained source for downstream products. Only its
  owning operation or an explicitly approved editing workflow may update it.
- **Derived product:** reproducibly rebuilt from canonical records or archived
  inputs. Fix the builder or upstream source, not the generated file.
- **Reading view:** human-facing Markdown or HTML, never scientific authority.
- **Private artifact:** data that must remain outside this public workspace and
  public Git history.
- **Historical artifact:** immutable evidence retained for old releases or
  scientific targets; current writers never modify it.

JSON is an interchange format, not permission for manual editing.

## 2. Current data flow

```text
monthly literature record
  -> archived paper assets and provenance
  -> catalog_assessment.json
  -> catalog_review.json
  -> catalog_extraction.json and ECSV tables
  -> literature_hvs_contributions.json
  -> contribution index and object timelines
  -> optional dynamics from an explicit input selection
  -> pages/contributions/
```

The benchmark is isolated:

```text
paper PDF -> private annotator draft -> expert-approved private Gold JSON
private Gold hashes -> public, value-free, immutable selection
archived paper inputs -> ignored immutable benchmark run
finalized run + selected Gold hashes -> public aggregate scorecard + private details
```

Gold annotation and production extraction may not share contexts or data paths.
See [`../benchmark/AGENTS.md`](../benchmark/AGENTS.md) and
[`../benchmark/GUIDELINE.md`](../benchmark/GUIDELINE.md).

For the approved original-50 protocol, `gold.validate_annotation` accepts an
explicit `validation_stage=stage_a` to read only the paper's private
`preannotation.json`. Its independent work model shares the version-matched v3/v4
scientific validators and requires explicit empty reconciliation identities.
The generated `benchmark.hvs_contribution_annotation.v{3,4}.stage_a.schema.json`
files are work-validation views, not a registered canonical artifact or scoring
input. The annotation-shaped draft header does not make it final Gold. No
draft migration or mutation occurs during validation. Validation receipts bind
the stage, paper/expert identity, path and exact file SHA; their gate checks the
same bytes again. The default `final` stage and every save continue to require
the completed final Gold model. Generated JSON Schema views describe structure;
the Python validators also enforce semantic rules not expressible in those views.

## 3. Literature, contributions, and derived views

| Path | Role | Mutation rule |
|---|---|---|
| `notes/YYYY/YYYY-MM/YYYY-MM.json` | Canonical monthly literature record | Written by the literature workflow; reading views are regenerated |
| `literature/<paper_id>/assets/` and `arxiv.pdf` | Archived paper input | Written by archive operations; ignored by default |
| `literature/<paper_id>/audit.json` | Asset/provenance audit | Written by archive and metadata operations |
| `literature/<paper_id>/catalog_assessment.json` | Canonical data-asset assessment | Validated operation output |
| `literature/<paper_id>/catalog_review.json` | Canonical reviewed extraction plan | Validated operation output |
| `literature/<paper_id>/catalog_extraction.json` and `<table>.ecsv` | Table extraction record and faithful tables | Deterministically regenerated from archived sources and review |
| `literature/<paper_id>/literature_hvs_contributions.json` | Canonical `literature_hvs_contributions` v4 paper/object record; v1/v2/v3 remain readable history | Written by `literature.extract_contributions`; replacement requires `supersede` authority |
| `literature/01_literature_hvs_contributions_index.json` | Derived paper-level contribution index | Rebuilt by `literature.build_contribution_index` |
| `literature/hvs_contribution_catalog/` | Derived object timelines | Rebuilt by `literature.build_object_timelines`; never asserts one global boundness state |
| `literature/hvs_dynamics_input_selection.json` | Explicit human-approved dynamics input snapshot | Must hash and justify every selected scientific input |
| `literature/hvs_dynamics_results/` | Derived dynamics results | Rebuilt only from a valid input selection and canonical contributions |
| `pages/contributions/` | Generated contribution site | Rebuilt by `web.build_contribution_site`; committable deployment view |

`literature_hvs_candidates`, candidate catalog schemas, and the frozen
candidate site under `pages/` are read-only historical surfaces. Current
operations do not regenerate or reinterpret them.

## 4. Contribution evidence and identity

The canonical unit is one current-paper/object contribution. Production
evidence points into the frozen current-paper TeX/source graph and, where
available, exact converted ECSV cells. Gold uses PDF locators. The evidence
representations differ, but the scientific target is shared and remains
paper-local.

Compact roster diagnostics persist `roster_batch_plan` and `roster_batch_results`
as registered transient artifacts inside the isolated run. Their IDs refer to the
program-numbered inventory, and their coverage claim is limited to that inventory.
Per-batch attempt artifacts retain submissions and bounded correction records;
failed or unresolved batches block quantities even when sibling results are valid.

Identifiers are paper-visible unordered sets. External aliases, preferred-name
selection, and model-completed Gaia prefixes are derived concerns and do not
enter the canonical contribution. A transient production `range_groups`
submission may be deterministically expanded, but canonical production and Gold
store only ordinary one-object contributions.

The transient `hvs_contribution_extraction.object_quantities` writer emits v3
with v4 quantities, partial delivery and conflict metadata; v1/v2 remain readable.

The current v4 production and Gold values omit `paper_preferred` entirely;
strict validation rejects it even when null. Version-specific v1/v2 readers
retain the historical required tri-state field. Current writers require v4.
The explicit in-memory `migrate_contribution_document_to_v3` and
`migrate_contribution_annotation_to_v3` helpers validate the old input, return a
new validated document, and never write files. They remove only preference
metadata and refuse obsolete quantity vocabulary or records that become exact
duplicates after removal; migration is not scientific
review, Gold approval, selection publication, or authority to replace history.

An object may retain unresolved numeric or uncertainty conflicts in
`quantity_conflicts`, with the quantity, a reason, and at least two evidence
locators. Those conflicting results are deferred from `quantities`. Production
objects with conflicts must use quantity status `partial`; other validated
results remain available. Gold stores the same conflict metadata with PDF
locators. Scorecard/details v3 and score specification 3.2.0 removed
preference diagnostics and affinity, and count partial quantity delivery
separately. Earlier scorecards and their frozen semantics remain readable.

V4 adds `interval_kind` for every endpoint range, optional author-printed
`coverage`, `lower_quantile`, and `upper_quantile` with separate numeric evidence,
and `error_components` for separately named errors. `statistical_interval` preserves
an explicitly reported statistical or quantile interval when confidence or credible
semantics are unspecified. It is distinct from `ordinary_range` and does not infer
a statistical method or coverage. Simple errors and named
components are mutually exclusive. `representation` is optional and can identify
linear, base-10 logarithmic, or distance-modulus printings. Explicit v4 migration
helpers require a JSON-pointer classification for each old range and never infer
missing statistics or recover omitted values. Scoring v4.0.0 uses matching v4
Gold, production, scorecard, and private-details contracts.

Distinct raw identifier strings coexist within one object; exact strings combine
evidence. Normalized keys only match identity and detect cross-object collisions.

An explicit `prepare_save_context` action freezes clean committed or absent
private targets. Its value-free handle is returned in
`runs/gold_annotation/<run_id>/save_context.json`; the private context and receipt
chain live under `<gold-work-root>/.save-contexts/`. Context saves bind an attempt
ID, expert approval, the approved payload SHA, and the previous canonical SHA.
The validate action returns the approval payload SHA; it is not itself approval.
Receipts store approved-by, scope, time, schema, and predecessor separately from
annotation provenance. Exact intermediate bytes are retained privately. Existing
uncommitted files can be adopted only with an explicit per-paper baseline SHA
map and starting-state expert approval. Their exact original bytes, Git base,
source version and current adoption receipt are retained; no historical save
receipt is invented. Preparation cannot silently adopt them. See decision D17.

## 5. Benchmark artifacts

| Path | Role | Mutation rule |
|---|---|---|
| `benchmark/campaigns/<id>/manifest/` | Public campaign, sample, assignment, and historical hash records | Immutable after the owning builder freezes them |
| `$STELLA_GOLD_WORK_DIR/<paper_id>/draft_<expert>.json` | Private work state | Never scoring input; removed or retained only by the approved workflow |
| `$STELLA_GOLD_DIR/<paper_id>/annotation_<expert>.json` | Canonical private contribution Gold | First write follows validation and paper-level approval; a contribution revision additionally needs `supersede`, retained migration audit, an exact-current-SHA pin, and a matching private Git `HEAD` base or an explicitly approved save-context predecessor |
| `<private-gold-repo>/legacy-v6/` | Preserved original-V6 Gold | Written only by the explicit transactional supersede path; never an active fallback |
| `$STELLA_GOLD_WORK_DIR/<paper_id>/locks/` | Transient contribution-revision lock and rollback backup | Must be inside the private repository and verified by `git check-ignore`; exact backup restores a failed replacement and is removed after success |
| `benchmark/gold_selections/<selection_id>.json` | Public, value-free contribution Gold selection | Named, ordered, hash-pinned, and write-once; every paper explicitly names its selected expert |
| `runs/benchmark/<run_id>/` | Ignored current benchmark audit root | Freezes the request, appends attempts/events, and finalizes one-way |
| `runs/benchmark/<run_id>/scoring/scored_run.json` | Staged, schema-valid public scorecard payload | Written once after private hash verification; emission does not rebuild its shape |
| `benchmark/scorecards/<run_id>.json` | Public three-layer contribution scorecard plus diagnostics | Written once; aggregates, exact input hashes, and scoring-contract hashes only |
| `$STELLA_GOLD_DIR/../scoring-details/` | Private item-level comparisons | External only; never commit |

The unified `benchmark` workflow owns prepare, method freeze, execution, resume,
finalize, scoring, and scorecard emission. The `gold_annotation` workflow owns
queue, PDF draft, validation, save, and public selection. Their operations and
authority gates are declared in `workflows/operations.yaml` and
`workflows/stella_workflows.yaml`.

Selection publication accepts either one expert for the complete request or an
exact paper-to-expert map; it never infers an expert from private filenames. An
immutable contribution selection resolves its declared paper, expert,
filename, and SHA only from the active canonical path while those bytes still
match. After a controlled revision, an older selection no longer resolves;
private Git retains the old bytes for audit, but selection and scoring readers
never inspect Git history or another artifact store as a fallback. Revision
preserves the complete existing `legacy-v6` paper directory byte-for-byte,
requires the target active file to match private Git `HEAD`, locks and checks
the base SHA twice, atomically replaces the canonical with file and directory
fsync, and restores the exact transient rollback bytes if a later step fails.
It enumerates the retained paper audit before canonical writes and never cleans
that audit after replacement.

Historical candidate-era campaign runs, debug containers, releases, pricing
snapshots, supplements, scorecards, and scratch inventories under
`benchmark/campaigns/` remain readable and immutable. They are not current
execution routes, Gold fallbacks, or contribution score baselines.

## 6. Local state and Git

`runs/`, `logs/`, raw paper assets, private Gold, migration work, and private
scoring details are local or external evidence and must not enter public Git.
Cross-session plans are temporary, stay untracked, and are deleted at delivery.

| Category | Default Git behavior |
|---|---|
| Source, schemas, workflows, tests, and allowlisted permanent documentation | Commit |
| Validated paper-level canonical records permitted by repository policy | May commit |
| Campaign manifests and public scorecards | Commit only after the owning workflow writes them |
| `pages/` | Committable generated deployment snapshot |
| `runs/`, `logs/`, raw assets, temporary plans | Ignore or leave untracked |
| Expert Gold and private details | External repository only |

Never use force-add to cross these boundaries without an explicit policy change.

## 7. Three version axes

Stella has three independent identifiers:

1. **Stella release:** human-facing SemVer.
2. **Artifact schema:** a positive integer scoped to one artifact name.
3. **Benchmark campaign ID:** a frozen cohort and evaluation contract.

Models, prompts, providers, runtimes, rules, and context packers are identified
by Git state, component hashes, and method fingerprints rather than another
manual version sequence.

### Stella release

- PATCH: fixes, tests, documentation, performance work, and internal refactors
  that do not change a persisted contract or required user behavior.
- MINOR: new capability, workflow, artifact, schema, or pre-1.0 breaking
  behavior.
- MAJOR: incompatible public API, CLI, workflow, or persistence behavior after
  1.0.

Release history belongs in [`../CHANGELOG.md`](../CHANGELOG.md).

### Artifact schema

Increment an Artifact schema when fields, types, requiredness, units, ranges,
defaults, enumerations, containers, identity, or scientific meaning change.
Documentation, rendering, error text, prompt wording, and provenance-only
changes do not increment it.

Every `N -> N+1` transition must:

1. register the new model and retain required old readers;
2. make the normal writer emit N+1 only;
3. route readers through the registry;
4. provide an explicit, idempotent, atomic migration and value-free audit;
5. validate before and after migration;
6. test unknown versions, dry runs, repeats, and partial failure; and
7. regenerate contract views and [`versions.md`](versions.md).

### Benchmark campaign

A new cohort or split requires a new campaign. A changed scientific target may
reuse a cohort only with explicit approval and separate schemas, Gold
selections, method fingerprints, and scorecards. Within one target, changed
Gold protocol, scored fields, matching/aggregation semantics, contamination
controls, release rules, or evidence rules require a new target version or
campaign. Changed implementation produces a new immutable run ID. For one
frozen target, a frozen campaign accepts no new formal runs after one-way
closure.

## 8. Corrections and update triggers

Never overwrite a published scorecard. A result-neutral implementation repair
uses new scorer provenance; a result-changing defect invalidates or supersedes
the old record. Changed scoring semantics require a new target or campaign.
Current contribution scorecards bind the target Gold and AI schema references,
the score-spec version and hash, the scorer-source hash, and ordered hashes for
every selected Gold annotation and delivered AI document.

Update the owning surface only:

- workflow behavior or authority -> workflow/operation catalogs;
- artifact path, privacy, lifecycle, or version boundary -> this document;
- CLI usage -> [`guide.md`](guide.md);
- durable design decision -> [`decisions.md`](decisions.md);
- release history -> [`../CHANGELOG.md`](../CHANGELOG.md);
- benchmark status ->
  [`../benchmark/benchmark_implementation.md`](../benchmark/benchmark_implementation.md);
- scoring semantics -> [`../benchmark/SCORE_SPEC.md`](../benchmark/SCORE_SPEC.md).
