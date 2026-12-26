"""Example 08: runtime.json auto-discovery, Stateful Workspace tabs, Crew catalog & Knowledge Graph."""

from __future__ import annotations

import asyncio

from proroots import AGENT_GENERAL, connect_or_spawn


async def main() -> None:
    async with await connect_or_spawn() as client:
        cfg = await client.check_contract()
        print(f"Connected to Proroots {cfg.version} at {client.base_url} (default_agent={cfg.default_agent or AGENT_GENERAL})")

        workspaces = await client.list_workspaces()
        print(f"Registered workspaces: {len(workspaces)}")

        crew_catalog = await client.get_crew_catalog()
        print(f"Crew categories available: {len(crew_catalog)}")

        conv = await client.create_conversation(title="Python Stateful Tabs Demo")
        try:
            tabs = await client.set_conversation_context_mode(conv.id, "stateful")
            print(f"Conversation {conv.id} effective context mode: {tabs.effective_mode} (open tabs: {len(tabs.tabs)})")
        finally:
            await client.delete_conversation(conv.id)

        k_stats = await client.get_knowledge_stats()
        print(
            f"Knowledge graph active entries: {k_stats.get('active_entries', 0)}, "
            f"edges: {k_stats.get('graph_edges', 0)}"
        )


if __name__ == "__main__":
    asyncio.run(main())
