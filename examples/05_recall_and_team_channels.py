"""Example: search cross-session recall memory and post a message to a team channel.

Run:
    RECALL_QUERY=incident CHANNEL_ID=optional-id python examples/05_recall_and_team_channels.py
"""

from __future__ import annotations

import asyncio
import os

from proroots import AsyncProrootsClient


async def main() -> None:
    query = os.getenv("RECALL_QUERY", "incident")
    channel_id = os.getenv("CHANNEL_ID", "")

    async with AsyncProrootsClient() as client:
        await client.check_contract()

        hits = await client.search_recall(query, limit=5)
        print(f"Recall hits for {query!r}: {len(hits)}")
        for hit in hits:
            print(f"  - [{hit.get('conversation_id')}] {hit.get('title')}: {hit.get('snippet')}")

        channels = await client.list_channels()
        print(f"\nTeam channels ({len(channels)}):")
        for ch in channels:
            print(f"  - id={ch.get('id')} name={ch.get('name')}")

        if channel_id:
            await client.send_channel_message(
                channel_id,
                "Automated status check completed from Python SDK.",
            )
            print(f"\nPosted message to channel {channel_id}")


if __name__ == "__main__":
    asyncio.run(main())
