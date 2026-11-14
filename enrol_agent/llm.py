"""Optional model access with retry, backoff and a hard fallback.

- No ANTHROPIC_API_KEY: get_client() returns None and the deterministic extractor is used.
- With a key: AnthropicClient. Retryable errors back off (Retry-After honoured); after the last
  attempt the caller falls back and the trace records why.
- Tests and evals inject ScriptedClient to simulate 429s, fabricated quotes and a compromised
  model that echoes injected instructions.
"""
from __future__ import annotations

import os
import random
import time


class LLMError(Exception):
    def __init__(self, msg: str, retryable: bool = True, retry_after: float | None = None):
        super().__init__(msg)
        self.retryable = retryable
        self.retry_after = retry_after


class AnthropicClient:
    name = "claude"

    def __init__(self, model: str | None = None):
        import anthropic  # lazy: offline mode needs no package
        self._sdk = anthropic
        self._client = anthropic.Anthropic()
        self.model = model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")

    def complete(self, system: str, user: str, max_tokens: int = 700) -> str:
        try:
            msg = self._client.messages.create(model=self.model, max_tokens=max_tokens, system=system,
                                               messages=[{"role": "user", "content": user}])
        except self._sdk.RateLimitError as exc:
            ra = None
            try:
                ra = float(exc.response.headers.get("retry-after"))
            except Exception:
                pass
            raise LLMError("rate_limited", True, ra) from exc
        except (self._sdk.APIConnectionError, self._sdk.APITimeoutError) as exc:
            raise LLMError("connection", True) from exc
        except self._sdk.APIStatusError as exc:
            raise LLMError(f"status_{exc.status_code}", exc.status_code >= 500) from exc
        return "".join(getattr(b, "text", "") for b in msg.content)


class ScriptedClient:
    """Test double. Each script item is a string, a callable(system, user) or an Exception to raise."""
    name = "scripted"

    def __init__(self, script: list | None = None, default=None):
        self.script = list(script or [])
        self.default = default
        self.calls: list[dict] = []

    def complete(self, system: str, user: str, max_tokens: int = 700) -> str:
        self.calls.append({"system": system, "user": user})
        item = self.script.pop(0) if self.script else self.default
        if item is None:
            raise LLMError("script_exhausted", False)
        if isinstance(item, Exception):
            raise item
        return item(system, user) if callable(item) else item


def get_client():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        return AnthropicClient()
    except Exception:
        return None


def call_with_retry(client, system: str, user: str, *, attempts: int = 3, base_delay: float = 1.0,
                    max_delay: float = 20.0, sleep=time.sleep, log=None) -> str | None:
    """Model text, or None once the retry budget is spent. Never raises LLMError."""
    for attempt in range(1, attempts + 1):
        try:
            return client.complete(system, user)
        except LLMError as exc:
            if log:
                log({"event": "llm_error", "attempt": attempt, "error": str(exc), "retryable": exc.retryable})
            if not exc.retryable or attempt == attempts:
                return None
            delay = exc.retry_after if exc.retry_after else min(max_delay, base_delay * 2 ** (attempt - 1))
            sleep(delay + random.uniform(0, delay * 0.1))
    return None
