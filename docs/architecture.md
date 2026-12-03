# Architecture

How the Program Copilot is put together, what each Cloudflare component does,
and where the assignment's four required components live. The README covers
how to run it; this document covers how it works.

## System diagram

```mermaid
flowchart TB
    subgraph Browser
        SPA["React SPA (web/)<br/>Chat · Board · Scenarios · Proposals<br/>keyed by signed-in identity"]
    end

    EDGE["Cloudflare Access (deployed hostname only, RC1-717)<br/>Okta as Zero Trust IdP · injects Cf-Access-Jwt-Assertion<br/>absent in local dev"]

    subgraph Worker["Python Worker (src/entry.py)"]
        AGATE["Access JWT check (src/access.py)<br/>every request, when CF_ACCESS_* is set<br/>edge-bypass requests refused"]
        AUTH["Auth (src/auth.py + src/oidc.py)<br/>Okta OIDC (PKCE) or local-only demo login<br/>HMAC-signed session cookie, roles checked on every route"]
        ROUTES["/api/* routes"]
        ASSETS["Workers Static Assets<br/>serves web/dist, SPA fallback"]
    end

    SPA -.->|"deployed: via Access"| EDGE
    EDGE -.-> AGATE

    subgraph DO["ProgramStateDO (SQLite-backed Durable Object)"]
        STORE["Program state (src/program_store.py)<br/>epics · stories · dependencies · milestones<br/>sprints · team · capacity"]
        CC["Change control (src/change_control.py)<br/>scenarios · proposals · append-only history<br/>state_revision counter"]
        ENGINE["Scheduling engine (src/scheduler.py + schedule_adapter.py)<br/>deterministic: forecasts, critical path, what-if diffs"]
        CHATG["Evidence gathering (src/chat.py)<br/>read-only, per-capability C1–C11"]
    end

    WF["ApplyChangesWorkflow (Cloudflare Workflows)<br/>validate → snapshot → apply<br/>one transaction, idempotent per apply_id"]

    AI["Workers AI (Llama 3.3)<br/>via AI Gateway<br/>narrates evidence only — never computes, never writes"]

    SPA -->|"fetch /api/*"| ROUTES
    SPA -->|static files| ASSETS
    ROUTES --> AUTH
    ROUTES -->|RPC| STORE
    ROUTES -->|RPC| CC
    ROUTES -->|RPC| CHATG
    CC --> ENGINE
    CHATG --> ENGINE
    ROUTES -->|"approver applies a proposal"| WF
    WF -->|RPC steps| CC
    ROUTES -->|"narration (canonical config only)"| AI
```

## Assignment component mapping

| Assignment requirement | Where it lives |
|---|---|
| **LLM** | Llama 3.3 (`@cf/meta/llama-3.3-70b-instruct-fp8-fast`) on Workers AI, routed through AI Gateway (`gateway` option on `env.AI.run`; ids are wrangler `vars`). Used only for explanation around deterministically rendered facts; every date and number the user reads is computed in code, and model text may carry neither (RC1-726). Live inference through the gateway was verified 2026-12-02 (RC1-726, evidence in ADR-001); under the offline config answers are a labeled deterministic rendering of the same evidence. |
| **Workflow / coordination** | Cloudflare Workflows: `ApplyChangesWorkflow` coordinates proposal application (validate → snapshot → apply) with retries and idempotency, mutating the Durable Object in one transaction. Durable Objects additionally serialize all state access. |
| **User input** | Chat (plus board, scenario builder, and review screens) in a React SPA served by Workers Static Assets; the chat contract is surface-agnostic so a Slack surface can POST the same body later. |
| **Memory / state** | A SQLite-backed Durable Object (`ProgramStateDO`) holds the whole program: entities, dependencies, scenarios, proposals, owner-reported remaining effort, finish constraints, an append-only history, and a monotonic `state_revision`. |

## Design rules the code enforces

- **Deterministic scheduling.** The engine (`src/scheduler.py`) is pure
  integer-minute arithmetic: resource-constrained simulation for forecasts,
  dependency-only CPM for the critical path (labeled as such — they are
  different models and the UI keeps them distinct), explicit completeness
  verdicts (`complete` / `assumption_dependent` / `incomplete` with reason
  codes). Same inputs, same output, pinned by golden tests.
- **Grounded answers.** Chat gathers evidence read-only inside the DO,
  computes everything in code, renders every critical fact (dates,
  estimates, statuses, counts) deterministically, and only then lets the
  model add surrounding explanation under the facts (RC1-726). A
  consistency filter rejects explanation containing citations outside the
  evidence or uncaveated incomplete forecasts, and model text may carry
  no dates or numbers at all; rejected explanation is dropped, leaving
  the deterministic facts, labeled in `model.narrator` with the reason.
