# Stella HVS Extraction Benchmark

This directory contains the public contracts and hash-only records used to
evaluate Stella's HVS extraction workflows. Private expert-approved gold,
item-level comparisons, run archives, and rendered gold reports do not belong
in this repository.

Current v3 extraction and Gold values omit paper preference metadata and retain
unresolved quantity conflicts separately. Existing Gold-v2 annotations and
selections remain historical records; no v3 Gold review, selection publication,
or formal scoring is implied by this code upgrade.

## Boundaries

- The fixed benchmark has 50 papers: 10 exposed development papers and a
  40-paper complement. The paper order and split are inherited unchanged by
  `hvs-extraction-v6` from V5.
- `hvs-extraction-v6` supplies the approved fixed 50-paper benchmark cohort.
  V1-V5 and `hvs-extraction-scratch-legacy` are read-only history.
- Historical candidate-era results and current contribution results reuse the
  cohort but remain separate targets, distinguished by schema, frozen method,
  named Gold selection, and scorecard.
- Formal contribution evaluation reports only L0 delivery, L1
  contribution-object identification, and L2 quantity completeness/accuracy.
  Contribution type and paper-boundness claim agreement remain diagnostics.
  Evidence is required but not scored as wording, and usage/cost remain
  operational metadata.
- Public scorecards contain aggregate counts, rates, and hashes only. Expert
  annotations and row-level comparisons remain in the private gold repository.
- Multiple experts may annotate the same paper independently. Formal scoring
  requires a public, value-free, write-once named profile under
  `benchmark/gold_selections/` that selects one annotator per paper; it never
  falls back to another expert.
- A separate public assignment profile reserves primary and optional parallel
  expert work before annotation. Drafts record actual work in progress and are
  not reservation markers.
- The contribution-first v3 contract is the current target. The existing
  50-paper annotations use Gold v2. New formal scoring requires expert-approved
  Gold v3 and a matching write-once split selection; production extractor output
  is forbidden Gold input.
- `dev10` is the exposed development split, `test40` is the held-out split, and
  separately authorized `full50` is a complete-cohort regression profile, not
  an unseen-generalization claim.
- Their historical Gold-v2 selections are `contribution-dev-primary-v3`,
  `contribution-test-primary-v1`, and `contribution-full-primary-v1`.

## Provider routes

- Historical and current TokenDance methods retain their existing provider
  selectors (`deepseek`, `bigmodel`, or `alibaba`), shared gateway credential,
  ten-paper scheduling, and rolling RPM limiter.
- First-party DeepSeek is a distinct frozen provider named
  `deepseek_official`. It uses `https://api.deepseek.com`, reads only
  `DEEPSEEK_API_KEY`, accepts the stable `deepseek-v4-flash` and
  `deepseek-v4-pro` model ids, and never sends TokenDance's `provider.only`
  request field. Thinking-mode tool submission is typed but unforced: a live
  Flash probe confirmed that the official endpoint rejects a named
  `tool_choice`, while returning the requested tool call when it is omitted.
  This follows the official thinking-mode Tool Calls pattern. JSON Output is
  not an automatic fallback: it guarantees valid JSON syntax rather than the
  contribution schema, and the provider documents possible empty content.
  Strict tool schemas require the separate Beta endpoint and are not mixed
  into this stable route.
- A first-party priced run binds
  `deepseek-official-2026-08-31-v4-peakvalley-v1`. Provider/model, pricing
  snapshot, and provider-specific execution policy are part of the new run
  fingerprint; existing runs are never resumed across routes.
- `full50` still requires `full50_explicitly_authorized: true`. Extraction does
  not read Gold; Gold access and scoring remain separate authorities.

## Route map

| Question | Owner |
|---|---|
| Current implementation, known problems, and next gate | [`benchmark_implementation.md`](benchmark_implementation.md) |
| L0/L1/L2 scoring decisions shown to users | [`SCORE_SPEC.md`](SCORE_SPEC.md) |
| Contribution scientific rules and gold protocols | [`GUIDELINE.md`](GUIDELINE.md) |
| Original-50 contribution Gold migration and revision | `gold_annotation` workflow, validate/save actions |
| One expert's annotation queue | `gold_annotation` workflow, queue action |
| Immutable expert selection | `gold_annotation` workflow, selection action |
| Agent isolation and campaign rules | [`AGENTS.md`](AGENTS.md) |
| Artifact ownership, privacy, and lifecycle | [`../docs/data-contract.md`](../docs/data-contract.md) |
| Durable engineering decisions | [`../docs/decisions.md`](../docs/decisions.md) |
| Exact executable workflows | [`../workflows/stella_workflows.yaml`](../workflows/stella_workflows.yaml) |

Campaign manifests, immutable public scorecards, and legacy archives live
under [`campaigns/`](campaigns/). Current schema and campaign lifecycle values
come only from [`../src/stella/schema_registry.py`](../src/stella/schema_registry.py).
