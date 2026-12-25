"""Per-investigation inputs for the local dashboard."""

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from uuid import uuid4

from fastapi import HTTPException
from pydantic import AnyHttpUrl, BaseModel, Field, field_validator

from .knowledge import Knowledge, passages
from .models import Incident, Snapshot
from .telemetry import capture


class Connection(BaseModel):
    incident: Incident
    jaeger: AnyHttpUrl
    prometheus: AnyHttpUrl
    opensearch: AnyHttpUrl

    @field_validator("jaeger", "prometheus", "opensearch")
    @classmethod
    def base_url(cls, url):
        if any(x is not None for x in (url.username, url.password, url.query, url.fragment)):
            raise ValueError("Use a base URL without credentials, query or fragment.")
        return url

    def read(self):
        issues = []
        endpoints = {
            key: str(getattr(self, key)).rstrip("/")
            for key in ("jaeger", "prometheus", "opensearch")
        }
        try:
            rows = capture(
                self.incident.start,
                self.incident.end,
                self.incident.service,
                endpoints=endpoints,
                issues=issues,
            )
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
        return {"snapshot": Snapshot(incident=self.incident, observations=rows), "issues": issues}


class Guide(BaseModel):
    service: str = Field(pattern=r"^[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}$")
    text: str = Field(min_length=1, max_length=100000)

    @field_validator("text")
    @classmethod
    def check_body(cls, text):
        if "\x00" in text or not any(
            line.strip() and not line.startswith("#") for line in text.splitlines()
        ):
            raise ValueError("Include troubleshooting text below the heading.")
        return text


class Guided(BaseModel):
    snapshot: Snapshot
    runbooks: list[Guide] = Field(max_length=10)


@contextmanager
def sources(data, retrieval="local"):
    if isinstance(data, Snapshot):
        yield (
            data,
            Knowledge(Path("examples/runbooks"), Path(f".investigator/{retrieval}.db"), retrieval),
        )
        return

    # The MCP subprocess needs real files until the investigation finishes.
    # Keep uploads out of the shared Pinecone namespace.
    with TemporaryDirectory() as directory:
        root = Path(directory)
        docs = root / "docs"
        docs.mkdir()
        for index, guide in enumerate(data.runbooks):
            folder = docs / guide.service
            folder.mkdir(exist_ok=True)
            (folder / f"guide-{index + 1}.md").write_text(guide.text, encoding="utf-8")
        namespace = "guided-" + uuid4().hex if retrieval == "pinecone" else None
        yield data.snapshot, Knowledge(docs, root / "index.db", retrieval, namespace=namespace)


def prepare_index(knowledge):
    """Confirm a hosted vector is searchable before spending model quota."""
    stats = knowledge.index()
    if knowledge.namespace:
        first = next(passages(knowledge.docs))
        for delay in (0, 1, 2, 4, 8):
            sleep(delay)
            hits = knowledge.remote.search(first["text"][:500], first["service"], 5)
            if first["id"] in hits:
                break
        else:
            raise RuntimeError("Uploaded guides are not searchable yet.")
    return stats["chunks"]


def remove_upload(knowledge):
    # Clean up only IDs generated inside this job, including after partial upserts.
    if knowledge.namespace:
        ids = [doc["id"] for doc in passages(knowledge.docs)]
        knowledge.remote.sync([], ids)
