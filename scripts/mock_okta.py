"""Mock Okta tenant for verifying the RC1-716 OIDC flow END TO END locally.

THIS IS A MOCK, and every verification run against it must be labeled as
such: it proves the Worker's flow mechanics (authorize redirect, state/PKCE
transaction, code exchange, RS256 ID-token validation against a JWKS,
group-to-role mapping) against a server the Worker treats as Okta - it does
NOT prove the live Okta tenant integration, which needs the real app
(README "Okta OIDC authentication").

It implements just enough of Okta's org-authorization-server surface:

  GET  /oauth2/v1/authorize  - immediately redirects back with a code
                               (append &mock_groups=a,b to choose the
                               groups claim; default program-copilot-planner;
                               append &mock_tamper=signature to corrupt the
                               ID token's signature, for exercising the
                               Worker's live rejection path)
  POST /oauth2/v1/token      - verifies the PKCE code_verifier against the
                               challenge, returns a signed id_token
  GET  /oauth2/v1/keys       - the JWKS for the run's generated RSA key

Run:  uv run python scripts/mock_okta.py [--port 9780]
Then point .dev.vars at it:
  OKTA_ISSUER=http://localhost:9780
  OKTA_CLIENT_ID=mock-client
  OKTA_CLIENT_SECRET=mock-secret
"""

import argparse
import base64
import hashlib
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = "mock-okta-key"
CLIENT_ID = "mock-client"
CLIENT_SECRET = "mock-secret"
DEFAULT_GROUPS = ["program-copilot-planner"]

# code -> pending login details (single-use, like Okta's)
CODES = {}


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def jwks():
    numbers = KEY.public_key().public_numbers()

    def int_bytes(value):
        return value.to_bytes((value.bit_length() + 7) // 8, "big")

    return {
        "keys": [
            {
                "kty": "RSA",
                "kid": KID,
                "use": "sig",
                "alg": "RS256",
                "n": b64url(int_bytes(numbers.n)),
                "e": b64url(int_bytes(numbers.e)),
            }
        ]
    }


def sign_id_token(issuer, nonce, groups, tamper=False):
    now = int(time.time())
    header = {"alg": "RS256", "kid": KID, "typ": "JWT"}
    claims = {
        "iss": issuer,
        "aud": CLIENT_ID,
        "sub": "00u-mock-okta-user",
        "name": "Mock Okta User",
        "email": "mock.user@example.com",
        "iat": now,
        "exp": now + 3600,
        "nonce": nonce,
        "groups": groups,
    }
    signing_input = (
        f"{b64url(json.dumps(header).encode())}."
        f"{b64url(json.dumps(claims).encode())}"
    )
    signature = KEY.sign(
        signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    if tamper:
        signature = bytes([signature[0] ^ 0x01]) + signature[1:]
    return f"{signing_input}.{b64url(signature)}"


class Handler(BaseHTTPRequestHandler):
    def _json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/oauth2/v1/keys":
            return self._json(jwks())
        if url.path == "/oauth2/v1/authorize":
            required = {
                "client_id",
                "redirect_uri",
                "state",
                "nonce",
                "code_challenge",
            }
            if params.get("code_challenge_method") != "S256" or not required <= set(
                params
            ):
                return self._json({"error": "invalid authorize request"}, 400)
            code = secrets.token_urlsafe(16)
            CODES[code] = {
                "nonce": params["nonce"],
                "challenge": params["code_challenge"],
                "redirect_uri": params["redirect_uri"],
                "groups": [
                    g
                    for g in params.get("mock_groups", "").split(",")
                    if g
                ]
                or DEFAULT_GROUPS,
                "tamper": params.get("mock_tamper") == "signature",
            }
            location = (
                f"{params['redirect_uri']}?"
                f"{urlencode({'code': code, 'state': params['state']})}"
            )
            self.send_response(302)
            self.send_header("Location", location)
            self.end_headers()
            return None
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/oauth2/v1/token":
            return self._json({"error": "not found"}, 404)
        length = int(self.headers.get("Content-Length") or 0)
        form = {
            k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()
        }
        pending = CODES.pop(form.get("code", ""), None)  # single-use
        verifier = form.get("code_verifier", "")
        challenge_ok = pending is not None and b64url(
            hashlib.sha256(verifier.encode()).digest()
        ) == pending["challenge"]
        if (
            pending is None
            or not challenge_ok
            or form.get("grant_type") != "authorization_code"
            or form.get("client_id") != CLIENT_ID
            or form.get("client_secret") != CLIENT_SECRET
            or form.get("redirect_uri") != pending["redirect_uri"]
        ):
            return self._json({"error": "invalid_grant"}, 400)
        issuer = f"http://{self.headers.get('Host')}"
        return self._json(
            {
                "token_type": "Bearer",
                "expires_in": 3600,
                "access_token": secrets.token_urlsafe(16),
                "id_token": sign_id_token(
                    issuer,
                    pending["nonce"],
                    pending["groups"],
                    tamper=pending["tamper"],
                ),
            }
        )

    def log_message(self, fmt, *args):  # quiet
        print(f"[mock-okta] {self.address_string()} {fmt % args}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9780)
    args = parser.parse_args()
    server = HTTPServer(("localhost", args.port), Handler)
    print(
        f"mock Okta listening on http://localhost:{args.port} "
        f"(client_id={CLIENT_ID}; NOT a live-tenant check)"
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
