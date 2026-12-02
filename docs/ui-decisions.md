# UI decisions (shared visual foundations)

**Introduced:** RC1-718, 2026-12-02. Design reference: "Program Copilot - UI
directions.pdf" (attached to RC1-718..721). The mockup's values (story keys,
dates, counts, the "Fleet Reliability Program" name) are **illustrative, not
fixture requirements**: the real UI renders whatever the current fixtures and
engine produce. These rules apply to every view; the scenario workflow
(RC1-719), persistent Copilot panel (RC1-720), and evidence/answer formatting
(RC1-721) build on them in their own tickets.

## Palette and color roles

Tokens live in `web/src/app.css` (`:root`). The palette matches the owner's
site (hihelloreid.com): off-white paper, near-black ink, and exactly two
accent roles.

| Token | Value | Role |
|---|---|---|
| `--bg` | `#FAFBF6` | page background (off-white) |
| `--panel` | `#FFFFFF` | cards and inputs |
| `--ink` | `#0B1320` | text, filled tabs, done bars |
| `--ink-soft` | `#5B657A` | secondary text |
| `--line` / `--line-strong` | `#E2E1D6` / ink | hairlines / section rules |
| `--blue` | `#0F62FE` | **"look here / act here"**: links, citations, primary actions, the dependency-only critical-path marker. Never a status. |
| `--risk` | `#B54708` | **the only "bad" color**, reserved for risk to a date: late milestone states, past-due deltas and ticks, overcommitment, stale proposals, errors. A refusal is not a risk to a date: it gets a neutral treatment with an explicit "refused" label (RC1-721 review). |

The mockup's board page shows "ON TRACK" in blue; its color-system page says
blue is never a status. The system page wins: *On track* renders in ink,
the two late states in orange, *Unknown* in soft ink. Blue and orange stay
distinct for colorblind viewers, and no state is distinguishable by color
alone (the words differ).

Retired: the old red/green/purple chip tints. Green "good" signals became
plain ink (good news is the absence of a risk marker, not a third color).

## Status is readable without color

- **Milestone states** are words: `On track` · `Late` · `Unknown` (data
  missing, not late) · `Late, more unknown` (known work alone already misses
  the target). Mapping from engine fields (`web/src/boardLib.ts`,
  `milestoneState`, vitest-pinned):
  - full forecast (complete or assumption-dependent): `slip_days > 0` → Late,
    else On track (early is on track, shown as "Nd early");
  - incomplete: `known_work_finish > target_date` → Late, more unknown;
    otherwise Unknown;
  - no target, or no slip from the engine → Unknown. **An incomplete
    forecast never implies a complete finish date**: the forecast cell says
    "not available" and the lower bound renders as "≥ date, from known work
    only".
- **Evidence completeness** is a shape plus words, one meaning each:
  `●` complete · `◐` relies on N assumptions · `○` incomplete (reasons
  named). A shape, not a color; hover carries the engine's reason and
  assumption codes verbatim (`labelForCode` falls back to the raw code so a
  new engine code is shown, never hidden).
- **Story status** is plain text (`in progress`, `blocked`), not a colored
  badge.

## Typography, spacing, navigation

- **Space Mono** everywhere (400/700), bundled via `@fontsource/space-mono`
  so offline local dev loads no network font.
- **Section labels**: uppercase, letter-spaced, over a 2px ink rule
  (`.section-label`), as on the owner's site.
- **Selected tabs and toggles**: filled ink with off-white text
  (`.tab-active`, `.view-toggle-active`).
- **Demo labeling**: a full-width ink bar above the header whenever
  `demo_mode` is true, naming the seeded-user mode and its Okta replacement.

## Board hierarchy (overview first)

Order: program summary + provenance → Milestones → Needs attention → Epics →
Recent activity → Technical details. Program health is readable before any
story row.

- **Provenance** is always visible: "As of {date} · revision {n} · dates
  computed by the scheduling engine, not the AI". The summary sentence is
  deterministic counting over the payload (`programSummary`).
- **Needs attention** separates *Risks* (threats to a date: overcommitment,
  forecasts past due, overdue-at-as-of) from *Data gaps* (what the engine
  cannot know: non-done stories grouped by incomplete-forecast reason code).
  `upstream_forecast_incomplete` is excluded from the gap list - it is the
  downstream shadow of another listed gap. "Hits" maps affected stories onto
  milestones via the payload's `story_keys`.
- **Epics are collapsible.** Default: expanded when the epic contains an
  attention story, collapsed to a one-line summary otherwise. The timeline
  view spotlights attention and critical-path stories; the rest sit behind
  "N more stories, no attention items". The table view (full RC1-710 detail,
  plus a remaining-effort column with its provenance source) stays one
  toggle away.
- **Timeline bars** draw only engine dates (forecast start → finish). Blue
  fill = on the **dependency-only critical path**; the caption states that
  bars show the **capacity-constrained forecast** and that blue marks zero
  slack *on dependencies only* - the two computations stay labeled as
  distinct, exactly as the engine reports them. Due dates are vertical
  ticks, orange only when the forecast lands past them. Stories without a
  forecast show "no forecast: {reasons}" - never an invented bar.
