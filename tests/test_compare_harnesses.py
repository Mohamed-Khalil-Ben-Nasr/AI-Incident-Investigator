"""Only scripted fixtures. No API calls, provider credentials or remote indexes."""

import asyncio
import json
from pathlib import Path
from shutil import copyfile

import pytest

from incident_investigator.models import Diagnosis, Report


@pytest.fixture
def runner(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import compare_harnesses as runner

    monkeypatch.setenv("GEMINI_API_KEY", "secret-gemini")
    monkeypatch.setenv("GEMINI_REQUEST_INTERVAL", "0")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setenv("PINECONE_API_KEY", "secret-pinecone")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "test.svc.pinecone.io")
    monkeypatch.setattr(runner, "version", lambda package: "1.0")
    monkeypatch.setattr(runner.Knowledge, "index", lambda self: None)
    monkeypatch.setattr(runner.Knowledge, "search", lambda *args, **kwargs: [{"id": "hit"}])
    monkeypatch.setattr(runner, "run", abstain)
    # Use small fixtures independent of the live experiment.
    labels = json.loads(Path("benchmarks/incidents.json").read_text())[2:6]
    (tmp_path / "incidents.json").write_text(json.dumps(labels))
    (tmp_path / "snapshots").mkdir()
    for row in labels:
        copyfile(Path("examples/incidents") / row["file"], tmp_path / "snapshots" / row["file"])
    monkeypatch.setattr(runner, "DATASET", tmp_path)
    return runner


async def abstain(snapshot, knowledge, *, provider, mode, model, harness, variant):
    assert (provider, model) == ("gemini", "gemini-3.1-flash-lite")
    assert (knowledge.mode, variant) == ("pinecone", "hybrid")
    assert mode in ("single", "multi") and harness in ("openai-agents", "antigravity")
    return Report(
        incident=snapshot.incident,
        diagnosis=Diagnosis(
            status="inconclusive",
            service=None,
            cause="private",
            evidence_ids=[],
            alternatives=[],
            next_steps=["Check logs."],
        ),
        evidence=[],
        stats={
            "requests": 2,
            "input_tokens": 10,
            "output_tokens": 2 if harness == "openai-agents" else None,
            "calls": [{"ms": 1}],
            "duration_ms": 23,
        },
    )


