"""Datadog LLM Observability emission (RC1-714): payload builder, cost
estimate, redaction allowlist, and configuration switch.

These are MOCKED checks: everything here is the pure src/telemetry.py
module - nothing talks to Datadog, the Workers runtime, or the network.
Live verification (spans visible in LLM Obs under ml_app:program-copilot,
intake-failure isolation through the real Worker) is recorded in the PR
evidence, following the repo's mocked-vs-live convention.
"""

import json

import pytest

import chat
import telemetry

USAGE = {"prompt_tokens": 700, "completion_tokens": 80, "total_tokens": 780}


def build(outcome="narrated", usage=USAGE, intent="forecast", **overrides):
    kwargs = dict(
        request_id="a" * 16,
        intent=intent,
        outcome=outcome,
        model="@cf/meta/llama-3.3-70b-instruct-fp8-fast",
        gateway="program-copilot",
        env="ci",
        version=telemetry.TELEMETRY_VERSION,
        usage=usage,
        started_ns=1_000_000_000,
        duration_ns=900_000_000,
        ai_started_ns=1_200_000_000,
        ai_duration_ns=600_000_000,
    )
    kwargs.update(overrides)
    return telemetry.build_chat_trace(**kwargs)


def tags(payload):
    return payload["data"]["attributes"]["tags"]


def spans(payload):
    return payload["data"]["attributes"]["spans"]


# -- configuration switch ---------------------------------------------------


def test_no_api_key_means_telemetry_absent():
    kind, config = telemetry.config_state(lambda name: None)
    assert kind == "absent" and config is None


def test_configured_with_defaults():
    kind, config = telemetry.config_state(
        lambda name: "k" if name == "DD_API_KEY" else None
    )
    assert kind == "configured"
    assert config["site"] == "datadoghq.com"
    assert config["env"] == "dev"
    assert config["version"] == telemetry.TELEMETRY_VERSION
    assert telemetry.intake_url(config) == (
        "https://api.datadoghq.com/api/intake/llm-obs/v1/trace/spans"
    )


def test_configured_values_and_mock_intake_seam():
    values = {
        "DD_API_KEY": "k",
        "DD_SITE": "datadoghq.eu",
        "DD_ENV": "prod",
        "DD_VERSION": "v9",
        "DD_INTAKE_URL": "http://127.0.0.1:9999/spans",
    }
    _, config = telemetry.config_state(values.get)
    assert config["env"] == "prod" and config["version"] == "v9"
    assert telemetry.intake_url(config) == "http://127.0.0.1:9999/spans"


# -- cost estimate ----------------------------------------------------------


def test_estimated_cost_from_published_unit_prices():
    # 1M input + 1M output = the two published unit prices exactly.
    assert telemetry.estimate_cost_usd(1_000_000, 1_000_000) == pytest.approx(
        telemetry.PRICE_PER_M_INPUT_USD + telemetry.PRICE_PER_M_OUTPUT_USD
    )
    assert telemetry.estimate_cost_usd(700, 80) == pytest.approx(
        700 * 0.293 / 1e6 + 80 * 2.253 / 1e6
    )


def test_token_metrics_reads_workers_ai_usage_shape():
    metrics = telemetry.token_metrics(USAGE)
    assert metrics["input_tokens"] == 700.0
    assert metrics["output_tokens"] == 80.0
    assert metrics["total_tokens"] == 780.0
    assert metrics["estimated_cost_usd"] == telemetry.estimate_cost_usd(700, 80)


def test_token_metrics_drops_non_numeric_detail():
    # Seen live (RC1-726): usage can carry nested detail objects.
    usage = {
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "prompt_tokens_details": {"cached_tokens": 0},
    }
    metrics = telemetry.token_metrics(usage)
    assert set(metrics) == {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "estimated_cost_usd",
    }
    assert metrics["total_tokens"] == 12.0  # summed when total is absent


def test_token_metrics_tolerates_missing_usage():
    assert telemetry.token_metrics(None) == {}
    assert telemetry.token_metrics("nonsense") == {}


# -- payload builder: the four outcomes -------------------------------------


def test_successful_inference_trace():
    payload = build("narrated")
    telemetry.validate(payload)
    root, llm = spans(payload)
    assert root["name"] == "chat.turn" and root["meta"]["kind"] == "workflow"
    assert llm["name"] == "chat.narration" and llm["meta"]["kind"] == "llm"
    assert llm["parent_id"] == root["span_id"]
    assert llm["trace_id"] == root["trace_id"]
    assert llm["meta"]["model_name"] == "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    assert llm["meta"]["model_provider"] == "cloudflare-workers-ai"
    assert "gateway:program-copilot" in llm["tags"]
    assert llm["metrics"]["input_tokens"] == 700.0
    assert llm["metrics"]["output_tokens"] == 80.0
    # Token metrics ride on the root too, so trace-level rollups exist.
    assert root["metrics"]["total_tokens"] == 780.0
    assert root["status"] == "ok" and llm["status"] == "ok"
    assert "outcome:narrated" in tags(payload)
    assert "error:0" in tags(payload)


