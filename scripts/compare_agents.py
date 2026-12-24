"""Run a billable pilot from the repo root, then resume with --limit 8.

uv run --env-file .env python scripts/compare_agents.py --limit 1
"""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from statistics import median

from incident_investigator.agents import GEMINI_MODEL, gemini_interval
from incident_investigator.agents.roles import INSTRUCTIONS, SPECIALISTS, lead
from incident_investigator.benchmark import score
from incident_investigator.engine import InvalidReportError, run
from incident_investigator.knowledge import Knowledge, passages
from incident_investigator.models import Snapshot

MODES = ("single", "multi")
OUTPUT = Path(".investigator/agent-comparison.json")
DEFAULT_MODEL = "gpt-5.4-mini-2026-03-17"


def summary(rows):
    """Report denominators for each mode, including a half-finished pair."""
    stats = [row["report"]["stats"] for row in rows if row.get("report")]
    inputs = sum(s["input_tokens"] for s in stats)
    outputs = sum(s["output_tokens"] for s in stats)
    return {
        "evaluated": len(rows),
        "completed": len(stats),
        "invalid_reports": sum(row.get("failure") == "invalid_report" for row in rows),
        "service_and_status_matches": sum(row["matched"] for row in rows),
        "fault_cases": sum("signal_hit" in row for row in rows),
        "correct_abstentions": sum(row["matched"] for row in rows if "signal_hit" not in row),
        "signal_hits": sum(row.get("signal_hit", False) for row in rows),
        "input_tokens": inputs,
        "output_tokens": outputs,
        "total_tokens": inputs + outputs,
        "tool_calls": sum(len(s["calls"]) for s in stats),
        "failed_tool_calls": sum(call["ms"] is None for s in stats for call in s["calls"]),
        "model_requests": sum(s["requests"] for s in stats),
        "median_ms": median(s["duration_ms"] for s in stats) if stats else None,
    }


def save(path, data):
    rows = data["results"]
    data["summary"] = {m: summary([r for r in rows if r["mode"] == m]) for m in MODES}
    data["completed_pairs"] = len(rows) // 2
    data["status"] = "complete" if len(rows) == 2 * data["cases"] else "partial"
    data["evaluation_protocol"] = "invalid-reports-count-as-misses-v1"
    # Replace atomically so an interruption cannot corrupt the previous checkpoint.
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    pending.replace(path)


def rejected(case, mode):
    """An invalid model output is a measured miss, never a successful abstention."""
    row = {
        "file": case["file"],
        "mode": mode,
        "matched": False,
        "keyword_hit": False,
        "failure": "invalid_report",
        "report": None,
    }
    if case.get("service") is not None:
        row["signal_hit"] = False
    return row


async def verify_retrieval(knowledge):
    # Hybrid could return local BM25 hits even if the remote index is still empty.
    # Require a service-filtered remote hit before spending any OpenAI tokens.
    for attempt in range(6):
        if knowledge.search("connection pool", "payment", variant="vector"):
            return
        if attempt < 5:
            await asyncio.sleep(2)
    raise RuntimeError("Pinecone returned no payment runbook. Check indexing before retrying.")


