"""Datadog LLM Observability emission for grounded chat (RC1-714).

Metadata only, by construction. The payload builder never takes the user's
message, the evidence, the prompt, or the model's text - only opaque ids,
enums from fixed sets, and token counts - so credentials, cookies, session
tokens, and prompt content cannot reach Datadog. `validate()` walks a
finished payload and refuses anything outside the allowlist (unknown keys,
unknown tag names, tag values that fail their pattern, non-numeric metrics);
the Worker sends nothing that has not passed it. Error detail is an error
*type* from a fixed set, never an exception message.

One trace per Workers AI call (PRD "Observability", RC1-714): a `workflow`
root span for the chat turn and one `llm` child for the narration call,
posted to the LLM Obs intake under `ml_app:program-copilot`. Trace-level
tags carry `version:` - the intake drops a root span's metrics without it -
and the run-level results (outcome, error) ride at trace level too, because
span search does not reliably surface a root span's own tags.

Telemetry is decoration, never load-bearing: without DD_API_KEY nothing is
posted, and the Worker wraps the POST so no telemetry failure can fail a
user request (the wiring lives in src/entry.py; this module is pure and
shared with pytest).
"""

import json
import re
import secrets

ML_APP = "program-copilot"
SERVICE = "program-copilot"
INTAKE_PATH = "/api/intake/llm-obs/v1/trace/spans"
DEFAULT_SITE = "datadoghq.com"
DEFAULT_ENV = "dev"
# Trace-level `version:` tag (required: the intake drops root-span metrics
# without one). Overridable via the DD_VERSION var; bumped on telemetry
# shape changes.
TELEMETRY_VERSION = "2026-12-03"

ROOT_SPAN = "chat.turn"
LLM_SPAN = "chat.narration"
MODEL_PROVIDER = "cloudflare-workers-ai"

OUTCOMES = ("narrated", "fallback_ai_error", "fallback_validator_rejected")
ERROR_TYPES = ("none", "ai_error", "validator_rejected")

# Workers AI unit prices for the narration model, USD per million tokens
# (developers.cloudflare.com/workers-ai/platform/pricing, read 2026-12-03:
# @cf/meta/llama-3.3-70b-instruct-fp8-fast). The estimate is derived from
# the usage response's token counts; the gateway log stays the billing
# ground truth.
PRICE_PER_M_INPUT_USD = 0.293
PRICE_PER_M_OUTPUT_USD = 2.253

TAG_VALUES = {
    "service": re.compile(rf"^{SERVICE}$"),
    "env": re.compile(r"^(prod|dev|ci)$"),
    "version": re.compile(r"^[0-9A-Za-z.-]{1,32}$"),
    "request_id": re.compile(r"^[0-9a-f]{16}$"),
    "intent": re.compile(r"^[a-z_]{2,24}$"),
    "outcome": re.compile("^(" + "|".join(OUTCOMES) + ")$"),
    "error": re.compile(r"^[01]$"),
    "error_type": re.compile("^(" + "|".join(ERROR_TYPES) + ")$"),
    "gateway": re.compile(r"^[a-z0-9-]{1,40}$"),
}
METRICS = frozenset(
    {"input_tokens", "output_tokens", "total_tokens", "estimated_cost_usd"}
)
SPAN_NAMES = frozenset({ROOT_SPAN, LLM_SPAN})
SPAN_KEYS = frozenset(
    {"name", "span_id", "trace_id", "parent_id", "start_ns", "duration",
     "status", "tags", "meta", "metrics"}
)
META_KEYS = {
    "workflow": frozenset({"kind"}),
    "llm": frozenset({"kind", "model_name", "model_provider"}),
}
MODEL_NAME = re.compile(r"^@cf/[0-9A-Za-z._/-]{3,80}$")
ID = re.compile(r"^[1-9][0-9]{0,19}$")


class TelemetryRefused(Exception):
    """A payload carried something outside the allowlist; it is not sent."""


