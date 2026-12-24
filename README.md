# AI Incident Investigator

Investigate a distributed failure from an alert, a service name and a time window. Follow one request across services, compare it with metrics and logs, and inspect the evidence behind each diagnosis.

**Example from the OpenTelemetry Demo** &nbsp;·&nbsp; [Captured incident](examples/incidents/09.json) &nbsp;·&nbsp; [Codex report](examples/reports/demo-codex.json) &nbsp;·&nbsp; [Rules report](examples/reports/demo-rules.json)

Customers reported failed orders. Checkout's sampled error rate rose from 0% to 18.57%. The trace showed that the downstream payment service rejected a charge in 1.1 ms with `Invalid token`. That explains this order's failure. The trace alone cannot tell us why the token was rejected. The [experiment](docs/telemetry.md) used a controlled payment fault in a local Docker deployment.

## Try it in two minutes

Install [uv](https://docs.astral.sh/uv/), then run these commands from a terminal. The project uses Python 3.12+. The first run downloads dependencies. The dashboard needs no Docker, API keys or model downloads.

```sh
git clone https://github.com/Mohamed-Khalil-Ben-Nasr/AI-Incident-Investigator.git
cd AI-Incident-Investigator
uv run --frozen --no-editable investigator serve
```

Open [127.0.0.1:8000](http://127.0.0.1:8000). Choose **Saved Codex report · OpenTelemetry Demo**. Select a citation or trace bar to inspect the observation. Click **Run locally** to compare the rules on the same data. Try case **07** to see when the investigator declines to name a service.

![Investigation dashboard with a cited finding, request trace, tool calls and telemetry](docs/dashboard.png)

## How it works

```mermaid
flowchart LR
    A[Jaeger, Prometheus, OpenSearch] --> B[Capture]
    B --> C[Incident snapshot]
    C --> D[Read-only tools]
    E[Markdown runbooks] --> F[Runbook index]
    F --> D
    D --> G[Rules or fixed evidence]
    D <-->|MCP over stdio| H[OpenAI Agents SDK]
    G --> I[Citation checks]
    H --> I
    I --> J[Report and measurements]
```

1. **Capture once.** The CLI reads a bounded window from three telemetry backends. Every investigator can replay the same snapshot. Benchmark labels stay outside the tools.
2. **Investigate.** Fixed runs get a predetermined packet. An agent can choose which traces to follow and which runbooks to retrieve. The multi-agent mode runs three specialists in parallel and gives a lead agent their findings. A shared SQLite journal enforces a 25-call budget across processes.
3. **Check the report.** The validator rejects evidence IDs absent from tool results. A likely diagnosis must cite telemetry from the named service. These checks establish provenance. A reviewer still needs to judge whether the evidence supports the explanation.

| Path | How to use it | Verification |
| --- | --- | --- |
| Local rules | CLI or dashboard, bundled runbooks | Eight synthetic cases and the Docker capture |
| OpenAI Responses API | `--provider openai --mode fixed` | Scripted HTTP responses |
| Gemini through OpenAI SDK | `--provider gemini --mode fixed`, `single` or `multi` | Eight live single/multi pairs evaluated with Pinecone; [development results](benchmarks/results/agents-gemini.json) |
| OpenAI Agents SDK | `--provider openai --mode single` or `multi` | Scripted HTTP responses with real SDK and MCP subprocesses |
| OpenAI Codex CLI | `--provider codex` with a signed-in CLI | Two saved model runs with fixed evidence |

### Run an investigation

Run commands from the repository root. Open the resulting JSON using **Open JSON** in the dashboard. The local [FastAPI docs](http://127.0.0.1:8000/docs) also expose `POST /investigate` for rules-based analysis.

```sh
uv run investigator run examples/incidents/09.json --out .investigator/report.json --trace .investigator/spans.jsonl
uv run investigator search "payment request rejected" --service payment
```

For agent runs, set `OPENAI_API_KEY` and `OPENAI_MODEL` in your environment. The model must support tool calling and structured outputs. The following command sends retrieved content to OpenAI and may incur charges.

```sh
uv run investigator run examples/incidents/09.json --provider openai --mode single --out .investigator/agent.json
```

See [OpenAI and Gemini modes and limits](docs/agents.md), [runbook search and Pinecone](docs/retrieval.md) and [capturing your own telemetry](docs/telemetry.md). Review telemetry and documents for sensitive content before sending them to hosted services. The dashboard runs on loopback and offers local analysis only. This project does not perform remediation.

## What the benchmarks show

- **Incident replay.** The deterministic baseline matched the expected service and status on [eight synthetic cases](benchmarks/results/rules.json), including three inconclusive cases. These are development fixtures for regression testing. Case 09 is a separate Docker capture. These deterministic results do not measure model accuracy.
- **Runbook search.** On [20 labeled queries](benchmarks/retrieval.json) over 16 runbooks, hybrid BM25 and dense retrieval reached 0.950 MRR@5. Adding a cross-encoder reduced MRR@5 to 0.925 and increased median query time from 3.2 ms to 47.6 ms. [Measurements and limitations](docs/retrieval.md#measured-trade-offs) explain why hybrid is the FastEmbed default.
- **Live Pinecone retrieval.** Provisioned a document index and uploaded 32 passages. On the same 20-query development set, integrated dense search reached 0.975 MRR@5. Hybrid reached 1.000 Recall@3 and 0.950 MRR@5 at a median 268 ms per query. Hosted reranking increased median latency to 502 ms without improving these metrics. [Saved results](benchmarks/results/retrieval-pinecone.json) cover retrieval only. The OpenAI agent comparison is pending API credits after the live pilot returned `credit_balance_exhausted`.
- **Live agent comparison.** On eight synthetic development incidents with Gemini and Pinecone, both single and multi matched 5/8 service/status labels and found labeled signals on all five fault cases. Neither correctly abstained on the three inconclusive cases. Invalid reports count as misses (three single, two multi). There was no measured quality gain from multi-agent orchestration. [Results and limitations](docs/agents.md#live-gemini-development-comparison) include usage, timing and previous failures.

For a live comparison, [start with one single-agent and multi-agent pair](docs/agents.md#compare-single-and-multi-on-the-same-incidents). The script saves each report separately so you can review usage before running more cases.

```sh
uv run pytest -q
uv run investigator benchmark --out .investigator/rules.json
uv run investigator evaluate-retrieval --out .investigator/local.json
# Optional. Downloads local embedding and reranking models on first use.
uv run --extra dense investigator evaluate-retrieval --retrieval fastembed --out .investigator/neural.json
```

## Read the code

Start with the [snapshot and report schemas](src/incident_investigator/models.py). Follow one [investigation](src/incident_investigator/engine.py) through the [rules](src/incident_investigator/analyst.py) or [agent workflow](src/incident_investigator/agents/__init__.py). Both paths use the same [evidence tools](src/incident_investigator/tools.py) and [scorer](src/incident_investigator/benchmark.py).

[Implementation log](PROGRESS.md) · [Roadmap and experiments](PROJECT_PLAN.md)
