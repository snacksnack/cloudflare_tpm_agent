# ADR-006: Abuse and resource limits (RC1-730)

**Status:** Accepted 2026-12-03
**Context:** Cloudflare Access and Okta bound *who* can reach the deployed
demo, but an authorized caller could issue unbounded chat requests,
concurrent and unlimited daily inference calls, duplicate proposals, huge
request bodies, and pathological dates (a 2026-12-03 review probe showed
`as_of=1900-01-01` turning a ~1 ms forecast into ~65 ms of calendar
iteration, and identical proposal submissions creating two rows). RC1-730
adds explicit server-side resource limits while preserving deterministic
answers and every existing security guarantee.

## Decisions

### 1. All counters live in the Durable Object

The limits only work if every browser tab, Worker isolate, and surface
(web, curl, a future Slack adapter) hits the same counters, and the
singleton `ProgramStateDO` is already the one point of convergence. So
`src/limits.py` is a pure module over the same db adapter protocol as the
rest of the state (pytest runs the same SQL on the sqlite3 twin), and the
DO exposes three seams: the chat-rate check inside `chat_gather`, an
`inference_reserve`/`inference_release` RPC pair, and a creation-budget
limiter passed into `change_control.create_scenario`/`create_proposal`.
Because the DO executes each RPC synchronously with no awaits, every
check-and-consume is atomic by construction; multi-row writes additionally
share one `db.transaction`. UI pending state was never a control and still
is not one. Limit state deliberately survives `/api/admin/reset` (it is
not program data); the `proposal_idempotency` table, which points at
proposal rows, resets with the data.

Limits are keyed to the *verified* identity: the DO re-verifies the session
token itself (the existing second-enforcement-layer pattern) rather than
trusting a user id passed by the Worker.

### 2. Reservation before inference, lease semantics for concurrency

The Worker reserves one inference attempt in a single atomic DO operation
*before* `env.AI.run`, checking in order: per-user daily allowance, global
daily allowance, per-user concurrency, global concurrency. Daily counters
increment only when a reservation succeeds - an attempt *is* a reserved
call, so an AI error or validator rejection still counts (tokens were
billed), while a request denied before reservation does not. They are
keyed by UTC calendar day, which makes midnight UTC the reset with no
scheduled job, and they are documented as a call-count allowance, never a
dollar cap (the RC1-715 spend monitor watches dollars).

Concurrency slots are leases (`inference_slots` rows with an
`acquired_at`): the Worker releases its slot in a `finally` around the
narration call, and `reserve_inference` purges leases older than
`LIMIT_INFERENCE_SLOT_TTL_SECONDS` (default 120 s) before counting, so a
crashed Worker, a hung call, or a failed release RPC can delay capacity by
at most the TTL - never strand it. Release is idempotent, and the
reservation id is the capability to release (no session needed; the TTL is
the backstop).

Two different denial behaviors, deliberately: an exhausted **daily**
allowance degrades the answer to the labeled deterministic rendering
(HTTP 200, `model.fallback_reason` names the allowance and the midnight
UTC reset) because the user asked a legitimate question the evidence can
answer; a **rate or concurrency** denial is a 429 with `Retry-After`
because retrying momentarily is the correct client behavior and nothing
useful can be served meanwhile.

### 3. Every chat request counts

The chat-rate token bucket (capacity = burst, refill = per-minute rate) is
consumed inside the DO *before* message validation, so malformed spam,
refusals, and clarifications cost the same as answered questions - there
is no free probe path. Requests rejected even earlier (CSRF, payload
bounds, missing session) never reach the DO and never count, which is
fine: they also never reach any expensive work.

### 4. Bounds are validated where the input enters, spans where they bite

Dates and efforts are bounded in `change_control` (`_iso_date` range check
plus effort ceilings in `normalize_changes`), which every path -
chat-parsed changes, direct what-ifs, scenarios, proposals, `as_of`
everywhere - already flows through. The scheduling span is bounded in the
engine itself (`scheduler.SchedulingSpanError` when `as_of` to the
capacity horizon exceeds 3,660 days) because the engine owns the loop; the
three callers (`change_control.evaluate_changes`, `chat._schedule`,
`board.board_view`) map it to a 400. Request bodies are bounded in bytes
by streaming the body and abandoning it past the cap - before JSON
parsing, so a missing or lying `Content-Length` changes nothing (413;
undecodable or non-object JSON is a controlled 400). The admin seed route
keeps the direct parse: it is bearer-gated, operated by scripts, and
legitimately carries multi-megabyte fixtures.

### 5. Proposal idempotency: explicit key plus implicit replay

