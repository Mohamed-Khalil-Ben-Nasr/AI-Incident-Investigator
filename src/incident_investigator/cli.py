"""Command line entry points. Run from the repository root for the sample paths."""

import argparse
import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from .engine import run
from .knowledge import DEFAULTS, VARIANTS, Knowledge, evaluate
from .models import Incident, Snapshot
from .tools import Journal, Tools


def parser():
    root = argparse.ArgumentParser(prog="investigator", description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Open the local-only investigation API and dashboard")
    serve.add_argument("--port", type=int, default=8000)
    setup = commands.add_parser(
        "setup-pinecone", help="Check a dedicated runbook index and report its host"
    )
    setup.add_argument("--name", default="ai-incident-runbooks")
    setup.add_argument("--create", action="store_true", help="Create an on-demand index if missing")
    setup.add_argument("--out", type=Path)
    capture = commands.add_parser(
        "capture", help="Freeze observations from the configured backends"
    )
    for key in ["start", "end"]:
        capture.add_argument("--" + key, type=datetime.fromisoformat, required=True)
    capture.add_argument("--service", required=True)
    capture.add_argument("--symptom", required=True)
    capture.add_argument("--out", type=Path, required=True)

    for name, description in {
        "index": "Synchronize the Markdown corpus",
        "search": "Find runbook passages",
        "evaluate-retrieval": "Compare four ranking strategies",
        "run": "Investigate one snapshot",
        "benchmark": "Replay the labeled test suite",
        "mcp": "Serve a frozen incident to an MCP client over stdio",
    }.items():
        cmd = commands.add_parser(name, help=description)
        cmd.add_argument("--docs", type=Path, default=Path("examples/runbooks"))
        cmd.add_argument("--db", type=Path, help="Defaults to .investigator/<retrieval>.db")
        cmd.add_argument("--retrieval", choices=DEFAULTS, default="local")
        if name != "mcp":
            cmd.add_argument("--out", type=Path, help="Save JSON here instead of printing it")
        if name not in {"index", "evaluate-retrieval"}:
            cmd.add_argument("--variant", choices=VARIANTS)
        if name == "search":
            cmd.add_argument("query")
            cmd.add_argument("--service")
        if name == "evaluate-retrieval":
            cmd.add_argument("--cases", type=Path, default=Path("benchmarks/retrieval.json"))
        if name in {"run", "mcp"}:
            cmd.add_argument("snapshot", type=Path)
        if name == "mcp":
            cmd.add_argument("--namespace", help="Isolated Pinecone namespace for this job")
            cmd.add_argument("--journal", type=Path, help=argparse.SUPPRESS)
        if name == "benchmark":
            cmd.add_argument("--cases", type=Path, default=Path("benchmarks/incidents.json"))
            cmd.add_argument("--snapshots", type=Path, default=Path("examples/incidents"))
        if name in {"run", "benchmark"}:
            cmd.add_argument(
                "--provider", choices=["local", "openai", "gemini", "codex"], default="local"
            )
            cmd.add_argument(
                "--model",
                help="Model ID; defaults to OPENAI_MODEL or GEMINI_MODEL for the selected API",
            )
            cmd.add_argument("--mode", choices=["rules", "fixed", "single", "multi"])
            cmd.add_argument(
                "--harness",
                choices=["openai-agents", "antigravity"],
                default="openai-agents",
                help="Agent loop for single or multi mode. Antigravity requires Gemini.",
            )
            cmd.add_argument(
                "--trace", type=Path, help="Write local OpenTelemetry spans as JSON lines"
            )
    return root


def execute(args):
    if args.command == "setup-pinecone":
        from .knowledge.provision import provision

        return provision(args.name, create=args.create)
    if args.command == "serve":
        import uvicorn

        uvicorn.run("incident_investigator.api:app", host="127.0.0.1", port=args.port)
        return
    if args.command == "capture":
        from .telemetry import capture

        incident = Incident(
            service=args.service, symptom=args.symptom, start=args.start, end=args.end
        )
        observations = capture(incident.start, incident.end, incident.service)
        return Snapshot(incident=incident, observations=observations).model_dump(
            mode="json", exclude_none=True
        )

    db = args.db or Path(".investigator") / f"{args.retrieval}.db"
    knowledge = Knowledge(args.docs, db, args.retrieval, namespace=getattr(args, "namespace", None))
    if args.command == "mcp":
        snapshot = Snapshot.model_validate_json(args.snapshot.read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            # Child processes share a prebuilt index. Standalone MCP builds its own.
            if not args.journal:
                knowledge.index()
            journal = Journal(args.journal or Path(tmp) / "calls.db")
            Tools(snapshot, knowledge, journal, args.variant).serve()
        return
    indexed = knowledge.index()
    if args.command == "index":
        return indexed
    if args.command == "search":
        return knowledge.search(args.query, args.service, variant=args.variant)
    if args.command == "evaluate-retrieval":
        return evaluate(knowledge, args.cases)

    from .agents import GEMINI_MODEL

    default_model = {
        "openai": os.getenv("OPENAI_MODEL", ""),
        "gemini": os.getenv("GEMINI_MODEL", "").strip() or GEMINI_MODEL,
    }.get(args.provider, "")
    model = args.model or default_model
    config = dict(
        provider=args.provider,
        model=model,
        mode=args.mode,
        variant=args.variant,
        harness=args.harness,
    )
    if args.trace:
        from .tracing import enable

        enable(args.trace)
    if args.command == "benchmark":
        from .benchmark import benchmark

        return asyncio.run(benchmark(args.cases, args.snapshots, knowledge, config))
    snapshot = Snapshot.model_validate_json(args.snapshot.read_bytes())
    report = asyncio.run(run(snapshot, knowledge, **config))
    return report.model_dump(mode="json")


def main():
    args = parser().parse_args()
    try:
        result = execute(args)
        if result is None:
            return
        payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload + "\n", encoding="utf-8")
            print(f"Wrote {args.out}", file=sys.stderr)
        else:
            print(payload)
        if args.command == "benchmark" and result["failed_runs"]:
            return 1
    except ValidationError as exc:
        first = exc.errors(include_input=False)[0]
        sys.exit(f"Invalid data at {first['loc']}: {first['msg']}")
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
