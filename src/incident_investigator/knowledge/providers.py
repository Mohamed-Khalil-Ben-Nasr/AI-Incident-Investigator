"""Optional model-backed retrieval. Neither backend is initialized in local mode."""

import os
import re
import time
from functools import lru_cache
from itertools import batched
from pathlib import Path

import httpx

PINECONE_VERSION = "2026-10"


def index_host(value: str) -> str:
    """Only send the API key to a Pinecone data-plane host."""
    host = value.removeprefix("https://").rstrip("/")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+\.pinecone\.io", host):
        raise ValueError("Set PINECONE_INDEX_HOST to a Pinecone index host.")
    return host


@lru_cache(maxsize=2)
def load_model(name: str, directory: Path, *, reranker: bool):
    # Load lazily so repeated searches share one ONNX session per model.
    try:
        from fastembed import TextEmbedding
        from fastembed.rerank.cross_encoder import TextCrossEncoder
    except ImportError as exc:
        raise RuntimeError("Install FastEmbed with uv sync --extra dense") from exc
    model = TextCrossEncoder if reranker else TextEmbedding
    return model(model_name=name, cache_dir=str(directory), threads=2)


class Dense:
    model = "BAAI/bge-small-en-v1.5"
    reranker = "Xenova/ms-marco-MiniLM-L-6-v2"

    def __init__(self, directory: Path):
        self.directory = directory.resolve()

    def embed(self, docs: list[dict]):
        encoder = load_model(self.model, self.directory, reranker=False)
        embeddings = encoder.passage_embed([doc["text"] for doc in docs])
        for doc, vector in zip(docs, embeddings, strict=True):
            doc["vector"] = vector.astype("<f4").tobytes()

    def search(self, query: str, docs: dict) -> dict:
        encoder = load_model(self.model, self.directory, reranker=False)
        import numpy as np

        # BGE outputs normalized embeddings, so the dot product is cosine similarity.
        vector = next(encoder.query_embed(query))
        return {
            key: float(np.frombuffer(doc["vector"], dtype="<f4") @ vector)
            for key, doc in docs.items()
        }

    def rerank(self, query: str, docs: list[dict]) -> dict:
        model = load_model(self.reranker, self.directory, reranker=True)
        scores = model.rerank(query, [doc["text"] for doc in docs])
        return {doc["id"]: float(score) for doc, score in zip(docs, scores, strict=True)}


class Pinecone:
    """Integrated embeddings via Pinecone's Documents API, plus hosted reranking."""

    def __init__(self, namespace=None):
        key = os.getenv("PINECONE_API_KEY")
        host = index_host(os.getenv("PINECONE_INDEX_HOST", ""))
        namespace = namespace or os.getenv("PINECONE_NAMESPACE", "incident-runbooks")
        if not key:
            raise ValueError("Set PINECONE_API_KEY")
        if not re.fullmatch(r"[\w-]+", namespace):
            raise ValueError("Invalid PINECONE_NAMESPACE")
        self.identity = f"https://{host}/namespaces/{namespace}/documents"
        self.headers = {"Api-Key": key, "X-Pinecone-Api-Version": PINECONE_VERSION}

    def _post(self, url: str, body: dict) -> dict:
        # Documents and hosted inference have different API version schedules.
        headers = self.headers.copy()
        if url == "https://api.pinecone.io/rerank":
            headers["X-Pinecone-Api-Version"] = "2026-04"
        # A single bounded retry for transient failures. Authentication errors fail fast.
        for attempt in range(2):
            try:
                response = httpx.post(url, headers=headers, json=body, timeout=15)
                response.raise_for_status()
                return response.json() if response.content else {}
            except httpx.HTTPStatusError as exc:
                if attempt or exc.response.status_code not in (429, 500, 502, 503, 504):
                    raise RuntimeError(
                        f"Pinecone returned HTTP {exc.response.status_code}. Check index configuration and access."
                    ) from None
            except httpx.TransportError as exc:
                if attempt:
                    raise RuntimeError(f"Pinecone request failed ({type(exc).__name__}).") from None
            time.sleep(0.5)
        raise RuntimeError("Pinecone request failed")

    def sync(self, added: list[dict], removed: list[str]):
        for batch in batched(added, 64):
            documents = [
                {
                    "_id": doc["id"],
                    "service": doc["service"],
                    "source": doc["source"],
                    "chunk_text": doc["text"],
                }
                for doc in batch
            ]
            self._post(f"{self.identity}/upsert", {"documents": documents})
        for batch in batched(removed, 500):
            self._post(f"{self.identity}/delete", {"ids": list(batch)})

    def search(self, query: str, service: str | None, depth: int) -> dict:
        body = {
            "top_k": depth,
            "score_by": [{"type": "embed", "fields": ["chunk_text"], "query": query}],
        }
        if service is not None:
            body["filter"] = {"service": {"$eq": service}}
        result = self._post(f"{self.identity}/search", body)
        return {row["_id"]: row["_score"] for row in result["matches"]}

    def rerank(self, query: str, docs: list[dict]) -> dict:
        body = {
            "model": "bge-reranker-v2-m3",
            "documents": [{"text": doc["text"]} for doc in docs],
            "query": query,
            "return_documents": False,
            "parameters": {"truncate": "END"},
        }
        result = self._post("https://api.pinecone.io/rerank", body)
        return {docs[row["index"]]["id"]: row["score"] for row in result["data"]}
