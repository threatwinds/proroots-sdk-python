"""Example: synchronous ProrootsClient wrapper for scripts, CLIs, and cron jobs.

Run:
    PROROOTS_URL=http://127.0.0.1:8080 python examples/06_sync_client.py
"""

from __future__ import annotations

from proroots import ClientToolDef, ProrootsClient


def main() -> None:
    client = ProrootsClient()
    cfg = client.check_contract()
    conv = client.create_conversation(title="Sync Python Script")

    client.declare_client_tools(
        conv.id,
        [
            ClientToolDef(
                name="current_env",
                description="Return the deployment environment name",
                schema={"type": "object", "properties": {}},
            )
        ],
    )
    try:
        turn = client.run_turn(
            conv.id,
            cfg.default_agent,
            "Call current_env and reply with a one-line greeting for that environment.",
            tool_handlers={"current_env": lambda _args: "production-eu"},
        )
        print(turn.text)
    finally:
        client.clear_client_tools(conv.id)


if __name__ == "__main__":
    main()
