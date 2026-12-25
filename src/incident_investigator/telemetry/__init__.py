"""Capture a bounded, read-only sample of correlated metrics, spans, and logs."""

import math
import os
import warnings
from datetime import datetime, timedelta

import httpx

from ..models import Observation
from .common import utc
from .jaeger import spans
from .opensearch import logs
from .prometheus import metrics, queries


def capture(
    start: datetime, end: datetime, service: str, *, endpoints=None, issues=None
) -> list[dict]:
    """Return JSON-ready evidence, retaining partial results if a backend fails."""
    start, end = utc(start), utc(end)
    if not timedelta(0) < end - start <= timedelta(hours=1):
        raise ValueError("Choose a positive window of at most one hour")
    if not 1 <= len(service.strip()) <= 128:
        raise ValueError("Choose a service name of 1–128 characters")

    # Only the local operator configures endpoints. Never follow data-supplied URLs.
    jaeger = os.getenv("JAEGER_URL", "http://127.0.0.1:8080/jaeger/ui").rstrip("/")
    prometheus = os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090").rstrip("/")
    opensearch = os.getenv("OPENSEARCH_URL", "http://127.0.0.1:9200").rstrip("/")
    if endpoints is not None:
        jaeger, prometheus, opensearch = (
            endpoints[k] for k in ("jaeger", "prometheus", "opensearch")
        )
    failures = []

    def collect(label, fetch, url, *args):
        try:
            items = fetch(client, url, start, end, *args)
            for item in items:
                Observation.model_validate(item)
            return items
        except (
            httpx.HTTPError,
            httpx.InvalidURL,
            KeyError,
            TypeError,
            AttributeError,
            ValueError,
            OverflowError,
            OSError,
        ) as exc:
            # Never print a backend's payload or a URL that may contain credentials.
            reason = type(exc).__name__
            if isinstance(exc, httpx.HTTPStatusError):
                reason = f"HTTP {exc.response.status_code}"
            failures.append(f"{label} ({reason})")
            return []

    with httpx.Client(timeout=httpx.Timeout(6, connect=2), trust_env=False) as client:
        trace_rows = collect("Jaeger", spans, jaeger, service.strip())
        # The Jaeger sample prioritizes failed requests. Carry their services and
        # trace IDs into the next queries, even when the affected service is healthy.
        services = list(dict.fromkeys([service.strip(), *(s["service"] for s in trace_rows)]))[:8]
        traces = list(dict.fromkeys(s["trace_id"] for s in trace_rows))[:5]
        events = collect("OpenSearch", logs, opensearch, services, traces)
        samples = []
        expressions = queries(services, math.ceil((end - start).total_seconds()))
        for name, (query, unit) in expressions.items():
            samples.extend(
                collect(f"Prometheus {name}", metrics, prometheus, services, name, query, unit)
            )

    if failures:
        detail = ", ".join(failures)
        if len(failures) == len(expressions) + 2:
            raise RuntimeError(f"All telemetry queries failed. Check endpoint settings. {detail}")
        if issues is not None:
            issues.extend(failures)
        else:
            warnings.warn(
                f"Partial telemetry capture. Failed queries: {detail}", RuntimeWarning, stacklevel=2
            )

    unique = {row["id"]: row for row in [*trace_rows, *samples, *events]}
    return sorted(unique.values(), key=lambda row: (row["timestamp"], row["id"]))
