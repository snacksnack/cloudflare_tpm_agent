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


# ---------------------------------------------------------------------------
# CSRF evidence check (RC1-716): Origin first, Sec-Fetch-Site second,
# cookie-authenticated requests with neither header fail closed.
# ---------------------------------------------------------------------------

ORIGIN = "http://localhost:8787"


def csrf(method="POST", origin=None, sfs=None, cookie=True, request_origin=ORIGIN):
    return auth.csrf_check(method, request_origin, origin, sfs, cookie)


def test_csrf_reads_are_exempt():
    assert csrf(method="GET", origin="https://evil.example.com") is None
    assert csrf(method="HEAD", sfs="cross-site") is None


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_csrf_guards_every_mutating_method(method):
    assert csrf(method=method, origin="https://evil.example.com") is not None


def test_csrf_matching_origin_passes():
    assert csrf(origin="http://localhost:8787") is None
    # Case and trailing-slash tolerant, nothing more.
    assert csrf(origin="HTTP://LOCALHOST:8787/") is None


def test_csrf_cross_origin_rejected():
    assert "does not match" in csrf(origin="https://evil.example.com")


def test_csrf_same_site_but_cross_origin_rejected():
    # Another subdomain of the same site: SameSite=Lax cookies WOULD ride
    # along and Sec-Fetch-Site would say "same-site" - the Origin check is
    # what refuses it.
    assert (
        csrf(
            origin="https://other.copilot.example.com",
            request_origin="https://copilot.example.com",
        )
        is not None
    )
    # Same host, different port, is also a different origin.
    assert (
        csrf(origin="http://localhost:9999", request_origin="http://localhost:8787")
        is not None
    )


def test_csrf_null_origin_rejected():
    assert csrf(origin="null") is not None


def test_csrf_origin_outranks_sec_fetch_site():
    # A lying pair: Origin mismatch is refused even if SFS says same-origin.
    assert csrf(origin="https://evil.example.com", sfs="same-origin") is not None


def test_csrf_sec_fetch_site_fallback():
    assert csrf(sfs="same-origin") is None
    assert csrf(sfs="none") is None  # user-typed navigation
    assert csrf(sfs="same-site") is not None  # sibling origin: refused
    assert csrf(sfs="cross-site") is not None


def test_csrf_missing_headers_fail_closed_for_cookie_auth():
    error = csrf(cookie=True)
    assert error is not None
    assert "Bearer" in error  # the refusal tells scripts the supported path


def test_csrf_missing_headers_allowed_without_ambient_credentials():
    # Bearer clients (and unauthenticated requests, which 401 downstream)
    # carry no ambient credential, so there is nothing to forge.
    assert csrf(cookie=False) is None
