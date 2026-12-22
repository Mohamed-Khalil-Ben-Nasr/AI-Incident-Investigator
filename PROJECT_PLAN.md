# AI Incident Investigator — Project Plan

**Winter break:** December 22, 2026 to January 23, 2027  
**Status:** Planning, before implementation

## 1. Product

An open-source root cause analysis engine for distributed microservices. Given an incident symptom, affected service and time window, it investigates metrics, logs, traces, and operational documentation to produce an evidence-backed incident report.

Example: checkout requests are timing out. The investigator follows traces upstream, correlates the degradation with service metrics and errors, retrieves relevant runbooks, tests competing hypotheses, and identifies the most likely failing dependency and remediation.

The initial integration target is the OpenTelemetry Demo. Users will be able to configure their own compatible Prometheus, Jaeger, OpenSearch and documentation sources through a project configuration. The initial release investigates incidents supplied by the user and operates with read-only telemetry access.

### Success criteria for January 23

- A reproducible Docker-based demonstration of several injected failures.
- A working document ingestion and hybrid RAG pipeline with measured retrieval quality.
- A reusable MCP server exposing telemetry and knowledge retrieval tools.
- At least one API-backed autonomous investigator producing validated, cited incident reports.
- Single-agent and, if feasible within the schedule, specialist multi-agent investigation.
- A repeatable incident benchmark, published results, and clear setup instructions.

## 2. Technology stack

| Layer | Choice |
| --- | --- |
| Application | Python 3.12, uv, FastAPI, Pydantic, HTTPX |
| User entry point | CLI and FastAPI endpoint |
| Knowledge storage | Pinecone; SQLite manifest for ingestion state and document hashes |
| Embeddings | Pinecone integrated llama-text-embed-v2, subject to account availability |
| Retrieval | Dense semantic search, BM25, reciprocal rank fusion (RRF), metadata filters |
| Reranking | Pinecone Inference bge-reranker-v2-m3 |
| Generation | Anthropic Messages API or OpenAI Responses API, model ID configurable |
| Primary harness | Claude Agent SDK (claude-agent-sdk), Anthropic API key |
| Additional harnesses | Codex SDK, OpenAI Agents SDK, Google Antigravity SDK; each as a separate adapter |
| Interoperability | Python MCP SDK, local stdio initially; Streamable HTTP for service deployment |
| Test workload | OpenTelemetry Demo, pinned Docker Compose release |
| Telemetry | Prometheus metrics, Jaeger traces, OpenSearch logs, Grafana visualization |
| AI observability | OpenTelemetry spans and SDK hooks/events; structured JSON logs |
| Testing and CI | pytest, Ruff, GitHub Actions |
| Evaluation | Python runner, versioned fixtures and JSON/CSV results |

Pin dependency and model versions when tested. Verify SDK availability, API access and Pinecone plan capabilities early. For Codex, use the official supported SDK/runtime interface, with a thin subprocess or TypeScript bridge if needed. OpenAI Agents SDK is a separate runtime and a useful Python-native alternative.

## 3. Architecture

```mermaid
flowchart TD
    U[CLI / FastAPI] --> I[Investigation service]
    I --> H[Harness adapter]
    H --> C[Claude Agent SDK]
    H --> O[Codex / OpenAI Agents SDK]
    H --> G[Antigravity SDK]
    C --> M[MCP server]
    O --> M
    G --> M
    M --> P[Prometheus]
    M --> J[Jaeger]
    M --> L[OpenSearch]
    M --> R[Knowledge retrieval]
    R --> V[(Pinecone)]
    D[Markdown runbooks and service docs] --> N[Ingestion pipeline]
    N --> V
    I --> A[Structured incident report]
    I --> E[Evaluation and observability]
```

Keep shared request, evidence, and report schemas independent from provider-specific SDKs. All harnesses use the same MCP capabilities; each adapter translates the investigation request, instructions, tool access and run events into a validated report. The application preserves common evidence IDs and run measurements.

### Investigation contract

A request contains a symptom, optional affected service, start/end timestamps and chosen harness/model. The report includes a summary, probable root cause and service, supporting evidence references, relevant runbooks, rejected hypotheses, uncertainty, and suggested remediation. Every substantial causal claim should point to returned evidence. When information is insufficient, the agent can report an inconclusive investigation.

