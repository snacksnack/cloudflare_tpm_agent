# Program Copilot - Product Requirements Document

**Status:** Approved 2026-12-01
**Owner:** Reid Collins
**Context:** Optional assignment for Cloudflare Senior TPM (Performance & Infrastructure, Engineering PMO). The assignment asks for an AI-powered application on Cloudflare with four components: an LLM (Llama 3.3 on Workers AI recommended), workflow/coordination (Workflows, Workers, or Durable Objects), user input via chat or voice, and memory/state. Submission is a public GitHub repo, with prompt history included.

## Problem

TPMs and stakeholders burn time digging through Jira for program status, dependency chains, and "what happens if this slips" answers. Status questions interrupt the people doing the work, dependency impact is hard to see until something breaks, and schedule what-ifs get modeled in ad hoc spreadsheets that drift from the tracker.

The Program Copilot answers those questions conversationally, grounded in real program data with citations, and lets users explore scheduling scenarios safely: every change is a reviewed proposal, never a silent edit.

## Users and roles

| Role | Can do |
|---|---|
| `viewer` | Ask questions, read all program data, history, and scenarios |
| `planner` | Everything a viewer can, plus create scenarios and change proposals |
| `approver` | Everything a planner can, plus apply or reject proposals |

Permissions are enforced server-side (in the Worker and again in the Durable Object). The UI reflects role but never gates alone.

**Authentication (decided 2026-12-01): layered - Okta OIDC in the Worker, Cloudflare Access at the edge once deployed.** No anonymous access to chat or APIs.

- *Application layer (RC1-716):* the Python Worker implements the authorization-code + PKCE flow against the owner's existing Okta tenant, validates ID tokens via JWKS (issuer, audience, nonce, signature), maps Okta groups to the three roles, and issues its own signed session cookie. This is the sole gate in local dev. A clearly-flagged **demo-login mode** with seeded users exists for reviewers who do not have an Okta tenant; it is automatically disabled whenever Okta configuration is present.
- *Edge layer (RC1-717, deploy-gated):* when the app is deployed, a Cloudflare Access application with Okta configured as the Zero Trust identity provider protects the hostname before requests reach the Worker; the Worker additionally verifies the Access JWT so edge bypass attempts are rejected. Access is free for up to 50 users and is not configured until deployment is authorized. Local dev and reviewer flows are unaffected.
- Secrets (Okta client secret, Access config) live in `.dev.vars` locally and in Wrangler secrets only once deployment is authorized; secrets are never committed.

## Core capabilities

All chat answers are grounded: the backend retrieves the relevant records, computes any dates or numbers deterministically in code, and the LLM narrates only from that evidence, citing record IDs. When evidence is empty, the copilot says it does not have the answer.

| # | Capability | Example question |
|---|---|---|
| C1 | Epic/program status: percent complete, done/in-progress/blocked counts, health vs target date | "What's the status of the Fleet Telemetry epic?" |
| C2 | Fuzzy ticket lookup, no ticket key needed (title/description/assignee/label search) | "The story about rate limiting - who owns it?" |
| C3 | Story timeline facts: start date, estimate, elapsed vs estimate, projected completion, due date | "When did PC-23 start, and when will it finish?" |
| C4 | Dependencies in both directions, including transitive chains | "What's blocking the alerts story?" / "What depends on it?" |
| C5 | What-if scheduling: adjust a due date, estimate, dependency, or capacity and see milestone and critical-path impact as a diff | "If PC-23 slips a week, what moves?" |
| C6 | Review-before-apply: any requested change becomes a proposal with computed impact; an approver applies or rejects it | "Apply that change" -> proposal -> approval -> audit trail |
| C7 | History and audit: what changed, when, by whom | "What changed in this program last week?" |

## Additional capabilities (in MVP)

These are cheap once the data model supports C1-C7, and they showcase the TPM-shaped value of the tool.

| # | Capability | Example |
|---|---|---|
| C8 | Critical path and slack | "Which stories can slip without moving the March milestone?" |
| C9 | Risk surfacing | "What's at risk?" -> unestimated stories, stale in-progress work, overdue items, blocked chains, overloaded assignees |
| C10 | Milestone forecast | Projected vs target date, slip days, confidence from remaining estimate vs capacity |
| C11 | Status report draft | "Draft this week's exec status" -> grounded summary built from C1, C7, C9, C10 |

## Deferred (post-submission)

