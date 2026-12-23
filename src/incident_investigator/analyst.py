"""A transparent, conservative comparator for the agent experiments."""

from .models import Diagnosis, Incident
from .tools import Tools


def fixed_packet(incident: Incident, tools: Tools) -> list[dict]:
    """The fixed baseline always gets the same four bounded tool results."""
    return [
        *tools.query_metrics(),
        *tools.search_traces(),
        *tools.search_logs(),
        *tools.search_knowledge(incident.symptom),
    ]


def anomalous(metric: dict) -> bool:
    # This rule assumes higher is worse (latency, error rate, memory, queues).
    baseline, value = metric.get("baseline"), metric.get("value")
    if value is None:
        return False
    if baseline is None:
        # A new service may have no prior samples. Only use an absolute threshold
        # for a known fraction. The decision still requires the failing trace.
        return (
            metric.get("name") == "error_rate"
            and metric.get("unit") == "fraction"
            and 0.1 <= value <= 1
        )
    return value > 2 * baseline >= 0


def descendants(trace: list[dict], root: dict) -> list[dict]:
    """Ignore sibling requests outside the affected service's call tree."""
    path = {root["id"]}
    for _ in trace:
        children = {row["id"] for row in trace if row.get("parent_id") in path}
        if children <= path:
            break
        path.update(children)
    return [row for row in trace if row["id"] in path]


def describe(row: dict) -> str:
    """Display fractions as percentages while keeping raw values in the citations."""
    if row.get("name") == "error_rate" and row.get("unit") == "fraction" and "value" in row:
        baseline = row.get("baseline")
        previous = f", up from {baseline:.1%}" if baseline is not None else " (no baseline)"
        return f"The sampled {row['service']} error rate was {row['value']:.1%}{previous}"
    return row["summary"].rstrip(".")


def investigate(incident: Incident, tools: Tools) -> Diagnosis:
    metrics = tools.query_metrics()
    logs = tools.search_logs()
    roots = tools.search_traces(incident.service)
    traces = {}
    candidates = {}
    # Inspect a few slow/failed requests, keeping one example per service.
    for root in roots[:5]:
        key = root.get("trace_id")
        if not key:
            continue
        if key not in traces:
            traces[key] = tools.get_trace(key)
        path = descendants(traces[key], root)
        # A failing parent often just propagated its child's error.
        failed_parents = {span.get("parent_id") for span in path if span["error"]}
        for span in path:
            service = span["service"]
            if span["id"] in failed_parents:
                continue
            if not span["error"] and (span.get("duration_ms") or 0) < 500:
                continue
            errors = [
                r
                for r in logs
                if r["service"] == service and r["error"] and r.get("trace_id") in (None, key)
            ]
            spikes = [m for m in metrics if m["service"] == service and anomalous(m)]
            # A slow request needs both forms of corroboration. A failed request
            # needs at least one. A manual alone never establishes the diagnosis.
            if (errors and spikes) or (span["error"] and (errors or spikes)):
                candidates.setdefault(service, (root, span, errors[:1], spikes[:2]))

    if len(candidates) != 1:
        if candidates:
            signals = [s for _, s, _, _ in candidates.values()]
            cause = "Multiple dependencies failed. The sample cannot separate their effects."
        else:
            signals = [*roots[:1], *[m for m in metrics if m["service"] == incident.service][:2]]
            cause = "No request in the sample has a failure or delay with enough corroborating evidence."
        return Diagnosis(
            status="inconclusive",
            service=None,
            cause=cause,
            evidence_ids=[r["id"] for r in signals],
            alternatives=list(candidates),
            next_steps=[
                "Collect more failed and successful traces in the same window.",
                "Compare logs and latency by service and revision.",
            ],
        )

    service, (root, span, errors, spikes) = next(iter(candidates.items()))
    observations = [span, *errors, *spikes]
    query = " ".join(row["summary"] for row in observations)[:1000]
    passages = tools.search_knowledge(query, service)[:1]
    citations = [root, *observations, *passages]
    steps = [f"Compare failed and successful {service} requests by revision and replica."]
    if passages:
        steps.append("Review " + passages[0]["text"].splitlines()[0] + ".")
    return Diagnosis(
        status="likely",
        service=service,
        cause=". ".join(describe(row) for row in observations) + ".",
        evidence_ids=list(dict.fromkeys(r["id"] for r in citations)),
        alternatives=[
            f"An unobserved dependency or upstream input could explain the {service} failure."
            if span["error"]
            else f"A dependency outside the captured trace may be delaying {service}."
        ],
        next_steps=steps,
    )
