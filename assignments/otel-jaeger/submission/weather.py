"""Standalone mock weather tool with independent HTTP telemetry."""

import time
from http import HTTPStatus
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from telemetry import configure_tracer, record_http_status, server_span

app = FastAPI()
tracer = configure_tracer(__name__)


class WeatherRequest(BaseModel):
    fault: Literal["tool_error", "tool_timeout"] | None = None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/weather")
def weather(payload: WeatherRequest, request: Request):
    with server_span(tracer, request) as span:
        if payload.fault == "tool_error":
            status, body = HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Mock weather service failed"}
        else:
            time.sleep(1.25 if payload.fault == "tool_timeout" else 0.08)
            status = HTTPStatus.OK
            body = {"city": "Hà Nội", "condition": "có nắng", "temperature_c": 28}
        record_http_status(span, status)
        return JSONResponse(body, status_code=status)
