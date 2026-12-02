# ADR-003: Okta OIDC in the Worker (RC1-716)

**Status:** Accepted 2026-12-02
**Context:** PRD "Users and roles" decided layered authentication on
2026-12-01: Okta OIDC in the Worker (this ADR), Cloudflare Access at the
edge once deployment is authorized (RC1-717, out of scope here). RC1-707
built the session substrate (HMAC-signed tokens, role hierarchy, dual
enforcement in Worker and Durable Object); this story swaps the identity
source, not the session or role model.

## Decisions

### 1. Raw authorization-code + PKCE flow, implemented in the pure module

`src/oidc.py` implements the flow helpers in pure Python (hashlib / hmac /
base64 / json only), mirroring the repo's pure-module pattern: pytest
exercises exactly the code the Worker runs, and `src/entry.py` adds only
the runtime pieces (redirects, outbound `fetch`, cookies). No OIDC library:
Pyodide-on-Workers package support is the constraint that killed heavier
options during the stack spike (ADR-001), and the flow we need is small and
fully testable.

Flow protections, all required, none optional:

- **state** — random per attempt, bound to the browser via a signed
  transaction cookie, compared with `hmac.compare_digest` at the callback.
  This is the CSRF check for the login flow.
- **nonce** — random per attempt, carried in the same transaction, must
  match the ID token's `nonce` claim (replayed/injected tokens fail).
- **PKCE (S256)** — verifier in the transaction cookie, challenge in the
  authorize redirect, verifier in the token exchange; an intercepted code
  is useless without the verifier. The RFC 7636 test vector is pinned.
- **Transaction cookie** — `oidc_txn`: state + nonce + verifier +
  redirect_uri, HMAC-signed with `SESSION_SECRET`, `HttpOnly`,
  `SameSite=Lax`, scoped to `Path=/api/auth/okta`, 10-minute TTL, cleared
  at the callback.

### 2. ID-token validation: pure-Python RS256 verification against the JWKS

The callback validates the ID token before trusting any claim: JWS
structure, `alg` must be exactly `RS256` (anything else - `none`, `HS256` -
is rejected before any cryptography, closing the alg-confusion hole), key
lookup by `kid` in the tenant JWKS, RSASSA-PKCS1-v1_5/SHA-256 signature
check, then `iss`, `aud` (string or list), `exp`/`iat` with 60s leeway,
`nonce`, and `sub`.

The RSA check is ~20 lines of pure Python (`pow(s, e, n)` and a full
re-encoding of the expected EMSA-PKCS1-v1_5 block, compared with
`hmac.compare_digest`). That is deliberate: it is a public-key operation
only - no private keys, no secret-dependent timing - and it keeps the
verifier inside the pure-module pattern. pytest signs real RS256 tokens
with a locally generated key (`cryptography`, a test-only dependency) and
drives the full rejection matrix.

The Worker fetches the JWKS from the tenant (cached ~1h, refetched once on
an unknown `kid` for key rotation). Okta endpoints are derived from the
issuer (org vs custom authorization server - Okta documents exactly two
layouts) instead of fetching the discovery document on every cold start.

### 3. Groups map to the existing roles; `sub` is the audit identity

The ID token's `groups` claim (Okta app: groups claim filter + `groups`
scope) maps to the RC1-707 roles - defaults
`program-copilot-viewer/planner/approver`, overridable via
`OKTA_GROUP_*` vars; the highest-ranked match wins; **no mapped group means
no session at all**. The session carries the Okta `sub` as the user id -
stable across logins, unlike email or display name - so scenario/proposal
`created_by` and history actors stay consistent; the display name rides in
the session payload. Roles are still enforced twice per request (Worker and
DO); a role change in Okta takes effect at the next login (12h session TTL
bounds the lag; Access-level revocation is RC1-717's layer).

### 4. Demo login is local-only; missing configuration fails closed

One function decides the login path (`oidc.auth_mode`):

| Okta config | Host | Mode |
|---|---|---|
| complete | any | `okta` - demo login refused (403), demo-roster **sessions** also rejected by both verifiers, so a pre-switch demo cookie cannot outlive the switch |
| none | localhost / `127.0.0.1` / `::1` / `*.localhost` | `demo` - seeded roster, clearly flagged in the UI |
| none | anything else | `disabled` - no login path (fail closed) |
| partial | any | `misconfigured` - no login path (fail closed, never a silent fallback to demo) |

This keeps the reviewer quickstart zero-config while guaranteeing a
deployed Worker with missing or half-missing configuration authenticates
nobody rather than falling back to passwordless demo users.

### 5. Cookies and cross-site requests

Session and transaction cookies are `HttpOnly; SameSite=Lax`, plus `Secure`
whenever the request is https (local http dev keeps working). On top of
SameSite, every state-changing `/api/*` request that the browser itself
attributes to a cross-site origin (`Sec-Fetch-Site: cross-site`) is refused
with a 403 before routing. Non-browser clients send no `Sec-Fetch-Site`
header and are unaffected - they authenticate per request with the bearer
token. Logout clears the local session only (no Okta global logout; the
edge layer is RC1-717).

## Verification split (what is proven by what)

- **pytest (mocked identity):** `tests/test_oidc.py` - config/mode matrix,
  PKCE vector, transaction integrity, the full ID-token rejection matrix
  against real locally-signed RS256 tokens, group→role for all three
  roles, demo-session shutoff.
- **Live local flow against a mock IdP (labeled mock):**
  `scripts/mock_okta.py` serves Okta's org-server endpoint shapes
  (authorize / token / keys) with a run-generated RSA key; the full
  browser and curl flows against it prove the Worker's mechanics
  end to end - redirects, cookie transaction, code exchange with PKCE,
  JWKS fetch + validation, role mapping, session issue, code replay and
  forged-state rejection. This is **not** a live-tenant check.
- **Live Okta tenant:** outstanding until the Program Copilot app exists in
  the tenant (an Okta admin account change, gated like all account
  changes). The README documents the exact app settings; no code change is
  expected - the mock speaks the same protocol shapes the tenant does.

## Consequences

- A reviewer still needs zero identity infrastructure; a deployment never
  silently runs passwordless.
- The pure RSA verifier must never be extended toward private-key
  operations; if the Worker ever needs them, switch to WebCrypto via FFI.
- Demo sessions and Okta sessions share the substrate, so everything
  session-scoped (identity-keyed UI state, dual role enforcement, audit
  actors) works identically for both identity sources.
