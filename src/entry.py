"""Program Copilot Worker entrypoint.

RC1-704 walking skeleton: proves the three risky Python seams in local dev.
  1. Python Durable Object with SQLite storage  -> /api/spike/do
  2. Python Workflow create/status              -> /api/spike/workflow
  3. Workers AI via AI Gateway from Python      -> /api/spike/ai
     (requires an authenticated Cloudflare account even in local dev;
      returns a structured "blocked" error when the AI binding is absent,
      i.e. when running with wrangler.offline.jsonc)

Everything else (routing, assets fallback) is the permanent shape the app
grows into.
"""

import time
from urllib.parse import parse_qs, urlparse

from workers import DurableObject, Response, WorkerEntrypoint, WorkflowEntrypoint
from js import Object
from pyodide.ffi import to_js as _to_js

LLAMA_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
AI_GATEWAY_ID = "program-copilot"


def to_js(obj):
    """Convert a Python dict to a plain JS object (for FFI option bags)."""
    return _to_js(obj, dict_converter=Object.fromEntries)


class ProgramStateDO(DurableObject):
    """SQLite-backed Durable Object: will hold all program state (RC1-705).

    For RC1-704 it exposes one RPC method exercising DDL, DML, and reads.
    """

    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.sql = ctx.storage.sql
        self.sql.exec(
            "CREATE TABLE IF NOT EXISTS spike_events ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  note TEXT NOT NULL,"
            "  created_at REAL NOT NULL"
            ")"
        )

    async def spike(self, note):
        self.sql.exec(
            "INSERT INTO spike_events (note, created_at) VALUES (?, ?)",
            note,
            time.time(),
        )
        count = self.sql.exec("SELECT COUNT(*) AS n FROM spike_events").one()
        last = self.sql.exec(
            "SELECT id, note, created_at FROM spike_events ORDER BY id DESC LIMIT 1"
        ).one()
        return {
            "rows": count.n,
            "last": {"id": last.id, "note": last.note, "created_at": last.created_at},
            "db_size_bytes": self.ctx.storage.sql.databaseSize,
        }


class ApplyChangesWorkflow(WorkflowEntrypoint):
    """Durable apply pipeline (RC1-707 will make this real).

    RC1-704: two sequential steps proving step execution, return values, and
    retry config wiring.
    """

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
        path = urlparse(request.url).path

        if path == "/api/health":
            return Response.json(self._health())
        if path == "/api/spike/do":
            return await self._spike_do()
        if path == "/api/spike/workflow":
            return await self._spike_workflow(request)
        if path == "/api/spike/ai":
            return await self._spike_ai()
        if path.startswith("/api/"):
            return Response.json({"error": "not found"}, status=404)
        return await self.env.ASSETS.fetch(request)

    def _health(self):
        return {
            "ok": True,
            "service": "program-copilot",
            "components": {
                "durable_object": hasattr(self.env, "PROGRAM_STATE"),
                "workflow": hasattr(self.env, "APPLY_CHANGES"),
                "ai": hasattr(self.env, "AI"),
                "assets": hasattr(self.env, "ASSETS"),
            },
        }

    def _do_stub(self):
        do_id = self.env.PROGRAM_STATE.idFromName("singleton")
        return self.env.PROGRAM_STATE.get(do_id)

    async def _spike_do(self):
        result = await self._do_stub().spike("spike from /api/spike/do")
        return Response.json({"seam": "python-do-sqlite", "ok": True, "result": result})

    async def _spike_workflow(self, request):
        params = parse_qs(urlparse(request.url).query)
        if "id" in params:
            instance = await self.env.APPLY_CHANGES.get(params["id"][0])
            status = await instance.status()
            status_py = status.to_py() if hasattr(status, "to_py") else status
            return Response.json(
                {"seam": "python-workflow", "id": params["id"][0], "status": status_py}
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
            payload = result.to_py() if hasattr(result, "to_py") else result
            return Response.json(
                {"seam": "workers-ai-gateway", "ok": True, "result": payload}
            )
        except Exception as exc:  # surfaced to the spike caller, never swallowed
            return Response.json(
                {"seam": "workers-ai-gateway", "ok": False, "error": str(exc)},
                status=502,
            )
