"""One retry policy for every mock API call: Retry-After first, then capped exponential backoff with jitter.

429 and 5xx are retried. 4xx (other than 429) are not: they mean the request itself is wrong.
ConnectionLost is NOT retried here, because a write may have landed; the executor reconciles instead.
"""
from __future__ import annotations

import random

from .mock_apis import ConnectionLost, Response

RETRYABLE = {429, 500, 502, 503, 504}


class RetryBudgetExceeded(Exception):
    def __init__(self, last: Response):
        super().__init__(f"retry budget exceeded (last status {last.status})")
        self.last = last


def send(api, req: dict, sleep, attempts: int = 5, base: float = 1.0, cap: float = 60.0, on_retry=None) -> Response:
    last = None
    for attempt in range(1, attempts + 1):
        resp = api.request(req["method"], req["path"], params=req.get("params"), json=req.get("json"), headers=req.get("headers"))
        if resp.status not in RETRYABLE:
            return resp
        last = resp
        if attempt == attempts:
            break
        ra = resp.headers.get("Retry-After") or resp.headers.get("retry-after")
        delay = float(ra) if ra else min(cap, base * 2 ** (attempt - 1))
        delay += random.uniform(0, 0.1 * delay)
        if on_retry:
            on_retry({"status": resp.status, "attempt": attempt, "sleep_s": round(delay, 2)})
        sleep(delay)
    raise RetryBudgetExceeded(last)


__all__ = ["send", "RetryBudgetExceeded", "ConnectionLost", "RETRYABLE"]
