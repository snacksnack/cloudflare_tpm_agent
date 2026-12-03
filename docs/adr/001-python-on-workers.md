# ADR-001: Python on Cloudflare Workers, with per-component TypeScript fallbacks

**Status:** Accepted 2026-12-01 (spike executed 2026-12-01, RC1-704).
Workers AI via AI Gateway was live-verified 2026-12-02 (RC1-726, below), so
all three seams have now passed in local dev against the real account.
The Python Worker, its SQLite Durable Object, and the AI binding were
deployed to production on 2026-12-03 (item 3 below). An apply Workflow run
on the deployed host is not yet recorded.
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
| Workers AI via AI Gateway from Python | **PASS (live, 2026-12-02, RC1-726)** | The FFI option bag is honored: one small inference through `/api/spike/ai` returned "ready" (42 in / 2 out tokens) and the matching request appeared in the `program-copilot` AI Gateway log. Full evidence below. `/api/spike/ai` still returns a structured 503 under the offline config. |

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

1. **Workers AI inference** (`env.AI.run`): ~~awaiting go-ahead~~ **done
   2026-12-02** (RC1-726, below), authorized by Reid in the RC1-726 session.
2. **AI Gateway routing**: ~~gateway does not exist yet~~ **done
   2026-12-02**: the `program-copilot` gateway was created in the dashboard
   (free tier, request logging on, standard Workers AI billing, no cache /
   rate limit / spend features) and traversal was confirmed in its logs.
3. **Production deploy** of a Python Worker with DO + Workflow + packages:
   ~~deploy is explicitly gated for this project~~ **deployed 2026-12-03**
   to `copilot.hihelloreid.com`. Recorded production evidence: the Worker
   serves the SPA and API behind Cloudflare Access, the Durable Object holds
   the seeded program (loaded through `scripts/seed.py`) and serves the
   board, `/api/health` passes its live DO and asset checks, Okta sign-in
   and two-layer logout work (ADR-004), and Workers AI narration from the
   deployed Worker appears as chat traces in Datadog (ADR-005). **Not yet
   recorded:** a proposal applied through `ApplyChangesWorkflow` on the
   deployed host; that seam is verified in local dev only.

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

### Protocol executed 2026-12-02 (RC1-726) - results and evidence

All five steps ran against the real account in local dev
(`uv run pywrangler dev`, canonical `wrangler.jsonc`). Evidence is
sanitized: identifiers below are non-secret correlation ids.

1. **Authenticated.** `wrangler login` (OAuth, authorized by Reid in the
   session) and `wrangler whoami` confirmed the intended account.
2. **Gateway created.** `program-copilot` did not exist; created in the
   dashboard with request logging on, standard Workers AI billing, and no
   cache / rate-limit / spend / retry features. Free tier.
3. **Inference through the Python binding.** `GET /api/spike/ai` →
   `ok: true`, response text "ready", usage 42 prompt / 2 completion
   tokens, ~1.53 neurons, response id
   `chatcmpl-53c2a128-4a33-4f0e-8ad3-88f89b4adf07`, `created` 1796240695.
   One observation: the raw response's `model` field reported
   `@cf/meta/llama-3.3-70b-instruct-sd` for the requested
   `...-fp8-fast` id (a backend serving variant); the gateway log and the
   chat `model` metadata both report the configured `...-fp8-fast` id.
4. **Gateway traversal confirmed.** The AI Gateway log shows the matching
   event: metadata id `01M8W4KQZ4RR27XSFTSH1BN7H3`, requestId
   `01a23849-dfe2-7230-941b-4e20a92394d5`, `gateway_id: program-copilot`,
   type "Workers AI Binding", outcome success, 42 in / 2 out tokens,
   643 ms, timestamp second equal to the response's `created` value
   (1796240695). A later `/api/chat` turn produced a second matching
   event (662 in / 92 out); the UI walkthrough added two more. Request
   and response payloads are visible in the gateway log detail, so
   traversal is proven by content as well as counts.
5. **Recorded here; seam verdict flipped to PASS** (table above).

**Nonexistent-gateway behavior (previously undocumented) is now known
empirically:** with `AI_GATEWAY_ID` pointed at a gateway id that does not
exist, `env.AI.run` **fails outright** with
`AiGatewayError: 2001: Please configure AI Gateway in the Cloudflare
dashboard` - it does not silently skip the gateway. The chat surface turns
this into the labeled deterministic fallback like any other inference
failure.

**Negative checks (each labeled live vs controlled):**

- *Inference failure → labeled fallback:* **live.** With `LLAMA_MODEL`
  temporarily set to a nonexistent id, `POST /api/chat` returned the
  deterministic rendering with `model.narrator: "deterministic"` and
  `fallback_reason: "Workers AI call failed: AiError: 5007: No such model
  ... or task"`. Same result for the nonexistent-gateway case above.
- *Validator-rejected narration → labeled fallback:* **controlled over
  live inference.** With `NARRATION_MAX_TOKENS` temporarily clamped to 10,
  the real model's truncated output carried no citations and the
  consistency filter rejected it: `fallback_reason: "model narration
  rejected: narration carried no citations"`, deterministic rendering
  returned. The validator's unit behavior is separately pinned by
  controlled pytest cases in `tests/test_chat.py`. Both temporary
  overrides were reverted; the committed config and code are unchanged.

**Consistency-filter limitation observed live.** One live narration stated
that PC-23 "started on 2026-12-01"; the record's start is 2026-11-25, and
2026-12-01 is the as-of date, which is present in the evidence. The filter
bounds WHICH dates and numbers may be stated (membership), not WHICH FIELD
a value is attributed to, exactly as documented in `src/chat.py` - citation
validity does not prove factual attribution. The validator and its
documented limitations are deliberately unchanged by RC1-726.

**Follow-up (owner's RC1-726 review decision, same PR):** a theoretical
limitation became an observed wrong answer about a core fact, so the
narration architecture changed before submission. Critical facts (dates,
estimates, statuses, counts) are now ALWAYS the deterministic rendering,
and the model contributes only surrounding explanation appended under
them (`chat.explanation_messages` / `chat.compose_answer`). The
explanation passes `validate_narration` UNCHANGED (nothing weakened) and
then `chat.validate_explanation` rejects any model-stated date or
standalone number outright - evidence-member or not - so the
misattribution class cannot reach the user through model text for dates
and numbers at all. The live PC-23 example is regression-pinned in
`tests/test_chat.py` ("PC-23 started on 2026-12-01 [PC-23]." passes the
membership filter, is rejected as explanation). Residual, documented
honestly: word-level claims in the explanation (statuses or ownership in
prose) remain narration over evidence; the deterministic block above the
explanation and the UI's evidence panel are the authoritative statement
of those facts.

Mocked or deterministic narration continues to be labeled as such; it is
never presented as model output.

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
- Update (2026-12-02, RC1-726): the protocol ran and the AI seam passed
  (results above). `/api/chat` and the web UI now produce real model
  narration (`model.narrator: "workers-ai"`) when the AI binding is
  present, with the deterministic fallback live-verified for inference
  failure and validator rejection. The offline config remains the default
  for reviewers without a Cloudflare account and still produces labeled
  deterministic answers.
- Update (2026-12-03, RC1-717/714): production deploy done; see item 3 under
  "Live checks" for what was verified there and what was not.
- `wrangler.offline.jsonc` (canonical config minus the AI binding) stays in the
  repo so reviewers without a Cloudflare account can run everything except AI;
  a test keeps it in sync with `wrangler.jsonc`.
