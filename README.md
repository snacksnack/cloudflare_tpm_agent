# Program Copilot

A conversational program copilot built on Cloudflare: ask about epics, stories,
dates, estimates, and dependencies; explore scheduling what-ifs; and review
every proposed change before it applies. Built for Cloudflare's optional Senior
TPM assignment.

- **Backend:** Python Worker (Pyodide) - see `docs/adr/001-python-on-workers.md`
- **State:** SQLite-backed Durable Object
- **Coordination:** Cloudflare Workflows (Python)
- **LLM:** Llama 3.3 on Workers AI, routed through AI Gateway
- **Frontend:** React + TypeScript (Vite), served by Workers Static Assets

## Run locally

Prerequisites: [uv](https://docs.astral.sh/uv/) and Node 20+.

```sh
# Frontend (the Worker serves web/dist as static assets)
cd web && npm install && npm run build && cd ..

# Backend - without a Cloudflare account (Durable Object + Workflow, no AI):
uv run pywrangler dev --config wrangler.offline.jsonc

# Backend - with an authenticated Cloudflare account (adds Workers AI):
uv run pywrangler dev
```

Then open http://localhost:8787.

## Seed the program data

Fixtures are deterministic (fixed seed + explicit reference date: repeated
generation is byte-identical; the SHA-256 digest is stored with the data and
verified by tests). Admin routes are protected by a bearer token; create
`.dev.vars` (gitignored) with one before starting the dev server:

```sh
echo 'ADMIN_TOKEN=pick-a-local-token' > .dev.vars
echo 'SESSION_SECRET=pick-a-local-secret' >> .dev.vars
uv run pywrangler dev --config wrangler.offline.jsonc

# In another terminal: generate locally and POST to the Worker
ADMIN_TOKEN=pick-a-local-token uv run python scripts/seed.py
# Clear everything: ADMIN_TOKEN=... uv run python scripts/seed.py --reset
```

`python src/program_fixtures.py` prints the fixture JSON (`--digest` for its
SHA-256); generation is separate from storage, so the same fixture dict can
later feed a `jira-create` sink (see `src/fixture_sinks.py`). Seeding also
writes a second deterministic fixture - owner-reported remaining effort
(`src/remaining_fixtures.py`, its own digest) - which the scheduling engine
uses for forecasts; see `docs/scheduling.md`.

## Sign in (demo users)

Every API route below except `/api/health` requires a session. Demo login is
clearly flagged and will be auto-disabled once Okta OIDC (RC1-716) is
configured; the three seeded users map one-to-one onto the roles:

```sh
curl -s -X POST localhost:8787/api/auth/login \
  -H 'Content-Type: application/json' -d '{"user": "demo-planner"}'
# demo-viewer | demo-planner | demo-approver
```

The response sets an HttpOnly `session` cookie and echoes the signed token,
which curl can send as `Authorization: Bearer <token>`. Roles are ranked
(approver > planner > viewer) and enforced in the Worker **and again inside
the Durable Object** on every mutating call; the UI never gates alone.

## Web UI

The SPA at http://localhost:8787 (`web/`, built into `web/dist` and served by
Workers Static Assets with SPA fallback; `/api/*` runs worker-first) is a
four-tab workspace - **Chat**, **Board**, **Scenarios**, **Proposals** -
keyed by the signed-in identity, so no tab's state (transcript, board cache,
builder rows, proposal selection) survives a logout or session expiry into
another user's session.

The chat tab is a view over `POST /api/chat`:

- **Login as a seeded demo user** - the demo roster is display-only; the
  server decides every permission, and the UI just renders refusals and
  errors it returns.
- **Clickable citations** - bracketed record ids in an answer become links
  only when the backend listed them in `citations` (which it bounds to the
  evidence), so the model cannot mint a clickable reference. Clicking one
  opens the record (`GET /api/entity/{key}`) in the evidence panel.
- **Evidence panel** - renders each answer's `evidence` payload: the
  authoritative, deterministically computed facts, displayed separately from
  the narrated prose.
