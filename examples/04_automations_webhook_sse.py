"""Example: trigger an automation (HMAC webhook or direct run), stream SSE, handle approvals.

Run:
    AUTOMATION_ID=my-automation WEBHOOK_SECRET=optional-secret python examples/04_automations_webhook_sse.py
"""

from __future__ import annotations

import asyncio
import os
import sys

from proroots import AsyncProrootsClient


async def main() -> None:
    automation_id = os.getenv("AUTOMATION_ID", "")
    if not automation_id:
        sys.exit("Set AUTOMATION_ID to an existing Proroots automation ID.")

    webhook_secret = os.getenv("WEBHOOK_SECRET", "")
    auto_approve = os.getenv("AUTO_APPROVE", "").lower() == "true"

    async with AsyncProrootsClient() as client:
        await client.check_contract()

        if webhook_secret:
            run = await client.trigger_automation_webhook(
                automation_id,
                {"source": "python-sdk-example", "target": "staging"},
                webhook_secret=webhook_secret,
            )
        else:
            run = await client.run_automation(automation_id, inputs={"target": "staging"})

        print(f"Started automation run {run.id} (status={run.status})")

        async for ev in client.stream_automation_run(run.id):
            status = ev.status or (ev.run.status if ev.run else "")
            print(f"[sse] type={ev.type} step={ev.step_id} status={status}")
            if status == "waiting_approval" and auto_approve:
                await client.approve_automation_run(run.id, note="auto-approved by Python SDK example")

        detail = await client.get_automation_run(run.id)
        print(f"Final status: {detail.run.status} ({len(detail.steps)} steps)")


if __name__ == "__main__":
    asyncio.run(main())
