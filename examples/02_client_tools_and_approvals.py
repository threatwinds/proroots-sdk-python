"""Example: native Python client tools, policy-driven scoped approvals, and questions.

Run:
    PROROOTS_URL=http://127.0.0.1:8080 python examples/02_client_tools_and_approvals.py
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from proroots import ApprovalDecision, AsyncProrootsClient, ClientToolDef, RunEvent


def lookup_incident(args: dict[str, Any]) -> str:
    return json.dumps(
        {
            "id": args.get("incident_id", "unknown"),
            "service": "edge-gateway",
            "severity": "sev2",
            "summary": "Elevated 502 responses in EU-West after deploy #814",
        }
    )


async def check_service_slo(args: dict[str, Any]) -> str:
    # Tool handlers can be either sync or async functions.
    await asyncio.sleep(0.01)
    return json.dumps(
        {
            "service": args.get("service", "unknown"),
            "burn_rate_1h": 6.4,
            "budget_remain": "41%",
        }
    )


def approval_policy(ev: RunEvent) -> ApprovalDecision:
    if ev.tool == "shell":
        print(f"[policy] denied {ev.tool}")
        return ApprovalDecision(allowed=False)
    print(f"[policy] approved {ev.tool} (scope=session)")
    return ApprovalDecision(allowed=True, scope="session")


def answer_question(ev: RunEvent) -> str:
    print(f"[question] {ev.content}")
    return "Keep actions read-only; do not roll back yet."


async def main() -> None:
    async with AsyncProrootsClient() as client:
        cfg = await client.check_contract()
        conv = await client.create_conversation(title="Client Tools & Approvals")
        await client.set_conversation_tool_mode(conv.id, "ask")

        await client.declare_client_tools(
            conv.id,
            [
                ClientToolDef(
                    name="lookup_incident",
                    description="Fetch live incident details from our internal tracker by ID",
                    schema={
                        "type": "object",
                        "properties": {"incident_id": {"type": "string"}},
                        "required": ["incident_id"],
                    },
                ),
                ClientToolDef(
                    name="check_service_slo",
                    description="Return current error budget burn rate for a named service",
                    schema={
                        "type": "object",
                        "properties": {"service": {"type": "string"}},
                        "required": ["service"],
                    },
                ),
            ],
        )

        try:
            turn = await client.run_turn(
                conv.id,
                cfg.default_agent,
                "Investigate incident INC-42, check the affected service's SLO burn rate, and recommend next steps.",
                tool_handlers={
                    "lookup_incident": lookup_incident,
                    "check_service_slo": check_service_slo,
                },
                on_approval=approval_policy,
                on_question=answer_question,
            )
            print(turn.text)
        finally:
            await client.clear_client_tools(conv.id)


if __name__ == "__main__":
    asyncio.run(main())
