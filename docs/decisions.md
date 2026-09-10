# Durable Stella Decisions

This document contains only decisions that govern the current system. Git,
`CHANGELOG.md`, immutable campaign artifacts, and public scorecards preserve
superseded implementation history.

## D1. Product workflows, operations, schemas, and rules have distinct owners

`workflows/stella_workflows.yaml` owns the three public product workflows:
`literature_pipeline`, `gold_annotation`, and `benchmark`.
`workflows/operations.yaml` owns internal operation metadata. Cardinality is
request data; there are no separate one-paper and batch workflows.

`src/stella/schema_registry.py` owns the Stella release, artifact versions,
lifecycle, and the active benchmark campaign. Pydantic models own structural
schemas. `contracts/hvs-contributions/rules/*.yaml` owns the contribution
science rules and profile. `python -m stella schema generate` rebuilds JSON
Schema, version, and rule-profile views; generated content is never edited by
hand.

## D2. Authority is explicit and fails closed

Planning is the default and performs no external calls or canonical writes.
`--execute` grants no network, LLM, private-Gold, scoring, supersede, or
publication authority. Each grant is explicit and limited to the operation
that declares it.

Runs live under `runs/<workflow_id>/<run_id>/`, freeze their normalized request,
append events and attempts, preserve partial results, retry only unfinished or
network-failed work, and finalize one-way. A changed method, rule, prompt,
provider, budget, or implementation uses a new run ID and provenance.

## D3. Gold, production extraction, and scoring are isolated

Gold lives in the external private repository selected by `STELLA_GOLD_DIR`.
The PDF is its normative scientific evidence. Production extraction reads only
paper-local archived inputs and may not read Gold, scorecards, scoring details,
or prior run output. Scoring is a separately authorized private-Gold operation;
public scorecards contain aggregates and hashes only.

The original 50-paper contribution migration is the only AI-assisted Gold
exception. It uses a fresh PDF-only preannotation, a separate reconciliation
against the selected legacy annotation, and paper-level expert approval.
Legacy content is an omission signal, never truth or evidence. Production
extractor output remains forbidden in both contexts.

## D4. The scientific unit is one current-paper/object contribution

`literature_hvs_contributions` v2 and
`benchmark.hvs_contribution_annotation` v2 share the scientific shape while
using different evidence locators; their v1 forms remain readable history. A
contribution needs a paper-supported
Galactic-unbound or escaping anchor and substantive current-paper object work.
HVS and hypervelocity terminology varies across papers, so its label alone is
not an anchor. It qualifies only when the supplied paper explicitly defines
the class as Galactic-unbound or escaping and clearly applies that definition
to the object or identifiable group. Runaway, high-velocity, sample, mechanism,
or numerical labels remain insufficient proxies.

`candidates_found` follows entry through the current paper's reproducible
search, selection, or analysis workflow. `follow_up` follows preselection by a
historical Galactic-unbound claim plus substantive current-paper work; it stays
included when the current paper reports `bound` or `not_assessed`.

`paper_boundness.status` records the current paper's own synthesis as
`unbound`, `possibly_unbound`, `bound`, `no_overall_conclusion`, or
`not_assessed`. No model or annotator chooses a threshold, derives a
complementary probability, or selects a Galactic model to create the anchor or
status.

## D5. Identity is paper-local, with one deterministic range exception

Canonical production and Gold identity is one unordered list of paper-visible
`{value, evidence}` identifiers. It has no preferred identifier, external alias,
or model-completed Gaia prefix. Display names and Gaia recognition are
downstream deterministic facets, not serialized scientific fields.

For an unambiguous stable-prefix integer notation, the model submits one
transient `range_groups` item and program code performs strict, capped,
fail-closed expansion. The parser preserves zero padding, accepts common
printed and TeX dashes, and rejects unsupported syntax, duplicates, and
case-insensitive collisions. Canonical production and Gold materialize ordinary
one-object contributions; neither schema persists `range_groups`. A
non-enumerable remainder produces one reviewed exclusion.

## D6. Quantities are grouped reported-value multisets

