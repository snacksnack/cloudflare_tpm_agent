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

Then open http://localhost:8787. Spike endpoints from RC1-704:
`/api/health`, `/api/spike/do`, `/api/spike/workflow` (POST to create,
`?id=<id>` to poll), `/api/spike/ai`.

## Tests

```sh
uv run pytest
```

## Docs

- `docs/prd.md` - product requirements
- `docs/adr/` - architecture decision records
- `docs/prompt-history.md` - development prompt history (assignment requirement)