async def compare(limit, path=OUTPUT, *, retry_unfinished=False, provider="openai"):
    if provider not in {"openai", "gemini"}:
        raise ValueError("Choose openai or gemini.")
    prefix = provider.upper()
    model = os.getenv(f"{prefix}_MODEL", "").strip() or (
        GEMINI_MODEL if provider == "gemini" else DEFAULT_MODEL
    )
    if not os.getenv(f"{prefix}_API_KEY", "").strip():
        raise ValueError(f"Set {prefix}_API_KEY before running the comparison.")
    knowledge = Knowledge(Path("examples/runbooks"), Path(".investigator/pinecone.db"), "pinecone")
    labels = json.loads(Path("benchmarks/incidents.json").read_text())
    if not 1 <= limit <= len(labels):
        raise ValueError(f"Choose a limit between 1 and {len(labels)}.")
    snapshots = {
        case["file"]: Snapshot.model_validate_json(
            (Path("examples/incidents") / case["file"]).read_bytes()
        )
        for case in labels
    }
    # Fingerprint the full experiment, so the pilot can be reused only with matching inputs.
    inputs = [
        knowledge.remote.identity,
        INSTRUCTIONS,
        [(r.name, r.task, r.tools, r.turns) for r in (*SPECIALISTS, lead(False), lead(True))],
        [doc["id"] for doc in passages(knowledge.docs)],
        labels,
        [s.model_dump(mode="json") for s in snapshots.values()],
    ]
    config = {
        "model": model,
        "retrieval": knowledge.mode,
        "variant": "hybrid",
        "inputs_sha256": hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest(),
    }
    if provider == "gemini":
        # Keep the historical OpenAI checkpoint readable; never mix providers.
        config.update(
            provider=provider,
            request_interval=gemini_interval(),
            output_protocol="terminal-tool-v2",
        )
    data = {"config": config, "cases": len(labels), "results": [], "failures": []}
    if path.exists():
        data = json.loads(path.read_text())
        if data["config"] != config:
            raise ValueError(
                "Inputs changed. Move the existing comparison file before starting over."
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = data["results"]
    # Alternate the first mode across incidents to spread out warm-up effects.
    schedule = [
        (case, mode)
        for i, case in enumerate(labels)
        for mode in (MODES if i % 2 == 0 else reversed(MODES))
    ]
    expected = [(case["file"], mode) for case, mode in schedule[: len(rows)]]
    if [(row["file"], row["mode"]) for row in rows] != expected:
        raise ValueError("Saved results do not follow the expected case order.")
    if len(rows) >= 2 * limit:
        return data
    # A crash may leave a billable request with no returned usage or report.
    if data.get("in_progress") and not retry_unfinished:
        raise ValueError(
            "Unfinished request. Check --status and provider usage before --retry-unfinished."
        )

    save(path, data)
    knowledge.index()
    await verify_retrieval(knowledge)
    for case, mode in schedule[len(rows) : 2 * limit]:
        name = case["file"]
        if provider == "gemini" and rows:
            # The per-investigation HTTP pacer starts fresh for each saved arm.
            await asyncio.sleep(gemini_interval())
        data["in_progress"] = {"file": name, "mode": mode}
        save(path, data)
        print(f"{name} {mode}", flush=True)
        try:
            report = await run(
                snapshots[name],
                knowledge,
                provider=provider,
                mode=mode,
                model=model,
                variant=config["variant"],
            )
        except InvalidReportError as exc:
            # Keep evaluating after a rejected report. Provider/transport failures
            # below still stop, because they do not measure a model's diagnosis.
            data["failures"].append({"file": name, "mode": mode, "error": type(exc).__name__})
            data.pop("in_progress")
            rows.append(rejected(case, mode))
            save(path, data)
            print(f"{name} {mode}: invalid report counted as a miss", flush=True)
            continue
        except Exception as exc:
            # Preserve the failure without writing provider errors or private data.
            data["failures"].append({"file": name, "mode": mode, "error": type(exc).__name__})
            data.pop("in_progress")
            save(path, data)
            raise
        data.pop("in_progress")
        rows.append(
            {
                "file": name,
                "mode": mode,
                **score(report.diagnosis, case),
                "report": report.model_dump(mode="json"),
            }
        )
        save(path, data)
    return data


def status(path=OUTPUT):
    """Read the checkpoint without indexing, contacting a provider or showing evidence."""
    if not path.exists():
        print("No agent comparison checkpoint yet.")
        return
    result = json.loads(path.read_text())
    print(f"{result['status']} • {result['completed_pairs']}/{result['cases']} pairs • {path}")
    print(json.dumps(result["summary"], indent=2))
    if result.get("in_progress"):
        print("Unfinished run, check provider usage before resuming:", result["in_progress"])
    if result["failures"]:
        print("Previous failed attempts:", len(result["failures"]), result["failures"][-1])


def export_summary(path, output):
    """Publish aggregate measurements, never reports, evidence or provider errors."""
    if path.resolve() == output.resolve():
        raise ValueError("Export to a separate file to preserve the private checkpoint.")
    data = json.loads(path.read_text())
    keys = (
        "model",
        "retrieval",
        "variant",
        "inputs_sha256",
        "provider",
        "request_interval",
        "output_protocol",
    )
    public = {
        "kind": "live_model_calls_on_synthetic_development_incidents",
        "evaluation_protocol": data.get("evaluation_protocol"),
        "config": {key: data["config"][key] for key in keys if key in data["config"]},
        "status": data["status"],
        "completed_pairs": data["completed_pairs"],
        "cases": data["cases"],
        "summary": data["summary"],
        "attempts": {"failed_in_current_protocol": len(data["failures"])},
        "per_case": [
            {
                key: row[key]
                for key in ("file", "mode", "matched", "keyword_hit", "signal_hit", "failure")
                if key in row
            }
            for row in data["results"]
        ],
        "limitations": [
            "Development set; no held-out evidence or repeated-run confidence intervals.",
            f"Elapsed time includes {data['config'].get('request_interval', 0):g}-second request pacing.",
            "Usage covers completed reports only, excluding failed attempts and prior protocol experiments.",
            "Invalid reports count as misses in the evaluated denominator; complete means all scheduled arms have an outcome.",
            "Matching service/status and one signal does not establish causal correctness or safe remediation.",
        ],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(public, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--limit", type=int, help="Total pairs to complete, including saved runs")
    scope.add_argument("--status", action="store_true", help="Only inspect the local checkpoint")
    parser.add_argument(
        "--retry-unfinished",
        action="store_true",
        help="Retry an interrupted run that may already have incurred charges",
    )
    parser.add_argument("--provider", choices=["openai", "gemini"], default="openai")
    parser.add_argument(
        "--public-out", type=Path, help="Export aggregate results without evidence or reports"
    )
    args = parser.parse_args()
    path = (
        Path(".investigator/agent-comparison-gemini.json") if args.provider == "gemini" else OUTPUT
    )
    try:
        if not args.status:
            asyncio.run(
                compare(
                    args.limit, path, retry_unfinished=args.retry_unfinished, provider=args.provider
                )
            )
        status(path)
        if args.public_out:
            export_summary(path, args.public_out)
    except (ValueError, OSError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
