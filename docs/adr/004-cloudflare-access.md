# ADR-004: Cloudflare Access at the edge (RC1-717)

**Status:** Accepted 2026-12-02; edge half live on `copilot.hihelloreid.com`
2026-12-03 (verification below)
**Context:** PRD "Users and roles" decided layered authentication on
2026-12-01: Okta OIDC in the Worker (ADR-003, shipped in RC1-716), and
Cloudflare Access in front of the deployed hostname with Okta as the Zero
Trust identity provider (this ADR). Access answers "may you reach this
hostname at all"; the Worker keeps answering "who are you and what may you
do" - roles, sessions, and audit identities are unchanged by this layer.

## Decisions

### 1. Two halves: edge enforcement (gated) and in-Worker JWT verification

The layer is only real when both halves exist:

- **Edge half (Cloudflare account configuration, deploy-gated):** an Access
  application for the deployed hostname, allowing only identities that
  authenticated through the Okta identity provider. This is account
  state, captured as code in `scripts/setup_access.py` (see decision 4),
  and it was NOT created until deployment was authorized - the PRD gates
  all Cloudflare account mutations. (Authorized and applied by the owner
  through the Cloudflare dashboard on 2026-12-03.)
- **Worker half (this repo, shipped):** Access injects a signed JWT
  (`Cf-Access-Jwt-Assertion`) into every request it proxies to the origin.
  `src/access.py` + the `_access_gate` in `src/entry.py` verify that JWT
  against the team's public keys on **every request the Worker executes**,
  so a request that reached the Worker without traversing Access - an
  alternate hostname, a direct origin fetch, a misconfigured route - is
  refused (403 `access_denied`) no matter which route it asks for. The
  check sits before routing: APIs, auth routes, admin routes, and the
  dashboard shell are all behind it.

The in-Worker check is enforced exactly when `CF_ACCESS_TEAM_DOMAIN` and
`CF_ACCESS_AUD` are both present (deploy-time Wrangler configuration).
Local dev and the reviewer demo set neither, so nothing changes there;
**partial configuration fails closed** (503 for every request, naming the
missing var), mirroring ADR-003's rule that a half-configured deployment
authenticates nobody rather than silently skipping a layer.

### 2. JWT validation reuses the hardened OIDC orchestration

`access.validate_access_jwt` follows the exact orchestration rules ADR-003
pinned for ID tokens, and reuses the same code where the checks are
identical: `oidc.select_jwk` pins `alg` to RS256 **before any cryptographic
code runs** and selects the key by `kid`; the RSA check itself is the same
injected supported implementation (WebCrypto `crypto.subtle` in the Worker
via `entry._webcrypto_verify`, the `cryptography` package in pytest - no
hand-rolled cryptography, ever); no claim is read from a token whose
signature failed. Claim checks, in order after the signature: `iss` must be
the team origin (`https://<team>.cloudflareaccess.com`), `aud` must contain
this application's AUD tag - a valid JWT minted for a *different* Access
application fails here - `exp`/`iat` with the shared 60s leeway, and an
identity: `sub` for user logins, `common_name` for Access **service
tokens**, which is how non-browser clients (the parked Datadog synthetic,
`scripts/seed.py` against a deployed host) pass the edge; `seed.py` sends
`CF-Access-Client-Id`/`-Secret` when the corresponding env vars are set.

The team's signing keys are fetched from
`<team>/cdn-cgi/access/certs` and cached like the Okta JWKS (1h TTL, one
forced refetch on an unknown `kid` for key rotation), in a separate slot.

### 3. No alternate hostname may serve the Worker

Access protects exactly the hostnames its application names, so every other
route to the same Worker is a bypass. Three moves close them:

- `workers_dev: false` - no `program-copilot.<account>.workers.dev` route.
- `preview_urls: false` - no per-version preview hostnames.
- `run_worker_first: true` - every request executes the Worker (which
  serves the SPA shell through the assets binding), so the Access JWT
  check covers the dashboard as well as `/api/*`. Before this, assets were
  served edge-side for any path outside `/api/*` without executing the
  Worker, which would have left the shell relying on the edge half alone.

The deploy itself adds a route for the one protected hostname only. Even
if an unexpected hostname ever reaches the Worker, decision 1's JWT check
still refuses it - the config changes remove the front doors, the Worker
check assumes they are all open anyway.

### 4. Account configuration is code, plan-by-default