- **Review-before-apply.** The LLM and the UI can at most *create a
  proposal* (planner role). A proposal stores the normalized change set, the
  resolved absolute mutations, the computed impact, and the `base_revision`
  it was evaluated at. Applying is approver-only, runs through the Workflow,
  and fails closed with a 409 if the state has moved (strict revision
  equality). Everything lands in the append-only history.
- **Server-side permissions, twice.** The Worker gates every route, and
  mutating DO RPCs re-verify the session and re-check the role. The UI never
  gates alone: buttons render and the server's 403/409 is shown verbatim.
- **Atomicity and isolation are separate guarantees.** The DO serializes
  access (isolation); the apply's final write runs inside a single database
  transaction (atomicity) — mutations, history events, revision bump, and
  marker commit or roll back together, proven by a failure-injection test.

## The pure-module pattern

All SQL and domain logic lives in pure Python modules (`program_store`,
`scheduler`, `schedule_adapter`, `change_control`, `chat`, `board`, `auth`)
behind a small database-adapter protocol (`exec` + `transaction`).
`src/entry.py` only wires them to the Workers runtime. pytest runs the same
SQL on a stdlib `sqlite3` twin of the DO's storage (with
`PRAGMA foreign_keys=ON`, matching the DO's behavior), so the backend suite
covers the real queries without a running Worker.

The offline config (`wrangler.offline.jsonc`) is the canonical config minus
the `ai` binding — Workers AI has no local simulator and requires an
authenticated account even in dev — and a test asserts the two configs stay
in sync.

## API surface

**Edge layer first (RC1-717):** when `CF_ACCESS_TEAM_DOMAIN` and
`CF_ACCESS_AUD` are configured (deployed only - local dev sets neither),
every request the Worker executes - every route below plus the dashboard
shell, since `run_worker_first` is on - must carry the signed JWT
Cloudflare Access injects (`Cf-Access-Jwt-Assertion`), verified in the
Worker against the team's public keys (issuer, audience, expiry, identity;
RS256 via WebCrypto). Requests that bypass the edge are refused with 403
`access_denied`; partial Access configuration refuses everything with 503
(fail closed). Non-browser clients additionally present an Access service
token at the edge (`scripts/seed.py` reads `CF_ACCESS_CLIENT_ID`/`-SECRET`).
Alternate hostnames are off in config (`workers_dev: false`,
`preview_urls: false`). Design and verification split: ADR-004.

All routes require a session except `/api/health`, `/api/auth/*`, and the
bearer-token admin routes. Sessions ride in an `HttpOnly; SameSite=Lax`
cookie (`Secure` on https) or as `Authorization: Bearer`. On top of the
SameSite cookie, every state-changing `/api/*` request must show
same-origin evidence (`auth.csrf_check`): a present `Origin` header must
match this host exactly (refusing cross-site, same-site-but-cross-origin,
and `null` senders), otherwise `Sec-Fetch-Site` must be
`same-origin`/`none`, and a cookie-authenticated request with neither
header is refused - bearer-token requests carry no ambient credential and
are exempt.

**Abuse and resource limits (RC1-730):** on top of identity, every caller
is bounded server-side by `src/limits.py`, with all counters in the
Durable Object so they hold across tabs and Worker instances: a per-user
chat-request token bucket (every chat request counts), inference
allowances reserved atomically before any `env.AI.run` (per-user/global
daily with a midnight-UTC reset, plus per-user/global concurrency leases
with a TTL so failures cannot strand slots), a combined per-user
scenario/proposal creation budget, request-body byte bounds applied before
JSON parsing (413 oversized, controlled 400 malformed), permissible
date/effort ranges with an explicit maximum scheduling span, and
server-validated proposal idempotency. Rate and concurrency denials are
429 with `Retry-After`; an exhausted daily inference allowance degrades to
the labeled deterministic rendering instead. Defaults and exact semantics:
README "Abuse and resource limits"; decisions: ADR-006.

