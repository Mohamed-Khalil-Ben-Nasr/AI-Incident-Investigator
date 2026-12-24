# AI Incident Investigator

A customer sees **“Checkout failed.”** Which service should the on-call engineer investigate first? This Python project follows a request across services, looks up troubleshooting guides and produces a diagnosis you can check against the original evidence.

[Try the demo](#try-the-demo) · [Follow one order](#follow-one-order) · [Map the components](#how-the-pieces-fit-together) · [Understand the agents](#how-the-agents-investigate) · [Connect your system](#connect-your-system) · [Read the results](#what-the-tests-tell-us) · [Study the code](#study-the-code)

## Try the demo

Start with a saved failure from the OpenTelemetry Demo, an ecommerce application we ran locally in Docker. You can replay it with Python 3.12+ and [uv](https://docs.astral.sh/uv/). The first run installs dependencies. Replay needs no API keys, containers or model downloads.

```sh
git clone https://github.com/Mohamed-Khalil-Ben-Nasr/AI-Incident-Investigator.git
cd AI-Incident-Investigator
uv run --frozen --no-editable investigator serve
```

1. Open [the dashboard](http://127.0.0.1:8000) and choose **Saved Codex report · OpenTelemetry Demo**. You're reading a previous model response.
2. Click the payment charge in the trace. Find the error message and duration. Would you investigate a slow payment processor first?
3. Select **Run locally**. This runs Python rules against the same evidence. Compare the two explanations.
4. Try case **07**. Look for two failing dependencies and see why the rules decline to pick one.

![Dashboard showing the diagnosis, clickable evidence, trace timeline and tool calls](docs/dashboard.png)

## Follow one order

We enabled a payment fault in the demo and generated traffic. The investigator received the symptom, service and time window. We kept the fault setting out of its input.

```mermaid
sequenceDiagram
    participant C as Customer
    participant O as Checkout
    participant P as Payment
    C->>O: Place order
    O->>P: Charge
    P-->>O: Invalid token
    O-->>C: Order failed
```

Read the diagram from the bottom up to investigate. The customer sees an order failure. Checkout reports a failed charge. What did payment itself observe?

| Question | Evidence in [case 09](examples/incidents/09.json) | What we learn |
| --- | --- | --- |
| Did anything change? | Checkout's sampled error rate rose from 0% to 18.57%. | The symptom shows up across requests. |
| Where did this order go? | Trace `demo-order-09` includes a failed payment charge under checkout. | Checkout propagated a downstream failure. |
| Was payment slow? | The charge operation returned `Invalid token` in 1.1 ms. | A fast rejection fits this order better than a timeout. |
| Why was the token invalid? | The sample lacks the token configuration and enough comparison requests. | Check validation logs and compare successful charges before assigning blame. |

**Check the answer yourself.** Search for `T37062446f2576902` in the [snapshot](examples/incidents/09.json) and the [saved Codex report](examples/reports/demo-codex.json). It's the same payment operation. Follow its `parent_id` to see the enclosing call. A *span* records one operation. A *trace* connects spans belonging to one request.

The [capture notes](docs/telemetry.md) explain a bug we found here. Keeping the first 64 spans dropped the failed charge. The selector now prioritizes errors and their callers. If capture loses a critical observation, even a very good model can't inspect it.

## How the pieces fit together

If you're learning to build this, start with the smallest useful question. **Given a file describing a failed order, can a Python function name a suspect and show its work?** Everything else makes that function easier to feed, extend, inspect or test.

### What happens when I click Run locally?

```mermaid
flowchart TD
    UI["Browser sends a snapshot"] --> API["FastAPI checks the input with Pydantic"]
    API --> E["Engine starts one investigation"]
    CLI["CLI reads a snapshot from disk"] --> E
    E --> A["Python rules choose checks"]
    A --> T["Evidence tools"]
    S["Snapshot with spans, metrics and logs"] --> T
    K["SQLite runbook index"] --> T
    T -->|Observations| A
    T -->|Record returned IDs and data| J["Temporary journal"]
    A --> D["Proposed diagnosis"]
    D --> V["Engine validates citations"]
    J --> V
    V --> R["Report with evidence and call history"]
```

Follow the payment span through these steps. You can pause at any row and open the code that handles it.

| Step | Component and responsibility | Why it matters |
| --- | --- | --- |
| 1. Start | [Browser JavaScript](src/incident_investigator/static/app.js) sends the selected snapshot to `POST /investigate`. Uvicorn runs the [FastAPI app](src/incident_investigator/api.py). | The browser needs a way to call Python. The [command line](src/incident_investigator/cli.py) can skip HTTP and call the same engine directly. |
| 2. Check the input | [Pydantic models](src/incident_investigator/models.py) turn JSON into a typed `Snapshot`. | Capture, replay and the dashboard must agree on the shape of a span before any code follows its parent ID. |
| 3. Start a run | [`engine.run`](src/incident_investigator/engine.py) creates a run ID, temporary journal and tools, then selects the investigator. | We can swap rules for an agent while keeping the evidence interface and final checks consistent. |
| 4. Gather evidence | [`Tools`](src/incident_investigator/tools.py) offers five read-only operations. Four look at the snapshot. One searches documentation. | A single interface lets us record exactly what each investigator saw, including which payment spans it fetched. |
| 5. Decide | [`analyst.investigate`](src/incident_investigator/analyst.py) follows failing requests and looks for corroboration. | Checkout and payment can both report the same failure. Counting errors alone could blame the caller. |
| 6. Verify and display | [`validate_citations`](src/incident_investigator/engine.py) resolves cited IDs against observed rows. The dashboard renders the report. | A reviewer can open the exact charge behind a claim. An invented span ID fails validation. |

**Why two SQLite databases?** The runbook index persists across runs so unchanged guides can be reused. The journal lives for one investigation so a citation from yesterday's run cannot pass just because it was seen yesterday. SQLite also coordinates writes from specialist processes. When the temporary directory disappears, the exported report still contains the cited evidence and call history.

### How do the rules decide?

Imagine that checkout and its payment call both failed. The rules skip a parent with a failing child and inspect the downstream operation. They then ask how much independent support there is for each suspect.

| What the trace shows | Additional evidence required by the rules |
| --- | --- |
| Failed operation, even one as fast as 1.1 ms | A matching error log **or** an anomalous metric for that service |
| Successful operation taking at least 500 ms | A matching error log **and** an anomalous metric |
| Successful operation under 500 ms | Ignored as a candidate |

Exactly one qualifying service gives a likely diagnosis. With zero or several, the rules return `inconclusive`. These are design choices you can test. A service with a normal response time of 20 ms could be in serious trouble at 400 ms and escape the slow-operation check. That limitation is a reason to compare against other approaches.

## Where the evidence comes from

The project separates **what happened during this incident** from **what engineers know about this system**. They change at different rates and answer different questions.

```mermaid
flowchart TB
    subgraph Incident["For each incident"]
        A["Symptom, service and time window"] --> B["Capture telemetry"]
        T["Jaeger, Prometheus and OpenSearch"] --> B
        B --> C["Snapshot JSON"]
    end
    subgraph Docs["When documentation changes"]
        D["Markdown runbooks"] --> E["Split and index passages"]
        E --> F["Searchable runbooks"]
    end
    C --> G["Read-only evidence tools"]
    F --> G
    G --> H["Rules or model investigation"]
    H --> I["Validate report and citations"]
    I --> J["Inspect report and evidence"]
```

**Capture.** Docker Compose runs the demo services and their monitoring infrastructure together. OpenTelemetry instrumentation produces signals as requests move between services. The [capture adapters](src/incident_investigator/telemetry/__init__.py) use HTTPX to query three different systems and convert the responses into observations with unique IDs.

| Question | Where we look | What would be missing without it? |
| --- | --- | --- |
| Is this unusual? | [Prometheus](src/incident_investigator/telemetry/prometheus.py) compares metrics with the previous equal-length window. | One failed request can't tell you whether the error rate jumped across the service. |
| Which downstream call failed? | [Jaeger](src/incident_investigator/telemetry/jaeger.py) supplies spans, their parent IDs and candidate services. | An error-rate chart alone can't connect this checkout to this payment call. |
| What did the service report? | [OpenSearch](src/incident_investigator/telemetry/opensearch.py) supplies log messages, sometimes linked by trace ID. | A span may record only a failure flag. Logs can add an exception or a more specific reason. |

**Replay.** The snapshot freezes those observations. Both agents can investigate the same failure even after the application recovers. During replay, telemetry queries read that file. A live model run can still use a saved snapshot.

**Runbook search.** A runbook is a troubleshooting guide, like [this payment guide](examples/runbooks/payment/authorization.md). A guide might suggest checking for a timeout. The 1.1 ms rejection is why we'd question that explanation here.

### How retrieval works

Retrieval-augmented generation (RAG) lets the model consult relevant passages while writing its answer. The vectors represent runbook passages. The incident measurements stay in the snapshot.

```mermaid
flowchart TD
    Q["Search for payment request rejected"] --> B["SQLite BM25 for exact terms"]
    Q --> V["Vector search for related wording"]
    B --> R["Merge by rank"]
    V --> R
    R -->|Hybrid| P["Up to three passages with citation IDs"]
    R -->|Optional| X["Rerank candidates"]
    X --> P
```

1. **Index.** Preserve Markdown headings and split long sections into 180-word windows with 24 words of overlap. Hash the path and text to identify each passage. Reuse unchanged passages and remove stale ones.
2. **Search.** BM25 rewards matching terms like an error code. Dense search uses embeddings to find related wording. Choose FastEmbed locally or Pinecone for hosted embeddings and vector search.
3. **Merge.** The scores use different scales. Reciprocal rank fusion adds `1 / (60 + rank)` for each list a passage appears in. A passage ranked second in both lists can beat a passage ranked first in just one.
4. **Return.** Optionally rerank the candidates against the query. The agent can cite the resulting passages and check their suggestions against telemetry.

### Where does the vector database fit?

Suppose the alert says “card declined” and the guide says “authorization rejected.” A keyword search may miss the guide. An embedding model maps each passage and the query to lists of numbers so similar meanings can rank close together. Here are the three ways the [retrieval code](src/incident_investigator/knowledge/providers.py) can handle the search.

| Backend | What runs where | Why choose it? |
| --- | --- | --- |
| `local` | SQLite FTS5 indexes words and BM25 ranks matches. Optional character trigrams compare overlapping pieces of text. | Fast offline baseline. Trigrams help with spelling overlap but have no learned understanding of meaning. |
| `fastembed` | A local model embeds text. Python compares the query with every eligible vector using cosine similarity. | Learn semantic search without a hosted index. Scanning every vector gets more expensive as the collection grows. |
| `pinecone` | A hosted index embeds and searches documents. SQLite still handles the keyword side of hybrid search. | Offload vector search and embedding inference. Each remote query adds network latency and sends data to a provider. |

**Why rerank after searching?** Search narrows the corpus to a shortlist. A neural reranker reads the query and each candidate together, which lets it judge their relationship in more detail. Doing that for every passage would be expensive. It also can't recover a guide that never made the shortlist.

Try the default local keyword search first. Then compare the [measured retrieval strategies](docs/retrieval.md).

```sh
uv run investigator search "payment request rejected" --service payment
```

On the bundled runbooks, the first keyword result is [payment database pool exhaustion](examples/runbooks/payment/pool.md). It mentions payment requests, but the failed charge says nothing about waiting for a database connection. Before accepting that explanation, look for pool saturation or slow connection acquisition. **Search gives you hypotheses. Telemetry helps you test them.**

## How the agents investigate

The **model** chooses what to ask next. The **harness** is the code that sends requests, enforces tool permissions and turn limits, returns observations to the model and accepts a structured answer. We use the OpenAI Agents SDK for orchestration. The live comparison used Gemini through Google's OpenAI-compatible endpoint. No model weights were trained.

| Mode | Who chooses the evidence? | What this lets us test |
| --- | --- | --- |
| `rules` | Python follows trace relationships and checks logs and metric changes. | How far explicit logic gets us without a model |
| `fixed` | Python prepares the same kinds of evidence for one model response. | Whether the model can interpret a supplied packet |
| `single` | One lead chooses tools for up to 12 turns. | Whether following leads helps |
| `multi` | Three specialists investigate concurrently, then a lead reviews their findings. | Whether dividing the work justifies more calls |

### Which part is actually AI?

- **The model** reads the available evidence and generates a tool request or diagnosis. Gemini and OpenAI are alternative providers. The saved Codex example used the [Codex CLI](src/incident_investigator/codex.py) with evidence already selected by Python.
- **The OpenAI client** sends requests to the configured provider. Google accepts the compatible request format, which is why you see OpenAI imports in a Gemini experiment.
- **The [Agents SDK and orchestration code](src/incident_investigator/agents/__init__.py)** manage conversations and repeat the call, tool execution and response cycle. Python decides which specialists start and when the lead receives their findings.
- **MCP** connects the agent loop to the same evidence functions the rules call directly. It describes the available operations and their arguments so each specialist can discover its permitted tools. The model never needs database credentials to ask for a trace.

### One agent's tool loop

Model Context Protocol (MCP) gives the SDK a standard way to discover and call our Python tools. The server runs locally and communicates over standard input and output. Here's one possible investigation, illustrated using the checkout example. The saved Codex report used a fixed packet.

```mermaid
sequenceDiagram
    participant M as Model
    participant H as SDK harness
    participant S as MCP server
    H->>M: Checkout failures and available tools
    M->>H: Request search_traces for checkout
    H->>S: Call search_traces
    S-->>H: Matching spans and trace IDs
    H->>M: Return observations
    M->>H: Request get_trace for demo-order-09
    H->>S: Call get_trace
    S-->>H: Payment charge and related spans
    H->>M: Return evidence IDs and observations
    M-->>H: Submit diagnosis or request more evidence
```

### What changes with multiple agents?

Each specialist has its own conversation and tool permissions. The lead gets observations, citations and uncertainties from all three. It can reopen evidence before writing the answer.

| [Role](src/incident_investigator/agents/roles.py) | Allowed tools | Turn limit |
| --- | --- | ---: |
| Metrics | `query_metrics` compares measurements with baselines | 4 |
| Requests | `search_traces` finds requests, `get_trace` follows one, `search_logs` finds messages | 6 |
| Knowledge | `search_knowledge` retrieves runbook passages | 4 |
| Lead | All five tools | 7 |

A model turn can request several tools. A shared SQLite journal records what tools returned and enforces **25 evidence calls per investigation** across processes. The team gets up to 21 model turns total. Gemini requests share a 15-second pacing interval, so concurrent specialists still wait for their turn to send requests.

### What makes an answer acceptable?

The [engine](src/incident_investigator/engine.py) checks the proposed report against the journal. A report needs a finding, a next check and at least one successful tool call. Every citation must resolve to evidence the tools returned. A `likely` diagnosis must cite telemetry from the named service. An `inconclusive` diagnosis must leave `service` null.

A real payment citation could still accompany a wrong explanation. A reviewer needs to check whether the evidence supports the claim. The investigator suggests next checks and has no tool for changing the application.

## Connect your system

You supply the troubleshooting guides and access to telemetry. The incident description tells the investigator where to start. You can also export a [compatible snapshot](src/incident_investigator/models.py) yourself and skip capture.

1. Put Markdown guides under service folders such as `my-runbooks/payment/errors.md`. Use a separate database per corpus. Indexing synchronizes the contents, including removing passages that disappear.
2. Configure `JAEGER_URL`, `PROMETHEUS_URL` and `OPENSEARCH_URL`. The adapters expect the demo's metric names, log schema and API conventions. Check [the expected formats](docs/telemetry.md#connect-an-existing-service) before using another deployment. Authentication or different schemas may require adapter changes.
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

Open the report with **Open JSON** in the dashboard. This example runs local rules and local search. The CLI synchronizes the index on subsequent runs. For a repeatable practice environment, [inject and restore a demo fault in Docker](docs/telemetry.md#reproduce-the-fault).

<details>
<summary>Run a live agent with Gemini and Pinecone</summary>

Follow the [Pinecone setup](docs/retrieval.md#optional-pinecone-setup) and [Gemini setup](docs/agents.md#gemini-free-tier-setup). Keep credentials in the ignored `.env`. Hosted services can incur charges and receive incident data or documents. Review inputs for secrets first. Use a dedicated demo namespace for the bundled runbooks.

```sh
uv run --env-file .env investigator run examples/incidents/09.json \
  --provider gemini --mode single --retrieval pinecone --variant hybrid \
  --out .investigator/agent.json
```

Change `single` to `multi` to try the team. The dashboard displays the exported report. Its **Run locally** button always uses rules. The [agent guide](docs/agents.md) also covers OpenAI Responses, Codex CLI, timeouts, diagnostics and resuming comparisons.

</details>

## What the tests tell us

**Can we collect real signals?** Case 09 came from a controlled fault in a Docker deployment with generated traffic. The [rules report](examples/reports/demo-rules.json) and [fixed Codex report](examples/reports/demo-codex.json) both identified payment. We evaluated the agents separately on eight synthetic cases.

**Can we find the right guide?** We tested 20 queries over 16 runbooks split into 32 passages. Recall@3 measures how much of the expected documentation appeared in the first three passages. MRR@5 rewards putting the first relevant result near the top.

| [Retrieval results](benchmarks/results/retrieval-pinecone.json) | Recall@3 | MRR@5 | Median query |
| --- | ---: | ---: | ---: |
| SQLite BM25 | 1.000 | 0.942 | 0.14 ms |
| Pinecone dense | 0.975 | 0.975 | 271 ms |
| Hybrid | 1.000 | 0.950 | 268 ms |
| Hybrid with hosted reranking | 1.000 | 0.942 | 502 ms |

Reranking nearly doubled median hybrid search time without improving either score. BM25 alone also found every expected source in the top three on this small set. [Local neural measurements](docs/retrieval.md#measured-trade-offs) cover FastEmbed and cross-encoder reranking.

**Does delegation help?** Both modes used Gemini 3.1 Flash Lite, Pinecone hybrid search and the same frozen incidents. We kept [the expected answers](benchmarks/incidents.json) outside the agents' tools.

| [Live agent results](benchmarks/results/agents-gemini.json) | Single | Multi |
| --- | ---: | ---: |
| Correct service and status | 5/8 | 5/8 |
| Fault cases citing a labeled signal | 5/5 | 5/5 |
| Correctly declined to diagnose | 0/3 | 0/3 |
| Reports rejected by validation | 3 | 2 |
| Tokens on the five valid fault pairs | 83,301 | 113,655 |
| Model requests on those five pairs | 46 | 88 |

The team used more requests for the same score. Both struggled when the right answer was “insufficient evidence.” Five reports failed validation and one passed while blaming a service incorrectly. Rejections count as misses. [The experiment notes](docs/agents.md#live-gemini-development-comparison) explain earlier timeouts, retries and excluded usage.

The [rules baseline](benchmarks/results/rules.json) matched 8/8 on these development fixtures. The rules explicitly decline to diagnose when zero or multiple services meet their criteria. New fault families and independent labels are needed to judge how well any approach generalizes.

### How would I debug a wrong answer?

1. **Capture** — Is the failed span even in the JSON? If it was dropped, inspect the time window and span selection.
2. **Investigation** — Is the span in the snapshot but missing from the citations? A missing citation alone doesn't tell you whether the investigator saw it. Check the tool calls and service filters. For a missing guide, try the same query with `investigator search`.
3. **Decision** — Did the investigator see the right evidence and still blame checkout? Inspect the rules or agent instructions. Improving the vector index won't fix a misread span.
4. **Evaluation** — Did the report pass validation but disagree with the expected answer? Check the [scorer](src/incident_investigator/benchmark.py) and label. Citation checks and diagnosis accuracy answer different questions.
5. **Performance** — Did the right answer take too long? The [OpenTelemetry exporter](src/incident_investigator/tracing.py) records spans for the investigation itself. Compare tool timings with total runtime before blaming retrieval.

## Study the code

**If you were rebuilding this from scratch**, first load case 09, follow parent IDs and print the failed downstream span. Then add corroboration and make case 07 return no single suspect. Add runbook search once you have a diagnosis to explain. Finally, replace the hardcoded choice of checks with a model and compare both versions on the same snapshots. At each step you have a working program and a specific reason to add the next piece.

Start with a local replay. The report records the investigation's tool calls. The optional OpenTelemetry file measures the investigator itself, separate from the checkout trace it examines.

```sh
uv run investigator run examples/incidents/09.json \
  --out .investigator/replay.json --trace .investigator/spans.jsonl
uv run investigator run examples/incidents/07.json --out .investigator/ambiguous.json
```

| Read in order | Question to answer before moving on |
| --- | --- |
| 1. [Schemas](src/incident_investigator/models.py) and [case 09](examples/incidents/09.json) | Which fields came from the operator? Which came from telemetry? |
| 2. [CLI](src/incident_investigator/cli.py) and [engine](src/incident_investigator/engine.py) | Where does a snapshot become an investigation? |
| 3. [Tools](src/incident_investigator/tools.py) and [rules](src/incident_investigator/analyst.py) | Why skip a failed parent span when its child also failed? |
| 4. [Index](src/incident_investigator/knowledge/__init__.py) and [ranking](src/incident_investigator/knowledge/ranking.py) | How does a Markdown heading become a citable search result? |
| 5. [Roles](src/incident_investigator/agents/roles.py) and [orchestration](src/incident_investigator/agents/__init__.py) | What can a specialist decide? What does Python enforce? |
| 6. [Scorer](src/incident_investigator/benchmark.py) and [comparison runner](scripts/compare_agents.py) | How could a valid report still score a miss? |

**Check your replay.** In `replay.json`, look for `diagnosis.service` set to `payment` and the charge span in `diagnosis.evidence_ids`. In `ambiguous.json`, the service is `null`. Spans `T2` and `T3` implicate inventory and shipping. The evidence supports two failures but doesn't tell us which one explains the symptom.

**First exercise.** Open [case 07](examples/incidents/07.json). Predict what happens if you remove the evidence for one failing dependency in a copy. Replay the copy, compare the cited IDs and explain whether the underlying system changed or only the investigator's view of it.

<details>
<summary>Run the offline checks and reproduce the local baselines</summary>

```sh
uv run pytest -q
uv run investigator benchmark --out .investigator/rules.json
uv run investigator evaluate-retrieval --out .investigator/local.json
```

`uv` manages the Python environment and locked dependencies. Pytest runs the checks. Ruff checks style and common code mistakes. The SDK tests use scripted responses and real MCP subprocesses. They check behavior such as tool permissions and error handling. Live OpenAI model evaluation remains pending API credits. The [FastAPI docs](http://127.0.0.1:8000/docs) are available while the dashboard server runs.

</details>

[Implementation log](PROGRESS.md) · [Agent experiments](docs/agents.md) · [Retrieval guide](docs/retrieval.md) · [Telemetry guide](docs/telemetry.md)