- **Recent activity** renders one sentence per event (`describeEvent`); the
  mutation events an apply writes in the same transaction (same actor, same
  timestamp as `proposal_applied`) fold under the proposal headline with the
  raw events one disclosure away. Unknown event types render verbatim.
- **Technical details** is a closed-by-default disclosure: as-of, revision,
  the critical path with the engine's note and assumption codes, and
  dependency cycles when present.

## Computation boundary (what the UI may derive)

The UI never recomputes or rounds an engine date, and the narration
validator (`src/chat.py`) is untouched by UI work. Permitted derivations,
all presentational and vitest-covered:

- counting payload rows (summary line, attention counts);
- set membership (which milestones a story hits, critical-path membership
  changes);
- calendar-day differences between two payload dates for display
  ("+9d past due", `calendarDaysBetween`) - date arithmetic, not scheduling;
- percent offsets for timeline bar placement.

**Payload gaps are identified, not papered over**: the technical-details
panel names fixture seed / data digest / schema version as absent from the
board payload rather than computing stand-ins in the UI. If a future ticket
wants them rendered, the API grows them first.

## Guided scenario and proposal workflow (RC1-719)

The what-if loop reads as one progression: **define → review → save or
propose**, with a stepper naming the three steps and what each holds.
Review and decision views build on the foundations above; the engine,
diffs, and narration validator are untouched.

- **Evaluation is explicit.** A change set is evaluated only when the
  Evaluate button is pressed - no automatic preview, no hover evaluation
  (the mockup's live-preview and calendar-hover behaviors are deferred
  scope). The finish-delay card offers working days or a date picker
  behind the same explicit Evaluate.