### Proposed repository layout

```
src/incident_investigator/
  knowledge/       # ingestion, retrieval, reranking, citations
  telemetry/       # metrics, logs, traces clients
  mcp/             # read-only investigation tools
  agents/          # common contracts and provider adapters
  evaluation/      # replay runner and scoring
  observability/   # run events and instrumentation
  api/             # CLI/API endpoints
tests/
examples/           # project configuration and sample docs
benchmarks/         # versioned datasets, scripts, results
docs/               # architecture and design decisions
```

## 4. Winter break milestones

The time budget is 32–34 focused hours. December 22 is a 6–8 hour build session; December 23–28 and January 4–23 each have one hour available per day. December 29–January 3 is a break. Applications, LeetCode, system design and LLD take priority. Coding assistance can accelerate implementation; time estimates include review, troubleshooting and verification.

| Dates | Phase | Hours |
| --- | --- | ---: |
| Dec 22 | 1A — RAG foundation, architecture, API smoke checks | 6–8 |
| Dec 23–28 | 1B — RAG quality and evaluation | 6 |
| Jan 4–8 | 2 — Telemetry and MCP | 5 |
| Jan 9–13 | 3 — Single-agent investigator | 5 |
| Jan 14–17 | 4 — Multi-agent workflow | 4 |
| Jan 18–21 | 5 — Incident evaluation and observability | 4 |
| Jan 22–23 | 6 — Release and resume | 2 |

### Phase 1A — RAG foundation (Dec 22)

- Establish Python package, configuration, environment variable templates, dependency lock and test commands.
- Verify Pinecone creation, embedding and search, one Claude API/SDK request, and availability of the selected OpenTelemetry Demo environment. Time-box setup troubleshooting.
- Define corpus and document schema with source path/URL, service, heading, document revision and stable chunk ID.
- Ingest a small set of service docs and runbooks using heading-aware Markdown chunking, appropriate token sizing and overlap.
- Implement dense search and a grounded answer with source citations via the configured direct model API.
- Run a small end-to-end test from ingestion to answer; store a reproducible example.

**Exit:** A query against indexed documents returns relevant chunks and a cited response.

**Learning:** RAG architecture, chunk boundaries, storage and retrieval contracts, embedding lifecycle.

### Phase 1B — Production-minded retrieval (Dec 23–28)

| Day | Work |
| --- | --- |
| Dec 23 | Metadata filters, deterministic IDs and incremental upserts |
| Dec 24 | BM25 keyword retrieval and RRF fusion with dense results |
| Dec 25 | Reranking, context assembly, source citations |
| Dec 26 | Timeouts, retry handling, document update/deletion and regression tests |
| Dec 27 | 15–20 representative labeled retrieval queries; compare dense, hybrid, and reranked variants |
| Dec 28 | Measure retrieval quality and latency, document findings and verify CLI |

Use Pinecone Documents API for BM25 and dense retrieval where supported; if unavailable, use compatible dense and sparse indexes with stable shared IDs. Score hybrids using ranks rather than directly adding incomparable similarity scores. Tune candidate depth, chunking and reranking on development queries, then report held-out results. Capture Recall@k, MRR, latency and manually assessed citation correctness.

**Exit:** Three retrieval configurations can be run against the same corpus and evaluation cases. Repeat ingestion does not duplicate data, and changed/deleted sources reconcile correctly.

**Learning:** Retrieval trade-offs, rank fusion, cross-encoder reranking, consistency, retrieval evaluation.

### Phase 2 — Telemetry and MCP (Jan 4–8)

| Day | Work |
| --- | --- |
| Jan 4 | Start pinned OpenTelemetry Demo; inspect service topology and fault flags |
| Jan 5 | Prometheus adapter; query request rates, errors and latency |
| Jan 6 | Jaeger adapter; search traces and retrieve spans, service dependencies |
| Jan 7 | OpenSearch adapter; bounded log searches and correlation IDs |
| Jan 8 | Implement MCP server, tool schemas and integration tests |

Tool contract:

