"""Reliability hooks called by the gateway for each request."""
from __future__ import annotations

import random
import threading
import time

CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 2.0,
    "max_inflight": 12,
    "tenant_rate_per_s": 10.0,
    "tenant_burst": 12,
    "breaker_failure_threshold": 5,
    "breaker_reset_s": 1.0,
}


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Apply capped full jitter and respect any provider-supplied minimum."""
    ceiling = min(0.150, 0.050 * 2 ** (min(attempt, 3) - 1))
    return max(retry_after_s or 0.0, rng.uniform(0.0, ceiling))


def is_retryable(status: int) -> bool:
    """Retry transient provider failures before trying the fallback."""
    return status in (502, 503, 504)


class CircuitBreaker:
    """Stop new requests to an unhealthy model, then admit one probe."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self.failures = 0
        self.reopen_at = 0.0
        self.generation = 0
        self.lock = threading.Lock()
        self.admission = threading.local()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "half-open":
                return False
            if self.state == "open":
                if now() < self.reopen_at:
                    return False
                self.state = "half-open"
            self.admission.generation = self.generation
            return True

    def record(self, success: bool) -> None:
        with self.lock:
            # Calls admitted before the circuit opened may still complete or retry.
            if getattr(self.admission, "generation", None) != self.generation:
                return
            if success:
                self.failures = 0
                self.state = "closed"
                return
            self.failures += 1
            if self.state == "half-open" or self.failures >= self.failure_threshold:
                self.state = "open"
                self.reopen_at = now() + self.reset_s
                self.generation += 1


class TokenBucket:
    """Refill continuously and spend one token per admitted request."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self.tokens = float(burst)
        self.updated_at = now()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            current = now()
            self.tokens = min(self.burst, self.tokens + (current - self.updated_at) * self.rate_per_s)
            self.updated_at = current
            if self.tokens < 1.0:
                return False
            self.tokens -= 1.0
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Bound in-flight work so the provider queue can drain under overload."""
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
