"""Signed-session auth with seeded demo users (RC1-707).

Pure Python (hmac/hashlib/base64 only), so pytest exercises exactly the code
the Worker and the Durable Object run. Sessions are HMAC-SHA256-signed
tokens; the signing secret (SESSION_SECRET) comes from the environment
(.dev.vars locally, a Wrangler secret once deploys are authorized) and auth
fails closed when it is missing.

Identity source today is DEMO_USERS: a fixed, clearly-flagged roster for
reviewers, one user per role, logged in by id with no password. RC1-716
(Okta OIDC) replaces the identity source and disables demo login whenever
Okta configuration is present; the session format, verification, and role
checks here stay.

Roles are ordered: approver > planner > viewer. A role satisfies any
requirement at or below its rank (PRD "Users and roles").
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

ROLE_RANK = {"viewer": 0, "planner": 1, "approver": 2}

SESSION_TTL_SECONDS = 12 * 60 * 60

DEMO_USERS = [
    {"id": "demo-viewer", "name": "Demo Viewer", "role": "viewer"},
    {"id": "demo-planner", "name": "Demo Planner", "role": "planner"},
    {"id": "demo-approver", "name": "Demo Approver", "role": "approver"},
]


def demo_user(user_id):
    for user in DEMO_USERS:
        if user["id"] == user_id:
            return user
    return None


def has_role(actor, required):
    """True when the actor's role is at or above the required role."""
    if not actor or actor.get("role") not in ROLE_RANK:
        return False
    return ROLE_RANK[actor["role"]] >= ROLE_RANK[required]


# ---------------------------------------------------------------------------
# Signed session tokens
# ---------------------------------------------------------------------------


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _signature(secret: str, payload_b64: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()


def sign_session(secret, user_id, role, now, ttl_seconds=SESSION_TTL_SECONDS):
    """Issue a session token. `now` is epoch seconds (caller-supplied, so
    tests are deterministic)."""
    payload = {
        "uid": user_id,
        "role": role,
        "iat": int(now),
        "exp": int(now) + int(ttl_seconds),
    }
    payload_b64 = _b64encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    return f"{payload_b64}.{_signature(secret, payload_b64)}"


def verify_session(secret, token, now):
    """Verify a session token. Returns (actor, error): exactly one is None.

    The actor dict is {"id", "role", "name"} (name resolved from DEMO_USERS
    when known). Errors are short machine-readable strings.
    """
    if not secret:
        return None, "session secret not configured"
    if not token or "." not in token:
        return None, "missing or malformed session token"
    payload_b64, _, signature = token.rpartition(".")
    if not hmac.compare_digest(signature, _signature(secret, payload_b64)):
        return None, "invalid session signature"
    try:
        payload = json.loads(_b64decode(payload_b64))
    except (ValueError, json.JSONDecodeError):
        return None, "malformed session payload"
    if payload.get("role") not in ROLE_RANK or not payload.get("uid"):
        return None, "malformed session payload"
    if int(now) >= int(payload.get("exp", 0)):
        return None, "session expired"
    user = demo_user(payload["uid"])
    return {
        "id": payload["uid"],
        "role": payload["role"],
        "name": user["name"] if user else payload["uid"],
    }, None
