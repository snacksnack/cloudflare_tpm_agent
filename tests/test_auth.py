"""Signed-session auth: token round trips, tampering, expiry, fail-closed
behavior, demo users, and the role hierarchy (RC1-707)."""

import json

import pytest

import auth

SECRET = "unit-test-secret"
NOW = 1_764_590_400  # 2026-12-01T12:00:00Z


def _issue(role="planner", user_id=None, now=NOW, secret=SECRET):
    uid = user_id or f"demo-{role}"
    return auth.sign_session(secret, uid, role, now)


def test_sign_verify_round_trip():
    token = _issue("approver")
    actor, error = auth.verify_session(SECRET, token, NOW + 60)
    assert error is None
    assert actor == {"id": "demo-approver", "role": "approver", "name": "Demo Approver"}


def test_expired_session_rejected():
    token = _issue(now=NOW)
    actor, error = auth.verify_session(
        SECRET, token, NOW + auth.SESSION_TTL_SECONDS + 1
    )
    assert actor is None
    assert error == "session expired"


def test_tampered_payload_rejected():
    token = _issue("viewer")
    payload_b64, _, signature = token.rpartition(".")
    # Re-encode the payload with the role swapped; the signature no longer
    # matches, so the privilege escalation is refused.
    payload = json.loads(auth._b64decode(payload_b64))
    payload["role"] = "approver"
    forged = auth._b64encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    )
    actor, error = auth.verify_session(SECRET, f"{forged}.{signature}", NOW + 60)
    assert actor is None
    assert error == "invalid session signature"


def test_wrong_secret_rejected():
    token = _issue()
    actor, error = auth.verify_session("other-secret", token, NOW + 60)
    assert actor is None
    assert error == "invalid session signature"


def test_missing_secret_fails_closed():
    token = _issue()
    actor, error = auth.verify_session(None, token, NOW + 60)
    assert actor is None
    assert "not configured" in error


@pytest.mark.parametrize("token", [None, "", "garbage", "a.b"])
def test_malformed_tokens_rejected(token):
    actor, error = auth.verify_session(SECRET, token, NOW)
    assert actor is None
    assert error


def test_unknown_role_in_payload_rejected():
    token = _issue(role="superuser")
    actor, error = auth.verify_session(SECRET, token, NOW + 60)
    assert actor is None
    assert error == "malformed session payload"


def test_demo_users_cover_each_role_exactly_once():
    assert [u["role"] for u in auth.DEMO_USERS] == ["viewer", "planner", "approver"]
    assert auth.demo_user("demo-planner")["name"] == "Demo Planner"
    assert auth.demo_user("nobody") is None


@pytest.mark.parametrize(
    "role,required,expected",
    [
        ("viewer", "viewer", True),
        ("viewer", "planner", False),
        ("viewer", "approver", False),
        ("planner", "viewer", True),
        ("planner", "planner", True),
        ("planner", "approver", False),
        ("approver", "viewer", True),
        ("approver", "planner", True),
        ("approver", "approver", True),
    ],
)
def test_role_hierarchy(role, required, expected):
    assert auth.has_role({"id": "x", "role": role}, required) is expected


def test_has_role_rejects_missing_or_unknown_actor():
    assert auth.has_role(None, "viewer") is False
    assert auth.has_role({}, "viewer") is False
    assert auth.has_role({"role": "root"}, "viewer") is False