def config_state(env_getter):
    """Classify the Datadog configuration. DD_API_KEY present = configured
    (site, env, and version fall back to defaults); absent = telemetry off.
    There is no partial state to fail closed on: telemetry is decoration,
    so missing optional values default rather than refuse."""
    api_key = env_getter("DD_API_KEY")
    if not api_key:
        return "absent", None
    return "configured", {
        "api_key": api_key,
        "site": env_getter("DD_SITE") or DEFAULT_SITE,
        "env": env_getter("DD_ENV") or DEFAULT_ENV,
        "version": env_getter("DD_VERSION") or TELEMETRY_VERSION,
        # Test seam for live-local verification against a labeled mock
        # intake; unset in any real configuration.
        "intake_url": env_getter("DD_INTAKE_URL"),
    }


def intake_url(config):
    return config.get("intake_url") or f"https://api.{config['site']}{INTAKE_PATH}"


def new_request_id():
    """Opaque per-request correlation id: returned to the caller in the chat
    response's model metadata and tagged on the trace."""
    return secrets.token_hex(8)


def new_span_id():
    """Uint64-shaped decimal string, the id format the intake expects."""
    return str(secrets.randbelow(9 * 10**17) + 10**17)


def estimate_cost_usd(input_tokens, output_tokens):
    return round(
        input_tokens * PRICE_PER_M_INPUT_USD / 1e6
        + output_tokens * PRICE_PER_M_OUTPUT_USD / 1e6,
        8,
    )


def token_metrics(usage):
    """Token counts + estimated cost from a Workers AI usage response.
    Defensive: usage can carry nested detail objects (seen live, RC1-726),
    so only numeric top-level counts are read; anything else is dropped."""
    if not isinstance(usage, dict):
        return {}

    def number(key):
        value = usage.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(
            value, bool
        ) else None

    input_tokens = number("prompt_tokens")
    output_tokens = number("completion_tokens")
    metrics = {}
    if input_tokens is not None:
        metrics["input_tokens"] = input_tokens
    if output_tokens is not None:
        metrics["output_tokens"] = output_tokens
    total = number("total_tokens")
    if total is None and input_tokens is not None and output_tokens is not None:
        total = input_tokens + output_tokens
    if total is not None:
        metrics["total_tokens"] = total
    if input_tokens is not None and output_tokens is not None:
        metrics["estimated_cost_usd"] = estimate_cost_usd(
            input_tokens, output_tokens
        )
    return metrics


def _tags(pairs):
    return [f"{key}:{value}" for key, value in pairs]


def build_chat_trace(
    *,
    request_id,
    intent,
    outcome,
    model,
    gateway,
    env,
    version,
    usage,
    started_ns,
    duration_ns,
    ai_started_ns,
    ai_duration_ns,
):
    """One chat turn's trace: workflow root + llm child. Called only when a
    Workers AI call was attempted (deterministic-only turns emit nothing).

    outcome: "narrated" (model text passed validation and was appended),
    "fallback_ai_error" (the call raised; deterministic facts answered
    alone), or "fallback_validator_rejected" (the call succeeded - tokens
    were spent, so usage still rides - but the explanation was rejected).
    """
    if outcome not in OUTCOMES:
        raise TelemetryRefused(f"unknown outcome {outcome!r}")
    error_type = {
        "narrated": "none",
        "fallback_ai_error": "ai_error",
        "fallback_validator_rejected": "validator_rejected",
    }[outcome]
    error = "0" if error_type == "none" else "1"
    metrics = token_metrics(usage)

    trace_id = new_span_id()
    root_id = new_span_id()
    result_tags = [
        ("intent", intent),
        ("outcome", outcome),
        ("error", error),
        ("error_type", error_type),
    ]
    # Run-level results ride at trace level: the intake indexes trace tags
    # reliably, a root span's own tags only with version present, and span
    # search surfaces a root's own tags not at all.
    trace_tags = _tags(
        [
            ("service", SERVICE),
            ("env", env),
            ("version", version),
            ("request_id", request_id),
        ]
        + result_tags
    )
    root = {
        "name": ROOT_SPAN,
        "span_id": root_id,
        "trace_id": trace_id,
        "parent_id": "undefined",
        "start_ns": started_ns,
        "duration": duration_ns,
        "status": "ok",  # the user always got an answer; outcome carries the rest
        "tags": _tags(result_tags),
        "meta": {"kind": "workflow"},
        "metrics": dict(metrics),
    }
    llm = {
        "name": LLM_SPAN,
        "span_id": new_span_id(),
        "trace_id": trace_id,
        "parent_id": root_id,
        "start_ns": ai_started_ns,
        "duration": ai_duration_ns,
        "status": "error" if error_type == "ai_error" else "ok",
        "tags": _tags([("request_id", request_id), ("gateway", gateway)] + result_tags),
        "meta": {
            "kind": "llm",
            "model_name": model,
            "model_provider": MODEL_PROVIDER,
        },
        "metrics": dict(metrics),
    }
    return {
        "data": {
            "type": "span",
            "attributes": {"ml_app": ML_APP, "tags": trace_tags, "spans": [root, llm]},
        }
    }


