"""Serialize provider attempts, enforcing quotas, cooldown and recovery."""

from collections import deque
from datetime import datetime, timezone
from threading import Lock
from time import monotonic


class ProviderError(RuntimeError):
    """A redacted market-data provider failure."""


class RateLimited(ProviderError):
    def __init__(self, retry_after=10):
        self.retry_after = retry_after
        super().__init__("Provider rate limited the request.")


class RequestBudget:
    """One shared gate per provider worker, with one in-flight recovery probe."""

    def __init__(self, *, window_limit=4, daily_limit=500, failure_limit=3,
                 recovery_seconds=60, clock=monotonic, utc_now=None):
        self.window_limit = window_limit
        self.daily_limit = daily_limit
        self.failure_limit = failure_limit
        self.recovery_seconds = recovery_seconds
        self.clock = clock
        self.utc_now = utc_now or (lambda: datetime.now(timezone.utc))
        self._state_lock = Lock()
        self._attempt_lock = Lock()
        self._recent = deque()
        self._day = None
        self._today = 0
        self._consecutive = 0
        self._open_until = None
        self._cooldown = 0
        self._probing = False
        self._attempts = 0
        self._failures = 0
        self._last_success = None
        self._last_error = None

    def _refresh(self, now):
        day = self.utc_now().astimezone(timezone.utc).date()  # 05:30 IST reset
        if self._day is None or day > self._day:
            self._day, self._today = day, 0
        while self._recent and now - self._recent[0] > 10:
            self._recent.popleft()

    def call(self, operation):
        with self._attempt_lock:
            with self._state_lock:
                now = self.clock()
                self._refresh(now)
                if self._open_until is not None and now < self._open_until:
                    raise ProviderError("Provider circuit is open.")
                if now < self._cooldown or len(self._recent) >= self.window_limit or self._today >= self.daily_limit:
                    raise ProviderError("Provider request budget is exhausted.")
                self._probing = self._open_until is not None
                self._recent.append(now)
                self._today += 1
                self._attempts += 1
            try:
                result = operation()
            except Exception as exc:
                with self._state_lock:
                    self._failures += 1
                    if isinstance(exc, RateLimited):
                        self._cooldown = self.clock() + max(10, exc.retry_after)
                        self._last_error = "rate_limited"
                    else:
                        self._consecutive += 1
                        if self._probing or self._consecutive >= self.failure_limit:
                            self._open_until = self.clock() + self.recovery_seconds
                        self._last_error = "request_failed"
                    self._probing = False
                if isinstance(exc, RateLimited):
                    raise
                raise ProviderError("Provider request failed.") from None
            with self._state_lock:
                self._consecutive = 0
                self._open_until = None
                self._probing = False
                self._last_success = self.utc_now().astimezone(timezone.utc).isoformat()
                self._last_error = None
            return result

    def snapshot(self):
        with self._state_lock:
            now = self.clock()
            self._refresh(now)
            circuit = "closed"
            if self._probing:
                circuit = "half_open"
            elif self._open_until is not None:
                circuit = "open" if now < self._open_until else "probe_ready"
            cooldown = max(0, self._cooldown - now)
            return {
                "health": {
                    "status": "rate_limited" if cooldown else (
                        "degraded" if self._consecutive else ("healthy" if self._last_success else "idle")),
                    "total_requests": self._attempts, "failed_requests": self._failures,
                    "consecutive_failures": self._consecutive, "last_error": self._last_error,
                    "last_successful_update": self._last_success,
                },
                "circuit": {"state": circuit},
                "budget": {
                    "requests_today": self._today, "daily_limit": self.daily_limit,
                    "requests_last_10_seconds": len(self._recent), "window_limit": self.window_limit,
                    "cooldown_seconds": round(cooldown, 2),
                },
            }