| Tool | Arguments / result |
| --- | --- |
| search_knowledge | query, optional service; ranked passages and source IDs |
| query_metrics | PromQL query, bounded time range and step; timestamped metric series |
| search_traces | service, time range, optional latency/error filters; trace summaries |
| get_trace | trace ID; span graph and status |
| search_logs | service, time range, keyword/correlation ID; limited timestamped logs |

Tool responses carry evidence IDs, timestamps and provenance. Enforce read-only access, approved endpoint configuration, timeouts, response limits and sensible query limits. Treat documentation and telemetry as untrusted data; keep credentials in environment configuration.

**Exit:** An MCP client discovers and calls each supported tool against the demo and receives structured evidence.

**Learning:** MCP transport, tool discovery and schema validation, PromQL, tracing, logs and correlation.

### Phase 3 — Single-agent investigator (Jan 9–13)

| Day | Work |
| --- | --- |
| Jan 9 | Define request/report schemas and harness adapter contract |
| Jan 10 | Connect Claude Agent SDK to MCP with restricted tools and configurable model |
| Jan 11 | Implement investigation instructions, evidence tracking and structured reporting |
| Jan 12 | Enforce turn/time/token or cost budgets where supported; handle tool failures and invalid outputs |
| Jan 13 | End-to-end investigation of a real injected failure, store artifact and smoke-test CLI/API |

The agent iteratively chooses tools, develops hypotheses and gathers corroborating evidence. Disable unnecessary shell, filesystem, and web capabilities in the runtime. Capture usage and bounded tool calls; ensure cancellation/timeout returns a useful status.

**Exit:** The agent can investigate a fault from a symptom and time window, return a report matching its evidence, and avoid making up a root cause when telemetry is unavailable.

**Learning:** Tool-calling loops, state, structured outputs, context management, harness responsibilities and reliability.

### Phase 4 — Multi-agent workflow (Jan 14–17)

| Day | Work |
| --- | --- |
| Jan 14 | Define responsibilities and evidence exchange |
| Jan 15 | Implement metrics and trace/log specialists |
| Jan 16 | Implement knowledge specialist and lead investigator synthesis |
| Jan 17 | Test delegation, scope tool permissions, compare one run against single-agent mode |

The lead investigator controls the final report. Specialists inspect their own signal and return structured findings. Parallelize independent work using the harness; ask specialists to corroborate or challenge competing hypotheses. Share observations through evidence references and keep context bounded.

**Exit:** A lead agent delegates to specialist agents and synthesizes their findings in a valid report. Single-agent mode stays available for comparison.

**Learning:** Agent design, task decomposition, context isolation, delegation, coordination and multi-agent trade-offs.

### Phase 5 — Evaluation and observability (Jan 18–21)

| Day | Work |
| --- | --- |
| Jan 18 | Capture healthy and fault-injected telemetry; create incident fixtures and labels |
| Jan 19 | Implement fixed telemetry + RAG baseline and scoring |
| Jan 20 | Run single-agent and multi-agent experiments on identical fixtures |
| Jan 21 | Instrument runs, publish results and analyze errors/cost |

Start with at least three distinct fault scenarios supported by the selected demo release (for example dependency latency, resource pressure, and service failure), plus a healthy or inconclusive case. Retain exact fault settings and timestamps outside the agent's accessible corpus. Save telemetry snapshots or replayable tool responses to ensure comparable investigations.

| Metric | Measurement |
| --- | --- |
| Root cause/service accuracy | Match adjudicated incident labels |
| Evidence quality | Check citation validity and causal support with a simple rubric |
| Reliability | Completion, invalid report and tool failure rates |
| Efficiency | Wall-clock latency, API tokens, tool calls and estimated API cost |

Compare fixed evidence retrieval + LLM, single agent, and multi-agent using the same model, incidents, evidence sources and comparable budgets. Repeat runs where time and cost permit; record sample sizes and raw outputs. A small benchmark is exploratory and should be presented accordingly.

Instrument investigation, model, delegation, retrieval and tool spans. Record run IDs, latencies, errors, token usage and configuration. Avoid sending credentials or sensitive raw telemetry to trace exporters.

