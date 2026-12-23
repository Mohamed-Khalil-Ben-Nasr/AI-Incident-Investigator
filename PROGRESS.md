# Implementation log

## 2026-12-22 · Initial checkout

- Connected the local checkout to the public repository at the planning commit.
- Chose a replayable snapshot as the common input for local analysis, model runs and scoring. This gives each comparison the same evidence and supports an offline demonstration.
- Locked the Python environment and made the OpenAI Responses API and Agents SDK the model path. The default demo runs locally.

## 2026-12-22 · Retrieval and investigation

- Indexed 16 runbooks into 32 passages. Compared BM25, vector search, rank fusion and reranking on 20 labeled queries. The cross-encoder added latency and reduced MRR on this set, so the neural default is hybrid without reranking.
- Implemented fixed context, single-agent and parallel specialist workflows. Tested the SDK with mocked HTTP and real stdio MCP sessions. OpenAI API and Pinecone credentials were unavailable.
- Replayed eight synthetic incidents with the rules baseline. Five have known faults. Three test abstention. Labels are separate from observations.
- The Codex CLI could not authorize interactive MCP tools in a noninteractive run. Switched this optional comparison to a fixed evidence packet. Saved a real, validated diagnosis of the payment pool case in examples/reports.
- Added the FastAPI dashboard for loading snapshots and reports, inspecting citations, reviewing trace timing and exporting JSON.

## 2026-12-22 · Live test

- Started the OpenTelemetry Demo 3.2.0 with loopback ports and without Docker socket or host root mounts. Adjusted the collector configuration and increased low memory limits after Docker reported out-of-memory exits in checkout and product-catalog.
- Captured a baseline, enabled paymentFailure in the isolated demo, and observed failed requests. A 53-second window yielded traces and logs but insufficient rate samples for a confident diagnosis.
- Extended the window to 167 seconds. The capture contained 147 observations. Chronological truncation discarded the failing charge at the end of a long trace. Changed trace selection to preserve failed spans and callers. Added a narrow error-rate fallback for services without a previous sample and a regression test covering both conditions.
- Confirmed the full capture and a sanitized 30-observation excerpt both pointed to payment. The healthy replay was inconclusive. Restored the feature flag and stopped the Docker project.
- Ran Codex on the excerpt. It identified the invalid-token rejection and left the underlying reason open. Included seven citations from the alternatives and next steps in the report export and verified them against the evidence packet.

## 2026-12-22 · Release checks

- Verified the dashboard's saved report, citation jumps and local replays in the internal browser. Added a walkthrough and an image of the working dashboard.
- Tested all five tools over stdio, plus the four-role workflow with the real OpenAI Agents SDK, real MCP subprocesses and scripted model responses.
- Installed the locked package in separate clean copies on Python 3.12 and 3.13 with provider credentials unset. Both passed all 31 tests, Ruff lint and formatting, case 09 replay, the eight-case rules benchmark and the 20-query local retrieval evaluation.
- Live OpenAI Responses API, Agents SDK model calls and Pinecone operations remain unverified. The local FastEmbed benchmark and the two Codex reports used actual models.