| Route | What it answers |
|---|---|
| `GET /api/health` | live component health (RC1-714): Durable Object reachability via a stats RPC, UI served via a root-asset fetch, AI binding presence with the configured model + gateway identity, telemetry/Okta/Access configured flags (names only, never values), active auth mode; `ok` is the two live checks together |
| `GET /api/auth/mode` | which login path is active (`okta` / `demo` / `misconfigured` / `disabled`), for the login screen |
| `GET /api/auth/okta/login` · `/okta/callback` | Okta OIDC authorization-code + PKCE flow (RC1-716): login mints state/nonce/verifier into a signed short-lived cookie and redirects; the callback exchanges the code, validates the ID token against the tenant JWKS, maps Okta groups to a role, and sets the session cookie |
| `POST /api/auth/login` · `/logout` · `GET /api/auth/me` | demo session management (demo login only without Okta config, on a local host); logout clears the Worker session and, when Access is configured, returns `access_logout_url` so the UI ends the edge session too |
| `POST /api/chat` | grounded chat: `{"message", "conversation"?, "as_of"?, "page_context"?}` → answer + citations + evidence + context; rate-limited per user (429 + `Retry-After`), inference reserved before any model call |
| `GET /api/board` | program board read model: epics + stories merged with the deterministic forecast, dependency edges, milestone forecasts, critical path, capacity warnings; stamped with `as_of_date` and `state_revision` |
| `GET /api/program` | seeded counts + fixture metadata (includes `state_revision`) |
| `GET /api/entity/{key}` | epic rollup, story facts, milestone, sprint, or team member by key |
| `GET /api/search?q=...` | fuzzy text search over stories and epics (typo-tolerant) |
| `GET /api/deps/{key}?direction=blockers\|dependents\|both&transitive=true\|false` | dependency traversal with depths and unresolved blockers |
| `GET /api/history?entity_key=&event_type=&actor=&since=&until=&limit=` | audit history, newest first |
| `POST /api/whatif` | one-off scenario evaluation: `{"changes": ...}` → baseline, scenario, reproducible diff (viewer) |
| `GET·POST /api/scenarios`, `GET·PUT·DELETE /api/scenarios/{id}` | persisted what-if overlays (mutations need planner) |
| `GET /api/scenarios/{id}/evaluate` | evaluate a stored scenario against the current state |
| `GET·POST /api/proposals`, `GET /api/proposals/{id}` | proposals: exact change set + impact, bound to a `base_revision` (create needs planner); create accepts an optional `idempotency_key` - same key + payload replays the original, conflicting reuse is 409; identical open resubmissions replay without a key |
| `POST /api/proposals/{id}/apply` | approver only: starts ApplyChangesWorkflow; stale or duplicate applies get a 409 |
| `POST /api/proposals/{id}/reject` | approver only: reject with an optional note |
| `POST /api/admin/seed` · `/api/admin/reset` | replace / clear program state (bearer `ADMIN_TOKEN`, fails closed) |
| `GET /api/spike/workflow?id=` · `/api/spike/ai` | local-only diagnostics (RC1-730): on any non-local hostname both 404; locally they require a session, and `/api/spike/ai` draws on the same inference allowances as chat. `/api/spike/ai` is the designated probe for the authorized Workers AI check (passed live 2026-12-02, RC1-726; structured 503 under the offline config) |

Scenario change sets keep four kinds distinct (see `docs/scheduling.md`):
`target_date_changes`, `finish_delays`, `added_effort_minutes`, and
`remaining_overrides`.

## The chat contract

`POST /api/chat` answers the PRD's C1–C11 questions. Intent routing,
reference resolution (explicit keys, fuzzy text, follow-ups with a
confidence margin), and the change-phrase parser are deterministic code; the
parser *clarifies* ambiguous wording ("PC-23 takes another week") instead of
coercing it into one of the four change kinds. Responses carry `answer`,
`citations` (bounded to the evidence, so the model cannot mint a reference),
the `evidence` payload the UI renders as authoritative facts, and a
`context` object stamped with the `state_revision` the evidence was computed
at. Clients echo prior turns back verbatim as
`conversation: [{"role", "content", "context"}]`; the echoed context is
revalidated server-side as untrusted input. A surface may also send
`page_context: {"view", "entity"}` naming what it has on screen (RC1-720);
the entity is revalidated against the store and consulted only as the
lowest-precedence reference source - explicit keys, named records,
confident fuzzy matches, and conversational context all outrank it, an
ambiguous message still clarifies, and page context never carries a change
set. "Propose that change" binds to
the revision the change was evaluated at — if the program has moved, the
copilot asks for a fresh what-if instead of proposing against changed state.
Direct edit requests ("mark PC-23 done") are refused or redirected into the
what-if/proposal flow. Empty evidence yields a refusal, not a guess.

Every response's `model` object carries a `request_id` (RC1-714): the same
opaque id is a tag on the turn's LLM Observability trace, so a visible
answer and its telemetry correlate in both directions.

## Observability (RC1-714)