def _check_tags(tags, where):
    if not isinstance(tags, list):
        raise TelemetryRefused(f"{where}: tags is not a list")
    for tag in tags:
        if not isinstance(tag, str) or ":" not in tag:
            raise TelemetryRefused(f"{where}: malformed tag")
        key, value = tag.split(":", 1)
        pattern = TAG_VALUES.get(key)
        if pattern is None or not pattern.match(value):
            raise TelemetryRefused(
                f"{where}: tag {key!r} is not allowlisted or its value"
                " does not match"
            )


def validate(payload):
    """Refuse a payload holding any key, tag, or value outside the allowlist.
    This is the redaction guarantee: free text (prompts, evidence, error
    messages, header or cookie values) matches no allowlisted pattern."""
    if not isinstance(payload, dict) or set(payload) != {"data"}:
        raise TelemetryRefused("top level")
    data = payload["data"]
    if (
        not isinstance(data, dict)
        or set(data) != {"type", "attributes"}
        or data["type"] != "span"
    ):
        raise TelemetryRefused("data")
    attrs = data["attributes"]
    if (
        not isinstance(attrs, dict)
        or set(attrs) != {"ml_app", "tags", "spans"}
        or attrs["ml_app"] != ML_APP
    ):
        raise TelemetryRefused("attributes")
    _check_tags(attrs["tags"], "trace")
    if not isinstance(attrs["spans"], list) or not attrs["spans"]:
        raise TelemetryRefused("spans")
    for i, span in enumerate(attrs["spans"]):
        where = f"span {i}"
        if not isinstance(span, dict) or set(span) != SPAN_KEYS:
            raise TelemetryRefused(f"{where}: keys")
        if span["name"] not in SPAN_NAMES or span["status"] not in ("ok", "error"):
            raise TelemetryRefused(f"{where}: name/status")
        for key in ("span_id", "trace_id"):
            if not ID.match(str(span[key])):
                raise TelemetryRefused(f"{where}: {key}")
        if span["parent_id"] != "undefined" and not ID.match(str(span["parent_id"])):
            raise TelemetryRefused(f"{where}: parent_id")
        for key in ("start_ns", "duration"):
            if not isinstance(span[key], int) or isinstance(span[key], bool):
                raise TelemetryRefused(f"{where}: {key}")
        _check_tags(span["tags"], where)
        meta = span["meta"]
        kind = meta.get("kind") if isinstance(meta, dict) else None
        if kind not in META_KEYS or set(meta) != META_KEYS[kind]:
            raise TelemetryRefused(f"{where}: meta")
        if kind == "llm" and (
            not MODEL_NAME.match(str(meta.get("model_name")))
            or meta.get("model_provider") != MODEL_PROVIDER
        ):
            raise TelemetryRefused(f"{where}: model")
        metrics = span["metrics"]
        if (
            not isinstance(metrics, dict)
            or set(metrics) - METRICS
            or any(
                not isinstance(v, (int, float)) or isinstance(v, bool)
                for v in metrics.values()
            )
        ):
            raise TelemetryRefused(f"{where}: metrics")


def body(payload):
    """Validate, then serialize. The only path to request bytes."""
    validate(payload)
    return json.dumps(payload, sort_keys=True)
