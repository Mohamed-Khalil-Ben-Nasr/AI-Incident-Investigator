# Rebuild the investigator one step at a time

[Back to the story](../README.md)

Use this guide with the repository open. Start with the two replays below. Keep the reports side by side as you follow the code.

Each report records the investigation's tool calls. The optional OpenTelemetry file measures the investigator itself, separate from the checkout trace it examines.

```sh
uv run investigator run examples/incidents/09.json \
  --out .investigator/replay.json --trace .investigator/spans.jsonl
uv run investigator run examples/incidents/07.json --out .investigator/ambiguous.json
```

**Check your replay.** In `replay.json`, look for `diagnosis.service` set to `payment` and the charge span in `diagnosis.evidence_ids`. In `ambiguous.json`, the service is `null`. Spans `T2` and `T3` implicate inventory and shipping. The evidence supports two failures but doesn't tell us which one explains the symptom.

**First exercise.** Open [case 07](../examples/incidents/07.json). Predict what happens if you remove the evidence for one failing dependency in a copy. Replay the copy, compare the cited IDs and explain whether the underlying system changed or only the investigator's view of it.

## 1. Follow a request through Python

![Incident dashboard](dashboard.png)

### What happens when I select Local rules and click Investigate?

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
| 1. Start | [Browser JavaScript](../src/incident_investigator/static/app.js) sends the selected snapshot to `POST /investigate`. Uvicorn runs the [FastAPI app](../src/incident_investigator/api.py). | The browser needs a way to call Python. The [command line](../src/incident_investigator/cli.py) can skip HTTP and call the same engine directly. |
| 2. Check the input | [Pydantic models](../src/incident_investigator/models.py) turn JSON into a typed `Snapshot`. | Capture, replay and the dashboard must agree on the shape of a span before any code follows its parent ID. |
| 3. Start a run | [`engine.run`](../src/incident_investigator/engine.py) creates a run ID, temporary journal and tools, then selects the investigator. | We can swap rules for an agent while keeping the evidence interface and final checks consistent. |
| 4. Gather evidence | [`Tools`](../src/incident_investigator/tools.py) offers five read-only operations. Four look at the snapshot. One searches documentation. | A single interface lets us record exactly what each investigator saw, including which payment spans it fetched. |
| 5. Decide | [`analyst.investigate`](../src/incident_investigator/analyst.py) follows failing requests and looks for corroboration. | Checkout and payment can both report the same failure. Counting errors alone could blame the caller. |
| 6. Verify and display | [`validate_citations`](../src/incident_investigator/engine.py) resolves cited IDs against observed rows. The dashboard renders the report. | A reviewer can open the exact charge behind a claim. An invented span ID fails validation. |

**Why two SQLite databases?** The runbook index persists across runs so unchanged guides can be reused. The journal lives for one investigation so a citation from yesterday's run cannot pass just because it was seen yesterday. SQLite also coordinates writes from specialist processes. When the temporary directory disappears, the exported report still contains the cited evidence and call history.

### How do the rules decide?

Imagine that checkout and its payment call both failed. The rules skip a parent with a failing child and inspect the downstream operation. They then ask how much independent support there is for each suspect.

| What the trace shows | Additional evidence required by the rules |
| --- | --- |
| Failed operation, even one as fast as 1.1 ms | A matching error log **or** an anomalous metric for that service |
| Successful operation taking at least 500 ms | A matching error log **and** an anomalous metric |
| Successful operation under 500 ms | Ignored as a candidate |

Exactly one qualifying service gives a likely diagnosis. With zero or several, the rules return `inconclusive`. These are design choices you can test. A service with a normal response time of 20 ms could be in serious trouble at 400 ms and escape the slow-operation check. That limitation is a reason to compare against other approaches.

## 2. Add a searchable runbook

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

Suppose the alert says “card declined” and the guide says “authorization rejected.” A keyword search may miss the guide. An embedding model maps each passage and the query to lists of numbers so similar meanings can rank close together. Here are the three ways the [retrieval code](../src/incident_investigator/knowledge/providers.py) can handle the search.

| Backend | What runs where | Why choose it? |
| --- | --- | --- |
| `local` | SQLite FTS5 indexes words and BM25 ranks matches. Optional character trigrams compare overlapping pieces of text. | Fast offline baseline. Trigrams help with spelling overlap but have no learned understanding of meaning. |
| `fastembed` | A local model embeds text. Python compares the query with every eligible vector using cosine similarity. | Learn semantic search without a hosted index. Scanning every vector gets more expensive as the collection grows. |
| `pinecone` | A hosted index embeds and searches documents. SQLite still handles the keyword side of hybrid search. | Offload vector search and embedding inference. Each remote query adds network latency and sends data to a provider. |

**Why rerank after searching?** Search narrows the corpus to a shortlist. A neural reranker reads the query and each candidate together, which lets it judge their relationship in more detail. Doing that for every passage would be expensive. It also can't recover a guide that never made the shortlist.

Try the default local keyword search first. Then compare the [measured retrieval strategies](retrieval.md).

