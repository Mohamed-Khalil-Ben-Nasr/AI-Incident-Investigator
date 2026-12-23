"""Reproducible retrieval tests. No network or model downloads."""

import httpx
import pytest

from incident_investigator.knowledge import Knowledge, passages
from incident_investigator.knowledge.providers import Pinecone


def test_sync_reconciles_changes_and_deletes(tmp_path):
    docs = tmp_path / "runbooks"
    docs.mkdir()
    path = docs / "checkout.md"
    path.write_text("# Checkout\nslow requests\n## Pool\nqueue depth high")
    index = Knowledge(docs, tmp_path / "index.db")
    assert index.index()["added"] == 2
    assert index.index()["unchanged"] == 2
    hit = index.search("queue")[0]
    assert hit["text"].startswith("Checkout / Pool")
    path.write_text("# Checkout\nslow requests\n## Pool\nconnections blocked")
    assert index.index() == {"chunks": 2, "added": 1, "removed": 1, "unchanged": 1}
    assert index.search("queue") == []
    assert index.search("blocked")[0]["id"] != hit["id"]
    path.unlink()
    assert index.index()["removed"] == 2
    assert not index.search("connections")


def test_service_filter_and_stable_ranking(tmp_path):
    docs = tmp_path / "notes"
    docs.mkdir()
    for service in ["cart", "payment"]:
        (docs / service).mkdir()
        (docs / service / "recovery.md").write_text("# Pool\nborrower timeouts")
    index = Knowledge(docs, tmp_path / "test.db")
    index.index()
    for variant in ["bm25", "vector", "hybrid", "reranked"]:
        results = index.search('timeout OR "borrower" : -', "cart", variant=variant)
        assert len(results) == 1 and results[0]["service"] == "cart"
        assert not index.search("pool", "missing", variant=variant)
        assert not index.search("   ", variant=variant)


def test_chunk_overlap(tmp_path):
    (tmp_path / "database.md").write_text(" ".join(str(i) for i in range(200)))
    first, second = passages(tmp_path)
    assert (
        first["text"].splitlines()[1].split()[-24:] == second["text"].splitlines()[1].split()[:24]
    )


def test_remote_hybrid_and_reranking(monkeypatch, tmp_path):
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "demo.svc.pinecone.io")
    docs = tmp_path / "docs"
    docs.mkdir()
    note = docs / "cart.md"
    note.write_text("# Redis\nSlow reads")
    calls = []

    def fake_post(url, **options):
        assert options["headers"]["Api-Key"] == "test"
        assert options["headers"]["X-Pinecone-Api-Version"] == (
            "2026-04" if url.endswith("rerank") else "2026-10"
        )
        body = options["json"]
        calls.append((url, body))
        data = {}
        if url.endswith("search"):
            assert body["filter"] == {"service": {"$eq": "cart"}}
            item = calls[0][1]["documents"][0]
            data = {
                "matches": [{"_id": item["_id"], "_score": 0.9}, {"_id": "stale", "_score": 0.8}]
            }
        if url.endswith("rerank"):
            data = {"data": [{"index": 0, "score": 0.95}]}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    db = tmp_path / "remote.db"
    index = Knowledge(docs, db, "pinecone")
    index.index()
    assert index.search("Redis", "cart")[0]["score"] == 0.95
    note.unlink()
    index.index()
    assert [url.split("/")[-1] for url, _ in calls] == ["upsert", "search", "rerank", "delete"]
    with pytest.raises(ValueError, match="backend"):
        Knowledge(docs, db).index()


def test_reject_untrusted_host(monkeypatch):
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "example.com")
    with pytest.raises(ValueError):
        Pinecone()
