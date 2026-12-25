"""Fetch complete traces involving the affected service through Jaeger Query v3."""

from datetime import UTC, datetime

import httpx

from .common import ResponseTooLarge, evidence_id, request, summary, trace_id

MAX_SPANS = 100


def _span(service: str, item: dict) -> dict:
    trace = trace_id(item["traceId"])
    parent = item.get("parentSpanId")
    start_ns = int(item["startTimeUnixNano"])
    end_ns = int(item["endTimeUnixNano"])
    if end_ns < start_ns:
        raise ValueError("Negative span duration")
    # Integer conversion avoids rounding the last microsecond across a window boundary.
    timestamp = datetime.fromtimestamp(start_ns // 10**9, UTC).replace(
        microsecond=(start_ns % 10**9) // 1000
    )
    duration = (end_ns - start_ns) / 10**6
    status = item.get("status") or {}
    failed = status.get("code") in (2, "2", "STATUS_CODE_ERROR")
    operation = summary(item["name"])[:120] or "unnamed"
    message = status.get("message", "")
    outcome = "error" if failed else "completed"
    return {
        "id": evidence_id("T", trace, item["spanId"]),
        "kind": "span",
        "name": operation,
        "service": service,
        "timestamp": timestamp.isoformat(),
        "trace_id": trace,
        "parent_id": evidence_id("T", trace, parent) if parent else None,
        "duration_ms": duration,
        "error": failed,
        "summary": summary(f"{operation} {outcome} in {duration:.1f} ms. {message}"),
    }


def spans(
    client: httpx.Client, url: str, start: datetime, end: datetime, service: str
) -> list[dict]:
    # Five recent traces can all be health checks. Sample more requests when
    # possible, but keep the same response size and final span limits.
    params = {
        "query.service_name": service,
        "query.start_time_min": start.isoformat(),
        "query.start_time_max": end.isoformat(),
        "query.num_traces": 20,
    }
    try:
        response = request(client, f"{url}/api/v3/traces", params=params)
    except ResponseTooLarge:
        params["query.num_traces"] = 5
        response = request(client, f"{url}/api/v3/traces", params=params)
    by_id = {}
    for group in response["result"].get("resourceSpans", []):
        attributes = group["resource"].get("attributes", [])
        name = next(
            (a["value"]["stringValue"] for a in attributes if a["key"] == "service.name"),
            None,
        )
        if not name:
            continue
        for scope in group.get("scopeSpans", []):
            for raw in scope.get("spans", []):
                span = _span(name, raw)
                if start <= datetime.fromisoformat(span["timestamp"]) <= end:
                    by_id[span["id"]] = span

    selected = select_spans(list(by_id.values()), MAX_SPANS)
    kept = {span["id"] for span in selected}
    for span in selected:
        if span["parent_id"] not in kept:
            span["parent_id"] = None
    return selected


def select_spans(rows: list[dict], limit: int) -> list[dict]:
    # When a trace is huge, prefer errors and slow calls. Retain their caller chains
    # so that the investigator can still follow cross-service edges.
    by_id = {row["id"]: row for row in rows}
    keep = {}
    for span in sorted(rows, key=lambda s: (s["error"], s.get("duration_ms", 0)), reverse=True):
        while span and span["id"] not in keep and len(keep) < limit:
            keep[span["id"]] = span
            span = by_id.get(span.get("parent_id"))
    return list(keep.values())