- **Honest labeling** - demo mode is banner-flagged, and every answer carries
  its narrator: `Workers AI · <model>` or `deterministic rendering - no
  model`, with the fallback reason shown when model output was rejected.
- **Conversation echo** - prior turns go back verbatim (including each
  response's `context` with its `state_revision`), so follow-ups and
  "propose that change" stay revision-bound server-side. Clarification
  options render as buttons whose click sends the documented phrasing for
  that option.

`cd web && npm run dev` serves a hot-reloading copy on :5173 proxying `/api`
to :8787; `npm test` runs the vitest unit tests for the pure helpers.

The board and review tabs (RC1-710) close the change-control loop in the
browser:

- **Board** (`GET /api/board`) - epics with their stories, status, dates,
  and dependency indicators (blocker/dependent counts, unresolved blockers
  highlighted), each story merged with the deterministic forecast. Forecast
  honesty carries through: incomplete forecasts say why (reason codes),
  assumption-dependent dates name their assumptions, milestones without a
  full forecast show the known-work finish only as a labeled lower bound,
  and capacity warnings and the dependency-only critical path (with its
  stated assumption) render alongside. A recent-activity feed shows the
  audit history.
- **Scenarios** - a builder over the four change kinds, evaluated via
  `POST /api/whatif` or `GET /api/scenarios/{id}/evaluate`. The comparison
  view shows milestone movement, critical-path movement (stories entering or
  leaving), and per-story movement with calendar-day deltas - not just field
  changes - plus engine notes, and says so explicitly when a change is
  absorbed. An evaluated change set can be saved as a scenario or raised as
  a proposal (server-enforced planner role).
- **Proposals** - the review screen: requested changes, the exact resolved
  mutations the apply will execute (absolute old -> new values), the stored
  impact diff with critical-path membership, and the proposal's audit
  history. Approve & apply starts the ApplyChangesWorkflow and polls to the
  terminal state; reject takes a note. An open proposal whose `base_revision`
  no longer matches the live state is flagged before the click, and the
  server's stale rejection (409) is rendered verbatim with the proposal
  flipping to `stale`. Role checks are never client-side: the buttons always
  render, and a planner clicking apply sees the server's 403.

## API

| Route | What it answers |
|---|---|
| `GET /api/health` | component reachability |
| `POST /api/auth/login` · `/logout` · `GET /api/auth/me` | demo session management |
| `POST /api/chat` | grounded chat (RC1-708): `{"message", "conversation"?, "as_of"?}` -> answer + citations + evidence; see below |
| `GET /api/board` | program board read model (RC1-710): epics + stories merged with the deterministic forecast, dependency edges, milestone forecasts, critical path, capacity warnings; stamped with `as_of_date` and `state_revision` |
| `GET /api/program` | seeded counts + fixture metadata (includes `state_revision`) |
| `GET /api/entity/{key}` | epic rollup, story facts, milestone, sprint, or team member by key (`PC-1`, `PC-23`, `march-launch`, `sprint-23`, `marcus`) |
| `GET /api/search?q=...` | fuzzy text search over stories and epics (typo-tolerant) |
| `GET /api/deps/{key}?direction=blockers\|dependents\|both&transitive=true\|false` | dependency traversal with depths and unresolved blockers |
| `GET /api/history?entity_key=&event_type=&actor=&since=&until=&limit=` | audit history, newest first |
| `POST /api/whatif` | one-off scenario evaluation: `{"changes": ...}` -> baseline, scenario, reproducible diff, stamped with `state_revision` (viewer) |
| `GET·POST /api/scenarios`, `GET·PUT·DELETE /api/scenarios/{id}` | persisted what-if overlays (create/update/delete need planner) |
| `GET /api/scenarios/{id}/evaluate` | evaluate a stored scenario against the current state |
| `GET·POST /api/proposals`, `GET /api/proposals/{id}` | proposals: exact change set + computed impact, bound to a `base_revision` (create needs planner) |
| `POST /api/proposals/{id}/apply` | approver only: starts ApplyChangesWorkflow (validate -> snapshot -> apply + audit); stale or duplicate applies get a 409 |
| `POST /api/proposals/{id}/reject` | approver only: reject with an optional note |
| `POST /api/admin/seed` | replace program state (bearer token; body `{"fixture": ...}` or `{"seed": N, "reference_date": "..."}`) |
| `POST /api/admin/reset` | clear program state (bearer token) |

Scenario change sets keep four kinds distinct (see `docs/scheduling.md`):
`target_date_changes`, `finish_delays`, `added_effort_minutes`, and
`remaining_overrides`. Example end-to-end flow:

```sh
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
curl -s localhost:8787/api/proposals/PRP-1 -H "Authorization: Bearer $APPROVER"   # -> applied
curl -s 'localhost:8787/api/history?since=2026-12-02' -H "Authorization: Bearer $APPROVER"
```

Spike endpoints kept from RC1-704: `/api/spike/workflow?id=<id>` (poll a
workflow instance) and `/api/spike/ai` (awaiting the authorized live check;
structured 503 under the offline config).

## Grounded chat (RC1-708)

`POST /api/chat` answers the PRD's C1-C11 questions grounded in the store:
intent routing, reference resolution (explicit keys, fuzzy text, follow-ups),
and every date/number are deterministic code; Llama 3.3 on Workers AI, routed
through AI Gateway (`LLAMA_MODEL` / `AI_GATEWAY_ID` vars in `wrangler.jsonc`),
only narrates from the returned evidence, citing record ids. Citation
validity alone is not factual grounding, so narration also passes a
**consistency filter** against the evidence: a cited id must exist in it,
every ISO date and standalone number stated must appear in it (no model
arithmetic, no reformatted dates), and an incomplete or lower-bound forecast
must be caveated; anything else is discarded for a deterministic rendering of
the same evidence. The filter bounds which facts can be stated, not whose
they are - it would not catch one record's valid date attributed to another
(a pinned test documents this) - which is why the structured evidence rides
alongside every answer for the UI's deterministic evidence panel; binding
claims to specific record fields is the recorded next step if narration
misattribution is ever observed. Under the
offline config that rendering answers directly, labeled in `model.narrator`.
Empty evidence yields a refusal; direct edit requests ("mark PC-23 done")
are refused or redirected to the what-if/proposal flow; and ambiguous
schedule changes ("PC-23 takes another week") come back as a clarification
keeping finish delays, added effort, target-date moves, and remaining-effort
overrides distinct.

```sh
curl -s -X POST localhost:8787/api/chat -H "Authorization: Bearer $VIEWER" \
  -H 'Content-Type: application/json' \
  -d '{"message": "If PC-23 slips a week, what moves?"}'
```

The response carries `answer`, `citations`, the `evidence` payload (for the
UI's evidence panel), and a `context` object; clients echo prior turns back
as `conversation: [{"role", "content", "context"}]` to enable follow-ups
("what depends on it?", "apply that change"). The contract has no web-session
assumptions, so the deferred Slack surface can POST the same body. The model
never writes state: the only write a chat turn can trigger is proposal
creation (planner role, checked in the Worker and the Durable Object),
performed from a change set parsed and validated before the model runs;
applying stays on the approver-only proposal route. "Apply that change"
references the exact change set last evaluated: the echoed context is
re-normalized server-side and must carry the state revision it was evaluated
at - if the program has moved since, the copilot asks for a fresh what-if
instead of proposing against changed state.

## Tests

```sh
uv run pytest        # backend (pure Python modules + SQL twin of the DO)
cd web && npm test   # frontend pure helpers (citation parsing, option routing)
```

## Docs

- `docs/prd.md` - product requirements
- `docs/scheduling.md` - scheduling engine conventions and worked example
- `docs/adr/` - architecture decision records
- `docs/prompt-history.md` - development prompt history (assignment requirement)
