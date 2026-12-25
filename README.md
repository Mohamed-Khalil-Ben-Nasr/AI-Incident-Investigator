# AI Incident Investigator

A customer clicks **Place order** and sees **Checkout failed**. Should the checkout team roll back their release, or did a downstream service reject the order?

**AI Incident Investigator** traces failures across microservices. Its JavaScript dashboard and Python/FastAPI backend let you connect telemetry, upload troubleshooting guides and inspect a diagnosis down to the individual log, metric, trace span or runbook passage that supports it.

[Try a captured incident](#2-replay-the-snapshot-with-python) · [Connect your system](#investigate-your-own-incident) · [See the benchmarks](#6-test-whether-delegation-helped) · [Compare harnesses](#would-a-different-harness-help)

> **Did a team of agents help?** In a [live Gemini benchmark](#6-test-whether-delegation-helped), a single agent and a four-agent team each scored **5/8** on synthetic incidents. On the five faults both identified, the single agent used **27% fewer tokens** and **48% fewer model requests**. Both used the OpenAI Agents SDK.

## The architecture at a glance

The investigator needs two inputs. A **snapshot** records what happened during one incident. A **runbook** is a guide an engineer wrote about how to troubleshoot a service. You capture a new snapshot for each incident and reuse the guides.

```mermaid
flowchart TB
    A["Running application"] --> B["Jaeger · Prometheus · OpenSearch"]
    B --> C["Incident snapshot"]
    D["Markdown runbooks"] --> E["Split and index passages"]
    E --> F["SQLite keyword search + optional vectors"]
    C --> G["Five read-only Python tools"]
    F --> G
    G --> H["Local rules or AI agents via MCP"]
    H --> I["Check report structure and citations"]
    I --> J["Dashboard or JSON report"]
```

Read the diagram from the top down. We'll build the left side from one failed order, use it to make a diagnosis in Python, then add search and let an agent decide what to inspect. Finally, we'll check whether the agent improved the result.

## 1. Turn a failed order into evidence

We ran the OpenTelemetry Demo store in Docker, switched on a payment fault and generated traffic. We gave the investigator the symptom, the affected service (`checkout`) and a time window. We kept the fault setting hidden.

**OpenTelemetry** instruments the store so we can follow work across services. A *span* records one operation, such as charging a card. Related spans share a *trace ID*. Each child span points back to its parent, so we can reconstruct who called whom.

### Why start with the trace?

[Our capture code](src/incident_investigator/telemetry/__init__.py) queries **Jaeger** first. If we searched only for checkout logs and metrics, we'd miss evidence from services we don't yet know are involved.

```mermaid
flowchart TD
    A["Checkout and time window"] --> B["Jaeger finds failed requests"]
    B --> C["Trace spans and caller relationships"]
    B -->|Service names| D["Prometheus compares time windows"]
    B -->|Services and trace IDs| E["OpenSearch finds log messages"]
    C --> F["One timestamped snapshot"]
    D --> F
    E --> F
```

In [case 09](examples/incidents/09.json), the three sources answer different questions.

- **Jaeger · Where did the request fail?** Under checkout, a payment charge returned `Invalid token` in **1.1 ms**. A fast rejection fits this order better than a timeout.
- **Prometheus · How widespread was it?** Checkout's sampled error rate rose from 0% in the preceding window to 18.57% during the incident.
- **OpenSearch · What did the services say?** The capture includes five log entries. A matching trace ID lets us tie a message to a particular request. A message from the same minute alone is weaker evidence.

The adapters normalize these different formats into observations with IDs. Once saved, the snapshot lets us repeat the investigation after the store shuts down.

> **What broke during development?** Our first capture kept the first 64 spans and dropped the failed charge. We changed the [span selector](src/incident_investigator/telemetry/jaeger.py) to prioritize errors and their callers. No model could recover a span we never supplied.

## 2. Replay the snapshot with Python

To follow along, use Python 3.12+ and [uv](https://docs.astral.sh/uv/). The example includes the captured data and runbooks, so local replay needs no containers, model downloads or API keys.

```sh
git clone https://github.com/Mohamed-Khalil-Ben-Nasr/AI-Incident-Investigator.git
cd AI-Incident-Investigator
uv run --frozen --no-editable investigator serve
```

Open the [dashboard](http://127.0.0.1:8000) while the server is running.

1. Under **Examples & reports**, select **09 · Some customers report failed orders**.
2. Keep **Local rules** selected and click **Investigate**. Expect **payment** as the likely source.
3. Click citation `T37062446f2576902` to see the **1.1 ms** payment rejection. Compare it with the **Saved Codex report · OpenTelemetry Demo** entry to see how a model interpreted the same evidence.

Selecting a saved report displays an earlier result. Replaying the example with local rules makes no model calls.

![The dashboard identifies payment as the likely source and shows the checkout trace, clickable citations and suggested checks](docs/dashboard.png)

### Investigate your own incident

Choose **New investigation**. The dashboard guides you through one incident at a time.

1. **Connect telemetry.** Enter trusted Jaeger, Prometheus and OpenSearch base URLs. The server needs access to [compatible, unauthenticated endpoints](docs/telemetry.md#connect-an-existing-service).
2. **Add runbooks.** Choose Markdown files and match each to its service. For a checkout issue, include guides for dependencies such as payment. You can skip this step.
3. **Describe the incident.** Enter “Why did some orders fail?”, the affected service (`checkout`) and a UTC window of up to one hour. Click **Load evidence**. Check the counts and any source errors before continuing.
4. **Investigate.** Start with local rules, or [enable AI on the server](docs/setup.md#run-ai-investigations-from-the-dashboard) and choose a single agent or specialist team, a harness and a search method. Click **Investigate**, then open the citations to check the diagnosis.

| To keep… | Click | Reopen with **Open JSON** to… |
| --- | --- | --- |
| Evidence and guides | **Save inputs** → `incident-inputs.json` | Retry or compare settings without reconnecting |
| A completed diagnosis and its citations | **Export report** → `incident-report.json` | Read the report without rerunning it |

Keep the server on localhost and both files private. AI providers can receive incident evidence and retrieved passages. Pinecone receives uploaded guides and search queries when enabled. Review the [guided setup and data limits](docs/setup.md#guided-setup-in-the-dashboard) before using sensitive data.

### What happens when you investigate with local rules?

```mermaid
sequenceDiagram
    participant UI as Dashboard
    participant API as FastAPI
    participant E as Engine
    participant R as Python rules
    UI->>API: POST /investigate with snapshot
    API->>API: Validate input with Pydantic
    API->>E: Start run with indexed guides
    E->>R: Supply incident and read-only tools
    R-->>E: Propose diagnosis with evidence IDs
    E->>E: Check IDs against tool results
    E-->>API: Return validated report
    API-->>UI: Display findings and citations
```

[FastAPI](src/incident_investigator/api.py) receives the browser request. [Pydantic](src/incident_investigator/models.py) checks that the JSON fits the expected `Snapshot` structure before the investigator follows any trace links. The command line can skip HTTP and call the same [engine](src/incident_investigator/engine.py) directly.

### How do the rules avoid blaming checkout?

The [Python analyst](src/incident_investigator/analyst.py) finds failed or slow requests and follows their child spans. If a child failed, the parent may simply be passing the error upstream. The analyst skips that parent as a suspect.

For a failed span, the rules also require an error log or an anomalous metric from the same service. Here, every sampled payment request failed. The previous window had no payment sample, so we can't quantify a change for payment itself.

Exactly one service qualifies. The [saved report](examples/reports/demo-rules.json) names **payment** and cites span `T37062446f2576902`. Find that ID in both the snapshot and report to see how a claim leads back to its source.

We now know where the token was rejected. We still don't know whether checkout sent a bad token or payment rejected a valid one. This is where an engineer reaches for the team's guides.

## 3. Retrieve the right runbook

The rules combine the payment observations into a search query and filter by service. The report cites [a passage on charge failures](examples/runbooks/payment/errors.md) that suggests comparing affected requests across releases and replicas. That gives the engineer a next check.

When a language model uses retrieved passages to generate its answer, the technique is called **retrieval-augmented generation (RAG)**. The same search works independently of a model, which lets us test it in isolation.

### From Markdown to a citation

[The indexer](src/incident_investigator/knowledge/__init__.py) keeps each section's heading and splits long sections into 180-word passages with 24 words of overlap. The overlap keeps context across consecutive passages. A hash of the relative file path and passage text gives each passage a stable ID, so unchanged passages can reuse their embeddings.

```mermaid
flowchart TD
    Q["Query from payment evidence"] --> K["SQLite BM25"]
    Q --> V["FastEmbed or Pinecone"]
    K -->|Keyword ranking| F["Merge by rank"]
    V -->|Vector ranking| F
    F -->|Hybrid| P["Up to three citable passages"]
    F -->|Optional| R["Rerank the shortlist"]
    R --> P
```

The diagram shows **hybrid search**. The dashboard uses the keyword branch alone by default.

**SQLite FTS5** indexes words. Its BM25 ranking is useful when an error code or service name appears verbatim. But a query for “card declined” might miss a guide titled “authorization rejected.”

**Embeddings** represent text as vectors so related wording can match. [FastEmbed](src/incident_investigator/knowledge/providers.py) computes vectors locally and our code compares them by cosine similarity. **Pinecone** handles embedding and vector search remotely. Even with Pinecone, SQLite still supplies keyword matches.

### Why combine rankings instead of scores?

BM25 scores and vector similarities use different scales. [Reciprocal rank fusion](src/incident_investigator/knowledge/ranking.py) gives a passage `1 / (60 + rank)` for each list it appears in. Second place in both lists earns about 0.032, enough to beat first place in only one list at about 0.016.

A neural **reranker** can then read each shortlisted passage together with the query. This extra work needs to earn its place. Across [20 test queries](docs/evaluation.md), hosted reranking increased median hybrid search time from **268 to 502 ms** without improving how many expected sources appeared in the top three.

## 4. Let a model choose the next check

We now have tools for gathering evidence and searching guides. The next design choice is **who decides which tool to call next**.

In `fixed` mode, Python gathers a packet and asks a model to interpret it once. That's how we produced the [saved Codex report for case 09](examples/reports/demo-codex.json). In `single` mode, the model can change direction after each result.

**The dashboard also runs live agents.** Start the server with credentials loaded, choose **AI · single agent** or **AI · specialist team**, select the harness and runbook search, then click **Investigate**. FastAPI starts a background investigation using the same engine as the CLI. The browser polls its status and displays the validated report, evidence and tool activity when it finishes. Keys stay on the server.

The [dashboard setup guide](docs/setup.md#run-ai-investigations-from-the-dashboard) shows how to configure Gemini or OpenAI. If the provider fails, the dashboard reports the error. **Save inputs** lets you retry later with the same evidence.

### How do uploaded guides reach an agent?

[Each guided investigation](src/incident_investigator/guided.py) builds a temporary SQLite index for its own guides. With **Pinecone hybrid**, the server also writes passages to a unique namespace and checks that a passage is searchable before starting the model. The MCP server uses that same namespace. When the job ends, even on failure, the app requests deletion of the uploaded passages. Cleanup is best effort.

### How a tool call works

[Model Context Protocol (MCP)](src/incident_investigator/tools.py) lets the agent discover the available operations and their arguments. Our MCP server runs as a local Python subprocess. The SDK communicates with it over standard input and output. The server reads the same snapshot and runbook index the rules use.

Here's one possible investigation of the checkout failure. The arrows illustrate the interaction, separate from the saved fixed report.

```mermaid
sequenceDiagram
    participant M as Model
    participant H as Agent harness
    participant T as MCP server
    H->>T: Discover allowed tools
    T-->>H: Tool names and argument schemas
    H->>M: Incident and available tools
    M->>H: Request search_traces for checkout
    H->>T: Run search_traces
    T-->>H: Matching spans and trace IDs
    H->>M: Return observations
    M->>H: Request get_trace for demo-order-09
    H->>T: Run get_trace
    T-->>H: Related spans including payment
    H->>M: Return evidence with IDs
    M-->>H: Choose another check or submit report
```

The **model** chooses the next check. The **harness** runs that check, sends the result back to the model and decides when to stop. Our [Python orchestrator](src/incident_investigator/agents/__init__.py) can run the same role with the OpenAI Agents SDK or [Google Antigravity](src/incident_investigator/agents/antigravity.py). Both can ask Gemini to make the decisions.

We needed Gemini to use tools and finish with structured data. After the first tool result, we expose a final function called `submit_report` in OpenAI Agents or `finish` in Antigravity. Pydantic checks the arguments before the engine inspects the citations.

## 5. Divide the investigation among specialists

A single agent can use all five tools for up to 12 model turns. We wanted to know whether three narrower investigations would give a lead better evidence to work with.

```mermaid
flowchart TD
    A["Same incident brief"] --> M["Metrics · 4 turns"]
    A --> T["Requests · 6 turns"]
    A --> K["Knowledge · 4 turns"]
    M -->|Metric changes| L["Lead · 7 turns"]
    T -->|Traces and logs| L
    K -->|Suggested checks| L
    L --> V["Verify citations and return report"]
```

The [role definitions](src/incident_investigator/agents/roles.py) restrict what each specialist can see through its tools.

- **Metrics** uses `query_metrics` to look for changes across services.
- **Requests** uses `search_traces`, `get_trace` and `search_logs` to reconstruct a failed request.
- **Knowledge** uses `search_knowledge` to look for relevant guides.

Python starts the three conversations concurrently with `asyncio.TaskGroup`. Each returns a `Finding` containing observations, evidence IDs and uncertainties. Once all three finish, the lead gets these findings and access to all five tools. It can reopen the payment trace before accepting a specialist's interpretation.

Concurrency doesn't guarantee a faster answer. During the Gemini benchmark, the specialists shared a 15-second request interval. Their conversations could overlap, but model requests still had to wait their turn.

### How do we keep four agents accountable?

Each role has a separate MCP session. If each process counted its own tool calls, the team could exceed the investigation budget. Instead, a temporary [SQLite journal](src/incident_investigator/tools.py) reserves a slot in a transaction before each call. All roles share a limit of **25 evidence calls**.

The journal also records the returned rows. Unlike the persistent runbook index, it belongs to one investigation. The [validator](src/incident_investigator/engine.py) rejects unseen citation IDs and requires a likely diagnosis to cite telemetry from the named service. A guide about payment alone can't justify blaming payment.

The check has a limit. A model can cite a real payment error and still misinterpret it. To measure that, we need cases where we know the expected answer.

## 6. Test whether delegation helped

Switch the dashboard to [case 07](examples/incidents/07.json). Inventory and shipping both failed under checkout. The sample can't separate their effects. The expected answer is **inconclusive**, with no service named.

We ran both modes with the OpenAI Agents SDK and Pinecone hybrid search on eight synthetic incidents with [labels](benchmarks/incidents.json) kept outside the tools. The [scorer](src/incident_investigator/benchmark.py) checks the service and diagnosis status, then checks whether fault reports cite a labeled signal. Rejected reports count as misses.

| Gemini 3.1 Flash Lite | Single | Team |
| --- | ---: | ---: |
| Correct service and status | 5/8 | 5/8 |
| Correctly withheld a diagnosis | 0/3 | 0/3 |
| Reports rejected by validation | 3 | 2 |
| Model requests on five matched fault cases | 46 | 88 |
| Tokens on those five cases | 83,301 | 113,655 |

**Both modes found all five faults.** Neither correctly withheld a diagnosis on the other three incidents. On the ambiguous cases, five reports failed validation and one passed while blaming the wrong service. The Python rules matched all eight development labels. We need independent cases before drawing broader conclusions.

The [comparison runner](scripts/compare_agents.py) saves progress after each outcome. The [saved results](benchmarks/results/agents-gemini.json) include one additional valid but incorrect team report. The two usage rows count only the five incidents with valid reports from both modes. They exclude failed attempts. See the [evaluation notes](docs/evaluation.md) for scoring and retrieval results.

### Would a different harness help?

We added [32 new synthetic incidents](benchmarks/heldout/incidents.json) to test whether changing the software that runs the agent changes the diagnosis. For each incident, we run one agent and a team under each SDK. Both use **Gemini 3.1 Flash Lite**, the same Pinecone hybrid search, evidence, role budgets and scoring rules.

**Partial live results · 22 of 128 investigations saved.** Gemini's daily free-tier limit paused the run. Each row counts only incidents that both harnesses finished in that mode. The teams finished case 15 first, which gives them one extra pair.

| Correct service and status | OpenAI Agents SDK | Google Antigravity SDK |
| --- | ---: | ---: |
| Single agent | 2/5 | 2/5 |
| Team of specialists and a lead | 2/6 | 3/6 |

One case separates the teams. That's too little evidence to recommend a harness. In [case 14](benchmarks/heldout/snapshots/14.json), both teams cited relevant PostgreSQL evidence, yet neither matched the diagnosis. Finding a signal and identifying the cause are separate skills.

The [deterministic rules](benchmarks/results/rules-heldout.json) finished all 32 cases and matched 28 using local search. The [live results](benchmarks/results/harnesses-gemini.json) cover a smaller sample. [Follow a case through both SDKs](docs/harnesses.md) to see how the adapter works, how we score rejected reports and how to reproduce the experiment.

### What did we verify on the Docker demo?

The synthetic benchmarks measure diagnosis quality against known labels. The [Docker tests](docs/telemetry.md#guided-dashboard-test) check whether the investigator can collect evidence from running services.

- **Captured replay.** Local rules and a [saved Codex analysis](examples/reports/demo-codex.json) both identified payment in case 09.
- **Fresh dashboard capture.** The OpenTelemetry Demo produced **100 spans, 32 logs and 16 metrics**. A separate MCP check retrieved the payment guide from six passages indexed in Pinecone.
- **Live AI attempt.** The Gemini specialist team called tools through the OpenAI Agents SDK, then hit the daily quota before producing a validated report. We verified report export and reimport with local rules. The live AI export remains unverified.

### Run the offline checks

From the repository root, run the same checks used for the local baselines in [CI](.github/workflows/ci.yml).

```sh
uv sync --frozen --no-editable
.venv/bin/pytest -q
.venv/bin/investigator benchmark --out .investigator/results.json
.venv/bin/investigator evaluate-retrieval --out .investigator/retrieval.json
```

The [dashboard tests](tests/test_dashboard_agents.py) exercise the API, SDK, MCP subprocess and citation checks using scripted model replies. The two evaluation commands score deterministic rules and local runbook search. None of these commands call a live model.

## 7. Debug the investigator itself

OpenTelemetry has a second job here. The store's trace explains why an order failed. The investigator's own trace explains where the investigation spent time.

```sh
uv run investigator run examples/incidents/09.json \
  --out .investigator/report.json --trace .investigator/spans.jsonl
```

This runs the local rules. The [trace exporter](src/incident_investigator/tracing.py) writes one span per line. Look for the outer `investigate` span and the calls inside it. Each tool span records a result count, so you can distinguish a quick empty search from a slow search that found evidence.

In the bundled case 09 replay, `get_trace` returned **17 spans** and `search_knowledge` returned **three passages**. The rules cited just one passage. Retrieval produces candidates, and the investigator decides which ones support the report.

If the report misses payment, check each stage in order.

1. **Is the charge in the snapshot?** Search for `T37062446f2576902`. If it's absent, check capture and span selection.
2. **Did the investigator open the trace?** Inspect `stats.calls` in the report for `get_trace` and its result count. A count alone can't prove the exact span was returned.
3. **Did the diagnosis cite the charge?** Compare `diagnosis.evidence_ids` with the report's evidence. If the right span was cited but the explanation is wrong, inspect how the investigator interpreted it.

That gives you a way to decide what to fix before changing the model, the search index or the capture code.

---

**Next exercise** — [Walk through cases 09 and 07 in Python](docs/walkthrough.md). Start with the parent IDs and predict which service the rules will select before reading the report.

[Connect your app](docs/setup.md) · [Capture a fault](docs/telemetry.md) · [Retrieval experiments](docs/retrieval.md) · [Agent setup](docs/agents.md) · [Evaluation details](docs/evaluation.md) · [Progress log](PROGRESS.md)
