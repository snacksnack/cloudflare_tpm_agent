"""Config sanity: wrangler.jsonc carries every binding the design needs, and
wrangler.offline.jsonc is exactly the canonical config minus the AI binding."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_jsonc(name: str) -> dict:
    text = (ROOT / name).read_text()
    text = re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)
    return json.loads(text)


def test_canonical_config_declares_all_components():
    cfg = load_jsonc("wrangler.jsonc")
    assert cfg["main"] == "src/entry.py"
    assert "python_workers" in cfg["compatibility_flags"]
    assert "python_workflows" in cfg["compatibility_flags"]

    do_classes = [b["class_name"] for b in cfg["durable_objects"]["bindings"]]
    assert "ProgramStateDO" in do_classes
    sqlite_classes = [c for m in cfg["migrations"] for c in m["new_sqlite_classes"]]
    assert "ProgramStateDO" in sqlite_classes

    wf_classes = [w["class_name"] for w in cfg["workflows"]]
    assert "ApplyChangesWorkflow" in wf_classes

    assert cfg["ai"]["binding"] == "AI"

    # RC1-708: model and gateway ids are configuration, not code.
    assert cfg["vars"]["LLAMA_MODEL"].startswith("@cf/meta/llama-3.3")
    assert cfg["vars"]["AI_GATEWAY_ID"]

    # RC1-714: Datadog site + env tag are configuration; the API key is a
    # secret and must never appear in a committed config file.
    assert cfg["vars"]["DD_SITE"]
    assert cfg["vars"]["DD_ENV"] in ("prod", "dev", "ci")
    assert "DD_API_KEY" not in cfg["vars"]

    assert cfg["assets"]["directory"] == "web/dist"
    assert cfg["assets"]["not_found_handling"] == "single-page-application"
    # RC1-717: every request executes the Worker so the Access JWT check
    # covers the dashboard shell, not only /api/*.
    assert cfg["assets"]["run_worker_first"] is True

    # RC1-717: Cloudflare Access fronts exactly one hostname, so no
    # alternate hostname may serve this Worker.
    assert cfg["workers_dev"] is False
    assert cfg["preview_urls"] is False


def test_offline_config_is_canonical_minus_ai():
    canonical = load_jsonc("wrangler.jsonc")
    offline = load_jsonc("wrangler.offline.jsonc")
    del canonical["ai"]
    assert offline == canonical


def test_entrypoint_exists():
    assert (ROOT / "src" / "entry.py").is_file()
