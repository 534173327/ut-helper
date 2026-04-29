"""Integration tests for the agent loop with a mock LLM (no network)."""

from __future__ import annotations

import json
from typing import Any

from ut_helper.ga_core.agent_loop import Agent, AgentConfig
from ut_helper.ga_core.llmcore import LLMMessage, LLMResponse
from ut_helper.ga_core.tools import Tool, ToolRegistry


class _MockLLM:
    """A scripted LLM that yields a pre-defined sequence of responses."""

    def __init__(self, responses: list[LLMResponse]):
        self._responses = list(responses)
        self.calls: list[list[LLMMessage]] = []

    def chat(self, messages, tools=None, temperature=0.3):  # noqa: ARG002
        # Deep-copy-ish: keep a shallow snapshot for assertions.
        self.calls.append(list(messages))
        if not self._responses:
            # If we run out of scripted responses, emit a final answer.
            return LLMResponse(content="(stop)", tool_calls=[], raw={})
        return self._responses.pop(0)


def _make_registry() -> tuple[ToolRegistry, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []

    def echo(**kwargs):
        calls.append(kwargs)
        return {"echo": kwargs}

    reg = ToolRegistry()
    reg.register(
        Tool(
            name="echo",
            description="echo back kwargs",
            parameters={"type": "object", "properties": {"x": {"type": "string"}}},
            func=echo,
        )
    )
    return reg, calls


def test_agent_terminates_without_tool_calls():
    llm = _MockLLM([LLMResponse(content="done", tool_calls=[], raw={})])
    reg, _ = _make_registry()
    agent = Agent(llm=llm, tools=reg, system_prompt="sys")
    res = agent.run("hi")
    assert res.final_text == "done"
    assert res.tool_calls_made == 0


def test_agent_executes_tool_then_answers():
    llm = _MockLLM(
        [
            LLMResponse(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "echo", "arguments": json.dumps({"x": "hi"})},
                    }
                ],
                raw={},
            ),
            LLMResponse(content="final", tool_calls=[], raw={}),
        ]
    )
    reg, calls = _make_registry()
    agent = Agent(llm=llm, tools=reg, system_prompt="sys")
    res = agent.run("please echo")
    assert res.final_text == "final"
    assert res.tool_calls_made == 1
    assert calls == [{"x": "hi"}]


def test_agent_autofills_missing_tool_call_id():
    """BUG-004: Providers that omit 'id' on tool_calls must still work.

    The agent must synthesize a non-empty id and propagate it consistently
    into both the assistant turn (tool_calls[i].id) and the tool turn
    (tool_call_id). Otherwise OpenAI/compatible servers respond 400.
    """
    llm = _MockLLM(
        [
            LLMResponse(
                content="",
                tool_calls=[
                    {
                        # No 'id' field here on purpose.
                        "type": "function",
                        "function": {"name": "echo", "arguments": "{}"},
                    }
                ],
                raw={},
            ),
            LLMResponse(content="ok", tool_calls=[], raw={}),
        ]
    )
    reg, _ = _make_registry()
    agent = Agent(llm=llm, tools=reg, system_prompt="sys")
    res = agent.run("trigger")

    # Find the assistant message carrying tool_calls and the following tool message.
    asst = [m for m in res.messages if m.role == "assistant" and m.tool_calls]
    tool = [m for m in res.messages if m.role == "tool"]
    assert asst and tool
    asst_id = asst[0].tool_calls[0]["id"]
    tool_id = tool[0].tool_call_id
    assert asst_id, "assistant tool_call must have a non-empty id"
    assert tool_id, "tool message must carry tool_call_id"
    assert asst_id == tool_id, "ids must match so the provider can correlate them"


def test_agent_max_steps_guard():
    """If the LLM keeps calling tools forever, the loop must bail out."""
    def never_ending_response():
        return LLMResponse(
            content="",
            tool_calls=[
                {
                    "id": "x",
                    "type": "function",
                    "function": {"name": "echo", "arguments": "{}"},
                }
            ],
            raw={},
        )

    llm = _MockLLM([never_ending_response() for _ in range(20)])
    reg, _ = _make_registry()
    agent = Agent(
        llm=llm,
        tools=reg,
        system_prompt="sys",
        config=AgentConfig(max_steps=3),
    )
    res = agent.run("loop")
    assert "达到最大步数" in res.final_text
    assert res.tool_calls_made == 3
