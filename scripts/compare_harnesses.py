"""Compare Gemini harnesses on the same held-out synthetic incidents.

Inspect with --status first. --limit N runs up to N cases (four arms each),
including earlier checkpointed outcomes. A confirmation is an operator assertion,
not a billing-tier check. Never run live against a billing-enabled project.
"""

import argparse
import asyncio
import fcntl
import hashlib
import json
import logging
import os
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from statistics import median

from compare_agents import verify_retrieval

from incident_investigator.agents import GEMINI_MODEL, gemini_interval
from incident_investigator.agents.roles import INSTRUCTIONS, SPECIALISTS, lead
from incident_investigator.benchmark import score
from incident_investigator.engine import InvalidReportError, run
from incident_investigator.knowledge import Knowledge, passages
from incident_investigator.models import Snapshot

DATASET = Path("benchmarks/heldout")
OUTPUT = Path(".investigator/harness-comparison-gemini.json")
HARNESSES = ("openai-agents", "antigravity")
MODES = ("single", "multi")
ARMS = len(MODES) * len(HARNESSES)


def failure_kind(exc):
    # The investigation boundary keeps only exception class names. Keep even
    # this smaller allowlist here so SDK messages cannot enter a checkpoint.
    for kind in (
        "DailyRateLimitError",
        "MinuteRateLimitError",
        "RateLimitError",
        "AuthenticationError",
        "BadRequestError",
        "ReadTimeout",
        "ConnectTimeout",
        "APITimeoutError",
        "APIConnectionError",
        "KeyError",
        "AntigravityExecutionError",
        "AntigravityConnectionError",
        "AntigravityValidationError",
        "ToolExecutionError",
        "ModelBehaviorError",
        "PermissionDeniedError",
        "UnprocessableEntityError",
        "NotFoundError",
        "APIStatusError",
        "IndexError",
        "AttributeError",
        "InternalServerError",
    ):
        if kind in str(exc):
            return kind
    return type(exc).__name__


