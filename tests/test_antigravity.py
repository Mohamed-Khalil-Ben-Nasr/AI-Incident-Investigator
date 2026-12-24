"""Real Antigravity + stdio MCP, with only the Gemini HTTP responses scripted."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from incident_investigator import agents
from incident_investigator.agents.roles import lead as lead_role
from incident_investigator.engine import InvalidReportError, run
from incident_investigator.knowledge import Knowledge
from incident_investigator.models import Snapshot


def replay(monkeypatch, tmp_path, mode, handler):
    pytest.importorskip("google.antigravity")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
    monkeypatch.setenv("GEMINI_REQUEST_INTERVAL", "0")
    http_client = httpx.AsyncClient

    class MockClient(http_client):
        def __init__(self, **kwargs):
            super().__init__(**kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(agents.httpx, "AsyncClient", MockClient)
    snapshot = Snapshot.model_validate_json(Path("examples/incidents/01.json").read_bytes())
    knowledge = Knowledge(Path("examples/runbooks"), tmp_path / "index.db")
    knowledge.index()
    return asyncio.run(
        run(
            snapshot,
            knowledge,
            provider="gemini",
            mode=mode,
            model=agents.GEMINI_MODEL,
            harness="antigravity",
        )
    )


@pytest.mark.parametrize(
    ("mode", "force_last_turn"), [("single", False), ("multi", False), ("single", True)]
)
def test_antigravity_mcp(monkeypatch, tmp_path, mode, force_last_turn):
    requests = []

    def answer(request):
        assert str(request.url) == agents.GEMINI_URL + "chat/completions"
        assert request.headers["authorization"] == "Bearer synthetic-key"
        body = json.loads(request.content)
        requests.append(body)
        names = {tool["function"]["name"] for tool in body["tools"]}
        lead = "mcp_incident_search_logs" in names and "mcp_incident_query_metrics" in names
        if "finish" in names and (not force_last_turn or len(requests) == lead_role(False).turns):
            name = "finish"
            args = (
                dict(
                    service="payment",
                    cause="Timeout.",
                    evidence_ids=["L999"] if force_last_turn else ["L2"],
                    alternatives=[],
                    next_steps=["Check pool."],
                    status="likely",
                )
                if lead
                else dict(observations=["Observed"], evidence_ids=[], uncertainties=[])
            )
        elif lead:
            name, args = "mcp_incident_search_logs", {"service": "payment"}
        elif "mcp_incident_query_metrics" in names:
            name, args = "mcp_incident_query_metrics", {}
        elif "mcp_incident_search_traces" in names:
            name, args = "mcp_incident_search_traces", {}
        else:
            name, args = "mcp_incident_search_knowledge", {"query": "payment"}
        call = {
            "id": f"call_{len(requests)}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 0,
                "model": agents.GEMINI_MODEL,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "tool_calls": [call]},
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            },
        )

    if force_last_turn:
        # Use up the search budget, then deliberately cite a nonexistent log.
        with pytest.raises(InvalidReportError, match="no tool returned"):
            replay(monkeypatch, tmp_path, mode, answer)
        assert len(requests) == lead_role(False).turns
        assert all(body["tool_choice"] == "required" for body in requests[:-1])
        assert requests[-1]["tool_choice"] == {"type": "function", "function": {"name": "finish"}}
        return

    report = replay(monkeypatch, tmp_path, mode, answer)
    assert report.stats["harness"] == "antigravity"
    assert report.stats["requests"] == len(requests) == (2 if mode == "single" else 8)
    assert report.stats["input_tokens"] == 20 * len(requests)
    assert report.stats["output_tokens"] == 5 * len(requests)
    assert len(report.stats["calls"]) == len(requests) // 2
    assert report.evidence[0]["id"] == "L2"
    assert "L2" in str(requests[-1]["messages"])
    if mode == "multi":
        assert "Observed" in str(requests[-1]["messages"])
    for body in requests:
        assert body["model"] == agents.GEMINI_MODEL
        assert body["max_tokens"] == 4096 and body["parallel_tool_calls"] is False
        assert body["tool_choice"] == "required"
        names = {tool["function"]["name"] for tool in body["tools"]}
        assert ("finish" in names) == any(m["role"] == "tool" for m in body["messages"])
        assert all(t.startswith("mcp_incident_") for t in names - {"finish"})


def test_antigravity_quota_stops_once(monkeypatch, tmp_path):
    calls = []

    def reject(request):
        calls.append(1)
        return httpx.Response(429, json={"error": {"message": "private input"}})

    with pytest.raises(RuntimeError, match="RateLimitError") as error:
        replay(monkeypatch, tmp_path, "single", reject)
    assert calls == [1]
    assert "private input" not in str(error.value)


def test_concurrent_requests_cannot_share_the_last_turn():
    pytest.importorskip("google.antigravity")
    from unittest.mock import AsyncMock

    from aiohttp import web

    from incident_investigator.agents.antigravity import GeminiBridge

    role = lead_role(False)
    client = AsyncMock()
    # Pause after the last slot is reserved so another request can arrive.
    entered = asyncio.Event()
    release = asyncio.Event()

    async def provider(**kwargs):
        entered.set()
        await release.wait()
        raise TimeoutError

    client.chat.completions.create.side_effect = provider
    bridge = GeminiBridge(client, agents.GEMINI_MODEL, role)
    bridge.stats["requests"] = role.turns - 1

    class Request:
        async def json(self):
            await asyncio.sleep(0)
            return {
                "model": agents.GEMINI_MODEL,
                "messages": [{"role": "tool"}],
                "tools": [{"function": {"name": f"mcp_incident_{name}"}} for name in role.tools]
                + [{"function": {"name": "finish"}}],
            }

    async def overlap():
        requests = [asyncio.create_task(bridge.complete(Request())) for _ in range(2)]
        await asyncio.wait_for(entered.wait(), timeout=2)
        release.set()
        return await asyncio.gather(*requests, return_exceptions=True)

    errors = asyncio.run(overlap())
    assert {type(error) for error in errors} == {web.HTTPBadGateway, web.HTTPForbidden}
    assert client.chat.completions.create.await_count == 1
    assert bridge.stats["requests"] == role.turns
