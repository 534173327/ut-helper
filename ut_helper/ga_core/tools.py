"""Atomic tool registry.

Tools are pure Python callables that accept kwargs and return a string
(or JSON-serializable value). They describe themselves via an OpenAI-style
JSON schema for function calling.
"""

from __future__ import annotations

import json
import os
import traceback
from dataclasses import dataclass
from typing import Any, Callable


ToolFunc = Callable[..., Any]

# Opt-in full traceback for tool errors (useful in development only).
# Default keeps error payloads small so we don't leak internals / burn tokens.
_DEBUG = bool(os.environ.get("UT_HELPER_DEBUG"))


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema
    func: ToolFunc

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [t.to_openai_schema() for t in self._tools.values()]

    def invoke(self, name: str, arguments: dict[str, Any] | str) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return json.dumps({"error": f"unknown tool: {name}"}, ensure_ascii=False)
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except json.JSONDecodeError as e:
                return json.dumps({"error": f"invalid json args: {e}"}, ensure_ascii=False)
        try:
            result = tool.func(**arguments)
            if not isinstance(result, str):
                result = json.dumps(result, ensure_ascii=False)
            return result
        except Exception as e:  # noqa: BLE001
            payload: dict[str, Any] = {"error": f"{type(e).__name__}: {e}"}
            if _DEBUG:
                payload["trace"] = traceback.format_exc()[-2000:]
            return json.dumps(payload, ensure_ascii=False)