`create_proposal` accepts an optional per-actor `idempotency_key`
(recorded with a payload hash in the same transaction as the proposal):
same key + same payload replays the original (`idempotent_replay: true`);
same key + different payload is a 409, never a silent reuse. Without a
key, an identical resubmission - same actor, title, normalized change set,
and base revision, while the original is still `open` - replays instead of
creating a twin. That implicit rule is what protects retried chat
proposals (the chat path re-sends the same parsed change set at the same
revision) without any client change; once the revision moves or the
original leaves `open`, an identical payload is a genuinely new proposal
again. Replays and validation failures do not consume the creation budget;
the budget (one combined scenario+proposal pool per user) is consumed just
before the row is written.

### 6. Unsupported requests: a conservative keyword list, no classifier

"Write a poem about PC-23" resolves a real reference and becomes
model-eligible on the read path. The fix is a deterministic `unsupported`
intent checked before reference resolution, using vocabulary no supported
paraphrase uses (poem, joke, song, translate, "write code", ...);
"story", "report", "forecast" stay program vocabulary. The refusal carries
no citations, and a turn without citations never calls the model. An LLM
classifier was explicitly rejected: it would spend inference to decide
whether to spend inference, and its failure modes are unauditable. The
list will miss phrasings - that is accepted and documented, because the
rate and inference limits stay authoritative for whatever slips through.

### 7. Spike routes are local-only diagnostics

`/api/spike/*` predates the session model and invoked inference behind
Access alone. Production has no legitimate use for either route, so on any
non-local hostname they 404 exactly like an unknown API path (no probe
surface); locally they require a session, and `/api/spike/ai` draws on the
same inference allowances as chat. The explicit "local diagnostic mode" is
the hostname check itself - the same `oidc.is_local_host` rule that gates
demo login.

### 8. Outcomes are metadata, not content

Throttle/quota/fallback outcomes surface as response codes,
`model.fallback_reason`, and Worker log lines carrying the limit name and
reason enum - never prompts, credentials, or message content. LLM
Observability traces remain emitted for actual model calls only (ADR-005's
"one trace per Workers AI call, nothing otherwise" is unchanged); a
quota-denied turn makes no model call and emits no trace.

## Configuration

Defaults in `limits.DEFAULTS`, each overridable by the `LIMIT_*`
environment variable of the same name (README table): 10 chat
requests/minute/user with burst 3; 1 concurrent inference per user and 3
globally; 100 inference attempts/user/day and 300 globally (midnight UTC
reset); 5 creations/minute/user and 50/day/user combined across scenarios
and proposals; 64 KiB request bodies; 120 s slot leases. Overrides only
tighten or loosen numbers; garbage values keep the default and negatives
clamp to 0 (0 disables the limited action).

## Verification (2026-12-03), split local vs live

**Pytest (sqlite3 twin, 28 new cases in `tests/test_limits.py`):** bucket
boundaries and retry timing, per-user separation, interleaved reservations
(the DO's serialized execution model) for both concurrency caps, lease
expiry within/past the TTL, idempotent release, daily allowances counting
attempts and resetting at midnight UTC, denied reservations not consuming
allowances, the combined creation budget across both creation paths with
validation failures free, idempotency replay/conflict/actor
scoping/post-reset behavior, date-window and effort-ceiling and span
refusals on chat and change-control paths, the typed
`SchedulingSpanError`, unsupported-request refusals with real ticket keys
plus preserved paraphrases, and conversation shape caps.

**Live-local, offline config (curl + browser, tightened limits via
`LIMIT_*`):** chat 429 with `Retry-After` (header and friendly body),
browser send-error message and recovery after the window, poem refusal
rendered with the `refused` tag and no evidence, 413 for oversized bodies
with and without `Content-Length` (chunked), controlled 400s for malformed
JSON / non-object JSON / `as_of` 1900 / a 16-year span / 99,999 working
days, idempotency replay returning the same `PRP-1` / 409 on conflicting
reuse / implicit no-key replay, creation-budget 429 with `Retry-After:
60`, spike routes 401 without a session locally and 404 under a non-local
`Host` header.

**Live-local, canonical config with real Workers AI (same authorized
account and gateway as RC1-726):** a narrated turn through the reservation
path (`narrator: workers-ai`); with `LIMIT_INFERENCE_DAILY_PER_USER=1`,
the second AI-eligible turn answered HTTP 200 with the labeled
deterministic fallback and no model call; two parallel AI-eligible
requests under the default 1-per-user concurrency cap produced one
narrated 200 and one 429 (`Retry-After: 5`) live; a sequential turn
immediately after narrated again, proving the slot was released.

**Outstanding:** the deployed Worker runs pre-RC1-730 code until the next
authorized deploy, so production enforcement is implemented and
locally verified, not yet live-verified; no production load testing by
design (ticket guardrail).
