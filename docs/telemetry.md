# From a checkout alert to a payment failure

The [saved incident](../examples/incidents/09.json) came from a local deployment of the [OpenTelemetry Demo 3.2.0](https://github.com/open-telemetry/opentelemetry-demo/tree/3.2.0) with generated traffic. Replaying the saved data needs no containers.

```sh
uv run investigator run examples/incidents/09.json --out .investigator/report.json
```

## What the capture showed

The test enabled the demo's `paymentFailure` flag at 01:28:45 UTC on December 23, 2026. The investigator received an affected service, the symptom “Some customers report failed orders” and telemetry. The feature flag stayed outside the evidence.

| Observation | Interpretation |
| --- | --- |
| Checkout error rate rose from 0 to 0.1857 | The alert corresponds to failing requests. |
| The selected checkout trace contains a failed payment RPC | Checkout propagated a downstream error. |
| The payment charge span failed in 1.1 ms with `Invalid token` | A fast rejection explains this failure better than a processor timeout. |
| The sampled payment error rate was 1.0 with no prior sample | The issue may extend beyond this order. The baseline is unknown. |

The first 53 seconds produced too few rate samples to corroborate the trace. Extending the window to 167 seconds gave 147 observations. An early version kept the first 64 spans and lost the failed charge near the end. The [span selector](../src/incident_investigator/telemetry/jaeger.py) now prioritizes errors and their callers, then slow requests. A [regression test](../tests/test_investigation.py) places 80 successful spans ahead of the failure.

The published excerpt covers 01:28:48–01:31:35 UTC. It preserves 17 spans, five logs and eight metrics. The trace ID was replaced and a demo loyalty attribute removed. The [rules](../examples/reports/demo-rules.json) and [Codex](../examples/reports/demo-codex.json) reports both identify payment. A reviewer would still need token configuration and more traces to establish why payment rejected the request.

## Guided dashboard test

In a second run of the Docker demo, we enabled the payment fault and used **New investigation** to capture checkout traffic. The first five traces were all health checks. The [Jaeger adapter](../src/incident_investigator/telemetry/jaeger.py) now requests 20 traces, retries with five if the response exceeds 4 MiB and retains up to 100 spans, prioritizing failures and their callers.

The dashboard collected 100 spans, 32 logs and 16 metrics. Checkout errors rose from 0% to about 19% and payment errors from 0% to 100%. Six payment spans showed `Invalid token`. We restored the fault flag and shut down the demo after capture.

An independent check exercised all five MCP tools on this capture. Three uploaded guides produced six passages in a temporary Pinecone namespace. Search returned the charge handler guide and a second search after cleanup returned no matches.

The live Gemini team reached tool calls through the OpenAI Agents SDK but exhausted its daily quota before returning a report. We verified [saving and reopening inputs](setup.md#guided-setup-in-the-dashboard) by replaying the capture response in the browser. All 148 observations and three guides survived the round trip. We stopped the retry before sending another model request.

## Reproduce the fault

Use Git and Docker with Compose v2. The full demo downloads multiple images and runs a load generator. Reserve loopback ports 8080, 9090 and 9200. The [helper](../scripts/demo.py) uses the Compose project `investigator-test`, keeps a local flag file and excludes host root and Docker socket mounts. Run it only for this local demo.

```sh
uv run python scripts/demo.py up
uv run python scripts/demo.py ps
```

Wait for the services to start and collect at least three minutes of healthy traffic. Check that checkout, payment and the load generator are running. Then use one shell for the following block.

```sh
uv run python scripts/demo.py fail
start=$(date -u +%Y-%m-%dT%H:%M:%SZ)
sleep 180
end=$(date -u +%Y-%m-%dT%H:%M:%SZ)
uv run python scripts/demo.py restore
sleep 20
uv run investigator capture --service checkout --symptom "Some customers report failed orders" \
  --start "$start" --end "$end" --out .investigator/capture.json
uv run investigator run .investigator/capture.json --out .investigator/report.json
```

Use **Open JSON** in the dashboard to load the capture, choose an investigator and click **Investigate**. To supply your own runbooks, use [New investigation](setup.md#guided-setup-in-the-dashboard) while the demo is running and enter the same UTC window. A fresh capture depends on the load generator and sampling. If no failed checkout trace appears, inspect the service status and repeat with a longer window. An inconclusive result is possible.

Restore the flag and stop the Compose project when done, including after an interrupted run.

```sh
uv run python scripts/demo.py restore
uv run python scripts/demo.py down
```

## Connect an existing service

The [capture adapters](../src/incident_investigator/telemetry/__init__.py) expect the demo's telemetry conventions. Set endpoints in the shell or use `uv run --env-file .env investigator capture ...`. The CLI expects timestamps with explicit time zones and a positive window up to one hour.

| Variable | Default | Expected data |
| --- | --- | --- |
| `JAEGER_URL` | `http://127.0.0.1:8080/jaeger/ui` | Jaeger Query v3 at `/api/v3/traces`, up to 20 traces and 100 spans (retry with five traces if the response exceeds 4 MiB) |
| `PROMETHEUS_URL` | `http://127.0.0.1:9090` | `traces_span_metrics_calls_total`, `traces_span_metrics_duration_milliseconds_bucket` with server span labels, process memory |
| `OPENSEARCH_URL` | `http://127.0.0.1:9200` | SS4O logs under `otel-logs-*`, up to 32 messages |

Jaeger supplies candidate services and trace IDs. Log and metric queries cover up to eight services. Prometheus rates compare the incident with the immediately preceding window of equal length. The adapter warns on failed queries and stops if every query fails. Each response is capped at 4 MiB. A successful query may still return no samples.

For different metric names, log schemas or authenticated backends, adjust the adapters or export a [snapshot](../src/incident_investigator/models.py) yourself. Give each observation a unique ID and a timestamp in the incident window. Use `parent_id` for the parent span's evidence ID. Keep snapshots to 1,000 observations or fewer. Put Markdown runbooks under a service folder and pass `--docs` on the CLI.

Treat snapshots, reports and local indexes as sensitive. The adapters truncate text and allowlist fields. They cannot reliably redact secrets from arbitrary log messages. Check the data before publishing it or running hosted models.
