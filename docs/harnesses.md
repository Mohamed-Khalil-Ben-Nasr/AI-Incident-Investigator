# Does changing the agent harness improve diagnosis?

[Back to the walkthrough](../README.md) · [First experiment](agents.md#live-gemini-development-comparison)

In the first experiment, a team and a single agent each got 5/8 correct. Both used the OpenAI Agents SDK. To learn whether the software running each conversation matters, we can keep Gemini in place and swap that software.

## Follow one investigation

Read [case 10](../benchmarks/heldout/snapshots/10.json). Checkout reports a failed order. A trace leads from checkout to cart to Redis. A log on Redis says it rejected a write at its memory limit. The investigation has to connect that log to the failing request.

```mermaid
flowchart TD
    A["Incident brief"] --> B["Python assigns one role or three specialists and a lead"]
    B --> C{"Which harness runs this role?"}
    C --> D["OpenAI Agents SDK"]
    C --> E["Google Antigravity SDK"]
    D <--> F["Gemini 3.1 Flash Lite"]
    E <--> G["Local adapter"]
    G <--> F
    D <--> H["Read-only MCP tools"]
    E <--> H
    H --> I["Frozen telemetry and runbook search"]
    D --> J["Validate the report and citations"]
    E --> J
    J --> K["Score with separate labels"]
```

1. **Python assigns the work.** In single mode the lead gets 12 turns. In team mode the metrics, requests and knowledge specialists get 4, 6 and 4 turns. Their findings go to a lead with 7 turns. This [delegation policy](../src/incident_investigator/agents/roles.py) stays the same for both harnesses.
2. **The harness runs each conversation.** Gemini might ask for a trace, then logs. The SDK runs the authorized tools through MCP and formats their results for the next turn. The two SDKs can differ in how they represent instructions, function names, schemas and message history.
3. **The application checks the answer.** A report naming Redis needs a citation from Redis that a tool actually returned. That check prevents invented evidence IDs. Even a supported citation can accompany a wrong diagnosis, so a separate [scorer](../src/incident_investigator/benchmark.py) checks the answer.

### Why is there an adapter?

The [OpenAI Agents path](../src/incident_investigator/agents/__init__.py) can use our Gemini client directly. The [Antigravity SDK](https://antigravity.google/docs/sdk/reference/) runs its own agent process and expects streamed responses in its local OpenAI-compatible mode.

Our [adapter](../src/incident_investigator/agents/antigravity.py) opens a temporary loopback endpoint per role. It forwards the conversation to the same paced Gemini client, limits the advertised tools to that role and returns the answer as a single streaming event. It counts requests and tokens at the upstream call. Each response allows up to 4,096 output tokens. Both paths expose the final report function after a tool result and reserve the last turn for it.

This measures the SDKs inside our application. Antigravity's editor, built-in workspace tools and automatic delegation are disabled or outside the experiment. The model can still choose different evidence or produce different answers on repeated runs.

## What counts as success?

The [manifest](../benchmarks/heldout/incidents.json) contains labels and explanations for 32 synthetic incidents. Only the [snapshots](../benchmarks/heldout/snapshots) reach the evidence tools. These fixtures were held out of the original eight-case comparison. They are authored examples, without independent production validation. The Docker capture numbered 09 stays separate.

| Example | What the evidence supports |
| --- | --- |
| [10](../benchmarks/heldout/snapshots/10.json) | Redis rejected a write. Checkout and cart propagated the failure. |
| [11](../benchmarks/heldout/snapshots/11.json) | The two sampled orders look normal. A reported symptom alone cannot identify a culprit. |
| [13](../benchmarks/heldout/snapshots/13.json) | Two required checks failed independently. No single cause explains both. |
| [21](../benchmarks/heldout/snapshots/21.json) | The caller hit a deadline. Missing downstream spans leave the source of the delay unresolved. |

**Primary score.** Match both service and status. Twenty cases have a likely cause. Twelve require `inconclusive` and a null service. Validation rejections count as misses. For fault cases we also count citations of a labeled signal and keyword matches. Neither proves the explanation is correct.

**Pairing.** The [runner](../scripts/compare_harnesses.py) rotates execution order. A single-agent pair counts once both harnesses finish that case in single mode. Team pairs work the same way. A provider failure pauses collection without scoring the unfinished investigation. Request, token, tool and median time comparisons use pairs with two valid reports. Timing includes pacing. Excluded attempts can consume quota.

## What happened in the live run?

**Partial results.** Gemini's daily quota paused the [live comparison](../benchmarks/results/harnesses-gemini.json) after 22 of 128 investigations. Five incidents have all four outcomes. On case 15 both teams finished before the single-agent runs, so the two rows cover different numbers of incidents.

| Mode | Paired cases | OpenAI Agents correct | Antigravity correct | Both correct | Both missed |
| --- | --- | --- | --- | --- | --- |
| Single | 5 | 2 | 2 | 1 | 2 |
| Team | 6 | 2 | 3 | 2 | 3 |

These early results give us two examples worth inspecting. There are too few pairs to recommend a harness.

- **Equal scores hid different mistakes.** With a single agent, Antigravity identified Redis on case 10 and OpenAI Agents correctly withheld judgment on case 11. Both identified the frontend stall on case 12.
- **Finding evidence didn't guarantee a diagnosis.** In [case 14](../benchmarks/heldout/snapshots/14.json), the order took 1,594 ms and the PostgreSQL update alone took 1,501 ms. A log records a lock timeout and the blocked session count rose from 0 to 28. Both teams cited a labeled signal. Neither matched the required service and status.

Five interrupted attempts are excluded from the score. Rejected reports still count as misses. Only three single-agent pairs and four team pairs produced two valid reports, so usage totals describe those subsets. Check `paired_outcomes` in the summary to see where the harnesses disagreed.

**Local baseline.** [Deterministic rules with local search](../benchmarks/results/rules-heldout.json) matched 28/32, including 11/12 correct abstentions. They blamed checkout on case 21 and withheld a diagnosis on three labeled faults. The live comparison uses Pinecone hybrid search. A head-to-head harness comparison needs the same cases and retrieval settings on both sides.

## Reproduce it

From the repository root on macOS or Linux, install the optional SDK. These steps use local replay and scripted model replies. They need no provider keys.

```sh
uv sync --frozen --no-editable --extra antigravity
uv run --no-sync pytest -q tests/test_heldout.py tests/test_antigravity.py tests/test_compare_harnesses.py
uv run --no-sync investigator benchmark --cases benchmarks/heldout/incidents.json \
  --snapshots benchmarks/heldout/snapshots --out .investigator/rules-heldout.json
```

For live calls, use a [Gemini free-tier project](agents.md#gemini-free-tier-setup) with billing off and a [dedicated Pinecone runbook namespace](retrieval.md#optional-pinecone-setup). Use synthetic data. Pinecone has separate limits. Keep credentials in the ignored `.env` file. The confirmation flag records your decision to run and cannot verify billing.

Try one Antigravity investigation with local runbook search. This command calls Gemini and stays outside the scored experiment.

```sh
uv run --no-sync --env-file .env investigator run examples/incidents/01.json \
  --provider gemini --mode single --harness antigravity
```

For the controlled comparison, first inspect progress. A limit of 1 runs up to four investigations. A limit of 32 includes any cases already saved.

```sh
uv run --no-sync python scripts/compare_harnesses.py --status
uv run --no-sync --env-file .env python scripts/compare_harnesses.py --confirm-free-tier --limit 1
uv run --no-sync --env-file .env python scripts/compare_harnesses.py --confirm-free-tier --limit 32
uv run --no-sync python scripts/compare_harnesses.py --status \
  --public-out .investigator/harness-summary.json
```

**Allow time for quota limits.** At 15 seconds between requests, the full run can take hours and span multiple quota windows. The runner locks and updates `.investigator/harness-comparison-gemini.json` after each outcome. After a quota stop, wait for capacity and resume with the same limit. After a process interruption, check that the worker has exited and review usage before adding `--retry-unfinished`. This can repeat calls from the unfinished investigation.

The checkpoint checks incident content, labels, role instructions, budgets, runbook passage IDs, retrieval identity, pacing and SDK versions. It does not fingerprint all source code. Preserve old checkpoints and change the protocol version before changing the adapter, scoring rules, schemas or model settings.
