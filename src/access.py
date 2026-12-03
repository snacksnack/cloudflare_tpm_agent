"""Cloudflare Access edge layer (RC1-717): pure helpers for verifying the
Access JWT inside the Worker.

When the app is deployed, a Cloudflare Access application (Okta as the Zero
Trust identity provider) protects the hostname before requests reach the
Worker. Access injects a signed JWT into every proxied request
(`Cf-Access-Jwt-Assertion`); this module verifies that JWT against the
team's public keys so a request that somehow bypasses the edge - an
alternate hostname, a direct origin fetch - is still rejected. The Worker's
own Okta OIDC session (src/oidc.py) stays the application-level identity:
roles, audit identities, and sessions are unchanged by this layer.

Everything here is pure Python, mirroring the repo's pure-module pattern:
pytest exercises exactly the code the Worker runs, and src/entry.py adds
only the runtime pieces (header extraction, outbound fetch, WebCrypto). The
JWT orchestration deliberately reuses src/oidc.py's hardened pieces -
`select_jwk` pins the algorithm to RS256 before any cryptographic code runs
and selects the key by `kid`, and the actual RSA check is the same injected
supported implementation (WebCrypto in the Worker, `cryptography` in
tests). No hand-rolled cryptography, per ADR-003's rule.

Configuration (both must be present to enforce; names only, values are
deploy-time Wrangler configuration):
  CF_ACCESS_TEAM_DOMAIN - the Zero Trust team domain
                          (e.g. yourteam.cloudflareaccess.com)
  CF_ACCESS_AUD         - the Access application's audience (AUD) tag

Local dev and the reviewer demo set neither, so enforcement is off there.
Partial configuration fails closed (every request refused), never silently
off - the same rule the Okta configuration follows (ADR-003).
"""

from __future__ import annotations

import inspect
import json

import oidc

ACCESS_VARS = ("CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD")

ACCESS_JWT_HEADER = "Cf-Access-Jwt-Assertion"

# Relative to the protected hostname; clears the Access session for this
# application. The Worker hands it to the UI at logout so both session
# layers end (the Worker session cookie is cleared in the same response).
ACCESS_LOGOUT_PATH = "/cdn-cgi/access/logout"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def config_state(get):
    """Classify the environment's Access configuration.

    `get` maps a var name to its value (or None). Returns one of
      ("configured", config_dict)
      ("partial", [missing var names])   - fail closed, never silently off
      ("absent", None)                   - edge layer not in play (local dev)
    """
    values = {name: (get(name) or "").strip() for name in ACCESS_VARS}
    missing = [name for name, value in values.items() if not value]
    if len(missing) == len(ACCESS_VARS):
        return "absent", None
    if missing:
        return "partial", missing
    team = values["CF_ACCESS_TEAM_DOMAIN"]
    return "configured", {
        "team_base": team_base(team),
        "aud": values["CF_ACCESS_AUD"],
    }


def team_base(team_domain):
    """Origin of the Zero Trust team, from a bare domain or a full URL.

    Access sets the JWT issuer to `https://<team>.cloudflareaccess.com`; a
    bare domain therefore becomes https. An explicit scheme is kept so the
    labeled local mock (scripts/mock_access.py, plain http) can stand in -
    the same latitude OKTA_ISSUER gives scripts/mock_okta.py.
    """
    base = (team_domain or "").strip().rstrip("/")
    if base.startswith("http://") or base.startswith("https://"):
        return base
    return f"https://{base}"


def certs_url(config):
    """Where the team's public signing keys live. The response is a JWKS
    (plus PEM copies the Worker ignores); `keys` is all we read."""
    return f"{config['team_base']}/cdn-cgi/access/certs"


# ---------------------------------------------------------------------------
# Access JWT validation
# ---------------------------------------------------------------------------


async def validate_access_jwt(token, jwks, config, now, verify_signature):
    """Validate a Cf-Access-Jwt-Assertion value. Returns (claims, error):
    exactly one is None.

    Checks, in order: JWS structure, alg pinned to RS256 and signing key
    selected by `kid` (oidc.select_jwk - shared, already hardened against
    alg confusion), the RS256 signature via the injected supported
    implementation, then the claims: iss must be the team origin, aud must
    contain this application's AUD tag (a JWT minted for a different Access
    application fails here), exp/iat with the shared clock leeway, and an
    identity - `sub` for a user login, `common_name` for an Access service
    token (how non-browser clients such as the parked Datadog synthetic or
    the admin scripts authenticate at the edge).

    Nothing after the signature check runs unless it passed, and no claim
    is read from an unverified token - the same orchestration rules
    ADR-003 pins for ID tokens.
    """
    parts = (token or "").split(".")
    if len(parts) != 3:
        return None, "missing or malformed Access token"
    header_b64, payload_b64, signature_b64 = parts
    try:
        header = json.loads(oidc._decode_segment(header_b64))
        claims = json.loads(oidc._decode_segment(payload_b64))
        signature = oidc._decode_segment(signature_b64)
    except (ValueError, json.JSONDecodeError):
        return None, "missing or malformed Access token"
    key, error = oidc.select_jwk(header, jwks)
    if error:
        return None, error
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    verified = verify_signature(key, signing_input, signature)
    if inspect.isawaitable(verified):
        verified = await verified
    if not verified:
        return None, "invalid Access token signature"
    if claims.get("iss") != config["team_base"]:
        return None, "Access token issuer mismatch"
    aud = claims.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if config["aud"] not in audiences:
        return None, "Access token audience mismatch"
    try:
        exp = int(claims.get("exp", 0))
        iat = int(claims.get("iat", 0))
    except (TypeError, ValueError):
        return None, "missing or malformed Access token"
    if int(now) >= exp + oidc.CLOCK_LEEWAY_SECONDS:
        return None, "Access token expired"
    if iat > int(now) + oidc.CLOCK_LEEWAY_SECONDS:
        return None, "Access token issued in the future"
    if not claims.get("sub") and not claims.get("common_name"):
        return None, "Access token carries no identity"
    return claims, None
