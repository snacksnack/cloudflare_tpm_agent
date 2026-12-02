# ADR-001: Python on Cloudflare Workers, with per-component TypeScript fallbacks

**Status:** Accepted 2026-12-01 (spike executed 2026-12-01, RC1-704).
Implementation of the spike is complete; **live validation of Workers AI via
AI Gateway, and all hosted-deployment checks, remain outstanding** - two of
three seams passed locally, not three.
**Deciders:** Reid Collins

## Context

The whole backend (Worker entry, Durable Object state, Workflows, Workers AI
calls) is written in Python on Cloudflare Workers. Python Workers run on
Pyodide (CPython compiled to WebAssembly inside V8 isolates), not native
CPython, and parts of the Python surface are newer or less documented than the
TypeScript one. Before building on it, RC1-704 verified current official docs
and exercised the three riskiest seams in local dev.

Toolchain used for the spike: wrangler 4.170.0, workers-py (pywrangler) 1.17.9,
workers-runtime-sdk 1.9.7, pyodide-py 0.29.5, uv 0.13.11, Python 3.13/3.14.

## Decision

Go Python for the whole backend. If a specific seam fails later, swap only
that component to TypeScript per the fallback criteria below; a full-TS rewrite
only if Python Workers themselves prove unusable in production.

## Documentation verification (fetched 2026-12-01)

- **Python Workers** (`/workers/languages/python/`): no beta label; tooling is
  `pywrangler` (`uvx --from workers-py pywrangler init`, `uv run pywrangler
  dev|deploy`); dependencies bundle automatically on deploy; deploy-time memory
  snapshot cuts cold starts; requires the `python_workers` compatibility flag.
  Packages must be pure Python or have PyEmscripten wheels ("still in early
  stages" per docs). Stdlib exclusions documented (no threads/multiprocessing,
  ephemeral in-memory FS, no curses/tkinter/etc.). pywrangler requires
  uv >= 0.13.4 (hit in practice; upgraded from 0.11.31).
- **Python Durable Objects: the docs page 404s**
  (`/workers/languages/python/durable-objects/`). No official Python DO example
  exists in the docs read. The API was verified empirically instead (below):
  `workers.DurableObject` is exported by workers-runtime-sdk with
  `__init__(self, ctx, env)` and a wrapped `ctx.storage.sql`. DO SQLite storage
  itself is GA (per the main Durable Objects docs, TS-based).
- **Python Workflows** (`/workflows/python/`): fully documented, no beta label.
  Decorator step API (`@step.do(name, config={...})`), requires both
  `python_workers` and `python_workflows` flags. Documented caveat: catching
  user-defined exceptions inside workflows is unreliable; catch `Exception`.
  Local dev runs an emulated Workflows engine; `wrangler dev --remote` is not
  supported for Workflows.
- **Workers AI from Python**: no official Python example of `env.AI.run`
  anywhere in the docs read. The AI Gateway routing option is documented for JS
  as a third argument (`{ gateway: { id } }`); from Python the option bag must
  cross the FFI via `pyodide.ffi.to_js(..., dict_converter=Object.fromEntries)`.
  Docs state Workers AI "always accesses your Cloudflare account ... even in
  local development" and bills usage; `wrangler dev` prompts for login when an
  AI binding is present. Behavior when the gateway id does not exist is
  undocumented. Llama 3.3 model id: `@cf/meta/llama-3.3-70b-instruct-fp8-fast`.
- **Static assets**: language-neutral config (`assets.directory`, `binding`,
  `not_found_handling: "single-page-application"`, `run_worker_first:
  ["/api/*"]`); Python example exists (`self.env.ASSETS.fetch(request)`).

## Spike results (local dev, `pywrangler dev --config wrangler.offline.jsonc`)

| Seam | Result | Evidence |
|---|---|---|
| Python DO + SQLite (`ctx.storage.sql`) | **PASS** | DDL in `__init__`, parameterized INSERT, `SELECT ... .one()` with attribute access, `databaseSize`; dict return crossed the DO RPC boundary; state persisted across requests (row count 1 → 2). `/api/spike/do`. |
| Python Workflow create/run | **PASS** | `self.env.APPLY_CHANGES.create()` returned an instance id; both decorator steps executed with a value passed between steps and retry config accepted; `status()` reached `complete` with step outputs. `/api/spike/workflow`. |
| Workers AI via AI Gateway from Python | **BLOCKED (not failed)** | Code path written (`to_js` option bag with `gateway.id`); live execution requires an authenticated Cloudflare account, and `wrangler whoami` shows this machine is not logged in. `wrangler login` is itself a gated account mutation for this project, so the live check awaits explicit authorization. `/api/spike/ai` returns a structured 503 under the offline config. |

