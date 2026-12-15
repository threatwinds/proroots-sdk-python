"""Example: fork a git-backed conversation into two parallel review branches.

Run:
    WORKSPACE_CWD=/path/to/git/repo python examples/03_fork_parallel_branches.py
"""

from __future__ import annotations

import asyncio
import os
import sys

from proroots import AsyncProrootsClient


async def main() -> None:
    cwd = os.getenv("WORKSPACE_CWD", "")
    if not cwd:
        sys.exit("Set WORKSPACE_CWD to a git repository path before running this example.")

    async with AsyncProrootsClient() as client:
        cfg = await client.check_contract()
        base = await client.create_conversation(title="Base Review Context", cwd=cwd)

        # Prime shared context once on the base conversation.
        await client.run_turn(
            base.id,
            cfg.default_agent,
            "Briefly identify the main modules and entrypoints of this repository.",
        )

        branches = {
            "Security": "Audit the codebase for auth, injection, or path-traversal risks. Return top 3 findings.",
            "Performance": "Identify the top 3 potential bottlenecks or memory hot spots.",
        }

        async def run_branch(label: str, prompt: str) -> tuple[str, str]:
            forked = await client.fork_conversation(base.id)
            await client.set_conversation_title(forked.id, f"{label} Branch")
            turn = await client.run_turn(forked.id, cfg.default_agent, prompt)
            return label, turn.text

        results = await asyncio.gather(*(run_branch(k, v) for k, v in branches.items()))
        for label, text in results:
            print(f"\n=== {label} ===\n{text}")


if __name__ == "__main__":
    asyncio.run(main())
