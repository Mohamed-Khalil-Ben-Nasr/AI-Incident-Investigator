"""Exercise the real OpenAI serializers, agent loop and stdio MCP without API calls."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from openai import AsyncOpenAI

from incident_investigator import agents
from incident_investigator.engine import run as investigate_snapshot
from incident_investigator.knowledge import Knowledge
from incident_investigator.models import Diagnosis, Incident, Snapshot

INCIDENT = Incident(
    symptom="Checkout is slow",
    service="checkout",
    start="2026-01-01T00:00:00Z",
    end="2026-01-01T00:05:00Z",
)
REPORT = {
    "service": "cart",
    "cause": "Cart latency increased.",
    "status": "likely",
    "evidence_ids": ["M1"],
    "alternatives": ["Network congestion"],
    "next_steps": ["Check cart CPU."],
}
FINDING = {"observations": ["Cart latency increased."], "evidence_ids": ["M1"], "uncertainties": []}

# The extra tool tests that even the lead only sees the intended allowlist.
MCP_SCRIPT = """
import os
from mcp.server.fastmcp import FastMCP
assert 'OPENAI_API_KEY' not in os.environ
assert 'GEMINI_API_KEY' not in os.environ
assert os.environ['PINECONE_API_KEY'] == 'test-key'
assert os.environ['PINECONE_INDEX_HOST'] == 'test-host'
server = FastMCP('test')
def evidence() -> list[dict]:
    return [{'id': 'M1', 'summary': 'latency increased'}]
for name in ('query_metrics','search_logs','search_traces','get_trace','search_knowledge','extra'):
    server.add_tool(evidence, name=name)
