# Proroots Python SDK (`proroots`)

Thin, MIT-licensed Python SDK (async-first + sync wrapper) for building agentic workflows on top of a running [Proroots](https://github.com/threatwinds/proroots) server (API contract `1`).

## Install

```bash
pip install proroots
```

## Quickstart: Agentic Workflow with Native Python Client Tools

```python
import asyncio
from proroots import ApprovalDecision, AsyncProrootsClient, ClientToolDef


async def main() -> None:
    async with AsyncProrootsClient() as client:  # reads PROROOTS_URL & PROROOTS_AUTH_TOKEN
        cfg = await client.check_contract()
        conv = await client.create_conversation(title="Python Workflow")

        await client.declare_client_tools(
            conv.id,
            [
                ClientToolDef(
                    name="lookup_customer",
                    description="Fetch a customer record by ID",
                    schema={
                        "type": "object",
                        "properties": {"customer_id": {"type": "string"}},
                        "required": ["customer_id"],
                    },
                )
            ],
        )

        try:
            turn = await client.run_turn(
                conv.id,
                cfg.default_agent,
                "Inspect customer CUST-99 and draft a status update.",
                tool_handlers={
                    "lookup_customer": lambda args: f'{{"id": "{args["customer_id"]}", "plan": "enterprise"}}',
                },
                on_approval=lambda ev: ApprovalDecision(allowed=True, scope="site"),
            )
            print(turn.text)
        finally:
            await client.clear_client_tools(conv.id)


asyncio.run(main())
```

## License

MIT — see [LICENSE](LICENSE).
