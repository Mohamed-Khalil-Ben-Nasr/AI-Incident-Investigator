# Investigating with OpenAI or Gemini

Start with a synthetic incident. Set `OPENAI_API_KEY` in your shell or secret manager and set `OPENAI_MODEL` to a model ID available to your account that supports both function calling and structured outputs. Override it with `--model` for one run. Each investigation below sends data to OpenAI and can incur charges.

```sh
uv run investigator run examples/incidents/01.json --provider openai --mode fixed
uv run investigator run examples/incidents/01.json --provider openai --mode single
uv run investigator run examples/incidents/01.json --provider openai --mode multi
```

## Gemini free-tier setup

For the OpenAI Agents SDK and Google Antigravity comparison, follow the [harness experiment](harnesses.md) after configuring the key. The eight-case commands below use the default OpenAI Agents SDK.

1. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Use a project on the Free tier. This app cannot determine your billing tier or enforce a free-only Google account. Do not enable billing for free-tier experiments.
3. Add these entries to your ignored `.env`:

```dotenv
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-3.1-flash-lite
GEMINI_REQUEST_INTERVAL=15
```

Google currently lists [free input and output tokens for Flash-Lite](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.1-flash-lite). Availability and quotas depend on the project. Free-tier data may be used to improve Google products. Use synthetic or public incidents.

```sh
uv run --env-file .env investigator run examples/incidents/01.json --provider gemini --mode single
uv run --env-file .env python scripts/compare_agents.py --provider gemini --status
uv run --env-file .env python scripts/compare_agents.py --provider gemini --limit 1
# After checking the pilot, resume the same checkpoint:
uv run --env-file .env python scripts/compare_agents.py --provider gemini --limit 8
```

Gemini uses Google's OpenAI-compatible **Chat Completions** endpoint through the OpenAI Python client and Agents SDK. OpenAI continues to use **Responses**. The prompts, tools, evidence validation and role budgets are shared. Gemini results go to `.investigator/agent-comparison-gemini.json`, separate from the OpenAI checkpoint. Both comparison modes use Pinecone hybrid retrieval; Pinecone has its own billing.

Google rejected native JSON response mode combined with function calling in the live pilot. Gemini agents therefore finish through a typed `submit_report` function, with arguments validated locally by Pydantic. That function becomes available only after the role calls an evidence tool. The runner stops when it is submitted. The last allowed turn forces report submission rather than further evidence collection. Malformed arguments fail the investigation. This uses function parameter schemas rather than JSON response mode. The fixed baseline has no tools and retains native structured output. OpenAI agents retain their existing native structured output path.

Gemini requests are spaced by 15 seconds across roles and between benchmark arms. This is conservative pacing, not a guarantee against quota errors. Google rate-limit errors stop the run without automatic SDK retries; completed reports remain saved. Change `GEMINI_REQUEST_INTERVAL` to match your account's limits before starting a new experiment. The value is fingerprinted in the checkpoint. Gemini has a 90-second per-request timeout and a 600-second investigation deadline to allow paced requests. Reported duration includes this pacing and is not a pure model-speed measurement. Specialists still have separate contexts and concurrent tasks, while model requests share the pacer.

To isolate API problems before rerunning an investigation:

```sh
uv run --env-file .env python scripts/check_gemini.py
```

This makes four small synthetic requests: default text, minimal-thinking text, a function call and a response to that function's result. It prints only timings, token counts, finish reasons and exception types. Timings include request pacing. A passing check verifies that path at that time; it does not establish that larger agent requests will finish reliably. A playground response with no API key selected does not test this API path.

Export the saved benchmark's aggregate measurements without publishing its reports, evidence or error bodies:

```sh
uv run python scripts/compare_agents.py --provider gemini --status --public-out benchmarks/results/agents-gemini.json
```

This command reads the local checkpoint without making API calls. Investigation errors retain exception class names, including nested transport timeout types, while withholding exception messages and request bodies.

## Live Gemini development comparison

The [saved results](../benchmarks/results/agents-gemini.json) contain outcomes for all eight synthetic incidents in both modes, using Gemini 3.1 Flash Lite and Pinecone hybrid retrieval. These are live model calls on development fixtures, separate from scripted SDK tests, deterministic replay and the Docker telemetry capture.

