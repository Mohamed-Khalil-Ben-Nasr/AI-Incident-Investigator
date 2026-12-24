# AI Incident Investigator roadmap

**December 22, 2026 – January 23, 2027**

The working prototype is ready for [local replay](README.md). The next goal is to test whether an agent choosing its own evidence can diagnose more incidents than a fixed prompt, and whether the extra time and tokens are justified.

## Implementation status

| Area | Implemented | Next evidence needed |
| --- | --- | --- |
| [Runbook retrieval](docs/retrieval.md) | Incremental Markdown indexing, BM25, local dense retrieval, rank fusion, service filters, reranking, live Pinecone | Held-out queries and a larger corpus |
| [Telemetry](docs/telemetry.md) | Prometheus, Jaeger and OpenSearch capture, saved payment fault from the OpenTelemetry Demo | More fault families and repeated healthy controls |
| [MCP](src/incident_investigator/tools.py) | Five bounded read-only tools, role filters, shared call budget and journal | More tests for noisy telemetry, bad data and missing services |
| [Agent harnesses](docs/harnesses.md) | OpenAI Agents SDK and Antigravity with Gemini, optional OpenAI Responses and fixed-packet Codex CLI | Compare matched outcomes, abstentions and request counts |
| [Evaluation](benchmarks/results) | Eight original and 32 held-out synthetic incidents, 20 retrieval queries, local OpenTelemetry spans, role usage and per-call timings | Independent incident labels and manual evidence review |
| [Interface](src/incident_investigator/api.py) | FastAPI dashboard, JSON import and export, CLI and offline CI workflow | Feedback from a fresh user |

The evidence includes saved Codex CLI runs, local and hosted retrieval measurements, live Gemini investigations on synthetic data and one controlled Docker fault. The offline SDK tests use scripted HTTP. Live OpenAI model measurements remain pending. No model weights have been trained.

## Review schedule

The initial build has a 6–8 hour block. After that, limit project work to one hour per active day. Keep December 29 through January 3 free. The remaining 26 sessions prioritize explaining a working system, reproducing results and testing failure modes. Optional experiments can wait.

| Dates | Hours | Review exercise | Exit check |
| --- | ---: | --- | --- |
| Dec 22 | 6–8 | Build a complete path from a checkout alert to a cited report. | Replay the demo and identify the failing span. |
| Dec 23–28 | 6 | Follow a Markdown section through chunking, incremental updates, BM25, dense search and reranking. Add a new service and edit one heading. | Predict which document IDs change and explain the ranking results. |
| Jan 4–8 | 5 | Reproduce the payment failure, inspect the three source queries and call the five MCP tools. Remove the payment metric from a copy of case 09. | Explain the difference between an error propagating through checkout and the first observed failure. Show why the reduced snapshot is inconclusive. |
| Jan 9–13 | 5 | Trace the Responses API packet, then a single agent's tool calls. Inspect output validation, timeouts and a rejected citation. | Explain what the harness controls and what the model decides. If credentials are available, save a reviewed live run. |
| Jan 14–17 | 4 | Trace the three specialists, the lead, the shared journal and cancellation. Compare tool access, evidence and token usage. | Account for each call in a four-role investigation and explain one case where parallel work is wasteful. |
| Jan 18–21 | 4 | Add an unseen fault and a healthy control. Freeze labels before running comparisons. Review ambiguous outcomes. | Report completion, service and status, supporting evidence, latency and usage separately. |
| Jan 22–23 | 2 | Verify setup, walk through one failure and one abstention, and check all public claims against saved artifacts. | Give a short demo and explain the limits of the results. |

## Experiment design

1. Capture healthy and faulty windows from the same deployment. Keep the injected setting, expected service, expected status and acceptable evidence IDs outside the snapshot and runbooks.
2. Freeze the runbook version, model ID, retrieval configuration and incident set. Run local rules, fixed Responses API evidence, a single agent and the specialist team. Record the per-mode turn limits. A Codex CLI run with an unspecified model is a separate comparison.
3. Score service and status, including correct abstention. Check that each cited observation actually supports the explanation. Keyword hits alone are weak evidence. Record errors, latency, model requests, tokens and tool calls. Report denominators and repeat runs where resources allow.
4. Investigate disagreements first. Separate evidence lost during capture, missed retrieval, a wrong inference and an unsupported claim. Add a regression test for each reproducible failure.
5. Hold back new incident families and topologies for the final evaluation. The existing eight synthetic incidents and 20 retrieval queries are development data.

## Later experiments

- **Reusable investigation procedures.** Write short procedures for latency, saturation and dependency failures. Compare agents with and without those procedures on held-out cases.
- **Harness comparison.** Use the same model, accessible tools, evidence, goals and budgets wherever possible. If any differ, describe the result as a comparison of complete systems.
- **Synthetic trajectories and training.** Generate controlled healthy, ambiguous and faulty scenarios. Keep only trajectories with reviewed tool calls, explanations and labels. Split by service topology and fault family before training. Establish prompt and procedure baselines first. If the dataset is large enough, evaluate supervised fine-tuning of a compatible open-weight model against its original weights. Document licenses, compute, leakage checks and failure cases.
- **Operational readiness.** Test authenticated data sources, reliable redaction, recovery from interrupted remote index updates and a larger corpus before considering a shared deployment.

Potential sources for broader evaluations include [RCAEval](https://github.com/phamquiluan/RCAEval) and [AIOpsLab](https://github.com/microsoft/AIOpsLab).