Local-dev observation: the workflow `status()` payload included a
`__LOCAL_DEV_STEP_OUTPUTS` field - local emulator only; do not depend on the
status shape beyond `status`, `output`, `error`.

### RC1-705 follow-up on the DO seam (2026-12-01)

The real state implementation replaced the spike endpoint (`/api/spike/do`
is gone; the seed/read APIs are the living evidence). The "nested
dicts/lists at RC1-705 scale" fallback trigger was exercised and passed: a
full fixture (33 stories, 100 history events, ~100 KB nested dict) crossed
Worker -> DO RPC intact, and multi-row query payloads crossed back. One
caveat worth knowing: the RPC hop normalizes numbers through JavaScript, so
a Python float `3.0` arrives as int `3`. Fixtures therefore carry ints only,
which keeps their canonical JSON byte-identical across the boundary
(verified: the digest computed inside the DO after the hop equals the one
computed locally at generation time).

### Live checks blocked by account configuration or authorization

1. **Workers AI inference** (`env.AI.run`): requires `wrangler login`; bills
   real usage even in local dev. Awaiting go-ahead.
2. **AI Gateway routing**: the `program-copilot` gateway does not exist yet;
   creating a gateway (or relying on the auto-created `default` one) is an
   account mutation/authenticated action. Error behavior for a nonexistent
   gateway id is undocumented, so the first authorized run must verify the
   request actually traverses the gateway (check AI Gateway logs).
3. **Production deploy** of a Python Worker with DO + Workflow + packages:
   deploy is explicitly gated for this project. Local-dev passes do not prove
   production parity (e.g., the Python DO docs gap above).

### Agreed protocol for the first authorized AI check (decided 2026-12-01)

1. Authenticate the CLI (`wrangler login`) and confirm the intended account
   with `wrangler whoami`.
2. Verify or create the intended AI Gateway (`program-copilot`) within the
   agreed free-tier constraints.
3. Send one small inference request through the Python binding
   (`/api/spike/ai`).
4. Confirm both the response and the corresponding AI Gateway log entry
   (proves the request actually traversed the gateway - necessary because
   nonexistent-gateway behavior is undocumented).
5. Record the result in this ADR and flip the seam's verdict.

Until then, any stand-in for the AI call in tests or fixtures must be clearly
labeled as mocked; RC1-705 (state + fixtures) proceeds in parallel and does
not depend on this check.

## Per-component TypeScript fallback criteria

Each component falls back independently; the trigger is a verified failure, not
a hunch. Record any triggered fallback in a follow-up ADR.

| Component | Fallback trigger | Fallback mechanism |
|---|---|---|
| Worker entry (routing, assets, auth) | Python Worker fails to deploy to production, or cold start/memory (128 MB isolate) measurably breaks the UX | Rewrite entry in TS; Python components it fronts stay if independently healthy |
| `ProgramStateDO` (SQLite state) | DO RPC serialization fails for real payloads (nested dicts/lists at RC1-705 scale), SQL API gaps vs the TS surface, or production deploy failure of a Python DO | Port the DO to a TS Worker; bind cross-script via `script_name` in `durable_objects.bindings` - the Python entry keeps calling the same binding name |
| `ApplyChangesWorkflow` | Steps that mutate the DO fail or serialize incorrectly, instances stall in production, or the exception-handling caveat blocks correct retry semantics | Port the workflow to a small co-deployed TS Worker; `workflows[]` supports `script_name` so the binding in the Python entry is unchanged |
| Workers AI + AI Gateway | The FFI option bag is not honored (gateway not applied, options dropped), or the Python call shape fails outright on the first authorized run | Either (a) call the AI Gateway Workers AI REST endpoint from Python via `fetch` with an API token, or (b) a thin TS service-bound helper Worker owning the `AI` binding |

## Consequences

- RC1-705+ builds on the validated DO and Workflow seams immediately.
- The AI seam's first authorized exercise is a prerequisite for RC1-708
  (grounded chat); schedule it with the deploy/login authorization
  conversation.
- Update (2026-12-01, RC1-708): grounded chat shipped without that exercise.
  Everything deterministic (C1-C11 evidence, citations, refusal,
  clarification, proposal flow) is verified live under the offline config;
  the Workers AI narration path is written (model and gateway ids from
  wrangler `vars`) but its live inference check **remains blocked on
  authorization** and still follows the five-step protocol above. Until it
  runs, chat answers label themselves `model.narrator: "deterministic"` -
  mocked/deterministic narration is never presented as model output.
- `wrangler.offline.jsonc` (canonical config minus the AI binding) stays in the
  repo so reviewers without a Cloudflare account can run everything except AI;
  a test keeps it in sync with `wrangler.jsonc`.
