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

### 2. ID-token validation: supported crypto, pure orchestration

The callback validates the ID token before trusting any claim: JWS
structure, `alg` must be exactly `RS256` (anything else - `none`, `HS256` -
is rejected before any cryptographic code runs, closing the alg-confusion
hole), key lookup by `kid` in the tenant JWKS, RSASSA-PKCS1-v1_5/SHA-256
signature check, then `iss`, `aud` (string or list), `exp`/`iat` with 60s
leeway, `nonce`, and `sub`.

The actual RSA verification is **not implemented by hand** (review
decision, 2026-12-02: prefer a supported cryptographic implementation
wherever the runtime offers one - the first commit's pure-Python RSA was
replaced). `src/oidc.py` owns only the orchestration - structure parsing,
algorithm pinning, key selection, claim checks, and the rule that nothing
after the signature check runs unless it passed - and takes the signature
verifier as an injected callable:

- **In the Worker:** WebCrypto, `crypto.subtle.importKey("jwk", ...)` +
  `crypto.subtle.verify("RSASSA-PKCS1-v1_5", ...)` - the runtime's
  supported implementation (`src/entry.py:_webcrypto_verify`); an import
  or verify exception counts as verification failure.
- **In pytest:** the `cryptography` package's RS256 verification over the
  JWK's public numbers - so the mocked-identity tests both sign and verify
  with a vetted library, and orchestration tests pin that the verifier is
  never invoked on `alg`/`kid` failures (an always-accepting verifier
  cannot rescue a pinned-algorithm failure) and that claims are never read
  from a token whose signature failed.

The live mock-IdP flow covers the Worker-side WebCrypto seam itself: a
valid token signs in, and a token whose signature the mock deliberately
corrupts (`mock_tamper=signature`) is rejected live by WebCrypto.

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
SameSite, every state-changing `/api/*` request passes `auth.csrf_check`
before routing (review decision, 2026-12-02: a lone
`Sec-Fetch-Site: cross-site` rejection left missing-header and
same-site-but-cross-origin cases to SameSite alone). Evidence is judged
strictest-first:

1. **`Origin` present → must equal the request's own origin exactly.**
   The fetch spec attaches `Origin` to every non-GET/HEAD browser request,
   so this is the primary check. It also refuses what SameSite=Lax and
   `Sec-Fetch-Site: same-site` would both allow - a sibling origin on the
   same registrable domain, or the same host on another port - and the
   literal `null` origin, which never matches. A mismatched `Origin` loses
   even when `Sec-Fetch-Site` claims same-origin.
2. **No `Origin`, `Sec-Fetch-Site` present → only `same-origin` or `none`**
   (user-typed navigation) pass; `same-site` and `cross-site` are refused.
3. **Neither header → fail closed for cookie-authenticated requests.**
   A legacy browser that sends neither header is exactly one whose
   SameSite handling cannot be relied on either, so the cookie alone is
   not accepted. The 403 names the supported path for scripts:
   `Authorization: Bearer`, which carries no ambient credential and is
   therefore exempt from CSRF checks entirely.

The whole matrix is pinned in `tests/test_auth.py` and was replayed live
(matching/mismatched/null Origin, other-port Origin, `same-site` and
missing headers with a cookie, Bearer with no headers), and the UI's own
POSTs (chat, logout, scenario create) were browser-verified under the
guard. Logout clears the local session only (no Okta global logout; the
edge layer is RC1-717).

## Verification split (what is proven by what)

- **pytest (mocked identity):** `tests/test_oidc.py` - config/mode matrix,
  PKCE vector, transaction integrity, the full ID-token rejection matrix
  against real locally-signed RS256 tokens (verified with the injected
  `cryptography` implementation), orchestration pins (verifier unreachable
  on alg/kid failures, claims unread on signature failure), group→role for
  all three roles, demo-session shutoff; `tests/test_auth.py` - the CSRF
  evidence matrix.
- **Live local flow against a mock IdP (labeled mock):**
  `scripts/mock_okta.py` serves Okta's org-server endpoint shapes
  (authorize / token / keys) with a run-generated RSA key; the full
  browser and curl flows against it prove the Worker's mechanics
  end to end - redirects, cookie transaction, code exchange with PKCE,
  JWKS fetch + validation, role mapping, session issue, code replay and
  forged-state rejection. This is **not** a live-tenant check.
- **Live Okta tenant: PASSED 2026-12-02.** The owner created the Program
  Copilot app in the Okta admin UI (an admin account change, performed by
  the owner, gated like all account changes) and completed a real
  end-to-end login in local dev. As predicted, no code change was needed -
  the mock speaks the same protocol shapes the tenant does. The README
  documents the app settings for reproducing the setup.

## Consequences

- A reviewer still needs zero identity infrastructure; a deployment never
  silently runs passwordless.
- All RSA verification stays in supported implementations (WebCrypto in
  the runtime, `cryptography` in tests); `src/oidc.py` must never grow its
  own cryptographic primitives, only orchestration.
- Cookie-authenticated mutations from clients that send neither `Origin`
  nor `Sec-Fetch-Site` are refused by design; such clients use
  `Authorization: Bearer`.
- Demo sessions and Okta sessions share the substrate, so everything
  session-scoped (identity-keyed UI state, dual role enforcement, audit
  actors) works identically for both identity sources.
