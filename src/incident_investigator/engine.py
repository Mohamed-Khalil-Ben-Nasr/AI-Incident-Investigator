"""Run every investigator against a frozen snapshot and verify its references."""

import re
import tempfile
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from opentelemetry import trace

from . import analyst
from .knowledge import DEFAULTS, Knowledge
from .models import Diagnosis, Report, Snapshot
from .tools import Journal, Tools


class InvalidReportError(ValueError):
    """The model returned a report that fails our evidence or status checks."""


def collect_citations(diagnosis: Diagnosis) -> Diagnosis:
    # Models sometimes cite a trace only inside an alternative or next step.
    # Include our built-in ID formats in the exported evidence as well.
    text = " ".join([diagnosis.cause, *diagnosis.alternatives, *diagnosis.next_steps])
    inline = re.findall(r"\b(?:[MLTD][0-9a-f]{16}|[MLT]\d+)\b", text)
    ids = list(dict.fromkeys([*diagnosis.evidence_ids, *inline]))
    return diagnosis.model_copy(update={"evidence_ids": ids})


def validate_citations(diagnosis: Diagnosis, observed: dict) -> list[dict]:
    ids = list(dict.fromkeys(diagnosis.evidence_ids))
    if any(key not in observed for key in ids):
        raise InvalidReportError("Report cites evidence that no tool returned.")
    rows = [observed[key] for key in ids]
    if not diagnosis.cause.strip() or not any(s.strip() for s in diagnosis.next_steps):
        raise InvalidReportError("Report needs a finding and a next check.")
    if diagnosis.status == "likely":
        supported = any(
            row.get("kind") in {"metric", "span", "log"} and row["service"] == diagnosis.service
            for row in rows
        )
        if not supported:
            raise InvalidReportError("A likely cause needs telemetry from the named service.")
    elif diagnosis.service is not None:
        raise InvalidReportError("An inconclusive report must leave service null.")
    return rows


async def run(
    snapshot: Snapshot,
    knowledge: Knowledge,
    *,
    provider: str = "local",
    mode: str | None = None,
    model: str = "",
    variant: str | None = None,
    harness: str = "openai-agents",
) -> Report:
    """The caller indexes documents before the run. Each run has its own evidence ledger."""
    started = perf_counter()
    run_id = uuid4().hex
    mode = (
        mode
        or {"local": "rules", "openai": "single", "gemini": "single", "codex": "fixed"}[provider]
    )
    if harness != "openai-agents" and (
        harness != "antigravity" or provider != "gemini" or mode not in {"single", "multi"}
    ):
        raise ValueError("Antigravity requires --provider gemini and single or multi mode.")
    variant = variant or DEFAULTS[knowledge.mode]
    active_harness = harness if mode in {"single", "multi"} else None
    with (
        tempfile.TemporaryDirectory() as temp,
        trace.get_tracer(__name__).start_as_current_span(
            "investigate",
            record_exception=False,
            set_status_on_exception=False,
            attributes={
                "run.id": run_id,
                "provider": provider,
                "mode": mode,
                "harness": active_harness or "none",
            },
        ) as span,
    ):
        path = Path(temp) / "incident.json"
        path.write_text(snapshot.model_dump_json(exclude_none=True))
        journal = Journal(Path(temp) / "journal.db")
        tools = Tools(snapshot, knowledge, journal, variant)
        args = [
            "-m",
            "incident_investigator",
            "mcp",
            str(path),
            "--docs",
            str(knowledge.docs.resolve()),
            "--db",
            str(knowledge.db.resolve()),
            "--retrieval",
            knowledge.mode,
            "--journal",
            str(journal.path),
            "--variant",
            variant,
        ]
        # Each MCP specialist must query the same index as its parent.
        if knowledge.namespace:
            args.extend(["--namespace", knowledge.namespace])
        usage = {}
        incident = snapshot.incident
        if provider == "local":
            if mode != "rules" or model:
                raise ValueError("Use --provider openai with model and agent options.")
            diagnosis = analyst.investigate(incident, tools)
        elif provider in {"openai", "gemini"}:
            from .agents import investigate

            packet = analyst.fixed_packet(incident, tools) if mode == "fixed" else []
            diagnosis, usage = await investigate(
                incident, provider, mode, model, args, packet, harness=harness
            )
        elif provider == "codex" and mode == "fixed":
            from .codex import investigate

            diagnosis, usage = await investigate(
                incident, model, analyst.fixed_packet(incident, tools)
            )
        else:
            raise ValueError("Codex supports fixed mode.")
        observed, calls = journal.read()
        if not any(call["ms"] is not None for call in calls):
            raise InvalidReportError("Investigation completed without a successful tool call.")
        if provider != "local":
            diagnosis = collect_citations(diagnosis)
        evidence = validate_citations(diagnosis, observed)
        elapsed = round((perf_counter() - started) * 1000, 2)
        span.set_attributes(
            {"calls": len(calls), "citations": len(evidence), "status": diagnosis.status}
        )
        return Report(
            incident=incident,
            diagnosis=diagnosis,
            evidence=evidence,
            stats={
                "run_id": run_id,
                "provider": provider,
                "harness": active_harness,
                "mode": mode,
                "model": model or None,
                "retrieval": knowledge.mode,
                "variant": variant,
                "duration_ms": elapsed,
                "calls": calls,
                **usage,
            },
        )