After each Workers AI call - and only then; deterministic-only turns emit
nothing - the Worker builds one LLM Observability trace (a `workflow` root
for the chat turn, one `llm` child for the narration call) and posts it to
the Datadog intake from `ctx.waitUntil`, after the response has gone out,
under `ml_app:program-copilot`. The payload is **metadata-only by
construction** (`src/telemetry.py`, pure, pytest-covered): opaque ids,
enums from fixed sets, span timings, token counts from the Workers AI
usage response, and an estimated cost derived from the published unit
prices. The builder has no parameter that could carry the user's message,
the evidence, the prompt, the model's text, a cookie, or an exception
message, and `validate()` refuses any payload holding a key, tag, or
value outside the allowlist - nothing is sent that has not passed it.

Outcomes are a three-value enum on the trace: `narrated`,
`fallback_ai_error` (the call raised; the deterministic facts answered
alone), and `fallback_validator_rejected` (the call succeeded - tokens
were billed, so usage still rides - but the explanation was dropped).
Trace-level tags always include `version:` (the intake silently drops a
root span's metrics without it) and carry the run-level results, because
span search does not reliably surface a root span's own tags.

Telemetry is decoration, never load-bearing: without `DD_API_KEY` nothing
is posted, the emission call is wrapped so no failure can fail the chat
turn, and an intake 500 or an unreachable intake leaves only a log line
naming the status or exception type. Decisions and verification split:
ADR-005.

The assets reading this emission live in the central platform repo
(RC1-715, 2026-12-03): dashboard `wgr-zwn-pd4`, spend + fallback-by-
outcome monitors, a 99%/30d availability SLO over both synthetics'
monitors, a catalog entity, and two synthetics against
copilot.hihelloreid.com (both live and passing since 2026-12-03). Thresholds and SLO semantics:
tpm-automation-platform `docs/delivery/program-copilot-datadog.md`.

## End-to-end flow by curl

The README's walkthrough uses the UI; the same loop is scriptable. Login
responses set an HttpOnly cookie and also echo the signed token for
`Authorization: Bearer`:

```sh
PLANNER=$(curl -s -X POST localhost:8787/api/auth/login \
  -H 'Content-Type: application/json' -d '{"user": "demo-planner"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
APPROVER=$(curl -s -X POST localhost:8787/api/auth/login \
  -H 'Content-Type: application/json' -d '{"user": "demo-approver"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')

# planner: evaluate, persist, propose
curl -s -X POST localhost:8787/api/whatif -H "Authorization: Bearer $PLANNER" \
  -H 'Content-Type: application/json' \
  -d '{"changes": {"finish_delays": {"PC-23": {"working_days": 10}}}}'
curl -s -X POST localhost:8787/api/scenarios -H "Authorization: Bearer $PLANNER" \
  -H 'Content-Type: application/json' \
  -d '{"name": "PC-23 slips", "changes": {"finish_delays": {"PC-23": {"working_days": 10}}}}'
curl -s -X POST localhost:8787/api/proposals -H "Authorization: Bearer $PLANNER" \
  -H 'Content-Type: application/json' -d '{"title": "Accept the slip", "scenario_id": "SCN-1"}'

# approver: apply (a viewer or planner attempting this gets a 403)
curl -s -X POST localhost:8787/api/proposals/PRP-1/apply -H "Authorization: Bearer $APPROVER"
curl -s localhost:8787/api/proposals/PRP-1 -H "Authorization: Bearer $APPROVER"   # → applied
curl -s 'localhost:8787/api/history?limit=10' -H "Authorization: Bearer $APPROVER"
```

## Related documents

- `docs/prd.md` — product requirements and capability list (C1–C11)
- `docs/scheduling.md` — scheduling conventions and an executable worked example
- `docs/ui-decisions.md` — shared visual foundations and status vocabulary
- `docs/adr/001-python-on-workers.md` — Python-on-Workers decision, spike evidence, live and production checks, per-component TypeScript fallbacks
- `docs/adr/002-change-control.md` — scenarios, proposals, apply pipeline, roles
- `docs/adr/003-okta-oidc.md` — Okta OIDC identity source, demo-mode switch, cookie and CSRF model
- `docs/adr/004-cloudflare-access.md` — Cloudflare Access edge layer, in-Worker Access JWT check, bypass hardening, configuration as code
- `docs/adr/005-observability-emission.md` — health endpoint, metadata-only LLM Observability emission, failure isolation, verification split
- `docs/adr/006-abuse-limits.md` — server-side abuse and resource limits: rate/concurrency/daily allowances, payload and scheduling bounds, proposal idempotency, spike-route restrictions
- `docs/prompt-history.md` — development prompt history (assignment requirement)
