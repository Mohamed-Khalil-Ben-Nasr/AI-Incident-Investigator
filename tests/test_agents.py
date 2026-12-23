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


def run(monkeypatch, mode, handler):
    """Replace the HTTP transport, leaving the SDK and MCP code intact."""
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("PINECONE_API_KEY", "test-key")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "test-host")
    monkeypatch.setattr(
        agents,
        "AsyncOpenAI",
        lambda **kwargs: AsyncOpenAI(
            **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        ),
    )
    return asyncio.run(
        agents.investigate(INCIDENT, "openai", mode, "test", ["-c", MCP_SCRIPT], [{"id": "fixed"}])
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
