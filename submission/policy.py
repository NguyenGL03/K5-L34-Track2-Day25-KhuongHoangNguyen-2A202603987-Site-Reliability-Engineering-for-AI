"""Retry, circuit breaking and admission hooks for the gateway."""
from __future__ import annotations

import random
import threading
import time

CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 10.0,
    "max_inflight": 12,
    "tenant_rate_per_s": 10.0,
    "tenant_burst": 12,
    "breaker_failure_threshold": 4,
    "breaker_reset_s": 2.0,
}

BASE_BACKOFF_S = 0.04
MAX_BACKOFF_S = 0.2
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Apply full jitter with any provider retry-after as a minimum delay."""
    ceiling = min(MAX_BACKOFF_S, BASE_BACKOFF_S * 2 ** (attempt - 1))
    return max(0.0, retry_after_s or 0.0) + rng.uniform(0.0, ceiling)


def is_retryable(status: int) -> bool:
    """Retry throttling and selected transient provider errors."""
    return status in RETRYABLE_STATUSES


class CircuitBreaker:
    """Open after consecutive failures, then admit one recovery probe."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self._failures = 0
        self._open_until = 0.0
        self._generation = 0
        self._admission = threading.local()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self.state != "closed":
                if self.state != "open" or now() < self._open_until:
                    return False
                self.state = "half-open"
            self._admission.generation = self._generation
            return True

    def record(self, success: bool) -> None:
        with self._lock:
            # The gateway records each attempt on the thread it admitted.
            # An earlier request or retry cannot decide the outcome of a probe.
            if getattr(self._admission, "generation", None) != self._generation:
                return
            if success:
                self._failures = 0
                if self.state == "half-open":
                    self.state = "closed"
                    self._generation += 1
                return
            self._failures += 1
            if self.state == "half-open" or self._failures >= self.failure_threshold:
                self.state = "open"
                self._open_until = now() + self.reset_s
                self._generation += 1


class TokenBucket:
    """Refill up to burst capacity and debit one token per admitted request."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self._tokens = float(burst)
        self._updated_at = now()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            current = now()
            self._tokens = min(self.burst, self._tokens + (current - self._updated_at) * self.rate_per_s)
            self._updated_at = current
            if self._tokens < 1:
                return False
            self._tokens -= 1
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Bound the provider queue using the gateway's in-flight snapshot."""
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