def test_balanced_order_pacing_and_private_export(runner, tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    pauses = []

    async def sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setenv("GEMINI_REQUEST_INTERVAL", "15")
    monkeypatch.setattr(asyncio, "sleep", sleep)
    data = asyncio.run(runner.compare(4, path, confirm_free_tier=True))
    order = [(r["mode"], r["harness"]) for r in data["results"]]
    assert order[:2] == [("single", "openai-agents"), ("single", "antigravity")]
    assert all(len(set(order[i::4])) == 4 for i in range(4))
    assert pauses == [15] * 15
    assert "private" not in path.read_text() and "secret" not in path.read_text()
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("PINECONE_API_KEY")
    data["config"]["private_host"] = "secret-host"
    data["failures"].append({"error": "private-error"})
    path.write_text(json.dumps(data))
    output = tmp_path / "aggregate.json"
    runner.status(path, output)
    assert "private" not in output.read_text() and "secret" not in output.read_text()
    public = json.loads(output.read_text())
    assert public["status"] == "complete" and public["completed_cases"] == 4
    assert "results" not in public
    for summary in public["by_mode"].values():
        assert summary["paired_cases"] == summary["valid_pairs_for_usage"] == 4
        assert summary["paired_outcomes"] == {
            "both_correct": 2,
            "both_missed": 2,
            "only_openai_agents": 0,
            "only_antigravity": 0,
        }
        assert summary["antigravity"]["correct_abstentions"] == 2
        assert summary["openai-agents"]["usage"]["total_tokens"] == 48
        assert summary["antigravity"]["usage"]["total_tokens"] is None
        assert summary["antigravity"]["usage"]["model_requests"] == 8
    with pytest.raises(ValueError, match="separate"):
        runner.status(path, path)


def test_stop_mid_pair_and_resume_without_repeating_rejections(runner, tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    calls = []

    async def scripted(*args, **kwargs):
        calls.append(kwargs["harness"])
        if len(calls) == 1:
            raise runner.InvalidReportError("private rejected report")
        if len(calls) == 4:
            raise RuntimeError("private quota error")
        return await abstain(*args, **kwargs)

    monkeypatch.setattr(runner, "run", scripted)
    with pytest.raises(RuntimeError, match="Stopped"):
        asyncio.run(runner.compare(1, path, confirm_free_tier=True))
    assert "private" not in path.read_text()
    partial = runner.aggregate(json.loads(path.read_text()))
    assert partial["completed_cases"] == 0 and partial["recorded_arms"] == 3
    assert partial["by_mode"]["multi"]["paired_cases"] == 0
    single = partial["by_mode"]["single"]
    assert single["paired_cases"] == 1 and single["valid_pairs_for_usage"] == 0
    assert single["openai-agents"]["invalid_reports"] == 1
    assert single["openai-agents"]["service_and_status_matches"] == 0
    assert single["antigravity"]["usage"]["model_requests"] is None
    pilot = asyncio.run(runner.compare(1, path, confirm_free_tier=True))
    assert calls == [
        "openai-agents",
        "antigravity",
        "antigravity",
        "openai-agents",
        "openai-agents",
    ]
    assert runner.aggregate(pilot)["completed_cases"] == 1
    assert asyncio.run(runner.compare(1, path, confirm_free_tier=True)) == pilot
    full = asyncio.run(runner.compare(4, path, confirm_free_tier=True))
    assert len(calls) == 17 and runner.aggregate(full)["status"] == "complete"


def test_confirmation_and_explicit_retry_after_interrupt(runner, tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"

    async def interrupt(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(runner, "run", interrupt)
    with pytest.raises(ValueError, match="--confirm-free-tier"):
        asyncio.run(runner.compare(1, path))
    assert not path.exists()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(runner.compare(1, path, confirm_free_tier=True))
    monkeypatch.setattr(runner, "run", abstain)
    with pytest.raises(ValueError, match="--retry-unfinished"):
        asyncio.run(runner.compare(1, path, confirm_free_tier=True))
    data = asyncio.run(runner.compare(1, path, confirm_free_tier=True, retry_unfinished=True))
    assert data["failures"][0]["error"] == "Interrupted"


def test_refuse_model_or_dataset_drift(runner, tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    asyncio.run(runner.compare(1, path, confirm_free_tier=True))
    monkeypatch.setenv("GEMINI_MODEL", "other-model")
    with pytest.raises(ValueError, match="GEMINI_MODEL"):
        asyncio.run(runner.compare(2, path, confirm_free_tier=True))
    monkeypatch.delenv("GEMINI_MODEL")
    labels = tmp_path / "incidents.json"
    labels.write_text(json.dumps(json.loads(labels.read_text())[:-1]))
    with pytest.raises(ValueError, match="Inputs changed"):
        asyncio.run(runner.compare(2, path, confirm_free_tier=True))


def test_equal_scores_can_hide_different_mistakes(runner):
    rows = []
    for filename, winner in [("a", "openai-agents"), ("b", "antigravity")]:
        for harness in runner.HARNESSES:
            rows.append(
                dict(
                    file=filename,
                    harness=harness,
                    matched=harness == winner,
                    invalid=harness != winner,
                    fault=True,
                )
            )
    result = runner.paired(rows)
    assert result["paired_outcomes"] == {
        "both_correct": 0,
        "both_missed": 0,
        "only_openai_agents": 1,
        "only_antigravity": 1,
    }
    assert result["valid_pairs_for_usage"] == 0