- **Slack surface.** Chat ships in the web UI first. Later, a Slack app (Events API / slash command) calls the same chat endpoint; Slack user IDs map to copilot roles so permissions stay server-side. The chat API is surface-agnostic from day one to make this a bolt-on.
- **Real Jira sync.** The fixture generator gains a `jira-create` sink that creates real issues in hirereidcollins.atlassian.net via the Atlassian REST API (token from env, never committed).
- **Voice input.**

## Data requirements (fixture metadata)

The synthetic fixture generator must emit everything the questions above need:

- **Epics:** key, name, goal, status, target milestone date, owner.
- **Stories:** key, title, realistic prose description (so fuzzy search has something to match), epic, assignee, status (`backlog` / `in_progress` / `blocked` / `in_review` / `done`), estimate in days, priority, labels, sprint, created/started/completed timestamps, due date.
- **Dependencies:** blocks / blocked-by edges, including cross-epic links and at least one long transitive chain, so C4, C5, and C8 have real structure to traverse.
- **History events (append-only):** status transitions, estimate changes, due-date changes, assignee changes, each with actor and timestamp, backdated plausibly.
- **Milestones:** name, target date, the epic(s) they gate.
- **Sprints and team:** sprint start/end dates, members, per-sprint capacity in days (needed for C5 and C10).
- **Seeded imperfections:** a few unestimated stories, one stale in-progress story, one overdue story, one overloaded assignee, so C9 surfaces real findings.

Generation is deterministic (seeded RNG): the same seed always produces the same program.

## Non-functional requirements

- **Deterministic scheduling.** The scheduling engine is pure code (no LLM in the math): topological sort over the dependency graph, capacity and sprint assumptions, critical path, slack. Same inputs always produce the same schedule, verified by unit tests.
- **Grounded answers.** Evidence-based responses with record-ID citations and an evidence panel in the UI; refusal when evidence is empty. The LLM never writes state.
- **Server-side permissions.** Every mutating route checks role in the Worker and in the Durable Object.
- **Cost.** Everything fits the Cloudflare free plan. No paid resources.
- **Deployment.** No public deploy and no Cloudflare account mutations without explicit authorization.
- **Prompt history.** Actual development prompts and corrections are preserved in `docs/prompt-history.md`, with secrets and sensitive data redacted.
- **Observability (decided 2026-12-01): Datadog, following the estate's existing patterns.**
  - *Emission (this repo, RC1-714):* an `/api/health` endpoint reporting Worker, Durable Object, and AI-binding reachability; after each Workers AI call the Worker posts an LLM Observability trace (workflow root + llm child) to the Datadog intake via `ctx.waitUntil` under `ml_app:program-copilot`, carrying token in/out and estimated cost from the Workers AI usage response. Trace-level tags include a `version:` tag (required for root-span metrics to index). Telemetry failures never fail a user request; the Datadog API key follows the same secret-handling rules as Okta's.
  - *Assets as code (central platform repo, RC1-715):* service entity, dashboard (health, token spend, latency, volume), an LLM spend monitor scoped to `ml_app:program-copilot`, an availability SLO tagged `service:program-copilot` feeding the estate scorecard, CI Visibility enabled for this repo, and an uptime synthetic on the UI and `/api/health` — the synthetic is parked until public deployment is authorized. Objects are created once via API, then pulled into the platform's `datadog/` directory and covered by the daily drift check.

## Assignment component mapping

| Assignment requirement | This project |
|---|---|
| LLM | Llama 3.3 on Workers AI, routed through AI Gateway |
| Workflow / coordination | Cloudflare Workflows (apply pipeline) + Durable Objects |
| User input | Chat in a React SPA served by Workers Static Assets |
| Memory / state | SQLite-backed Durable Object holding program state, scenarios, proposals, and an append-only history |

## Success criteria

1. A reviewer can clone the repo, run the documented setup, seed fixtures, and get grounded answers for every capability C1-C11 locally.
2. A what-if scenario produces a reproducible impact diff, and applying it requires an approver role and leaves an audit trail.
3. All four assignment components are demonstrably used and documented.
4. Scheduling engine unit tests pass, including determinism checks.
5. No route, chat included, is reachable without a session; Okta login works end to end in local dev, and demo mode engages only when Okta is unconfigured.
6. Each chat turn produces an LLM Observability trace with token counts, and the service is scored on the estate scorecard.
