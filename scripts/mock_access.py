"""Mock Cloudflare Access team for verifying the RC1-717 Worker-side JWT
check END TO END locally.

THIS IS A MOCK, and every verification run against it must be labeled as
such: it proves the Worker's enforcement mechanics (the Cf-Access-Jwt-
Assertion requirement, certs fetch, RS256 validation through the real
WebCrypto seam, issuer/audience/expiry/identity checks, the fail-closed
refusals) against a server the Worker treats as the Zero Trust team - it
does NOT prove the edge half of the layer (the real Access application in
front of a deployed hostname), which is gated on deploy authorization
(ADR-004).

It serves just enough of a team domain's surface:

  GET /cdn-cgi/access/certs   - the JWKS for the run's generated RSA key
  GET /mint?...               - a signed Access-shaped JWT, for curl:
        aud=<tag>             audience (default mock-aud)
        sub=<id>              subject (default mock-okta-user)
        email=<addr>          email claim (default user@example.com)
        common_name=<name>    mint a service-token-shaped JWT instead
        exp_in=<seconds>      lifetime (default 3600; negative = expired)
        tamper=signature      corrupt the signature (live rejection path)
        tamper=aud            audience "someone-elses-app"
        tamper=iss            issuer "https://evil.example"

Run:  uv run python scripts/mock_access.py [--port 9781]
Then point .dev.vars at it (http scheme = labeled mock latitude):
  CF_ACCESS_TEAM_DOMAIN=http://localhost:9781
  CF_ACCESS_AUD=mock-aud
"""

import argparse
import base64
import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = "mock-access-key"
DEFAULT_AUD = "mock-aud"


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


def mint(issuer, query):
    tamper = (query.get("tamper") or [None])[0]
    exp_in = int((query.get("exp_in") or ["3600"])[0])
    now = int(time.time())
    claims = {
        "iss": "https://evil.example" if tamper == "iss" else issuer,
        "aud": ["someone-elses-app"]
        if tamper == "aud"
        else [(query.get("aud") or [DEFAULT_AUD])[0]],
        "sub": (query.get("sub") or ["mock-okta-user"])[0],
        "email": (query.get("email") or ["user@example.com"])[0],
        "iat": now,
        "exp": now + exp_in,
    }
    common_name = (query.get("common_name") or [None])[0]
    if common_name:
        claims["sub"] = ""
        claims["common_name"] = common_name
        del claims["email"]
    header = {"alg": "RS256", "kid": KID, "typ": "JWT"}
    signing_input = (
        f"{b64url(json.dumps(header).encode())}."
        f"{b64url(json.dumps(claims).encode())}"
    )
    signature = KEY.sign(
        signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    if tamper == "signature":
        signature = bytes([signature[0] ^ 0xFF]) + signature[1:]
    return f"{signing_input}.{b64url(signature)}"


class Handler(BaseHTTPRequestHandler):
    issuer = None  # set in main()

    def _send(self, body, content_type="application/json"):
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/cdn-cgi/access/certs":
            return self._send(json.dumps(jwks()))
        if url.path == "/mint":
            return self._send(mint(self.issuer, parse_qs(url.query)), "text/plain")
        self.send_response(404)
        self.end_headers()

    def log_message(self, fmt, *args):  # quiet
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9781)
    args = parser.parse_args()
    Handler.issuer = f"http://localhost:{args.port}"
    print(
        f"[MOCK Access team - not a live Zero Trust check] {Handler.issuer}\n"
        f"  certs: {Handler.issuer}/cdn-cgi/access/certs\n"
        f"  mint:  {Handler.issuer}/mint?aud={DEFAULT_AUD}"
    )
    HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
