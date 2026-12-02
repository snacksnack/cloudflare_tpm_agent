"""Okta OIDC helpers (RC1-716): configuration/mode switch, PKCE, the login
transaction, ID-token validation, and group-to-role mapping.

These are MOCKED-identity tests: ID tokens are signed here with a locally
generated RSA key, so src/oidc.py's validation orchestration is exercised
against real RS256 signatures - but no test talks to a live Okta tenant.
The live walkthrough is tracked separately (README "Okta OIDC
authentication").

src/oidc.py delegates the actual RSA check to an injected supported
implementation (WebCrypto in the Worker). Tests inject an equivalent
verifier built on `cryptography` (test-only dependency), so both signing
and verification here use a vetted library, and the orchestration tests
additionally pin that the verifier is never reached on algorithm or key
failures and that claims are never read on signature failure.
"""

import asyncio
import base64
import json
import time

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import auth
import oidc

SECRET = "unit-test-secret"
NOW = 1_764_590_400  # 2026-12-01T12:00:00Z
ISSUER = "https://integrator-test.okta.com"
CLIENT_ID = "0oa-test-client"
NONCE = "nonce-123"
KID = "test-key"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def jwks(key=KEY, kid=KID):
    numbers = key.public_key().public_numbers()
    def int_bytes(value):
        return value.to_bytes((value.bit_length() + 7) // 8, "big")
    return {
        "keys": [
            {
                "kty": "RSA",
                "kid": kid,
                "use": "sig",
                "alg": "RS256",
                "n": b64url(int_bytes(numbers.n)),
                "e": b64url(int_bytes(numbers.e)),
            }
        ]
    }


def claims(**overrides):
    payload = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "00u-test-subject",
        "name": "Okta Tester",
        "email": "tester@example.com",
        "iat": NOW,
        "exp": NOW + 3600,
        "nonce": NONCE,
        "groups": ["program-copilot-planner"],
    }
    payload.update(overrides)
    return {k: v for k, v in payload.items() if v is not None}


