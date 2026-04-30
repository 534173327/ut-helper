"""Tests for LLMClient retry / back-off policy."""

from __future__ import annotations

import httpx
import pytest

from ut_helper.ga_core.llmcore import (
    LLMClient,
    LLMMessage,
    RetryPolicy,
)


class _FakeClient:
    """A fake httpx.Client substitute with a scripted sequence of outcomes."""

    def __init__(self, outcomes):
        self._outcomes = list(outcomes)
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def post(self, url, headers=None, json=None):  # noqa: ARG002
        self.calls += 1
        if not self._outcomes:
            raise RuntimeError("outcomes exhausted")
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _resp(status: int, body: dict | None = None, headers: dict | None = None) -> httpx.Response:
    """Build a real httpx.Response; has proper raise_for_status / .json()."""
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    body = body if body is not None else {"choices": [{"message": {"content": "ok"}}]}
    return httpx.Response(status, json=body, headers=headers or {}, request=req)


@pytest.fixture()
def fast_client():
    """A client with no real sleeping, for fast tests."""
    sleeps: list[float] = []
    client = LLMClient(
        base_url="https://example.invalid/v1",
        api_key="k",
        model="m",
        retry_policy=RetryPolicy(max_attempts=3, base_delay=0.01, jitter=0),
        sleep=lambda s: sleeps.append(s),
    )
    return client, sleeps


def _patch_http(monkeypatch, outcomes):
    fake = _FakeClient(outcomes)
    monkeypatch.setattr(httpx, "Client", lambda timeout=None: fake)
    return fake


def test_chat_succeeds_on_first_try(fast_client, monkeypatch):
    client, sleeps = fast_client
    fake = _patch_http(monkeypatch, [_resp(200)])
    res = client.chat([LLMMessage(role="user", content="hi")])
    assert res.content == "ok"
    assert fake.calls == 1
    assert sleeps == []  # no retries


def test_chat_retries_on_429(fast_client, monkeypatch):
    client, sleeps = fast_client
    fake = _patch_http(monkeypatch, [_resp(429), _resp(429), _resp(200)])
    res = client.chat([LLMMessage(role="user", content="hi")])
    assert res.content == "ok"
    assert fake.calls == 3
    assert len(sleeps) == 2  # slept before attempts 2 and 3
    # exponential: first ~0.01, second ~0.02
    assert sleeps[1] >= sleeps[0]


def test_chat_retries_on_5xx(fast_client, monkeypatch):
    client, _ = fast_client
    fake = _patch_http(monkeypatch, [_resp(500), _resp(502), _resp(200)])
    client.chat([LLMMessage(role="user", content="hi")])
    assert fake.calls == 3


def test_chat_does_not_retry_on_4xx_other_than_429(fast_client, monkeypatch):
    """401 (bad api key) should fail immediately—don't waste retries."""
    client, sleeps = fast_client
    fake = _patch_http(monkeypatch, [_resp(401, body={"error": "bad key"})])
    with pytest.raises(httpx.HTTPStatusError):
        client.chat([LLMMessage(role="user", content="hi")])
    assert fake.calls == 1
    assert sleeps == []


def test_chat_respects_retry_after_header(fast_client, monkeypatch):
    """If the server sends Retry-After, honor it (capped)."""
    client, sleeps = fast_client
    _patch_http(monkeypatch, [
        _resp(429, headers={"Retry-After": "2"}),
        _resp(200),
    ])
    client.chat([LLMMessage(role="user", content="hi")])
    assert len(sleeps) == 1
    # Retry-After=2 should take precedence over the ~0.01 default.
    assert sleeps[0] == 2.0


def test_chat_gives_up_after_max_attempts(fast_client, monkeypatch):
    client, _ = fast_client
    # Three retryable failures in a row; max_attempts=3 so the last one bubbles.
    _patch_http(monkeypatch, [_resp(503), _resp(503), _resp(503)])
    with pytest.raises(httpx.HTTPStatusError):
        client.chat([LLMMessage(role="user", content="hi")])


def test_chat_retries_on_connect_error(fast_client, monkeypatch):
    client, sleeps = fast_client
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    _patch_http(monkeypatch, [
        httpx.ConnectError("boom", request=req),
        _resp(200),
    ])
    client.chat([LLMMessage(role="user", content="hi")])
    assert len(sleeps) == 1


def test_chat_does_not_retry_on_read_timeout(fast_client, monkeypatch):
    """A long model call that hit the wall-clock timeout is unlikely to
    succeed on retry (and would triple token cost). Fail fast."""
    client, sleeps = fast_client
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    _patch_http(monkeypatch, [httpx.ReadTimeout("timed out", request=req)])
    with pytest.raises(httpx.ReadTimeout):
        client.chat([LLMMessage(role="user", content="hi")])
    assert sleeps == []


def test_chat_backoff_caps_at_max_delay(fast_client, monkeypatch):
    """Even if base_delay * 2**n would overflow, cap at max_delay."""
    client, sleeps = fast_client
    client.retry_policy = RetryPolicy(
        max_attempts=3, base_delay=100.0, max_delay=5.0, jitter=0
    )
    _patch_http(monkeypatch, [_resp(503), _resp(503), _resp(200)])
    client.chat([LLMMessage(role="user", content="hi")])
    for s in sleeps:
        assert s <= 5.0
