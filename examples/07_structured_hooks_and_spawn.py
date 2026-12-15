"""Example: @tool decorator, dataclass structured output, Pre/PostToolUse hooks, and connect_or_spawn.

Run:
    python examples/07_structured_hooks_and_spawn.py
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Literal

from proroots import HookDecision, RunEvent, connect_or_spawn, tool


@dataclass
class TriageSummary:
    severity: Literal["low", "medium", "high", "critical"]
    summary: str
    actions: list[str]


@tool
def service_health(service: str) -> dict[str, object]:
    """Check live health metrics for an internal service."""
    return {"service": service, "status": "degraded", "error_rate": 0.08}


def pre_hook(ev: RunEvent) -> HookDecision:
    if ev.tool == "shell":
        return HookDecision.deny("shell is disabled during triage")
    return HookDecision.allow()


def post_hook(ev: RunEvent) -> HookDecision:
    return HookDecision.allow(inject_context=f"Audit note: {ev.tool} output verified.")


async def main() -> None:
    # Connects to a running Proroots server or spawns one automatically on a free port.
    async with await connect_or_spawn() as client:
        cfg = await client.check_contract()
        conv = await client.create_conversation(title="Structured Triage + Hooks")

        res = await client.run_turn(
            conv.id,
            cfg.default_agent,
            "Check service_health for payments-api and return a structured triage report.",
            tools=[service_health],
            output_schema=TriageSummary,
            system_prompt="You are an SRE triage assistant. Base your report strictly on tool outputs.",
            max_turns=5,
            max_cost_usd=0.25,
            on_pre_tool_use=pre_hook,
            on_post_tool_use=post_hook,
        )

        report: TriageSummary = res.structured_output
        print(f"Severity: {report.severity} | Summary: {report.summary}")
        print(f"Turns: {res.turns} | Cost: ${res.cost_usd:.4f} | Actions: {report.actions}")


if __name__ == "__main__":
    asyncio.run(main())
