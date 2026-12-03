"""Cloudflare Access edge layer (RC1-717): configuration switch and Access
JWT validation.

These are MOCKED-identity tests, like tests/test_oidc.py: Access JWTs are
signed here with a locally generated RSA key, so src/access.py's validation
orchestration is exercised against real RS256 signatures - no test talks to
a live Zero Trust team, and no edge enforcement (the Access application in
front of the hostname) is proven here. That half of the layer is live
verification, tracked in ADR-004.

The verifier is injected (`cryptography`, test-only dependency), mirroring
the Worker's WebCrypto injection, and the shared oidc.select_jwk pins -
alg confusion, unknown kid - are re-asserted through the Access path.
"""

import asyncio
import base64
import json
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import access

SECRET_NOW = 1_764_590_400  # 2026-12-01T12:00:00Z
TEAM = "integrator-test.cloudflareaccess.com"
TEAM_BASE = f"https://{TEAM}"
AUD = "aud-tag-0123456789abcdef"
KID = "access-test-key"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)

CONFIG = {"team_base": TEAM_BASE, "aud": AUD}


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


def make_jwt(claims=None, key=KEY, kid=KID, alg="RS256", tamper_signature=False):
    payload = {
        "iss": TEAM_BASE,
        "aud": [AUD],
        "sub": "okta-user-uuid",
        "email": "user@example.com",
        "iat": SECRET_NOW - 60,
        "exp": SECRET_NOW + 3600,
    }
    payload.update(claims or {})
    header = {"alg": alg, "kid": kid, "typ": "JWT"}
    signing_input = (
        f"{b64url(json.dumps(header).encode())}."
        f"{b64url(json.dumps(payload).encode())}"
    )
    signature = key.sign(
        signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    if tamper_signature:
        signature = bytes([signature[0] ^ 0xFF]) + signature[1:]
    return f"{signing_input}.{b64url(signature)}"


def crypto_verify(jwk, signing_input, signature):
    """The injected supported implementation, as the Worker injects
    WebCrypto: rebuild the public key from the JWK and verify RS256."""
    n = int.from_bytes(
        base64.urlsafe_b64decode(jwk["n"] + "=" * (-len(jwk["n"]) % 4)), "big"
    )
    e = int.from_bytes(
        base64.urlsafe_b64decode(jwk["e"] + "=" * (-len(jwk["e"]) % 4)), "big"
    )
    public = rsa.RSAPublicNumbers(e, n).public_key()
    try:
        public.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        return True
    except InvalidSignature:
        return False


def validate(token, keys=None, config=CONFIG, now=SECRET_NOW, verifier=crypto_verify):
    return asyncio.run(
        access.validate_access_jwt(
            token, keys if keys is not None else jwks(), config, now, verifier
        )
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def getter(values):
    return lambda name: values.get(name)


def test_config_absent_without_any_vars():
    kind, config = access.config_state(getter({}))
    assert kind == "absent" and config is None


def test_config_partial_fails_closed_naming_missing_vars():
    kind, missing = access.config_state(
        getter({"CF_ACCESS_TEAM_DOMAIN": TEAM})
    )
    assert kind == "partial"
    assert missing == ["CF_ACCESS_AUD"]


def test_config_blank_values_count_as_missing():
    kind, _ = access.config_state(
        getter({"CF_ACCESS_TEAM_DOMAIN": "  ", "CF_ACCESS_AUD": AUD})
    )
    assert kind == "partial"


def test_config_complete():
    kind, config = access.config_state(
        getter({"CF_ACCESS_TEAM_DOMAIN": TEAM, "CF_ACCESS_AUD": AUD})
    )
    assert kind == "configured"
    assert config == {"team_base": TEAM_BASE, "aud": AUD}


def test_team_base_defaults_to_https_and_keeps_explicit_scheme():
    # Bare domain -> https (Access's issuer form); an explicit scheme is
    # kept so the labeled local mock (plain http) can stand in.
    assert access.team_base(TEAM) == TEAM_BASE
    assert access.team_base(f"{TEAM}/") == TEAM_BASE
    assert access.team_base("http://localhost:9781") == "http://localhost:9781"


def test_certs_url():
    assert access.certs_url(CONFIG) == f"{TEAM_BASE}/cdn-cgi/access/certs"


# ---------------------------------------------------------------------------
# JWT validation
# ---------------------------------------------------------------------------


def test_valid_jwt_passes_and_returns_claims():
    claims, error = validate(make_jwt())
    assert error is None
    assert claims["sub"] == "okta-user-uuid"


def test_missing_and_malformed_tokens_are_refused():
    for token in (None, "", "only.two", "a.b.c.d", "x"):
        claims, error = validate(token)
        assert claims is None
        assert error == "missing or malformed Access token"


def test_tampered_signature_is_refused():
    claims, error = validate(make_jwt(tamper_signature=True))
    assert claims is None
    assert error == "invalid Access token signature"


def test_token_signed_by_another_key_is_refused():
    claims, error = validate(make_jwt(key=OTHER_KEY))
    assert claims is None
    assert error == "invalid Access token signature"


def test_alg_confusion_is_refused_before_the_verifier_runs():
    def must_not_run(jwk, signing_input, signature):
        raise AssertionError("verifier reached despite pinned-alg failure")

    for alg in ("none", "HS256", "RS512"):
        claims, error = validate(make_jwt(alg=alg), verifier=must_not_run)
        assert claims is None
        assert error == f"unsupported alg {alg!r}"


def test_unknown_kid_is_refused():
    claims, error = validate(make_jwt(kid="rotated-away"))
    assert claims is None
    assert error == "unknown key id"


def test_claims_unread_when_signature_fails():
    # A tampered token with a hostile issuer must fail as a signature
    # problem - its claims were never trusted enough to compare.
    hostile = make_jwt(claims={"iss": "https://evil.example"}, tamper_signature=True)
    claims, error = validate(hostile)
    assert claims is None
    assert error == "invalid Access token signature"


def test_issuer_mismatch_is_refused():
    claims, error = validate(make_jwt(claims={"iss": "https://other-team.cloudflareaccess.com"}))
    assert error == "Access token issuer mismatch"


def test_audience_mismatch_is_refused():
    # A valid JWT minted for a DIFFERENT Access application must not open
    # this one.
    claims, error = validate(make_jwt(claims={"aud": ["another-app-aud"]}))
    assert error == "Access token audience mismatch"


def test_audience_accepts_string_or_list():
    _, error = validate(make_jwt(claims={"aud": AUD}))
    assert error is None
    _, error = validate(make_jwt(claims={"aud": ["other", AUD]}))
    assert error is None


def test_expired_token_is_refused_with_leeway():
    _, error = validate(make_jwt(claims={"exp": SECRET_NOW - 120}))
    assert error == "Access token expired"
    # within the 60s leeway: still accepted
    _, error = validate(make_jwt(claims={"exp": SECRET_NOW - 30}))
    assert error is None


def test_future_iat_is_refused():
    _, error = validate(make_jwt(claims={"iat": SECRET_NOW + 3600}))
    assert error == "Access token issued in the future"


def test_identity_required_user_or_service_token():
    # No sub and no common_name: refused.
    _, error = validate(make_jwt(claims={"sub": ""}))
    assert error == "Access token carries no identity"
    # Access service token (how non-browser clients pass the edge):
    # empty sub, common_name carries the token's identity.
    claims, error = validate(
        make_jwt(claims={"sub": "", "common_name": "ci-service-token"})
    )
    assert error is None
    assert claims["common_name"] == "ci-service-token"


def test_async_verifier_supported():
    async def async_verify(jwk, signing_input, signature):
        return crypto_verify(jwk, signing_input, signature)

    claims, error = validate(make_jwt(), verifier=async_verify)
    assert error is None and claims["sub"] == "okta-user-uuid"