def schedule(labels):
    """Rotate both mode and harness order. Every arm occupies each slot once per four cases."""
    for i, case in enumerate(labels):
        for mode in reversed(MODES) if i % 2 else MODES:
            reverse = (i // 2 + (mode == "multi")) % 2
            for harness in reversed(HARNESSES) if reverse else HARNESSES:
                yield {"file": case["file"], "mode": mode, "harness": harness}


def experiment(knowledge):
    """Bind the whole experiment to the checkpoint, including unattempted cases."""
    labels = json.loads((DATASET / "incidents.json").read_text())
    snapshots = {
        c["file"]: Snapshot.model_validate_json((DATASET / "snapshots" / c["file"]).read_bytes())
        for c in labels
    }
    if len(snapshots) != len(labels):
        raise ValueError("Repeated case in manifest.")
    inputs = [
        knowledge.remote.identity,
        INSTRUCTIONS,
        [(r.name, r.task, r.tools, r.turns) for r in (*SPECIALISTS, lead(False), lead(True))],
        [doc["id"] for doc in passages(knowledge.docs)],
        labels,
        [s.model_dump(mode="json") for s in snapshots.values()],
    ]
    config = {
        "provider": "gemini",
        "model": GEMINI_MODEL,
        "retrieval": "pinecone",
        "variant": "hybrid",
        "request_interval": gemini_interval(),
        "inputs_sha256": hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest(),
        "sdk_versions": {pkg: version(pkg) for pkg in ("openai-agents", "google-antigravity")},
        "protocol": "four-arms-v1",
    }
    return labels, snapshots, config


def save(path, data):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    pending.replace(path)


def outcome(report, label):
    """Store only the scores and numeric counters, even in the local checkpoint."""
    if report is None:
        return {"matched": False, "invalid": True, "signal_hit": False}
    stats = report.stats
    return {
        **score(report.diagnosis, label),
        "invalid": False,
        "duration_ms": stats["duration_ms"],
        "tool_calls": len(stats["calls"]),
        "failed_tool_calls": sum(call["ms"] is None for call in stats["calls"]),
        **{k: stats.get(k) for k in ("requests", "input_tokens", "output_tokens")},
    }


def usage(rows):
    # Compare costs only when both harnesses returned a valid report for this case.
    def total(field):
        values = [row[field] for row in rows]
        return sum(values) if values and None not in values else None

    inputs, outputs = total("input_tokens"), total("output_tokens")
    return {
        "model_requests": total("requests"),
        "input_tokens": inputs,
        "output_tokens": outputs,
        "total_tokens": None if None in (inputs, outputs) else inputs + outputs,
        "tool_calls": total("tool_calls"),
        "failed_tool_calls": total("failed_tool_calls"),
        "median_ms": median(r["duration_ms"] for r in rows) if rows else None,
    }


def paired(rows):
    """A pair is the same case and mode across both harnesses, even when one is rejected."""
    by_file = {}
    for row in rows:
        by_file.setdefault(row["file"], {})[row["harness"]] = row
    pairs = [p for p in by_file.values() if all(h in p for h in HARNESSES)]
    valid = [p for p in pairs if not any(r["invalid"] for r in p.values())]
    result = {"paired_cases": len(pairs), "valid_pairs_for_usage": len(valid)}
    # Equal scores can hide different mistakes. Keep the head-to-head counts
    # without exporting individual reports or evidence.
    outcomes = {"both_correct": 0, "both_missed": 0, "only_openai_agents": 0, "only_antigravity": 0}
    for pair in pairs:
        agents = pair["openai-agents"]["matched"]
        antigravity = pair["antigravity"]["matched"]
        if agents == antigravity:
            outcomes["both_correct" if agents else "both_missed"] += 1
        else:
            outcomes["only_openai_agents" if agents else "only_antigravity"] += 1
    result["paired_outcomes"] = outcomes
    for harness in HARNESSES:
        group = [p[harness] for p in pairs]
        result[harness] = {
            "service_and_status_matches": sum(r["matched"] for r in group),
            "invalid_reports": sum(r["invalid"] for r in group),
            "fault_cases": sum(r["fault"] for r in group),
            "keyword_hits": sum(r.get("keyword_hit", False) for r in group),
            "signal_hits": sum(r.get("signal_hit", False) for r in group),
            "correct_abstentions": sum(r["matched"] for r in group if not r["fault"]),
            "usage": usage([p[harness] for p in valid]),
        }
    return result


def aggregate(data):
    rows = data["results"]
    return {
        "kind": "live_model_calls_on_heldout_synthetic_incidents",
        "config": {
            key: data["config"][key]
            for key in (
                "provider",
                "model",
                "retrieval",
                "variant",
                "request_interval",
                "inputs_sha256",
                "sdk_versions",
                "protocol",
            )
        },
        "status": "complete" if len(rows) == data["cases"] * ARMS else "partial",
        "cases": data["cases"],
        "completed_cases": len(rows) // ARMS,
        "recorded_arms": len(rows),
        "interrupted_or_failed_attempts": len(data["failures"]),
        "by_mode": {m: paired([r for r in rows if r["mode"] == m]) for m in MODES},
        "limitations": [
            "Each mode counts only complete pairs. Invalid reports count as misses.",
            "Usage excludes failures and pairs with any invalid report. Missing metrics are null.",
            "Latency includes model request pacing. Token counts are not billing totals.",
        ],
    }


async def compare(limit, path=OUTPUT, *, confirm_free_tier=False, retry_unfinished=False):
    if not confirm_free_tier:
        raise ValueError("Verify the key is on a free project before --confirm-free-tier.")
    if not os.getenv("GEMINI_API_KEY", "").strip():
        raise ValueError("Set GEMINI_API_KEY.")
    if os.getenv("GEMINI_MODEL", GEMINI_MODEL).strip() != GEMINI_MODEL:
        raise ValueError(f"The benchmark requires GEMINI_MODEL={GEMINI_MODEL}.")
    knowledge = Knowledge(Path("examples/runbooks"), Path(".investigator/pinecone.db"), "pinecone")
    labels, snapshots, config = experiment(knowledge)
    if not 1 <= limit <= len(labels):
        raise ValueError(f"Choose a limit between 1 and {len(labels)}.")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Lock the sidecar, since the checkpoint inode changes on every atomic write.
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another worker is already running this comparison.") from None
        data = {"config": config, "cases": len(labels), "results": [], "failures": []}
        if path.exists():
            data = json.loads(path.read_text())
            if data["config"] != config or data["cases"] != len(labels):
                raise ValueError("Inputs changed. Preserve the existing checkpoint separately.")
        rows = data["results"]
        plan = list(schedule(labels))
        if len(rows) > len(plan) or any(
            {key: row[key] for key in arm} != arm
            for row, arm in zip(rows, plan[: len(rows)], strict=True)
        ):
            raise ValueError("Checkpoint is out of order.")
        if len(rows) >= ARMS * limit:
            return data
        if data.get("in_progress"):
            if not retry_unfinished:
                raise ValueError("Check --status and usage before --retry-unfinished.")
            data["failures"].append({**data.pop("in_progress"), "error": "Interrupted"})
        save(path, data)
        knowledge.index()
        await verify_retrieval(knowledge)
        cases = {c["file"]: c for c in labels}
        for arm in plan[len(rows) : ARMS * limit]:
            if rows or data["failures"]:
                await asyncio.sleep(config["request_interval"])
            data["in_progress"] = arm
            save(path, data)
            name = arm["file"]
            print(name, arm["mode"], arm["harness"], flush=True)
            try:
                report = await run(
                    snapshots[name],
                    knowledge,
                    provider="gemini",
                    model=GEMINI_MODEL,
                    variant="hybrid",
                    harness=arm["harness"],
                    mode=arm["mode"],
                )
            except InvalidReportError:
                report = None
            except Exception as exc:
                kind = failure_kind(exc)
                data["failures"].append({**arm, "error": kind})
                data.pop("in_progress")
                save(path, data)
                raise RuntimeError(f"Stopped on {kind}. Check --status.") from None
            label = cases[name]
            rows.append({**arm, "fault": label["status"] == "likely", **outcome(report, label)})
            data.pop("in_progress")
            save(path, data)
    return data


def status(path=OUTPUT, public_out=None):
    if not path.exists():
        print("No harness comparison checkpoint yet.")
        return
    data = json.loads(path.read_text())
    result = aggregate(data)
    print(json.dumps(result, indent=2))
    if data.get("in_progress"):
        print("Pending arm:", data["in_progress"])
    if data["failures"]:
        print("Latest interruption or provider failure:", data["failures"][-1])
    if public_out:
        if public_out.resolve() == path.resolve():
            raise ValueError("Choose a separate output for the summary.")
        public_out.parent.mkdir(parents=True, exist_ok=True)
        save(public_out, result)


if __name__ == "__main__":
    # Provider SDK debug logs can include raw prompts and HTTP payloads.
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--limit", type=int, help="Total cases to finish, including saved cases")
    scope.add_argument("--status", action="store_true", help="Read local progress only")
    parser.add_argument("--public-out", type=Path, help="Write matched aggregate results")
    parser.add_argument("--confirm-free-tier", action="store_true", help="Confirm your free tier")
    parser.add_argument("--retry-unfinished", action="store_true", help="Retry interrupted request")
    args = parser.parse_args()
    try:
        if not args.status:
            asyncio.run(
                compare(
                    args.limit,
                    confirm_free_tier=args.confirm_free_tier,
                    retry_unfinished=args.retry_unfinished,
                )
            )
        status(public_out=args.public_out)
    except PackageNotFoundError:
        raise SystemExit("Install both OpenAI Agents and google-antigravity first.") from None
    except (ValueError, OSError, RuntimeError) as error:
        raise SystemExit(str(error)) from None