Each current contribution may contain the fixed eighteen structured quantities.
The retired v1-only
`derived_kinematics.galactocentric_tangential_velocity` path is unstructured.
One
quantity appears at most once and holds a non-empty unordered `values` list.
Conditional, adopted prior, comparison, alternative, and explicitly superseded
values remain eligible only when each value independently satisfies that
quantity's definition. Exact duplicate scientific records may be removed;
array order and display ordinals carry no meaning. A condition records a
reported assumption but cannot make an ineligible value eligible.

Passing a selection, query, quality-control, or sample-entry threshold does not
turn that threshold into an object-attributed reported value. Such thresholds
are not propagated merely because an object passed the workflow. A threshold is
eligible only when the paper separately reports or adopts it as a scientific
object-level result, bound, or constraint for the object or explicitly defined
group.

Numeric text, coordinate format, uncertainty or limit shape, condition,
`paper_preferred`, `source`, evidence, and `source_note` preserve the paper's
representation. No writer converts units, calculates missing values, derives a
probability complement, propagates an unreported result, synthesizes a radius
or speed, averages results, or creates cross-quantity scenarios.

Observed phase-space quantities are observer-centred at a reported epoch;
distance is heliocentric, proper motions are equatorial components, and radial
velocity is heliocentric or barycentric rather than LSR/GSR. Galactocentric
positions and velocities represent the current, integration-t=0, or stated
reference-epoch state. `galactocentric_radius` is the three-dimensional
spherical radius. `tangential_velocity` is the heliocentric sky-plane speed
magnitude, while `galactic_rest_frame_velocity` is a three-dimensional total
speed magnitude in the Galactic or Galactocentric rest frame. Orbit-event and
other-time values, cylindrical radii or velocities, and other material results
outside the vocabulary belong in `contribution_summary`.

Production evidence uses part-labelled TeX/ECSV locators with manuscript text
authoritative for meaning. Gold uses PDF evidence that collectively supports
the printed components. This representation difference does not change the
shared scientific value.

## D7. The original V6 cohort is reused as a distinct contribution benchmark

The fixed 50-paper order and 10/40 split from `hvs-extraction-v6` are the
approved contribution benchmark cohort. Candidate-era and contribution-era
scores are different scientific targets even when they reuse papers. They use
different schemas, Gold selections, method fingerprints, and scorecards and
are never compared as one metric or described as unseen generalization.

All 50 papers have expert-approved contribution Gold v2 after PDF-grounded
quantity-boundary re-review and one selective private commit. The current
write-once selections bind those exact active hashes as
`contribution-dev-primary-v3`, `contribution-test-primary-v1`, and
`contribution-full-primary-v1`.

## D8. Gold selection is explicit and write-once

Multiple experts may retain independent annotations for one paper. Assignment
records intended work but is not scoring input. Formal scoring requires a
named, public, value-free selection that binds exactly one expert annotation
hash per paper in campaign order; it never chooses by filename or falls back to
another expert.

Contribution Gold is one active JSON document per expert and paper. An
original-V6 same-expert migration requires explicit supersede authority, a
clean preservation ref, frozen legacy hashes, and transactional archive/restore
behavior. A later contribution correction is a separate branch of the same
save operation: it requires paper-level approval, supersede authority, an exact
active SHA, retention of the paper migration audit, and an active canonical
that matches private Git `HEAD`. Audit enumeration fails before rollback-backup
or canonical writes, and no audit cleanup follows replacement. It acquires a
verified ignored paper lock, writes an ignored transient backup, checks for
drift again, and atomically replaces or restores the canonical bytes. A
successful transaction removes the backup; private Git provides durable
history. `legacy-v6` is unchanged by this branch.

Contribution selections are active-only and resolve only when their exact SHA
matches the current canonical; they never select another expert, Git revision,
or fallback value. Candidate-era manifests and legacy archives are not
rewritten or used as scoring fallbacks. Transaction-only wording changes do not
alter the scientific rule version recorded in existing annotations. This
decision defines capability; selection publication remains a separate
human-authorized transaction after every future Gold revision.

