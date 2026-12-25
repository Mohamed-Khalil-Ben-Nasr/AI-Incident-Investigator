"""Small utilities shared by the three read-only telemetry clients."""

import base64
import binascii
import hashlib
import json
import re
from datetime import UTC, datetime

import httpx

MAX_BYTES = 4 * 1024 * 1024


class ResponseTooLarge(ValueError):
    """A smaller query may fit within the response budget."""


def request(client: httpx.Client, url: str, *, params=None, body=None) -> dict:
    """Cap decompressed responses even if a backend ignores the query limit."""
    method = "GET" if body is None else "POST"
    with client.stream(method, url, params=params, json=body) as response:
        response.raise_for_status()
        payload = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            if len(payload) + len(chunk) > MAX_BYTES:
                raise ResponseTooLarge("Response too large")
            payload.extend(chunk)
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise ValueError("Expected an object")
    return data


def evidence_id(prefix: str, *parts: str) -> str:
    """Use source identities, so repeated captures can cite the same evidence."""
    key = json.dumps(parts).encode()
    return prefix + hashlib.sha256(key).hexdigest()[:16]


def trace_id(value: str) -> str:
    """Jaeger's protobuf gateway may use base64 where logs use hex."""
    if re.fullmatch(r"[a-fA-F0-9]{16,32}", value):
        return value.lower()
    try:
        decoded = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return value
    return decoded.hex() if len(decoded) == 16 else value


def utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("Include a timezone offset or Z in timestamps")
    return value.astimezone(UTC)


def summary(value: str) -> str:
    # Limit what goes into a snapshot. This is not a substitute for collector redaction.
    return " ".join(value.split())[:300]
