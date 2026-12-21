"""Tests for fine-grained token breakdown in ``context.inspect``."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import tobi_harness.kernel  # noqa: F401
from tobi_harness.app_server.methods.context import _compute_context_breakdown


class _FakeEngine:
    def __init__(self, messages: list[dict[str, Any]], budget: int = 100_000) -> None:
        self._messages = messages
        self.config = SimpleNamespace(context_budget=budget)
        self.horizon_step = 0

    def render(self) -> list[dict[str, Any]]:
        return list(self._messages)


class _FakeRegistry:
    def schema(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "read_file",
                "description": "Read a workspace file",
                "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
            },
            {
                "name": "shell",
                "description": "Run a shell command",
                "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}},
            },
        ]


def test_context_breakdown_attributes_all_categories() -> None:
    static_prefix = (
        "# Core Instructions\nYou are Tobi.\n\n"
        "# Available Skills\n- deploy: Deploy workflow\n\n"
        "# Deferred External Tools\n- mcp_github: GitHub API\n"
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "[Folded steps 1-2] Earlier setup summary."},
        {"role": "user", "content": "Please inspect SKILL.md and run tests."},
        {
            "role": "assistant",
            "content": "Checking skill and running tests.",
            "reasoning_content": "First read the skill instructions, then execute pytest.",
            "tool_calls": [
                {
                    "id": "call_skill",
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "arguments": '{"path":"skills/deploy/SKILL.md"}',
                    },
                },
                {
                    "id": "call_sh",
                    "type": "function",
                    "function": {"name": "shell", "arguments": '{"command":"pytest -q"}'},
                },
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_skill",
            "name": "read_file",
            "content": "# Deploy Skill\nStep 1: build\nStep 2: push",
        },
        {
            "role": "tool",
            "tool_call_id": "call_sh",
            "name": "shell",
            "content": "12 passed in 0.4s",
        },
    ]
    st = SimpleNamespace(
        static_prefix=static_prefix,
        registry=_FakeRegistry(),
        engine=_FakeEngine(messages, budget=200_000),
    )

    bd = _compute_context_breakdown(st, {"prompt_tokens": 500})
    cats = {c["id"]: c for c in bd["categories"]}

    assert cats["system_prompt"]["tokens"] > 0
    assert cats["skills"]["tokens"] > 0
    # Both the skills index in static_prefix and the read_file(SKILL.md) tool result count as skills
    assert cats["skills"]["items"] == 2
    assert cats["tools"]["tokens"] > 0
    assert cats["user_messages"]["tokens"] > 0
    assert cats["tool_calls"]["tokens"] > 0
    assert cats["tool_results"]["tokens"] > 0
    assert cats["reasoning"]["tokens"] > 0
    assert cats["assistant"]["tokens"] > 0
    assert cats["folded"]["tokens"] > 0
    assert bd["free_tokens"] == 200_000 - max(500, bd["estimated_total_tokens"])
    assert any(t["name"] == "shell" and t["calls"] == 1 for t in bd["top_tools"])
