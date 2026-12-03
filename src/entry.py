"""Program Copilot Worker entrypoint.

RC1-705: SQLite-backed program state in a Durable Object, deterministic
fixture seeding, and the read APIs (entity lookup, fuzzy search, dependency
traversal, history).

RC1-708/RC1-726: grounded chat. POST /api/chat routes a message to a PRD
capability, gathers evidence inside the Durable Object (src/chat.py,
read-only), renders every critical fact deterministically, and - when the
AI binding exists - appends a validated explanation from Llama 3.3 on
Workers AI via AI Gateway (model and gateway ids from wrangler config
vars). The explanation may not carry dates or numbers; without an AI
binding the deterministic rendering answers alone. The model never writes
state and never carries a critical fact.

RC1-716: Okta OIDC as the identity source (src/oidc.py). When OKTA_ISSUER,
OKTA_CLIENT_ID, and OKTA_CLIENT_SECRET are set, login is the
authorization-code + PKCE flow against the tenant: /api/auth/okta/login
redirects with state, nonce, and a PKCE challenge held in a signed
short-lived cookie; the callback exchanges the code, validates the ID token
against the tenant JWKS (issuer, audience, nonce; the RS256 signature is
checked by the runtime's WebCrypto), maps Okta groups to the three roles,
and issues the same signed session cookie.
Demo login stays only when no Okta config is present AND the host is local;
partial config or a non-local host without Okta fails closed.

RC1-714: observability emission. /api/health reports live component
reachability, and after each Workers AI call the Worker posts a
metadata-only LLM Observability trace (src/telemetry.py) to the Datadog
intake via ctx.waitUntil - telemetry failures never fail a user request.

RC1-707: signed-session auth with seeded demo users (src/auth.py), scenario
CRUD and what-if evaluation, proposals bound to an exact change set and
state revision, and the apply pipeline coordinated by ApplyChangesWorkflow
(src/change_control.py). Roles are enforced twice: the Worker gates every
route, and mutating Durable Object RPCs re-verify the session token and
re-check the role before acting (PRD "Server-side permissions").

All SQL and domain logic lives in the pure modules (program_store,
schedule_adapter, scheduler, change_control, auth), shared with pytest via a
sqlite3 adapter; this module only wires them to the Workers runtime.

Spike endpoints kept from RC1-704, local-only since RC1-730 (on any
non-local hostname they 404; locally they require a session, and the AI
spike draws on the same inference allowances as chat):
  /api/spike/workflow - Python Workflow status polling
  /api/spike/ai       - Workers AI via AI Gateway; passed the agreed
                        authorized live check 2026-12-02 (ADR-001). Returns a
                        structured "blocked" error when the AI binding is
                        absent.

RC1-730: server-side abuse and resource limits (src/limits.py), enforced in
the Durable Object so they hold across tabs and Worker instances: per-user
chat rate, atomically reserved inference allowances (daily per-user/global
plus concurrency leases), combined scenario/proposal creation budgets,
request-body byte bounds before JSON parsing, date/effort/scheduling-span
bounds, and proposal idempotency.
"""

import hmac
import json
import secrets as pysecrets
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from workers import (
    DurableObject,
    Response,
    WorkerEntrypoint,
    WorkflowEntrypoint,
    fetch as outbound_fetch,
)
from js import Object, crypto
from pyodide.ffi import create_once_callable, to_js as _to_js

import access
import auth
import limits
import oidc
import telemetry
import board as board_model
import change_control
import chat
import program_fixtures
import program_store
import remaining_fixtures
from fixture_sinks import StoreSink

# Model and gateway ids come from wrangler config vars (RC1-708 rule:
# configurable, not hardcoded); these are only the documented defaults the
# config also carries, used if a var is ever absent.
DEFAULT_LLAMA_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
DEFAULT_AI_GATEWAY_ID = "program-copilot"

SESSION_COOKIE = "session"
# Carries state + nonce + PKCE verifier across the Okta redirect (RC1-716);
# signed with SESSION_SECRET, scoped to the callback path, short-lived.
OIDC_TXN_COOKIE = "oidc_txn"
# The model contributes only a short explanation under the deterministic
# facts (RC1-726), so the cap is sized for a few sentences.
NARRATION_MAX_TOKENS = 256

# JWKS cache: one Okta tenant per deployment, so a single slot keyed by the
# JWKS URL is enough. Refreshed on expiry and once on an unknown `kid`
# (Okta key rotation).
_JWKS_TTL_SECONDS = 3600
_jwks_cache = {"url": None, "fetched_at": 0.0, "jwks": None}
# Same shape for the Cloudflare Access team certs (RC1-717): one Zero Trust
# team per deployment, same TTL, same refetch-once on an unknown `kid`
# (Access rotates its signing keys).
_access_jwks_cache = {"url": None, "fetched_at": 0.0, "jwks": None}


def to_js(obj):
    """Convert a Python dict to a plain JS object (for FFI option bags)."""
    return _to_js(obj, dict_converter=Object.fromEntries)


def to_py(obj):
    """Defensively convert a possibly-JsProxy value to plain Python."""
    return obj.to_py() if hasattr(obj, "to_py") else obj


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _guarded(fn):
    """Run a change_control operation, folding typed errors into a plain
    dict that crosses the RPC boundary (raised exceptions would reach the
    Worker as opaque strings)."""
    try:
        return {"ok": True, "data": fn()}
    except change_control.ApiError as exc:
        return {"ok": False, "status": exc.status, **exc.payload()}


class DOSqlAdapter:
    """program_store's db protocol over the Durable Object's SQL storage.

    Returns rows as plain Python dicts so program_store sees exactly what the
    sqlite3 test adapter gives it. transaction() maps onto the storage API's
    transactionSync: the callback's writes commit together, and an exception
    rolls them all back (BEGIN/COMMIT statements are not available in DO SQL).
    """

    def __init__(self, storage):
        self.storage = storage
        self.sql = storage.sql

    def transaction(self, fn):
        outcome = {}

        def runner():
            try:
                outcome["value"] = fn()
            except BaseException as exc:
                # Remember the typed Python exception: it crosses into JS as
                # an opaque PythonError, which makes transactionSync roll
                # back; re-raise the original on the way out.
                outcome["error"] = exc
                raise

        try:
            self.storage.transactionSync(create_once_callable(runner))
        except Exception:
            if "error" in outcome:
                raise outcome["error"]
            raise
        return outcome["value"]

    def exec(self, query, *params):
        cursor = self.sql.exec(query, *params)
        rows = to_py(cursor.toArray())
        out = []
        for row in rows:
            row = to_py(row)
            if isinstance(row, dict):
                out.append({k: to_py(v) for k, v in row.items()})
            else:  # JsProxy object that to_py left alone
                out.append(
                    {k: to_py(getattr(row, k)) for k in to_py(Object.keys(row))}
                )
        return out


