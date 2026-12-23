"""Replay identical cases with different investigators. Labels stay outside the tools."""

import json
from pathlib import Path
from statistics import median

from .engine import run
from .knowledge import Knowledge
from .models import Diagnosis, Snapshot


def score(diagnosis: Diagnosis, label: dict) -> dict:
    matched = diagnosis.service == label["service"] and diagnosis.status == label["status"]
    scores = {"matched": matched}
    if label["status"] == "likely":
        # Matching a term is a weak proxy for identifying the mechanism.
        scores["keyword_hit"] = any(w in diagnosis.cause.casefold() for w in label["keywords"])
        scores["signal_hit"] = bool(set(diagnosis.evidence_ids).intersection(label["signals"]))
    return scores


async def benchmark(cases: Path, snapshots: Path, knowledge: Knowledge, config: dict) -> dict:
    labels = json.loads(cases.read_text())
    if not labels:
        raise ValueError("At least one test case is required.")
    results = []
    times = []
    for label in labels:
        snapshot = Snapshot.model_validate_json((snapshots / label["file"]).read_bytes())
        row = {"file": label["file"]}
        results.append(row)
        try:
            report = await run(snapshot, knowledge, **config)
        except (ValueError, RuntimeError, OSError) as exc:
            row["error"] = type(exc).__name__
            continue
        row.update(score(report.diagnosis, label))
        row["report"] = report.model_dump(mode="json")
        times.append(report.stats["duration_ms"])

    completed = [r["report"] for r in results if "report" in r]
    return {
        "cases": len(labels),
        "failed_runs": len(labels) - len(completed),
        "service_and_status_matches": sum(r.get("matched", False) for r in results),
        "fault_cases": sum(label["status"] == "likely" for label in labels),
        "keyword_hits": sum(r.get("keyword_hit", False) for r in results),
        "signal_hits": sum(r.get("signal_hit", False) for r in results),
        "median_ms": round(median(times), 3) if times else None,
        "tool_calls": sum(len(r["stats"]["calls"]) for r in completed),
        "input_tokens": sum(r["stats"].get("input_tokens", 0) for r in completed),
        "output_tokens": sum(r["stats"].get("output_tokens", 0) for r in completed),
        "results": results,
    }
