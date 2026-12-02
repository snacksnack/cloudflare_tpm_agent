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

RC1-707: signed-session auth with seeded demo users (src/auth.py), scenario
CRUD and what-if evaluation, proposals bound to an exact change set and
state revision, and the apply pipeline coordinated by ApplyChangesWorkflow
(src/change_control.py). Roles are enforced twice: the Worker gates every
route, and mutating Durable Object RPCs re-verify the session token and
re-check the role before acting (PRD "Server-side permissions").

All SQL and domain logic lives in the pure modules (program_store,
schedule_adapter, scheduler, change_control, auth), shared with pytest via a
sqlite3 adapter; this module only wires them to the Workers runtime.

Spike endpoints kept from RC1-704:
  /api/spike/workflow - Python Workflow create/status
  /api/spike/ai       - Workers AI via AI Gateway; passed the agreed
                        authorized live check 2026-12-02 (ADR-001). Returns a
                        structured "blocked" error when the AI binding is
                        absent.
"""

import hmac
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from workers import DurableObject, Response, WorkerEntrypoint, WorkflowEntrypoint
from js import Object
from pyodide.ffi import create_once_callable, to_js as _to_js

import auth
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
# The model contributes only a short explanation under the deterministic
# facts (RC1-726), so the cap is sized for a few sentences.
NARRATION_MAX_TOKENS = 256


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

    def _actor(self, token):
        secret = getattr(self.env, "SESSION_SECRET", None)
        actor, error = auth.verify_session(secret, to_py(token), time.time())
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

    async def chat_gather(self, message, conversation, as_of, page_context=None):
        """Deterministic half of a chat turn: intent routing, reference
        resolution, evidence retrieval, scheduling math. Read-only - the
        narration model never reaches the Durable Object."""
        return _guarded(
            lambda: chat.gather(
                self.db,
                to_py(message),
                conversation=to_py(conversation),
                as_of=to_py(as_of),
                page_context=to_py(page_context),
            )
        )

    # -- scenarios + what-ifs (RC1-707) -----------------------------------

    async def scenario_list(self):
        return _guarded(lambda: change_control.list_scenarios(self.db))

    async def scenario_get(self, scenario_id):
        return _guarded(lambda: change_control.get_scenario(self.db, scenario_id))

    async def scenario_create(self, token, name, changes):
        return _guarded(
            lambda: change_control.create_scenario(
                self.db, self._actor(token), to_py(name), to_py(changes), _now_iso()
            )
        )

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

    async def proposal_create(self, token, title, scenario_id, changes, as_of):
        return _guarded(
            lambda: change_control.create_proposal(
                self.db,
                self._actor(token),
                to_py(title),
                _now_iso(),
                scenario_id=to_py(scenario_id),
                changes=to_py(changes),
                as_of=to_py(as_of),
            )
        )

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
            if path == "/api/health":
                return Response.json(await self._health())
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
            if path == "/api/spike/workflow":
                return await self._spike_workflow(params)
            if path == "/api/spike/ai":
                return await self._spike_ai()
        except Exception as exc:  # structured instead of an opaque 1101
            return Response.json({"error": str(exc)}, status=500)
        if path.startswith("/api/"):
            return Response.json({"error": "not found"}, status=404)
        return await self.env.ASSETS.fetch(request)

    # -- helpers ----------------------------------------------------------

    def _do_stub(self):
        do_id = self.env.PROGRAM_STATE.idFromName("singleton")
        return self.env.PROGRAM_STATE.get(do_id)

    async def _health(self):
        return {
            "ok": True,
            "service": "program-copilot",
            "components": {
                "durable_object": hasattr(self.env, "PROGRAM_STATE"),
                "workflow": hasattr(self.env, "APPLY_CHANGES"),
                "ai": hasattr(self.env, "AI"),
                "assets": hasattr(self.env, "ASSETS"),
                "admin_token_configured": bool(
                    getattr(self.env, "ADMIN_TOKEN", None)
                ),
                "session_secret_configured": bool(
                    getattr(self.env, "SESSION_SECRET", None)
                ),
            },
        }

    @staticmethod
    def _rpc_response(result):
        """Map a _guarded Durable Object result onto an HTTP response."""
        result = to_py(result)
        if result.get("ok"):
            return Response.json(result["data"])
        status = result.get("status", 500)
        body = {k: v for k, v in result.items() if k not in ("ok", "status")}
        return Response.json(body, status=status)

    # -- sessions ----------------------------------------------------------

    def _session_token(self, request):
        header = request.headers.get("Authorization") or ""
        if header.startswith("Bearer "):
            return header.removeprefix("Bearer ")
        cookie = request.headers.get("Cookie") or ""
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE and value:
                return value
        return None

    def _gate(self, request, operation):
        """First enforcement layer: verify the session and the operation's
        required role in the Worker. Returns (actor, token, None) on
        success, else (None, None, Response). The Durable Object re-checks
        both on every mutating RPC."""
        secret = getattr(self.env, "SESSION_SECRET", None)
        token = self._session_token(request)
        actor, error = auth.verify_session(secret, token, time.time())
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

    async def _auth_login(self, request):
        """Demo login (clearly flagged): seeded users, no password. RC1-716
        replaces this with Okta OIDC and disables it whenever Okta
        configuration is present."""
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        secret = getattr(self.env, "SESSION_SECRET", None)
        if not secret:
            return Response.json(
                {"error": "login disabled: SESSION_SECRET is not configured"},
                status=503,
            )
        body = to_py(await request.json()) if request.body is not None else {}
        body = body or {}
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
            headers={
                "Set-Cookie": (
                    f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax;"
                    f" Max-Age={auth.SESSION_TTL_SECONDS}"
                )
            },
        )

    def _auth_logout(self, request):
        if request.method != "POST":
            return Response.json({"error": "POST required"}, status=405)
        return Response.json(
            {"ok": True},
            headers={
                "Set-Cookie": f"{SESSION_COOKIE}=; Path=/; HttpOnly; Max-Age=0"
            },
        )

    def _auth_me(self, request):
        secret = getattr(self.env, "SESSION_SECRET", None)
        actor, error = auth.verify_session(
            secret, self._session_token(request), time.time()
        )
        if actor is None:
            return Response.json(
                {"error": error, "code": "unauthorized"}, status=401
            )
        return Response.json({"ok": True, "user": actor, "demo_mode": True})

    # -- admin (bearer token; interim until RC1-716) -----------------------

    def _admin_gate(self, request):
        """Interim protection for mutating admin routes until RC1-716 (Okta
        OIDC sessions) lands: a shared bearer token from the environment
        (.dev.vars locally, a Wrangler secret once deploys are authorized).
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

    async def _json_body(self, request):
        body = to_py(await request.json()) if request.body is not None else {}
        return body or {}

    # -- grounded chat (RC1-708) ---------------------------------------------

    def _model_config(self):
        return (
            getattr(self.env, "LLAMA_MODEL", None) or DEFAULT_LLAMA_MODEL,
            getattr(self.env, "AI_GATEWAY_ID", None) or DEFAULT_AI_GATEWAY_ID,
        )

    async def _narrate(self, gathered):
        """Answer from the gathered evidence. Critical facts (dates,
        estimates, statuses, counts) are ALWAYS the deterministic
        rendering (RC1-726 review decision); Workers AI (Llama 3.3 via AI
        Gateway), when the binding exists, contributes only surrounding
        explanation appended under the facts. The explanation is validated
        (consistency filter plus: no dates, no numbers) and dropped on
        failure, leaving the facts alone."""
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
            }
        text = result.get("response") if isinstance(result, dict) else None
        ok, detail = chat.validate_explanation(text, gathered)
        if not ok:
            return facts, {
                "narrator": "deterministic",
                "model": model_id,
                "gateway": gateway_id,
                "fallback_reason": f"model explanation rejected: {detail}",
            }
        meta = {"narrator": "workers-ai", "model": model_id, "gateway": gateway_id}
        if isinstance(result, dict) and isinstance(result.get("usage"), dict):
            meta["usage"] = result["usage"]
        return chat.compose_answer(gathered, text), meta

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
        body = await self._json_body(request)
        gathered_rpc = to_py(
            await self._do_stub().chat_gather(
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
        else:
            answer, model_meta = await self._narrate(gathered)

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
        body = await self._json_body(request)
        result = await self._do_stub().whatif(
            body.get("changes"), body.get("as_of")
        )
        return self._rpc_response(result)

    async def _scenarios(self, request):
        if request.method == "POST":
            _, token, denied = self._gate(request, "scenario_create")
            if denied:
                return denied
            body = await self._json_body(request)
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
            body = await self._json_body(request)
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
            body = await self._json_body(request)
            result = await self._do_stub().proposal_create(
                token,
                body.get("title"),
                body.get("scenario_id"),
                body.get("changes"),
                body.get("as_of"),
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
            body = await self._json_body(request)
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

    async def _spike_workflow(self, params):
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

    async def _spike_ai(self):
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
