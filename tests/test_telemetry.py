"""Exercise the actual HTTP requests and parsers without Docker or an API key."""

import json
from datetime import UTC, datetime, timedelta
from functools import partial

import httpx
import pytest

from incident_investigator.models import Snapshot
from incident_investigator.telemetry import capture, common
from incident_investigator.telemetry.jaeger import MAX_SPANS
from incident_investigator.telemetry.opensearch import MAX_LOGS

START = datetime.fromisoformat("2026-12-22T12:00:00-06:00")
END = START + timedelta(minutes=3)
TRACE = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def backend(monkeypatch):
    for name in ["JAEGER", "PROMETHEUS", "OPENSEARCH"]:
        monkeypatch.setenv(f"{name}_URL", f"http://{name.lower()}.test/base/")

    def install(handler):
        client = partial(httpx.Client, transport=httpx.MockTransport(handler))
        monkeypatch.setattr(httpx, "Client", client)

    return install


def span(identifier, parent=None, *, timestamp=START, failed=False):
    start_ns = int(timestamp.timestamp()) * 10**9
    return {
        "traceId": TRACE,
        "spanId": str(identifier),
        "parentSpanId": parent,
        "name": "Charge",
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(start_ns + 1_250_000),
        "status": {"code": "STATUS_CODE_ERROR", "message": "declined"} if failed else {},
    }


def group(service, spans):
    attr = {"key": "service.name", "value": {"stringValue": service}}
    return {"resource": {"attributes": [attr]}, "scopeSpans": [{"spans": spans}]}


def log(identifier, service="payment", timestamp=END):
    return {
        "_index": "otel-logs-2026-12-22",
        "_id": str(identifier),
        "_source": {
            "@timestamp": timestamp.isoformat(),
            "resource": {"service.name": service},
            "severity": {"number": 17, "text": "Error"},
            "traceId": TRACE,
            "body": "charge failed\n" + "x" * 500,
            "attributes": {"private": "excluded"},
        },
    }


def test_captures_a_replayable_snapshot_with_dependencies(backend):
    def reply(request):
        params = request.url.params
        if request.url.path == "/base/api/v3/traces":
            assert params["query.service_name"] == "checkout"
            assert params["query.start_time_min"] == START.astimezone(UTC).isoformat()
            assert params["query.num_traces"] == "20"
            rows = [
                group(
                    "checkout", [span("root"), span("old", timestamp=START - timedelta(seconds=1))]
                ),
                group("payment", [span("child", "root", failed=True)]),
            ]
            return httpx.Response(200, json={"result": {"resourceSpans": rows}})
        if request.url.path == "/base/otel-logs-*/_search":
            assert request.method == "POST"
            query = json.loads(request.content)
            assert query["size"] == MAX_LOGS
            assert {"terms": {"traceId": [TRACE]}} in query["query"]["bool"]["should"]
            hits = [
                log(1),
                log(1),
                log(2, "unrelated"),
                log(3, timestamp=END + timedelta(seconds=1)),
            ]
            return httpx.Response(200, json={"hits": {"hits": hits}})

        assert request.url.path == "/base/api/v1/query_range"
        assert params["step"] == "180.0"
        assert "payment" in params["query"]
        value = "0.25" if "STATUS_CODE_ERROR" in params["query"] else "NaN"
        series = {
            "metric": {"service_name": "payment"},
            "values": [[START.timestamp(), "0"], [END.timestamp(), value]],
        }
        return httpx.Response(200, json={"status": "success", "data": {"result": [series]}})

    backend(reply)
    rows = capture(START, END, "checkout")
    snapshot = Snapshot.model_validate(
        {
            "incident": {
                "start": START,
                "end": END,
                "service": "checkout",
                "symptom": "orders fail",
            },
            "observations": rows,
        }
    )
    assert Snapshot.model_validate_json(snapshot.model_dump_json()) == snapshot
    assert rows == capture(START, END, "checkout")
    assert len(rows) == 4
    root = next(row for row in rows if row["service"] == "checkout")
    child = next(row for row in rows if row.get("parent_id"))
    assert child["parent_id"] == root["id"]
    assert child["error"] and child["duration_ms"] == 1.25
    event = next(row for row in rows if row["kind"] == "log")
    assert event["trace_id"] == child["trace_id"] == TRACE
    assert event["error"] and len(event["summary"]) == 300
    assert "excluded" not in json.dumps(rows)
    metric = next(row for row in rows if row["kind"] == "metric")
    assert metric["name"] == "error_rate"
    assert metric["value"] == 0.25 and metric["baseline"] == 0


