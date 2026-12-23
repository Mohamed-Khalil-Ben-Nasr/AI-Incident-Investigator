"""Read a small sample of log events, prioritizing errors in sampled traces."""

import json
from datetime import datetime

import httpx

from .common import evidence_id, request, summary, trace_id, utc

MAX_LOGS = 32


def _service(doc: dict) -> str | None:
    # The exporter can preserve dotted attribute names or expand the object.
    resource = doc.get("resource", {})
    return (
        doc.get("resource.service.name")
        or resource.get("service.name")
        or resource.get("service", {}).get("name")
    )


def logs(
    client: httpx.Client,
    url: str,
    start: datetime,
    end: datetime,
    services: list[str],
    traces: list[str],
) -> list[dict]:
    # The OTel Demo exports SS4O records. Severity 17 starts the ERROR range.
    should = [{"range": {"severity.number": {"gte": 17, "boost": 3}}}]
    if traces:
        should.append({"terms": {"traceId": traces}})
    query = {
        "size": MAX_LOGS,
        "track_total_hits": False,
        "_source": ["@timestamp", "resource.service.name", "body", "severity", "traceId"],
        "query": {
            "bool": {
                "filter": [
                    {"range": {"@timestamp": {"gte": start.isoformat(), "lte": end.isoformat()}}},
                    {
                        "bool": {
                            "should": [
                                {"match_phrase": {"resource.service.name": name}}
                                for name in services
                            ]
                        }
                    },
                ],
                "should": should,
            }
        },
        "sort": ["_score", {"@timestamp": "desc"}],
    }
    response = request(client, f"{url}/otel-logs-*/_search", body=query)
    result = []
    for hit in response["hits"]["hits"][:MAX_LOGS]:
        doc = hit["_source"]
        service = _service(doc)
        timestamp = utc(datetime.fromisoformat(doc["@timestamp"]))
        if service not in services or not start <= timestamp <= end:
            continue
        severity = doc.get("severity") or {}
        level = (severity.get("text") or "LOG").upper()
        trace = doc.get("traceId")
        message = doc.get("body", "")
        if not isinstance(message, str):
            message = json.dumps(message, ensure_ascii=False)
        result.append(
            {
                "id": evidence_id("L", hit["_index"], hit["_id"]),
                "kind": "log",
                "name": level,
                "service": service,
                "timestamp": timestamp.isoformat(),
                "trace_id": trace_id(trace) if trace else None,
                "error": int(severity.get("number") or 0) >= 17 or level in {"ERROR", "FATAL"},
                "summary": summary(f"{level} {message}"),
            }
        )
    return result
