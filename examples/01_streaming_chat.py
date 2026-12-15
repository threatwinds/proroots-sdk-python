"""Example: upload an attachment and stream thinking/text/tool events live.

Run:
    PROROOTS_URL=http://127.0.0.1:8080 python examples/01_streaming_chat.py
"""

from __future__ import annotations

import asyncio
import os
import sys

from proroots import AsyncProrootsClient, RunEvent


def on_event(ev: RunEvent) -> None:
    if ev.type == "thinking_chunk":
        print(f"\033[2m{ev.content}\033[0m", end="", file=sys.stderr, flush=True)
    elif ev.type == "model_chunk":
        print(ev.content, end="", flush=True)
    elif ev.type == "tool_call":
        print(f"\n[tool] calling {ev.tool}", file=sys.stderr, flush=True)


async def main() -> None:
    async with AsyncProrootsClient() as client:
        cfg = await client.check_contract()
        print(f"Connected to Proroots {cfg.version} (default agent: {cfg.default_agent})")

        conv = await client.create_conversation(
            title="Python Streaming Example",
            cwd=os.getenv("WORKSPACE_CWD", ""),
        )

        sample_log = (
            b"2026-12-15T10:01:02Z ERROR edge-eu upstream 502 latency_ms=4210\n"
            b"2026-12-15T10:01:05Z WARN edge-eu retry succeeded attempt=2\n"
        )
        att_id = await client.upload_attachment(conv.id, "edge.log", sample_log, "text/plain")

        turn = await client.run_turn(
            conv.id,
            cfg.default_agent,
            "Inspect the attached log snippet and give a two-bullet summary.",
            attachment_ids=[att_id],
            on_event=on_event,
        )

        print(
            f"\n\nStatus: {turn.status} | Tokens: {turn.total_tokens} "
            f"(prompt={turn.prompt_tokens}, completion={turn.completion_tokens}) | "
            f"Duration: {turn.duration_ms}ms"
        )


if __name__ == "__main__":
    asyncio.run(main())