| Measurement | Single agent | Multi-agent |
| --- | --- | --- |
| Evaluated incidents | 8 | 8 |
| Matching service and status | 5/8 | 5/8 |
| Fault cases with a labeled signal | 5/5 | 5/5 |
| Correct abstentions | 0/3 | 0/3 |
| Reports rejected by validation | 3 | 2 |
| Valid saved reports | 5 | 6 |

All five fault cases matched in both modes. Single-agent reports were rejected on all three inconclusive cases. Multi-agent reports were rejected on two; the third passed validation but incorrectly diagnosed a fault. Rejections count as misses. The validator establishes evidence provenance and report consistency, not causal correctness.

On the five fault cases where both modes returned valid reports, single used 83,301 tokens and 46 model requests; multi used 113,655 tokens and 88 requests. This run shows no measured quality advantage from multi-agent orchestration. Across all valid saved reports, median elapsed time was 136.5 seconds for single and 264.2 seconds for multi, including 15-second request pacing. Those medians cover different numbers of valid reports and are not an equal-work speed comparison.

Two earlier transport timeouts remain recorded. Neither recurred during the continuation, but the original cause was not established. Four small API diagnostics passed before resuming; the full comparison then finished without changing prompts, reasoning settings, role budgets or retry policy. Failure logs also contain six rejected-report attempts: case05/single was retried once before the runner was changed to count invalid reports as misses. Its observed rejection was retained as one canonical miss without another model call. Other rejected arms were counted once and not retried.

Usage and latency exclude rejected outputs, timed-out attempts and earlier output-protocol experiments because their counters were not saved. They are not total account usage. This small development set does not establish general accuracy, safe remediation or production readiness. Model suggestions were not executed or verified. Improving abstention should use a new experiment checkpoint and additional held-out cases.

## What changes between modes?

| Mode | Input and decisions | Model turn limit |
| --- | --- | --- |
| `fixed` | One predetermined evidence packet goes directly to the chosen model API. | 1 |
| `single` | A lead agent starts with the incident and selects evidence through MCP. | 12 |
| `multi` | Three specialists investigate in parallel. A lead checks their findings against the original evidence and writes the report. | 21 total |

The multi-agent workflow has a fixed delegation order. In [roles.py](../src/incident_investigator/agents/roles.py) each specialist gets its own instructions, MCP tool allowlist and model context.

| Role | Tools | Turns |
| --- | --- | --- |
| Metrics | `query_metrics` | 4 |
| Requests | `search_traces`, `get_trace`, `search_logs` | 6 |
| Knowledge | `search_knowledge` | 4 |
| Lead | All five | 7 |

Each specialist returns observations, evidence IDs and uncertainties. The lead receives those summaries and the original incident. It can check the evidence itself. For example, if the gateway reports a timeout and a downstream payment call is slow, the lead can inspect the full trace before attributing the failure to either service. Runbooks supply hypotheses. Telemetry must support a diagnosis.

## Follow a run through the code

1. [The orchestrator](../src/incident_investigator/agents/__init__.py) uses the direct API in fixed mode. For single and multi it chooses OpenAI Agents by default or [Antigravity](../src/incident_investigator/agents/antigravity.py) with `--provider gemini --harness antigravity`. A task group runs the specialists concurrently and cancels outstanding work if a sibling fails.
2. Every SDK role opens a separate stdio MCP session. The first turn requires a tool call. Subsequent turns can select another tool or return a structured result. The server enforces a [shared call budget](../src/incident_investigator/tools.py).
3. The lead and fixed baseline return the same [Diagnosis](../src/incident_investigator/models.py). A valid schema alone cannot verify the cause. Review the cited observations, alternatives and next checks. Missing or conflicting evidence should produce an inconclusive report.
4. Compare reported input tokens, output tokens and model requests across roles. One model turn can include many tokens. The multi-agent configuration allows more turns, so compare total usage and time alongside accuracy. Request counts exclude transport retries.

The OpenAI model stage has a 180-second deadline and a 4,096-output-token limit per response. An individual API request has a 45-second timeout and at most one SDK retry. These limits do not cap total cost.

## Tool access and measurement

