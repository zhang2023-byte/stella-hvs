# Run or resume one batch

Packet-authoring reference: adapt the following into packet-local instructions
for the later receiving session. The preparation session does not execute these
steps. Receiving sessions must not need this skill or this live reference file.

Read the batch's pinned manifest and current project contract. On first launch,
check its assigned source/target hashes and private work path. On resume, use
paper state and receipts: already-saved papers should match their saved hashes,
not the original pre-review target hash. Do not restart those papers blindly.
Changed source hashes for unsaved papers require reconciliation before review.

## Dispatch narrow A/B tasks

Start fresh one-paper A workers using the configured model/effort and no parent
conversation history. Supply only the PDF, current guideline, blank annotation
template and generated schema, target reviewer, guideline provenance, own Agent
identity, and private output path. Do not tell A which objects old Gold contains,
what a previous audit found, or how the model performed. Avoid broad repository
or memory searches in either worker; project/system instructions still apply.

A must examine the full paper's scientific scope: roster, group definitions,
tables, figures, footnotes, epochs and appendices. PDF-derived text is an aid;
render and inspect relevant pages for table binding, typography or figure-only
evidence. Require a complete draft, page/section coverage report and input-path
list. Mark unreadable or unchecked material explicitly rather than guessing.
Use current project rules for conflicts, exclusion evidence and numerical forms.

Freeze A's draft and evidence report before starting a fresh B for that paper.
B receives only those artifacts, the same PDF/rules, and the exact selected old
annotation/source metadata. Verify SHA before reading/copying the old annotation
to the paper's private baseline snapshot. Recheck each disagreement in the PDF;
neither A nor old Gold wins by default. B also checks for omissions common to
both. Do not read extraction output, scoring, prior audit answers or other papers.

If A reads old Gold or another forbidden scientific input, record the incident
and quarantine its artifacts for audit. Invalidate all dependent B drafts,
parent-review decisions and approvals, even when their bytes have not changed.
Start a new clean A and then a new B; obtain fresh review and approval bound to
the new artifacts before saving. If dependent Gold was already saved, notify the
expert/integration owner and require a controlled, approved correction; do not
automatically overwrite or roll back the canonical file.

The existing migration process metadata requires both worker identities in final
drafts. A leaves reconciliation fields empty. If needed, the parent may insert
an explicit pending-stage marker into an in-memory copy for structural probing;
never persist it or treat it as completion. B records its actual identity/model.
Keep source annotator, selection, commit/SHA and PDF/rule provenance in the
supported process-note field and private audit record. Do not invent schema fields
or copy historical Agent names as if they performed the current review.

## Audit and report

Require B's full integrated draft, structured differences and a Chinese paper
report using [the report template](../assets/paper-report.md). Match records by
paper-visible object identity and scientific result, not array positions.
Separate mechanical schema changes from new-rule effects, old annotation errors,
A errors, evidence-only edits and unresolved interpretations. For each substantive
change explain the paper's context, PDF evidence, applicable rule, old/new result,
and consequence. A deleted object also affects its quantities; make that explicit.

The parent checks artifact hashes, schema/identity, source alignment, evidence
locations, all consequential changes, and coverage. Inspect key PDF evidence and
sample unchanged records; record what was checked. Structural validation alone
does not establish scientific quality. Return a flawed result for a bounded new
same-paper task; do not silently edit away uncertainties. Escalate a repeated
unchanged blocker after one corrective retry rather than loop indefinitely.

For cross-paper policy ambiguities, collect alternatives and affected paper IDs
for one human decision. Continue independent work, then propagate the decision
to affected groups through their parents. Do not let each batch change rules or
silently choose a different scientific convention.

## Persist ownership and recoverable state

Keep one private paper directory with the A draft, coverage report, exact source
snapshot, integrated draft, machine-readable differences, Chinese report and
review-state file. Use the current operation's expected filenames for its draft
and retained migration artifacts. Preserve revision copies before replacing the
working draft; only one writer may own it at a time.

Record paper/stage, active Agent ID, model/effort, input/output SHA, parent audit,
unresolved questions, human approval (paper list and draft SHA), and save receipt.
Useful states are pending, A_running, A_done, B_running, draft_ready,
parent_reviewed, questions_pending, approved, saved and blocked. These belong in
sidecars, not the strict scientific schema. Final Agent messages announce file
paths/hashes; the parent verifies disk artifacts before marking completion.

Replenish a completed slot with a fresh task, honoring the runtime cap. Retire
the finished context rather than assigning it another paper. Never dispatch two
workers for the same paper/stage, and do not start B until A has ended. Preserve
partial outputs after interruption and check task liveness before retrying.

Finish with one group report sorted consistently by paper title/ID, full draft
links and hashes, changes explained in context, coverage limits and questions.
Do not count blocked papers as complete. Await explicit approval of identifiable
versions; one message may approve a whole listed batch. Approval cannot be
inferred from silence or from approval of the general workflow design.
