# ADR-005: Observability emission (RC1-714)

**Status:** Accepted 2026-12-03
**Context:** the PRD decided Datadog on 2026-12-01, split in two: emission
from this repo (this ADR - the `/api/health` endpoint and one hand-built
LLM Observability trace per Workers AI call), and the Datadog assets as
code in the central platform repo (RC1-715: dashboard, spend monitor, SLO,
synthetic, scorecard - none of it here). The Worker runs on Pyodide with
no ddtrace, so the trace is built and posted by hand, which turns out to
be a feature: nothing is captured that the code does not explicitly put in
the payload.

## Decisions

### 1. Metadata only, enforced by an allowlist - not by scrubbing

ddtrace-style LLM instrumentation captures prompts, completions, and
exception messages; this program's prompts embed ticket text and evidence,
and exception strings can carry anything. So `src/telemetry.py` builds
each span from an allowlist of fields - opaque ids, enums from fixed sets,
timings, token counts - and `validate()` refuses any payload holding a
key, tag, or value outside it. The builder has no parameter for the user's
message, the evidence, the model's text, headers, or cookies, so
credentials and prompt content are not redacted; they are unreachable.
Error detail is an error *type* from a three-value enum, never an
exception message. `telemetry.body()` (validate-then-serialize) is the
only path to request bytes.

### 2. One trace per Workers AI call, nothing otherwise

A `workflow` root (`chat.turn`) and one `llm` child (`chat.narration`),
emitted only when a Workers AI call was attempted. Deterministic-only
turns (refusals, clarifications, no citations, offline config) emit
nothing: there is no model activity to observe, and the spend/latency
pictures stay honest. The outcome enum distinguishes the three paths the
chat architecture allows: `narrated`, `fallback_ai_error`, and
`fallback_validator_rejected` - the last one keeps its usage metrics,
because the tokens were billed even though the explanation was dropped.

### 3. Intake rules the estate already paid to learn

Trace-level tags always carry `version:` - the intake silently drops a
root span's own metrics without it - and the run-level results (outcome,
error, error_type, request_id) ride at trace level too, because span
search does not reliably surface a root span's own tags. Estimated cost is
derived from the usage response's token counts at the published unit
prices for the configured model ($0.293/M input, $2.253/M output for
`@cf/meta/llama-3.3-70b-instruct-fp8-fast`, read 2026-12-03); the AI
Gateway log stays the billing ground truth.

### 4. Telemetry failures never fail a user request

The POST runs in `ctx.waitUntil` after the response has gone out; the
whole emission path (config check, build, validate, schedule) is wrapped,
and the POST itself folds any failure into a log line naming only the HTTP
status or exception class. No `DD_API_KEY` means telemetry is off, not
degraded - there is no partial state to fail closed on, because telemetry
is decoration (contrast ADR-003/004, where partial auth config must
refuse).

### 5. Request correlation

Each chat turn mints an opaque `request_id`, returned in the response's
`model` metadata and tagged on the trace (trace level and on the `llm`
span), so a user-visible answer and its telemetry point at each other
without either carrying content.

### 6. Health is live checks plus names, never values

`GET /api/health` performs two live checks - a Durable Object stats RPC
and a root-asset fetch through the assets binding (the UI-served check) -
and reports the AI binding with its configured model and gateway identity.
A live AI inference per health check would bill tokens, so AI
reachability-in-anger stays with `/api/spike/ai` and real chat turns.
Configuration is reported as booleans by name only (`telemetry`,
`okta_configured`, `access_configured`, ...); no secret value is ever in
the body. The route stays sessionless (it must answer when auth is
misconfigured) and stays behind the Access gate when deployed.

### 7. Secrets

`DD_API_KEY` follows the Okta rule: `.dev.vars` locally, a Wrangler secret
only with deploy authorization, named in docs but never committed.
`DD_SITE`/`DD_ENV` are non-secret wrangler vars (`DD_ENV=prod` in the
canonical config; `.dev.vars` overrides to `dev` locally so local runs
never pollute prod monitors). `DD_INTAKE_URL` exists only as a test seam
for the labeled mock intake.

## Verification split (mocked vs live)

- **Mocked (pytest, pure):** `tests/test_telemetry.py` - payload shapes
  for all three outcomes, the cost estimate against the published unit
  prices, the Workers AI usage shape incl. non-numeric detail objects,
  the version/trace-tag rules, and the allowlist refusing smuggled
  prompts, free-text tag values, content-bearing meta keys, unknown
  metrics, and foreign `ml_app`/providers.
- **Live-local against a labeled mock intake (`scripts/mock_dd_intake.py`,
  2026-12-03):** through the real workerd path with real Workers AI calls -
  a narrated turn posted exactly the allowlisted payload with the
  `DD-API-KEY` header and a `request_id` matching the chat response; a
  controlled validator rejection (temporary local patch, not committed)
  emitted `fallback_validator_rejected` with usage riding and no rejection
  text; a live `AiError 5007` (nonexistent model override) emitted
  `fallback_ai_error` with an errored `llm` span, empty metrics, and no
  exception text. Failure isolation live: intake answering 500, intake
  unreachable, and `DD_API_KEY` absent all left the chat turn fully
  intact (narrated answers served), with only the expected log lines.
  Offline config: health reports `ai.bound: false`, deterministic answers,
  no emission attempted.
- **Live Datadog (2026-12-03):** two real chat turns with a real
  `DD_API_KEY` from local dev; the LLM Obs index then returned, under
  `ml_app:program-copilot env:dev`, exactly 2 `chat.turn` + 2
  `chat.narration` spans, `outcome:narrated` trace tags, a
  `total_tokens` sum of 4656 matching the two turns' usage responses
  (1889 + 2767), and each `request_id` resolving to exactly its own
  root + child pair.

Not verified here, by design: dashboards, monitors, SLOs, synthetics, and
scorecard wiring (RC1-715, recorded in the central platform repo).
Update (2026-12-03): the deployed Worker's emission was verified after the
owner set its `DD_API_KEY` Wrangler secret - production chat traces appear
in Datadog under `ml_app:program-copilot`.
