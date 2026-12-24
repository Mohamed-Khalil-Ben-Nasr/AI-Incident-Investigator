"""Test continuation and fairness with scripted reports. No network or credentials needed."""

import asyncio
import json
from pathlib import Path

import pytest

from incident_investigator.models import Diagnosis, Report


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import compare_agents

    monkeypatch.setenv("OPENAI_API_KEY", "example-openai-secret")
    monkeypatch.setenv("PINECONE_API_KEY", "example-pinecone-secret")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "test.svc.pinecone.io")
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.setattr(compare_agents.Knowledge, "index", lambda self: None)

    def remote_hit(self, query, service, *, variant):
        assert (self.mode, service, variant) == ("pinecone", "payment", "vector")
        return [{"id": "remote-hit"}]

    monkeypatch.setattr(compare_agents.Knowledge, "search", remote_hit)
    return compare_agents


async def abstain(snapshot, knowledge, *, provider, mode, model, variant):
    assert provider == "openai" and mode in {"single", "multi"}
    assert knowledge.mode == "pinecone" and model and variant == "hybrid"
    return Report(
        incident=snapshot.incident,
        diagnosis=Diagnosis(
            status="inconclusive",
            service=None,
            cause="Missing evidence.",
            evidence_ids=[],
            alternatives=[],
            next_steps=["Collect traces."],
        ),
        evidence=[],
        stats={
            "input_tokens": 30,
            "output_tokens": 3,
            "duration_ms": 12,
            "requests": 2,
            "calls": [{"ms": 1}],
        },
    )


def test_resume_in_middle_of_pair_and_extend_pilot(runner, tmp_path, monkeypatch, capsys):
    path = tmp_path / "comparison.json"
    calls = []

    async def fail_once(*args, **kwargs):
        calls.append(kwargs["mode"])
        if len(calls) == 2:
            raise RuntimeError("private error detail")
        return await abstain(*args, **kwargs)

    monkeypatch.setattr(runner, "run", fail_once)
    with pytest.raises(RuntimeError):
        asyncio.run(runner.compare(1, path))
    checkpoint = json.loads(path.read_text())
    assert checkpoint["completed_pairs"] == 0
    assert checkpoint["summary"]["single"]["completed"] == 1
    assert checkpoint["failures"][0]["error"] == "RuntimeError"
    assert "private" not in path.read_text() and "secret" not in path.read_text()

    pilot = asyncio.run(runner.compare(1, path))
    assert calls == ["single", "multi", "multi"]
    assert pilot["completed_pairs"] == 1 and pilot["status"] == "partial"
    full = asyncio.run(runner.compare(8, path))
    assert calls[3:5] == ["multi", "single"]
    assert full["status"] == "complete" and full["completed_pairs"] == 8
    for stats in full["summary"].values():
        assert stats["service_and_status_matches"] == stats["correct_abstentions"] == 3
        assert stats["fault_cases"] == 5 and stats["signal_hits"] == 0
        assert stats["model_requests"] == 16 and stats["total_tokens"] == 264
        assert stats["median_ms"] == 12 and stats["tool_calls"] == 8

    # No additional model or retrieval calls when all requested pairs are on disk.
    monkeypatch.setattr(runner.Knowledge, "index", lambda self: pytest.fail("Re-indexed"))
    assert asyncio.run(runner.compare(8, path)) == full
    assert len(calls) == 17
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.delenv("PINECONE_API_KEY")
    runner.status(path)
    output = capsys.readouterr().out
    assert "8/8 pairs" in output and "private error detail" not in output