def test_partial_outage_retains_other_sources_and_hides_backend_details(backend, monkeypatch):
    monkeypatch.setenv("JAEGER_URL", "http://alice:secret@jaeger.test/")

    def reply(request):
        if request.url.host == "jaeger.test":
            return httpx.Response(503, text="secret")
        if request.url.host == "opensearch.test":
            return httpx.Response(200, json={"hits": {"hits": [log(1, "checkout")]}})
        return httpx.Response(200, text="invalid json")

    backend(reply)
    with pytest.warns(RuntimeWarning, match="Jaeger .*503") as warnings:
        rows = capture(START, END, "checkout")
    assert "secret" not in str(warnings[0].message)
    assert "Prometheus" in str(warnings[0].message)
    assert len(rows) == 1 and rows[0]["kind"] == "log"


def test_empty_is_distinct_from_outage(backend):
    def reply(request):
        return httpx.Response(
            200,
            json={"result": {}, "hits": {"hits": []}, "status": "success", "data": {"result": []}},
        )

    backend(reply)
    assert capture(START, END, "checkout") == []


def test_rejects_oversize_responses(backend, monkeypatch):
    monkeypatch.setattr(common, "MAX_BYTES", 8)
    backend(lambda request: httpx.Response(200, json={"result": {}}))
    with pytest.raises(RuntimeError, match="All telemetry queries failed"):
        capture(START, END, "checkout")


def test_sampling_limits_keep_failure_and_parent(backend):
    def reply(request):
        rows = [span(i) for i in range(MAX_SPANS + 10)]
        rows.append(span("failure", "101", failed=True))
        return httpx.Response(
            200,
            json={
                "result": {"resourceSpans": [group("checkout", rows)]},
                "hits": {"hits": [log(i, "checkout") for i in range(MAX_LOGS + 5)]},
                "status": "success",
                "data": {"result": []},
            },
        )

    backend(reply)
    rows = capture(START, END, "checkout")
    assert len(rows) == MAX_SPANS + MAX_LOGS
    failure = next(row for row in rows if row["kind"] == "span" and row["error"])
    assert failure["parent_id"] in {row["id"] for row in rows}


@pytest.mark.parametrize(
    "start,end",
    [
        (END, START),
        (START, START),
        (START, START + timedelta(hours=2)),
        (START.replace(tzinfo=None), END),
    ],
)
def test_invalid_windows_rejected_before_network(start, end):
    with pytest.raises(ValueError):
        capture(start, end, "checkout")


def test_large_jaeger_sample_falls_back_to_five(monkeypatch):
    from incident_investigator.telemetry.jaeger import spans

    monkeypatch.setattr(common, "MAX_BYTES", 1024)
    sizes = []

    def reply(request):
        sizes.append(request.url.params["query.num_traces"])
        if sizes == ["20"]:
            return httpx.Response(200, content=b"x" * 1025)
        rows = [group("payment", [span("charge", failed=True)])]
        return httpx.Response(200, json={"result": {"resourceSpans": rows}})

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        rows = spans(client, "http://jaeger.test", START, END, "checkout")
    assert sizes == ["20", "5"]
    assert rows[0]["error"]
