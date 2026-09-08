# Expert-approved saves and final integration

Packet-authoring reference: adapt the following into packet-local instructions
for the later receiving session. The preparation session does not execute these
steps. Receiving sessions must not need this skill or this live reference file.

## Save an approved paper

Approval must bind a concrete paper list and draft hashes (or an equivalent
unambiguous frozen version). Preserve already granted authority; do not request
the same approval again. If a draft changes afterward, obtain approval for the
new version before saving it. Saving only resolves the approved papers.

Start a fresh one-paper writer with the approved draft/hash, target reviewer,
source provenance, expected target state and explicit action authority. Discover
the current validate/save operations through the CLI. Validate first, then use
`gold.save_annotation` through `gold_annotation`; never bypass its transaction by
copying the draft into the canonical directory.

For the currently supported contribution revision, requests specify action=save,
expert, the one paper, expert_approved=true and retain_migration_work=true.
Existing targets additionally need supersede authority and their own exact
expected_current_sha256; the target must match private Git HEAD. New reviewer
targets must still be absent. Verify the live contract instead of assuming
these fields or schema versions never change.

Set private environment paths only for that group/process. Plan the request
first, then execute only its granted actions. Do not use action=open to resume
an existing draft: the current adapter writes a blank draft. Retain the A/B
artifacts and original reviewer provenance in the private ignored work area.

Check the canonical output against the approved draft using the current
canonicalizer and scientific payload, accounting for canaries and omitted empty
defaults. Record the new SHA, original target SHA or absence, save result,
approval reference and private base commit. Keep different source-reviewer files
unchanged unless their replacement was explicitly requested.

If an approved new-reviewer target already exists unexpectedly, do not treat it
as a routine create or pass the source expert's SHA as its target SHA. Inspect
the collision, establish the target's committed base and obtain any missing
revision authority. A partially completed save is reconciled from disk and the
receipt; never blindly retry a canonical write.

After a successful save, another edit to that paper may fail the current
HEAD-match gate until integration commits the first revision. Keep discussion
edits as drafts and resolve the state with the integration owner; do not make a
batch Git commit or bypass the gate. Other independent papers can continue.

## Integrate all batches

One integration owner gathers group receipts and the frozen assignment. Verify:

1. Exact authorized cohort coverage, no duplicate owners, resolved questions and
   an approval for every final version; record incomplete papers as blockers.
2. Correct A/B identities and input scopes, fixed rules/PDF/source provenance,
   current schema, reviewer attribution, parent evidence audit and complete
   annotation-to-approved-draft agreement.
3. The expected set of target paths changed: distinguish creations and revisions,
   deriving counts from this assignment. Retained annotations by other experts
   are valid parallel records, not duplicates to delete.
4. Exact private Git diff/index scope, expected source preservation, unchanged
   legacy archives, ignored work artifacts and no unexplained lock/rollback files.
   Inspect unexpected changes and preserve unrelated work; never auto-revert it.

Only when the user requests commit, stage the exact approved private paths and
make one selective integration commit. Keep public changes separate. Do not
push unless requested. Batch sessions never stage, commit, push, or publish a
selection, even after paper-level approval.

Publish a new, value-free selection only when separately authorized, with an
explicit reviewer map and the correct split/cohort. Do not overwrite an existing
selection. Old selection hashes bind old bytes; a revised active path does not
magically satisfy them. Keep historical runs and scorecards unchanged. New
benchmark runs/scoring require their own user request and frozen inputs.
