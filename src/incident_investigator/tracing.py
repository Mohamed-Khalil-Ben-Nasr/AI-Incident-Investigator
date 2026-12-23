"""Optional local OpenTelemetry export. Keep telemetry content out of span events."""

from pathlib import Path

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor


def enable(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    exporter = ConsoleSpanExporter(
        out=path.open("a", encoding="utf-8"),
        formatter=lambda span: span.to_json(indent=None) + "\n",
    )
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
