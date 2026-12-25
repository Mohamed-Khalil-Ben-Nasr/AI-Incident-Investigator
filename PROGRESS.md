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

## 2026-12-23 · Resumable experiments

- Added a short, local handoff for the next session. `AGENTS.md` points to it and to this milestone log on fresh checkouts. The handoff records the current task, last verified result, blockers and next command.
- Started a paired single-agent and multi-agent benchmark on the eight synthetic incidents. Each completed investigation gets its own checkpoint so a session can resume in the middle of a pair. A remote-only search checks Pinecone before model calls begin.
- Added an opt-in command for checking or provisioning a dedicated Pinecone index. Live verification and the first OpenAI pair are pending credentials.
- Verified 44 offline tests on Python 3.13, including empty Pinecone search, delayed index readiness, resuming a partial pair, extending the pilot to eight pairs, input changes and an interrupted request with unknown billing. Ruff checks passed. Replayed all eight rules cases with eight service and status matches and reran the 20-query local retrieval evaluation.
- Next, follow [Pinecone setup](docs/retrieval.md#optional-pinecone-setup) and [the paired pilot](docs/agents.md#compare-single-and-multi-on-the-same-incidents). Check the saved status and live provider usage before extending the experiment.

## 2026-12-24 · Live providers

- User supplied both credentials locally and authorized the full single-agent versus multi-agent benchmark. Created the dedicated Pinecone index, saved its verified host in the ignored `.env`, and uploaded all 32 passages.
- Live service-filtered vector search and hosted reranking both returned `payment/pool.md`. Attempted the paired OpenAI pilot with the pinned GPT-5.4 mini model and identical hybrid retrieval. No agent result is available yet.
- The first OpenAI agent request failed authentication. A separate request to the official model endpoint confirmed HTTP 401 with `invalid_api_key`. The app loaded the supplied `.env` value correctly. Requested a replacement secret key and preserved the checkpoint with zero completed reports. Pinecone retrieval evaluation can proceed independently.
- Completed the live 20-query Pinecone evaluation. Dense MRR@5 was 0.975. Hybrid reached Recall@3 1.000 and MRR@5 0.950 at a median 268.308 ms. Hosted reranking retained Recall@3 but reduced MRR@5 to 0.9417 and increased median latency to 502.105 ms. Saved aggregate results in `benchmarks/results/retrieval-pinecone.json`. This is a single run on the development set, with no claim about general incident diagnosis accuracy.
- Retried the pilot after the user replaced the OpenAI key. It failed with `RateLimitError`. A minimal request to the official Responses endpoint confirmed HTTP 429, `insufficient_quota`, `credit_balance_exhausted`, with no retry-after. Stopped further provider calls. The checkpoint retains zero completed pairs and two failed single-agent attempts. Completion requires funding the API account associated with the key. No live model-quality result is available.

## 2026-12-24 · Gemini adapter

- Added Gemini through Google's OpenAI-compatible Chat Completions endpoint, using the existing OpenAI client, Agents SDK roles and stdio MCP tools. OpenAI Responses remains available. Gemini credentials stay in the parent process. Added conservative shared request pacing, no automatic Gemini retries and a separate resumable comparison checkpoint.
- Verified 50 offline tests with scripted model replies and real SDK/MCP subprocesses; Ruff lint and formatting passed. These checks do not establish live model quality.
- The first live Gemini pilot failed HTTP 400. A minimal synthetic diagnostic isolated Google's rejection of native JSON response mode combined with function calling. Gemini agents now receive the schema in their prompt and validate final JSON locally; the tool-free baseline retains native structured output. Added a regression assertion covering this restriction. A separate minimal text request timed out without a returned result.
- Retrying the one-pair pilot before extending the authorized eight-case development comparison. No Gemini quality result is claimed at this checkpoint.

- Prompted JSON produced one valid live single-agent report (payment pool contention; matched service/status and a labeled signal; 18,995 returned tokens, ten requests, nine successful evidence calls, 136.574 seconds). Multi-agent specialists omitted required fields on two attempts. These pilot outputs are archived locally and excluded from the revised comparison. Failed-attempt usage is not included in completed-report counters.
- Replaced prompted final JSON with a typed terminal `submit_report` function. It is disabled until a role observes evidence; its parameters use the role schema and are locally validated, and submission stops the runner. Offline SDK/MCP tests verify this gating and the Google-compatible request format. Added the output protocol to the Gemini checkpoint fingerprint and started a fresh paired pilot so modes do not mix protocols.

- The first typed-tool pilot completed single mode but multi's lead exhausted its seven turns collecting evidence. Reserved the last allowed Gemini turn for the terminal report tool without increasing any role budget. Verified 53 offline tests, including agents that continue searching until their last turn. Archived the earlier protocol checkpoint separately and restarted with terminal-tool-v2; no results from different protocols are combined.

- Revised single mode completed with 23,701 returned tokens, 12 requests and 11 successful evidence calls in 173.893 seconds, matching the labeled payment fault. Multi mode then encountered a provider request timeout. Increased Gemini's per-request timeout from 45 to 90 seconds; no automatic retries. Resuming only the failed arm, with completed single report preserved.

- First terminal-tool-v2 live Gemini pair completed on synthetic payment pool incident: both modes matched service/status and cited a labeled signal. Single: 23,701 returned tokens, 12 model requests, 11 successful evidence calls, 173.893s. Multi: 26,522 tokens, 17 requests, 15 successful evidence calls, 241.948s. Multi used 11.9% more tokens and took 39.1% longer; no quality improvement on this one case. A prior failed multi timeout is excluded from completed-report usage. Both reports suggest increasing pool size; these are unexecuted model suggestions needing operator review, not verified remediations.
- Extended the authorized comparison to all eight development incidents, preserving the successful pair. No held-out/generalization claim.

- Published implementation commit 8c1e8df and verified one-pair aggregate commit 47310cc. The extended eight-case run stopped on case02/multi with APITimeoutError despite the 90-second per-request timeout. Preserved one complete pair and two failed attempts in the current-protocol checkpoint, with no unfinished request or running process. Stopped further retries rather than repeatedly spending quota on a stalled endpoint. Public aggregate remains explicitly partial (one of eight pairs). All 53 offline tests pass; Ruff lint/format pass. GitHub CI was not checked because gh is unavailable locally.

## 2026-12-24 · Timeout isolation

- Added scripts/check_gemini.py: four small synthetic live requests through the configured Google OpenAI-compatible endpoint, printing only safe timing/counter/error metadata. Default text, minimal-thinking text, required function calling and tool-result consumption all succeeded. Measured elapsed times were 3.08s, 13.48s, 14.05s and 15.06s respectively, including shared 15-second pacing. No timeout reproduced in this diagnostic; the previous full-workflow timeout cause remains unproven.
- Resumed the unchanged terminal-tool-v2 eight-case benchmark from case02/multi; preserved the completed payment pair and prior failures. No reasoning setting, retry policy or prompt changed, so completed runs retain the same experiment configuration. All 53 offline tests passed separately.
- Case02 completed in both modes with matching labeled service/status and signal: multi 27,193 tokens / 21 requests / 301.70s; single 8,135 tokens / 6 requests / 106.55s. Previous timeout did not recur. Continued case03 with two of eight pairs saved. Added sanitized nested exception types for future timeout diagnosis and a local aggregate export command; neither changes model prompts or transport settings. Targeted offline regression tests passed.
- Case03 completed in both modes; three paired incidents now match their service/status labels and labeled signals. Continued case04 without a new timeout. Separately verified all 55 offline tests, Ruff lint/format and diff checks. Offline tests use scripted provider replies, not live model quality measurements.
- Four of eight live pairs are saved, with no new provider failures during this resumed run. Continuing into the three inconclusive development cases before the final Redis fault case. Refreshed the public aggregate without exposing reports or evidence.
- Case05/single returned an inconclusive diagnosis with a non-null service. The existing report validator rejected it; this is a model contract failure, not a transport timeout. The checkpoint preserved all four pairs and records a third failed attempt. The prompt already states the null-service rule. Retrying only the failed arm once under unchanged prompts/scoring, with the failed attempt retained and excluded usage disclosed. No invalid output was normalized into a passing result.
- The one retry repeated the same validation failure (four failed attempts now: two earlier timeouts, two case05/single rejections). Stopped retrying that arm. Fixed the comparison runner to count typed report-validation errors as measured misses and continue; transport/provider errors still stop. Preserved the pre-migration checkpoint privately, recorded the observed case05/single rejection as a miss without another API call, and resumed case05/multi. Model prompts, schemas, budgets and provider settings remain unchanged. The evaluation protocol now explicitly includes invalid reports in the denominator; usage and latency still cover valid saved reports only. Targeted continuation and validation tests pass (16 tests).
- All 56 offline tests and Ruff lint/format pass. Published tested implementation in ee6384a. Case05/multi was also rejected by report validation and counted as a miss; five pairs have outcomes, with both modes at four label matches and one invalid report. Continued case06/multi. No new transport timeout so far. Failed-attempt count is five (two historical timeouts and three report-rejection attempts).
- Six paired outcomes are saved. Case06/multi produced a valid but non-matching diagnosis on an inconclusive case; case06/single failed report validation. Both modes have four service/status matches out of six evaluated cases and no correct abstentions yet. Single has two invalid reports; multi has one. Six failed attempts recorded overall, including the two earlier timeouts. Continued final two cases without changing model settings.
- Seven paired outcomes saved: both modes remain at four label matches; all three inconclusive cases missed. Single has three rejected reports; multi has two rejected reports and one valid non-matching diagnosis. Eight failed attempts overall include the two historical transport timeouts; no transport timeout recurred this turn. Final case08/multi is running, followed by case08/single.
- Completed all eight paired outcomes (16 evaluated arms). Both modes matched service/status on 5/8 cases and cited labeled signals on all five fault cases; neither correctly abstained on any of three inconclusive cases. Single returned five valid reports and three rejected reports; multi returned six valid reports and two rejected reports, with one valid but incorrect diagnosis. Invalid reports count as misses. No new transport timeout occurred; the original timeout cause remains unproven.
- On the five fault cases with valid reports in both modes, single used 83,301 tokens / 46 model requests versus multi 113,655 / 88. No measured quality gain from multi-agent orchestration on this small development set. Full valid-report aggregates exclude rejected outputs, timed-out attempts and earlier protocol experiments; they are not account usage totals. Eight recorded failed attempts comprise two historical timeouts and six report-rejection attempts, including the disclosed case05/single retry.
- Reran the four-stage live synthetic diagnostic with argument/value assertions: all passed (text-default 0.49s, text-minimal 15.11s, function call 15.06s, tool-result consumption 14.95s, including pacing). Reverified 56 offline tests, Ruff lint/format and diff checks. Published aggregate contains no reports or evidence. README and agent guide now explain results, validation failures, abstention weakness and measurement limits. Next improvement should preserve this baseline and use a separate checkpoint plus held-out ambiguous incidents.

## README learning walkthrough

- Followed a captured OpenTelemetry Demo checkout failure through four diagrams, runbook retrieval, tool permissions, report validation and evaluation. Added a code reading path and an ambiguous incident exercise.
- Verified local rules on captured case 09 (payment) and synthetic case 07 (inconclusive), trace export and local keyword search. Checked internal links and anchors. No new live calls or scripted SDK tests. Mermaid rendering remains visually unchecked.
- Expanded the walkthrough with the dashboard request path, rules criteria, component trade-offs, debugging and rebuild sequence. Verified 65 relative links and anchors. In-process FastAPI TestClient replay via POST /investigate returned payment for 09 and no suspect for 07. No live model calls.

## Story-first README

- Follow one captured order from telemetry through diagnosis, runbook retrieval and agent evaluation. Moved implementation exercises, setup and results into docs/walkthrough.md, docs/setup.md and docs/evaluation.md.
- Checked 61 internal links and fenced blocks. Replayed captured 09 and synthetic 07 through FastAPI TestClient using deterministic rules. No provider calls. GitHub diagram rendering remains visually unchecked.

## Architecture and implementation in the README

- Integrated six diagrams and implementation lessons into the checkout walkthrough, including capture order, API validation, ranking, MCP, specialist coordination, scoring and self-tracing.
- Six Mermaid definitions parsed and 31 local links resolved. FastAPI rules replay identified payment on captured 09 and returned inconclusive on synthetic 07. Local CLI trace showed 17 get_trace results and three search_knowledge passages. No new model calls or scripted SDK test run. GitHub visual rendering unchecked.

## Controlled harness comparison

- Added the optional Google Antigravity SDK alongside OpenAI Agents. A local adapter restricts the model to the assigned evidence tools and structured finish. Both harnesses use the same Gemini model, endpoint, 4,096-token output cap, role definitions and Pinecone hybrid retrieval.
- Added 32 synthetic incidents (20 with a likely cause and 12 inconclusive). The original eight synthetic incidents and the captured Demo incident remain separate. The new runner rotates the order, saves each outcome and counts invalid reports as misses.
- Three scripted model tests exercised real Antigravity and MCP processes, including a rate-limit stop. Four offline runner tests passed. With billing confirmed off, started the separate 128-investigation live comparison. No scores claimed from scripted tests.
- Verified 66 offline tests with loopback access for real SDK and MCP processes and scripted model replies. The last-turn test forced a report and the validator rejected an invented log citation. Added CI coverage for the optional SDK on Python 3.13. Hosted CI has not run here.
- Deterministic local rules matched 28/32, including 11/12 inconclusive labels. Stored the aggregate in benchmarks/results/rules-heldout.json. No tuning on these cases.
- The first live single-agent pair completed on case 10. Antigravity matched service and status, OpenAI Agents missed, both cited a labeled signal and made seven Gemini requests each. One pair is insufficient to infer a general advantage. The README and docs/harnesses.md describe the controls and data split.
- Added paired outcome counts to the aggregate, a regression test for different mistakes hidden by equal scores, and a guard against two overlapping requests reserving the final turn. This defensive check in source leaves the sequential protocol unchanged. All 68 offline tests passed against source, Ruff lint and format passed, seven Mermaid definitions parsed and 74 local links resolved. The GitHub rendering has not been visually checked.
- Initial local implementation checkpoint 7b0cdfd. Live case 10 also completed in team mode. Both team runs made 14 model requests and cited a labeled signal. Only Antigravity matched service and status in each mode. This is one example, with no conclusion about overall quality.
- Live checkpoint after four fully paired incidents (10–13). Each single-agent harness matched 2/4 but they differed on two incidents. Teams matched 1/4 for OpenAI Agents and 2/4 for Antigravity. Both teams failed validation on the normal sample in case 11. Small, partial sample. Case 14 started.
- The live run paused during case 14 with 17 outcomes saved. The error category was too broad to identify the cause. Updated safe diagnostics for SDK failures and daily vs minute quotas without storing response bodies. All 70 offline tests passed. Resumed the unfinished investigation with the same settings.
- All four investigations on case 14 missed. The resumed single-agent Antigravity report failed validation. Worker next timed out on case 15, Antigravity team. Resumed from 20 saved outcomes, retaining the timeout in the failure count and leaving the 90-second per-request timeout unchanged.
- Case 15 both teams matched. Google rate-limited the next single-agent attempt without a known window. A tiny live diagnostic succeeded after a minute. It is excluded from benchmark results. Resumed at 22/128 stored outcomes.
- Case 15 single again hit RateLimitError. A text request succeeding did not guarantee capacity for a full investigation. Saving 22 outcomes and pausing for quota recovery. Extended quota classification to list-wrapped errors. All 71 offline tests passed. No scoring changes.
- After a longer cooldown the structured quota category identified a daily limit on case 15 single. No further requests until the next quota day. The five paired single cases currently score 2/5 for both SDKs. Six team pairs score 2/6 for OpenAI Agents and 3/6 for Antigravity. Partial results only.
- Saved the comparison for resumption after the free-tier reset. No new live calls during the pause. Updated README and docs/harnesses.md with the partial scores, the reason for unequal pair counts and the PostgreSQL example from case 14. The completed eight-case development experiment remains separate.


## Dashboard connected to AI investigations

- Added explicit local rules, single-agent and specialist-team choices. The AI path uses the existing engine, OpenAI Agents SDK or Google Antigravity, MCP tools and report validator. Gemini is the default server-selected provider; OpenAI remains supported. Credentials stay on the server. Browser search choices are local BM25 and Pinecone hybrid.
- Added background jobs and polling, one active AI job, a 20-minute deadline, bounded temporary reports and safe failure messages. Choosing a case never starts a model call. Saved reports remain labeled. This is a single-worker localhost workflow.
- Verified 80 canonical offline tests, excluding pre-existing duplicate files ending in ' 2.py'. New tests cover both modes and harness routing, configuration, invalid input, redacted failures, concurrency and API-to-real-SDK-to-real-MCP investigation with scripted model replies. An initial restricted run failed four loopback tests; rerunning with loopback permission passed. Used absolute PYTHONPATH to test source because the installed non-editable package is stale.
- Browser verified actual deterministic replay of captured case 09 identifies payment. Separately simulated model job responses to verify settings, polling, report display, failure display and restored controls. These simulations and scripted SDK tests are not live model quality evidence. No new Gemini or Pinecone calls. Saved live benchmark remains 22/128, awaiting daily quota recovery.
- README and docs/setup.md explain live dashboard startup, architecture and limitations. Ruff lint/format, JavaScript syntax and diff checks passed. No commit or push for this checkpoint.

- Follow-up screenshot showed Failed to fetch. Neither port 8000 nor 8011 had a listening backend. Started the source server on 127.0.0.1:8000 with the existing .env and left it running. Replaced generic browser fetch failures with explicit server-start guidance. No live provider calls initiated.

- Verified browser export/import round trip for captured case 09. Export creates incident-report.json; importing it restores payment diagnosis and disables investigation because a report is not a complete snapshot. Documented runbooks vs snapshot vs report, how to reopen JSON, and the symptom/service/time-window input flow in docs/setup.md. No new model calls.

## Guided dashboard and report round trip

- Added New investigation, per-request telemetry URLs, partial failure feedback, UTC window validation and optional Markdown guides mapped to services. Rules and agent jobs use isolated temporary local indexes for uploads. Replays retain existing retrieval choices.
- Browser test against local HTTP fixtures through the real adapters collected two spans, three metrics and one log. Local rules identified payment. Exported incident-report.json, reloaded and reopened it with the same six citations including the unique uploaded guide passage. Verified partial and total outages and stale evidence invalidation.
- 82 canonical offline tests passed, including scripted API coverage for guided jobs and cleanup. This browser test used synthetic telemetry, separate from captured Docker demo replays. No live model or Pinecone calls. Local server only, compatible unauthenticated telemetry required.

## Live Docker demo and guided Pinecone search

- Ran the official OpenTelemetry Demo 3.2.0 with generated traffic. Healthy sample had no failed spans. Enabled the payment fault, captured checkout on 2026-12-25 from 04:16:36 to 04:19:37 UTC, restored the flag and shut down the test stack. The incident prompt did not name the injected fault.
- The first five Jaeger traces were all health checks. Expanded the sample to 20, with a five-trace fallback above 4 MiB and the existing 100-span cap. The dashboard then loaded 100 spans, 32 logs and 16 metrics. Checkout errors rose from 0% to 19% and payment errors from 0% to 100%. Six failed payment spans contained Invalid token.
- Enabled Pinecone hybrid retrieval for guided AI runs. Scoped Markdown uploads to a random namespace per job, passed it to MCP, checked search readiness and requested deletion by document ID on exit. Cleanup is best effort. Unrelated shared documents stay outside the job namespace.
- Independent live MCP check on the capture exercised all five tools. Three guides produced six hosted passages, search returned the charge handler guide and an independent post-cleanup search returned no matches. This check used no model. All 85 offline tests passed, including scripted quota failure and oversized trace fallback.
- Live dashboard attempt with Gemini 3.1 Flash Lite, OpenAI Agents SDK specialist team and Pinecone hybrid reached MCP tool calls, then stopped with DailyRateLimitError. Job reported upload_removed=true (delete request accepted). No validated AI diagnosis or report export. No retries or fallback to rules.
- Added Save inputs to preserve evidence and service-mapped guides without connection settings. Replayed the saved Docker capture response in a browser after teardown, downloaded and reopened the inputs. Validated all 148 observations and all three guides against the original data. Intercepted the replay request before dispatch to verify multi, openai-agents and pinecone without spending quota. Reinstalled local package and reran all 85 automated tests successfully.

## Dashboard release and reproducibility checks

- Updated the README, setup guide and walkthrough with the guided workflow, local and hosted search, retry inputs, report export and test boundaries. Replayed case 09 in the browser with local rules and refreshed the screenshot showing the payment rejection.
- Documented 27% fewer tokens and 48% fewer requests for the single agent on five matched synthetic faults with the same OpenAI Agents SDK harness. The separate harness comparison remains partial at 22/128. No new live model calls for this release.
- Tested a clean export of the staged code. All 85 offline tests passed, including scripted SDK and MCP coverage. Ruff lint, formatting and JavaScript syntax passed. Local rules matched 8/8 development cases and BM25 achieved recall@3 of 1.0 over 20 queries. Private captures and credentials stayed outside Git.
