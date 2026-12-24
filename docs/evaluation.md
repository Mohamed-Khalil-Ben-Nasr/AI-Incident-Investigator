# Evaluating the investigator

[Back to the story](../README.md)

**Can we collect real signals?** Case 09 came from a controlled fault in a Docker deployment with generated traffic. The [rules report](../examples/reports/demo-rules.json) and [fixed Codex report](../examples/reports/demo-codex.json) both identified payment. We evaluated the agents separately on eight synthetic cases.

**Can we find the right guide?** We tested 20 queries over 16 runbooks split into 32 passages. Recall@3 measures how much of the expected documentation appeared in the first three passages. MRR@5 rewards putting the first relevant result near the top.

| [Retrieval results](../benchmarks/results/retrieval-pinecone.json) | Recall@3 | MRR@5 | Median query |
| --- | ---: | ---: | ---: |
| SQLite BM25 | 1.000 | 0.942 | 0.14 ms |
| Pinecone dense | 0.975 | 0.975 | 271 ms |
| Hybrid | 1.000 | 0.950 | 268 ms |
| Hybrid with hosted reranking | 1.000 | 0.942 | 502 ms |

Reranking nearly doubled median hybrid search time without improving either score. BM25 alone also found every expected source in the top three on this small set. [Local neural measurements](retrieval.md#measured-trade-offs) cover FastEmbed and cross-encoder reranking.

**Does delegation help?** Both modes used Gemini 3.1 Flash Lite, Pinecone hybrid search and the same frozen incidents. We kept [the expected answers](../benchmarks/incidents.json) outside the agents' tools.

| [Live agent results](../benchmarks/results/agents-gemini.json) | Single | Multi |
| --- | ---: | ---: |
| Correct service and status | 5/8 | 5/8 |
| Fault cases citing a labeled signal | 5/5 | 5/5 |
| Correctly declined to diagnose | 0/3 | 0/3 |
| Reports rejected by validation | 3 | 2 |
| Tokens on the five valid fault pairs | 83,301 | 113,655 |
| Model requests on those five pairs | 46 | 88 |

The team used more requests for the same score. Both struggled when the right answer was “insufficient evidence.” Five reports failed validation and one passed while blaming a service incorrectly. Rejections count as misses. [The experiment notes](agents.md#live-gemini-development-comparison) explain earlier timeouts, retries and excluded usage.

The [rules baseline](../benchmarks/results/rules.json) matched 8/8 on these development fixtures. The rules explicitly decline to diagnose when zero or multiple services meet their criteria. New fault families and independent labels are needed to judge how well any approach generalizes.

## Does the harness change the answer?

The [second experiment](harnesses.md) holds Gemini constant and crosses two harnesses with the same two team structures. Its 32 synthetic cases are separate from the original eight. [Local deterministic replay](../benchmarks/results/rules-heldout.json) identified 17/20 labeled faults and correctly withheld a diagnosis in 11/12 inconclusive cases. Compare the two harnesses on the same cases within each mode. A partial live sample and the full local baseline have different denominators.

## Reproduce the local baselines

```sh
uv run pytest -q
uv run investigator benchmark --out .investigator/rules.json
uv run investigator evaluate-retrieval --out .investigator/local.json
```

`uv` manages the Python environment and locked dependencies. Pytest runs the checks. Ruff checks style and common code mistakes. The SDK tests use scripted responses and real MCP subprocesses. They check behavior such as tool permissions and error handling. Live OpenAI model evaluation remains pending API credits. The [FastAPI docs](http://127.0.0.1:8000/docs) are available while the dashboard server runs.