Selection publication accepts either one expert shared by the complete paper
list or an exact paper-to-expert map. The map must cover the ordered paper list
without omissions or extras; the publisher never infers an expert from private
filenames. Benchmark profiles preserve the scientific split: `dev10` is
development, `test40` is the held-out evaluation split, and separately
authorized `full50` is a complete-cohort regression profile rather than a
held-out performance claim.

Original-50 read-only paper review and approved revision may operate on
disjoint paper paths, but the same paper is never assigned twice. Batch
sessions never stage, commit, push, or publish selections. After every batch is
complete, one new integration owner audits the exact 50-paper changed path set,
validates the complete cohort, and owns the single selective private commit and
any later selection publication.

## D9. Contribution scores remain layered

Formal contribution reporting has exactly three quality layers: L0 delivery,
L1 contribution-object identification, and L2 quantity completeness/accuracy.
Delivery is part of L0 and is not emitted as a separate score. Contribution
type, the current paper's boundness claim, preference, provenance, summary
presence, and evidence presence remain diagnostics or audits. They remain in
the contribution contract but are not physical-object quality layers.

Unmatched Gold objects and values remain visible as `gold_only`; L1 misses
propagate into L2, and matched-pair agreement never substitutes for end-to-end
coverage. Cost is operational metadata. There is no composite score or
automatic pass/fail verdict. New contribution scorecards and private scoring
details use v2; immutable v1 artifacts remain readable and are never rewritten.
The writable v2 scorecard has one strict top-level wire shape. Each score binds
the target schemas, score-spec version and hash, scorer-source hash, and exact
selected-Gold and delivered-AI input hashes. Missing documents and delivered but
schema-invalid documents are disjoint L0 outcomes; format validity is measured
over delivered documents. Summary/evidence diagnostics expose aggregate
presence counts and rates only.

## D10. Documentation has fixed owners

`README.md` routes human readers; `docs/guide.md` owns CLI usage;
`docs/data-contract.md` owns artifact paths, privacy, lifecycle, and versioning;
`docs/vision.md` is non-normative product direction; `benchmark/README.md`
routes benchmark contracts; `benchmark/GUIDELINE.md` is the expert Gold
protocol; `benchmark/SCORE_SPEC.md` owns current contribution scoring; and
`benchmark/benchmark_implementation.md` owns current status, risks, and the
next gate.

Release history belongs in `CHANGELOG.md`. Generated views are regenerated from
their owners. Cross-session plans are temporary, stay untracked, and are
deleted when their delivery is complete.

## D11. Dynamics never silently selects scientific inputs

Contribution timelines are evidence views, not authoritative global boundness
states or input-selection policy. Dynamics requires an explicit
`hvs_dynamics.input_selection` snapshot with a rationale, source-file hash, and
fingerprints plus numeric snapshots for every consumed quantity. Missing or
stale selection fails closed; order, uncertainty, preference, or boundness
never silently selects an input.

## D12. Benchmark extraction freezes provider-specific hierarchical concurrency

The benchmark execution contract separates TokenDance from first-party
DeepSeek while remaining profile-independent within each route. TokenDance
retains at most ten concurrent papers and fifty frozen quantity candidates per
paper. All TokenDance paper workers, quantity workers, and simultaneous runs in
the workspace share one exact cross-process rolling window capped at 400
request starts per minute against the documented 500 RPM gateway limit.
Provider HTTP 429 responses reduce that shared ceiling through 320, 240, and
160 RPM; each clean 60-second window restores one step. `Retry-After` is
authoritative when it is longer than the local retry delay.

The distinct `deepseek_official` route may schedule all fifty papers together,
with up to fifty quantity workers per paper. Because the first-party service
limits concurrent in-flight requests at account scope rather than request
starts per minute, all simultaneous Stella runs share expiring SQLite leases.
The frozen published limits are 2,500 for `deepseek-v4-flash` and 500 for
`deepseek-v4-pro`; Stella targets 2,400 and 450 respectively. A method using
both official models takes the lower target. The dedicated route uses only
`DEEPSEEK_API_KEY`; secrets are never frozen or persisted.

