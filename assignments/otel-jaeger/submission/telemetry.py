"""OpenTelemetry setup and HTTP span attributes shared by both services."""

from fastapi import Request
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, SpanKind, StatusCode, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

trace_context = TraceContextTextMapPropagator()


def configure_tracer(scope: str) -> Tracer:
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return provider.get_tracer(scope)


def server_span(tracer: Tracer, request: Request):
    route = request.scope["route"].path
    address, port = request.scope["server"]
    return tracer.start_as_current_span(
        f"{request.method} {route}",
        context=trace_context.extract(request.headers),
        kind=SpanKind.SERVER,
        attributes={
            "http.request.method": request.method,
            "http.route": route,
            "url.path": route,
            "url.scheme": request.url.scheme,
            "server.address": address,
            "server.port": port,
        },
    )


def record_http_status(span: Span, status: int, *, client: bool = False) -> None:
    span.set_attribute("http.response.status_code", status)
    if status >= (400 if client else 500):
        span.set_status(StatusCode.ERROR)
        span.set_attribute("error.type", str(status))
