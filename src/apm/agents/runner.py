"""Shared runner: one Claude Agent SDK ``query()`` per agent, locked down and audited."""

from __future__ import annotations

import json
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    ToolUseBlock,
    query,
)
from pydantic import BaseModel

from ..store import ITSMStore
from ..tools import build_itsm_server

T = TypeVar("T", bound=BaseModel)

# The Agent SDK ships Claude Code's built-in tools. These agents only get the ITSM tools, so everything
# else is denied. permission_mode="dontAsk" additionally denies any tool that is not pre-approved.
_BUILTIN_DENY = [
    "Bash", "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep",
    "WebFetch", "WebSearch", "Task", "Agent", "NotebookEdit", "TodoWrite",
]


class AgentError(RuntimeError):
    pass


@dataclass
class RunMeta:
    agent: str
    turns: int
    cost_usd: float | None
    session_id: str | None
    seconds: float
    model: str | None = None  # the model that actually answered


class AuditLog:
    """Append-only JSONL record of every tool call and agent result."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, agent: str, event: str, **data) -> None:
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "agent": agent, "event": event, **data}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")


async def run_agent(
    *,
    name: str,
    system_prompt: str,
    prompt: str,
    store: ITSMStore,
    schema: type[T],
    audit: AuditLog,
    model: str | None = None,
    max_turns: int = 25,
    max_budget_usd: float = 2.0,
    tools: set[str] | None = None,
) -> tuple[T, RunMeta]:
    server, allowed = build_itsm_server(store, only=tools)
    options = ClaudeAgentOptions(
        system_prompt=system_prompt,
        mcp_servers={"itsm": server},
        allowed_tools=allowed,
        disallowed_tools=_BUILTIN_DENY,
        permission_mode="dontAsk",
        setting_sources=[],  # ignore user/project settings and CLAUDE.md
        cwd=tempfile.mkdtemp(prefix="apm-agent-"),  # empty dir: nothing to read even if a tool slipped through
        output_format={"type": "json_schema", "schema": schema.model_json_schema()},
        max_turns=max_turns,
        max_budget_usd=max_budget_usd,
        model=model,
    )

    t0 = time.time()
    result: ResultMessage | None = None
    used_model: str | None = None
    audit.record(name, "start", model=model, prompt_chars=len(prompt))
    async for msg in query(prompt=prompt, options=options):
        if isinstance(msg, AssistantMessage):
            used_model = getattr(msg, "model", None) or used_model
            for block in msg.content:
                if isinstance(block, ToolUseBlock) and block.name != "StructuredOutput":
                    audit.record(name, "tool_call", tool=block.name, input=block.input)
        elif isinstance(msg, ResultMessage):
            result = msg

    if result is None:
        raise AgentError(f"{name}: no result message")
    meta = RunMeta(name, result.num_turns, result.total_cost_usd, result.session_id, round(time.time() - t0, 1), used_model)
    audit.record(name, "result", subtype=result.subtype, is_error=result.is_error, turns=meta.turns, cost_usd=meta.cost_usd, model=used_model)

    if result.is_error or result.subtype != "success" or not result.structured_output:
        raise AgentError(f"{name}: run failed (subtype={result.subtype}, stop_reason={result.stop_reason})")
    return schema.model_validate(result.structured_output), meta