```sh
uv run investigator search "payment request rejected" --service payment
```

On the bundled runbooks, the first keyword result is [payment database pool exhaustion](../examples/runbooks/payment/pool.md). It mentions payment requests, but the failed charge says nothing about waiting for a database connection. Before accepting that explanation, look for pool saturation or slow connection acquisition. **Search gives you hypotheses. Telemetry helps you test them.**

## 3. Give the model control of the investigation

The **model** chooses what to ask next. The **harness** is the code that sends requests, enforces tool permissions and turn limits, returns observations to the model and accepts a structured answer. We use the OpenAI Agents SDK for orchestration. The live comparison used Gemini through Google's OpenAI-compatible endpoint. No model weights were trained.

| Mode | Who chooses the evidence? | What this lets us test |
| --- | --- | --- |
| `rules` | Python follows trace relationships and checks logs and metric changes. | How far explicit logic gets us without a model |
| `fixed` | Python prepares the same kinds of evidence for one model response. | Whether the model can interpret a supplied packet |
| `single` | One lead chooses tools for up to 12 turns. | Whether following leads helps |
| `multi` | Three specialists investigate concurrently, then a lead reviews their findings. | Whether dividing the work justifies more calls |

### Which part is actually AI?

- **The model** reads the available evidence and generates a tool request or diagnosis. Gemini and OpenAI are alternative providers. The saved Codex example used the [Codex CLI](../src/incident_investigator/codex.py) with evidence already selected by Python.
- **The OpenAI client** sends requests to the configured provider. Google accepts the compatible request format, which is why you see OpenAI imports in a Gemini experiment.
- **The [Agents SDK and orchestration code](../src/incident_investigator/agents/__init__.py)** manage conversations and repeat the call, tool execution and response cycle. Python decides which specialists start and when the lead receives their findings.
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

| [Role](../src/incident_investigator/agents/roles.py) | Allowed tools | Turn limit |
| --- | --- | ---: |
| Metrics | `query_metrics` compares measurements with baselines | 4 |
| Requests | `search_traces` finds requests, `get_trace` follows one, `search_logs` finds messages | 6 |
| Knowledge | `search_knowledge` retrieves runbook passages | 4 |
| Lead | All five tools | 7 |

A model turn can request several tools. A shared SQLite journal records what tools returned and enforces **25 evidence calls per investigation** across processes. The team gets up to 21 model turns total. Gemini requests share a 15-second pacing interval, so concurrent specialists still wait for their turn to send requests.

### What makes an answer acceptable?

The [engine](../src/incident_investigator/engine.py) checks the proposed report against the journal. A report needs a finding, a next check and at least one successful tool call. Every citation must resolve to evidence the tools returned. A `likely` diagnosis must cite telemetry from the named service. An `inconclusive` diagnosis must leave `service` null.

A real payment citation could still accompany a wrong explanation. A reviewer needs to check whether the evidence supports the claim. The investigator suggests next checks and has no tool for changing the application.

## 4. Review the result

### How would I debug a wrong answer?

1. **Capture** — Is the failed span even in the JSON? If it was dropped, inspect the time window and span selection.
2. **Investigation** — Is the span in the snapshot but missing from the citations? A missing citation alone doesn't tell you whether the investigator saw it. Check the tool calls and service filters. For a missing guide, try the same query with `investigator search`.
3. **Decision** — Did the investigator see the right evidence and still blame checkout? Inspect the rules or agent instructions. Improving the vector index won't fix a misread span.
4. **Evaluation** — Did the report pass validation but disagree with the expected answer? Check the [scorer](../src/incident_investigator/benchmark.py) and label. Citation checks and diagnosis accuracy answer different questions.
5. **Performance** — Did the right answer take too long? The [OpenTelemetry exporter](../src/incident_investigator/tracing.py) records spans for the investigation itself. Compare tool timings with total runtime before blaming retrieval.

| Read in order | Question to answer before moving on |
| --- | --- |
| 1. [Schemas](../src/incident_investigator/models.py) and [case 09](../examples/incidents/09.json) | Which fields came from the operator? Which came from telemetry? |
| 2. [CLI](../src/incident_investigator/cli.py) and [engine](../src/incident_investigator/engine.py) | Where does a snapshot become an investigation? |
| 3. [Tools](../src/incident_investigator/tools.py) and [rules](../src/incident_investigator/analyst.py) | Why skip a failed parent span when its child also failed? |
| 4. [Index](../src/incident_investigator/knowledge/__init__.py) and [ranking](../src/incident_investigator/knowledge/ranking.py) | How does a Markdown heading become a citable search result? |
| 5. [Roles](../src/incident_investigator/agents/roles.py) and [orchestration](../src/incident_investigator/agents/__init__.py) | What can a specialist decide? What does Python enforce? |
| 6. [Scorer](../src/incident_investigator/benchmark.py) and [comparison runner](../scripts/compare_agents.py) | How could a valid report still score a miss? |

[Compare the experiments](evaluation.md) · [Connect another app](setup.md)