The paper roster remains the stable quantity-work manifest. Parallel results
are assembled in roster order, one candidate failure does not cancel siblings,
and resume retries only retryable failed candidates. Previously successful
candidate bytes remain unchanged; replaced failure records are retained as
append-only attempt artifacts. The complete execution policy is frozen into
the benchmark method and fingerprint, cannot be overridden by a hidden worker
environment variable, and any later policy change requires a new run id.

## D13. Scientific representations define contribution-value matching

Contribution scoring constructs bipartite edges only between values with the
same exact/lower-limit/upper-limit/range shape and the same linear,
logarithmic, or distance-modulus scale. Decimal and sexagesimal coordinates and
probability fraction/percent spellings retain their explicit bridges.
Incompatible representations remain one `gold_only` plus one `ai_only`; a
wrong value within a compatible representation remains a paired mismatch.
Scoring v3.1 records this semantic change, while immutable earlier scorecards
retain their original contract.

Extraction keeps every distinct scientific result, not every print location.
Exact scientific duplicates from TeX and converted ECSV may collapse
deterministically, but rounding-level restatements require the paper-semantic
rule and never use a numeric-closeness heuristic. Distinct source, method or
model, condition, epoch, or representation remains distinct. A
local evidence correction may be projected onto its allowed subtree when the
rest of the original valid payload can be restored without changing keys,
list membership, or scientific object order.

## D14. Resume eligibility follows failure authority

Only provider-transport failures are resumable quantity failures. Scientific
evidence rejection, correction drift, malformed submission after the bounded
format ladder, and input-contract failures are terminal partial delivery: they
must remain visible under their real failure class and must not be relabeled as
network failures merely to permit another request. When a model repeats
unparseable JSON during bounded correction, the final allowed round requests a
fresh schema-grounded submission without replaying the malformed arguments.

## D15. Ordered contribution decisions and preference-free v3 values

The contribution profile retains 26 stable rule IDs, with eight ordered
sections declared in `contracts/hvs-contributions/rules/profiles.yaml`:
evidence policy, identity/scope, Galactic-unbound anchors, inclusion/type,
current-paper boundness, quantity eligibility, numerical records, and final
evidence/completeness checks. The same renderer serves the guideline and
stage-filtered prompts; both section order and text enter the rule fingerprint.
`hvs.contrib.paper_preferred` is retired without reassigning its ID. Its removal
is the only rule-ID deletion; the four approved boundary clarifications remain
under `candidates_found`, `substantive_object_work`, `group_level_values`, and
`grouped_multivalue`.

A current-search object remains eligible when the authors explicitly retain
conditional Galactic unboundness in their final discussion despite favoring a
bound explanation. Historical preselection and substantive work still define
follow-up independently of the new boundness conclusion. Actual fitting,
statistical tests, or physical analysis using existing object data qualifies as
substantive work without a new per-object value. Selection membership alone
does not propagate an entry threshold; a separately reported scientific
object/group result or constraint may be retained.

Canonical contribution and Gold v3 values retain conditions, provenance and
evidence, and reject `paper_preferred`, including null. Source attribution and
explicit analysis input selection remain separate responsibilities. Current
scoring uses scorecard/details v3 and specification 3.2.0, without preference
diagnostics or preference-based pairing. Historical schemas and artifacts stay
readable under their original versions; migration is an explicit validated
in-memory transformation, never a historical rewrite or scientific Gold review.
New formal scoring requires an approved v3 Gold selection.

Unresolved conflicting printings of one scientific result go into
`quantity_conflicts` with a reason and at least two evidence locations. The
conflicted result is withheld from numerical values; supported sibling results
remain deliverable. Such an object and its paper are partial, not complete or
a successful empty result. L0 counts partial objects separately; L2 uses only
delivered numerical values. Ordinary rounding restatements and independently
reported conditional results keep their existing distinct treatment.

Bounded evidence repair shares the format-recovery request budget and retains
the drift guard. A unique order-preserving alignment may project allowed
deletions while restoring unrelated drift. Failed requests retain validated
subtrees only as internal audit diagnostics. Positive row binding is enforced
for ECSV through exact identity or explicit manuscript mapping; general prose
binding remains deferred until object and legitimate group scopes can be
represented reliably.

