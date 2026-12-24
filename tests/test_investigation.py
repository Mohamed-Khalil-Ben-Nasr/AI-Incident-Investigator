"""Check the investigator end to end without requiring external services."""

import asyncio
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import ValidationError

from incident_investigator.api import app
from incident_investigator.benchmark import benchmark
from incident_investigator.engine import (
    InvalidReportError,
    collect_citations,
    run,
    validate_citations,
)
from incident_investigator.knowledge import Knowledge
from incident_investigator.models import Report, Snapshot
from incident_investigator.tools import TOOL_LIMIT, Journal

SAMPLES = Path("examples/incidents")


def sample(number="01"):
    return Snapshot.model_validate_json((SAMPLES / f"{number}.json").read_bytes())


@pytest.fixture
def knowledge(tmp_path):
    index = Knowledge(Path("examples/runbooks"), tmp_path / "test.db")
    index.index()
    return index


def test_rules_replay_including_three_abstentions(knowledge):
    results = asyncio.run(benchmark(Path("benchmarks/incidents.json"), SAMPLES, knowledge, {}))
    assert results["failed_runs"] == 0
    assert results["service_and_status_matches"] == results["cases"] == 8
    assert results["keyword_hits"] == results["signal_hits"] == results["fault_cases"] == 5
    assert len({row["report"]["stats"]["run_id"] for row in results["results"]}) == 8


def test_late_failure_in_long_trace(knowledge):
    snapshot = sample("09")
    # The real demo produced dozens of successful cart requests before checkout.
    # Retaining just the earliest 64 spans lost the only failing branch.
    first = snapshot.observations[0]
    earlier = [
        first.model_copy(
            update={
                "id": f"T{i}",
                "error": False,
                "timestamp": snapshot.incident.start,
                "service": "frontend",
            }
        )
        for i in range(80)
    ]
    snapshot.observations[:0] = earlier
    report = asyncio.run(run(snapshot, knowledge))
    assert report.diagnosis.service == "payment"
    assert "Invalid token" in report.diagnosis.cause
    assert any(r.get("name") == "error_rate" and "baseline" not in r for r in report.evidence)

    # Neither a runbook nor a WARN log is sufficient corroboration by itself.
    snapshot.observations = [r for r in snapshot.observations if r.kind != "metric"]
    assert asyncio.run(run(snapshot, knowledge)).diagnosis.status == "inconclusive"


def test_evidence_must_come_from_this_run(knowledge):
    report = asyncio.run(run(sample(), knowledge))
    observed = {row["id"]: row for row in report.evidence}
    validate_citations(report.diagnosis, observed)
    report.diagnosis.alternatives.append("Check network errors (T999).")
    with pytest.raises(ValueError, match="no tool"):
        validate_citations(collect_citations(report.diagnosis), observed)
    for citation in ["D1", "M1"]:
        report.diagnosis.evidence_ids = [citation]
        with pytest.raises(ValueError, match="telemetry"):
            validate_citations(
                report.diagnosis,
                {"D1": {"service": "payment"}, "M1": {"kind": "metric", "service": "cart"}},
            )
    report.diagnosis.status = "inconclusive"
    with pytest.raises(InvalidReportError, match="null"):
        validate_citations(report.diagnosis, {"M1": {}})


def test_snapshot_provenance():
    snapshot = sample().model_dump(mode="json")
    snapshot["observations"].append(snapshot["observations"][0])
    with pytest.raises(ValidationError, match="Duplicate"):
        Snapshot.model_validate(snapshot)
    snapshot["observations"].pop()
    snapshot["observations"][0]["timestamp"] = "2020-01-01T00:00:00Z"
    with pytest.raises(ValidationError, match="outside"):
        Snapshot.model_validate(snapshot)
    snapshot["incident"]["start"] = "2020-01-01T00:00:00Z"
    with pytest.raises(ValidationError, match="one hour"):
        Snapshot.model_validate(snapshot)


def test_specialists_share_a_budget(tmp_path):
    path = tmp_path / "journal.db"
    journal = Journal(path)

    def claim(_):
        try:
            return Journal(path).reserve("query_metrics")
        except RuntimeError as exc:
            assert "budget" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=5) as pool:
        ids = list(pool.map(claim, range(TOOL_LIMIT + 5)))
    assert ids.count(None) == 5
    assert len(journal.read()[1]) == TOOL_LIMIT
    assert len(set(ids)) == TOOL_LIMIT + 1


def test_dashboard_local_only(tmp_path, monkeypatch):
    # Keep the application cache separate from the developer's index.
    (tmp_path / "examples").symlink_to(Path("examples").absolute(), target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    with TestClient(app) as client:
        assert "Incident Investigator" in client.get("/").text
        assert client.get("/static/app.js").is_success
        snapshots = {case["id"]: case["snapshot"] for case in client.get("/examples").json()}
        for path, number in [("/sample-report", "01"), ("/demo-report", "09")]:
            saved = Report.model_validate(client.get(path).json())
            assert saved.incident == sample(number).incident
            assert saved.stats["provider"] == "codex"
            assert saved.diagnosis.service == "payment"
            assert set(collect_citations(saved.diagnosis).evidence_ids) == {
                r["id"] for r in saved.evidence
            }
        run_result = client.post("/investigate", json=snapshots["09"]).json()
        assert run_result["stats"]["provider"] == "local"
        assert run_result["diagnosis"]["service"] == "payment"
        assert (
            client.post("/investigate", json={**snapshots["01"], "provider": "openai"}).status_code
            == 422
        )
        assert client.get("/examples", headers={"Host": "untrusted.invalid"}).status_code == 400


def test_stdio_mcp_against_real_snapshot(tmp_path):
    server = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "incident_investigator",
            "mcp",
            str(SAMPLES / "01.json"),
            "--db",
            str(tmp_path / "mcp.db"),
        ],
    )
    calls = {
        "query_metrics": {"service": "payment"},
        "search_logs": {"service": "payment"},
        "search_traces": {"service": "checkout"},
        "get_trace": {"trace_id": sample().observations[0].trace_id},
        "search_knowledge": {"query": "connection pool", "service": "payment"},
    }

    async def verify():
        async with stdio_client(server) as streams, ClientSession(*streams) as session:
            await session.initialize()
            assert {tool.name for tool in (await session.list_tools()).tools} == set(calls)
            for name, args in calls.items():
                result = await session.call_tool(name, args)
                assert not result.isError and result.structuredContent["result"]
                for row in result.structuredContent["result"]:
                    assert row["id"]
                    if "service" in args:
                        assert row["service"] == args["service"]
            assert (await session.call_tool("search_knowledge", {"query": " "})).isError

    asyncio.run(verify())


def test_cli_trace_contains_timings_without_the_incident(tmp_path):
    path = tmp_path / "events.jsonl"
    command = [
        sys.executable,
        "-m",
        "incident_investigator",
        "run",
        str(SAMPLES / "01.json"),
        "--trace",
        str(path),
        "--db",
        str(tmp_path / "cli.db"),
    ]
    report = Report.model_validate_json(subprocess.check_output(command))
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert {e["name"] for e in events} >= {"investigate", "get_trace", "search_knowledge"}
    assert events[-1]["attributes"]["run.id"] == report.stats["run_id"]
    assert report.incident.symptom not in path.read_text()
