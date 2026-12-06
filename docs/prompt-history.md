# Prompt History

Actual development prompts and corrections used to build this project with Claude Code, preserved per the assignment's requirement to submit prompt history. Entries are chronological and quoted verbatim except where marked `[redacted]` (secrets or sensitive data). Assistant responses are summarized, not reproduced in full.

## Reviewer guide

This chronological record shows how the project moved from requirements and
scoped stories through implementation, review, and production verification.
The prompts define the intended behavior, constraints, and acceptance criteria;
follow-up prompts challenge assumptions and address issues found during testing.
The examples below highlight decisions about useful forecasts, reliable state
changes, factual answers, scope control, security, and operational readiness.

For a quick review, start with these six entries. Each includes the original
prompt and an expandable outcome summary describing what changed and how it
was checked. Earlier outcomes reflect the state at that point in development;
later entries record fixes and completed verification. The full history remains
below, including routine merge and session-close entries. The README describes
the current application and reviewer quickstart.

- [Useful forecasts without invented estimates](#20-remaining-effort-fixtures-design-discussion) — supplying explicit fixture estimates while preserving uncertainty.
- [Atomic changes, not just stale detection](#25-review-pushback-atomicity-vs-stale-detection) — requiring rollback evidence for partial failures.
- [Scope control during UI refinement](#37-pr-7-merge-decision--ui-follow-up-tickets) — separating redesign work from the original story's acceptance criteria.
- [Responding to observed model misattribution](#56-rc1-726-review-deterministic-critical-facts-model-explains-around-them) — moving critical facts into deterministic rendering.
- [Security review beyond passing tests](#60-rc1-716-review-supported-crypto-and-csrf-coverage) — replacing custom cryptography and strengthening request checks.
- [Production observability acceptance criteria](#68-start-rc1-715-new-session) — defining reproducible monitoring and distinguishing live evidence from mocked checks.

---

## 2026-12-01

### 1. Initial project brief

> https://job-boards.greenhouse.io/cloudflare/jobs/8255561?gh_jid=8255561  I want to build a Program Copilot for Cloudflare's optional TPM assignment found at the url in this message. Users will ask the Copilot about Jira epics, stories, dates, estimates, dependencies, and history; explore scheduling scenarios, and review changes before applying them. I prefer a Python Worker backend, React/Typescript frontend served via Workers Static Assets, SQLite backed Durable objects for program state, Cloudflare Workflows for durable processing, and Workers AI via AI Gateway for inference. Validate current Python support (worried about Pyodide vs native Python behavior/support) and config before implementation and document alterantives (most likely Typescript). Manage infrasture as code with Wrangler compatible configuration and repeatable configuration scripts (also to be committed to the repo). Keep scheduling deterministic, permissions enforced server-side, and model answers grounded in evidence. Preserve actual development prompts and corrections in docs/prompt-history.md, always redacting secrets or other sensitive data. Do not deploy publicly or create paid resources without authorization. I have created a folder to host this repo: cloudflare_tpm_agent

<details>
<summary>Outcome and verification</summary>

*Outcome:* Entered plan mode. Researched the job posting's assignment requirements and the current state of Python Workers (Pyodide-based; production package deploys via pywrangler; Python Durable Objects with SQLite documented; Python Workflows SDK exists behind `python_workflows` flag with unstated maturity; AI Gateway routing via the `gateway` option on `env.AI.run`). Verdict: Python viable for the whole backend, with a documented per-component TypeScript fallback (to be recorded in ADR-001).

</details>

### 2. Data source decision (answer to a clarifying question about where Jira data comes from)

> Initially for quick POC purposes, we will use synthetic fixtures meant to emulate Jira epics/stories - created by script. Later, we will explore creating real Jira issues from those fixtures in my own Jira instance at https://hirereidcollins.atlassian.net. The script we use to create fixtures could also have a function to create Jira issues via Atlassian API. Does this make sense to you?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Fixture design set as one generator with two sinks: seed the Durable Object now; create real Jira issues via the Atlassian REST API later.

</details>

### 3. Chat surface phasing

> i agree with the plan. one note: the chatbot/agent will initially be located within the web UI. in a phase 2, i do like the idea of a user being able to interact via Slack. make sense?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Chat ships in the web UI for the assignment; Slack becomes a deferred surface reusing the same surface-agnostic chat API.

</details>

### 4. PRD request and capability catalog

> Before proceeding, I would like you to create a PRD. I would like to empower users to ask questions about programs like the status of a project (Epic), ask about tickets without knowing specific ticket number, ask when a story started, estimated time to complete, does the ticket have any dependencies, are any other tickets dependent on that ticket, adjust due date of a ticket to see how it impacts milestones, etc... I am open to other functionality you might suggest. Please keep these things in mind when creating ticket fixtures - so we have necessary metadata to answer those types of questions.

<details>
<summary>Outcome and verification</summary>

*Outcome:* PRD drafted with capabilities C1-C7 from this prompt plus suggested additions C8-C11 (critical path/slack, risk surfacing, milestone forecast, status report draft), and the fixture metadata schema derived question-by-question. See `docs/prd.md`.

</details>

### 5. Correction: write the docs, keep prompt history current

> ok. please write the prd in the docs folder. it also looks like you have not start writing my prompts to the agreed upon file in docs. please do those things now.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Process correction acknowledged. `docs/prd.md` and this file were written; this file is now maintained in real time as prompts arrive, instead of backfilled at the end.

</details>

### 6. Plan approval, scoped go-ahead

> i agree with the plan. we can switch out of planning mode.  please do not execute yet - beyond writing the PRD and prompt file.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Plan approved. Only `docs/prd.md` and `docs/prompt-history.md` written; implementation awaits go-ahead.

</details>

### 7. Create the epic and stories

> Yes. Please create the necessary Epic and child stories informed by the PRD. Please ensure that the Stories are reasonably scoped.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Created in Jira (project RC1, label `program-copilot`): epic RC1-703 "Program Copilot (Cloudflare TPM assignment)" with stories RC1-704 (scaffold/CI/Python-seams spike + ADR-001), RC1-705 (state Durable Object + fixtures + read APIs), RC1-706 (deterministic scheduling engine), RC1-707 (scenarios/proposals/apply Workflow/roles), RC1-708 (grounded chat backend), RC1-709 (chat UI + evidence panel), RC1-710 (program board + scenario review), RC1-711 (docs + reviewer experience), and two post-submission stories RC1-712 (jira-create sink) and RC1-713 (Slack surface). Each story body is short: what + rules + exit criteria.

</details>

### 8. Add a Datadog observability layer

> I've just realized we have no observability layer. Can you also create an integration with Datadog similar to previous projects. I'd minimally want to know that the ui is up, api is reachable, measure token expenditure, create scorecard, etc.. . similar to what I've done for other personal projects. Make sense?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Two stories added under RC1-703, following the estate's established Datadog patterns: RC1-714 (emission from this repo: /api/health endpoint plus hand-posted LLM Observability spans carrying token in/out and estimated cost per Workers AI call, with the required trace-level version tag) and RC1-715 (assets as code in the central platform repo: entity YAML, dashboard, LLM spend monitor, availability SLO tagged for the scorecard, health synthetic gated on deploy authorization, CI Visibility toggle).

</details>

### 9. Add an authentication layer (Okta)

> We are also missing an authentication layer. I don't want just anyone using the Chat. Maybe put it behind an Okta login?

Follow-up decision (choosing between Okta OIDC implemented in the Worker vs Cloudflare Access with Okta as IdP vs both): **Okta OIDC in the Worker**, and then:

> yes.  i approve the updated plan.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Story RC1-716 created: authorization-code + PKCE OIDC flow in the Python Worker against the existing Okta tenant, Okta groups mapped to viewer/planner/approver, Worker-issued signed session cookie on top of the RC1-707 session substrate. A clearly-flagged demo-login mode (seeded users) remains for reviewers without an Okta tenant and is automatically disabled when Okta config is present. No anonymous access to chat or APIs.

</details>

### 10. Fold the decisions back into the PRD

> Can you update the PRD to reflect the Datadog and Okta decisions?

<details>
<summary>Outcome and verification</summary>

*Outcome:* `docs/prd.md` updated: authentication subsection under Users and roles (Okta OIDC in the Worker, demo-mode rules, the Cloudflare Access alternative noted as set aside), an observability bullet under non-functional requirements (health endpoint, LLM Obs token/cost traces, Datadog assets as code with scorecard and parked synthetic), and two new success criteria (no unauthenticated access; every chat turn traced with token counts and the service scored on the estate scorecard).

</details>

### 11. Clarification: layered auth with Cloudflare Access

> Just a quick clarification - Okta will authenticate the end user interacting with the Chatbot, but Cloudflare Access will be protecting the application and ensures that user is logged via Okta, yes?

Clarified the difference between the Worker-only design (as then decided) and the layered model being described. Offered to amend; the answer:

> Yes - the layered approach seems more robust.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Auth design amended to layered. RC1-716 unchanged (Worker-level Okta OIDC + sessions, sole gate in local dev). New story RC1-717: Cloudflare Access application on the deployed hostname with Okta as the Zero Trust identity provider, plus Worker-side verification of the Access JWT so edge bypasses are rejected - gated on deploy authorization, free tier, captured as repeatable scripts. PRD authentication section rewritten to the two-layer model.

</details>

### 12. Start RC1-704 (new session)

> Implement RC1-704. Inspect the existing repository before scaffolding. Set up the Python Worker, React/Vite frontend, Cloudflare configuration, and GitHub Actions for pytest and the frontend build, without a deployment job. Exercise Python Durable Object SQLite access, Python Workflow creation/execution, and Workers AI inference with AI Gateway routing. Verify current official documentation and record actual results, limitations, and per-component TypeScript fallback criteria in ADR-001. Clearly identify any live checks blocked by account configuration or authorization.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Began RC1-704: inspected the repo (docs only so far), re-read the ticket, PRD, and approved plan before scaffolding.

</details>

### 13. Correction: keep prompt history current, in every session

> please remember to record all prompts to docs/prompt-history.md for this session and any session working on the cloudflare_tpm_agent repo.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Acknowledged; entries 12-13 recorded immediately and the standing rule extended to every session touching this repo.

</details>

### 14. Review feedback on the RC1-704 spike verdicts

> That's enough evidence to continue Python-first, with Workers AI integration still explicitly unverified. "Blocked" is the right verdict; changing languages wouldn't resolve missing authentication.
>
> I'd distinguish:
> - RC1-704 implementation complete: scaffold, spike code, and ADR are ready for review.
> - Live validation outstanding: Workers AI through AI Gateway, plus hosted deployment checks. The story shouldn't imply all three integrations passed.
> The next authorized AI check should:
> 1. Authenticate the CLI and identify the intended account.
> 2. Verify or create the intended AI Gateway within the agreed free-tier constraints.
> 3. Send one small inference request through the Python binding.
> 4. Confirm both the response and corresponding Gateway log entry.
> 5. Record the result in ADR-001.
> You can proceed with RC1-705's state and fixtures work while that check is pending. Keep mocked AI checks clearly labeled.
>
> Makes sense?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Agreed. ADR-001 amended on the open PR: status line now separates "implementation complete" from "live validation outstanding," and the five-step authorized AI check is recorded as the agreed protocol. Jira comment updated to the same framing. RC1-705 may start while the AI check waits for authorization.

</details>

### 15. PR #1 merged

> Ok. I merged PR #1. We'll start 705 in a new session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup run (main synced, story branch deleted, CI on main verified). RC1-704 closed; RC1-705 begins in a new session. This entry rides along uncommitted until the rc1-705 branch's first commit, since main never takes direct commits.

</details>

### 16. Start RC1-705 (new session)

> Implement RC1-705 using SQLite-backed Durable Object storage. Create the PRD's schema and deterministic fixture generator, including cross-epic dependencies, plausible history, sprint capacity, and seeded data-quality problems. Use a fixed seed and explicit reference date so repeated generation is byte-identical. Implement entity lookup, fuzzy search, dependency traversal in both directions, and history queries. Keep fixture generation separate from its storage sink for the future Jira export. Protect seed/reset operations and test persistence, queries, and reproducibility.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-705 implemented on branch `rc1-705-do-schema-fixtures`. Full SQLite schema in the Durable Object (epics, stories, dependencies, history, milestones, sprints, capacity, team, plus empty scenarios/proposals for RC1-707); deterministic generator in `src/program_fixtures.py` (33 stories, 5 epics, 24 dependency edges with cross-epic links and a 6-node transitive chain, 100 backdated history events, seeded imperfections) with a golden SHA-256 digest test; generation separated from sinks (`src/fixture_sinks.py`, `scripts/seed.py`); read APIs for entity lookup, fuzzy search, dependency traversal both directions, and history; admin seed/reset behind a bearer token that fails closed. 46 tests pass; live curl checks answered C1-C4 and C7, and the digest computed inside the DO matched the locally generated one byte for byte (after switching fixture numbers to ints - the RPC hop turns 3.0 into 3, recorded in ADR-001).

</details>

### 17. PR #2 merged

> ok. i merged pr #2.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-705 marked Done.

</details>

### 18. Session close

> ok. i'll start a new session for 706.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-705 Done. RC1-706 (scheduler) starts in a new session.

</details>

### 19. Start RC1-706 (new session)

> Implement RC1-706 using its updated scheduling conventions and acceptance criteria. Read the PRD and existing RC1-705 implementation first. Document assumptions, run the required tests, and preserve prompt history. Flag material conflicts before proceeding; do not deploy or change Cloudflare resources.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-706 implemented on branch `rc1-706-scheduler`: pure deterministic engine in `src/scheduler.py` (integer-minute effort, Mon-Fri calendar, resource-constrained day-by-day forecast with documented allocation order, dependency-only critical path/slack labeled separately, milestone forecasts with evidence completeness and labeled lower bounds, scenario support keeping target changes / finish delays / added effort distinct) and the documented days-to-minutes conversion from the RC1-705 store in `src/schedule_adapter.py` (round(days * 480); RC1-705 fixtures and golden digest untouched). Conventions plus an executable worked example in `docs/scheduling.md`. No material conflicts found; the one judgment call - RC1-705 data carries no explicit remaining effort, so in-progress fixture stories forecast as `incomplete` until `remaining_overrides` supply values - is documented as the convention working as intended. 41 new tests; full suite 87 passing. No deploy, no Cloudflare account access.

</details>

### 20. Remaining-effort fixtures (design discussion)

> Hmmm. I am uncomfortable with these fixtures lacking remaining effort and would like to address it before moving on. We should (1) Give most active fixture stories explicit, synthetic remaining-effort values, labeled as owner-provided estimates, (2) leave one or two missing to demonstrate uncertainty handling and risk surfacing, and (3) ensure at least one complete dependency chain has the estimates and capacity needed for a useful what-if forecast. We probably don't need to discard the existing fixture work. A deterministic supplemental fixture containing remaining-effort values can feed the adapter's override mechanism while preserving the original fixture digest. The application should eventually persist and audit changes to those values. I definitely don't want to infer remaining effort from elapsed time just to make the demo work. Supplying realistic synthetic inputs is seems appropriate. What do you think?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Plan endorsed with one refinement: store the owner reports in the Durable Object (a `remaining_reports` table, a compatible schema extension) rather than only a side file, so the DO stays self-contained for RC1-708 chat and RC1-707 gets the natural place to persist and audit changes (proposal updates append history events - noted for RC1-707's scope). Coverage proposal: owner reports for seven of nine active stories; PC-16 (stale) and PC-32 (unestimated) deliberately left unknown so C9 risk surfacing keeps real findings; Marcus becomes unknown-free, enabling the PRD's flagship "PC-23 slips a week" what-if through PC-23 -> PC-24. Recommended a second commit on PR #3 over a stacked or follow-up PR.

</details>

### 21. Remaining-effort fixtures (go-ahead)

> I agree with a second commit on PR #3.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Second commit on `rc1-706-scheduler`: deterministic owner-report fixture `src/remaining_fixtures.py` (seven hand-chosen reports, own golden digest; PC-16 and PC-32 deliberately unreported), `remaining_reports` table seeded through the sink/DO/seed-script paths, adapter merges reports as explicit remaining effort with `remaining_source` provenance (`override` > `owner_report` > `done` > `estimate_default` > unknown) echoed by the engine. RC1-705 program fixture digest untouched (pinned by a test). What-if tests: a five-working-day PC-23 slip is absorbed by Marcus's other started work (empty downstream diff), a ten-day slip pushes PC-24. 11 new tests; suite at 98. RC1-707 scope gains the persist-and-audit line for remaining-effort changes.

</details>

### 22. PR #3 merged

> ok. i merged pr #3.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-706 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 23. Session close

> ok. i'll close this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-706 Done (engine + owner-report fixtures, PR #3 merged). RC1-707 (scenarios, proposals, apply Workflow, server-side roles) starts in a new session.

</details>

### 24. Start RC1-707 (new session)

> Implement RC1-707 against the existing store and scheduler. Preserve the distinction between target-date changes, reported finish delays, and added effort. Persist scenario inputs, including remaining-effort overrides, and bind proposals to an exact change set and source revision. Enforce viewer/planner/approver permissions in the Worker and Durable Object. Coordinate application through ApplyChangesWorkflow, with atomic state and audit updates in the Durable Object. Test stale-proposal rejection, duplicate application, Workflow retries, concurrent edits, and the permission matrix.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-707 implemented on branch `rc1-707-scenarios-proposals-roles`. Engine: `apply_scenario` gains a fourth distinct change kind, `remaining_overrides` (scenario-side explicit remaining effort; applied before added effort, ignored for done work). Store: `state_revision` counter, `finish_constraints` table (the persisted form of a reported finish delay), and proposal/scenario columns with idempotent migrations. New `src/auth.py` (HMAC-signed sessions, three seeded demo users, fail-closed) and `src/change_control.py` (scenario CRUD, revision-stamped reproducible evaluations, proposals binding normalized changes + resolved absolute mutations + computed impact to a `base_revision`, and the validate/snapshot/apply pipeline - atomic validate-then-write in one synchronous DO call, idempotent per apply_id, stale marking with audit). Worker routes for auth/whatif/scenarios/proposals; every route session-gated, roles enforced in the Worker and re-verified inside the DO; ApplyChangesWorkflow made real. The first live apply failed with SQLITE_CONSTRAINT_FOREIGNKEY - the DO's SQLite enforces foreign keys, stdlib sqlite3 does not by default - caught exactly by the precondition re-check (proposal marked stale, nothing half-applied silently); fixed by dropping the team FK on `remaining_reports.reported_by` (rebuild migration), FK-safe scenario deletion, and `PRAGMA foreign_keys = ON` in every test adapter; recorded in ADR-002. 107 new tests (suite 205): permission matrix, proposal lifecycle, stale rejection, duplicate application, Workflow-retry replay, concurrent approvals, tamper detection. Full flow verified live under `wrangler.offline.jsonc` (no Cloudflare account access): seed -> demo logins -> viewer 403 -> flagship what-if -> proposal -> approver apply via Workflow -> audit trail -> live stale + duplicate rejections.

</details>

### 25. Review pushback: atomicity vs stale detection

> One thing making me hesitant to merge... You describe the final apply as atomic, but also describe a failed apply leaving a partial attempt that the next precondition check detected.
>
> Those are different guarantees:
> - Stale detection prevents a retry from continuing against unexpected state.
> - Atomicity ensures a failed apply leaves no partial changes in the first place.
> A synchronous DO call alone doesn't establish rollback across multiple SQL statements. Review should verify that mutations, revision increment, applied marker, and audit events share a transaction. Add a failure-injection test that raises after the first write and confirms that all state remains unchanged, then verify a retry applies exactly once.
>
> Dropping the team-member foreign key is reasonable if authenticated actors aren't necessarily members of the scheduled team. Keep a stable authenticated actor identifier in the audit trail.

<details>
<summary>Outcome and verification</summary>

*Outcome:* The critique was correct: the synchronous DO call gave isolation, not atomicity, and the ADR had labeled the gap "residual risk" while the module docstring still said "atomic". Fixed on the same PR: the db adapter protocol gains `transaction(fn)` - `storage.transactionSync` in the Durable Object (a Python callable through the FFI, with typed exceptions preserved across the boundary), BEGIN/COMMIT/ROLLBACK semantics in the sqlite3 test twin (per-exec autocommit suspended inside a transaction). `apply_finish` now commits mutations, their history events, the revision bump, the applied marker, and the audit event as one transaction; proposal creation, rejection, and stale marking wrap their write pairs the same way. New failure-injection test: an injected exception after the first write leaves every row, the revision, the status, and the history untouched, and a retry of the same apply_id then applies exactly once (plus a direct rollback test on the adapter twin). Live under the offline config: create/apply/stale paths all exercised through transactionSync (PRP-1 applied with revision 1 -> 2, PRP-2 stale with audit). ADR-002 rewritten to state the two guarantees separately and record the verification split (our rollback logic proven on the sqlite twin; the DO engine's rollback rests on Cloudflare's documented transactionSync contract). Audit events already carried the stable session uid as actor; the ADR now says so explicitly. Suite: 207 passing.

</details>

### 26. PR #4 merged

> ok. i merged pr #4.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-707 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 27. Session close

> ok. i'll start a new session for 708.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-707 Done (scenarios, proposals, transactional apply pipeline, server-side roles; PR #4 merged). RC1-708 (grounded chat) starts in a new session; it will need the authorized Workers AI + Gateway live check from ADR-001.

</details>

### 28. Start RC1-708 (new session)

> Implement RC1-708 using Llama 3.3 on Workers AI through AI Gateway, with configurable model and gateway IDs. Reuse store queries and deterministic scheduler results for C1–C11. Support fuzzy ticket references and conversational follow-ups, clarify ambiguous schedule changes, and return evidence alongside answers. Preserve forecast assumptions and incomplete-data reasons in the narrative. Validate citations and tool inputs, treat ticket text as untrusted, and prevent direct model writes to committed state. Keep the request contract reusable by Slack. Clearly report any live inference verification still blocked by authorization.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-708 implemented on branch `rc1-708-grounded-chat`. New pure module `src/chat.py`: deterministic intent routing to C1-C11, reference resolution (explicit keys, milestone/member/epic names, fuzzy search with a confidence margin and clarification on ties, follow-ups from client-echoed conversation context - revalidated as untrusted), evidence retrieval through the existing store queries, and every date/number from the deterministic scheduler; schedule-change phrases parse into the engine's four distinct change kinds, with ambiguous wording ("takes another week") answered by a clarification offering the distinct interpretations. `POST /api/chat` (session-gated, surface-agnostic body of message/conversation/as_of) gathers evidence read-only inside the Durable Object, then narrates with Llama 3.3 on Workers AI via AI Gateway - model and gateway ids moved out of code into wrangler `vars`. Narration is validated: every bracketed citation must name a record id present in the evidence (ticket prose is framed as untrusted data and cannot mint citations), and invalid or absent model output falls back to a labeled deterministic rendering that preserves forecast assumptions, incomplete-data reasons, and lower-bound labeling. Empty evidence refuses. The model never writes: the one write a chat turn can trigger is proposal creation (C6), from the pre-validated change set via the existing audited path, planner-gated in Worker and DO; viewer attempts get a grounded refusal. 31 new tests (suite 238). Verified live under the offline config: all C1-C11 grounded with citations, follow-up resolution, ambiguity clarification, viewer-refused/planner-created PRP-1 via chat. The Workers AI live inference check remains blocked on account authorization (ADR-001 updated); deterministic narration is labeled as such in `model.narrator`.

</details>

### 29. Review pushback: grounding, propose authorization, free-form coverage

> Three things for consideration: (1) Citation validity isn't factual grounding. A model can cite a real ticket while inventing its completion date. Test answers that contain valid citations but contradict the evidence, especially dates, estimates, and forecast completeness, (2) Apply that change" must reference an exact scenario. Revalidate client-echoed changes, authorization, and source revision server-side before creating the proposal. The wording alone shouldn't authorize applying it, and (3) Free-form language needs coverage beyond the demo script. Deterministic intent routing is reasonable, but test paraphrases, ambiguous references, and unsupported requests so they don't silently route to the wrong capability.

<details>
<summary>Outcome and verification</summary>

*Outcome:* All three addressed on the same PR. (1) `validate_narration` now checks facts, not just citations: every ISO date and standalone number in the narration must appear in the evidence (collected from values and prose; signed values contribute absolute forms), non-ISO dates are refused outright since they cannot be checked, and an evidence payload carrying an incomplete or lower-bound forecast requires a caveat in the answer - scoped per intent so a diff-only what-if answer is not forced to caveat unrelated milestones. The system prompt tells the model its output is checked and discarded on mismatch; the deterministic rendering satisfies the rules by construction (status-report counts moved into the evidence so no rendered number is derived). The pre-existing test that accepted "[PC-1] is 44.4% complete" against a 55.6% rollup - exactly the gap named - now rejects it. (2) "Apply that change" binds to the exact evaluated change set: each response's context now carries the `state_revision` it was computed at; on propose, the client-echoed change set is re-normalized server-side inside the DO and is honored only while that revision still matches the store - otherwise a clarification asks for a fresh what-if and nothing is created. A context without a revision stamp is treated as stale. Authorization unchanged and re-verified (planner in Worker and DO; wording never applies anything - apply stays on the approver route). (3) Router hardened and covered beyond the demo script: new `mutation` intent intercepts direct edit requests ("mark PC-23 as done", "delete", "reassign") with a read-only refusal, or - when the request parses into a supported change kind ("move PC-27's due date to 2027-01-15") - a redirect offering the what-if/proposal flow; paraphrase keywords added (stuck/holding up -> dependencies, overloaded/workload -> risks, on time/on schedule -> forecast, exec summary -> status report). Parametrized paraphrase tests, ambiguous-reference clarification, and unsupported-request refusals added. 27 new tests; suite 265. Re-verified live under the offline config: mutation refusal and redirect, fresh-revision propose (PRP-1 with the exact change set echoed), tampered-revision propose refused with the revision mismatch named, paraphrases routing correctly.

</details>

### 30. Review refinement: consistency filter, not factual verification

> Ok. I like those changes. One more thing to consider though: Checking whether a date or number appears anywhere in the evidence doesn't verify its relationship to a claim. The model could assign PC-12's valid date to PC-23, or swap two valid percentages. Document this as a consistency filter rather than full factual verification. Add a regression case using swapped facts; stronger enforcement would bind claims to specific record fields or render critical facts deterministically.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Semantics documented honestly and pinned. `validate_narration` is now described everywhere as a *consistency filter*: it bounds which facts a narration can state (membership in the evidence) but not whose they are - swapping two valid values between records passes. The module docstring, the function docstring, and the README all say so explicitly, name the mitigations (the structured evidence payload rides with every answer for the UI's deterministic evidence panel, and the fallback renders every critical fact from the record it belongs to), and record the stronger-enforcement options for if misattribution is observed: binding claims to the evidence subtree of the records cited per sentence, or rendering critical facts deterministically with the model narrating around them. Two pinned regression tests document the boundary - one record's valid due date attributed to another passes, two epics' percentages swapped pass, while the same claim with an out-of-evidence percentage still fails - so any future change to the filter's semantics breaks a test and forces the documentation to move with it. Suite 267.

</details>

### 31. PR #5 merged

> Ok. I merged pr #5.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-708 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 32. Session close

> i'll start 709 in a new session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-708 Done (grounded chat with consistency-filtered narration, revision-bound propose, hardened routing; PR #5 merged). RC1-709 (chat UI) starts in a new session; the Workers AI live inference check stays queued behind deploy/login authorization (ADR-001).

</details>

### 33. Start RC1-709 (new session)

> Implement RC1-709 using the current PRD, Jira criteria, and RC1-708 API contract. Build authenticated chat with clickable citations and an evidence panel rendering authoritative facts separately from prose. Label demo mode and deterministic fallback responses, preserve backend revision context, and handle clarifications and errors. Leave Okta and full scenario review to their assigned stories. Test the browser flows, maintain prompt history, and do not deploy.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-709 implemented on branch `rc1-709-chat-ui`: the placeholder SPA becomes a chat view over the RC1-708 contract. Login screen offers the three seeded demo users with a demo-mode banner that names RC1-716 as its replacement; the roster is display-only and every permission decision renders from server responses (viewer "propose" shows the server's refusal; no client-side gating). Answers render with citation chips: a bracketed id becomes clickable only when the backend listed it in `citations`, so the model cannot mint a reference, and clicking fetches `GET /api/entity/{key}` into a record inspector (ids without a record view, like proposals, fall back honestly to the evidence). The evidence panel renders each answer's `evidence` payload as a generic fact tree, labeled as the authoritative, deterministically computed half of the answer, separate from the narrated prose. Every answer carries its narrator chip - Workers AI model id, or "deterministic rendering - no model" with the backend's note/fallback reason displayed. Prior turns echo back verbatim with each response's `context` (entities + `state_revision`), keeping follow-ups and revision-bound propose intact; clarifications render their options as buttons whose click sends the documented phrasing for that option shape (label for record picks, "what if ..."/"propose this change: ..." for the redirect options). Errors: network failures banner without losing the transcript, mid-session 401 drops to the login screen with an expiry notice. 12 vitest unit tests on the pure helpers wired into the CI web job before the build. Browser-verified against local dev (offline config, seeded fixtures): C1-C4 from the UI, citation click opening PC-1, ambiguous what-if -> clarification -> option click -> diff, follow-up resolution, planner propose creating PRP-1 at base revision 1, viewer refusal, logout and session expiry. Two layout bugs found and fixed live: nested evidence values collapsing to one character per line, and the page body scrolling instead of the transcript (which also kept auto-scroll from engaging). No deploy.

</details>

### 34. Review: identity boundary on the chat state

> One check to retain: logout or session expiration should clear the previous user's transcript, evidence inspector, and follow-up context before another user signs in. Preserving a transcript after a network error is appropriate; carrying it across identities is different.

<details>
<summary>Outcome and verification</summary>

*Outcome:* The invariant held, but only structurally - `Chat` happens to unmount while the login screen shows, which destroys its state - so it is now stated and pinned. `Chat` is keyed by the signed-in user's id with a comment naming the guarantee, so chat state can never survive into another user's session even if a future layout keeps the component mounted across a session change. Three component regression tests (React Testing Library under jsdom, API module mocked) pin the boundary from the user's side: build viewer state worth leaking (a transcript turn with follow-up context and an open evidence inspector), end the session by logout in one test and by a mid-send 401 in the other, sign in as the planner, and assert the transcript and inspector are gone, the empty-transcript starters are back, and the next `POST /api/chat` carries an empty `conversation` - no echoed entities or state revision from the previous identity. A third test pins the stated contrast: a network error (status 0) keeps the same user's transcript, because that is a retry situation, not an identity boundary. Suite 15 (12 helper + 3 component); build green; second commit on PR #6.

</details>

### 35. PR #6 merged

> ok. i merged pr #6.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-709 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 36. Start RC1-710 (new session)

> Implement RC1-710 using the current PRD, Jira criteria, and existing scenario/proposal APIs. Add the program board, baseline-versus-scenario comparison, and approver review flow. Show forecast assumptions and incomplete data, handle stale proposals, and verify applied changes appear in the board and audit history. Reuse existing authentication and preserve identity-boundary state clearing. Maintain prompt history, test the full browser flow, and do not deploy.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-710 implemented on branch `rc1-710-board-review`. Backend: one new read model, `GET /api/board` (`src/board.py`, pure, 9 pytest cases on the sqlite3 twin) - epics with stories merged with the deterministic forecast (start/finish, completeness with reason and assumption codes, critical-path membership and slack), dependency edges with unresolved blockers, milestone forecasts with lower-bound labeling, capacity warnings, all stamped with `as_of_date` and `state_revision`; and proposal impact now stores baseline/scenario critical-path membership, because the Jira rule requires the diff view to show critical-path movement and the full runs are not persisted on a proposal. Scenario and proposal routes reused unchanged. Frontend: the SPA becomes a four-tab workspace (Chat, Board, Scenarios, Proposals) keyed by user id, extending the RC1-709 identity boundary to board cache, builder rows, and proposal selection (new component regression test; suite 24 vitest + 276 pytest). The scenario builder covers the four change kinds (days converted to engine minutes in a tested pure helper that refuses bad rows); the shared diff view renders milestone movement, critical-path entered/left, per-story movement with calendar-day deltas, engine notes, and an explicit "absorbed" statement when nothing moves. The review screen shows requested changes, the exact resolved mutations, the stored impact, and the proposal's audit history; approve/apply polls the Workflow to its terminal state; open proposals with an outdated base revision are flagged before the click. Browser-verified full loop (offline config, seeded fixtures): planner built the flagship PC-23 ten-working-day slip, saved SCN-1, evaluated it (PC-23 +14 calendar days, PC-24 pushed +2, milestones hold, critical path unchanged), proposed PRP-1; planner's apply attempt rendered the server's 403 verbatim; approver applied PRP-1 (revision 1 -> 2) and the board refetched showing the moved forecasts with the apply and its mutation in recent activity; applying PRP-3 then attempting PRP-2 exercised the stale path (pre-click warning naming revisions 2 -> 3, server 409 rendered, status stale, audit event); PRP-4 rejected with a note. No deploy.

</details>

### 37. PR #7 merge decision + UI follow-up tickets

> Ok. This is ok for a first pass, and I will merge the commit. Still, we need to make significant UI changes that are out of 710's scope. For instance, I want the aesthetics/color paletter to match my personal website (hihelloreid.com), want the chat to always be available, etc... I created these tickets to capture all of the changes:
>
> | Ticket | Scope |
> |---|---|
> | RC1-718 | Board hierarchy and visual foundations |
> | RC1-719 | Scenario and proposal workflow |
> | RC1-720 | Persistent Copilot panel |
> | RC1-721 | Evidence views and answer formatting |
>
> We'll do 718 next in a new session. Make sense?

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-710 accepted as a first pass; PR #7 merged. UI refinement is split into four follow-up stories: RC1-718 (board hierarchy + visual foundations, including matching the hihelloreid.com palette), RC1-719 (scenario/proposal workflow), RC1-720 (persistent Copilot chat panel available from every view), RC1-721 (evidence views and answer formatting). RC1-718 starts next, in a new session. Post-merge cleanup after the merge: main synced, story branch deleted, CI on main verified green, RC1-710 marked Done. This entry rides along uncommitted until the next story branch's first commit.

</details>

### 38. Correction: the UI-directions PDF is attached

> They each have the attachment. I think the Atlassian API doesn't handle attachments (uploading, seeing) very well.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Confirmed via the plain Jira REST API (`fields=attachment`): the Rovo MCP search result simply does not surface attachments, and the earlier "not attached" observation was wrong. Memory corrected with the REST recipe for fetching the design PDF at the start of the RC1-718 session.

</details>

### 39. Start RC1-718 (new session)

> Implement RC1-718 using its acceptance criteria and attached Program Copilot — UI directions.pdf. Read the PRD, existing frontend, and repository instructions first.
>
> Focus on board hierarchy, milestone status vocabulary, risks versus data gaps, collapsible epics, readable activity, provenance, and shared visual foundations. Treat mockup data as illustrative. Preserve deterministic calculations, incomplete/lower-bound caveats, and the distinction between dependency-only critical path and resource-constrained forecasts.
>
> Keep scenario redesign, persistent Copilot, and evidence-view redesign in their separate tickets. Record shared UI decisions in docs/ui-decisions.md and update prompt history. Run appropriate tests and verify desktop and narrow layouts in the browser. Open a PR with verification evidence and move RC1-718 to In Review. Don't deploy or access the Cloudflare account.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-718 implemented on branch `rc1-718-board-ui-foundations`, frontend-only - the engine, board payload, and narration validator are untouched (276 pytest unchanged and green). Shared visual foundations in `web/src/app.css`: off-white/ink palette with exactly two accent roles - blue #0F62FE for "look here / act here" (links, citations, primary actions, the critical-path marker - never a status) and orange #B54708 as the only "bad" color, reserved for risk to a date; Space Mono bundled locally; uppercase section labels over a 2px ink rule; selected tabs filled black; the demo banner became a full-width ink bar. The board is overview-first: deterministic program summary and always-visible provenance line ("dates computed by the scheduling engine, not the AI"), milestone cards speaking the four-state vocabulary (On track / Late / Unknown / Late, more unknown - mapped from engine fields in a vitest-pinned helper; incomplete forecasts render "not available" plus a labeled "≥ date, from known work only" lower bound), Needs attention split into Risks (overcommitment, forecasts past due, overdue) versus Data gaps (grouped by the engine's reason codes, with the downstream `upstream_forecast_incomplete` shadow excluded), collapsible epics (attention epics open, quiet ones one-line) with a timeline view (engine dates only; blue = dependency-only critical path with the capacity-constrained caption spelling out the distinction; orange due ticks; "no forecast: reasons" instead of invented bars) and the full RC1-710 table one toggle away, activity as readable sentences with an apply's raw mutation events folded under the proposal headline, and a technical-details disclosure that names fixture seed/digest/schema version as payload gaps rather than computing stand-ins. Shared rules recorded in docs/ui-decisions.md, including the mockup conflict call (page 1 shows ON TRACK in blue; the color-system page says blue is never a status - the system page wins). Suites 276 pytest + 48 vitest (19 new helper tests, 5 Board component tests pinning the four states, lower-bound rendering, and collapse). Browser-verified desktop and 430px narrow: unknown milestones live, then a finish-delay proposal (PC-17 not before Jan 20) built, proposed, and applied through the restyled Scenarios/Proposals views flipped telemetry-ga to "Late, more unknown" on the board at revision 4 with its risk row and grouped apply activity; complete-forecast states are pinned by component tests because the seeded program's deliberate C9 imperfections keep every milestone incomplete live. Two bugs found in the browser and fixed with regression cover: "estimate noned → 4d" on a null old value, and date labels clipped inside narrow timeline bars. No deploy.

</details>

### 40. PR #8 merged

> looks good. i merged pr #8

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-718 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 41. Session close

> ok. closing this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-718 Done (overview-first board, four-state milestone vocabulary, risks-vs-gaps split, collapsible epics with timeline/table views, readable activity, and the shared visual foundations in docs/ui-decisions.md; PR #8 merged). RC1-711 (quickstart baseline) starts in a new session, then RC1-719, with RC1-721 before RC1-720 if time permits. The Workers AI live inference check stays queued behind deploy/login authorization (ADR-001).

</details>

### 42. Start RC1-711 (new session)

> Implement RC1-711 using its Jira acceptance criteria. Read the PRD, repository instructions, and current implementation first, including the merged RC1-718 UI.
>
> Create a concise README and reviewer quickstart covering setup, configuration, local startup, fixture seeding, demo users/roles, architecture, and tests. Include a reproducible walkthrough: ask a question → simulate a slip → review the diff → propose → approve → verify the board and history.
>
> Verify the quickstart from a clean local setup without disturbing existing development data. Clearly distinguish verified functionality from outstanding live Workers AI/AI Gateway checks, and explain deterministic fallback, demo authentication, and known limitations. Document required secrets by name only.
>
> Update prompt history, open a PR with verification results, and move RC1-711 to In Review. Don't deploy or access the Cloudflare account.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-711 implemented on branch `rc1-711-docs-quickstart`, docs-only. The README was rewritten reviewer-first: a ~5-minute quickstart (clone, frontend build, `.dev.vars` by secret name only, offline dev server, deterministic seeding), a six-step UI walkthrough (question → slip → diff → proposal → approval → board/history verification), explicit "verified vs outstanding" and known-limitations sections distinguishing the locally verified deterministic system from the Workers AI / AI Gateway live checks that remain blocked on account authorization, demo-authentication and deterministic-fallback explanations, and a configuration table naming `ADMIN_TOKEN` and `SESSION_SECRET` without values. New `docs/architecture.md`: mermaid system diagram, the assignment's four-component mapping, design rules, the pure-module pattern, the API surface and chat contract (moved out of the README), and the curl version of the walkthrough. Verified from a true fresh clone in a scratch directory with its own state: build, server start, seed (golden digests matched, revision 1), chat C1 and the what-if slip, scenario SCN-1, proposal PRP-1 (planner apply = 403), approver apply to `applied` (revision 1 → 2), board and history reflecting the change, 276 pytest + 48 vitest green, and a browser pass confirming the walkthrough's labels (Demo Planner, Evaluate what-if, Save as scenario, Propose this change set). Redaction pass over this file found no secrets or sensitive data to redact. No deploy, no Cloudflare account access.

</details>

### 43. PR #9 merged

> looks good - i merged pr #9.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-711 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 44. Session close

> ok. closing this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-711 Done (reviewer-first README with the 5-minute quickstart and six-step walkthrough, docs/architecture.md with the system diagram and assignment component mapping, prompt-history redaction pass clean; PR #9 merged, verified from a fresh clone). RC1-719 (guided scenario/proposal workflow) starts in a new session, then RC1-721 before RC1-720 if time permits. The Workers AI live inference check stays queued behind deploy/login authorization (ADR-001).

</details>

### 45. Start RC1-719 (new session)

> Implement RC1-719 using its Jira acceptance criteria and attached Program Copilot — UI directions.pdf. Read the repository instructions, PRD, and docs/ui-decisions.md first; reuse RC1-718's shared visual foundations.
>
> Build the define → review → save/propose flow, with assumptions above impact, a date picker and explicit Evaluate action, before/after timelines, and clear proposal review. Explain role-disabled actions while preserving server authorization, revision/stale checks, the four distinct change kinds, and incomplete/lower-bound caveats. Use existing engine results and diffs.
>
> Keep automatic previews, hover evaluation, chat editing, persistent Copilot, and evidence-view redesign out of scope. Run appropriate tests and browser-verify desktop and narrow layouts, including the full approval loop, stale proposals, and unauthorized actions. Update affected quickstart instructions and prompt history.
>
> Open a PR with verification evidence and move RC1-719 to In Review. Don't deploy or access the Cloudflare account.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-719 implemented on branch `rc1-719-scenario-workflow`, frontend-only - the engine, diffs, change-control backend, and narration validator are untouched (276 pytest unchanged and green). The Scenarios tab became a guided define → review → save/propose flow: a stepper naming the three steps, numbered change cards with the four change kinds as four distinct add buttons (nothing converts between kinds), the finish-delay card offering working days or a date picker, and an explicit Evaluate action (the mockup's live preview and calendar-hover evaluation stay deferred per the ticket). The review step opens with "Assumptions behind these dates" - the scenario run's assumption codes with the stories/milestones they cover, the incomplete-forecast caveat naming lower-bound milestones in the risk color, and the diff's side-effect notes - then milestone movement rows (ISO dates, `≥` lower bounds, "no change" said explicitly, late moves in orange), before/after dependency-only critical-path chips labeled as separate from the capacity-constrained forecast, before/after story timelines (outlined baseline bar over filled scenario bar, blue fill = dependency-only critical path, calendar-day deltas), and the exact field changes one disclosure away. Step 3 splits "Save as a draft" (nothing on the board changes) from "Propose to approvers" (binds to the evaluated revision); a re-evaluation warning appears when the board revision moves past the evaluation. Proposal review got the matching treatment: base-rev-vs-current line, impact-if-approved milestone cards from the stored diff, critical-path sentence, "Exact changes on apply · N" table, a decision box whose explainer names the revision check, snapshot, and transaction, and an audit trail in readable sentences. Role-disabled actions explain why via a mirrored role matrix (`scenarioLib.ROLE_RANK`) that only ever disables; the server re-checks every request. New pure helpers in `web/src/scenarioLib.ts`; suites 276 pytest + 70 vitest (11 scenarioLib, 6 Scenarios, 5 Proposals component tests pinning assumptions-above-impact ordering, role gates, and stale pre-flagging). Browser-verified offline on desktop and a real 426px viewport (same-origin iframe, since the full-screen window refused resizing): viewer evaluates but sees Save/Propose disabled with the reason (and an absorbed change renders its explicit absorbed line), planner created SCN-3/PRP-6/PRP-7 with planner's direct apply API call returning the server's 403 verbatim, approver applied PRP-6 (revision 4 → 5, board and audit trail reflect it), PRP-7 was pre-flagged "built on rev 4" and its apply returned the 409 verbatim before flipping to stale. One pre-existing nit fixed: hovering the selected tab rendered its label ink-on-ink. README walkthrough steps 3-5 updated to the new flow. No deploy, no Cloudflare account access.

</details>

### 46. PR #10 merged

> i merged pr #10

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-719 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 47. Session close

> ok. closing this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-719 Done (guided define → review → save/propose scenario workflow with assumptions above impact, before/after timelines, clear proposal review, and role-disabled actions that explain themselves while the server stays authoritative; PR #10 merged, CI on main green). RC1-721 (evidence views + answer formatting) starts in a new session, then RC1-720 if time permits. The Workers AI live inference check stays queued behind deploy/login authorization (ADR-001).

</details>

### 48. Start RC1-721 (new session)

> Implement RC1-721 using its Jira acceptance criteria and attached Program Copilot — UI directions.pdf. Read repository instructions, the PRD, and docs/ui-decisions.md; reuse the existing visual foundations.
>
> Build question-specific evidence views for story facts, epic comparisons, dependency chains, and scenario before/after results. Present concise answers alongside authoritative structured facts, one provenance/narrator tag, and collapsible raw details. Preserve citation restrictions, record attribution, incomplete/lower-bound caveats, and the distinction between dependency-only critical paths and resource-constrained forecasts. Format structured dates in the UI; leave the backend narration validator unchanged.
>
> Provide a readable fallback for unrecognized evidence shapes. Keep persistent Copilot and scenario editing out of scope. Run appropriate tests and browser-verify representative question types, deterministic fallback, incomplete forecasts, clickable citations, and desktop/narrow layouts.
>
> Update affected documentation and prompt history. Open a PR with verification evidence and move RC1-721 to In Review. Don’t deploy or access the Cloudflare account.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-721 implemented on branch `rc1-721-evidence-views`, frontend-only - the chat API, evidence payloads, and the narration validator are untouched (276 pytest unchanged and green). A new pure module `web/src/evidenceLib.ts` classifies each answer's evidence into a question-shaped view (rendered by `web/src/EvidenceView.tsx` in the evidence panel): a story fact grid (status/owner/epic/due/forecast/estimate, with a past-due calendar delta in the risk color), an epic comparison table in store order (the mockup's risk ranking stays deferred as flagged needs-scope), an indented dependency tree with unresolved keys and past-due markers, scenario before/after rows (`before → after` dates with calendar-day moves, known-work bounds kept as `≥ … lower bound only`, the absorbed case said explicitly, the created proposal named on propose turns), milestone forecasts reusing the board's four-state vocabulary (incomplete renders "not available" plus `≥ date from known work only` and the engine's reason codes), and the critical path with per-item slack and the engine's dependency-only note verbatim - keeping it distinct from the capacity-constrained forecasts. Every builder checks the payload shape field by field and returns null on anything unexpected, so unknown evidence shapes fall back to the readable fact tree (history and risks render that way today); when a view does render, the same tree sits behind a closed-by-default "Raw evidence" disclosure, and the backend-provided citations render as a clickable Sources row. Record keys in views are clickable only when listed in the response's `citations`. Each answer now carries exactly one provenance/narrator tag (`computed`, `AI-narrated · <model>` in blue, `refused` in the risk color, `needs clarification`, `not grounded`) plus an always-visible "as of · revision · sources" line; intent, narrator rationale (the why-no-model note said once), model/gateway ids, token usage, and the fixture-seed/digest/schema payload gap moved under a per-answer Details disclosure. Dates from structured fields format as "Jan 21" (year added across a year boundary) with the ISO value in the title attribute; narrated prose keeps ISO dates and the validator is not loosened. Suites: 276 pytest + 99 vitest (21 evidenceLib: classification per intent, date formatting, provenance tag, shape-mismatch fallbacks; 8 EvidencePanel component tests pinning citation gating, closed raw details, incomplete-forecast caveats, ≥ lower bounds, and the fact-tree fallback). Browser-verified offline against the live demo state (revision 5) on desktop and a 430px same-origin iframe: timeline/story facts, program overview comparison, PC-24 dependency chain, "PC-23 slips 10 working days" before/after (march-launch `≥ Jan 4 → ≥ Jan 18 +14d lower bound only`), milestone forecasts with telemetry-ga "Late, more unknown" in orange, critical path with the dependency-only caveat, history fallback tree, a delete refusal, citation click opening the PC-26 inspector, and the Details and Raw evidence disclosures. docs/ui-decisions.md gained the RC1-721 section; README walkthrough step 1 updated. No deploy, no Cloudflare account access.

</details>

### 49. Review feedback: neutral provenance tags

> One change before I merge... "refused" shouldn't use orange. RC1-718 reserved orange for risk to a date; use a neutral treatment with an explicit "Refused" label. Likewise, blue on "AI-narrated" would conflict with its action/attention role—neutral provenance labels would keep the vocabulary a bit more consistent. Understand?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Second commit on PR #11. All provenance tags are now neutral ink - `refused`, `AI-narrated · <model>`, `computed`, `needs clarification`, `not grounded` share one quiet treatment, and the refusal bubble's border changed from orange to strong ink: the explicit word carries the meaning. Orange stays reserved for risk to a date and blue for look-here/act-here. docs/ui-decisions.md updated in both places (the palette table's risk row no longer lists refusals; the RC1-721 section records the neutral-tag rule and this review call). CSS-only plus docs; 276 pytest + 99 vitest green, frontend rebuilt, refusal re-verified in the browser with no orange anywhere.

</details>

### 50. PR #11 merged

> i merged pr #11

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-721 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 51. Start RC1-720 (new session)

> Implement RC1-720 using its Jira acceptance criteria and attached Program Copilot — UI directions.pdf. Read repository instructions, the PRD, and docs/ui-decisions.md; reuse existing visual foundations and evidence views.
>
> Keep one Workspace-mounted Copilot conversation across Board, Scenarios, and Proposals. Support minimize/restore, a new-answer indicator, explicit on-screen context, cited-record highlighting, and a usable narrow-screen layout. Preserve conversation and in-flight answers across navigation.
>
> Check the surface-agnostic chat contract before adding page context. Treat client context as untrusted and revalidate it server-side; don't silently override conversational references. Preserve clearing of transcript, evidence, and context on logout, session expiry, or identity change; network failures should retain the same user's conversation. Keep chat-based scenario editing out of scope.
>
> Run appropriate tests and browser-verify navigation persistence, minimized responses, contextual follow-ups, citation highlighting, identity isolation, and desktop/narrow layouts. Update affected documentation and prompt history. Open a PR with verification evidence and move RC1-720 to In Review. Don't deploy or access the Cloudflare account.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-720 implemented on branch `rc1-720-copilot-panel`. The Chat tab became a persistent "Ask Copilot" panel mounted once in the workspace beside Board/Scenarios/Proposals (Board is now the default tab), so one conversation, its evidence inspector, and in-flight answers survive navigation; minimizing hides the panel without unmounting it and a fixed pill shows a blue new-answer dot when a response lands while minimized (restoring clears it). The surface-agnostic chat contract was inspected first and grew one optional field: `page_context: {view, entity}` - the server (chat.gather) revalidates the entity against the store and consults it only as the lowest-precedence reference source, after explicit keys, named records, confident fuzzy matches, and conversational follow-up context; ambiguous messages still clarify, unknown explicit keys still refuse, and page context never carries a change set (7 new pytest cases pin the precedence; malformed page_context is a 400). On screen, a context line under the panel header says explicitly what rides along ("On the Board", "On an unsaved Scenarios draft (1 change) · PC-23", "On the proposal PRP-5 (applied) · PC-17"), built from what each tab reports - the entity is sent only when exactly one record is on screen (pure helpers in web/src/copilotLib.ts, vitest-covered). Board rows cited by the selected answer get a blue "◆ cited" chip and row tint, join the timeline spotlight so the fold never hides a citation, and collapsed epics count their cited stories. Narrow screens (≤900px) start minimized and open the panel as a full-viewport overlay. Identity boundaries re-pinned: the panel lives in the user-keyed workspace, and the existing App tests (updated for the new wire arg and default tab) plus two new RC1-720 tests cover minimize-during-pending with the indicator, navigation persistence, context switching per tab, and the unchanged network-failure behavior. Suites: 283 pytest (276 + 7) and 108 vitest (103 + cited-board and copilotLib tests). Browser-verified offline on desktop and a 430px same-origin iframe: navigation persistence, the delayed-answer indicator (fetch artificially slowed in-page to catch the in-flight state), the PC-23 draft contextual follow-up ("when will it finish?" as a first message grounding to PC-23), citation highlighting ("◆ 4 cited" on the epic header), proposal context line, logout → fresh planner session, and the narrow pill/overlay. Live API checks confirmed conversation-over-page precedence and the 400 on malformed page_context. docs/ui-decisions.md gained the RC1-720 section; docs/architecture.md documents the contract addition; README walkthrough step 1 names the panel. No deploy, no Cloudflare account access.

</details>

### 52. RC1-720 review: mid-flight context and overlay focus

> I just want to verify two things: (1) navigating during an in-flight request must not relabel its answer with the new page's context and (2) keyboard focus enters the mobile overlay, stays within it, and returns to the launcher when closed.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Second commit on PR #12. (1) held by construction - the wire `page_context` is serialized inside the send handler, so an in-flight request is immutable - but was unpinned: a new regression test navigates to Scenarios and points a draft at PC-9 while the answer is in flight, then asserts the single request carried `{view: "board", entity: null}` and only the next question picks up the scenario context; browser-confirmed by recording the request body through a delayed in-page fetch (sent on Board, tab switched mid-flight, recorded body still `view: "board"` while the answer rendered on Scenarios). Answers carry no page-context label of their own, so there is nothing to relabel; docs/ui-decisions.md now records send-time capture. (2) was a real gap - no focus management existed - and is now implemented in Chat.tsx: restoring from the pill moves focus to the composer, minimizing moves it to the launcher pill (both skipped on mount so the panel never steals focus), and a Tab/Shift+Tab trap wraps at the panel's first/last focusable only when the 900px overlay media query matches - the desktop rail stays in the page's normal tab order. Pinned by a vitest test under a mocked narrow matchMedia (open -> composer focused, Tab from last wraps to first, Shift+Tab from first wraps to last, Minimize -> pill focused) and browser-verified in the 430px iframe with real keystrokes: focus entered the composer on open, Tab from the input wrapped to the Minimize button, Shift+Tab wrapped back, a middle Tab stayed inside the panel, and closing settled focus on the pill (the first readback raced React's passive effect; a 300ms-settled read showed the pill focused). Suites: 283 pytest unchanged, 110 vitest. No deploy, no Cloudflare account access.

</details>

### 53. PR #12 merged

> ok. i merged #12.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-720 marked Done. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 54. Session close

> ok. closing this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-720 Done (persistent Copilot panel: one conversation across Board/Scenarios/Proposals, minimize with a new-answer indicator, send-time page context as the server's lowest-precedence reference source, cited-record highlighting, narrow-screen overlay with keyboard focus management; PR #12 merged, CI on main green). All five UI refinement stories (RC1-711, 718-721) are complete. Open threads: RC1-712/713 post-submission, RC1-714/715 observability, RC1-716/717 auth (deploy-gated), and the Workers AI live inference check queued behind deploy/login authorization (ADR-001).

</details>

### 55. Start RC1-726 (new session)

> Implement RC1-726 using its Jira acceptance criteria and ADR-001's authorization and verification protocol. Read repository instructions and the existing Workers AI / AI Gateway integration first.
>
> Verify live inference with the configured model and gateway, then exercise /api/chat and the UI to confirm actual model narration, valid citation IDs, and correct narrator labeling. Confirm the matching request appears in AI Gateway logs—successful inference alone doesn't prove gateway traversal.
>
> Verify inference failure and validator-rejected narration produce the labeled deterministic fallback. Distinguish controlled tests from live evidence. Preserve the validator and its documented limitations; make only necessary integration fixes.
>
> Record sanitized verification evidence and update ADR-001, the README's verified/outstanding section, and prompt history. Follow required authorization gates before live account actions. Open a PR with results and move RC1-726 to In Review only when its exit criteria pass. Don't deploy.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-726 executed on branch `rc1-726-live-ai-verification`, closing the AI seam. Reid authenticated interactively (GitHub sign-in + 2FA on the Cloudflare OAuth flow; the assistant never handles credentials), after which the ADR-001 five-step protocol ran against the real account: `wrangler whoami` confirmed the account, the `program-copilot` AI Gateway was created in the dashboard (free tier, request logging on, no cache/rate-limit/spend features), `/api/spike/ai` returned "ready" through the Python binding/FFI path (42/2 tokens, response id `chatcmpl-53c2a128-...`), and the matching event appeared in the gateway log (metadata id `01M8W4KQZ4RR27XSFTSH1BN7H3`, Workers AI Binding, token counts and timestamp second matching the response) - traversal proven by log content, not inference success. `/api/chat` and the browser UI then produced real model narration for the first time: `model.narrator: "workers-ai"`, the configured model and gateway ids, evidence-backed citation chips opening the record inspector, and the Details disclosure showing live token usage. Negative checks, each labeled: live inference failure (nonexistent model id → `AiError 5007` → labeled deterministic fallback with the reason) and the previously undocumented nonexistent-gateway case (fails outright with `AiGatewayError 2001`, no silent bypass); validator rejection exercised as a controlled condition over live inference (narration cap clamped to 10 tokens → truncated real model output carried no citations → rejected → labeled fallback), with the validator's unit behavior already pinned by pytest. A live instance of the documented consistency-filter limitation was observed and recorded (the model attributed the as-of date to PC-23's start; membership passed, attribution wrong) - the validator and its documented limits are deliberately unchanged. Only integration fix: the UI Details token row rendered live nested usage as "[object Object]"; primitive-only rendering extracted to a tested helper (suite 111 vitest, 283 pytest unchanged). ADR-001 (seam verdict PASS + full sanitized evidence), README verified/outstanding and known limitations, and architecture.md updated. All temporary test overrides reverted. No deploy.

</details>

### 56. RC1-726 review: deterministic critical facts, model explains around them

> The observed date misattribution warrants a follow-up fix. Previously it was a theoretical limitation; now the model has given a wrong answer about a core project fact. Documentation is useful, but I'd address it before submission. I prefer rendering critical dates, estimates, and statuses deterministically, with the model providing surrounding explanation. Add the PC-23 example as a regression case, and don't weaken the validator. Understand?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Second commit on PR #13. The answer architecture inverted: every critical fact (dates, estimates, statuses, counts) is now ALWAYS the deterministic rendering - the same `render_deterministic` text the offline config serves - and the model contributes only a short surrounding explanation appended beneath it (`chat.explanation_messages` receives the facts block so it knows what is already on screen; `chat.compose_answer` joins them). The explanation passes `validate_narration` byte-for-byte unchanged (nothing weakened) and then the new `chat.validate_explanation` rejects ANY model-stated date or standalone number - evidence-member or not - since the facts block already carries them all; a rejected explanation is dropped and the facts answer alone, with the reason in `model.fallback_reason`. The live PC-23 misattribution is regression-pinned exactly as it happened: "PC-23 started on 2026-12-01 [PC-23]." passes the membership filter (the documented, unchanged limitation) and is rejected as explanation. Five new pytest cases cover the regression, evidence-member numbers, not-weaker-than-narration, clean prose acceptance, and facts-first composition. UI: the provenance tag became `computed · AI-explained · <model>` ("AI-narrated" would overclaim now), and the Details narrator line explains the division of labor; docs/ui-decisions.md records the wording change. Live-verified against the real account and gateway: the composed answer renders the correct start (2026-11-25, stated by code) with a dateless, numberless model explanation beneath; the truncation clamp now legitimately passes (content rules, not completeness); and with the prompt temporarily inverted to restate facts (controlled condition over live inference), the real model's output was rejected live - `model explanation rejected: explanation stated a date` - leaving the labeled facts-only answer. Max narration tokens lowered 1024→256 to fit the explanation's job. Residual documented honestly in README/ADR: word-level prose claims (a status said in words) remain narration over evidence; the deterministic block and evidence panel stay authoritative. Suites: 288 pytest + 111 vitest. A stale pre-fix dev server holding port 8787 was caught by the `pgrep workerd` check before verification - the recorded gotcha paid off. No deploy.

</details>

### 57. PR #13 merged

> ok. i merged pr #13.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green. RC1-726 marked Done - the Workers AI / AI Gateway seam is live-verified and the deterministic-facts answer architecture is on main. This entry rides along uncommitted until the next story branch's first commit, since main never takes direct commits.

</details>

### 58. Session close

> ok. closing this session

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-726 Done (PR #13, two commits: the five-step live AI check - gateway created, traversal proven in AI Gateway logs, negative checks labeled live vs controlled - then the review-driven restructure: critical facts always rendered deterministically, model explanation only, no dates or numbers in model text, PC-23 misattribution regression-pinned, validator unchanged). All three ADR-001 seams now live-verified. Open threads: RC1-712/713 post-submission, RC1-714/715 observability, RC1-716/717 auth (deploy-gated) - RC1-716 is the suggested next story.

</details>

### 59. Start RC1-716 (new session)

> Implement RC1-716 using its Jira acceptance criteria. Read repository instructions, the PRD, and existing authentication, session, and role handling first.
>
> Add Okta OIDC authentication in the Worker so users must sign in to access the dashboard and chat APIs. Preserve server-enforced roles, stable audit identities, and session isolation. Secure the flow with state, nonce, PKCE, token validation, secure cookies, and CSRF protection. Keep demo authentication explicitly local-only; production must fail closed when configuration is missing.
>
> Verify login, logout, expiry, unauthorized requests, role enforcement, and clearing chat/evidence/context across identity changes. Distinguish mocked tests from live Okta verification. Keep Cloudflare Access configuration in RC1-717.
>
> Update setup documentation, the quickstart, and prompt history; document secrets by name only. Follow repository authorization gates for account changes. Open a PR with verification evidence and move RC1-716 to In Review when its exit criteria pass. Don't deploy.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-716 implemented on branch `rc1-716-okta-oidc`. New pure module `src/oidc.py` (authorization-code + PKCE helpers, hashlib/hmac/base64 only, per the repo's pure-module pattern): config/mode classification, Okta endpoint derivation (org vs custom authorization server), the RFC 7636 S256 challenge, a signed 10-minute login-transaction cookie carrying state + nonce + verifier across the redirect, pure-Python RS256 ID-token validation (alg pinned to RS256 before any cryptography, JWKS key by kid, full EMSA-PKCS1-v1_5 re-encoding compared with compare_digest, then iss/aud/exp/iat/nonce/sub), and groups-to-role mapping (defaults `program-copilot-viewer/planner/approver`, `OKTA_GROUP_*` overrides, highest rank wins, no mapped group = no session). The RC1-707 session substrate is unchanged - the session payload gained an optional display name and the Okta `sub` is the stable audit identity (live-verified: a scenario created through the DO's second enforcement layer carries `created_by: 00u-mock-okta-user`). Mode switch: Okta configured = demo login 403 AND previously-minted demo sessions rejected by both verifiers (`demo_allowed=False`); no Okta config = demo only on a local host; partial config or a non-local host = fail closed, no login path (`/api/auth/mode` reports which, and the login screen follows). Cookies are HttpOnly/SameSite=Lax (+Secure on https); a `Sec-Fetch-Site: cross-site` backstop 403s any browser-attributed cross-site mutation. Verification, explicitly split: 40 new pytest cases are MOCKED-identity (real RS256 signatures from a locally generated key via the new test-only `cryptography` dependency - token validation matrix, mode switch, transaction tamper/expiry/state-mismatch, role mapping for all three roles); the end-to-end flow ran live against `scripts/mock_okta.py` (a labeled mock IdP speaking Okta's endpoint shapes) by curl and in the browser - login redirect with state/nonce/S256 challenge, callback, session issue, all three roles plus the both-groups and no-group cases, forged state and missing-cookie rejection, authorization-code replay rejection, demo-session shutoff, viewer 403 on a planner operation, expired-session 401, unauthenticated 401s, non-local fail-closed, logout/re-login clearing the transcript. The LIVE Okta tenant walkthrough is outstanding: the tenant has no Program Copilot app yet, and creating one is an admin-gated account change, so it is documented (README app settings) rather than performed. README auth section + config table rewritten, architecture.md routes updated, ADR-003 records the decisions. Suites: 328 pytest + 115 vitest. No deploy, no Cloudflare account access, no Okta account changes.

</details>

### 60. RC1-716 review: supported crypto and CSRF coverage

> Two security concerns on my end... (1) Custom RSA verifcation: I prefer a supported cryptographic implementation where the Workers runtime allows it; passing signature tests alone isn't so foolproof. (2) - CSRF protection: rejecting Sec-Fetch-Site: cross-site is more of a backstop. Confirm protection also covers missing headers and same-site requests from another origin.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Second commit on PR #14. (1) The hand-rolled RSASSA-PKCS1-v1_5 implementation is GONE: `oidc.validate_id_token` now takes the signature verifier as an injected callable and keeps only orchestration (structure, alg pinned to RS256 before any cryptographic code, JWKS key selection, claim checks, nothing past a failed signature). The Worker injects the runtime's supported implementation - WebCrypto `crypto.subtle.importKey("jwk")` + `verify("RSASSA-PKCS1-v1_5")` in `entry._webcrypto_verify`, exceptions counting as failure - and tests inject an equivalent verifier built on `cryptography`, so signing AND verification in the suite both use a vetted library. New orchestration pins: the verifier is never invoked on alg/kid failures (an always-accepting verifier cannot rescue them), claims are never read when the signature fails (tampered signature + hostile issuer errors as "invalid signature"), async verifiers supported, JWK missing its modulus refused. The WebCrypto seam itself was verified LIVE against the mock IdP: a valid token signed in through the real workerd FFI path, and a deliberately signature-corrupted token (new `mock_tamper=signature` option in scripts/mock_okta.py) was rejected live with `?auth_error=invalid_id_token`. (2) The lone cross-site check was the gap named: it covered neither missing headers nor same-site-from-another-origin. Replaced by `auth.csrf_check` (pure, 12 new pytest cases), strictest evidence first: a present Origin must equal the request origin exactly - refusing cross-site, SAME-SITE sibling origins and other ports on the same host (which SameSite=Lax and Sec-Fetch-Site: same-site would both let through), and the literal "null", and winning over a lying Sec-Fetch-Site - else Sec-Fetch-Site must be same-origin/none (same-site now also refused), else a cookie-authenticated mutation FAILS CLOSED with a 403 naming the supported script path (Authorization: Bearer, which carries no ambient credential and is exempt; a legacy browser sending neither header is exactly one whose SameSite handling is unreliable). PATCH joined the guarded methods. The full matrix replayed live against the dev server (matching/evil/null/other-port Origin, same-site and missing headers with a cookie 403, Bearer with no headers 200) and the UI's own POSTs (chat, logout) browser-verified under the guard. ADR-003 sections 2 and 5 rewritten as review decisions; README and architecture.md updated. Suites: 344 pytest + 115 vitest. No deploy, no account changes.

</details>

### 61. Live Okta walkthrough + PR #14 merged

> Ok. I set up the app in the Okta admin UI and logged in as myself with positive results. I also merged pr #14.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-716 complete. The one outstanding item - the live Okta tenant walkthrough - passed: the Program Copilot OIDC app now exists in the tenant (created by the owner in the Okta admin UI; the assistant never touches the tenant) and a real end-to-end login against live Okta succeeded in local dev, exactly as the mock-IdP verification predicted, with no code change needed. Post-merge cleanup: main synced, story branch deleted, CI on main verified green, RC1-716 moved to Done. README and ADR-003 updated on a small docs branch to stop claiming the live walkthrough is outstanding (PR follows); this entry rides on that branch.

</details>

### 62. Session close

> i'll close this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-716 Done: Okta OIDC in the Worker (PKCE flow, WebCrypto-verified ID tokens, groups-to-roles, Okta sub as audit identity, demo mode local-only with fail-closed defaults, origin-evidence CSRF), PR #14 merged after two review rounds (supported crypto; CSRF coverage for missing headers and same-site-cross-origin), and the live Okta tenant walkthrough passed with no code change. Docs follow-up PR #15 (this branch) awaits merge. Open threads: RC1-714/715 observability, RC1-717 Cloudflare Access (deploy-gated), RC1-712/713 post-submission.

</details>

### 63. Start RC1-717 (new session)

> Implement RC1-717 using its Jira acceptance criteria. Read repository instructions, the PRD, ADR-003, and the existing Okta authentication first.
>
> Configure Cloudflare Access in front of the deployed app, using Okta as the identity provider. Preserve the Worker's OIDC sessions, role enforcement, and audit identities. Protect the dashboard and APIs, account for login/callback routes, and prevent alternate Worker hostnames from bypassing Access. Keep localhost development working.
>
> Prefer infrastructure as code and document required configuration and secrets by name only. Verify authorized access, denied access, the complete Okta login flow, logout behavior across both session layers, and direct-origin bypass protection. Clearly distinguish local/mocked checks from live deployed verification.
>
> Update architecture documentation, setup instructions, and prompt history. Follow repository authorization gates before deployment or Okta/Cloudflare account changes; prepare the configuration first. If live verification is blocked, document the remaining steps rather than claiming completion. Open a PR with verification evidence and move RC1-717 to In Review when its exit criteria pass.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-717 implemented on branch `rc1-717-cloudflare-access`, with the hard rule respected: NO deploy, NO Cloudflare or Okta account mutation - the edge half is prepared as code and the Worker half is shipped and verified. New pure module `src/access.py` (per the repo's pure-module pattern): Access configuration classification (absent = local dev, unchanged; partial = every request refused 503, fail closed, mirroring ADR-003; configured = enforce), team-origin/certs-URL derivation, and `validate_access_jwt` reusing ADR-003's hardened orchestration - `oidc.select_jwk` pins RS256 before any cryptographic code and picks the key by kid, the RSA check is the same injected supported implementation (WebCrypto in the Worker, `cryptography` in pytest), no claim read past a failed signature, then iss = team origin, aud must contain this app's AUD tag (a different Access app's JWT fails), exp/iat with shared leeway, and identity (`sub`, or `common_name` for Access service tokens - how seed.py and the parked synthetic will pass the edge; seed.py now sends `CF-Access-Client-Id/-Secret` when set). `entry._access_gate` runs before ROUTING on every request the Worker executes, with its own certs cache (1h TTL, refetch-once on unknown kid). Bypass hardening in config: `workers_dev: false`, `preview_urls: false`, and `run_worker_first: true` so the dashboard shell is gated by the Worker too, not just `/api/*`. Logout spans both layers: `/api/auth/logout` additionally returns `access_logout_url` (`/cdn-cgi/access/logout`) when Access is configured and the SPA navigates there after clearing the Worker session; local logout unchanged. Account configuration as code: `scripts/setup_access.py` declares the Okta IdP, the Access application (12h session, Okta-only, auto-redirect), and the allow policy (any Okta-authenticated identity; roles stay in the Worker), reconciles them idempotently by name via the Cloudflare API, PLANS by default and mutates only with `--apply` (gated), printing the AUD tag for `CF_ACCESS_AUD`. Verification, explicitly split: 20 new pytest cases are MOCKED-identity (config matrix, full JWT validation matrix against locally signed RS256 tokens, alg-confusion refused before the verifier, service-token identity); the enforcement ran LIVE-LOCALLY against `scripts/mock_access.py` (a labeled mock team serving certs + minting JWTs) through the real workerd/WebCrypto seam - no-JWT and garbage 403 on APIs AND the dashboard shell, tampered-signature/wrong-aud/wrong-iss/expired all rejected live, service-token accepted, admin seed refused without the JWT even with a valid ADMIN_TOKEN, demo login + seeded board + chat behind the gate, JWT alone still 401 (edge identity never replaces the Worker session), CSRF matrix unchanged, logout returning the Access logout URL, partial-config 503 that a valid JWT cannot open, and original `.dev.vars` restored with local dev verified unaffected. The LIVE edge half is outstanding and documented (ADR-004): the Access application cannot exist before deploy authorization. README auth/config/limitations updated, architecture.md diagram + API surface updated, ADR-004 records the decisions. Suites: 364 pytest + 115 vitest. No deploy, no account changes.

</details>

### 64. RC1-717 live edge verification (post-deploy)

> Ok. I merged #16. I also went ahead and did my part of the setup in the Cloudflare UI. The Cloudflare infrastructure is in place. The seed tickets are in place, but I had to update scripts/seed.py to fix a bug. I pushed that directly to main. The app is running at copilot.hihelloreid.com

<details>
<summary>Outcome and verification</summary>

*Outcome:* The deploy gate lifted (the owner deployed the Worker, applied the Access account configuration in the Cloudflare dashboard, and seeded the deployed instance - fixing `scripts/seed.py` on main to refuse redirects and surface non-JSON auth responses safely), so the RC1-717 live verification that ADR-004 listed as outstanding ran against `copilot.hihelloreid.com`. Denied access: anonymous `/`, `/api/auth/me`, and `/api/board` all 302 to the `hihelloreid.cloudflareaccess.com` login with zero app bytes; a forged `Cf-Access-Jwt-Assertion` header changes nothing; the workers.dev hostname serves nothing (404, route disabled per `wrangler.jsonc`). Authorized access: the deployed dashboard renders the seeded program behind a real Access session with the Worker session and role on top (edge identity never replaced the Worker session), and `/api/health` reports `access_configured: true`. Okta chain live: the Access login page offers exactly the `program-copilot-okta` IdP and hands off to the real Okta tenant with `redirect_uri=<team>/cdn-cgi/access/callback` - the second OIDC app, distinct from the Worker's. Logout across both layers live: Worker logout cleared its cookie and returned `access_logout_url`, the SPA followed it, Access confirmed the edge session ended, and the next request was back at the login page. ADR-004's verification split and the README (outstanding list, edge-layer paragraph, known limitations) updated to record live evidence in place of the outstanding steps; `setup_access.py` noted as the declarative record with plan mode as the drift check (account config was applied via the dashboard). Credential entry at the Okta prompt was left to the owner. RC1-717 exit criteria all pass.

</details>

### 65. Start RC1-714 (new session)

> Implement RC1-714 using its Jira acceptance criteria. Read repository instructions, the PRD, architecture docs, and existing observability code first.
>
> Add the health endpoint and Datadog LLM Observability emission specified in the story. Capture model/gateway identity, latency, token usage, errors, and deterministic fallback outcomes with request correlation. Keep telemetry failures from breaking chat, and redact credentials, cookies, tokens, and sensitive prompt content. Preserve authentication and Cloudflare Access protections.
>
> Test successful inference, failed inference, validator rejection, and unavailable telemetry. Clearly distinguish mocked checks from live Datadog verification. Keep dashboards, monitors, SLOs, synthetics, and scorecards in RC1-715.
>
> Document configuration and secrets by name only; update architecture docs and prompt history. Open a PR with verification evidence and move RC1-714 to In Review when its exit criteria pass. Follow repository authorization gates for account changes and don't deploy.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-714 implemented on branch `rc1-714-observability`. New pure module `src/telemetry.py` (per the repo's pure-module pattern): one hand-built LLM Observability trace per Workers AI call - `workflow` root for the chat turn, `llm` child for the narration call - posted to the Datadog intake from `ctx.waitUntil` under `ml_app:program-copilot`, METADATA-ONLY BY CONSTRUCTION: the builder takes only opaque ids, enums from fixed sets, timings, and token counts (no parameter exists for the message, evidence, prompt, model text, headers, or cookies), `validate()` refuses anything outside the allowlist before bytes exist, and error detail is a three-value enum, never an exception message. Trace-level tags carry the required `version:` tag plus the run-level results (outcome, error, error_type, request_id); token in/out and an estimated cost at the published unit prices ride on both spans; the three outcomes are `narrated`, `fallback_ai_error`, and `fallback_validator_rejected` (which keeps its usage - the tokens were billed). Each turn's `request_id` is returned in the response's `model` metadata and tagged on the trace for two-way correlation. Deterministic-only turns emit nothing. `/api/health` upgraded to live checks: a Durable Object stats RPC, a root-asset fetch (the UI-served check), the AI binding with configured model + gateway identity, and configuration booleans by name only; the route stays sessionless and behind the Access gate. Telemetry is decoration: no `DD_API_KEY` = off, and the whole emission path plus the POST are wrapped so no telemetry failure can fail a chat turn. Verification, explicitly split: 25 new pytest cases are MOCKED (payload shapes for all outcomes, cost math, usage-shape defensiveness, version/trace-tag rules, allowlist refusals incl. smuggled prompts and content-bearing meta); the emission mechanics ran LIVE-LOCALLY against `scripts/mock_dd_intake.py` (labeled mock) with real Workers AI calls - exact payloads captured for a narrated turn, a live AiError 5007, and a controlled validator rejection (temporary local patch, reverted), plus chat turns fully intact through intake 500, unreachable intake, and absent key, and the offline config emitting nothing; the LIVE Datadog check (real `DD_API_KEY` in `.dev.vars`, local dev) indexed 2 `chat.turn` + 2 `chat.narration` spans under `ml_app:program-copilot env:dev` with a token sum matching the two turns' usage responses exactly and each request_id resolving to its own trace. Suites: 386 pytest + 115 vitest. README (Observability section, config table), architecture.md (health row, Observability section, contract note), and ADR-005 written. Dashboards/monitors/SLOs/synthetics/scorecards stay in RC1-715. No deploy, no account changes; the Wrangler secret remains deploy-gated.

</details>

### 66. PR #18 merged

> ok. i merged pr #18.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced, story branch deleted, CI on main verified green, RC1-714 moved to Done. The observability emission (health live checks + metadata-only LLM Obs traces) is on main; this entry rides along uncommitted until the next story branch's first commit. Remaining open: RC1-715 Datadog assets as code (platform repo), RC1-712/713 post-submission.

</details>

### 67. Session close

> ok. i'll close this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-714 Done (PR #18 merged: /api/health live component checks and the metadata-only Datadog LLM Observability emission - one allowlist-validated trace per Workers AI call from ctx.waitUntil, token and cost metrics, request correlation, telemetry failures never failing chat - with the live Datadog check indexing the spans under ml_app:program-copilot exactly as built). Open threads: RC1-715 Datadog assets as code (central platform repo), RC1-712/713 post-submission. The deployed Worker still runs pre-merge code; deploying the new emission and setting the DD_API_KEY Wrangler secret remain owner-gated.

</details>

### 68. Start RC1-715 (new session)

> Implement RC1-715 using its Jira acceptance criteria. Read repository instructions, the PRD, ADR-005, and RC1-714's telemetry implementation first.
>
> Create reproducible Datadog assets as code: dashboard, monitors, SLO, synthetic, and scorecard. Use actual emitted fields and metrics; distinguish model failures from validator fallbacks, and document thresholds and SLO semantics. Target copilot.hihelloreid.com; authenticate synthetic checks through Cloudflare Access without weakening application protections. Keep synthetic credentials in secure variables.
>
> Use the existing exported DD_API_KEY and DD_APP_KEY; verify organization and permissions without printing secrets. Provide plan/dry-run and idempotent apply behavior. Follow repository authorization gates before creating or changing Datadog resources.
>
> Test configuration and queries, then verify authorized live assets receive production data and checks pass. Clearly distinguish mocked validation from live evidence. Update setup documentation, architecture, and prompt history. Open a PR with verification evidence and move RC1-715 to In Review when its exit criteria pass. Don’t deploy the Worker.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-715 implemented in the central platform repo (tpm-automation-platform PR #131, branch `rc1-715-program-copilot-datadog`), with this repo getting the docs updates on `rc1-715-dd-assets-docs`. Datadog org and both keys verified (org RGC, `/api/v1/validate` + current-user) without printing a secret, then every query was probed against the account BEFORE anything was created: the RC1-714 spans generate `ml_obs.trace`, token, duration, and cost metrics for `ml_app:program-copilot` — the cost metric is nanodollars and equals the emission's own `estimated_cost_usd` exactly — but custom tags (`outcome`) do NOT propagate to `ml_obs.*` metrics, so the model-failure vs validator-fallback split rides on LLM Observability event queries (`outcome:` is a searchable tag; confirmed via the scalar API, and the `llm-observability alert` monitor type validated via `/api/v1/monitor/validate`, which creates nothing). New `kpi/copilot_assets.py`: plan by default, apply creates only what is missing, idempotent by name — proven live (second apply: eight `keep` lines, zero mutations). Created: service dashboard `wgr-zwn-pd4` (availability, turn outcomes, spend, tokens, latency), LLM spend monitor (nanodollar query /1e9, warn $0.25 / alert $1/day derived from the measured $0.00087/turn), narration-fallback monitor multi-alerting by `outcome` so `fallback_ai_error` (model/gateway) and `fallback_validator_rejected` (quality regression, tokens billed) page distinctly, availability SLO 99%/30d tagged `service:program-copilot` (semantics: edge answers AND Access intact; Worker health joins when the authenticated synthetic goes live), catalog entity (honest `deploy:manual` + `gap:no-deploy-events`), and two synthetics against copilot.hihelloreid.com: edge-up (anonymous GET must 302 to the Access login — guards the protection; triggered run PASSED live in 61 ms) and authenticated UI + `/api/health` via an Access service token in two SECURE variables — created paused, because the token's secret exists only with the owner; activation is one documented command that moves the credentials environment → secure variables in-process, weakening nothing. Scorecard: program-copilot scored on all ten rules, Has-an-SLO and Has-a-monitor pass on merit, four honest reds (DORA, scanner, test, coverage) recorded. `datadog_sync pull` → drift clean at 67 objects; `catalog_sync diff` clean at 12 entities; mocked validation = 10 offline pytest cases (plan never mutates; credentials cannot reach a test payload); live evidence = the probes, the passing triggered run, the dashboard rendering the real spans (Narrated turns 2, fallback counters honestly empty), SLO at 100%. Explicitly outstanding for the owner: the service-token credentials, the CI Visibility per-repo toggle (the Datadog GitHub App covers the repo; the settings panel was navigated to the exact toggle but the final click is a settings change left to the owner), and `env:prod` emission, which cannot exist until the RC1-714 Worker deploy + `DD_API_KEY` secret land. No deploy, no Cloudflare/Okta account changes.

</details>

### 69. Owner steps done (RC1-715 activation)

> I did my 3 steps.

<details>
<summary>Outcome and verification</summary>

*Outcome:* All three owner steps verified live, and the follow-ups they unlock are done. (1) The authenticated health synthetic (`tah-jfy-hf7`) is live - the owner's apply set the secure variables and flipped the status, and had already pulled and committed the status change on the PR branch - and a triggered run PASSED both steps through Cloudflare Access with the service token: UI shell 200 text/html, `/api/health` 200 with `$.ok` true, all assertions valid. Monitor 351022180 then joined the availability SLO's `monitor_ids` (pushed, pulled, drift clean at 67 objects), so "available" now also means the deployed Worker answers health through Access; the SLO description was updated to say so. (2) CI Visibility is flowing: events only cover runs after the toggle, so the already-green CI run on this branch was re-run and the owner-qualified pipeline-events search (`@git.repository.name:snacksnack/cloudflare_tpm_agent`) returned it; the pipeline fingerprint read from that event (`b_ldUeVafwJX`) was added to the `program-copilot` catalog entity with the repo codeLocation (catalog pushed, clean at 12 entities). (3) The Worker deploy with the `DD_API_KEY` secret is in place, but `env:prod` spans do not exist yet and cannot be conjured from outside: a trace is emitted only on a Workers AI call, health checks and page loads emit nothing by design, and `/api/chat` requires a Worker session the service token deliberately does not grant - so the one remaining evidence step is a single narrated chat turn in the deployed UI (ask a forecast question; the fleet-telemetry status question routes deterministic and emits nothing). Docs in both repos updated to the activated state; platform PR #131 and this PR #19 remain open awaiting merges.

</details>

### 70. PRs merged + production chat turn

> I merged both PRs. I also interacted with the chat in production.

<details>
<summary>Outcome and verification</summary>

*Outcome:* The last evidence item landed: the production chat turns indexed in Datadog as 2 `env:prod` traces under `ml_app:program-copilot`, both `outcome:narrated`, 1,812 tokens, ~$0.00081 estimated cost - the deployed Worker's RC1-714 emission works end to end, and every dashboard group now reads production data alongside the dev spans. Post-merge cleanup ran in both repos (mains synced, story branches deleted, CI on main green). One snag caught and corrected: the platform PR #131 merge happened moments before the final activation commit reached the branch, so platform main was missing the SLO both-monitors change and the entity's CI pipeline fingerprint that the Datadog account already carries - exactly the drift-pages-P3 trap the repo documents. Follow-up PR #132 cherry-picks that commit onto main (checks green, drift diff passing) and needs to merge before the next daily drift run. RC1-715 moves to Done when it does. This entry rides uncommitted on main until the next story branch's first commit.

</details>

### 71. Follow-up PR merged

> ok. i merged #132

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-715 closed out. Platform main synced (the cherry-picked activation commit verified in main - the entity fingerprint is in the file on main), the follow-up branch deleted, and the deciding check re-run FROM MAIN: `datadog_sync diff` clean at 67 objects and `catalog_sync diff` clean at 12 entities, so the account and main agree and the daily drift run stays green. Main CI and CodeQL green. RC1-715 moved to Done with the closing evidence: both synthetics live and passing against copilot.hihelloreid.com, availability SLO 100% over both monitors, spend and fallback monitors evaluating OK, the service dashboard reading env:prod narrated turns, the scorecard scoring program-copilot, and CI Visibility flowing with the pipeline fingerprint on the catalog entity. The Program Copilot's observability story (RC1-714 emission + RC1-715 assets) is complete end to end: deployed Worker -> metadata-only LLM Obs traces -> dashboard/monitors/SLO/synthetics/scorecard as code in the platform repo. Remaining open on the epic: RC1-712/713, both post-submission.

</details>

### 72. Session close

> ok. thanks. i'll close this session.

<details>
<summary>Outcome and verification</summary>

*Outcome:* Session ends with RC1-715 Done: the Program Copilot's Datadog assets as code in the central platform repo (PRs #131 + #132 merged there, docs PR #19 merged here) - service dashboard wgr-zwn-pd4, LLM spend and fallback-by-outcome monitors, a 99%/30d availability SLO over both synthetics' monitors, the edge-up and authenticated-health synthetics live and passing against copilot.hihelloreid.com, the catalog entity with its CI pipeline fingerprint, and the scorecard scoring program-copilot - with production verified end to end (env:prod narrated turns indexed from the deployed Worker) and the drift and catalog checks clean from main. Entries 68-72 ride uncommitted on main until the next story branch's first commit. Open threads: RC1-712 (jira-create sink) and RC1-713 (Slack surface), both post-submission.


</details>

### 73. Quickstart test: npm audit findings

> i was testing the quickstart guide - and all the steps work perfectly for any user following it. the only issue is that npm ci ends with '6 vulnerabilities (3 moderate, 1 high, 2 critical)'. it's only in the dev environment (npm audit --omit=dev) and doesn't get to production, but it could be noticed by a meticulous reviewer. The issues are in build and test tools: vitest, vite, esbuild and their dependencies.

<details>
<summary>Outcome and verification</summary>

*Outcome:* All six findings came from vitest 2, which pulled in its own older copies of vite, esbuild, tinypool and @vitest/mocker. The top-level vite was already patched. RC1-727 bumped vitest to 4.1.12, the first release past every advisory. vitest 5 was ruled out because it requires Node 22.12+ and the quickstart supports Node 20. Checked with `npm audit` (0 vulnerabilities), 115/115 frontend tests, `npm run build`, and green CI on PR #20. Side finding: jsdom 29 and vite 6 already need Node 20.19+, so the quickstart's "Node 20+" was slightly loose.

</details>

### 74. README Node version

> sure. please update the README to say Node 20.19+ -- it can be added to the current PR.

<details>
<summary>Outcome and verification</summary>

*Outcome:* The quickstart prerequisite now reads Node 20.19+, added to PR #20 as a second commit. No other doc names a Node version. CI re-ran green on the new head.

</details>

### 75. PR #20 merged

> ok. i merged the pr

<details>
<summary>Outcome and verification</summary>

*Outcome:* Post-merge cleanup: main synced to the merge commit, the story branch deleted locally and on GitHub after confirming it was fully merged, and CI on main green (frontend build + pytest). Nothing to deploy: the change touched only dev dependencies and the README, and deploys are manual. The production hostname still answers with the Cloudflare Access login redirect. RC1-727 moved to Done. The main CI run warned that GitHub Actions is retiring Node 20 (checkout@v4 and setup-uv@v5 are being forced onto Node 24).

</details>

### 76. Deploy-on-merge ticket

> That makes sense and fits with my next topic... Can you create a ticket to have Github Actions deploy to Cloudflare upon merge into master? It should be straight forward once secrets and env vars are sorted in github. Make sense?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Created RC1-728 under RC1-703, targeting `main` (the repo's default branch). Scope: a deploy job that runs on push to main only after pytest and the frontend build pass, then builds web/dist and runs `pywrangler deploy`. GitHub holds only CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID; the Worker's runtime secrets stay in Cloudflare. It uses a production environment, a repo-variable switch to turn deploys off, and a concurrency group. It also bumps the Node 20 actions. The README ("deliberately no deploy job") and the PRD's deploy-authorization rule get updated, since a merge now becomes the authorization. Owner steps: create the API token and add the two repo secrets.

</details>

### 77. Prompt history check

> Did you update the prompt history?

<details>
<summary>Outcome and verification</summary>

*Outcome:* It had not been updated this session; entries 73-77 were added then. Committed in a small docs PR the same day rather than waiting for RC1-728.

</details>

### 78. RC1-730 abuse and resource limits

> Implement RC1-730 using its acceptance criteria and existing repository patterns. Read the ticket, authentication, chat, scheduling, and change-control code first.
>
> Use configurable defaults: 10 chat requests/minute/user with burst capacity 3; 1 concurrent inference/user and 3 globally; 100 inference attempts/user/day and 300 globally, resetting at midnight UTC; combined scenario/proposal creation limits of 5/minute/user and 50/day/user. Count all chat requests toward rate limits and reserve inference allowances atomically before calls. Daily inference exhaustion should retain labeled deterministic answers; rate/concurrency limits return 429 with Retry-After.
>
> Complete the ticket's payload/date bounds, proposal idempotency, unsupported-request handling, and production spike-route restrictions. Enforce controls server-side across tabs and Worker instances, preserve existing security and approval guarantees, and ensure failures/timeouts release concurrency slots.
>
> Test boundaries, concurrent requests, retries, and bypass paths with isolated fixtures and mocked inference. Browser-verify messages and recovery. Update documentation and prompt history, then open a PR with verification evidence. Do not deploy, change account configuration, or load-test production.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-730 implemented on one story branch. New pure module
`src/limits.py` holds every counter in the Durable Object (token buckets,
daily counters keyed by UTC day, concurrency leases with a TTL), with the
requested defaults overridable via `LIMIT_*` env vars. The DO consumes one
chat-rate token per request before message validation, reserves inference
atomically (daily then concurrency) before any `env.AI.run`, and passes a
combined creation limiter into scenario/proposal creation. Daily
exhaustion serves the labeled deterministic rendering; rate and
concurrency denials are 429 with `Retry-After`. Request bodies are
byte-bounded by streaming before JSON parsing (413/controlled 400);
conversation shape caps added; dates bounded to 2000-2100, effort to
1,300 working days, and the scheduler refuses spans over 3,660 days with
a typed error. Proposals gained per-actor idempotency keys (replay or
409 on conflicting reuse) plus implicit replay of identical open
resubmissions, which also covers retried chat proposals. Off-domain
requests ("write a poem about PC-23") route to a deterministic
`unsupported` refusal before reference resolution. Both `/api/spike/*`
routes 404 on non-local hostnames and require a session locally, with the
AI spike drawing on the same allowances. 28 new pytest cases (suite 414);
live-local verification by curl and browser under tightened limits, plus
three real Workers AI turns proving the reservation path, the labeled
daily-exhaustion fallback, a live parallel-request concurrency 429, and
slot release. README, architecture, scheduling docs, and new ADR-006
updated; `.dev.vars` restored; no deploy, no account changes, no
production traffic.

</details>

### 79. Fixture review: why every milestone reads Unknown

> hi. i want to discuss the program copilot - specifically the data in the text fixtures.
>
> Too many fixtures have incomplete data, causing many milestone statuses to show as 'Unknown.' It doesn't look good in the UI or when demoing. [board screenshot]
>
> Do you see any other issues with the fixtures or suggest any other changes?

<details>
<summary>Outcome and verification</summary>

*Outcome:* Diagnosis by seeding the fixtures in memory and running the
engine: every milestone had several gaps (8 unassigned stories, 4
unestimated, 2 unreported), and the sprint calendar ended 2027-01-01 while
targets ran to March, so even complete data would hit
`capacity_calendar_exhausted`. A wider audit found three stories starting
before a finished blocker closed (PC-11, PC-16, PC-20), 26 of 100 history
events on weekends, the stale PC-16 sitting in the current sprint with no
carryover trail, PC-27 due on Thanksgiving, and Marcus at 16 days against
about 8 of capacity. Recommended one milestone per state rather than all
green.

</details>

### 80. RC1-734 fixture realism and milestone status mix

> yes, open the story and start with the split. let's fix 1, 2, and 3. let's also do the smaller polish.

<details>
<summary>Outcome and verification</summary>

*Outcome:* RC1-734 created under RC1-703. Sprint calendar extended to
sprint-30 (through 2027-03-12). Owners and estimates filled outside PC-4;
PC-4 keeps the C9 seeds (PC-32 unreported, PC-33 unassigned and
unestimated, PC-36 unestimated). Compliance Audit target moved to
2027-01-14 (epic text now "January audit"). PC-16 reported once at start,
its dependency re-pointed from the pipeline (PC-14) to the schema registry
(PC-11), and two `sprint_changed` carryover events added; the C9 stale check
ignores `sprint_changed`, so carryover does not count as activity. The
generator now rolls weekend timestamps to Monday and starts work after
finished blockers close. PC-27's slipped due date moved to 11-25; PC-26
re-estimated 8 to 5 days (Marcus 13 days vs 8 capacity). Board result:
Telemetry GA on track, Compliance Audit late by 6 days, March Launch
unknown. New tests pin no weekend timestamps, no start before a finished
blocker, carryover events, and the three-state mix; both golden digests
updated. pytest 417 passed, vitest 115 passed, tsc clean.

</details>
