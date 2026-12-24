# Run the investigator on your own data

[Back to the story](../README.md)

Run these commands from the repository root with Python 3.12+ and [uv](https://docs.astral.sh/uv/).

## Connect your system

You supply the troubleshooting guides and access to telemetry. The incident description tells the investigator where to start. You can also export a [compatible snapshot](../src/incident_investigator/models.py) yourself and skip capture.

1. Put Markdown guides under service folders such as `my-runbooks/payment/errors.md`. Use a separate database per corpus. Indexing synchronizes the contents, including removing passages that disappear.
2. Configure `JAEGER_URL`, `PROMETHEUS_URL` and `OPENSEARCH_URL`. The adapters expect the demo's metric names, log schema and API conventions. Check [the expected formats](telemetry.md#connect-an-existing-service) before using another deployment. Authentication or different schemas may require adapter changes.
3. Replace the sample UTC times below with a window from your system, up to one hour long. Run from the repository root with the endpoints exported in your shell.

```sh
uv run investigator index --docs my-runbooks --db .investigator/my-app.db

uv run investigator capture --service checkout \
  --symptom "Some customers report failed orders" \
  --start 2026-12-23T01:28:48Z --end 2026-12-23T01:31:35Z \
  --out .investigator/capture.json

uv run investigator run .investigator/capture.json \
  --docs my-runbooks --db .investigator/my-app.db \
  --out .investigator/report.json
```

Open the report with **Open JSON** in the dashboard. This example runs local rules and local search. The CLI synchronizes the index on subsequent runs. For a repeatable practice environment, [inject and restore a demo fault in Docker](telemetry.md#reproduce-the-fault).

## Try a live agent on the bundled example

Follow the [Pinecone setup](retrieval.md#optional-pinecone-setup) and [Gemini setup](agents.md#gemini-free-tier-setup). Keep credentials in the ignored `.env`. Hosted services can incur charges and receive incident data or documents. Review inputs for secrets first. Use a dedicated demo namespace for the bundled runbooks.

```sh
uv run --env-file .env investigator run examples/incidents/09.json \
  --provider gemini --mode single --retrieval pinecone --variant hybrid \
  --out .investigator/agent.json
```

Change `single` to `multi` to try the team. The dashboard displays the exported report. Its **Run locally** button always uses rules. The [agent guide](agents.md) also covers OpenAI Responses, Codex CLI, timeouts, diagnostics and resuming comparisons.
