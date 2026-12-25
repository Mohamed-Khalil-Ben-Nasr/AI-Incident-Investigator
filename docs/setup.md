# Run the investigator on your own data

[Back to the story](../README.md)

Run these commands from the repository root with Python 3.12+ and [uv](https://docs.astral.sh/uv/).

## What goes in and what comes out

The current app investigates a bounded incident rather than accepting an ongoing chat. An investigation starts with a symptom, the affected service and a time window. For example, ask why checkout orders failed between two UTC timestamps. Capture gathers the telemetry for that window into a snapshot. Runbooks provide the team's troubleshooting knowledge.

| File or input | Purpose | How to use it |
| --- | --- | --- |
| Markdown runbooks | Troubleshooting instructions for your services | Choose files in New investigation and check the service names |
| Snapshot JSON | Incident description plus collected metrics, logs and traces | Open JSON, then Investigate |
| Report JSON | Diagnosis, cited evidence, next checks and execution statistics | Open JSON to view the saved result |

**Export report** downloads `incident-report.json`. It is structured JSON, not a PDF or standalone webpage. Reopen it with **Open JSON** in the dashboard, or inspect the raw file in a text editor. Double-clicking depends on your computer's file associations.

A report contains the cited evidence, not necessarily the complete original snapshot. An imported report is view-only. Keep the snapshot if you want to rerun the incident with another model or harness. Uploading an arbitrary application log file does not work without first converting it to the expected snapshot format.

## Guided setup in the dashboard

Once the local server is running, open [New investigation](http://127.0.0.1:8000) by clicking **New investigation** at the top. Keep the server on localhost. It can query URLs reachable from its machine.

1. Enter trusted Jaeger, Prometheus and OpenSearch base URLs. The services must already collect your telemetry and support [these API paths and data formats](telemetry.md#connect-an-existing-service). The form supports HTTP or HTTPS without credentials.
2. Choose up to ten Markdown guides (100 KB each). Check the service next to each file. If checkout depends on payment, assign the payment guide to `payment`. You can also proceed without guides.
3. Enter a symptom such as “Why did orders fail?”, the affected service (`checkout`) and a UTC window of up to one hour. **Load evidence** queries all three systems. Check the counts and any failed queries. Edit the form and reload evidence if needed.
4. Optionally click **Save inputs** to keep the captured telemetry and guides together. Click **Investigate**. Local rules need no API key. If you choose an enabled AI agent, incident evidence and retrieved text may go to the provider. Redact sensitive information first.
5. Inspect the likely source, click citations to see the supporting evidence, then **Export report**. Reopen the downloaded file using **Open JSON**.

**Retry after a quota error.** Use **Save inputs** before leaving the page. Reopen `incident-inputs.json` with **Open JSON**. Choose the investigator, harness and search again. This uses the saved evidence and runbooks without reconnecting to telemetry. The file contains no connection settings, but the data itself can be sensitive. The separate `incident-report.json` is for reading a completed result.

The browser sends guides to the server when you click **Investigate**. Reloading clears the form. Examples and imported snapshots use the example library. Exported reports can contain sensitive evidence and quoted passages.

- **Local BM25** searches a temporary SQLite index on the server.
- **Pinecone hybrid** combines that keyword search with hosted semantic search. Select an AI investigator and upload at least one guide. Pinecone receives guide text and search queries. Each investigation writes to a separate namespace and requests deletion of its documents after success or failure. A crash or failed cleanup can leave data behind. Only upload material you can share with these providers.

## Connect your system from the CLI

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

Change `single` to `multi` to try the team. Open the exported report in the dashboard, or start the investigation directly from the browser as below. The [agent guide](agents.md) also covers OpenAI Responses, Codex CLI, timeouts, diagnostics and resuming comparisons.

## Run AI investigations from the dashboard

Set `INVESTIGATOR_PROVIDER=gemini` in `.env` alongside `GEMINI_API_KEY`. For Pinecone hybrid search, also configure the credentials and index host described in the retrieval guide above. Start from the repository root with the optional Antigravity dependency installed.

```sh
uv run --frozen --extra antigravity --env-file .env investigator serve
```

Open [the dashboard](http://127.0.0.1:8000).

1. Load evidence in **New investigation**, select a numbered case or use **Open JSON** to load your snapshot. A saved report displays a previous result.
2. Choose **AI · single agent** or **AI · specialist team** under **Investigator**.
3. Choose **OpenAI Agents SDK** or **Google Antigravity** as the harness. Both use the Gemini model configured on the server. Choose **Local BM25** or **Pinecone hybrid** under **Runbook search**.
4. Click **Investigate**. The progress message remains visible while the agent calls evidence tools. On completion, inspect the diagnosis, citations, trace and tool activity. Use **Export report** to keep the result.

```mermaid
sequenceDiagram
    participant UI as Dashboard
    participant API as FastAPI
    participant E as Agent engine
    participant H as Selected harness
    participant T as MCP tools
    UI->>API: Start investigation with snapshot and settings
    API-->>UI: Job ID
    API->>E: Run in background
    E->>H: Investigate with configured model
    H->>T: Read telemetry and search runbooks
    T-->>H: Evidence with IDs
    H-->>E: Proposed diagnosis
    E->>E: Validate report and citations
    loop Until finished
        UI->>API: Poll job status
        API-->>UI: Running, completed or failed
    end
    UI->>UI: Display validated report or error
```

The app uses the server's `.env`, never browser-supplied keys. To use OpenAI instead, set `INVESTIGATOR_PROVIDER=openai`, `OPENAI_API_KEY` and `OPENAI_MODEL`; only the OpenAI Agents SDK harness is available for that provider. Keys being present enables the controls but does not prove available quota or model access.

The local dashboard accepts one AI investigation at a time and enforces a 20-minute deadline. Free-tier pacing can make a run take several minutes. Failures appear in the browser rather than falling back to rules. Jobs are held in memory, at most 20, and disappear on restart. Keep the single-worker localhost server for this development workflow. Reloading the page does not reconnect to a running job. New investigation keeps uploaded guides separate from `examples/runbooks`.

Automated API tests exercise the real OpenAI Agents SDK, MCP subprocess, evidence tools and validator with scripted model replies. Browser checks cover local replay plus simulated AI completion and failure. These checks do not measure live model quality. In a separate [live Docker demo test](telemetry.md#guided-dashboard-test), Gemini reached the MCP tools but hit its daily quota before producing a validated report.