def test_interrupted_request_requires_explicit_retry(runner, tmp_path, monkeypatch):
    path = tmp_path / "comparison.json"

    async def interrupted(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(runner, "run", interrupted)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(runner.compare(1, path))
    assert json.loads(path.read_text())["in_progress"]["mode"] == "single"
    monkeypatch.setattr(runner, "run", abstain)
    with pytest.raises(ValueError, match="--retry-unfinished"):
        asyncio.run(runner.compare(1, path))
    assert asyncio.run(runner.compare(1, path, retry_unfinished=True))["completed_pairs"] == 1


def test_invalid_reports_count_as_misses_without_stopping_or_retrying(
    runner, tmp_path, monkeypatch
):
    path = tmp_path / "comparison.json"
    calls = []

    async def invalid(*args, **kwargs):
        calls.append(kwargs["mode"])
        # One fault case and both arms of an inconclusive case fail validation.
        if len(calls) in {1, 9, 10}:
            raise runner.InvalidReportError("private rejected report")
        return await abstain(*args, **kwargs)

    monkeypatch.setattr(runner, "run", invalid)
    result = asyncio.run(runner.compare(8, path))
    assert result["status"] == "complete" and result["completed_pairs"] == 8
    assert len(calls) == 16 and len(result["failures"]) == 3
    for mode, count in (("single", 2), ("multi", 1)):
        stats = result["summary"][mode]
        assert stats["evaluated"] == 8 and stats["completed"] == 8 - count
        assert stats["invalid_reports"] == count
        assert stats["fault_cases"] == 5 and stats["correct_abstentions"] == 2
        assert stats["total_tokens"] == (8 - count) * 33
    assert result["results"][0]["signal_hit"] is False
    assert "signal_hit" not in result["results"][8]
    assert result["results"][8]["matched"] is False
    assert "private" not in path.read_text()
    assert asyncio.run(runner.compare(8, path)) == result
    assert len(calls) == 16
    output = tmp_path / "public.json"
    runner.export_summary(path, output)
    assert json.loads(output.read_text())["per_case"][0]["failure"] == "invalid_report"


def test_public_export_excludes_private_reports_and_errors(runner, tmp_path, monkeypatch):
    path = tmp_path / "comparison.json"
    output = tmp_path / "public.json"
    monkeypatch.setattr(runner, "run", abstain)
    data = asyncio.run(runner.compare(1, path))
    data["config"]["private_host"] = "secret-host"
    data["results"][0]["report"]["diagnosis"]["cause"] = "private-incident-detail"
    data["failures"].append({"error": "private-provider-body"})
    path.write_text(json.dumps(data))
    runner.export_summary(path, output)
    text = output.read_text()
    public = json.loads(text)
    assert public["completed_pairs"] == 1
    assert public["summary"]["single"]["completed"] == 1
    assert public["attempts"]["failed_in_current_protocol"] == 1
    assert "private" not in text and "secret" not in text
    assert "report" not in public["per_case"][0]
    with pytest.raises(ValueError, match="separate file"):
        runner.export_summary(path, path)
    assert json.loads(path.read_text()) == data


@pytest.mark.parametrize("setting", ["OPENAI_MODEL", "PINECONE_NAMESPACE"])
def test_reject_changed_inputs(runner, tmp_path, monkeypatch, setting):
    path = tmp_path / "comparison.json"
    monkeypatch.setattr(runner, "run", abstain)
    asyncio.run(runner.compare(1, path))
    monkeypatch.setenv(setting, "different")
    with pytest.raises(ValueError, match="Inputs changed"):
        asyncio.run(runner.compare(2, path))


def test_empty_pinecone_stops_before_openai(runner, tmp_path, monkeypatch):
    async def skip_wait(seconds):
        pass

    monkeypatch.setattr(asyncio, "sleep", skip_wait)
    monkeypatch.setattr(runner.Knowledge, "search", lambda *args, **kwargs: [])
    monkeypatch.setattr(runner, "run", lambda *args, **kwargs: pytest.fail("Model call"))
    with pytest.raises(RuntimeError, match="no payment runbook"):
        asyncio.run(runner.compare(1, tmp_path / "comparison.json"))


def test_gemini_checkpoint_cannot_mix_openai_results(runner, tmp_path, monkeypatch):
    path = tmp_path / "gemini.json"
    monkeypatch.setenv("GEMINI_API_KEY", "example-gemini-secret")
    monkeypatch.setenv("GEMINI_REQUEST_INTERVAL", "0")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    async def gemini_report(*args, **kwargs):
        assert kwargs["provider"] == "gemini"
        assert kwargs["model"] == "gemini-3.1-flash-lite"
        return await abstain(*args, **{**kwargs, "provider": "openai"})

    monkeypatch.setattr(runner, "run", gemini_report)
    result = asyncio.run(runner.compare(1, path, provider="gemini"))
    assert result["config"]["provider"] == "gemini"
    assert result["completed_pairs"] == 1
    assert "secret" not in path.read_text()
    with pytest.raises(ValueError, match="Inputs changed"):
        asyncio.run(runner.compare(1, path, provider="openai"))