server.run()
"""


def response(output: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "resp_1",
            "object": "response",
            "created_at": 0,
            "status": "completed",
            "model": "test",
            "output": [output],
            "usage": {
                "input_tokens": 20,
                "output_tokens": 5,
                "total_tokens": 25,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 0},
            },
        },
    )


def message(data: dict) -> httpx.Response:
    return response(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": json.dumps(data), "annotations": []}],
        }
    )


def run(monkeypatch, mode, handler, provider="openai"):
    """Replace the HTTP transport, leaving the SDK and MCP code intact."""
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    monkeypatch.setenv("GEMINI_REQUEST_INTERVAL", "0")
    monkeypatch.setenv("PINECONE_API_KEY", "test-key")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "test-host")
    if provider == "gemini":
        http_client = httpx.AsyncClient

        class MockClient(http_client):
            def __init__(self, **kwargs):
                super().__init__(**kwargs, transport=httpx.MockTransport(handler))

        monkeypatch.setattr(agents.httpx, "AsyncClient", MockClient)
    else:
        monkeypatch.setattr(
            agents,
            "AsyncOpenAI",
            lambda **kwargs: AsyncOpenAI(
                **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
            ),
        )
    return asyncio.run(
        agents.investigate(INCIDENT, provider, mode, "test", ["-c", MCP_SCRIPT], [{"id": "fixed"}])
    )


def test_fixed_packet(monkeypatch):
    requests = []

    def answer(request):
        requests.append(json.loads(request.content))
        return message(REPORT)

    diagnosis, stats = run(monkeypatch, "fixed", answer)
    assert diagnosis == Diagnosis(**REPORT)
    assert len(requests) == 1
    assert json.loads(requests[0]["input"])["evidence"] == [{"id": "fixed"}]
    assert not requests[0].get("tools")
    assert requests[0]["store"] is False
    assert requests[0]["text"]["format"]["strict"] is True
    assert stats["roles"]["fixed"] == {"input_tokens": 20, "output_tokens": 5, "requests": 1}


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_agent_mcp_loop(monkeypatch, mode):
    requests = []

    def answer(request):
        body = json.loads(request.content)
        requests.append(body)
        tools = {tool["name"] for tool in body["tools"]}
        if not any(item.get("type") == "function_call_output" for item in body["input"]):
            return response(
                {
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": sorted(tools)[0],
                    "arguments": "{}",
                    "type": "function_call",
                }
            )
        return message(REPORT if len(tools) == 5 else FINDING)

    diagnosis, stats = run(monkeypatch, mode, answer)
    assert diagnosis == Diagnosis(**REPORT)
    assert stats["requests"] == len(requests) == (8 if mode == "multi" else 2)
    assert stats["input_tokens"] == 20 * len(requests)
    assert stats["output_tokens"] == 5 * len(requests)
    assert all(r["store"] is False and "fixed" not in str(r["input"]) for r in requests)
    for request in requests:
        assert request["parallel_tool_calls"] is False
        if len(request["input"]) == 1:
            assert request["tool_choice"] == "required"
        else:
            assert request.get("tool_choice") != "required"
            assert "latency increased" in str(request["input"])

    scopes = {frozenset(t["name"] for t in body["tools"]) for body in requests}
    expected = {
        frozenset(
            {"query_metrics", "get_trace", "search_logs", "search_traces", "search_knowledge"}
        )
    }
    if mode == "multi":
        expected |= {
            frozenset({"query_metrics"}),
            frozenset({"get_trace", "search_logs", "search_traces"}),
            frozenset({"search_knowledge"}),
        }
        assert set(stats["roles"]) == {"metrics", "requests", "knowledge", "lead"}
        lead_packet = json.loads(requests[-1]["input"][0]["content"])
        assert lead_packet["findings"] == dict.fromkeys(
            ["metrics", "requests", "knowledge"], FINDING
        )
    assert scopes == expected


def test_api_failure_redacts_payload(monkeypatch):
    def reject(request):
        return httpx.Response(400, json={"error": {"message": "secret-evidence"}})

    with pytest.raises(RuntimeError, match="BadRequestError") as error:
        run(monkeypatch, "fixed", reject)
    assert "secret-evidence" not in str(error.value)


def test_missing_credentials(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        asyncio.run(agents.investigate(INCIDENT, "openai", "fixed", "test", [], []))


def test_stops_a_looping_agent(monkeypatch):
    calls = []

    def repeat(request):
        calls.append(request)
        return response(
            {
                "id": f"fc_{len(calls)}",
                "call_id": f"call_{len(calls)}",
                "name": "query_metrics",
                "arguments": "{}",
                "type": "function_call",
            }
        )

    with pytest.raises(RuntimeError, match="MaxTurnsExceeded"):
        run(monkeypatch, "single", repeat)
    assert len(calls) == 12


def test_timeout_cancels_a_stalled_request(monkeypatch):
    async def stalled(request):
        await asyncio.sleep(5)

    monkeypatch.setattr(agents, "TIMEOUT_SECONDS", 0.05)
    with pytest.raises(RuntimeError, match="exceeded"):
        run(monkeypatch, "fixed", stalled)


def test_incomplete_report_is_rejected(monkeypatch):
    with pytest.raises(RuntimeError, match="ValidationError"):
        run(monkeypatch, "fixed", lambda request: message({"status": "likely"}))


def test_multi_agent_uses_real_snapshot_and_shared_journal(monkeypatch, tmp_path):
    """Script only the model. All four roles call the project's actual MCP server."""

    def answer(request):
        body = json.loads(request.content)
        tools = {item["name"] for item in body["tools"]}
        lead = len(tools) == 5
        if lead:
            name, args = "search_logs", {"service": "payment"}
        elif "query_metrics" in tools:
            name, args = "query_metrics", {"service": "payment"}
        elif "search_traces" in tools:
            name, args = "search_traces", {"service": "payment"}
        else:
            name, args = "search_knowledge", {"query": "database connection pool"}
        if len(body["input"]) == 1:
            return response(
                {
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": name,
                    "arguments": json.dumps(args),
                    "type": "function_call",
                }
            )
        assert any(item.get("type") == "function_call_output" for item in body["input"])
        if lead:
            # T5 was only seen by the requests specialist. The lead also saw L2.
            assert "L2" in str(body["input"])
            return message(
                {
                    **REPORT,
                    "service": "payment",
                    "cause": "Pool timeout (L2).",
                    "evidence_ids": ["T5"],
                }
            )
        if name == "search_traces":
            assert "T5" in str(body["input"])
            return message(
                {**FINDING, "observations": ["Charge timed out."], "evidence_ids": ["T5"]}
            )
        return message({**FINDING, "observations": [], "evidence_ids": []})

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(
        agents,
        "AsyncOpenAI",
        lambda **kwargs: AsyncOpenAI(
            **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(answer))
        ),
    )
    snapshot = Snapshot.model_validate_json(Path("examples/incidents/01.json").read_bytes())
    knowledge = Knowledge(Path("examples/runbooks"), tmp_path / "index.db")
    knowledge.index()
    report = asyncio.run(
        investigate_snapshot(snapshot, knowledge, provider="openai", mode="multi", model="test")
    )
    assert [r["id"] for r in report.evidence] == ["T5", "L2"]
    assert len(report.stats["calls"]) == 4
    assert report.stats["requests"] == 8