def test_failed_inference_trace():
    payload = build("fallback_ai_error", usage=None)
    telemetry.validate(payload)
    root, llm = spans(payload)
    assert llm["status"] == "error"
    assert root["status"] == "ok"  # the user still got the deterministic facts
    assert llm["metrics"] == {} and root["metrics"] == {}
    assert "outcome:fallback_ai_error" in tags(payload)
    assert "error:1" in tags(payload)
    assert "error_type:ai_error" in tags(payload)


def test_validator_rejection_trace_keeps_usage():
    # The model call succeeded (tokens were billed) but the explanation was
    # rejected: the outcome is the deterministic fallback AND usage rides.
    payload = build("fallback_validator_rejected")
    telemetry.validate(payload)
    root, llm = spans(payload)
    assert llm["status"] == "ok"
    assert llm["metrics"]["total_tokens"] == 780.0
    assert "outcome:fallback_validator_rejected" in tags(payload)
    assert "error_type:validator_rejected" in tags(payload)


def test_unknown_outcome_refused():
    with pytest.raises(telemetry.TelemetryRefused):
        build("surprise")


# -- intake rules the estate learned the hard way ----------------------------


def test_trace_tags_carry_version_and_run_level_results():
    """The intake drops a root span's metrics without a trace-level
    `version:` tag, and span search does not surface a root span's own
    tags - so version AND the run-level results must ride at trace level."""
    trace_tags = tags(build())
    keys = {tag.split(":", 1)[0] for tag in trace_tags}
    assert {"version", "service", "env", "request_id", "intent", "outcome",
            "error", "error_type"} <= keys
    assert f"version:{telemetry.TELEMETRY_VERSION}" in trace_tags
    assert "service:program-copilot" in trace_tags


def test_request_correlation_on_trace_and_llm_span():
    payload = build()
    assert "request_id:" + "a" * 16 in tags(payload)
    _, llm = spans(payload)
    assert "request_id:" + "a" * 16 in llm["tags"]


def test_intents_fit_the_tag_pattern():
    """Every intent chat can route is a legal tag value, so no real turn's
    trace is refused by the allowlist."""
    for intent in chat.INTENTS:
        telemetry.validate(build(intent=intent))


# -- redaction: the allowlist refuses anything content-bearing ---------------


def test_builder_takes_no_content_and_payload_carries_none():
    """The builder has no parameter for the message, evidence, prompt, or
    model text; the serialized payload is ids, enums, numbers only."""
    serialized = json.dumps(build())
    for fragment in ("input", "output", "messages", "prompt", "response"):
        assert f'"{fragment}"' not in serialized


def test_validate_refuses_smuggled_prompt_in_tags():
    payload = build()
    payload["data"]["attributes"]["tags"].append(
        "prompt:When does PC-23 finish?"
    )
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.validate(payload)


def test_validate_refuses_free_text_tag_value():
    payload = build()
    _, llm = spans(payload)
    llm["tags"][0] = "error_type:Workers AI call failed: AiError 5007 key=abc"
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.validate(payload)


def test_validate_refuses_content_meta_keys():
    """ddtrace-style meta.input/meta.output (prompt + completion capture)
    is exactly what this module exists to never send."""
    payload = build()
    _, llm = spans(payload)
    llm["meta"]["input"] = {"messages": [{"content": "secret"}]}
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.validate(payload)


def test_validate_refuses_unknown_metric_and_extra_span_key():
    payload = build()
    root, _ = spans(payload)
    root["metrics"]["surprise_metric"] = 1.0
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.validate(payload)
    payload = build()
    root, _ = spans(payload)
    root["session_cookie"] = "session=abc"
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.validate(payload)


def test_validate_refuses_wrong_ml_app_and_provider():
    payload = build()
    payload["data"]["attributes"]["ml_app"] = "someone-else"
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.validate(payload)
    payload = build()
    _, llm = spans(payload)
    llm["meta"]["model_provider"] = "openai"
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.validate(payload)


def test_body_is_the_validated_serialization():
    payload = build()
    assert json.loads(telemetry.body(payload)) == payload
    payload["data"]["attributes"]["tags"].append("cookie:session=abc")
    with pytest.raises(telemetry.TelemetryRefused):
        telemetry.body(payload)


def test_ids_are_uint64_shaped():
    payload = build()
    for span in spans(payload):
        assert telemetry.ID.match(span["span_id"])
        assert telemetry.ID.match(span["trace_id"])
    assert telemetry.ID.match(telemetry.new_span_id())
    assert len(telemetry.new_request_id()) == 16