**Exit:** Versioned evaluation cases, a repeatable run command and actual benchmark findings with measured trade-offs.

**Learning:** Agent evaluations, controlled experiments, LLM cost/performance analysis, AI observability.

### Phase 6 — Release (Jan 22–23)

- Provide one clear setup path with example configuration, documentation ingestion, demo startup and investigation commands.
- Add architecture diagram, tested versions, sample report, known limitations and benchmark results.
- Publish a short screen recording or demo walkthrough if feasible.
- Verify the setup from a clean checkout, run CI tests and update resume with measured results.

**Exit:** A reviewer can understand the problem, reproduce the demonstrated investigation and inspect evidence for the resume claims.

## 5. Post-break experiments

Complete these after the core milestone, or earlier only if it fits the one-hour daily budget.

### Multiple harnesses and providers

- Add Codex SDK and OpenAI Agents SDK adapters using OpenAI API credentials; add Google Antigravity SDK using Gemini credentials.
- Use the same MCP server, incident schema, report format and benchmark cases.
- Compare model/harness combinations across providers and single/multi-agent variants.
- Compare a direct API tool loop with a full harness using the same model where both endpoints support it. Control tool access, evidence, prompt objectives, budgets and model version. Different-model comparisons measure combined systems.
- Explore a provider-neutral configuration such as `investigate --harness claude`, `--harness codex`, `--harness openai-agents`, or `--harness antigravity`.

### Agent skills

Create reusable, focused skills for investigating latency, errors, resource saturation and dependency failures. A skill can specify investigation procedures, PromQL patterns, evidence requirements and common pitfalls. Review relevant public skills repositories, including [Anthropic's skills repository](https://github.com/anthropics/skills), and adapt useful patterns with attribution and license checks. Compare a generic investigation prompt against skill-assisted runs on held-out incidents.

### Synthetic data and agent training

1. Generate diverse fault scenarios with controlled service, dependency, severity and duration; include ambiguous and healthy cases.
2. Collect trajectories with observations, tool choices, evidence and verified root cause reports. Prefer simulator-generated or replayed telemetry with ground truth.
3. Create separate train, development and held-out test sets by incident family and topology; avoid leakage.
4. Establish prompting and skills baselines.
5. Experiment with supervised fine-tuning of a compatible open-weight model on high-quality trajectories (LoRA/QLoRA using Hugging Face Transformers and PEFT as candidates).
6. Optionally study preference optimization from paired effective and ineffective investigations if sufficient verified examples exist.
7. Evaluate the trained model with the same tools, held-out incidents, scoring and budget as the unfine-tuned version. Record dataset/model licenses, compute and results.

RCAEval or AIOpsLab can provide additional testing environments after the initial demo benchmark. Fine-tuning changes model weights; skills and improved harness prompts are separate experimental variables.

## 6. Implementation priorities and review

Implementation assistance will handle code, tests, integrations and documentation. The project owner will review architecture, representative code paths, evaluation results and trade-offs on their own schedule and ask questions. Keep commits focused by phase and record important decisions in repository docs. Establish a working baseline early; if a stretch phase overruns, preserve reproducibility and evaluation before adding more agents or adapters.

The intended resume outcome is a real, inspectable applied AI systems project combining RAG, MCP, telemetry, an agent harness and controlled experiments. Resume metrics will come from completed benchmarks.

## 7. References

- [Pinecone hybrid search](https://docs.pinecone.io/guides/search/hybrid-search)
- [Pinecone reranking](https://docs.pinecone.io/reference/api/2026-04/inference/rerank)
- [OpenTelemetry Demo](https://github.com/open-telemetry/opentelemetry-demo)
- [Claude Agent SDK example](https://platform.claude.com/cookbook/claude-agent-sdk-01-the-chief-of-staff-agent)
- [Codex harness and SDK](https://developers.openai.com/blog/codex-as-a-platform)
- [OpenAI Agents SDK](https://openai.github.io/openai-agents-python/)
- [Antigravity SDK](https://antigravity.google/docs/sdk/overview/)
- [RCAEval](https://github.com/phamquiluan/RCAEval)
- [AIOpsLab](https://github.com/microsoft/AIOpsLab)