@pytest.mark.parametrize("mode", ["fixed", "single", "multi"])
@pytest.mark.parametrize("exhaust_budget", [False, True])
def test_gemini_chat_completions_and_mcp(monkeypatch, mode, exhaust_budget):
    """Google endpoint contract through the real SDK; model replies are scripted."""
    requests = []

    def answer(request):
        assert str(request.url) == agents.GEMINI_URL + "chat/completions"
        assert request.headers["authorization"] == "Bearer gemini-test"
        body = json.loads(request.content)
        requests.append(body)
        tools = {t["function"]["name"] for t in body.get("tools", [])}
        observed = any(m["role"] == "tool" for m in body["messages"])
        message = {"role": "assistant", "content": None}
        forced = isinstance(body.get("tool_choice"), dict)
        if tools and (not observed or (exhaust_budget and not forced)):
            message["tool_calls"] = [
                {
                    "id": f"call_{len(requests)}",
                    "type": "function",
                    "function": {"name": sorted(tools - {"submit_report"})[0], "arguments": "{}"},
                }
            ]
        elif tools:
            assert "submit_report" in tools
            report = REPORT if len(tools) == 6 else FINDING
            message["tool_calls"] = [
                {
                    "id": "final_1",
                    "type": "function",
                    "function": {"name": "submit_report", "arguments": json.dumps(report)},
                }
            ]
        else:
            message["content"] = json.dumps(REPORT)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_test",
                "object": "chat.completion",
                "created": 0,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if "tool_calls" in message else "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            },
        )

    diagnosis, stats = run(monkeypatch, mode, answer, provider="gemini")
    assert diagnosis == Diagnosis(**REPORT)
    expected = (
        {"fixed": 1, "single": 12, "multi": 21}
        if exhaust_budget
        else {"fixed": 1, "single": 2, "multi": 8}
    )
    assert stats["requests"] == len(requests) == expected[mode]
    assert stats["input_tokens"] == 20 * len(requests)
    assert stats["output_tokens"] == 5 * len(requests)
    if mode == "fixed":
        assert requests[0]["response_format"]["type"] == "json_schema"
    else:
        # Regression: Google rejects native JSON response mode alongside tools.
        assert all("response_format" not in r for r in requests)
        assert all(
            "Finish by calling submit_report" in r["messages"][0]["content"] for r in requests
        )
        for r in requests:
            names = {t["function"]["name"] for t in r["tools"]}
            observed = any(m["role"] == "tool" for m in r["messages"])
            assert ("submit_report" in names) == observed
            if isinstance(r["tool_choice"], dict):
                assert r["tool_choice"]["function"]["name"] == "submit_report"
            else:
                assert r["tool_choice"] == "required"
    if mode == "multi":
        assert set(stats["roles"]) == {"metrics", "requests", "knowledge", "lead"}
        assert "findings" in requests[-1]["messages"][1]["content"]
    if mode != "fixed":
        assert {len(r["tools"]) for r in requests} == (
            {1, 2, 3, 4, 5, 6} if mode == "multi" else {5, 6}
        )
        assert any(m["role"] == "tool" for r in requests for m in r["messages"])


@pytest.mark.parametrize(
    ("quota_id", "category"),
    [
        ("", "RateLimitError"),
        ("RequestsPerDayPerProject", "DailyRateLimitError"),
        ("RequestsPerMinutePerProject", "MinuteRateLimitError"),
    ],
)
def test_gemini_quota_failure_stops_without_retries(monkeypatch, quota_id, category):
    calls = []

    def reject(request):
        calls.append(request)
        details = [{"violations": [{"quotaId": quota_id}]}] if quota_id else []
        error = {"message": "private-quota-detail", "details": details}
        return httpx.Response(429, json={"error": error})

    with pytest.raises(RuntimeError, match=f"gemini investigation failed.*{category}") as error:
        run(monkeypatch, "fixed", reject, provider="gemini")
    assert len(calls) == 1
    assert "private-quota-detail" not in str(error.value)


def test_list_wrapped_quota_failure_prefers_daily_cap(monkeypatch):
    def reject(request):
        violations = [{"quotaId": "RequestsPerMinute"}, {"quota_metric": "requests_per_day"}]
        error = {"message": "private", "details": [{"violations": violations}]}
        return httpx.Response(429, json=[{"error": error}])

    with pytest.raises(RuntimeError, match="DailyRateLimitError") as error:
        run(monkeypatch, "fixed", reject, provider="gemini")
    assert "private" not in str(error.value)


def test_gemini_requires_its_own_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-is-not-gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        asyncio.run(agents.investigate(INCIDENT, "gemini", "single", "test", [], []))


def test_gemini_transport_timeout_keeps_phase_but_redacts_details(monkeypatch):
    calls = []

    def stalled(request):
        calls.append(request)
        raise httpx.ReadTimeout("private-request-detail", request=request)

    with pytest.raises(RuntimeError, match="APITimeoutError -> ReadTimeout") as error:
        run(monkeypatch, "fixed", stalled, provider="gemini")
    assert len(calls) == 1
    assert "private-request-detail" not in str(error.value)
    assert "gemini-test" not in str(error.value)
