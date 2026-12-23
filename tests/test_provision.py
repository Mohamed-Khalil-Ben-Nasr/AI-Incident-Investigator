"""Exercise control-plane setup using scripted HTTP responses only."""

import json

import httpx
import pytest

from incident_investigator.knowledge.providers import PINECONE_VERSION
from incident_investigator.knowledge.provision import MODEL, provision

HOST = "runbooks.svc.pinecone.io"
FIELD = {"type": "string", "embed": {"model": MODEL}}
READY = {
    "host": HOST,
    "status": {"ready": True},
    "schema": {"fields": {"chunk_text": FIELD}},
}


@pytest.fixture
def api(monkeypatch):
    requests, responses = [], []

    def handle(request):
        assert request.url.host == "api.pinecone.io"
        assert request.headers["Api-Key"] == "test-key"
        assert request.headers["X-Pinecone-Api-Version"] == PINECONE_VERSION
        requests.append(request)
        return responses.pop(0)

    client = httpx.Client
    monkeypatch.setenv("PINECONE_API_KEY", "test-key")
    monkeypatch.setattr("incident_investigator.knowledge.provision.time.sleep", lambda _: None)
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    return requests, responses


def test_existing_index_is_read_only_even_with_create(api):
    requests, responses = api
    responses.append(httpx.Response(200, json=READY))
    assert provision("runbooks", create=True) == {
        "name": "runbooks",
        "created": False,
        "model": MODEL,
        "PINECONE_INDEX_HOST": HOST,
    }
    assert [(r.method, r.url.path) for r in requests] == [("GET", "/indexes/runbooks")]


def test_missing_index_requires_explicit_create(api):
    requests, responses = api
    responses.append(httpx.Response(404))
    with pytest.raises(ValueError, match="--create"):
        provision("runbooks")
    assert [r.method for r in requests] == ["GET"]


def test_create_once_then_poll_until_ready(api):
    requests, responses = api
    responses.extend(
        [
            httpx.Response(404),
            httpx.Response(201),
            httpx.Response(404),
            httpx.Response(200, json={"status": {"ready": False}}),
            httpx.Response(200, json=READY),
        ]
    )
    result = provision("runbooks", create=True)
    assert result["created"] and result["PINECONE_INDEX_HOST"] == HOST
    assert [r.method for r in requests] == ["GET", "POST", "GET", "GET", "GET"]
    assert requests[1].url.path == "/indexes"
    body = json.loads(requests[1].content)
    assert body["name"] == "runbooks"
    assert body["schema"] == READY["schema"]
    assert body["deployment"]["region"] == "us-east-1"


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"host": "runbooks.pinecone.io.example.org"}, "PINECONE_INDEX_HOST"),
        ({"schema": None}, "Incompatible index"),
        ({"schema": {"fields": {"chunk_text": {"type": "string"}}}}, "Incompatible index"),
    ],
)
def test_incompatible_index_is_never_replaced(api, overrides, message):
    requests, responses = api
    responses.append(httpx.Response(200, json=READY | overrides))
    with pytest.raises(ValueError, match=message):
        provision("runbooks", create=True)
    assert [r.method for r in requests] == ["GET"]


def test_auth_error_omits_provider_details(api):
    requests, responses = api
    responses.append(httpx.Response(401, text="private provider response"))
    with pytest.raises(RuntimeError, match="HTTP 401") as exc:
        provision("runbooks", create=True)
    assert "private" not in str(exc.value)
    assert "test-key" not in str(exc.value)
    assert [r.method for r in requests] == ["GET"]


def test_polling_is_bounded(api):
    requests, responses = api
    responses.extend(httpx.Response(200, json={"status": {"ready": False}}) for _ in range(30))
    with pytest.raises(RuntimeError, match="still starting"):
        provision("runbooks")
    assert len(requests) == 30