class ProgramStateDO(DurableObject):
    """SQLite-backed Durable Object holding all program state.

    RPC methods are thin wrappers over the pure modules; payloads are plain
    dicts/lists so they cross the RPC boundary unchanged. Mutating methods
    take the raw session token and re-verify it here (second enforcement
    layer); each runs synchronously with no awaits, so a call's writes are
    never interleaved with another request's.
    """

    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.db = DOSqlAdapter(ctx.storage)
        program_store.ensure_schema(self.db)
        limits.ensure_schema(self.db)
        # Abuse/resource limits (RC1-730): defaults from limits.DEFAULTS,
        # each overridable by its LIMIT_* environment variable.
        def env_var(name):
            value = getattr(env, name, None)
            return value if isinstance(value, str) else None

        self.limits_config = limits.config_from_env(env_var)

    def _creation_limiter(self, actor):
        """Combined scenario/proposal creation budget (RC1-730), consumed by
        change_control just before a row is written."""

        def limiter():
            allowed, retry_after, reason = limits.check_creation(
                self.db, actor["id"], self.limits_config, time.time()
            )
            if not allowed:
                scope = (
                    "today's scenario/proposal creation allowance"
                    if reason == "creation_daily"
                    else "the scenario/proposal creation rate limit"
                )
                raise change_control.TooManyRequests(
                    f"you have reached {scope}; try again in"
                    f" {retry_after} seconds",
                    retry_after=retry_after,
                    reason=reason,
                )

        return limiter

    def _actor(self, token):
        secret = getattr(self.env, "SESSION_SECRET", None)
        kind, _ = oidc.config_state(lambda name: getattr(self.env, name, None))
        actor, error = auth.verify_session(
            secret, to_py(token), time.time(), demo_allowed=kind != "configured"
        )
        if actor is None:
            raise change_control.Unauthorized(error)
        return actor

    # -- seeding + reads (RC1-705) ----------------------------------------

    async def seed(self, fixture, remaining_report=None):
        return StoreSink(self.db).write(
            to_py(fixture), remaining_report=to_py(remaining_report)
        )

    async def reset(self):
        return program_store.reset_data(self.db)

    async def stats(self):
        return program_store.stats(self.db)

    async def entity(self, key):
        return program_store.get_entity(self.db, key)

    async def search(self, query, limit):
        return program_store.search(self.db, query, limit=limit)

    async def dependencies(self, key, direction, transitive):
        return program_store.dependencies(
            self.db, key, direction=direction, transitive=transitive
        )

    async def history(self, filters):
        return program_store.history(self.db, **to_py(filters))

    async def board(self):
        """Program board read model (RC1-710): epics + stories merged with
        the deterministic forecast, milestone forecasts, critical path."""
        return _guarded(lambda: board_model.board_view(self.db))

    # -- grounded chat (RC1-708) -------------------------------------------

    async def chat_gather(self, token, message, conversation, as_of,
                          page_context=None):
        """Deterministic half of a chat turn: intent routing, reference
        resolution, evidence retrieval, scheduling math. The narration
        model never reaches the Durable Object. Takes the session token
        (RC1-730): the DO re-verifies it and consumes one chat-rate token
        for the verified user BEFORE any message validation or evidence
        work - every chat request counts, well-formed or not."""

        def run():
            actor = self._actor(token)
            allowed, retry_after = limits.check_chat(
                self.db, actor["id"], self.limits_config, time.time()
            )
            if not allowed:
                raise change_control.TooManyRequests(
                    "you are sending chat messages faster than the demo"
                    f" allows; try again in {retry_after} seconds",
                    retry_after=retry_after,
                    reason="chat_rate",
                )
            return chat.gather(
                self.db,
                to_py(message),
                conversation=to_py(conversation),
                as_of=to_py(as_of),
                page_context=to_py(page_context),
            )

        return _guarded(run)

    # -- inference reservations (RC1-730) ----------------------------------

    async def inference_reserve(self, token):
        """Atomically reserve one inference call for the verified user:
        daily allowances (per-user and global, midnight-UTC reset) plus
        concurrency leases. Called by the Worker BEFORE env.AI.run."""

        def run():
            actor = self._actor(token)
            return limits.reserve_inference(
                self.db, actor["id"], self.limits_config, time.time()
            )

        return _guarded(run)

    async def inference_release(self, reservation):
        """Free a concurrency slot. No session needed: the reservation id
        is the capability, releasing is idempotent, and the lease TTL
        reclaims slots whose caller never gets here."""
        return _guarded(
            lambda: limits.release_inference(self.db, to_py(reservation))
        )

    # -- scenarios + what-ifs (RC1-707) -----------------------------------

    async def scenario_list(self):
        return _guarded(lambda: change_control.list_scenarios(self.db))

    async def scenario_get(self, scenario_id):
        return _guarded(lambda: change_control.get_scenario(self.db, scenario_id))

    async def scenario_create(self, token, name, changes):
        def run():
            actor = self._actor(token)
            return change_control.create_scenario(
                self.db,
                actor,
                to_py(name),
                to_py(changes),
                _now_iso(),
                limiter=self._creation_limiter(actor),
            )

        return _guarded(run)

    async def scenario_update(self, token, scenario_id, name, changes):
        return _guarded(
            lambda: change_control.update_scenario(
                self.db,
                self._actor(token),
                scenario_id,
                _now_iso(),
                name=to_py(name),
                changes=to_py(changes),
            )
        )

    async def scenario_delete(self, token, scenario_id):
        return _guarded(
            lambda: change_control.delete_scenario(
                self.db, self._actor(token), scenario_id
            )
        )

    async def whatif(self, changes, as_of):
        return _guarded(
            lambda: change_control.evaluate_changes(
                self.db, to_py(changes), as_of=to_py(as_of)
            )
        )

    async def scenario_evaluate(self, scenario_id, as_of):
        return _guarded(
            lambda: change_control.evaluate_scenario(
                self.db, scenario_id, as_of=to_py(as_of)
            )
        )

    # -- proposals + apply pipeline (RC1-707) ------------------------------

    async def proposal_list(self, status):
        return _guarded(
            lambda: change_control.list_proposals(self.db, status=to_py(status))
        )

    async def proposal_get(self, proposal_id):
        return _guarded(lambda: change_control.get_proposal(self.db, proposal_id))

    async def proposal_create(self, token, title, scenario_id, changes, as_of,
                              idempotency_key=None):
        def run():
            actor = self._actor(token)
            return change_control.create_proposal(
                self.db,
                actor,
                to_py(title),
                _now_iso(),
                scenario_id=to_py(scenario_id),
                changes=to_py(changes),
                as_of=to_py(as_of),
                idempotency_key=to_py(idempotency_key),
                limiter=self._creation_limiter(actor),
            )

        return _guarded(run)

    async def proposal_reject(self, token, proposal_id, note):
        return _guarded(
            lambda: change_control.reject_proposal(
                self.db, self._actor(token), proposal_id, _now_iso(), note=to_py(note)
            )
        )

    async def proposal_begin_apply(self, token, proposal_id):
        return _guarded(
            lambda: change_control.begin_apply(
                self.db, self._actor(token), proposal_id, _now_iso()
            )
        )

    # Workflow steps. No session token: begin_apply already enforced the
    # approver role and minted the apply_id, which acts as the capability
    # these steps present.

    async def apply_validate(self, proposal_id, apply_id):
        return _guarded(
            lambda: change_control.apply_validate(
                self.db, proposal_id, apply_id, _now_iso()
            )
        )

    async def apply_snapshot(self, proposal_id, apply_id):
        return _guarded(
            lambda: change_control.apply_snapshot(
                self.db, proposal_id, apply_id, _now_iso()
            )
        )

    async def apply_finish(self, proposal_id, apply_id):
        return _guarded(
            lambda: change_control.apply_finish(
                self.db, proposal_id, apply_id, _now_iso()
            )
        )