An MCP client can start the standalone server with `uv run investigator mcp examples/incidents/09.json` from the repository root. It uses stdio and waits for a client. The agent modes start it automatically. The five tools share a limit of 25 calls per investigation.

| Tool | Result limit |
| --- | --- |
| `query_metrics(service)` | 40 measurements with available baselines |
| `search_logs(service, query)` | 24 messages matching a substring or trace ID |
| `search_traces(service)` | 24 spans, errors first |
| `get_trace(trace_id)` | 64 spans, preserving failed branches where possible |
| `search_knowledge(query, service)` | 3 runbook passages |

The service filter is optional. Add `--trace .investigator/spans.jsonl` to a run to write local OpenTelemetry spans. Tool calls inside MCP subprocesses appear in the report's call journal. The parent trace covers the investigation and SDK roles.

To evaluate a mode across all eight synthetic cases, replace `run examples/incidents/01.json` with `benchmark` and add `--out .investigator/results.json`. This can make many billable requests. Start with one case and check its usage first.

The separate `--provider codex` option uses a signed-in Codex CLI in a temporary directory. It sends the same four fixed tool results as the direct API baseline and requests a schema-constrained report. The CLI has no investigator tools. The [saved demo report](../examples/reports/demo-codex.json) shows that path.

## Compare single and multi on the same incidents

Complete [Pinecone setup](retrieval.md#optional-pinecone-setup) and add `OPENAI_API_KEY` to the private `.env`. The [comparison script](../scripts/compare_agents.py) defaults to `gpt-5.4-mini-2026-03-17` if `OPENAI_MODEL` is blank. Start with one pair, then inspect usage before expanding the run.

```sh
uv run --env-file .env python scripts/compare_agents.py --limit 1
uv run python scripts/compare_agents.py --status
# Optional. Finish the eight pairs, including the saved pilot.
uv run --env-file .env python scripts/compare_agents.py --limit 8
```

Both modes get the same model, frozen incident and access to hybrid retrieval with Pinecone and SQLite BM25. A remote-only payment runbook query must succeed before either agent starts. The first mode alternates between cases. The multi-agent team has more total turns, so compare usage and time alongside diagnosis quality.

- The benchmark counts matching service and status across all eight cases, citations of at least one labeled signal on five fault cases, and correct abstentions on three inconclusive cases. A matching service alone cannot establish the cause. Review each explanation and its evidence.
- A report rejected by the engine's evidence or status checks counts as a miss, including on inconclusive cases. It is never silently repaired or retried until it passes. `evaluated` includes these outcomes; `completed` counts valid saved reports. A complete comparison means both modes have an outcome for every case. Usage and latency exclude rejected reports because their counters were not saved. Provider and transport failures still stop the run and remain recorded separately.
- Each completed investigation is saved to `.investigator/agent-comparison.json`. Run one copy at a time. The `--status` command reads the checkpoint locally. A repeat of the same limit skips completed work. Changed inputs, prompts, model or Pinecone target require a separate checkpoint. Move the old file aside to start a new experiment.
- A crash can leave an unfinished request. Check provider usage and confirm the previous process stopped before adding `--retry-unfinished` to the same command. Token and latency summaries cover saved reports only. Failed attempts and retries may still incur charges.

## Data boundary and testing

The incident description, retrieved telemetry, document passages and specialist summaries can be sent to your selected provider. Review and redact them before using real incidents. The OpenAI Responses path requests `store=False`. Both API paths disable hosted Agents SDK tracing and record role-level counters in local OpenTelemetry spans. Gemini data handling follows Google's tier and terms. These settings do not guarantee zero data retention. The model receives only read-only evidence tools. The MCP child receives the standard MCP environment and any configured Pinecone credentials.

```sh
uv run pytest tests/test_agents.py -q
```

These tests replace the OpenAI HTTP endpoint with scripted responses. They exercise the real SDK, structured parsing, MCP subprocesses, tool filters, turn limits and cancellation without billing. They do not measure model quality or verify access to a particular model.

See the [Responses structured output guide](https://developers.openai.com/api/docs/guides/structured-outputs) and the [Agents SDK MCP guide](https://openai.github.io/openai-agents-python/mcp/) for the integration details.