- **The four change kinds stay distinct** in the UI as four separate "add
  a change" buttons and four card layouts: a target-date move, a finish
  delay, added effort, and a remaining-effort override never convert into
  one another (mirroring the engine's rule).
- **Assumptions come before impact.** The review step opens with
  "Assumptions behind these dates": the scenario run's assumption codes
  (verbatim via `labelForCode`), the incomplete-forecast caveat naming
  lower-bound milestones, and the diff's side-effect notes - read the
  caveats, then the dates. Lower bounds keep their `≥` and "lower bound
  only" label everywhere they appear.
- **Before/after uses existing engine output.** Milestone rows, the
  dependency-only critical-path chips (labeled as separate from the
  capacity-constrained forecast), and the story timelines (outlined =
  baseline, filled = scenario, blue fill = on the dependency-only
  critical path) all render the evaluation's two runs and stored diff;
  the exact field changes stay one disclosure away.
- **Saving a draft is distinct from proposing.** Step 3 presents them as
  two cards: a draft keeps the scenario and changes nothing; a proposal
  binds to the evaluated revision and waits for an approver. Applying
  stays on the Proposals tab, whose decision box explains the apply
  (revision check, snapshot, N changes + audit events in one
  transaction). Stale proposals are pre-flagged in the list ("built on
  rev N") and in the detail; the server's 409 remains the authority.
- **Role-disabled actions explain why.** Buttons a session's role cannot
  use are disabled with the reason ("Needs the planner role - you are
  signed in as a viewer…"), driven by a client-side mirror of the
  server's role matrix (`scenarioLib.ROLE_RANK` ↔ `src/auth.py`). The
  mirror only ever *disables*; every request is still checked by the
  server (Worker and Durable Object), and server refusals render
  verbatim. A viewer can evaluate what-ifs; planner saves and proposes;
  approver decides.

## Evidence views and answer formatting (RC1-721)

Every chat answer reads as: a concise prose lead (the narration), one
provenance/narrator tag, an always-visible grounding line, a
question-shaped evidence view, and the raw data one disclosure away. The
backend contract and the narration validator (`src/chat.py`) are
untouched; everything below is presentation in `web/src/evidenceLib.ts`
(pure, vitest-pinned) and `web/src/EvidenceView.tsx`.

- **One tag per answer, always neutral.** `computed` (deterministic
  rendering) or `computed · AI-explained · <model id>`; refusals
  (`refused`), clarifications, and ungrounded answers keep their own
  single state tag. (RC1-726 review: critical dates, estimates, and
  statuses are always rendered deterministically and the model only adds
  surrounding explanation - explanation text may carry no dates or
  numbers - so the mockup's `AI-narrated` wording would overclaim; the
  tag says both parts.) Every provenance tag is neutral ink: the word carries the
  meaning. Orange stays reserved for risk to a date and blue for
  look-here/act-here, so neither marks provenance - a refusal's bubble
  border is strong ink, not orange (owner's RC1-721 review call).
  The narrator explanation (why no model ran, fallback
  reason) is said once, under the answer's **Details** disclosure, next
  to intent, model/gateway ids, token usage, and a line naming fixture
  seed / data digest / schema version as absent from the chat payload
  (identified, not computed client-side).
- **The grounding line stays visible**: "as of {date} · revision {n} ·
  {k} sources" under every answer, so each one reads as grounded and
  reproducible without opening anything.
- **Question-shaped evidence views**, one per question type, rendered in
  the evidence panel for the selected answer (`buildEvidenceView`):
  story facts (status/owner/epic/due/forecast/estimate grid, C1-C3),
  epic comparison (program overview table, C1), dependency chains
  (indented upstream/downstream trees with unresolved keys, C4),
  scenario before/after (record rows with `before → after` dates and
  calendar-day moves, C5/C6), milestone forecasts (C10), and the
  critical path (C8). The epic comparison keeps the store's own order;
  the mockup's risk-ranked ordering is marked "needs scope" there and
  stays deferred.
- **Dates are formatted in the UI only.** Structured evidence fields
  render as "Jan 21" (year added when it differs from the as-of year),
  with the ISO value in the `title` attribute. Narrated prose keeps ISO
  dates: the backend validator still requires them and is not loosened.
- **Caveats and distinctions survive formatting.** Lower bounds keep `≥`
  plus a "lower bound only" / "from known work only" label; incomplete
  forecasts render "not available" plus the engine's reason codes
  (`labelForCode`, verbatim fallback); the critical-path view prints the
  engine's dependency-only note verbatim, keeping it distinct from the
  capacity-constrained forecasts; milestone states reuse the board's
  four-state vocabulary. The only derived numbers are calendar-day
  differences between two payload dates (the computation boundary
  above).
- **Citations stay restricted.** A record key is clickable only when the
  backend listed it in the response's `citations`; everything else
  renders as plain text, in the views exactly as in the prose.
- **Unknown shapes fall back readably.** A view builder returns null the
  moment the evidence doesn't match the shape it expects (field by
  field), and the panel renders the generic fact tree instead - shown,
  never hidden or misrendered. When a view does render, the same tree
  sits behind a closed-by-default "Raw evidence" disclosure.

## Persistent Copilot panel (RC1-720)

One conversation, mounted once in the workspace beside the tab panes -
never per tab - so the transcript, the evidence inspector, and any
in-flight answer survive navigation between Board, Scenarios, and
Proposals. The chat API stays surface-agnostic; the one contract addition
is `page_context`, below.

- **Minimize keeps the panel mounted.** Minimizing hides the panel
  (`[hidden]` beats the flex display) and hands its column back to the
  page; a fixed "Ask Copilot" pill is the way back. An answer that lands
  while minimized lights a blue dot on the pill - blue as look-here,
  never a status - and restoring the panel clears it (restoring *is*
  seeing). Nothing is cancelled or dropped by minimizing or navigating.
- **On-screen context is explicit, untrusted, and lowest-precedence.**
  A line under the panel header names what is on screen ("On the Board",
  "On the Scenarios draft …", "On the proposal PRP-n (…) · PC-k"), built
  from what each tab reports: the scenario draft's name/change count and
  its single target record, or the selected proposal and its single
  changed record (`soleKey` - with several records on screen no entity is
  sent; the panel never guesses between them). Only `{view, entity}` go
  on the wire as `page_context`. The server revalidates the entity
  against the store and consults it only after explicit keys, named
  records, confident fuzzy matches, and conversational follow-up context
  have all come up empty - page context never silently replaces a
  conversational reference, an ambiguous message still clarifies, an
  unknown explicit key still refuses, and `page_context` never carries a
  change set (pytest-pinned in tests/test_chat.py). Chat-driven scenario
  editing stays out of scope.
- **Cited records highlight where they live.** Board rows whose story is
  in the *selected* answer's `citations` get a blue `◆ cited` chip and
  row tint (blue = look here), join the timeline spotlight so the fold
  never hides a citation, and a collapsed epic's summary counts its
  cited stories instead of silently swallowing them. The citation set is
  exactly the backend's `citations` - the same restriction as citation
  chips in prose and views.
- **The evidence panel rides inside the rail**, below the composer with
  its own scroll, rendered once an answer is selected or a record is
  open - the authoritative-facts half of every answer stays one glance
  away on every tab.
- **Page context is captured at send time.** The wire `page_context` is
  read when the message is sent; navigating or editing a draft while the
  answer is in flight changes only the *next* question's context, never
  the one already asked (vitest-pinned). Answers carry no page-context
  label of their own - their provenance is the response's as-of /
  revision / sources line.
- **Narrow screens get an overlay, not a crushed rail.** Under 900px the
  workspace is one column; the panel starts minimized and opens as a
  full-viewport overlay (Minimize is the way back). On desktop the rail
  starts open. Keyboard focus follows the overlay: opening it moves
  focus to the composer, Tab and Shift+Tab wrap at the panel's edges so
  focus never escapes into the page behind (the trap is off on desktop,
  where the rail sits in the page's normal tab order), and closing
  returns focus to the launcher pill - all skipped on mount so the panel
  never steals focus from a loading page.
- **Identity boundaries are unchanged and re-pinned.** The panel lives
  inside the user-keyed workspace, so logout, session expiry, and
  identity change still clear the transcript, the inspector, the echoed
  follow-up context, and now the page-context and cited-record state
  with it; a network failure keeps the same user's conversation
  (App.test.tsx).
