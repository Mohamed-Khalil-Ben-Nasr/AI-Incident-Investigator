"""The local analyst and the MCP server read the same frozen set of observations."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import perf_counter

from opentelemetry import trace

from .knowledge import Knowledge
from .models import Snapshot
from .telemetry.jaeger import select_spans

TOOL_LIMIT = 25
tracer = trace.get_tracer(__name__)


class Journal:
    """Multiple specialist processes may share one run. SQLite serializes their writes."""

    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS calls (name TEXT, rows TEXT, ms REAL)")

    def reserve(self, name: str) -> int:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
            if count >= TOOL_LIMIT:
                raise RuntimeError("Investigation tool budget exhausted")
            return db.execute("INSERT INTO calls(name) VALUES (?)", (name,)).lastrowid

    def finish(self, call: int, rows: list[dict], ms: float):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE calls SET rows=?, ms=? WHERE rowid=?", (json.dumps(rows), ms, call))

    def read(self) -> tuple[dict, list]:
        evidence = {}
        events = []
        with closing(sqlite3.connect(self.path)) as db:
            for name, data, duration in db.execute("SELECT * FROM calls ORDER BY rowid"):
                rows = json.loads(data) if data else []
                evidence.update({row["id"]: row for row in rows})
                events.append({"tool": name, "ms": duration, "returned": len(rows)})
        return evidence, events


class Tools:
    def __init__(
        self, snapshot: Snapshot, knowledge: Knowledge, journal: Journal, variant: str | None = None
    ):
        self.variant = variant
        self.rows = [
            row.model_dump(mode="json", exclude_none=True) for row in snapshot.observations
        ]
        self.knowledge = knowledge
        self.journal = journal

    def _select(self, kind: str, service: str) -> list[dict]:
        return [
            row
            for row in self.rows
            if row["kind"] == kind and (not service or row["service"] == service)
        ]

    def _call(self, name, fetch):
        call = self.journal.reserve(name)
        started = perf_counter()
        with tracer.start_as_current_span(
            name, record_exception=False, set_status_on_exception=False
        ) as span:
            try:
                rows = fetch()
            except Exception:
                # Backend exceptions may include private telemetry or query text.
                span.set_status(trace.StatusCode.ERROR)
                raise
            span.set_attribute("result.count", len(rows))
        self.journal.finish(call, rows, round((perf_counter() - started) * 1000, 3))
        return rows

    def query_metrics(self, service: str = "") -> list[dict]:
        """Compare measurements to baseline in the captured window. Empty service selects all."""
        return self._call("query_metrics", lambda: self._select("metric", service)[:40])

    def search_logs(self, service: str = "", query: str = "") -> list[dict]:
        """Search the window for a message substring or trace ID. Errors come first."""

        def fetch():
            logs = self._select("log", service)
            logs.sort(key=lambda row: row["error"], reverse=True)
            return [
                row
                for row in logs
                if query.casefold() in row["summary"].casefold() or row.get("trace_id") == query
            ][:24]

        return self._call("search_logs", fetch)

    def search_traces(self, service: str = "") -> list[dict]:
        """Find failed and slow spans. Follow a trace_id with get_trace to see dependencies."""

        def fetch():
            spans = self._select("span", service)
            spans.sort(key=lambda row: (row["error"], row.get("duration_ms", 0)), reverse=True)
            return spans[:24]

        return self._call("search_traces", fetch)

    def get_trace(self, trace_id: str) -> list[dict]:
        """Return the time-ordered spans of a trace, with parent evidence IDs."""

        def fetch():
            spans = [row for row in self._select("span", "") if row.get("trace_id") == trace_id]
            # Keep the failed charge even when dozens of successful calls came first.
            return sorted(
                select_spans(spans, 64), key=lambda row: datetime.fromisoformat(row["timestamp"])
            )

        return self._call("get_trace", fetch)

    def search_knowledge(self, query: str, service: str = "") -> list[dict]:
        """Retrieve runbooks. They describe possible checks and do not prove an incident."""
        if not 1 <= len(query.strip()) <= 1000:
            raise ValueError("Provide a query of 1 to 1000 characters.")
        return self._call(
            "search_knowledge",
            lambda: self.knowledge.search(query, service or None, 3, variant=self.variant),
        )

    def serve(self):
        from mcp.server.fastmcp import FastMCP

        server = FastMCP("investigator")
        for tool in (
            self.query_metrics,
            self.search_logs,
            self.search_traces,
            self.get_trace,
            self.search_knowledge,
        ):
            server.add_tool(tool)
        server.run(transport="stdio")