## D16. Project skill for repeated Gold review coordination

The repository-scoped
[stella-gold-review skill](../.agents/skills/stella-gold-review/SKILL.md)
prepares self-contained launch packets in one session for later parallel reviews,
expert approval, controlled saves, and final integration through the existing
`gold_annotation` workflow. Receiving sessions use their generated prompts and
packet-local materials without invoking the skill. The skill itself stops after
preparation; it does not perform reviews, saves, or commits. It does not own
scientific rules or expand the original-cohort AI-assisted exception.
Each review packet binds current inputs and assignments; paper lists,
schema versions, reviewer identities, and target creation/revision counts are
resolved for that packet rather than inherited from an earlier run. Source
annotator provenance and current reviewer responsibility remain distinct.

## D17. Original printings, statistical intervals, and controlled draft lifecycle

Gold and production contribution v4 preserve distinct original identifier
strings within one object. Exactly identical strings share evidence; normalized
keys remain internal identity indexes and detect collisions across objects.
They never rewrite the original spelling.

The quantity vocabulary stays unchanged. Printed interval endpoints use the
existing range fields with explicit ordinary-range, prior-support, confidence,
credible, or neutral statistical-interval semantics. `statistical_interval`
records an explicitly reported statistical or quantile interval whose confidence
or credible interpretation is unspecified; it does not infer a method or coverage. Independently printed coverage and quantiles retain
their numeric representation and evidence. Named uncertainty components retain
their separate symmetric or asymmetric errors. Extraction does not calculate
offsets, coverage, combined errors, or new physical values. A small optional
representation marker distinguishes linear, base-10 logarithmic, and distance
modulus printings; condition remains short free text. V4 scoring compares this
additional structure, with v4 output contracts and specification 4.0.0.
Historical v1-v3 documents, schemas, and frozen scoring semantics stay readable.
Explicit in-memory migration requires a classification for each old interval;
schema migration cannot recover unstructured or previously omitted science.

For an eligible object, parallax includes author-printed astrometry, inference,
prediction, and object-specific analysis conditions or prior features, with
their method and use explained. Calibration offsets and generic entry thresholds
are not stellar parallax results. Population extrema, typical values, and
distribution spans are not copied to individual stars. The roster rules use
sample-entry chronology, actual object analysis, explicit adoption of historical
claims, and the author's conclusion strength. A future orbital event alone does
not supply a current/reference-state Galactic-unbound anchor. Numerical conflicts
are not dismissed by an invented scientific-impact tolerance.

Opening a draft preserves existing bytes and refuses corrupt or misidentified
files. Stage A has independent private work-validation views, including explicit
empty reconciliation identities. A completed Stage A is not final Gold.

Sequential saves use an explicit private save context under gold_annotation.
The context fixes the Git baseline and target identities. Every save binds fresh
paper-level approval, the approved normalized payload hash, and the exact previous
canonical hash (or a verified absent target). Transaction-owned receipts and exact
intermediate bytes remain in ignored private work storage. A prior receipt proves
lineage, not approval of the next draft. Prepared crashes require explicit recovery;
committed retries return the original receipt. Stable annotation provenance stays
separate from these changing approval records. Historical process notes must be
reviewed explicitly; no keyword deletion or invented reconciliation is allowed.

A pre-existing uncommitted canonical without a trusted receipt cannot be adopted
automatically into this chain. Explicit baseline adoption requires the exact current SHA and paper-level
approval of that starting state. It records the adoption time, original Git
blob or absence, source schema, and exact preserved bytes. It creates no
historical save receipt and does not approve a later changed annotation. Context creation does not commit, publish a selection, score,
or approve a scientific payload. Intermediate receipts and bytes are retained
without automatic cleanup.

## Ordered contribution roster diagnostics

