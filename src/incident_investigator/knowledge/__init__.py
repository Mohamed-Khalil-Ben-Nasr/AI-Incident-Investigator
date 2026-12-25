"""Index runbooks once, then retrieve passages with reproducible citation IDs."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from . import ranking
from .providers import Dense, Pinecone

VARIANTS = ("bm25", "vector", "hybrid", "reranked")
DEFAULTS = {"local": "bm25", "fastembed": "hybrid", "pinecone": "reranked"}


def passages(root: Path):
    """Use the first directory as the service, e.g. cart/storage.md belongs to cart."""
    if not root.is_dir():
        raise FileNotFoundError(f"Missing runbook directory: {root}")
    for path in sorted(root.rglob("*.md")):
        if (
            not path.is_file()
            or path.is_symlink()
            or not path.resolve().is_relative_to(root.resolve())
        ):
            continue
        relative = path.relative_to(root)
        source = relative.as_posix()
        service = relative.parts[0] if len(relative.parts) > 1 else path.stem
        headings = {}
        # Keep a breadcrumb on each chunk, with 24 words of overlap for long sections.
        for section in re.split(r"(?m)(?=^#{1,6} +)", path.read_text(encoding="utf-8")):
            first, _, body = section.partition("\n")
            if first.startswith("#"):
                depth = len(first) - len(first.lstrip("#"))
                headings = {k: v for k, v in headings.items() if k < depth}
                headings[depth] = first[depth:].strip()
            else:
                body = section
            title = " / ".join(headings.values()) or path.stem
            words = body.split()
            for start in range(0, len(words), 156):
                text = title + "\n" + " ".join(words[start : start + 180])
                # Moving a section in the same file keeps its citation intact.
                digest = hashlib.sha256(f"{source}\0{text}".encode()).hexdigest()
                yield {"id": "D" + digest[:16], "source": source, "service": service, "text": text}
                if start + 180 >= len(words):
                    break


class Knowledge:
    def __init__(self, docs: Path, db: Path, mode: str = "local", *, namespace: str | None = None):
        self.docs = Path(docs)
        self.db = Path(db)
        self.mode = mode
        self.namespace = namespace
        self.remote = Pinecone(namespace) if mode == "pinecone" else None
        self.dense = Dense(self.db.parent / "models") if mode == "fastembed" else None
        if mode not in DEFAULTS:
            raise ValueError(f"Unknown retrieval mode: {mode}")

    def _connect(self):
        self.db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _identity(self):
        if self.remote:
            return self.remote.identity
        if self.dense:
            return self.dense.model
        return self.mode

    def _check_mode(self, conn):
        row = conn.execute("SELECT backend FROM manifest").fetchone()
        if row and row[0] != self._identity():
            raise ValueError("Retrieval backend changed. Choose a separate knowledge database.")
        return row

    def index(self) -> dict:
        docs = {doc["id"]: doc for doc in passages(self.docs)}
        with closing(self._connect()) as conn, conn:
            # Serialize writers so a second sync sees the first one's committed IDs.
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS manifest (backend TEXT)")
            if not self._check_mode(conn):
                conn.execute("INSERT INTO manifest VALUES (?)", (self._identity(),))
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
                    id UNINDEXED, source UNINDEXED, service UNINDEXED, text, vector UNINDEXED,
                    tokenize='porter unicode61'
                )
            """)
            old = {row[0] for row in conn.execute("SELECT id FROM chunks")}
            added = [doc for key, doc in docs.items() if key not in old]
            removed = sorted(old.difference(docs))

            # External writes use content IDs so retrying an interrupted sync is safe.
            if self.remote:
                self.remote.sync(added, removed)
            if self.dense and added:
                self.dense.embed(added)

            conn.executemany("DELETE FROM chunks WHERE id=?", [(key,) for key in removed])
            conn.executemany(
                "INSERT INTO chunks VALUES (:id,:source,:service,:text,:vector)",
                [{"vector": None, **doc} for doc in added],
            )
        return {
            "chunks": len(docs),
            "added": len(added),
            "removed": len(removed),
            "unchanged": len(docs) - len(added),
        }

    def search(
        self, query: str, service: str | None = None, limit: int = 5, *, variant: str | None = None
    ) -> list[dict]:
        """Return scored passages from the indexed snapshot. Scores are ranking signals."""
        if variant is None:
            variant = DEFAULTS[self.mode]
        if variant not in VARIANTS:
            raise ValueError(f"Unknown retrieval variant: {variant}")
        query = query.strip()[:2000]
        words = ranking.terms(query)[:100]
        if not words or limit < 1:
            return []
        depth = max(limit, 12)
        if not self.db.exists():
            raise RuntimeError("Run Knowledge.index() before searching runbooks.")
        with closing(self._connect()) as conn:
            # Use one snapshot if an index refresh happens between the two reads.
            conn.execute("BEGIN")
            self._check_mode(conn)
            if variant != "vector":
                # Quote individual terms to keep FTS operators out of user queries.
                match = " OR ".join(f'"{word}"' for word in words)
                rows = conn.execute(
                    """SELECT id, service, source, text, -bm25(chunks) AS score
                                       FROM chunks
                                       WHERE chunks MATCH ? AND (? IS NULL OR service=?)
                                       ORDER BY score DESC, id LIMIT ?""",
                    (match, service, service, depth),
                )
                if variant == "bm25":
                    return [dict(row) for row in rows.fetchmany(limit)]
                lexical = {row["id"]: row["score"] for row in rows}
            rows = conn.execute(
                """SELECT id, source, service, text, vector FROM chunks
                                   WHERE (? IS NULL OR service=?) ORDER BY id""",
                (service, service),
            )
            docs = {row["id"]: dict(row) for row in rows}
            if not docs:
                return []

        if self.remote:
            hits = self.remote.search(query, service, depth)
            # Ignore stale results until remote deletes become visible.
            vectors = {key: value for key, value in hits.items() if key in docs}
        elif self.dense:
            vectors = self.dense.search(query, docs)
        else:
            vectors = ranking.cosine(words, docs)
        scores = vectors if variant == "vector" else ranking.fuse(lexical, vectors, depth)

        if variant == "reranked" and scores:
            candidates = [docs[key] for key in ranking.ranked(scores, depth)]
            if self.remote:
                scores = self.remote.rerank(query, candidates)
            elif self.dense:
                scores = self.dense.rerank(query, candidates)
            else:
                features = ranking.rerank(words, candidates)
                scores = {key: value + scores[key] for key, value in features.items()}

        result = []
        for key in ranking.ranked(scores, limit):
            doc = docs[key]
            doc.pop("vector")
            result.append({**doc, "score": round(scores[key], 6)})
        return result


def evaluate(knowledge: Knowledge, cases: Path) -> dict:
    """Score full source paths, counting repeated chunks from a source only once in recall."""
    examples = json.loads(Path(cases).read_text(encoding="utf-8"))
    if not examples:
        raise ValueError("At least one labeled query is required")
    results = {}
    for variant in VARIANTS:
        recall, reciprocal, latency = [], [], []
        for case in examples:
            expected = set(case["sources"])
            start = perf_counter()
            hits = knowledge.search(case["query"], case.get("service"), 5, variant=variant)
            latency.append((perf_counter() - start) * 1000)
            paths = [hit["source"] for hit in hits]
            recall.append(len(expected.intersection(paths[:3])) / len(expected))
            reciprocal.append(
                next((1 / i for i, path in enumerate(paths, 1) if path in expected), 0)
            )
        results[variant] = {
            "recall_at_3": round(mean(recall), 4),
            "mrr_at_5": round(mean(reciprocal), 4),
            "top_1": round(reciprocal.count(1) / len(examples), 4),
            "median_ms": round(median(latency), 3),
        }
    return {"mode": knowledge.mode, "queries": len(examples), "variants": results}
