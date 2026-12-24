# Runbook retrieval

The same search function powers CLI queries, the rules baseline and the `search_knowledge` MCP tool. If the alert says “checkout failed,” the relevant runbook might belong to payment. Leave the service filter empty until a trace points to a dependency.

## Try it on your own runbooks

Use Markdown files under a directory per service, for example `runbooks/payment/errors.md`. Use a dedicated database for each corpus. Search, replay and benchmark commands synchronize the index automatically.

```sh
uv run investigator index --docs examples/runbooks
uv run investigator search "connection acquisition timed out" --service payment
uv run --extra dense investigator search "rejected credit card" --retrieval fastembed --variant hybrid
uv run --extra dense investigator run examples/incidents/09.json --retrieval fastembed
```

The first neural run downloads model weights. Local state lives under `.investigator/` unless you set `--db`. Use the same `--docs` and `--db` for subsequent calls. Changing the corpus at the same database path removes passages missing from the new corpus.

## Follow a passage

1. [Ingestion](../src/incident_investigator/knowledge/__init__.py) preserves Markdown heading paths and splits long sections into 180-word windows with 24 words of overlap. A hash of the file's relative path and passage text supplies a stable ID. Moving an unchanged section in the same file preserves the citation.
2. SQLite stores the passage, service and source in FTS5. A transaction compares IDs with the previous index, inserts new passages and removes stale ones. Only new passages need fresh embeddings.
3. BM25 finds exact terms such as error codes. A second ranking captures related wording. [Reciprocal rank fusion](../src/incident_investigator/knowledge/ranking.py) gives each candidate a contribution of `1 / (60 + rank)` per list, using the first 12 candidates for the usual query. This avoids comparing raw scores across different scales.
4. An optional reranker rescores the fused candidates. The agent receives up to three passages and can cite their IDs. A runbook can suggest a test. Only incident telemetry can corroborate a failure.

| Backend | Vector ranking | Reranker | Default |
| --- | --- | --- | --- |
| `local` | Character trigram TF-IDF | Term coverage, headings, adjacent terms | BM25 |
| `fastembed` | BAAI/bge-small-en-v1.5, exact cosine | Xenova/ms-marco-MiniLM-L-6-v2 | Hybrid |
| `pinecone` | Integrated embeddings on a document index | Hosted bge-reranker-v2-m3 | Reranked |

The local vector baseline is lexical. The FastEmbed path stores normalized float32 vectors and scans the service's passages. This is easy to inspect for a small corpus. Both neural paths currently load the matching local corpus into memory. Larger collections would benefit from fetching only candidate IDs and measuring memory use.

## Measured trade-offs

The [development set](../benchmarks/retrieval.json) contains 20 queries and expected source paths. The corpus has 16 runbooks and 32 passages. Recall@3 averages the fraction of each query's expected sources found in the first three passages. Duplicate hits from the same file count once. MRR@5 averages the reciprocal rank of the first relevant passage, scoring zero if it misses the top five.

| FastEmbed experiment | Recall@3 | MRR@5 | Top 1 | Median query |
| --- | ---: | ---: | ---: | ---: |
| BM25 | 1.000 | 0.9417 | 90% | 0.167 ms |
| Dense | 0.950 | 0.9125 | 85% | 3.345 ms |
| Hybrid | 1.000 | 0.9500 | 90% | 3.198 ms |
| Hybrid + cross-encoder | 0.975 | 0.9250 | 85% | 47.566 ms |

[Neural results](../benchmarks/results/retrieval-fastembed.json) · [Lexical results](../benchmarks/results/retrieval-local.json)

The FastEmbed default keeps fusion and skips reranking. BM25 also retrieved every labeled source in the first three results at much lower latency. The small MRR difference between hybrid and BM25 needs a larger held-out set. Timings cover a search call after indexing, on one machine, in a single run with shared model sessions. They exclude model generation.

The [live Pinecone evaluation](../benchmarks/results/retrieval-pinecone.json) used the same development set on December 24, 2026, with `llama-text-embed-v2` and hosted `bge-reranker-v2-m3`.

| Pinecone experiment | Recall@3 | MRR@5 | Top 1 | Median query |
| --- | ---: | ---: | ---: | ---: |
| BM25 in SQLite | 1.000 | 0.9417 | 90% | 0.139 ms |
| Integrated dense | 0.975 | 0.9750 | 95% | 270.586 ms |
| Hybrid with SQLite BM25 | 1.000 | 0.9500 | 90% | 268.308 ms |
| Hybrid + hosted reranker | 1.000 | 0.9417 | 90% | 502.105 ms |

Dense search ranked the first relevant source highest on this set. Hybrid retrieved every expected source in the first three passages. Hosted reranking added latency and reduced MRR relative to hybrid. Timings include network requests from this machine and exclude ingestion and model generation. These are single-run development measurements. They do not establish which strategy works best on new incidents. The paired agent experiment keeps its previously specified hybrid strategy in both modes.

## Optional Pinecone setup

The [adapter](../src/incident_investigator/knowledge/providers.py) uses the [Pinecone Documents search API](https://docs.pinecone.io/reference/api/2026-10/data-plane/search_documents) and [hosted reranking](https://docs.pinecone.io/reference/api/2026-04/inference/rerank). Its HTTP contract has offline tests. Live provisioning and upload of all 32 passages succeeded on December 24, 2026. Service-filtered vector search and hosted reranking both retrieved the expected payment runbook.

If you have no local `.env`, copy [.env.example](../.env.example) to `.env`. Keep the file private. Add `PINECONE_API_KEY` from a dedicated Pinecone project. Check the index with the first command. Use the second only if you want to create a missing index. Provisioning, indexing and queries can incur charges.

```sh
uv run --env-file .env investigator setup-pinecone
uv run --env-file .env investigator setup-pinecone --create
```

The [setup command](../src/incident_investigator/knowledge/provision.py) checks `ai-incident-runbooks` by default. Use `--name` for a different index. Creation requests a managed, on-demand index on AWS in `us-east-1` with [integrated embeddings](https://docs.pinecone.io/guides/search/integrated-embedding) from `llama-text-embed-v2` on `chunk_text`. Setup leaves existing indexes unchanged and checks the schema before returning a host.

Copy the returned `PINECONE_INDEX_HOST` value into `.env`. Use a dedicated `PINECONE_NAMESPACE` for these examples. Indexing sends document text and metadata to Pinecone and removes stale IDs. Start with a vector-only query to verify remote retrieval before trying hybrid search.

```sh
uv run --env-file .env investigator index --retrieval pinecone
uv run --env-file .env investigator search "pool saturated" --service payment --retrieval pinecone --variant vector
uv run --env-file .env investigator search "pool saturated" --retrieval pinecone --variant hybrid
uv run --env-file .env investigator search "pool saturated" --retrieval pinecone --variant reranked
```

BM25 stays in SQLite. Remote hits must also exist in the local manifest. Use one writer and keep the database with the namespace. A local transaction cannot roll back a remote write. Retry an interrupted sync with the same corpus to reconcile content IDs. Changes may take time to appear in remote search.