The ordered roster method is explicitly selected through the frozen
`ordered_roster` policy. A manuscript-only inventory precedes structured decisions;
source coverage and declared scientific facts are checked before projection into
the existing contribution document. The deterministic layer verifies consistency
and evidence coordinates, not scientific truth. One targeted review may resolve
conflicts; unresolved decisions preserve attempts and block downstream quantities.
Each stage has its own frozen bounded request ledger. Method configuration v2 and
roster-final v2 retain historical readers; scientific contribution v4 is unchanged.

The literature workflow owns `contribution_output=run_only` and
`contribution_stop_after=roster` diagnostics. These requests select only the
contributions phase, freeze their output mode and stopping point, and validate
artifacts inside their reserved run directory. They never publish canonical
literature, create a formal score, or imply Full50 authorization. The ordinary
canonical/quantities path remains the default. Ordered-method acceptance requires
fresh repeated extraction and source-based adjudication; diagnostic success is
not evidence of unseen generalization.

## Compact parallel contribution decisions

Method configuration v3 adds `inventory_then_batches` under `ordered_roster`.
It replaces the seven-fact submission and scientific review with independent
compact decisions over a fixed inventory. Discovery uses one source identifier
per object; alias collection happens in its decision batch. Accepted inventory
IDs are immutable. Discovery identity collisions use the existing bounded repair
before numbering, and assembled aliases are checked across batches.
Each request sees the complete source,
rules and inventory; assigned IDs occur at the end of the shared prompt prefix.
Batch size, worker count and each batch's correction/transport budgets are frozen.
Workers share the existing provider-account limiter. Results merge in inventory
order regardless of completion order; failed batches preserve successful siblings
but prevent downstream quantities. No semantic review or paper-specific recovery
is performed. Generic schema, identity, membership and evidence checks remain.
The previous diagnostic's three procedural rule reinforcements are removed;
the underlying scientific criteria are unchanged.

The batch plan records a finite physical-request ceiling derived from inventory
size and the per-stage budgets. An accepted deterministic compressed range remains
one indivisible decision item and is expanded by the existing finalizer. Completing
the inventory is not a claim of manuscript completeness. Scientific omissions and
unstable classifications remain evaluation findings. V1/V2 method configurations
retain their original serialization and fingerprint semantics.

Method configuration v4 optionally uses `field_corrections` for evidence repairs.
The program assigns replacement keys to validator-selected fields; the model
cannot choose write paths. Replacements are merged and the complete submission
is validated again within the existing shared request budget. Before inventory
numbering, a flagged item may be replaced by zero or more independently evidenced
items. Unflagged members remain intact. A uniquely cited original spelling can be
restored across one-character typographic dash/space variants; ambiguous or
non-equivalent identities still fail validation. Scientific inclusion and the
unresolved-roster blocking policy are unchanged. V1-V3 fingerprints omit the new
configuration field when reading archived payloads.

Literal zero-argument name macros are resolved only from a unique ungrouped
preamble definition and a cited later invocation in the same manuscript file.
The original literal spelling and definition location are retained. Parameterized,
semantic, redefined or ambiguous macros are not inferred. Quantity submission
optionality follows the existing scientific v4 model: null coordinate format is
valid outside RA/Dec. Context submissions retain source locators without an
additional model-supplied excerpt. Addressed list-member repairs may delete an unsupported member; complete
schema, identity and evidence validation still runs after merging.

## 2026-09-10: Temporary DeepSeek v4.1 Flash benchmark route

The exact `deepseek-v4.1-flash-expires-on-0910` route uses the existing official
endpoint and unforced typed tools. Both benchmark and literature transports
cap this model at 20 shared in-flight requests even under historical defaults.
The bounded execution profile uses 10 paper workers and 2 quantity workers per
paper; the SQLite account limiter also covers concurrent roster batches.
Historical execution-policy values remain valid. The new immutable price
snapshot records the user-supplied notice effective at 2026-09-10 12:00 +08:00:
per million tokens, off-peak uncached input/cache hit/output cost CNY 1/0.02/4,
and peak rates are twice those values. Existing weekday peak windows are
retained explicitly as an assumption. This route is temporary; availability
and request compatibility must be checked before each new experiment.