`scripts/setup_access.py` declares the three Zero Trust objects - the Okta
identity provider, the Access application (12h session, Okta-only,
auto-redirect, HttpOnly cookie), and its allow policy (any identity that
authenticated through the Okta IdP; authorization beyond "may enter" stays
in the Worker's group-to-role mapping) - and reconciles them by name
through the Cloudflare API, idempotently. Without `--apply` it only prints
the plan; applying is a gated account mutation. On apply it prints the
application's AUD tag for `CF_ACCESS_AUD`.

The Okta app for Access is a **second** Okta OIDC app, not the Worker's
(RC1-716) app: its redirect URI is the team domain's
`/cdn-cgi/access/callback`, and its credentials
(`ACCESS_OKTA_CLIENT_ID`/`ACCESS_OKTA_CLIENT_SECRET`) are script inputs by
name only, never committed. Creating it is an Okta admin account change,
gated like all account changes.

### 5. Logout ends both session layers

Once deployed there are two sessions: the Worker's HMAC cookie and the
Access cookie at the edge. `POST /api/auth/logout` clears the Worker
session and, when Access is configured, returns
`access_logout_url: "/cdn-cgi/access/logout"` (the application-relative
Access logout endpoint); the SPA then navigates there so the edge session
ends too. Without Access configuration the response is unchanged and the
SPA stays put - local dev logout behaves exactly as before.

Worker sessions still expire on their own 12h TTL; Access's session
duration is set to the same 12h, and revoking a user in Okta stops both
new Access logins and new Worker logins (existing sessions age out on
those TTLs - same bound as ADR-003).

## Verification split (what is proven by what)

- **pytest (mocked identity, `tests/test_access.py`):** config matrix
  (absent / partial fails closed / configured, blank-counts-as-missing,
  scheme derivation), the validation matrix against real locally-signed
  RS256 JWTs via the injected `cryptography` verifier (valid, tampered
  signature, wrong key, alg confusion refused before the verifier runs,
  unknown kid, hostile issuer unread on signature failure, issuer/audience
  mismatch, aud string-or-list, expiry leeway both sides, future iat,
  service-token identity, async verifier). `tests/test_config.py` pins
  `workers_dev`/`preview_urls` off and `run_worker_first: true`.
- **Live local flow against a mock team (labeled mock, 2026-12-02):**
  `scripts/mock_access.py` serves the certs endpoint and mints
  Access-shaped JWTs with a run-generated RSA key. Against
  `pywrangler dev` (offline config) with `CF_ACCESS_*` pointed at the
  mock, through the real workerd/WebCrypto seam: no-JWT and garbage-JWT
  403 on APIs and on the dashboard shell; valid JWT 200; live rejection
  of a deliberately signature-corrupted JWT, wrong audience, wrong
  issuer, and an expired JWT; service-token-shaped JWT accepted; admin
  seed refused without the JWT even with a valid `ADMIN_TOKEN` bearer and
  accepted with it; demo login + board + chat working behind the gate
  (edge identity never replaces the Worker session - JWT alone is still
  401); CSRF guard unchanged behind the gate; logout returning the Access
  logout URL; partial config 503 for everything (a valid JWT does not
  open it); original `.dev.vars` restored and local dev verified
  unaffected. This is **not** a live Zero Trust check.
- **Live deployed (2026-12-03, `copilot.hihelloreid.com`):** the account
  configuration was applied through the Cloudflare dashboard (the
  identity provider, Access application, and allow policy that
  `setup_access.py` declares; the script's no-flag plan mode remains the
  drift check), the Worker deployed with `CF_ACCESS_TEAM_DOMAIN` and
  `CF_ACCESS_AUD` set, and the edge half verified against the real
  hostname: anonymous requests to `/`, `/api/auth/me`, and `/api/board`
  all answer 302 to the `hihelloreid.cloudflareaccess.com` login (zero
  app bytes served), a forged `Cf-Access-Jwt-Assertion` header on an
  anonymous request changes nothing (still 302 at the edge), the
  workers.dev hostname serves nothing (404, route disabled), and
  `/api/health` behind a real Access session reports
  `access_configured: true`. The full Okta chain ran live: the Access
  login page offers exactly the `program-copilot-okta` provider, which
  hands off to the real Okta tenant with
  `redirect_uri=<team>/cdn-cgi/access/callback` (the second OIDC app,
  distinct from the Worker's); a completed sign-in reaches the seeded
  dashboard with the Worker session and role intact on top of the edge
  session. Logout ran live across both layers: the Worker logout
  cleared its cookie and returned `access_logout_url`, the SPA followed
  it to `/cdn-cgi/access/logout`, and Access confirmed the edge session
  ended - the next request was back at the Okta-only login page. The
  deployed board carries the seed fixtures, loaded through
  `scripts/seed.py`, whose `CF-Access-Client-Id`/`-Secret` service-token
  headers are how an admin request passes the edge.

## Consequences

- A reviewer still needs zero Cloudflare configuration; a deployed Worker
  with half its Access configuration refuses everything rather than
  running unprotected.
- Every request executes the Worker now (`run_worker_first: true`); the
  static-asset fast path is traded for a uniform security boundary.
- Non-browser clients against the deployed hostname need an Access
  service token in addition to their application credential - by design,
  the edge admits nobody anonymous.
- The Worker trusts Access JWTs *in addition to* its own session, never
  instead of it: removing Access config later (or an edge outage policy
  change) cannot widen application-level permissions.
