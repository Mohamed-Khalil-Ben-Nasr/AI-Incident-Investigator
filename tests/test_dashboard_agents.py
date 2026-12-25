"""Check dashboard job routing and a scripted SDK/MCP investigation without API spend."""

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from incident_investigator import agents, api
from incident_investigator.engine import InvalidReportError
from incident_investigator.models import Report


@pytest.fixture
def dashboard(monkeypatch, tmp_path):
    (tmp_path / "examples").symlink_to(Path("examples").absolute(), target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("INVESTIGATOR_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-secret")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with TestClient(api.app) as client:
        snapshot = client.get("/examples").json()[0]["snapshot"]
        yield client, snapshot


def finish(client, job):
    for _ in range(200):
        result = client.get("/agent-investigations/" + job["id"]).json()
        if result["status"] != "running":
            return result
        time.sleep(0.05)
    pytest.fail("Background investigation did not finish.")


@pytest.mark.parametrize("harness", ["openai-agents", "antigravity"])
@pytest.mark.parametrize("mode", ["single", "multi"])
def test_dashboard_passes_agent_controls(dashboard, monkeypatch, harness, mode):
    client, snapshot = dashboard
    calls = []

    async def run(snapshot, knowledge, **options):
        calls.append(options)
        return Report.model_validate_json(Path("examples/reports/codex.json").read_bytes())

    monkeypatch.setattr(api, "run", run)
    response = client.post(f"/agent-investigations?mode={mode}&harness={harness}", json=snapshot)
    assert response.status_code == 202
    assert finish(client, response.json())["status"] == "completed"
    assert calls == [
        {
            "provider": "gemini",
            "mode": mode,
            "harness": harness,
            "model": agents.GEMINI_MODEL,
            "variant": "bm25",
        }
    ]


def test_dashboard_configuration_and_validation(dashboard, monkeypatch):
    client, snapshot = dashboard
    assert "test-secret" not in client.get("/configuration").text
    assert client.post("/agent-investigations?mode=invalid", json=snapshot).status_code == 422
    monkeypatch.delenv("GEMINI_API_KEY")
    assert not client.get("/configuration").json()["ai_enabled"]
    assert client.post("/agent-investigations", json=snapshot).status_code == 503
    monkeypatch.setenv("INVESTIGATOR_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("OPENAI_MODEL", "test")
    assert (
        client.post("/agent-investigations?harness=antigravity", json=snapshot).status_code == 422
    )
    assert client.get("/agent-investigations/missing").status_code == 404


@pytest.mark.parametrize("error", [RuntimeError("private-secret"), InvalidReportError("bad cite")])
def test_dashboard_redacts_failure_and_releases_slot(dashboard, monkeypatch, error):
    client, snapshot = dashboard

    async def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(api, "run", fail)
    result = finish(client, client.post("/agent-investigations", json=snapshot).json())
    assert result["status"] == "failed"
    assert "private-secret" not in str(result)
    assert client.post("/agent-investigations", json=snapshot).status_code == 202


def test_dashboard_rejects_overlapping_model_runs(dashboard, monkeypatch):
    client, snapshot = dashboard

    async def wait(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(api, "run", wait)
    assert client.post("/agent-investigations", json=snapshot).status_code == 202
    assert client.post("/agent-investigations", json=snapshot).status_code == 409
    assert client.get("/configuration").is_success


def test_dashboard_real_sdk_and_mcp_with_scripted_model(dashboard, monkeypatch):
    # HTTP input -> background job -> actual SDK -> actual MCP -> validated report.
    # Only model HTTP responses are scripted. No live provider calls are made.
    from test_agents import REPORT, message, response

    client, snapshot = dashboard
    monkeypatch.setenv("INVESTIGATOR_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("OPENAI_MODEL", "test")
    requests = []

    def answer(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return response(
                {
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "search_logs",
                    "arguments": json.dumps({"service": "payment"}),
                    "type": "function_call",
                }
            )
        assert any(item.get("type") == "function_call_output" for item in body["input"])
        return message(
            {**REPORT, "service": "payment", "cause": "Pool timeout (L2).", "evidence_ids": ["L2"]}
        )

    monkeypatch.setattr(
        agents,
        "AsyncOpenAI",
        lambda **kwargs: AsyncOpenAI(
            **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(answer))
        ),
    )
    result = finish(client, client.post("/agent-investigations", json=snapshot).json())
    assert result["status"] == "completed", result
    report = Report.model_validate(result["report"])
    assert report.diagnosis.service == "payment"
    assert report.stats["provider"] == "openai"
    assert report.stats["harness"] == "openai-agents"
    assert report.stats["requests"] == 2
    assert any(row["id"] == "L2" for row in report.evidence)


def test_guided_capture_and_local_run(dashboard, monkeypatch):
    from incident_investigator import guided

    client, _ = dashboard
    snapshot = next(x["snapshot"] for x in client.get("/examples").json() if x["id"] == "09")
    urls = {key: f"http://{key}.test/base" for key in ("prometheus", "jaeger", "opensearch")}

    def read(start, end, service, *, endpoints, issues):
        assert endpoints == urls
        assert service == "checkout"
        issues.append("OpenSearch (HTTP 503)")
        return snapshot["observations"]

    monkeypatch.setattr(guided, "capture", read)
    body = {"incident": snapshot["incident"], **urls}
    assert client.post("/capture", json=body).status_code == 422
    headers = {"X-Dashboard": "local"}
    for invalid in ("file:///tmp", "http://user:pass@test", "http://test/?key=test"):
        assert (
            client.post("/capture", headers=headers, json={**body, "jaeger": invalid}).status_code
            == 422
        )
    captured = client.post("/capture", headers=headers, json=body).json()
    assert captured["issues"] == ["OpenSearch (HTTP 503)"]
    guide = {
        "service": "payment",
        "text": "# Charge failed\nPayment charge declined. Check acquirer XQ42.",
    }
    data = {"snapshot": captured["snapshot"], "runbooks": [guide]}
    result = client.post("/investigate", json=data)
    assert result.status_code == 200
    report = Report.model_validate_json(result.content)
    assert report.diagnosis.service == "payment"
    assert "XQ42" in result.text
    data["runbooks"] = []
    assert client.post("/agent-investigations?retrieval=pinecone", json=data).status_code == 422
    empty = client.post("/investigate", json=data)
    assert empty.status_code == 200
    assert not any(row["id"].startswith("D") for row in empty.json()["evidence"])
    guide["service"] = "../escape"
    data["runbooks"] = [guide]
    assert client.post("/investigate", json=data).status_code == 422


def test_guided_agent_sees_only_temporary_guides(dashboard, monkeypatch):
    client, snapshot = dashboard
    paths = []

    async def run(snapshot, knowledge, **options):
        paths.append(knowledge.docs)
        assert [p.read_text() for p in knowledge.docs.rglob("*.md")] == ["custom guide"]
        return Report.model_validate_json(Path("examples/reports/codex.json").read_bytes())

    monkeypatch.setattr(api, "run", run)
    data = {"snapshot": snapshot, "runbooks": [{"service": "payment", "text": "custom guide"}]}
    job = client.post("/agent-investigations", json=data)
    assert finish(client, job.json())["status"] == "completed"
    assert not paths[0].exists()


@pytest.mark.parametrize("quota", [False, True])
def test_guided_pinecone_isolated_and_cleaned(dashboard, monkeypatch, quota):
    client, snapshot = dashboard
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "demo.svc.pinecone.io")
    monkeypatch.setenv("PINECONE_NAMESPACE", "existing")
    calls = []

    def post(url, **options):
        calls.append((url, options["json"]))
        data = {}
        if url.endswith("/search"):
            key = calls[0][1]["documents"][0]["_id"]
            data = {"matches": [{"_id": key, "_score": 0.9}]}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    async def run(snapshot, knowledge, **options):
        assert knowledge.namespace.startswith("guided-")
        assert options["variant"] == "hybrid"
        if quota:
            raise RuntimeError("gemini investigation failed (DailyRateLimitError). private")
        return Report.model_validate_json(Path("examples/reports/codex.json").read_bytes())

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(api, "run", run)
    data = {"snapshot": snapshot, "runbooks": [{"service": "payment", "text": "Check charge"}]}
    result = finish(
        client, client.post("/agent-investigations?retrieval=pinecone", json=data).json()
    )
    assert result["upload_removed"] is True
    assert result["chunks"] == 1
    assert [url.split("/")[-1] for url, _ in calls] == ["upsert", "search", "delete"]
    assert len({url.rsplit("/", 1)[0] for url, _ in calls}) == 1
    assert "/namespaces/guided-" in calls[0][0]
    assert calls[-1][1]["ids"] == [calls[0][1]["documents"][0]["_id"]]
    if quota:
        assert "daily quota" in result["error"] and "private" not in result["error"]
    else:
        assert result["status"] == "completed"