class ApplyChangesWorkflow(WorkflowEntrypoint):
    """Durable apply pipeline (RC1-707): validate -> snapshot -> apply, each
    step an RPC into the Durable Object. The final step re-validates every
    precondition and applies atomically inside one synchronous DO call;
    apply_finish is idempotent per apply_id, so step retries and duplicate
    workflow instances cannot double-apply."""

    async def run(self, event, step):
        payload = to_py(getattr(event, "payload", None))
        if payload is None and hasattr(event, "get"):
            payload = to_py(event.get("payload"))
        payload = payload or {}
        proposal_id = payload.get("proposal_id")
        apply_id = payload.get("apply_id")

        do_id = self.env.PROGRAM_STATE.idFromName("singleton")
        stub = self.env.PROGRAM_STATE.get(do_id)

        def unwrap(result):
            result = to_py(result)
            if not result.get("ok"):
                raise RuntimeError(f"apply step refused: {result}")
            return result["data"]

        retry = {"retries": {"limit": 2, "delay": "5 seconds"}}

        @step.do("validate", config=retry)
        async def validate():
            return unwrap(await stub.apply_validate(proposal_id, apply_id))

        validated = await validate()
        if validated.get("already_applied"):
            return {
                "proposal_id": proposal_id,
                "apply_id": apply_id,
                "already_applied": True,
            }

        @step.do("snapshot", config=retry)
        async def snapshot():
            unwrap(await stub.apply_snapshot(proposal_id, apply_id))
            return {"snapshot_captured": True}

        await snapshot()

        @step.do("apply", config=retry)
        async def apply():
            return unwrap(await stub.apply_finish(proposal_id, apply_id))

        return await apply()


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        url = urlparse(request.url)
        path = url.path
        params = parse_qs(url.query)

        try:
            # Edge layer (RC1-717): when Cloudflare Access configuration is
            # present, every request this Worker executes must carry the
            # Access JWT the edge injects - so a request that reaches the
            # Worker without traversing Access (an alternate hostname, a
            # direct origin fetch) is rejected no matter which route it
            # asks for. Absent configuration (local dev, reviewer demo)
            # changes nothing; partial configuration fails closed.
            denied = await self._access_gate(request)
            if denied:
                return denied
            # Cross-site request forgery guard for every state-changing
            # route (RC1-716, auth.csrf_check): Origin must match this host
            # when present (also catches same-site-but-cross-origin and
            # "null"), else Sec-Fetch-Site must be same-origin/none, else a
            # cookie-authenticated mutation fails closed. Bearer-token
            # clients carry no ambient credential and are exempt.
            if path.startswith("/api/") and request.method in auth.MUTATING_METHODS:
                error = auth.csrf_check(
                    request.method,
                    f"{url.scheme}://{url.netloc}",
                    request.headers.get("Origin"),
                    request.headers.get("Sec-Fetch-Site"),
                    self._cookie_value(request, SESSION_COOKIE) is not None
                    and not (request.headers.get("Authorization") or "").startswith(
                        "Bearer "
                    ),
                )
                if error:
                    return Response.json(
                        {"error": error, "code": "forbidden"}, status=403
                    )
            if path == "/api/health":
                return Response.json(await self._health(request))
            if path == "/api/auth/mode":
                return self._auth_mode_info(request)
            if path == "/api/auth/okta/login":
                return self._okta_login(request)
            if path == "/api/auth/okta/callback":
                return await self._okta_callback(request, params)
            if path == "/api/auth/login":
                return await self._auth_login(request)
            if path == "/api/auth/logout":
                return self._auth_logout(request)
            if path == "/api/auth/me":
                return self._auth_me(request)
            if path == "/api/admin/seed":
                return await self._admin_seed(request)
            if path == "/api/admin/reset":
                return await self._admin_reset(request)
            if path == "/api/program":
                return await self._gated_read(
                    request, lambda: self._do_stub().stats()
                )
            if path.startswith("/api/entity/"):
                return await self._entity(request, path.removeprefix("/api/entity/"))
            if path == "/api/search":
                return await self._search(request, params)
            if path.startswith("/api/deps/"):
                return await self._deps(
                    request, path.removeprefix("/api/deps/"), params
                )
            if path == "/api/history":
                return await self._history(request, params)
            if path == "/api/board":
                return await self._board(request)
            if path == "/api/chat":
                return await self._chat(request)
            if path == "/api/whatif":
                return await self._whatif(request)
            if path == "/api/scenarios":
                return await self._scenarios(request)
            if path.startswith("/api/scenarios/"):
                return await self._scenario(
                    request, path.removeprefix("/api/scenarios/"), params
                )
            if path == "/api/proposals":
                return await self._proposals(request, params)
            if path.startswith("/api/proposals/"):
                return await self._proposal(
                    request, path.removeprefix("/api/proposals/")
                )
            if path.startswith("/api/spike/"):
                # RC1-730: the spike diagnostics are a local development
                # mode only, and an explicit one - on any non-local host
                # they do not exist (404, same as any unknown API path), so
                # production exposes no diagnostic inference or workflow
                # status. Locally they additionally require a session.
                if not oidc.is_local_host(url.hostname):
                    return Response.json({"error": "not found"}, status=404)
                if path == "/api/spike/workflow":
                    return await self._spike_workflow(request, params)
                if path == "/api/spike/ai":
                    return await self._spike_ai(request)
        except Exception as exc:  # structured instead of an opaque 1101
            return Response.json({"error": str(exc)}, status=500)
        if path.startswith("/api/"):
            return Response.json({"error": "not found"}, status=404)
        return await self.env.ASSETS.fetch(request)

    # -- helpers ----------------------------------------------------------

    def _do_stub(self):
        do_id = self.env.PROGRAM_STATE.idFromName("singleton")
        return self.env.PROGRAM_STATE.get(do_id)

    async def _health(self, request):
        """Component health (RC1-714): live reachability for the Durable
        Object (a stats RPC) and the UI (the root asset via the assets
        binding), binding presence plus configured identity for Workers AI
        (a live inference is billed per call, so reachability is exercised
        by /api/spike/ai and each chat turn, not per health check), and
        configuration-by-name-only booleans - never a secret value. `ok`
        is the two live checks together."""
        kind, _ = self._okta_state()
        access_kind, _ = access.config_state(self._env_var)
        dd_kind, _ = telemetry.config_state(self._env_var)
        model_id, gateway_id = self._model_config()

        durable_object = {"bound": hasattr(self.env, "PROGRAM_STATE")}
        if durable_object["bound"]:
            try:
                stats = to_py(await self._do_stub().stats())
                durable_object["reachable"] = isinstance(stats, dict)
            except Exception as exc:
                durable_object["reachable"] = False
                durable_object["error"] = type(exc).__name__
        else:
            durable_object["reachable"] = False

        ui = {"bound": hasattr(self.env, "ASSETS")}
        if ui["bound"]:
            try:
                url = urlparse(request.url)
                asset = await self.env.ASSETS.fetch(f"{url.scheme}://{url.netloc}/")
                ui["served"] = asset.status == 200
            except Exception as exc:
                ui["served"] = False
                ui["error"] = type(exc).__name__
        else:
            ui["served"] = False

        return {
            "ok": durable_object["reachable"] and ui["served"],
            "service": "program-copilot",
            "auth_mode": self._auth_mode(request),
            "components": {
                "durable_object": durable_object,
                "workflow": {"bound": hasattr(self.env, "APPLY_CHANGES")},
                "ai": {
                    "bound": hasattr(self.env, "AI"),
                    "model": model_id,
                    "gateway": gateway_id,
                },
                "ui": ui,
                "telemetry": {"configured": dd_kind == "configured"},
                "admin_token_configured": bool(
                    getattr(self.env, "ADMIN_TOKEN", None)
                ),
                "session_secret_configured": bool(
                    getattr(self.env, "SESSION_SECRET", None)
                ),
                "okta_configured": kind == "configured",
                "access_configured": access_kind == "configured",
            },
        }

    @staticmethod
    def _rpc_response(result):
        """Map a _guarded Durable Object result onto an HTTP response.
        A retry_after extra (RC1-730 rate/concurrency denials) also rides
        as a Retry-After header."""
        result = to_py(result)
        if result.get("ok"):
            return Response.json(result["data"])
        status = result.get("status", 500)
        body = {k: v for k, v in result.items() if k not in ("ok", "status")}
        headers = {}
        if isinstance(body.get("retry_after"), int):
            headers["Retry-After"] = str(body["retry_after"])
        return Response.json(body, status=status, headers=headers)

    # -- sessions + identity source (RC1-707 substrate, RC1-716 Okta) ------

    def _env_var(self, name):
        value = getattr(self.env, name, None)
        return value if isinstance(value, str) else None

    def _okta_state(self):
        return oidc.config_state(self._env_var)

    def _auth_mode(self, request):
        kind, _ = self._okta_state()
        return oidc.auth_mode(kind, urlparse(request.url).hostname)

    def _demo_allowed(self):
        kind, _ = self._okta_state()
        return kind != "configured"

    @staticmethod
    def _secure_suffix(request):
        return "; Secure" if urlparse(request.url).scheme == "https" else ""

    def _session_cookie(self, request, token):
        return (
            f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax;"
            f" Max-Age={auth.SESSION_TTL_SECONDS}{self._secure_suffix(request)}"
        )

    def _clear_cookie(self, request, name, path="/"):
        return (
            f"{name}=; Path={path}; HttpOnly; SameSite=Lax; Max-Age=0"
            f"{self._secure_suffix(request)}"
        )

    @staticmethod
    def _cookie_value(request, cookie_name):
        cookie = request.headers.get("Cookie") or ""
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == cookie_name and value:
                return value
        return None

    def _session_token(self, request):
        header = request.headers.get("Authorization") or ""
        if header.startswith("Bearer "):
            return header.removeprefix("Bearer ")
        return self._cookie_value(request, SESSION_COOKIE)

    def _gate(self, request, operation):
        """First enforcement layer: verify the session and the operation's
        required role in the Worker. Returns (actor, token, None) on
        success, else (None, None, Response). The Durable Object re-checks
        both on every mutating RPC."""
        secret = getattr(self.env, "SESSION_SECRET", None)
        token = self._session_token(request)
        actor, error = auth.verify_session(
            secret, token, time.time(), demo_allowed=self._demo_allowed()
        )
        if actor is None:
            return None, None, Response.json(
                {"error": error, "code": "unauthorized"}, status=401
            )
        required = change_control.REQUIRED_ROLES[operation]
        if not auth.has_role(actor, required):
            return None, None, Response.json(
                {
                    "error": f"{operation} requires the {required} role",
                    "code": "forbidden",
                    "required_role": required,
                    "actor_role": actor["role"],
                },
                status=403,
            )
        return actor, token, None

    def _auth_mode_info(self, request):
        """Which login path is active, for the login screen. Never includes
        configuration values - only the mode and a human-readable reason."""
        mode = self._auth_mode(request)
        detail = {
            "okta": "Okta OIDC is configured; demo login is disabled.",
            "demo": (
                "Demo mode: seeded demo users, local development only."
                " Configuring Okta disables it."
            ),
            "misconfigured": (
                "Okta configuration is incomplete; login is disabled"
                " (fail closed). Set all of OKTA_ISSUER, OKTA_CLIENT_ID,"
                " OKTA_CLIENT_SECRET."
            ),
            "disabled": (
                "No identity provider is configured and this is not a local"
                " host; login is disabled (fail closed)."
            ),
        }[mode]
        return Response.json({"mode": mode, "detail": detail})

    async def _auth_login(self, request):
        """Demo login (clearly flagged): seeded users, no password. Active
        only when no Okta configuration is present AND the request host is
        local (RC1-716); everywhere else it refuses."""
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        mode = self._auth_mode(request)
        if mode == "okta":
            return Response.json(
                {
                    "error": "demo login is disabled: Okta OIDC is configured",
                    "code": "forbidden",
                },
                status=403,
            )
        if mode != "demo":
            return Response.json(
                {"error": f"login disabled: auth mode is {mode}"}, status=503
            )
        secret = getattr(self.env, "SESSION_SECRET", None)
        if not secret:
            return Response.json(
                {"error": "login disabled: SESSION_SECRET is not configured"},
                status=503,
            )
        body, body_error = await self._json_body(request)
        if body_error:
            return body_error
        user = auth.demo_user(body.get("user"))
        if user is None:
            return Response.json(
                {
                    "error": "unknown demo user",
                    "code": "unauthorized",
                    "demo_users": [u["id"] for u in auth.DEMO_USERS],
                },
                status=401,
            )
        token = auth.sign_session(secret, user["id"], user["role"], time.time())
        return Response.json(
            {"ok": True, "demo_mode": True, "user": user, "token": token},
            headers={"Set-Cookie": self._session_cookie(request, token)},
        )

    def _auth_logout(self, request):
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        # Two session layers once deployed (RC1-717): this response clears
        # the Worker session cookie, and when Cloudflare Access fronts the
        # hostname the body also names the Access logout path so the UI can
        # end the edge session too.
        body = {"ok": True}
        kind, _ = access.config_state(self._env_var)
        if kind == "configured":
            body["access_logout_url"] = access.ACCESS_LOGOUT_PATH
        return Response.json(
            body,
            headers={"Set-Cookie": self._clear_cookie(request, SESSION_COOKIE)},
        )

    def _auth_me(self, request):
        secret = getattr(self.env, "SESSION_SECRET", None)
        mode = self._auth_mode(request)
        actor, error = auth.verify_session(
            secret,
            self._session_token(request),
            time.time(),
            demo_allowed=self._demo_allowed(),
        )
        if actor is None:
            return Response.json(
                {"error": error, "code": "unauthorized"}, status=401
            )
        return Response.json(
            {
                "ok": True,
                "user": actor,
                "auth_mode": mode,
                "demo_mode": mode == "demo",
            }
        )

    # -- Okta OIDC login flow (RC1-716) ------------------------------------

    def _login_error_redirect(self, request, code):
        """Send the browser back to the login screen with a short error code
        (no claim or configuration values ever ride in the URL)."""
        return Response(
            "",
            status=302,
            headers=[
                ("Location", f"/?auth_error={code}"),
                (
                    "Set-Cookie",
                    self._clear_cookie(
                        request, OIDC_TXN_COOKIE, path="/api/auth/okta"
                    ),
                ),
            ],
        )

    def _okta_login(self, request):
        """Start the authorization-code + PKCE flow: mint state, nonce, and
        verifier, remember them in a signed short-lived cookie, and redirect
        to Okta."""
        mode = self._auth_mode(request)
        if mode != "okta":
            return Response.json(
                {"error": f"Okta login unavailable: auth mode is {mode}"},
                status=503,
            )
        secret = getattr(self.env, "SESSION_SECRET", None)
        if not secret:
            return Response.json(
                {"error": "login disabled: SESSION_SECRET is not configured"},
                status=503,
            )
        _, config = self._okta_state()
        url = urlparse(request.url)
        redirect_uri = f"{url.scheme}://{url.netloc}/api/auth/okta/callback"
        state = pysecrets.token_urlsafe(24)
        nonce = pysecrets.token_urlsafe(24)
        verifier = pysecrets.token_urlsafe(48)
        txn = oidc.sign_transaction(
            secret, state, nonce, verifier, redirect_uri, time.time()
        )
        txn_cookie = (
            f"{OIDC_TXN_COOKIE}={txn}; Path=/api/auth/okta; HttpOnly;"
            f" SameSite=Lax; Max-Age={oidc.TRANSACTION_TTL_SECONDS}"
            f"{self._secure_suffix(request)}"
        )
        return Response(
            "",
            status=302,
            headers=[
                (
                    "Location",
                    oidc.authorize_url(config, redirect_uri, state, nonce, verifier),
                ),
                ("Set-Cookie", txn_cookie),
            ],
        )

    def _txn_token(self, request):
        return self._cookie_value(request, OIDC_TXN_COOKIE)

    @staticmethod
    async def _webcrypto_verify(jwk, signing_input, signature):
        """RS256 signature check via the Workers runtime's WebCrypto
        (`crypto.subtle`) - the supported cryptographic implementation.
        src/oidc.py pins the algorithm and selects the key before this is
        called; a thrown import/verify error means an unusable key, which
        counts as verification failure."""
        algorithm = to_js({"name": "RSASSA-PKCS1-v1_5", "hash": "SHA-256"})
        try:
            key = await crypto.subtle.importKey(
                "jwk",
                to_js({"kty": jwk["kty"], "n": jwk["n"], "e": jwk["e"]}),
                algorithm,
                False,
                to_js(["verify"]),
            )
            return bool(
                await crypto.subtle.verify(
                    "RSASSA-PKCS1-v1_5",
                    key,
                    _to_js(signature),
                    _to_js(signing_input),
                )
            )
        except Exception:
            return False

    async def _fetch_jwks(self, config, force=False):
        jwks_url = oidc.endpoints(config["issuer"])["jwks"]
        now = time.time()
        if (
            not force
            and _jwks_cache["url"] == jwks_url
            and now - _jwks_cache["fetched_at"] < _JWKS_TTL_SECONDS
            and _jwks_cache["jwks"]
        ):
            return _jwks_cache["jwks"]
        response = await outbound_fetch(jwks_url)
        if response.status != 200:
            raise RuntimeError(f"JWKS fetch failed: HTTP {response.status}")
        jwks = to_py(await response.json())
        _jwks_cache.update({"url": jwks_url, "fetched_at": now, "jwks": jwks})
        return jwks

    async def _okta_callback(self, request, params):
        """Finish the flow: validate the transaction, exchange the code
        (client secret + PKCE verifier), validate the ID token against the
        tenant's JWKS, map Okta groups to a role, and issue the same signed
        session cookie the demo path uses."""
        mode = self._auth_mode(request)
        if mode != "okta":
            return Response.json(
                {"error": f"Okta login unavailable: auth mode is {mode}"},
                status=503,
            )
        if params.get("error"):
            # Okta refused (user cancelled, policy, ...). Details stay out of
            # the redirect; the login screen shows the short code.
            return self._login_error_redirect(request, "okta_refused")
        secret = getattr(self.env, "SESSION_SECRET", None)
        _, config = self._okta_state()
        state = params.get("state", [None])[0]
        code = params.get("code", [None])[0]
        txn, error = oidc.verify_transaction(
            secret, self._txn_token(request), state, time.time()
        )
        if error or not code:
            return self._login_error_redirect(request, "invalid_transaction")
        token_response = await outbound_fetch(
            oidc.endpoints(config["issuer"])["token"],
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            body=oidc.token_request_body(
                config, code, txn["redirect_uri"], txn["verifier"]
            ),
        )
        if token_response.status != 200:
            return self._login_error_redirect(request, "token_exchange_failed")
        token_body = to_py(await token_response.json()) or {}
        id_token = token_body.get("id_token")
        claims, error = await oidc.validate_id_token(
            id_token,
            await self._fetch_jwks(config),
            config["issuer"],
            config["client_id"],
            txn["nonce"],
            time.time(),
            self._webcrypto_verify,
        )
        if error == "unknown key id":  # Okta key rotation: refetch once
            claims, error = await oidc.validate_id_token(
                id_token,
                await self._fetch_jwks(config, force=True),
                config["issuer"],
                config["client_id"],
                txn["nonce"],
                time.time(),
                self._webcrypto_verify,
            )
        if error:
            return self._login_error_redirect(request, "invalid_id_token")
        actor, error = oidc.actor_from_claims(claims, config["group_role_map"])
        if error:
            return self._login_error_redirect(request, "no_role_assigned")
        session = auth.sign_session(
            secret, actor["id"], actor["role"], time.time(), name=actor["name"]
        )
        return Response(
            "",
            status=302,
            headers=[
                ("Location", "/"),
                ("Set-Cookie", self._session_cookie(request, session)),
                (
                    "Set-Cookie",
                    self._clear_cookie(
                        request, OIDC_TXN_COOKIE, path="/api/auth/okta"
                    ),
                ),
            ],
        )

    # -- Cloudflare Access edge layer (RC1-717) -----------------------------

    async def _fetch_access_jwks(self, config, force=False):
        certs_url = access.certs_url(config)
        now = time.time()
        if (
            not force
            and _access_jwks_cache["url"] == certs_url
            and now - _access_jwks_cache["fetched_at"] < _JWKS_TTL_SECONDS
            and _access_jwks_cache["jwks"]
        ):
            return _access_jwks_cache["jwks"]
        response = await outbound_fetch(certs_url)
        if response.status != 200:
            raise RuntimeError(f"Access certs fetch failed: HTTP {response.status}")
        jwks = to_py(await response.json())
        _access_jwks_cache.update(
            {"url": certs_url, "fetched_at": now, "jwks": jwks}
        )
        return jwks

    async def _access_gate(self, request):
        """Second half of the edge layer: Access itself only fronts the
        protected hostname, so the Worker independently verifies the JWT
        Access injects (`Cf-Access-Jwt-Assertion`) on every request it
        executes - requests arriving by any path that skipped Access carry
        no valid JWT and are refused. Returns a Response to refuse with, or
        None to proceed. No Access configuration (local dev, reviewer demo)
        means no check; partial configuration fails closed, mirroring the
        Okta rule (ADR-003 / ADR-004)."""
        kind, config = access.config_state(self._env_var)
        if kind == "absent":
            return None
        if kind == "partial":
            return Response.json(
                {
                    "error": (
                        "Cloudflare Access configuration is incomplete"
                        f" (missing {', '.join(config)}); refusing all"
                        " requests (fail closed)"
                    ),
                    "code": "access_misconfigured",
                },
                status=503,
            )
        token = request.headers.get(access.ACCESS_JWT_HEADER)
        claims, error = await access.validate_access_jwt(
            token,
            await self._fetch_access_jwks(config),
            config,
            time.time(),
            self._webcrypto_verify,
        )
        if error == "unknown key id":  # Access key rotation: refetch once
            claims, error = await access.validate_access_jwt(
                token,
                await self._fetch_access_jwks(config, force=True),
                config,
                time.time(),
                self._webcrypto_verify,
            )
        if error:
            return Response.json(
                {"error": error, "code": "access_denied"}, status=403
            )
        return None

    # -- admin (bearer token, by design: scripts, not users) ---------------

    def _admin_gate(self, request):
        """Mutating admin routes (seed/reset) authenticate with a shared
        bearer token from the environment (.dev.vars locally, a Wrangler
        secret once deploys are authorized) - they are operated by scripts,
        not signed-in users, so they stay outside the session model.
        Fails closed when unconfigured."""
        token = getattr(self.env, "ADMIN_TOKEN", None)
        if not token:
            return Response.json(
                {"error": "admin operations disabled: ADMIN_TOKEN is not configured"},
                status=503,
            )
        supplied = request.headers.get("Authorization") or ""
        if not hmac.compare_digest(supplied, f"Bearer {token}"):
            return Response.json({"error": "unauthorized"}, status=401)
        return None

    async def _admin_seed(self, request):
        denied = self._admin_gate(request)
        if denied:
            return denied
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        body = await request.json() if request.body is not None else {}
        body = to_py(body) or {}
        if "fixture" in body:
            fixture = body["fixture"]
            remaining_report = body.get("remaining_report")
        else:  # generate in-Worker; the bundled generators are identical
            reference_date = body.get(
                "reference_date", program_fixtures.DEFAULT_REFERENCE_DATE
            )
            fixture = program_fixtures.generate_program(
                seed=body.get("seed", program_fixtures.DEFAULT_SEED),
                reference_date=reference_date,
            )
            remaining_report = remaining_fixtures.generate_remaining_report(
                reference_date=reference_date
            )
        result = await self._do_stub().seed(fixture, remaining_report)
        return Response.json(result)

    async def _admin_reset(self, request):
        denied = self._admin_gate(request)
        if denied:
            return denied
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        return Response.json(await self._do_stub().reset())

    # -- program reads (viewer session required) ---------------------------

    async def _gated_read(self, request, call):
        _, _, denied = self._gate(request, "program_read")
        if denied:
            return denied
        return Response.json(await call())

    async def _entity(self, request, key):
        _, _, denied = self._gate(request, "program_read")
        if denied:
            return denied
        payload = await self._do_stub().entity(key)
        if payload is None:
            return Response.json({"error": f"no entity {key!r}"}, status=404)
        return Response.json(payload)

    async def _search(self, request, params):
        _, _, denied = self._gate(request, "program_read")
        if denied:
            return denied
        query = params.get("q", [""])[0]
        if not query.strip():
            return Response.json({"error": "missing query parameter q"}, status=400)
        limit = int(params.get("limit", ["10"])[0])
        results = await self._do_stub().search(query, limit)
        return Response.json({"query": query, "results": results})

    async def _deps(self, request, key, params):
        _, _, denied = self._gate(request, "program_read")
        if denied:
            return denied
        direction = params.get("direction", ["both"])[0]
        if direction not in ("blockers", "dependents", "both"):
            return Response.json(
                {"error": "direction must be blockers, dependents, or both"},
                status=400,
            )
        transitive = params.get("transitive", ["true"])[0].lower() != "false"
        payload = await self._do_stub().dependencies(key, direction, transitive)
        if payload is None:
            return Response.json({"error": f"no story {key!r}"}, status=404)
        return Response.json(payload)

    async def _history(self, request, params):
        _, _, denied = self._gate(request, "program_read")
        if denied:
            return denied
        filters = {}
        for name in ("entity_key", "event_type", "actor", "since", "until"):
            if name in params:
                filters[name] = params[name][0]
        if "limit" in params:
            filters["limit"] = int(params["limit"][0])
        events = await self._do_stub().history(filters)
        return Response.json({"filters": filters, "events": events})

    async def _board(self, request):
        _, _, denied = self._gate(request, "program_read")
        if denied:
            return denied
        return self._rpc_response(await self._do_stub().board())

    # -- scenarios + what-ifs (RC1-707) ------------------------------------

    def _limits_config(self):
        return limits.config_from_env(self._env_var)

    async def _read_body_bytes(self, request, max_bytes):
        """Read the request body, refusing past max_bytes without buffering
        the rest (RC1-730). Returns (data, too_large). The Content-Length
        header, when present and honest, short-circuits; the streamed read
        is the real bound, so a missing or lying header changes nothing."""
        length = request.headers.get("Content-Length")
        if length:
            try:
                if int(length) > max_bytes:
                    return b"", True
            except ValueError:
                pass
        body = request.body
        if body is None:
            return b"", False
        reader = body.getReader()
        chunks = []
        total = 0
        while True:
            chunk = await reader.read()
            if to_py(getattr(chunk, "done", False)):
                break
            value = getattr(chunk, "value", None)
            if value is None:
                continue
            data = bytes(value.to_py()) if hasattr(value, "to_py") else bytes(value)
            total += len(data)
            if total > max_bytes:
                try:
                    await reader.cancel()
                except Exception:
                    pass
                return b"", True
            chunks.append(data)
        return b"".join(chunks), False

    async def _json_body(self, request):
        """Parse a JSON request body with the byte bound applied BEFORE
        parsing. Returns (body, None) or (None, error Response): oversized
        is a 413, undecodable or non-object JSON a controlled 400."""
        max_bytes = self._limits_config()["max_body_bytes"]
        raw, too_large = await self._read_body_bytes(request, max_bytes)
        if too_large:
            return None, Response.json(
                {
                    "error": f"request body too large (max {max_bytes} bytes)",
                    "code": "payload_too_large",
                },
                status=413,
            )
        if not raw:
            return {}, None
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, Response.json(
                {"error": "request body is not valid JSON", "code": "invalid"},
                status=400,
            )
        if not isinstance(body, dict):
            return None, Response.json(
                {"error": "request body must be a JSON object", "code": "invalid"},
                status=400,
            )
        return body, None

    # -- grounded chat (RC1-708) ---------------------------------------------

    def _model_config(self):
        return (
            getattr(self.env, "LLAMA_MODEL", None) or DEFAULT_LLAMA_MODEL,
            getattr(self.env, "AI_GATEWAY_ID", None) or DEFAULT_AI_GATEWAY_ID,
        )

    # -- Datadog LLM Observability emission (RC1-714) ------------------------

    def _emit_chat_telemetry(self, request_id, intent, ai_call, started_ns):
        """Build, validate, and schedule one trace for a Workers AI call.
        The POST runs after the response via ctx.waitUntil; src/telemetry.py
        guarantees the payload is metadata-only (ids, enums, token counts -
        no prompt content, no credentials, no exception text)."""
        kind, config = telemetry.config_state(self._env_var)
        if kind != "configured":
            return  # no DD_API_KEY: telemetry off, chat unaffected
        model_id, gateway_id = self._model_config()
        payload = telemetry.build_chat_trace(
            request_id=request_id,
            intent=intent,
            outcome=ai_call["outcome"],
            model=model_id,
            gateway=gateway_id,
            env=config["env"],
            version=config["version"],
            usage=ai_call["usage"],
            started_ns=started_ns,
            duration_ns=time.time_ns() - started_ns,
            ai_started_ns=ai_call["started_ns"],
            ai_duration_ns=ai_call["duration_ns"],
        )
        body = telemetry.body(payload)  # validates; refused = never sent
        self.ctx.waitUntil(self._post_telemetry(config, body))

    async def _post_telemetry(self, config, body):
        """POST one validated payload to the LLM Obs intake. Runs detached
        from the user request; every failure is swallowed into a log line
        naming the status or exception type only."""
        try:
            response = await outbound_fetch(
                telemetry.intake_url(config),
                method="POST",
                headers={
                    "DD-API-KEY": config["api_key"],
                    "Content-Type": "application/json",
                },
                body=body,
            )
            if response.status >= 300:
                print(f"telemetry: LLM Obs intake returned HTTP {response.status}")
        except Exception as exc:
            print(f"telemetry: LLM Obs intake unreachable ({type(exc).__name__})")

    async def _narrate(self, gathered):
        """Answer from the gathered evidence. Critical facts (dates,
        estimates, statuses, counts) are ALWAYS the deterministic
        rendering (RC1-726 review decision); Workers AI (Llama 3.3 via AI
        Gateway), when the binding exists, contributes only surrounding
        explanation appended under the facts. The explanation is validated
        (consistency filter plus: no dates, no numbers) and dropped on
        failure, leaving the facts alone.

        Returns (answer, meta, ai_call). ai_call is None when no Workers AI
        call was attempted, else the metadata-only facts the telemetry
        trace is built from (RC1-714): outcome enum, timing, and the usage
        counts - never prompt or response content."""
        model_id, gateway_id = self._model_config()
        facts = chat.render_deterministic(gathered)
        if not hasattr(self.env, "AI"):
            return facts, {
                "narrator": "deterministic",
                "model": None,
                "gateway": None,
                "note": (
                    "AI binding absent (offline config); the answer is the"
                    " deterministic rendering of the evidence. Live AI"
                    " explanation was verified 2026-12-02 under the"
                    " canonical config (ADR-001)."
                ),
            }, None
        ai_started_ns = time.time_ns()

        def ai_call(outcome, usage=None):
            return {
                "outcome": outcome,
                "usage": usage,
                "started_ns": ai_started_ns,
                "duration_ns": time.time_ns() - ai_started_ns,
            }

        try:
            result = to_py(
                await self.env.AI.run(
                    model_id,
                    to_js(
                        {
                            "messages": chat.explanation_messages(
                                gathered, facts
                            ),
                            "max_tokens": NARRATION_MAX_TOKENS,
                        }
                    ),
                    to_js({"gateway": {"id": gateway_id}}),
                )
            )
        except Exception as exc:
            return facts, {
                "narrator": "deterministic",
                "model": model_id,
                "gateway": gateway_id,
                "fallback_reason": f"Workers AI call failed: {exc}",
            }, ai_call("fallback_ai_error")
        usage = result.get("usage") if isinstance(result, dict) else None
        usage = usage if isinstance(usage, dict) else None
        text = result.get("response") if isinstance(result, dict) else None
        ok, detail = chat.validate_explanation(text, gathered)
        if not ok:
            # The call itself succeeded (tokens were spent), so usage rides.
            return facts, {
                "narrator": "deterministic",
                "model": model_id,
                "gateway": gateway_id,
                "fallback_reason": f"model explanation rejected: {detail}",
            }, ai_call("fallback_validator_rejected", usage)
        meta = {"narrator": "workers-ai", "model": model_id, "gateway": gateway_id}
        if usage is not None:
            meta["usage"] = usage
        return chat.compose_answer(gathered, text), meta, ai_call(
            "narrated", usage
        )

    async def _chat(self, request):
        """Surface-agnostic chat turn (PRD: web now, Slack later).

        Body: {"message": str, "conversation": [turn...], "as_of": iso?,
        "page_context": {"view": str?, "entity": str?}?}. A turn is
        {"role", "content", "context"}; clients echo back each response's
        `context` to enable follow-ups ("what depends on it?", "apply that
        change"). `page_context` names what the surface has on screen; the
        DO revalidates it and uses the entity only as the lowest-precedence
        reference source (RC1-720). No cookies or web assumptions below
        this handler: a Slack adapter maps its user to a session and POSTs
        the same body. Needs a viewer session; proposal creation inside a
        turn additionally needs planner (checked here AND in the DO)."""
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        actor, token, denied = self._gate(request, "program_read")
        if denied:
            return denied
        # Correlation id for this turn (RC1-714): returned in the response's
        # model metadata and tagged on the telemetry trace, so a visible
        # answer and its LLM Obs trace point at each other.
        request_id = telemetry.new_request_id()
        started_ns = time.time_ns()
        body, body_error = await self._json_body(request)
        if body_error:
            return body_error
        # The DO re-verifies the token and consumes one chat-rate token for
        # the verified user before touching the message (RC1-730); a denial
        # comes back as a 429 with retry_after.
        gathered_rpc = to_py(
            await self._do_stub().chat_gather(
                token,
                body.get("message"),
                body.get("conversation"),
                body.get("as_of"),
                body.get("page_context"),
            )
        )
        if not gathered_rpc.get("ok"):
            return self._rpc_response(gathered_rpc)
        gathered = gathered_rpc["data"]

        # C6: the only write a chat turn can trigger. The change set was
        # parsed and validated deterministically in the DO; the model has no
        # part in it and has not run yet. Role is enforced here and again
        # inside the DO's proposal_create.
        proposal_request = gathered.get("proposal_request")
        if proposal_request:
            if not auth.has_role(actor, proposal_request["required_role"]):
                gathered["proposal_request"] = None
                gathered["refusal"] = {
                    "reason": (
                        "creating a proposal requires the"
                        f" {proposal_request['required_role']} role (you are"
                        f" {actor['role']})"
                    )
                }
                gathered["evidence"] = {}
                gathered["citation_ids"] = []
            else:
                created = to_py(
                    await self._do_stub().proposal_create(
                        token,
                        proposal_request["title"],
                        None,
                        proposal_request["changes"],
                        proposal_request["as_of"],
                    )
                )
                if created.get("ok"):
                    gathered["evidence"]["proposal"] = created["data"]
                    gathered["citation_ids"] = sorted(
                        set(gathered["citation_ids"]) | {created["data"]["id"]}
                    )
                else:
                    gathered["refusal"] = {
                        "reason": "proposal creation failed: "
                        + str(created.get("error"))
                    }
                    gathered["evidence"] = {}
                    gathered["citation_ids"] = []

        if gathered.get("refusal") or gathered.get("clarification") or not gathered[
            "citation_ids"
        ]:
            answer = chat.render_deterministic(gathered)
            model_meta = {"narrator": "deterministic", "model": None, "gateway": None}
            ai_call = None
        elif not hasattr(self.env, "AI"):
            # No binding means no inference: nothing to reserve.
            answer, model_meta, ai_call = await self._narrate(gathered)
        else:
            # Reserve one inference call atomically BEFORE the model runs
            # (RC1-730): daily allowances plus concurrency leases, held in
            # the Durable Object so the limits bind across tabs and Worker
            # instances.
            reserve_rpc = to_py(await self._do_stub().inference_reserve(token))
            if not reserve_rpc.get("ok"):
                return self._rpc_response(reserve_rpc)
            outcome = reserve_rpc["data"]
            if outcome.get("allowed"):
                try:
                    answer, model_meta, ai_call = await self._narrate(gathered)
                finally:
                    # Always free the concurrency slot - an AI error or a
                    # validator rejection must not strand it. If even the
                    # release fails, the lease TTL reclaims the slot.
                    try:
                        await self._do_stub().inference_release(
                            outcome["reservation"]
                        )
                    except Exception as exc:
                        print(
                            f"limits: release failed ({type(exc).__name__});"
                            " lease TTL will reclaim the slot"
                        )
            elif outcome.get("reason") in (
                "user_daily_exhausted",
                "global_daily_exhausted",
            ):
                # Daily allowance spent: the answer stays, deterministic and
                # clearly labeled; the model is simply not called.
                scope = (
                    "your daily AI-explanation allowance"
                    if outcome["reason"] == "user_daily_exhausted"
                    else "the demo's shared daily AI-explanation allowance"
                )
                answer = chat.render_deterministic(gathered)
                model_meta = {
                    "narrator": "deterministic",
                    "model": None,
                    "gateway": None,
                    "fallback_reason": (
                        f"{scope} is used up (it resets at midnight UTC);"
                        " this answer is the deterministic rendering of the"
                        " evidence, with no model involved"
                    ),
                }
                ai_call = None
                print(f"limits: inference denied ({outcome['reason']})")
            else:
                # Concurrency cap: 429 + Retry-After rather than a silent
                # deterministic downgrade - the client simply retries.
                retry_after = outcome.get("retry_after", 5)
                print(f"limits: inference denied ({outcome.get('reason')})")
                return Response.json(
                    {
                        "error": (
                            "another answer is still being generated (the"
                            " demo allows a limited number of simultaneous"
                            " AI calls); try again in"
                            f" {retry_after} seconds"
                        ),
                        "code": "rate_limited",
                        "reason": outcome.get("reason"),
                        "retry_after": retry_after,
                    },
                    status=429,
                    headers={"Retry-After": str(retry_after)},
                )
        model_meta["request_id"] = request_id

        # Telemetry (RC1-714): one LLM Obs trace per Workers AI call, posted
        # after the response via ctx.waitUntil. Wrapped whole: no telemetry
        # failure may fail the chat turn.
        if ai_call is not None:
            try:
                self._emit_chat_telemetry(
                    request_id, gathered["intent"], ai_call, started_ns
                )
            except Exception as exc:
                print(f"telemetry: emission skipped ({type(exc).__name__})")

        return Response.json(
            {
                "answer": answer,
                "intent": gathered["intent"],
                "grounded": bool(gathered["citation_ids"])
                and not gathered.get("refusal"),
                "citations": gathered["citation_ids"],
                "evidence": gathered["evidence"],
                "clarification": gathered.get("clarification"),
                "refusal": gathered.get("refusal"),
                "context": gathered["context"],
                "as_of_date": gathered["as_of_date"],
                "state_revision": gathered["state_revision"],
                "model": model_meta,
            }
        )

    async def _whatif(self, request):
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        _, _, denied = self._gate(request, "whatif_evaluate")
        if denied:
            return denied
        body, body_error = await self._json_body(request)
        if body_error:
            return body_error
        result = await self._do_stub().whatif(
            body.get("changes"), body.get("as_of")
        )
        return self._rpc_response(result)

    async def _scenarios(self, request):
        if request.method == "POST":
            _, token, denied = self._gate(request, "scenario_create")
            if denied:
                return denied
            body, body_error = await self._json_body(request)
            if body_error:
                return body_error
            result = await self._do_stub().scenario_create(
                token, body.get("name"), body.get("changes")
            )
            return self._rpc_response(result)
        _, _, denied = self._gate(request, "scenario_read")
        if denied:
            return denied
        return self._rpc_response(await self._do_stub().scenario_list())

    async def _scenario(self, request, rest, params):
        if rest.endswith("/evaluate"):
            scenario_id = rest.removesuffix("/evaluate")
            _, _, denied = self._gate(request, "whatif_evaluate")
            if denied:
                return denied
            as_of = params.get("as_of", [None])[0]
            result = await self._do_stub().scenario_evaluate(scenario_id, as_of)
            return self._rpc_response(result)
        scenario_id = rest
        if request.method == "GET":
            _, _, denied = self._gate(request, "scenario_read")
            if denied:
                return denied
            return self._rpc_response(
                await self._do_stub().scenario_get(scenario_id)
            )
        if request.method == "PUT":
            _, token, denied = self._gate(request, "scenario_update")
            if denied:
                return denied
            body, body_error = await self._json_body(request)
            if body_error:
                return body_error
            result = await self._do_stub().scenario_update(
                token, scenario_id, body.get("name"), body.get("changes")
            )
            return self._rpc_response(result)
        if request.method == "DELETE":
            _, token, denied = self._gate(request, "scenario_delete")
            if denied:
                return denied
            return self._rpc_response(
                await self._do_stub().scenario_delete(token, scenario_id)
            )
        return Response.json({"error": "GET, PUT, or DELETE required"}, status=405)

    # -- proposals (RC1-707) -----------------------------------------------

    async def _proposals(self, request, params):
        if request.method == "POST":
            _, token, denied = self._gate(request, "proposal_create")
            if denied:
                return denied
            body, body_error = await self._json_body(request)
            if body_error:
                return body_error
            result = await self._do_stub().proposal_create(
                token,
                body.get("title"),
                body.get("scenario_id"),
                body.get("changes"),
                body.get("as_of"),
                body.get("idempotency_key"),
            )
            return self._rpc_response(result)
        _, _, denied = self._gate(request, "proposal_read")
        if denied:
            return denied
        status = params.get("status", [None])[0]
        return self._rpc_response(await self._do_stub().proposal_list(status))

    async def _proposal(self, request, rest):
        if rest.endswith("/reject"):
            proposal_id = rest.removesuffix("/reject")
            if request.method != "POST":
                return Response.json({"error": "POST required"}, status=405)
            _, token, denied = self._gate(request, "proposal_reject")
            if denied:
                return denied
            body, body_error = await self._json_body(request)
            if body_error:
                return body_error
            result = await self._do_stub().proposal_reject(
                token, proposal_id, body.get("note")
            )
            return self._rpc_response(result)
        if rest.endswith("/apply"):
            proposal_id = rest.removesuffix("/apply")
            if request.method != "POST":
                return Response.json({"error": "POST required"}, status=405)
            _, token, denied = self._gate(request, "proposal_apply")
            if denied:
                return denied
            begin = to_py(
                await self._do_stub().proposal_begin_apply(token, proposal_id)
            )
            if not begin.get("ok"):
                return self._rpc_response(begin)
            data = begin["data"]
            instance = await self.env.APPLY_CHANGES.create(
                to_js(
                    {
                        "params": {
                            "proposal_id": proposal_id,
                            "apply_id": data["apply_id"],
                        }
                    }
                )
            )
            return Response.json({**data, "workflow_id": instance.id})
        _, _, denied = self._gate(request, "proposal_read")
        if denied:
            return denied
        return self._rpc_response(await self._do_stub().proposal_get(rest))

    # -- RC1-704 spike endpoints (workflow seam + pending AI live check) ---

    async def _spike_workflow(self, request, params):
        _, _, denied = self._gate(request, "program_read")
        if denied:
            return denied
        if "id" in params:
            instance = await self.env.APPLY_CHANGES.get(params["id"][0])
            status = await instance.status()
            return Response.json(
                {"seam": "python-workflow", "id": params["id"][0], "status": to_py(status)}
            )
        # The workflow is real now (RC1-707): instances carry a proposal and
        # an apply id, so bare spike creation would only run a failing
        # pipeline. Status polling above stays for local verification.
        return Response.json(
            {
                "seam": "python-workflow",
                "error": "pass ?id=<workflow_id>; instances are created by"
                " POST /api/proposals/<id>/apply",
            },
            status=400,
        )

    async def _spike_ai(self, request):
        _, token, denied = self._gate(request, "program_read")
        if denied:
            return denied
        if not hasattr(self.env, "AI"):
            return Response.json(
                {
                    "seam": "workers-ai-gateway",
                    "ok": False,
                    "blocked": "AI binding absent (offline config). Workers AI "
                    "requires an authenticated Cloudflare account even in local "
                    "dev; run with wrangler.jsonc after `wrangler login` is "
                    "authorized.",
                },
                status=503,
            )
        # The diagnostic call draws on the same inference allowances as chat
        # (RC1-730): the spike route cannot bypass the reservation path.
        reserve_rpc = to_py(await self._do_stub().inference_reserve(token))
        if not reserve_rpc.get("ok"):
            return self._rpc_response(reserve_rpc)
        outcome = reserve_rpc["data"]
        if not outcome.get("allowed"):
            retry_after = outcome.get("retry_after", 5)
            return Response.json(
                {
                    "seam": "workers-ai-gateway",
                    "ok": False,
                    "error": "inference allowance denied:"
                    f" {outcome.get('reason')}",
                    "code": "rate_limited",
                    "retry_after": retry_after,
                },
                status=429,
                headers={"Retry-After": str(retry_after)},
            )
        model_id, gateway_id = self._model_config()
        try:
            result = await self.env.AI.run(
                model_id,
                to_js(
                    {
                        "messages": [
                            {
                                "role": "user",
                                "content": "Reply with the single word: ready",
                            }
                        ],
                        "max_tokens": 10,
                    }
                ),
                to_js({"gateway": {"id": gateway_id}}),
            )
            return Response.json(
                {"seam": "workers-ai-gateway", "ok": True, "result": to_py(result)}
            )
        except Exception as exc:  # surfaced to the spike caller, never swallowed
            return Response.json(
                {"seam": "workers-ai-gateway", "ok": False, "error": str(exc)},
                status=502,
            )
        finally:
            try:
                await self._do_stub().inference_release(outcome["reservation"])
            except Exception as exc:
                print(
                    f"limits: release failed ({type(exc).__name__});"
                    " lease TTL will reclaim the slot"
                )
