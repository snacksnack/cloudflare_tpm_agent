"""Okta OIDC identity source (RC1-716): pure helpers for the
authorization-code + PKCE flow.

Everything here is pure Python (hashlib/hmac/base64/json only), so pytest
exercises exactly the code the Worker runs; src/entry.py wires these helpers
to the Workers runtime (redirects, outbound fetch, cookies). The session
substrate (src/auth.py) is unchanged: this module swaps the identity source,
not the session format or the role model.

Decisions (ADR-003):
- Endpoints are derived from the issuer (Okta's two documented authorization
  server layouts) instead of fetching the discovery document on every cold
  start.
- ID-token signatures are verified in pure Python (RSASSA-PKCS1-v1_5 with
  SHA-256, public-key operations only - no private-key or timing-sensitive
  secret handling), against the tenant's JWKS fetched by the Worker.
- Demo login is local-only: it engages only when NO Okta configuration is
  present AND the request host is localhost. Anywhere else, missing
  configuration fails closed - there is no login path at all.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from urllib.parse import urlencode, urlparse

import auth

OKTA_VARS = ("OKTA_ISSUER", "OKTA_CLIENT_ID", "OKTA_CLIENT_SECRET")

# Okta group -> role. Group names are tenant configuration; override with the
# OKTA_GROUP_VIEWER / OKTA_GROUP_PLANNER / OKTA_GROUP_APPROVER vars.
DEFAULT_GROUPS = {
    "viewer": "program-copilot-viewer",
    "planner": "program-copilot-planner",
    "approver": "program-copilot-approver",
}

SCOPES = "openid profile email groups"

# A login transaction (state + nonce + PKCE verifier) must complete within
# this window; it is signed with the same SESSION_SECRET as sessions.
TRANSACTION_TTL_SECONDS = 600

# DER prefix of the SHA-256 DigestInfo used by EMSA-PKCS1-v1_5 (RFC 8017).
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")

CLOCK_LEEWAY_SECONDS = 60


# ---------------------------------------------------------------------------
# Configuration and mode
# ---------------------------------------------------------------------------


def config_state(get):
    """Classify the environment's Okta configuration.

    `get` maps a var name to its value (or None). Returns one of
      ("configured", config_dict)
      ("partial", [missing var names])   - fail closed, never fall back
      ("absent", None)
    """
    values = {name: (get(name) or "").strip() for name in OKTA_VARS}
    missing = [name for name, value in values.items() if not value]
    if len(missing) == len(OKTA_VARS):
        return "absent", None
    if missing:
        return "partial", missing
    groups = {
        role: (get(f"OKTA_GROUP_{role.upper()}") or "").strip() or default
        for role, default in DEFAULT_GROUPS.items()
    }
    return "configured", {
        "issuer": values["OKTA_ISSUER"].rstrip("/"),
        "client_id": values["OKTA_CLIENT_ID"],
        "client_secret": values["OKTA_CLIENT_SECRET"],
        # group name -> role, highest rank winning on multiple matches
        "group_role_map": {name: role for role, name in groups.items()},
    }


def endpoints(issuer):
    """Okta authorization-server endpoints, derived from the issuer.

    Okta has exactly two layouts: the org authorization server
    (https://tenant.okta.com -> /oauth2/v1/...) and a custom authorization
    server (https://tenant.okta.com/oauth2/<id> -> <issuer>/v1/...).
    """
    base = issuer.rstrip("/")
    prefix = base if "/oauth2" in urlparse(base).path else f"{base}/oauth2"
    return {
        "authorize": f"{prefix}/v1/authorize",
        "token": f"{prefix}/v1/token",
        "jwks": f"{prefix}/v1/keys",
    }


def is_local_host(hostname):
    host = (hostname or "").strip("[]").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


def auth_mode(config_kind, hostname):
    """Which login path is active.

    okta          - Okta configuration complete: OIDC is the only login
    demo          - no Okta configuration AND the request host is local
    misconfigured - partial Okta configuration: fail closed
    disabled      - no Okta configuration on a non-local host: fail closed
    """
    if config_kind == "configured":
        return "okta"
    if config_kind == "partial":
        return "misconfigured"
    if is_local_host(hostname):
        return "demo"
    return "disabled"


def demo_login_allowed(config_kind, hostname):
    return auth_mode(config_kind, hostname) == "demo"


# ---------------------------------------------------------------------------
# Authorization request (PKCE)
# ---------------------------------------------------------------------------


def pkce_challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return auth._b64encode(digest)


def authorize_url(config, redirect_uri, state, nonce, code_verifier):
    query = urlencode(
        {
            "client_id": config["client_id"],
            "response_type": "code",
            "scope": SCOPES,
            "redirect_uri": redirect_uri,
            "state": state,
            "nonce": nonce,
            "code_challenge": pkce_challenge(code_verifier),
            "code_challenge_method": "S256",
        }
    )
    return f"{endpoints(config['issuer'])['authorize']}?{query}"


def token_request_body(config, code, redirect_uri, code_verifier):
    """Form body for the authorization-code exchange (client secret + PKCE)."""
    return urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": config["client_id"],
            "client_secret": config["client_secret"],
            "code_verifier": code_verifier,
        }
    )


# ---------------------------------------------------------------------------
# Login transaction (state/nonce/verifier across the redirect)
# ---------------------------------------------------------------------------


def sign_transaction(secret, state, nonce, code_verifier, redirect_uri, now):
    payload = {
        "state": state,
        "nonce": nonce,
        "verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "exp": int(now) + TRANSACTION_TTL_SECONDS,
    }
    payload_b64 = auth._b64encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    return f"{payload_b64}.{auth._signature(secret, payload_b64)}"


def verify_transaction(secret, token, state, now):
    """Validate the login-transaction cookie against the callback's `state`.

    Returns (transaction, error): exactly one is None. The state comparison
    is the CSRF check for the OIDC flow - a forged callback cannot present a
    state matching a transaction this server signed for this browser.
    """
    if not secret:
        return None, "session secret not configured"
    if not token or "." not in token:
        return None, "missing login transaction"
    payload_b64, _, signature = token.rpartition(".")
    if not hmac.compare_digest(signature, auth._signature(secret, payload_b64)):
        return None, "invalid login transaction"
    try:
        payload = json.loads(auth._b64decode(payload_b64))
    except (ValueError, json.JSONDecodeError):
        return None, "invalid login transaction"
    if int(now) >= int(payload.get("exp", 0)):
        return None, "login transaction expired"
    if not state or not hmac.compare_digest(str(payload.get("state")), str(state)):
        return None, "state mismatch"
    return payload, None


# ---------------------------------------------------------------------------
# ID-token validation
# ---------------------------------------------------------------------------


def _decode_segment(segment):
    return auth._b64decode(segment)


def _rsassa_pkcs1_v15_verify(n, e, message, signature):
    """RSASSA-PKCS1-v1_5 verification with SHA-256 (RFC 8017 §8.2.2).

    Public-key operation only; the padded encoding is rebuilt in full and
    compared, so no padding parsing happens on attacker-controlled bytes.
    """
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    digest_info = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    ps_len = k - len(digest_info) - 3
    if ps_len < 8:
        return False
    expected = b"\x00\x01" + b"\xff" * ps_len + b"\x00" + digest_info
    return hmac.compare_digest(em, expected)


def _jwk_to_ints(jwk):
    n = int.from_bytes(auth._b64decode(jwk["n"]), "big")
    e = int.from_bytes(auth._b64decode(jwk["e"]), "big")
    return n, e


def validate_id_token(token, jwks, issuer, client_id, nonce, now):
    """Validate an Okta ID token. Returns (claims, error): one is None.

    Checks, in order: JWS structure, alg is exactly RS256 (anything else,
    `none` included, is rejected before any cryptography), signing key by
    `kid` in the JWKS, RSA signature, then the claims: iss, aud, exp, iat,
    and the nonce bound to this login transaction.
    """
    parts = (token or "").split(".")
    if len(parts) != 3:
        return None, "malformed id_token"
    header_b64, payload_b64, signature_b64 = parts
    try:
        header = json.loads(_decode_segment(header_b64))
        claims = json.loads(_decode_segment(payload_b64))
        signature = _decode_segment(signature_b64)
    except (ValueError, json.JSONDecodeError):
        return None, "malformed id_token"
    if header.get("alg") != "RS256":
        return None, f"unsupported alg {header.get('alg')!r}"
    kid = header.get("kid")
    key = next(
        (
            k
            for k in (jwks or {}).get("keys", [])
            if k.get("kid") == kid and k.get("kty") == "RSA"
        ),
        None,
    )
    if key is None:
        return None, "unknown key id"
    try:
        n, e = _jwk_to_ints(key)
    except (KeyError, ValueError):
        return None, "invalid signing key"
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    if not _rsassa_pkcs1_v15_verify(n, e, signing_input, signature):
        return None, "invalid signature"
    if claims.get("iss") != issuer:
        return None, "issuer mismatch"
    aud = claims.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if client_id not in audiences:
        return None, "audience mismatch"
    try:
        exp = int(claims.get("exp", 0))
        iat = int(claims.get("iat", 0))
    except (TypeError, ValueError):
        return None, "malformed id_token"
    if int(now) >= exp + CLOCK_LEEWAY_SECONDS:
        return None, "id_token expired"
    if iat > int(now) + CLOCK_LEEWAY_SECONDS:
        return None, "id_token issued in the future"
    token_nonce = claims.get("nonce")
    if not token_nonce or not nonce or not hmac.compare_digest(
        str(token_nonce), str(nonce)
    ):
        return None, "nonce mismatch"
    if not claims.get("sub"):
        return None, "missing subject"
    return claims, None


# ---------------------------------------------------------------------------
# Identity mapping
# ---------------------------------------------------------------------------


def role_from_groups(groups, group_role_map):
    """Highest-ranked role among the actor's Okta groups, or None."""
    best = None
    for group in groups or []:
        role = group_role_map.get(group)
        if role is None:
            continue
        if best is None or auth.ROLE_RANK[role] > auth.ROLE_RANK[best]:
            best = role
    return best


def actor_from_claims(claims, group_role_map):
    """Map validated ID-token claims to a session actor.

    The audit identity is the Okta `sub` (stable across logins, unlike email
    or name). Returns (actor, error): one is None; no mapped group means no
    access at all.
    """
    role = role_from_groups(claims.get("groups"), group_role_map)
    if role is None:
        return None, "no Program Copilot role assigned to this Okta user"
    return {
        "id": claims["sub"],
        "role": role,
        "name": claims.get("name") or claims.get("email") or claims["sub"],
    }, None
