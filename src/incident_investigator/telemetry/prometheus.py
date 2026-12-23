"""Compare service behavior during an incident to the immediately preceding window."""

import json
import math
import re
from datetime import datetime

import httpx

from .common import evidence_id, request


def queries(services: list[str], seconds: int) -> dict[str, tuple[str, str]]:
    # Escape both the regular expression and the PromQL string around it.
    selector = json.dumps("|".join(re.escape(s) for s in services))
    labels = f'service_name=~{selector},span_kind="SPAN_KIND_SERVER"'
    window = f"[{seconds}s]"
    calls = "traces_span_metrics_calls_total"
    buckets = "traces_span_metrics_duration_milliseconds_bucket"
    total = f"sum by(service_name)(rate({calls}{{{labels}}}{window}))"
    errors = (
        f'sum by(service_name)(rate({calls}{{{labels},status_code="STATUS_CODE_ERROR"}}{window}))'
    )
    latency = f"sum by(service_name,le)(rate({buckets}{{{labels}}}{window}))"
    # An absent error series means zero only if we observed requests for that service.
    return {
        "error_rate": (f"({errors} or 0 * {total}) / {total}", "fraction"),
        "latency_ms": (f"histogram_quantile(0.95, {latency})", "ms"),
        "memory_bytes": (
            f"max by(service_name)(process_memory_usage_bytes{{service_name=~{selector}}}"
            f" or process_resident_memory_bytes{{service_name=~{selector}}})",
            "bytes",
        ),
    }


def metrics(
    client: httpx.Client,
    url: str,
    start: datetime,
    end: datetime,
    services: list[str],
    name: str,
    query: str,
    unit: str,
) -> list[dict]:
    # Exactly two evaluations. Rates at start describe the baseline, rates at end
    # describe the alert. A missing current sample must never reuse the baseline.
    response = request(
        client,
        f"{url}/api/v1/query_range",
        params={
            "query": query,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "step": (end - start).total_seconds(),
            "timeout": "5s",
        },
    )
    if response["status"] != "success":
        raise ValueError("Prometheus query failed")
    result = {}
    for series in response["data"]["result"]:
        service = series["metric"]["service_name"]
        if service not in services:
            continue
        baseline = value = None
        for timestamp, raw in series["values"]:
            sample = float(raw)
            if not math.isfinite(sample):
                continue
            if abs(timestamp - start.timestamp()) < 0.002:
                baseline = sample
            elif abs(timestamp - end.timestamp()) < 0.002:
                value = sample
        if value is None:
            continue
        label = "p95 latency" if name == "latency_ms" else name
        comparison = f", previously {baseline:.4g}" if baseline is not None else ""
        result[service] = {
            "id": evidence_id("M", service, name, start.isoformat(), end.isoformat()),
            "kind": "metric",
            "name": name,
            "service": service,
            "timestamp": end.isoformat(),
            "value": value,
            "baseline": baseline,
            "unit": unit,
            "summary": f"{label} {value:.4g} {unit}{comparison}",
        }
    return list(result.values())
