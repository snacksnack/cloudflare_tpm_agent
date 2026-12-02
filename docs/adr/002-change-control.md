# ADR-002: Change control - scenarios, proposals, apply pipeline, roles

**Status:** Accepted (RC1-707, 2026-12-02)

## Context

PRD C5/C6: what-if scheduling must produce reproducible diffs, and every
change to program state must flow through a reviewed proposal - no silent
edits, with the LLM never writing state. The store (RC1-705) and the
deterministic engine (RC1-706) already exist; this story adds the layer
between them and wires it to sessions, roles, and ApplyChangesWorkflow.

## Decisions

### Proposals bind an exact change set to a source revision

A proposal stores four things at creation time: the normalized change set
(the engine's change kinds kept distinct - target-date changes, reported
finish delays, added effort, remaining-effort overrides), the computed
impact diff, the **resolved mutation list**, and the **base_revision**.

- The store keeps a monotonically increasing `state_revision` in `meta`
  (seed sets 1; every applied proposal bumps it). Apply requires strict
  equality with `base_revision`: the impact shown to the approver was
  computed against exactly that state, so any intervening change makes the
  proposal **stale**, with a 409 naming both revisions. Conservative by
  design: we re-propose rather than guess that two changes commute.
- Relative inputs are resolved to absolutes at creation: a
  `working_days: 5` finish delay becomes a concrete `not_before` date
  (baseline forecast + 5 working days); added effort records old -> new
  estimate and remaining values. The apply step re-checks every recorded
  old value against the live row (defense in depth for edits that bypassed
  the revision counter) and executes only absolute writes.

### Applying a "reported finish delay" persists a finish constraint

The three change kinds must survive application, not just evaluation.
Target changes write `stories.due_date` / `milestones.target_date`;
remaining overrides write `remaining_reports` (the RC1-706 table, now
audited); added effort writes the estimate plus the remaining report. A
reported finish delay had no stored counterpart, so RC1-707 adds
`finish_constraints` (story, not_before, reported_by, reported_on): the
persisted form of the engine's `finish_not_before` input, which the adapter
now reads. An empty table reproduces RC1-706 behavior exactly.

### Atomicity and isolation are separate guarantees, provided separately

ApplyChangesWorkflow (validate -> snapshot -> apply) provides durability,
retries, and observable staging - but the correctness guarantees live in the
Durable Object, and they are two distinct things:

- **Isolation**: `apply_finish` runs in one synchronous RPC with no awaits
  and re-checks every precondition first, so no concurrent request
  interleaves with an apply or observes one in progress.
- **Atomicity**: a synchronous call alone does not roll back earlier SQL
  statements when a later one throws (the live FK incident below proved it:
  the first mutation's writes survived the second's failure). The write set
  - mutations, their history events, the revision bump, the applied marker,
  and the `proposal_applied` audit event - therefore shares one transaction
  through the db adapter protocol's `transaction(fn)`: `storage.
  transactionSync` in the DO, BEGIN/COMMIT/ROLLBACK semantics in the
  sqlite3 test twin. A failure mid-apply leaves exactly the pre-apply
  state. The other multi-statement write pairs (proposal creation,
  rejection, stale marking) use the same wrapper.

`apply_finish` is idempotent per `apply_id` (minted at approval): a Workflow
retry or a duplicate instance replays into a recorded-result return, never a
second application.

Verification split: rollback-on-failure is covered by a failure-injection
test on the sqlite twin (an exception after the first write leaves all
state unchanged, and the retry then applies exactly once); the
`transactionSync` seam itself - a Python callable through the FFI, commit on
success, typed exceptions preserved - is verified live under the offline
config (create, apply, and stale-marking paths). Rollback inside the real
DO rests on Cloudflare's documented transactionSync contract; we do not
re-prove the database engine. The stale/precondition re-check remains as
detection, a second, independent layer - not a substitute for atomicity.

Audit attribution: every event records the stable authenticated actor id
(the session's `uid`: a demo user today, the Okta subject after RC1-716),
which is deliberately not constrained to `team(id)` - reporters and
approvers need not be members of the scheduled team.

### Sessions and roles: enforced in the Worker and again in the DO

HMAC-SHA256-signed session tokens (secret `SESSION_SECRET`, fails closed),
issued by a clearly-flagged demo login with three seeded users, one per
role; viewer < planner < approver, ranked. Every route is gated in the
Worker; every mutating DO RPC takes the raw token and re-verifies signature,
expiry, and role before acting - the UI never gates alone. RC1-716 swaps the
identity source for Okta OIDC (demo login auto-disabled) and keeps this
session substrate.

## Found live: the DO's SQLite enforces foreign keys

The first live apply failed with `SQLITE_CONSTRAINT_FOREIGNKEY`:
`remaining_reports.reported_by REFERENCES team(id)` rejected the approving
app user (not a team member). Stdlib sqlite3 leaves foreign keys off by
default, so pytest never saw it. Three changes:

1. Test adapters now run `PRAGMA foreign_keys = ON` - the test twin stays
   honest with the runtime.
2. `reported_by` is deliberately unconstrained (fixture reports carry team
   ids, applied proposals carry app users); `ensure_schema` rebuilds
   pre-RC1-707 tables that still carry the FK.
3. Scenario deletion clears `proposals.scenario_id` pointers first.

The incident also demonstrated the recovery path end to end: the partial
first attempt was caught by the precondition re-check, the proposal was
marked stale rather than half-applied silently, and the audit trail recorded
why.

## Alternatives considered

- **Per-field optimistic concurrency instead of a global revision**: finer
  grained (independent proposals would not stale each other) but the impact
  diff is computed over the whole program - capacity is shared - so a
  disjoint-looking change can still invalidate the numbers the approver saw.
  Global strict equality is the honest contract; the from-value check stays
  as the second layer.
- **Executing mutations from the scenario changes at apply time**: rejected;
  re-resolving relative deltas against moved state would apply something the
  approver never reviewed. Hence the resolved mutation list.
- **Trusting the Worker's role check from inside the DO**: rejected; the DO
  re-verifies the signed token so a bug in (or bypass of) the Worker gate
  cannot mutate state (PRD: "in the Worker and again in the Durable
  Object").
