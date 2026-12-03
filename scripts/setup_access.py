"""Cloudflare Access configuration as code (RC1-717).

Declares the Zero Trust objects the Program Copilot needs - the Okta
identity provider, the Access application for the deployed hostname, and
its allow policy - and reconciles them against the account through the
Cloudflare API, idempotently (matched by name: re-running updates in place,
it never duplicates).

SAFE BY DEFAULT: without --apply it only PLANS - it reads the account,
prints what it would create or update, and changes nothing. Account
mutations are gated (PRD: no Cloudflare account changes without explicit
authorization), so run --apply only once the deploy is authorized.

Required environment (names only; values are never committed):
  CLOUDFLARE_API_TOKEN        API token with Access: Apps and Policies +
                              Access: Identity Providers edit on the account
  CLOUDFLARE_ACCOUNT_ID       the Cloudflare account id
  ACCESS_OKTA_CLIENT_ID       client id of the OKTA APP FOR ACCESS - a
                              second Okta OIDC app, separate from the
                              Worker's (its sign-in redirect URI is
                              https://<team>.cloudflareaccess.com/cdn-cgi/
                              access/callback, not the Worker's callback)
  ACCESS_OKTA_CLIENT_SECRET   that app's client secret
  OKTA_ORG_URL                the Okta org URL (https://<tenant>.okta.com)

Usage:
  uv run python scripts/setup_access.py --hostname copilot.example.com          # plan
  uv run python scripts/setup_access.py --hostname copilot.example.com --apply  # execute

On success (--apply) it prints the application's AUD tag: set it and the
team domain on the Worker (CF_ACCESS_TEAM_DOMAIN / CF_ACCESS_AUD wrangler
vars or secrets) so the Worker's own Access JWT check (src/access.py)
switches on. The allow policy admits any identity that authenticated
through the Okta IdP; fine-grained authorization (viewer/planner/approver)
stays in the Worker, mapped from Okta groups (ADR-003) - Access answers
"may you reach this hostname at all", the Worker answers "what may you do".
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.cloudflare.com/client/v4"

IDP_NAME = "program-copilot-okta"
APP_NAME = "Program Copilot"
POLICY_NAME = "program-copilot-okta-users"
SESSION_DURATION = "12h"  # matches the Worker session TTL (auth.py)


def env(name):
    value = (os.environ.get(name) or "").strip()
    if not value:
        sys.exit(f"error: {name} is not set (see the docstring for the full list)")
    return value


def api(token, method, path, body=None):
    request = urllib.request.Request(
        f"{API}{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        sys.exit(f"error: {method} {path} -> HTTP {error.code}: {detail}")
    if not payload.get("success"):
        sys.exit(f"error: {method} {path} -> {payload.get('errors')}")
    return payload["result"]


def find_by_name(items, name):
    return next((item for item in items or [] if item.get("name") == name), None)


def reconcile(token, kind, path, desired, existing, apply):
    """Create or update one named object; in plan mode, only report."""
    if existing is None:
        print(f"  CREATE {kind} {desired['name']!r}")
        if not apply:
            return None
        return api(token, "POST", path, desired)
    changed = any(existing.get(k) != v for k, v in desired.items())
    if changed:
        print(f"  UPDATE {kind} {desired['name']!r} (id {existing['id']})")
        if not apply:
            return existing
        return api(token, "PUT", f"{path}/{existing['id']}", desired)
    print(f"  OK     {kind} {desired['name']!r} already matches")
    return existing


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--hostname", required=True,
        help="the deployed hostname the Access application protects",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="execute the plan (DEFAULT IS PLAN ONLY; account mutations are gated)",
    )
    args = parser.parse_args()

    token = env("CLOUDFLARE_API_TOKEN")
    account = env("CLOUDFLARE_ACCOUNT_ID")
    okta_client_id = env("ACCESS_OKTA_CLIENT_ID")
    okta_client_secret = env("ACCESS_OKTA_CLIENT_SECRET")
    okta_org = env("OKTA_ORG_URL").rstrip("/")

    base = f"/accounts/{account}/access"
    mode = "APPLY" if args.apply else "PLAN (no changes; re-run with --apply)"
    print(f"Access configuration for https://{args.hostname} - {mode}")

    # 1. Okta as the Zero Trust identity provider.
    idps = api(token, "GET", f"{base}/identity_providers")
    desired_idp = {
        "name": IDP_NAME,
        "type": "okta",
        "config": {
            "client_id": okta_client_id,
            "client_secret": okta_client_secret,
            "okta_account": okta_org,
        },
    }
    idp = reconcile(
        token, "identity provider", f"{base}/identity_providers",
        desired_idp, find_by_name(idps, IDP_NAME), args.apply,
    )

    # 2. The Access application for the deployed hostname. Only the Okta
    # IdP is allowed (no one-time PIN fallback), auto-redirecting to it.
    apps = api(token, "GET", f"{base}/apps")
    desired_app = {
        "name": APP_NAME,
        "type": "self_hosted",
        "domain": args.hostname,
        "session_duration": SESSION_DURATION,
        "allowed_idps": [idp["id"]] if idp else ["<okta-idp-id>"],
        "auto_redirect_to_identity": True,
        "skip_interstitial": True,
        "app_launcher_visible": True,
        "http_only_cookie_attribute": True,
    }
    app = reconcile(
        token, "application", f"{base}/apps",
        desired_app, find_by_name(apps, APP_NAME), args.apply,
    )

    # 3. Allow policy: anyone who authenticated through the Okta IdP.
    # Role authorization stays in the Worker (Okta groups -> roles).
    if app and app.get("id"):
        policies = api(token, "GET", f"{base}/apps/{app['id']}/policies")
        desired_policy = {
            "name": POLICY_NAME,
            "decision": "allow",
            "include": [{"login_method": {"id": idp["id"]}}],
            "exclude": [],
            "require": [],
            "precedence": 1,
        }
        reconcile(
            token, "policy", f"{base}/apps/{app['id']}/policies",
            desired_policy, find_by_name(policies, POLICY_NAME), args.apply,
        )
    else:
        print("  (policy planned once the application exists; re-run with --apply)")

    if app and app.get("aud"):
        print("\nApplication AUD tag (set as CF_ACCESS_AUD on the Worker):")
        print(f"  {app['aud']}")
    print(
        "\nWorker configuration to switch the in-Worker JWT check on:\n"
        "  CF_ACCESS_TEAM_DOMAIN = <team>.cloudflareaccess.com\n"
        "  CF_ACCESS_AUD         = the AUD tag above\n"
        "(wrangler vars or secrets at deploy time; never in wrangler.jsonc,\n"
        "so local dev and the reviewer demo stay unaffected)"
    )


if __name__ == "__main__":
    main()
