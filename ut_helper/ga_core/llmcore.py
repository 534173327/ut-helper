"""LLM abstraction layer.

Speaks the OpenAI chat-completions protocol, which is widely compatible
(OpenAI, Kimi, DeepSeek, OpenRouter, many self-hosted gateways).
For providers that don't follow it, users can point base_url at a
compatible proxy.
"""

from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator

import httpx


logger = logging.getLogger("ut_helper.llm")


# ---- retry policy ----

# Status codes considered transient; we'll retry with back-off.
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}

# Status codes where retry is a waste of tokens / time.
#   400: bad request (malformed JSON, bad tool schema)
#   401: missing or invalid API key
#   403: forbidden (geo / moderation)
#   404: wrong model name / endpoint
# Kept implicit: anything not in _RETRYABLE_STATUS.

# httpx exception classes that indicate a transient transport issue.
_RETRYABLE_EXCEPTIONS = (
    httpx.ConnectError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.RemoteProtocolError,
    httpx.PoolTimeout,
    httpx.ConnectTimeout,
)


@dataclass
class RetryPolicy:
    max_attempts: int = 3         # total attempts incl. the first call
    base_delay: float = 1.0       # seconds; 2^n * base_delay on attempt n
    max_delay: float = 20.0
    jitter: float = 0.2           # 0..1 fraction of delay to randomize
    respect_retry_after: bool = True


def _compute_backoff(attempt: int, policy: RetryPolicy, retry_after: float | None) -> float:
    """Return seconds to sleep before next attempt (1-indexed)."""
    if retry_after is not None and policy.respect_retry_after:
        return min(retry_after, policy.max_delay)
    base = policy.base_delay * (2 ** (attempt - 1))
    base = min(base, policy.max_delay)
    if policy.jitter > 0:
        # full-jitter-lite: random number in [base * (1-j), base * (1+j)]
        spread = base * policy.jitter
        base = base + random.uniform(-spread, spread)
    return max(0.0, base)


def _parse_retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("Retry-After") if resp is not None else None
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        return None


# ---- LLM data classes ----


@dataclass
class LLMMessage:
    role: str  # system / user / assistant / tool
    content: str
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.name:
            d["name"] = self.name
        if self.tool_call_id:
            d["tool_call_id"] = self.tool_call_id
        if self.tool_calls:
            d["tool_calls"] = self.tool_calls
        return d


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[dict[str, Any]]
    raw: dict[str, Any]


class LLMClient:
    """OpenAI-compatible chat client, with transient-error retry/back-off."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 120.0,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.retry_policy = retry_policy or RetryPolicy()
        # Indirection for tests; default to time.sleep.
        self._sleep = sleep or time.sleep

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _post_with_retry(self, url: str, payload: dict[str, Any]) -> httpx.Response:
        """POST with transient-error retry. Raises on final failure."""
        policy = self.retry_policy
        last_exc: Exception | None = None
        last_resp: httpx.Response | None = None

        for attempt in range(1, policy.max_attempts + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    r = client.post(url, headers=self._headers(), json=payload)
                if r.status_code < 400 or r.status_code not in _RETRYABLE_STATUS:
                    # Success path OR a non-retryable error: bubble up via raise_for_status
                    # (we let the caller handle it).
                    return r
                # Retryable HTTP status.
                last_resp = r
                last_exc = None
                if attempt == policy.max_attempts:
                    return r  # caller will raise_for_status on it
                delay = _compute_backoff(attempt, policy, _parse_retry_after(r))
                logger.warning(
                    "LLM request HTTP %s, retrying in %.1fs (attempt %d/%d)",
                    r.status_code, delay, attempt, policy.max_attempts,
                )
                self._sleep(delay)
            except _RETRYABLE_EXCEPTIONS as e:
                last_exc = e
                last_resp = None
                if attempt == policy.max_attempts:
                    raise
                delay = _compute_backoff(attempt, policy, None)
                logger.warning(
                    "LLM request transport error (%s), retrying in %.1fs (attempt %d/%d)",
                    type(e).__name__, delay, attempt, policy.max_attempts,
                )
                self._sleep(delay)
            # httpx.ReadTimeout and other non-retryable exceptions: re-raise immediately.

        # Should be unreachable; defensive fallback.
        if last_resp is not None:
            return last_resp
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("LLM request failed with no response and no exception recorded")

    def chat(
        self,
        messages: list[LLMMessage],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.3,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        url = f"{self.base_url}/chat/completions"
        r = self._post_with_retry(url, payload)
        r.raise_for_status()
        data = r.json()

        choice = data["choices"][0]["message"]
        return LLMResponse(
            content=choice.get("content") or "",
            tool_calls=choice.get("tool_calls") or [],
            raw=data,
        )

    def chat_stream(
        self,
        messages: list[LLMMessage],
        temperature: float = 0.3,
    ) -> Iterator[str]:
        """Stream text-only chunks. Tool calls are not supported in stream mode here.

        Note: stream endpoints aren't retried mid-stream; we only retry on
        establish errors (not implemented here to keep the streaming path
        simple—users who need streaming retry can fall back to chat()).
        """
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "stream": True,
        }
        url = f"{self.base_url}/chat/completions"
        with httpx.Client(timeout=self.timeout) as client:
            with client.stream("POST", url, headers=self._headers(), json=payload) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line:
                        continue
                    if line.startswith("data: "):
                        line = line[6:]
                    if line.strip() == "[DONE]":
                        break
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        yield content
