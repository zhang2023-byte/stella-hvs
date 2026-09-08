---
name: stella-gold-review
description: Prepare self-contained launch packets for Stella Gold re-review across several sessions. Use in one preparation session to freeze inputs, divide papers, and produce copy-ready batch prompts, worker templates, expert-report templates, preflight materials, and a later integration prompt. This skill prepares the handoff; it does not execute paper reviews, save Gold, or perform integration commits.
---

# Stella Gold Review Packet

Use this skill in one preparation session. Deliver the prompts and materials
the user can send to several new sessions. Those sessions work from the generated
packet and normal project contracts; they do not invoke this skill or read its
live files. Communicate and write generated user-facing materials in Chinese
unless requested otherwise.

## Preparation boundary

Prepare the handoff and stop. Do not start paper reviews, spawn A/B review workers,
create the destination sessions, write scientific drafts, save canonical Gold,
or execute Git/selection/scoring actions as part of this skill. Describe these
future actions in the packet with their actual approval boundaries. A separate
request to execute them is handled as separate work, not as another skill mode.

Reuse decisions already made by the user. Ask only for missing scope, baseline,
reviewer or access decisions that materially affect the packet. Do not invent
future user approval or make the user reconfirm already authorized preparation.

## Discover and freeze inputs

Start in the project root through the unified CLI:

```sh
conda run -n stella-env python -m stella workflow list --json
conda run -n stella-env python -m stella workflow show gold_annotation --json
conda run -n stella-env python -m stella schema show benchmark.hvs_contribution_annotation --json
```

Read root `AGENTS.md`, `benchmark/AGENTS.md`, and
[preparation.md](references/preparation.md). Use `workflow plan` and
`operation show` to prepare correct preflight and future-action instructions,
without executing a review or save. Resolve current scientific rules from their
project owners; do not duplicate or redefine them in this skill.

Bind the cohort, selected old Gold, PDF/rule/schema hashes, code and private Git
baselines, reviewer, target paths, grouping, worker settings, and private work
locations. Check only the paths, hashes and metadata needed for preparation;
scientific old/new comparison belongs to the later review sessions.

## Build a self-contained packet

Create a new local ignored packet with these deliverables:

1. A shared manifest and disjoint per-group paper lists, including source
   annotator provenance and target creation/revision expectations.
2. One complete copy-ready main-session prompt per group, with exact scope,
   verified paths, task authority, outputs and a stop at expert approval.
3. Packet-local A/B worker prompt templates and a shared execution protocol.
4. A blank Chinese paper/difference report template and recoverable state format.
5. Read-only preflight instructions or a tested helper, plus verified results
   and any unresolved access/baseline blockers.
6. A separate copy-ready final-integration prompt and its approval requirements.
7. A short index telling the user which prompt to send to each session.

Read [review.md](references/review.md) and
[integration.md](references/integration.md) as authoring references for the
future-session instructions, not commands to execute now. Adapt
[paper-report.md](assets/paper-report.md) into the packet's blank report template.
Materialize all needed procedures inside the packet. Do not merely link to this
skill, require its installation in receiving sessions, or insert
`$stella-gold-review` into their prompts. References to the pinned project
guideline/schema and packet-local files are appropriate. Skill hashes may be
recorded as preparation provenance, never as a downstream execution dependency.

Encode the agreed two-stage model: a fresh A independently reads one PDF, a
fresh B reconciles its draft with the exact old Gold, the batch parent audits
evidence/completeness and reports differences in paper context, the user approves
specific drafts, and later fresh writers and one integration owner handle only
authorized actions. Default A/B to `gpt-6-astra` / `medium` and reviewer to `will`
unless the user specifies otherwise. Group counts, sizes, dates and source
versions are packet parameters, not inherited constants from an earlier run.

## Validate and hand off

Check exact cohort coverage without overlap, model/role settings, all copied
references, output isolation, source/target pins, report/approval fields and
recovery behavior. Verify that receiving sessions need only their prompt, the
packet and normal project inputs. Keep private Gold values out of the packet;
private drafts and comparisons will be written later in external ignored paths.
Preserve the current original-cohort AI-assisted exception and separate approval
for saves, Git, selection and scoring in the generated instructions.

Return links to the index and each group prompt, summarize preflight results
and material blockers, and state that the packet is ready for handoff rather
than claiming the reviews ran. Preparation ends here.
