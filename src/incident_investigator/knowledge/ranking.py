"""The offline rankers operate on small runbook collections with no model download."""

import math
import re
from collections import Counter
from functools import lru_cache
from itertools import pairwise


def terms(text: str) -> list[str]:
    # Keep exact error codes and service names, discard common English question words.
    stop = {
        "a",
        "an",
        "and",
        "are",
        "can",
        "do",
        "for",
        "how",
        "in",
        "is",
        "of",
        "on",
        "or",
        "the",
        "to",
        "what",
        "when",
        "which",
        "why",
        "with",
    }
    return [word for word in re.findall(r"[^\W_]+", text.casefold()) if word not in stop]


def trigrams(words: list[str]) -> Counter:
    # Character fragments match related spellings such as timeout and timeouts.
    counts = Counter()
    for word in words:
        padded = f"^{word}$"
        counts.update(padded[i : i + 3] for i in range(len(word)))
    return counts


def unit_vector(counts: Counter, weights: dict) -> dict:
    vector = {
        key: (1 + math.log(count)) * weights[key] for key, count in counts.items() if key in weights
    }
    norm = math.sqrt(sum(value * value for value in vector.values()))
    return {key: value / norm for key, value in vector.items()}


@lru_cache(maxsize=2)
def vectorize(corpus: tuple):
    # The immutable corpus is the cache key. A changed passage refreshes document frequencies.
    counts = {doc_id: trigrams(terms(text)) for doc_id, text in corpus}
    frequencies = Counter(key for document in counts.values() for key in document)
    weights = {
        key: 1 + math.log((1 + len(corpus)) / (1 + freq)) for key, freq in frequencies.items()
    }
    return weights, {doc_id: unit_vector(count, weights) for doc_id, count in counts.items()}


def cosine(words: list[str], docs: dict) -> dict:
    weights, vectors = vectorize(tuple((key, doc["text"]) for key, doc in docs.items()))
    query = unit_vector(trigrams(words), weights)
    scores = {}
    for key, vector in vectors.items():
        score = sum(value * vector.get(term, 0) for term, value in query.items())
        if score > 0:
            scores[key] = score
    return scores


def ranked(scores: dict, limit: int) -> list[str]:
    return sorted(scores, key=scores.get, reverse=True)[:limit]


def fuse(left: dict, right: dict, depth: int) -> dict:
    # BM25 and cosine scores have different scales. RRF combines positions instead.
    scores = Counter()
    for ranking in (left, right):
        for rank, doc_id in enumerate(ranked(ranking, depth), start=1):
            scores[doc_id] += 1 / (60 + rank)
    return dict(scores)


def rerank(words: list[str], candidates: list[dict]) -> dict:
    """Break close matches using adjacent terms and terms in section headings."""
    wanted = set(words)
    phrases = set(pairwise(words))
    scores = {}
    for doc in candidates:
        tokens = terms(doc["text"])
        heading = terms(doc["text"].splitlines()[0])
        coverage = len(wanted.intersection(tokens)) / len(wanted)
        title = len(wanted.intersection(heading)) / len(wanted)
        proximity = len(phrases.intersection(pairwise(tokens))) / max(1, len(phrases))
        # A service named in the question gets a soft preference. Only an explicit
        # service filter excludes runbooks about neighboring dependencies.
        named = set(terms(doc["service"]))
        service = 0.35 if named and named <= wanted else 0
        scores[doc["id"]] = coverage + 0.5 * title + 0.5 * proximity + service
    return scores