def make_jwt(payload, key=KEY, kid=KID, alg="RS256", tamper_signature=False):
    header = {"alg": alg, "kid": kid, "typ": "JWT"}
    signing_input = (
        f"{b64url(json.dumps(header).encode())}."
        f"{b64url(json.dumps(payload).encode())}"
    )
    signature = key.sign(
        signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    if tamper_signature:
        signature = bytes([signature[0] ^ 0x01]) + signature[1:]
    return f"{signing_input}.{b64url(signature)}"


def env(values):
    return lambda name: values.get(name)


OKTA_ENV = {
    "OKTA_ISSUER": ISSUER,
    "OKTA_CLIENT_ID": CLIENT_ID,
    "OKTA_CLIENT_SECRET": "shh-local-only",
}


# ---------------------------------------------------------------------------
# Configuration and the demo/Okta mode switch
# ---------------------------------------------------------------------------


def test_config_absent():
    assert oidc.config_state(env({})) == ("absent", None)


def test_config_partial_fails_closed_not_demo():
    kind, missing = oidc.config_state(env({"OKTA_ISSUER": ISSUER}))
    assert kind == "partial"
    assert set(missing) == {"OKTA_CLIENT_ID", "OKTA_CLIENT_SECRET"}
    # Partial configuration must never fall back to demo login.
    assert oidc.auth_mode("partial", "localhost") == "misconfigured"
    assert oidc.demo_login_allowed("partial", "localhost") is False


def test_config_complete():
    kind, config = oidc.config_state(env(OKTA_ENV))
    assert kind == "configured"
    assert config["issuer"] == ISSUER
    assert config["client_id"] == CLIENT_ID
    assert config["group_role_map"] == {
        "program-copilot-viewer": "viewer",
        "program-copilot-planner": "planner",
        "program-copilot-approver": "approver",
    }


def test_config_trailing_slash_and_group_overrides():
    values = dict(OKTA_ENV, OKTA_ISSUER=ISSUER + "/", OKTA_GROUP_APPROVER="pc-admins")
    _, config = oidc.config_state(env(values))
    assert config["issuer"] == ISSUER
    assert config["group_role_map"]["pc-admins"] == "approver"
    assert "program-copilot-approver" not in config["group_role_map"]


def test_mode_okta_wins_everywhere():
    assert oidc.auth_mode("configured", "localhost") == "okta"
    assert oidc.auth_mode("configured", "program-copilot.example.com") == "okta"


def test_mode_demo_is_local_only():
    # Exit criterion: demo on when Okta is unconfigured - but only locally.
    assert oidc.auth_mode("absent", "localhost") == "demo"
    assert oidc.auth_mode("absent", "127.0.0.1") == "demo"
    assert oidc.auth_mode("absent", "::1") == "demo"
    assert oidc.auth_mode("absent", "app.localhost") == "demo"
    # Anywhere else, missing configuration fails closed: no login path.
    assert oidc.auth_mode("absent", "program-copilot.example.com") == "disabled"
    assert oidc.auth_mode("absent", None) == "disabled"


# ---------------------------------------------------------------------------
# Endpoints and the authorization request
# ---------------------------------------------------------------------------


def test_endpoints_org_authorization_server():
    assert oidc.endpoints(ISSUER) == {
        "authorize": f"{ISSUER}/oauth2/v1/authorize",
        "token": f"{ISSUER}/oauth2/v1/token",
        "jwks": f"{ISSUER}/oauth2/v1/keys",
    }


def test_endpoints_custom_authorization_server():
    issuer = f"{ISSUER}/oauth2/default"
    assert oidc.endpoints(issuer)["authorize"] == f"{issuer}/v1/authorize"
    assert oidc.endpoints(issuer)["jwks"] == f"{issuer}/v1/keys"


def test_pkce_challenge_rfc7636_vector():
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert oidc.pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_authorize_url_carries_flow_protections():
    _, config = oidc.config_state(env(OKTA_ENV))
    url = oidc.authorize_url(
        config, "http://localhost:8787/api/auth/okta/callback", "st", "no", "ver"
    )
    assert url.startswith(f"{ISSUER}/oauth2/v1/authorize?")
    assert "state=st" in url
    assert "nonce=no" in url
    assert f"code_challenge={oidc.pkce_challenge('ver')}" in url
    assert "code_challenge_method=S256" in url
    assert "scope=openid+profile+email+groups" in url
    assert "client_secret" not in url  # the secret never rides in a redirect


def test_token_request_body_uses_code_and_verifier():
    _, config = oidc.config_state(env(OKTA_ENV))
    body = oidc.token_request_body(config, "the-code", "http://cb", "ver")
    assert "grant_type=authorization_code" in body
    assert "code=the-code" in body
    assert "code_verifier=ver" in body
    assert "client_secret=shh-local-only" in body


# ---------------------------------------------------------------------------
# Login transaction (state across the redirect = flow CSRF check)
# ---------------------------------------------------------------------------


def _txn():
    return oidc.sign_transaction(SECRET, "st", NONCE, "ver", "http://cb", NOW)


def test_transaction_round_trip():
    txn, error = oidc.verify_transaction(SECRET, _txn(), "st", NOW + 60)
    assert error is None
    assert (txn["nonce"], txn["verifier"], txn["redirect_uri"]) == (
        NONCE,
        "ver",
        "http://cb",
    )


def test_transaction_state_mismatch_rejected():
    txn, error = oidc.verify_transaction(SECRET, _txn(), "forged", NOW + 60)
    assert txn is None
    assert error == "state mismatch"


def test_transaction_expiry_and_tamper():
    token = _txn()
    _, error = oidc.verify_transaction(
        SECRET, token, "st", NOW + oidc.TRANSACTION_TTL_SECONDS + 1
    )
    assert error == "login transaction expired"
    payload_b64, _, signature = token.rpartition(".")
    _, error = oidc.verify_transaction(
        SECRET, f"{payload_b64}x.{signature}", "st", NOW + 60
    )
    assert error == "invalid login transaction"
    _, error = oidc.verify_transaction(None, token, "st", NOW + 60)
    assert error == "session secret not configured"


# ---------------------------------------------------------------------------
# ID-token validation (real RS256 signatures, local key - mocked identity)
# ---------------------------------------------------------------------------


def crypto_verify(jwk, signing_input, signature):
    """The injected supported implementation for tests: `cryptography`'s
    RS256 verification over the JWK's public numbers - the test-side
    equivalent of the Worker's WebCrypto verifier."""
    n = int.from_bytes(auth._b64decode(jwk["n"]), "big")
    e = int.from_bytes(auth._b64decode(jwk["e"]), "big")
    public_key = rsa.RSAPublicNumbers(e, n).public_key()
    try:
        public_key.verify(
            signature, signing_input, padding.PKCS1v15(), hashes.SHA256()
        )
        return True
    except InvalidSignature:
        return False


def validate(token, jwks_doc=None, nonce=NONCE, now=NOW + 60, verify=None):
    return asyncio.run(
        oidc.validate_id_token(
            token,
            jwks_doc or jwks(),
            ISSUER,
            CLIENT_ID,
            nonce,
            now,
            verify or crypto_verify,
        )
    )


def test_valid_token_accepted():
    got, error = validate(make_jwt(claims()))
    assert error is None
    assert got["sub"] == "00u-test-subject"
    assert got["groups"] == ["program-copilot-planner"]


def test_audience_list_accepted():
    got, error = validate(make_jwt(claims(aud=[CLIENT_ID, "other"])))
    assert error is None and got["sub"]


def test_tampered_signature_rejected():
    _, error = validate(make_jwt(claims(), tamper_signature=True))
    assert error == "invalid signature"


def test_wrong_key_rejected():
    _, error = validate(make_jwt(claims(), key=OTHER_KEY))
    assert error == "invalid signature"


def test_alg_none_and_hs256_rejected_before_the_verifier_runs():
    calls = []

    def recording_verify(jwk, signing_input, signature):
        calls.append(jwk)
        return crypto_verify(jwk, signing_input, signature)

    for alg in ("none", "HS256", "RS512"):
        _, error = validate(make_jwt(claims(), alg=alg), verify=recording_verify)
        assert error == f"unsupported alg {alg!r}"
    assert calls == []  # alg pinning happens before any cryptographic code


def test_unknown_kid_rejected_before_the_verifier_runs():
    calls = []

    def recording_verify(jwk, signing_input, signature):
        calls.append(jwk)
        return True  # even an always-accepting verifier cannot save it

    _, error = validate(make_jwt(claims(), kid="rotated-away"), verify=recording_verify)
    assert error == "unknown key id"
    assert calls == []


def test_signature_failure_short_circuits_before_claims():
    # Tampered signature AND a hostile issuer: the error must be the
    # signature, proving no claim is read from an unverified token.
    token = make_jwt(
        claims(iss="https://evil.example.com"), tamper_signature=True
    )
    _, error = validate(token)
    assert error == "invalid signature"


def test_async_verifier_supported():
    async def async_verify(jwk, signing_input, signature):
        return crypto_verify(jwk, signing_input, signature)

    got, error = validate(make_jwt(claims()), verify=async_verify)
    assert error is None and got["sub"] == "00u-test-subject"
    _, error = validate(make_jwt(claims(), tamper_signature=True), verify=async_verify)
    assert error == "invalid signature"


def test_jwk_missing_modulus_rejected():
    doc = jwks()
    del doc["keys"][0]["n"]
    _, error = validate(make_jwt(claims()), jwks_doc=doc)
    assert error == "invalid signing key"


@pytest.mark.parametrize(
    "override,expected",
    [
        ({"iss": "https://evil.example.com"}, "issuer mismatch"),
        ({"aud": "other-client"}, "audience mismatch"),
        ({"nonce": "stolen"}, "nonce mismatch"),
        ({"nonce": None}, "nonce mismatch"),
        ({"sub": None}, "missing subject"),
        ({"exp": NOW - 3600}, "id_token expired"),
        ({"iat": NOW + 7200}, "id_token issued in the future"),
    ],
)
def test_claim_checks(override, expected):
    _, error = validate(make_jwt(claims(**override)))
    assert error == expected


def test_malformed_tokens_rejected():
    for token in (None, "", "a.b", "not.a.jwt"):
        _, error = validate(token)
        assert error in ("malformed id_token",)


# ---------------------------------------------------------------------------
# Groups -> roles, claims -> actor
# ---------------------------------------------------------------------------

GROUP_MAP = {
    "program-copilot-viewer": "viewer",
    "program-copilot-planner": "planner",
    "program-copilot-approver": "approver",
}


@pytest.mark.parametrize(
    "groups,expected",
    [
        (["program-copilot-viewer"], "viewer"),
        (["program-copilot-planner"], "planner"),
        (["program-copilot-approver"], "approver"),
        (["Everyone", "program-copilot-viewer", "program-copilot-approver"], "approver"),
        (["Everyone"], None),
        ([], None),
        (None, None),
    ],
)
def test_group_role_mapping_all_three_roles(groups, expected):
    assert oidc.role_from_groups(groups, GROUP_MAP) == expected


def test_actor_from_claims_uses_stable_sub_as_audit_identity():
    actor, error = oidc.actor_from_claims(claims(), GROUP_MAP)
    assert error is None
    assert actor == {
        "id": "00u-test-subject",
        "role": "planner",
        "name": "Okta Tester",
    }


def test_actor_name_falls_back_to_email_then_sub():
    actor, _ = oidc.actor_from_claims(claims(name=None), GROUP_MAP)
    assert actor["name"] == "tester@example.com"
    actor, _ = oidc.actor_from_claims(claims(name=None, email=None), GROUP_MAP)
    assert actor["name"] == "00u-test-subject"


def test_actor_without_mapped_group_is_refused():
    actor, error = oidc.actor_from_claims(claims(groups=["Everyone"]), GROUP_MAP)
    assert actor is None
    assert "no Program Copilot role" in error


# ---------------------------------------------------------------------------
# Session substrate integration (src/auth.py)
# ---------------------------------------------------------------------------


def test_okta_session_carries_name_and_survives_demo_shutoff():
    token = auth.sign_session(
        SECRET, "00u-test-subject", "planner", NOW, name="Okta Tester"
    )
    actor, error = auth.verify_session(SECRET, token, NOW + 60, demo_allowed=False)
    assert error is None
    assert actor == {
        "id": "00u-test-subject",
        "role": "planner",
        "name": "Okta Tester",
    }


def test_demo_session_rejected_once_okta_is_configured():
    token = auth.sign_session(SECRET, "demo-approver", "approver", NOW)
    actor, error = auth.verify_session(SECRET, token, NOW + 60, demo_allowed=False)
    assert actor is None
    assert error == "demo sessions are disabled while Okta is configured"
    # And still accepted while demo mode is active (unchanged default).
    actor, error = auth.verify_session(SECRET, token, NOW + 60)
    assert error is None and actor["id"] == "demo-approver"
