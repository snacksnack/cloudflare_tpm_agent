"""Seed a running Program Copilot Worker with deterministic fixtures.

Generates the fixture locally (same generator the Worker bundles) and POSTs
it to the protected admin endpoint:

    ADMIN_TOKEN=... python scripts/seed.py [--url http://localhost:8787]
                                           [--seed 7]
                                           [--reference-date 2026-12-01]

The token must match the Worker's ADMIN_TOKEN (set it in .dev.vars for
local dev). Pass --reset to clear all program data instead of seeding.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import program_fixtures  # noqa: E402  (path set up above)
import remaining_fixtures  # noqa: E402


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Admin and Access credentials must never follow a redirect.
        return None


def _response_body(response):
    if 300 <= response.code < 400:
        target = urlsplit(response.headers.get("Location", ""))
        return {
            "error": "unexpected_redirect",
            "redirect_host": target.hostname or "",
            "cf_ray": response.headers.get("CF-Ray", ""),
            "message": "Redirect not followed; verify service-token authentication and application policy.",
        }
    raw = response.read()
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        # Do not print HTML, cookies, or redirect URLs: auth error pages may
        # contain credentials or session data. The Ray ID identifies the
        # request in Cloudflare logs without exposing the response body.
        return {
            "error": "non_json_response",
            "content_type": response.headers.get("Content-Type", ""),
            "cf_ray": response.headers.get("CF-Ray", ""),
            "message": "Expected JSON; check Access/Security logs for this request.",
        }


def _post(url, token, payload):
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    # Deployed behind Cloudflare Access (RC1-717) the hostname only admits
    # requests the edge authenticated; non-browser clients use an Access
    # service token. Names only, never committed; unset = local dev.
    client_id = os.environ.get("CF_ACCESS_CLIENT_ID")
    client_secret = os.environ.get("CF_ACCESS_CLIENT_SECRET")
    if client_id and client_secret:
        headers["CF-Access-Client-Id"] = client_id
        headers["CF-Access-Client-Secret"] = client_secret
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=30) as response:
            return response.status, _response_body(response)
    except urllib.error.HTTPError as exc:
        return exc.code, _response_body(exc)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8787")
    parser.add_argument("--token", default=os.environ.get("ADMIN_TOKEN"))
    parser.add_argument("--seed", type=int, default=program_fixtures.DEFAULT_SEED)
    parser.add_argument(
        "--reference-date", default=program_fixtures.DEFAULT_REFERENCE_DATE
    )
    parser.add_argument("--reset", action="store_true", help="clear instead of seed")
    args = parser.parse_args(argv)

    if not args.token:
        print("error: no admin token (set ADMIN_TOKEN or pass --token)", file=sys.stderr)
        return 2

    if args.reset:
        status, body = _post(f"{args.url}/api/admin/reset", args.token, {})
    else:
        fixture = program_fixtures.generate_program(
            seed=args.seed, reference_date=args.reference_date
        )
        remaining_report = remaining_fixtures.generate_remaining_report(
            reference_date=args.reference_date
        )
        print(f"fixture digest: {program_fixtures.fixture_digest(fixture)}")
        print(f"remaining report digest: {remaining_fixtures.report_digest(remaining_report)}")
        status, body = _post(
            f"{args.url}/api/admin/seed",
            args.token,
            {"fixture": fixture, "remaining_report": remaining_report},
        )

    print(f"HTTP {status}")
    print(json.dumps(body, indent=2, sort_keys=True))
    return 0 if 200 <= status < 300 and body.get("error") != "non_json_response" else 1


if __name__ == "__main__":
    sys.exit(main())
