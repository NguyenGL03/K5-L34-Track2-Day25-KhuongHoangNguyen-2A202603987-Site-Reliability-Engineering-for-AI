"""Weather agent with an instrumented HTTP tool call and an in-process mock LLM."""

import os
import random
import time
from http import HTTPStatus
from typing import Literal
from urllib.parse import urlsplit

import requests
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry.trace import SpanKind, StatusCode
from pydantic import BaseModel, Field, ValidationError

from telemetry import configure_tracer, record_http_status, server_span, trace_context

WEATHER_URL = os.environ["WEATHER_URL"]
WEATHER_ENDPOINT = urlsplit(WEATHER_URL)
TOOL_TIMEOUT_S = 0.5
MAX_TOOL_ATTEMPTS = 3
BACKOFF_BASE_S = 0.08
BACKOFF_CAP_S = 0.25
MOCK_MODEL = "weather-mock-v1"

app = FastAPI()
tracer = configure_tracer(__name__)


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8000)
    fault: Literal["tool_error", "tool_timeout", "llm_error"] | None = None


class WeatherReading(BaseModel):
    city: str
    condition: str
    temperature_c: int


class ToolFailure(Exception):
    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status


class MockModelError(Exception):
    pass


def weather_attempt(fault: str | None, resend_count: int) -> tuple[int, WeatherReading | None]:
    attrs = {
        "http.request.method": "POST",
        "url.full": WEATHER_URL,
        "server.address": WEATHER_ENDPOINT.hostname,
    }
    if WEATHER_ENDPOINT.port is not None:
        attrs["server.port"] = WEATHER_ENDPOINT.port
    if resend_count:
        attrs["http.request.resend_count"] = resend_count

    with tracer.start_as_current_span("POST", kind=SpanKind.CLIENT, attributes=attrs) as span:
        headers: dict[str, str] = {}
        trace_context.inject(headers)
        tool_fault = fault if fault in {"tool_error", "tool_timeout"} else None
        try:
            with requests.post(WEATHER_URL, json={"fault": tool_fault}, headers=headers,
                               timeout=TOOL_TIMEOUT_S, allow_redirects=False) as response:
                code = response.status_code
                record_http_status(span, code, client=True)
                if code != HTTPStatus.OK:
                    return code, None
                try:
                    return code, WeatherReading.model_validate_json(response.content)
                except ValidationError:
                    span.set_attribute("error.type", "invalid_weather_response")
                    raise ToolFailure(HTTPStatus.BAD_GATEWAY, "Invalid weather response") from None
        except requests.Timeout:
            span.set_attribute("error.type", "timeout")
            raise ToolFailure(HTTPStatus.GATEWAY_TIMEOUT, "Weather tool timed out") from None
        except requests.RequestException:
            span.set_attribute("error.type", "weather_transport_error")
            raise ToolFailure(HTTPStatus.BAD_GATEWAY, "Weather tool unavailable") from None


def get_weather(fault: str | None) -> WeatherReading:
    for resend_count in range(MAX_TOOL_ATTEMPTS):
        code, reading = weather_attempt(fault, resend_count)
        if reading is not None:
            return reading
        if not 500 <= code < 600:
            raise ToolFailure(HTTPStatus.BAD_GATEWAY, "Weather tool rejected the call")
        if resend_count + 1 < MAX_TOOL_ATTEMPTS:
            ceiling = min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2 ** resend_count)
            time.sleep(random.uniform(0, ceiling))
    raise ToolFailure(HTTPStatus.SERVICE_UNAVAILABLE, "Weather tool failed after three calls")


def estimated_tokens(value: str) -> int:
    return max(1, (len(value.encode("utf-8")) + 3) // 4)


def call_llm(query: str, reading: WeatherReading, fault: str | None) -> str:
    with tracer.start_as_current_span(
        f"chat {MOCK_MODEL}",
        attributes={
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "mock",
            "gen_ai.request.model": MOCK_MODEL,
            "gen_ai.usage.input_tokens": estimated_tokens(query) + estimated_tokens(reading.model_dump_json()),
            "gen_ai.usage.output_tokens": 0,
        },
    ) as span:
        time.sleep(0.16)
        if fault == "llm_error":
            raise MockModelError("Mock language model failed")
        answer = f"Dự báo mô phỏng tại {reading.city}: {reading.condition}, {reading.temperature_c} °C."
        span.set_attribute("gen_ai.usage.output_tokens", estimated_tokens(answer))
        span.set_status(StatusCode.OK)
        return answer


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/chat")
def chat(payload: ChatRequest, request: Request):
    with server_span(tracer, request) as span:
        try:
            reading = get_weather(payload.fault)
            answer = call_llm(payload.query, reading, payload.fault)
            status, body = HTTPStatus.OK, {"answer": answer}
        except ToolFailure as error:
            status, body = error.status, {"error": str(error)}
        except MockModelError as error:
            status, body = HTTPStatus.BAD_GATEWAY, {"error": str(error)}
        record_http_status(span, status)
        return JSONResponse(body, status_code=status)
