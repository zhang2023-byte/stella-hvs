# Benchmark Implementation Status

This page records only current implementation state, decision-relevant
evidence, open risks, and the next gate. Scoring semantics belong in
[`SCORE_SPEC.md`](SCORE_SPEC.md), Gold review in
[`GUIDELINE.md`](GUIDELINE.md), lifecycle values in
`src/stella/schema_registry.py`, and executable procedures in the workflow and
operation catalogs.

Current v3 extraction and Gold values omit paper preference metadata and retain
unresolved quantity conflicts separately. Existing Gold-v2 annotations and
selections remain historical records; no v3 Gold review, selection publication,
or formal scoring is implied by this code upgrade.

## Current state

Stella 0.11.3 exposes the contribution-first benchmark through the unified
`benchmark` and `gold_annotation` workflows. `hvs-extraction-v6` remains the
active `evaluation_ready` campaign and supplies the fixed 50-paper order and
10/40 split. Candidate-era artifacts and scorecards are read-only history;
contribution evaluation uses its own schema, Gold selection, run provenance,
and scorecard.

The three explicit profiles preserve that split: `dev10` is development,
`test40` is held-out evaluation, and separately authorized `full50` is a
complete-cohort regression profile. Selection publication accepts an exact
paper-to-expert map so mixed-expert cohorts never rely on filename inference.

Benchmark extraction now freezes one provider-specific execution policy.
TokenDance retains ten paper workers, up to fifty quantity-candidate workers
per paper, and an exact workspace-shared 400 RPM rolling limit with 429-driven
downshift. The separate `deepseek_official` route schedules all fifty `full50`
papers together, keeps up to fifty quantity workers per paper, and shares
account-level in-flight leases capped below the published model limits: 2,400
for `deepseek-v4-flash` and 450 for `deepseek-v4-pro`. Quantity failures are
isolated and resume at candidate granularity; deterministic roster order and
successful candidate bytes are preserved.

The current contribution contract is `literature_hvs_contributions` v3 with
grouped multivalue quantities; v1/v2 remain readable history. The approved rule
profile now requires an explicit
Galactic-unbound anchor, classifies contributions from the current paper's
sample-entry path, preserves paper-local identifiers, and uses concise
scientific exclusions. Narrow peer review has been removed. Unambiguous stable
integer ranges use a transient `range_groups` submission that program code
expands into ordinary one-object contributions; neither canonical production
nor Gold persists the group.

All 50 original-V6 papers now have expert-approved contribution Gold v2 in the
private repository, committed as `35d8377`. The historical write-once v2 selections
bind those hashes as `contribution-dev-primary-v3`,
`contribution-test-primary-v1`, and `contribution-full-primary-v1`.
There is no trusted current contribution performance result yet.

The completed re-review preserved the batch authority boundary: Batch sessions
never stage, commit, push, or publish selections. A separate integration owner
performed the cohort audit and created one selective private commit.

## Decision-relevant evidence

- The historical quantity-v2 rules, schemas, compatibility readers, and scoring
  target checks are preserved in Git commit `191d1ac`.
- At that boundary, the complete offline suite passed 833 tests, generated
  schema/rule views had zero drift, and both v1 schemas remained unchanged.
- The integrated 50-paper audit found one current-schema active JSON per paper,
  valid canaries, lint-clean content, exact retained-draft semantic agreement,
  complete PDF coverage, and retained ignored migration audit material.
- The first contribution dev10 attempt does not establish model quality: its
  first run had an HTTP 401 transport failure, while later diagnostics exposed
  stage/canonical validation and partial-delivery defects.
- Candidate-era V6 scores measure a different scientific target and are not a
  baseline for contribution-first L1 or L2.
- The first-party DeepSeek route and its CNY peak/off-peak snapshot are
  implemented and offline-tested. An explicitly authorized one-request Flash
  probe returned HTTP 400 because thinking mode rejects a named `tool_choice`;
  the bounded diagnostic probe then passed with stream, reasoning, usage, and
  the typed tool call after the named choice was removed. No paper, Gold,
  scoring, or benchmark run was involved.
- The official Tool Calls guide supports unforced tools in thinking mode.
  JSON Output remains non-default because it constrains JSON syntax rather than
  the Stella schema and may return empty content; strict tools require the
  separate Beta endpoint. Provider modes never auto-fallback within a run.

## Open risks

- Rule changes can improve apparent alignment by changing both extractor and
  Gold. Paper-level expert review must therefore remain independent and
  PDF-grounded.
- A formal score is meaningful only when the run freezes the current v3 rules
  and extraction schema, reaches one-way finalization, and binds a new
  same-split Gold-v4 selection in exact campaign order.
- Contribution selections are active-only. Any future Gold revision requires a
  new named selection before scoring; older selections are not runtime
  fallbacks.

## Next gate

1. Keep benchmark execution, one-way finalization, formal scoring, and any
   scorecard publication behind their separate authorities.
