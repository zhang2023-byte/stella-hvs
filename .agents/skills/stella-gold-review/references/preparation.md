# Prepare an immutable review packet

This reference is for the single packet-preparation session. All later review,
writer and integration behavior must be emitted as instructions for receiving
sessions, not performed during preparation.

Resolve the project root and configured private store from the environment;
never copy a historical machine path from an example. Check private access
without exposing environment secrets. A writable public checkout does not imply
write permission for the external work directory.

## Bind the run inputs

Infer already agreed settings; ask only for missing decisions that materially
change scope. Record:

- Cohort IDs and policy eligibility; source selection ID/path/SHA and each
  selected annotator/file/SHA. For a re-review use the approved prior contribution
  annotation, not candidate-era migration notes or whichever filename sorts last.
- Rules/guideline/schema versions and SHA, scientific profile fingerprint, code
  snapshot, and the review skill/reference hashes. Resolve versions live instead
  of fixing v3 or a historical commit inside a reusable packet generator.
- PDF paths and SHA; metadata such as page counts may help balance work.
- Private Git baseline commit, exact source hashes, reviewer identity, target
  paths, and expected target hashes or explicit absence.
- Requested group count/capacity, worker model/effort, maximum active workers,
  private group work roots and the authorized phase/actions.

Validate the selected files against their exact selection and committed base.
Do not silently choose a different expert or Git fallback if active input drifts.
When a historical baseline is specifically requested, resolve its provenance
explicitly before dispatch, within the currently supported project contract.

Reviewer reassignment is not a source-file rename: preserve the original expert
file, inspect the new reviewer's target, and distinguish creation from revision.
If that target exists, pin its own hash and committed state independently of
the source hash. Do not assume prior counts of new versus existing targets.

## Allocate and emit

Use the requested grouping. For the usual original Full50 review, five groups
of ten is a useful default. If the cohort is different, derive valid group
sizes instead of forcing this shape. Balance by paper-only metadata if useful;
do not expose Gold counts or AI failure diagnostics to independent A workers.
Verify group union equals the authorized cohort and intersections are empty.

Write a new, uniquely named local packet under an ignored run path with:

- A manifest containing the bindings above, per-group/per-paper assignments,
  target save mode, and explicit not-started state.
- One self-contained launch prompt per group: exact paper IDs, entrypoint paths,
  A/B roles and model, privacy boundaries, output directory, permission scope,
  parent audit, and the stop at expert approval.
- Packet-local A/B prompt templates, execution/recovery procedures, a blank
  report template and state/approval format.
- A separate final-integration launch prompt, to be used after batch completion
  and the relevant user authorization.
- Read-only preflight instructions or a tested helper, preflight results, and
  a short index with links to every copy-ready prompt.

Materialize the required procedures and blank templates into the packet in
the user's language. Adapt them for the receiving roles and resolve their links;
do not give receiving sessions the authoring skill as an execution dependency.
Their prompts must not invoke this skill or request its references from the
live skill directory. Record source-skill hashes for provenance if useful.
An ignored packet is local and does not travel with a Git commit/worktree;
use verified absolute links in launch prompts. Never copy an old run's hard-coded papers, reviewer counts, dates, or
Gold values into a new packet.

Validate that all references resolve, requested groups have their exact sizes,
all original papers appear once, model settings are explicit, and every group
can read its pinned inputs. Record access not tested separately from access
verified. Code/rule/skill drift must be classified and explicitly rebound in a
new packet; do not weaken old preflight checks to make a changed checkout pass.

## Configure isolation before launch

Give each group its own ignored directory inside the private repository; set
STELLA_GOLD_WORK_DIR per process without changing the shared .env. Keep public
code read-only. A group-local exclusive ownership marker prevents duplicate
sessions; record its owner and verify liveness before handling a stale marker.
Different groups should not concurrently append to one shared status file.

State the desired scientific baseline in the launch prompt. Older guideline
wording about the initial V6 migration does not by itself choose the baseline
for a later contribution re-review; record the user-approved scope explicitly.

## Acceptance of the handoff

Inspect each prompt as a new session with no conversation history and no access
to this skill. It must identify its paper list and packet, explain the task and
read/write scope, define A/B scheduling and parent audit, specify the exact report
and approval stop, and point to packet-local worker/recovery materials. The
integration prompt must identify all group receipts and the exact audit/commit
boundaries without asking that session to load this skill.

Deliver all prompts together, not just a suggestion to invoke a skill later.
Stop after preparation. Missing private write access can be a clearly recorded
launch blocker; do not relocate private output to the public repo to hide it.
