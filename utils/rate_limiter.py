"""
In-process sliding-window rate limiter.

In-process is enough because production runs a single uvicorn worker (see
Dockerfile). Running several workers or instances would give each its own
budget, so the effective limit would multiply by the worker count.
"""

import threading
import time
from collections import deque
from typing import Callable


class RateLimiter:
    # Keys whose windows have fully expired are swept once the table grows
    # past this, so one-off keys (a visitor who sent a single message) don't
    # accumulate for the life of the process.
    _SWEEP_THRESHOLD = 10_000

    def __init__(
        self,
        max_events: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_events = max_events
        self.window_seconds = window_seconds
        self._clock = clock
        self._events: dict[str, deque] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> float | None:
        """
        Record one event for key. Returns None if it is allowed, or the
        number of seconds until the next event would be allowed.

        A max_events of 0 or less disables the limiter.
        """
        if self.max_events <= 0:
            return None

        now = self._clock()
        cutoff = now - self.window_seconds

        with self._lock:
            events = self._events.setdefault(key, deque())
            while events and events[0] <= cutoff:
                events.popleft()

            if len(events) >= self.max_events:
                return max(events[0] + self.window_seconds - now, 0.0)

            events.append(now)

            if len(self._events) > self._SWEEP_THRESHOLD:
                self._sweep(cutoff)

        return None

    def _sweep(self, cutoff: float) -> None:
        for key in [k for k, v in self._events.items() if not v or v[-1] <= cutoff]:
            del self._events[key]
