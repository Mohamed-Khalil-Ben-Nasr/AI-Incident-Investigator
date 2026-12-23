"""Manage a dedicated document index only when the operator requests setup."""

import os
import re
import time

import httpx

from .providers import PINECONE_VERSION, index_host

MODEL = "llama-text-embed-v2"


def provision(name: str, *, create: bool = False) -> dict:
    """Return the verified host. Never modify or replace an existing index."""
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,43}[a-z0-9])?", name):
        raise ValueError("Use a lowercase index name of up to 45 characters.")
    key = os.getenv("PINECONE_API_KEY", "").strip()
    if not key:
        raise ValueError("Set PINECONE_API_KEY before checking the index.")
    headers = {"Api-Key": key, "X-Pinecone-Api-Version": PINECONE_VERSION}
    try:
        with httpx.Client(
            base_url="https://api.pinecone.io", headers=headers, timeout=15, trust_env=False
        ) as client:
            result = client.get(f"/indexes/{name}")
            created = False
            if result.status_code == 404:
                if not create:
                    raise ValueError("Index missing. Use --create to provision a new index.")
                # Only rankable fields need a schema. Service and source are filter metadata.
                field = {"type": "string", "embed": {"model": MODEL}}
                result = client.post(
                    "/indexes",
                    json={
                        "name": name,
                        "deployment": {
                            "deployment_type": "managed",
                            "cloud": "aws",
                            "region": "us-east-1",
                        },
                        "read_capacity": {"mode": "OnDemand"},
                        "schema": {"fields": {"chunk_text": field}},
                    },
                )
                result.raise_for_status()
                created = True
            # A successful POST may have no body. Only trust the subsequent GET.
            for attempt in range(30):
                if attempt:
                    time.sleep(2)
                if created or attempt:
                    result = client.get(f"/indexes/{name}")
                if created and result.status_code == 404:
                    # The new index can take a moment to appear. Never submit another POST.
                    continue
                result.raise_for_status()
                data = result.json()
                if data.get("status", {}).get("ready"):
                    fields = (data.get("schema") or {}).get("fields", {})
                    text = fields.get("chunk_text", {})
                    model = (text.get("embed") or {}).get("model")
                    if text.get("type") != "string" or model != MODEL:
                        raise ValueError("Incompatible index. Choose a new dedicated index name.")
                    return {
                        "name": name,
                        "created": created,
                        "model": model,
                        "PINECONE_INDEX_HOST": index_host(data.get("host") or ""),
                    }
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"Pinecone setup returned HTTP {exc.response.status_code}. Check project permissions and limits."
        ) from None
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Pinecone setup failed ({type(exc).__name__}).") from None
    raise RuntimeError("Index is still starting. Check again without --create.")
