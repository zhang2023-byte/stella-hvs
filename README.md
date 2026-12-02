# Stella

> [!IMPORTANT]
> **Development has ended.** Stella HVS was an early experiment in building a hypervelocity-star catalog from the literature.
> For the current catalog and its source code, see [hvs-catalog](https://github.com/zhang2023-byte/hvs-catalog).
> To build a literature catalog for another research domain, see the [build-domain-catalog skill](https://github.com/zhang2023-byte/my-skills/tree/main/skills/build-domain-catalog).

Stella was an autonomous agent for hypervelocity-star (HVS) research. It turned
information scattered across papers, tables, and external catalogs into a
traceable, reproducible, and maintainable object-level catalog.

Historical snapshot: [Stella HVS Catalog](https://zhang2023-byte.github.io/stella-hvs/).
This snapshot covers post-Gaia DR3 HVS literature from January 2022
through April 2026.

## Why Stella exists

Questions such as “How many hypervelocity stars have been discovered?” or
“How fast are they moving?” sound simple, but the answers depend on papers,
selection criteria, Galactic-potential models, and tables maintained in many
different places. A manually maintained catalog is difficult to keep current.
Stella organizes literature retrieval, structured review, paper/object
contribution extraction, object timelines, physical checks, and website
publication into auditable workflows.

## Quick start

```bash
conda env create -f environment.yml
conda activate stella-env
cp .env.example .env
```

See [`docs/guide.md`](docs/guide.md) for installation details, credentials, and
common local operations.

Stella's primary interface is natural language. Ask an agent working in this
repository to perform requests such as:

```text
Fetch HVS literature for 2026-03.
Review the structured data assets for 2402.10714.
Extract HVS contributions from 2402.10714.
Rebuild the object-level HVS catalog.
Calculate catalog dynamics.
Build the local catalog website.
Open the expert gold-annotation form for 1902.05061.
```

The agent first reads [`AGENTS.md`](AGENTS.md), selects a workflow through
[`workflows/stella_workflows.yaml`](workflows/stella_workflows.yaml), and
resolves its operations from [`workflows/operations.yaml`](workflows/operations.yaml)
through the unified CLI. There is no per-workflow definition directory and no
duplicate Markdown workflow manual.

## Data flow

```text
fetch literature
  -> review paper data assets
  -> extract internal tables
  -> extract HVS contributions
  -> build contribution indexes and object timelines
  -> calculate dynamics (explicit human-approved inputs)
  -> build the contribution web catalog
```

Each step writes machine-readable data first, then generates Markdown, indexes,
or HTML. If a generated view is wrong, fix its canonical record or renderer
instead of editing the generated file.

## Four reading routes

| Question | Start here |
|---|---|
| How do I install, run, preview, or recover? | [`docs/guide.md`](docs/guide.md) |
| Where is data stored, who may change it, and when do versions change? | [`docs/data-contract.md`](docs/data-contract.md) |
| Why does Stella exist and where is it going? | [`docs/vision.md`](docs/vision.md) |
| How is the benchmark organized and where are its contracts? | [`benchmark/README.md`](benchmark/README.md) |

Open these files only when their narrower subject is needed:

- [`docs/decisions.md`](docs/decisions.md): durable design decisions that still
  affect the current system.
- [`docs/versions.md`](docs/versions.md): the current version table generated
  from code.
- [`CHANGELOG.md`](CHANGELOG.md): release history.
- [`benchmark/GUIDELINE.md`](benchmark/GUIDELINE.md): expert gold-annotation
  protocol.
- [`benchmark/SCORE_SPEC.md`](benchmark/SCORE_SPEC.md): normative L0/L1/L2 scoring contract.
- [`benchmark/benchmark_implementation.md`](benchmark/benchmark_implementation.md):
  current implementation status, known problems, and next gate.

## Development and verification

```bash
conda run -n stella-env python -m unittest discover tests
conda run -n stella-env python -m stella schema check --json
```

Versions, schemas, workflows, and generated views each have one source of
truth. See [`AGENTS.md`](AGENTS.md) and
[`docs/data-contract.md`](docs/data-contract.md) for maintenance boundaries.

## License

MIT — see [LICENSE](LICENSE).
