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

## API

| Route | What it answers |
|---|---|
| `GET /api/health` | component reachability |
| `GET /api/program` | seeded counts + fixture metadata |
| `GET /api/entity/{key}` | epic rollup, story facts, milestone, sprint, or team member by key (`PC-1`, `PC-23`, `march-launch`, `sprint-23`, `marcus`) |
| `GET /api/search?q=...` | fuzzy text search over stories and epics (typo-tolerant) |
| `GET /api/deps/{key}?direction=blockers\|dependents\|both&transitive=true\|false` | dependency traversal with depths and unresolved blockers |
| `GET /api/history?entity_key=&event_type=&actor=&since=&until=&limit=` | audit history, newest first |
| `POST /api/admin/seed` | replace program state (bearer token; body `{"fixture": ...}` or `{"seed": N, "reference_date": "..."}`) |
| `POST /api/admin/reset` | clear program state (bearer token) |

Spike endpoints kept from RC1-704: `/api/spike/workflow` (create,
`?id=<id>` to poll) and `/api/spike/ai` (awaiting the authorized live
check; structured 503 under the offline config).

## Tests

```sh
uv run pytest
```

## Docs

- `docs/prd.md` - product requirements
- `docs/scheduling.md` - scheduling engine conventions and worked example
- `docs/adr/` - architecture decision records
- `docs/prompt-history.md` - development prompt history (assignment requirement)
