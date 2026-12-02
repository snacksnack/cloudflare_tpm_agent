"""Program Copilot Worker entrypoint.

RC1-705: SQLite-backed program state in a Durable Object, deterministic
fixture seeding, and the read APIs (entity lookup, fuzzy search, dependency
traversal, history).

All SQL and query logic lives in program_store.py (shared with pytest via a
sqlite3 adapter); fixture generation lives in program_fixtures.py and is
storage-agnostic (fixture_sinks.py). This module only wires them to the
Workers runtime.

Spike endpoints kept from RC1-704:
  /api/spike/workflow - Python Workflow create/status (RC1-706 builds on it)
  /api/spike/ai       - Workers AI via AI Gateway; still awaiting the agreed
                        authorized live check (ADR-001). Returns a structured
                        "blocked" error when the AI binding is absent.
The old /api/spike/do endpoint was superseded by the real state API here.
"""

import hmac
import time
from urllib.parse import parse_qs, urlparse

from workers import DurableObject, Response, WorkerEntrypoint, WorkflowEntrypoint
from js import Object
from pyodide.ffi import to_js as _to_js

import program_fixtures
import program_store
import remaining_fixtures
from fixture_sinks import StoreSink

LLAMA_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
AI_GATEWAY_ID = "program-copilot"


def to_js(obj):
    """Convert a Python dict to a plain JS object (for FFI option bags)."""
    return _to_js(obj, dict_converter=Object.fromEntries)


def to_py(obj):
    """Defensively convert a possibly-JsProxy value to plain Python."""
    return obj.to_py() if hasattr(obj, "to_py") else obj


class DOSqlAdapter:
    """program_store's db protocol over the Durable Object's SQL storage.

    Returns rows as plain Python dicts so program_store sees exactly what the
    sqlite3 test adapter gives it.
    """

    def __init__(self, sql):
        self.sql = sql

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

    RPC methods are thin wrappers over program_store; payloads are plain
    dicts/lists so they cross the RPC boundary unchanged.
    """

    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.db = DOSqlAdapter(ctx.storage.sql)
        program_store.ensure_schema(self.db)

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


class ApplyChangesWorkflow(WorkflowEntrypoint):
    """Durable apply pipeline (RC1-707 will make this real)."""

    async def run(self, event, step):
        @step.do("validate")
        async def validate():
            return {"validated_at": time.time()}

        validated = await validate()

        @step.do("apply", config={"retries": {"limit": 2, "delay": "5 seconds"}})
        async def apply():
            return {"applied": True, "validated_at": validated["validated_at"]}

        return await apply()


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        url = urlparse(request.url)
        path = url.path
        params = parse_qs(url.query)

        try:
            if path == "/api/health":
                return Response.json(await self._health())
            if path == "/api/admin/seed":
                return await self._admin_seed(request)
            if path == "/api/admin/reset":
                return await self._admin_reset(request)
            if path == "/api/program":
                return Response.json(await self._do_stub().stats())
            if path.startswith("/api/entity/"):
                return await self._entity(path.removeprefix("/api/entity/"))
            if path == "/api/search":
                return await self._search(params)
            if path.startswith("/api/deps/"):
                return await self._deps(path.removeprefix("/api/deps/"), params)
            if path == "/api/history":
                return await self._history(params)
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
            },
        }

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

    async def _entity(self, key):
        payload = await self._do_stub().entity(key)
        if payload is None:
            return Response.json({"error": f"no entity {key!r}"}, status=404)
        return Response.json(payload)

    async def _search(self, params):
        query = params.get("q", [""])[0]
        if not query.strip():
            return Response.json({"error": "missing query parameter q"}, status=400)
        limit = int(params.get("limit", ["10"])[0])
        results = await self._do_stub().search(query, limit)
        return Response.json({"query": query, "results": results})

    async def _deps(self, key, params):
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

    async def _history(self, params):
        filters = {}
        for name in ("entity_key", "event_type", "actor", "since", "until"):
            if name in params:
                filters[name] = params[name][0]
        if "limit" in params:
            filters["limit"] = int(params["limit"][0])
        events = await self._do_stub().history(filters)
        return Response.json({"filters": filters, "events": events})

    # -- RC1-704 spike endpoints (workflow seam + pending AI live check) ---

    async def _spike_workflow(self, params):
        if "id" in params:
            instance = await self.env.APPLY_CHANGES.get(params["id"][0])
            status = await instance.status()
            return Response.json(
                {"seam": "python-workflow", "id": params["id"][0], "status": to_py(status)}
            )
        instance = await self.env.APPLY_CHANGES.create()
        return Response.json(
            {"seam": "python-workflow", "ok": True, "created": instance.id}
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
        try:
            result = await self.env.AI.run(
                LLAMA_MODEL,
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
                to_js({"gateway": {"id": AI_GATEWAY_ID}}),
            )
            return Response.json(
                {"seam": "workers-ai-gateway", "ok": True, "result": to_py(result)}
            )
        except Exception as exc:  # surfaced to the spike caller, never swallowed
            return Response.json(
                {"seam": "workers-ai-gateway", "ok": False, "error": str(exc)},
                status=502,
            )
