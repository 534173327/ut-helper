"""Agent loop: perceive -> reason -> act (tool calls) -> reflect.

Runs a multi-turn chat with tool-calling against an LLM until the model
decides it's done (no more tool_calls) or max_steps reached.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .llmcore import LLMClient, LLMMessage
from .tools import ToolRegistry


@dataclass
class AgentConfig:
    max_steps: int = 12
    temperature: float = 0.3
    # Called with (role, content) for UI streaming hooks.
    on_event: Callable[[str, str], None] | None = None


@dataclass
class AgentResult:
    final_text: str
    messages: list[LLMMessage] = field(default_factory=list)
    tool_calls_made: int = 0


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        tools: ToolRegistry,
        system_prompt: str,
        config: AgentConfig | None = None,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.system_prompt = system_prompt
        self.config = config or AgentConfig()

    def run(self, user_input: str, history: list[LLMMessage] | None = None) -> AgentResult:
        messages: list[LLMMessage] = []
        messages.append(LLMMessage(role="system", content=self.system_prompt))
        if history:
            messages.extend(history)
        messages.append(LLMMessage(role="user", content=user_input))

        tool_calls_made = 0
        final_text = ""
        finished = False

        for _ in range(self.config.max_steps):
            resp = self.llm.chat(
                messages=messages,
                tools=self.tools.openai_schemas() or None,
                temperature=self.config.temperature,
            )

            # No tool calls -> assistant produced final answer.
            if not resp.tool_calls:
                final_text = resp.content
                messages.append(LLMMessage(role="assistant", content=final_text))
                if self.config.on_event:
                    self.config.on_event("assistant", final_text)
                finished = True
                break

            # Some providers may omit the `id` field on tool_calls, which
            # breaks the round-trip with the tool-role reply (OpenAI will 400
            # with "Missing parameter 'tool_call_id'"). Normalize here and
            # keep assistant + tool messages in sync. (BUG-004)
            normalized_calls: list[dict[str, Any]] = []
            for call in resp.tool_calls:
                call = dict(call)  # shallow copy – do not mutate provider payload
                if not call.get("id"):
                    call["id"] = f"call_{uuid.uuid4().hex[:12]}"
                normalized_calls.append(call)

            # Record the assistant turn that issued tool calls.
            messages.append(
                LLMMessage(
                    role="assistant",
                    content=resp.content or "",
                    tool_calls=normalized_calls,
                )
            )
            if resp.content and self.config.on_event:
                self.config.on_event("assistant_thought", resp.content)

            # Execute every tool call and append results.
            for call in normalized_calls:
                tool_calls_made += 1
                fn = call.get("function") or {}
                name = fn.get("name", "")
                args = fn.get("arguments", "{}")
                if self.config.on_event:
                    self.config.on_event("tool_call", f"{name} {args}")
                result = self.tools.invoke(name, args)
                if self.config.on_event:
                    preview = result if len(result) < 500 else result[:500] + "...<truncated>"
                    self.config.on_event("tool_result", f"{name} -> {preview}")
                messages.append(
                    LLMMessage(
                        role="tool",
                        content=result,
                        tool_call_id=call["id"],
                        name=name,
                    )
                )
        else:
            # Loop exhausted without a final answer. `for...else` runs only
            # when the loop wasn't broken out of. Kept explicit via `finished`
            # flag for readability.
            pass

        if not finished:
            final_text = "(达到最大步数，仍有工具调用未完成)"
            messages.append(LLMMessage(role="assistant", content=final_text))

        return AgentResult(final_text=final_text, messages=messages, tool_calls_made=tool_calls_made)
