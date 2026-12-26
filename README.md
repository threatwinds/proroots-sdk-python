# Proroots Python SDK (`proroots`)

[![CI](https://github.com/threatwinds/proroots-sdk-python/actions/workflows/ci.yml/badge.svg)](https://github.com/threatwinds/proroots-sdk-python/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Thin, MIT-licensed Python SDK (async-first `AsyncProrootsClient` + synchronous `ProrootsClient` wrapper) for building agentic workflows on top of a running [Proroots](https://github.com/threatwinds/proroots) server (`API_CONTRACT = 1`).

`proroots` handles the runtime (LLM routing, memory/recall, Docker sandboxing, browser/shell/LSP tools, vaults, policy enforcement, persistence); this SDK lets your Python code orchestrate conversations, expose native Python functions as agent tools, stream live WebSocket/SSE events, and trigger multi-step automations.

## Installation

Requires Python `3.10+`.

Install directly from GitHub (`v0.3.0`):

```bash
pip install "git+https://github.com/threatwinds/proroots-sdk-python.git@v0.3.0"
# or with uv:
uv pip install "git+https://github.com/threatwinds/proroots-sdk-python.git@v0.3.0"
```

*(Once published to PyPI: `pip install proroots`.)*

## Configuration & Transport Security

Both `AsyncProrootsClient()` and `ProrootsClient()` read defaults from environment variables when constructor arguments are omitted:

| Parameter | Environment Variable | Default | Notes |
|---|---|---|---|
| `base_url` | `PROROOTS_URL` | Live `runtime.json` discovery, then `http://127.0.0.1:8080` | Auto-discovers running desktop/headless Proroots dynamic loopback ports |
| `auth_token` | `PROROOTS_AUTH_TOKEN`, then `PROROOTS_API_KEY` | *(empty)* | Sent as `Authorization: Bearer <token>` on HTTP, WebSocket, and SSE |
| `config_dir` | `PROROOTS_CONFIG_DIR` | `~/.config/proroots` | Directory inspected by `discover_runtime_url` for `runtime.json` |
| `timeout` | — | `30.0` (seconds) | Default HTTP call timeout |
| `upload_timeout` | — | `300.0` (seconds) | Multipart attachment upload timeout |

**Built-in safety defaults:**
- Refuses to transmit bearer tokens over cleartext `http://` to any non-loopback host (use `https://` for remote servers).
- Disables automatic HTTP redirects (`follow_redirects=False`) so credentials cannot leak across origins.
- Validates and escapes URL path segments (rejecting `/`, `\`, `..`, control chars).

## Quickstart (Async)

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
                on_question=lambda ev: "Keep the update concise (3 bullets max).",
                on_event=lambda ev: print(ev.content, end="", flush=True)
                if ev.type == "model_chunk"
                else None,
            )
            print(f"\n[{turn.status} — {turn.total_tokens} tokens]")
        finally:
            await client.clear_client_tools(conv.id)


asyncio.run(main())
```

## Quickstart (Synchronous Scripts)

For CLI tools or notebooks that don't manage an event loop, use `ProrootsClient`:

```python
from proroots import ProrootsClient

client = ProrootsClient()
cfg = client.check_contract()
conv = client.create_conversation(title="Quick Script")
turn = client.run_turn(conv.id, cfg.default_agent, "Summarize the current git status.")
print(turn.text)
```

## Runnable Examples

All examples in `examples/` are syntax-checked in CI across Python 3.10, 3.12, and 3.13:

| Example | What it demonstrates | Run command |
|---|---|---|
| [01_streaming_chat.py](examples/01_streaming_chat.py) | Contract check, attachment upload, live streaming of `thinking_chunk`, `model_chunk`, and tool calls | `python examples/01_streaming_chat.py` |
| [02_client_tools_and_approvals.py](examples/02_client_tools_and_approvals.py) | Sync + async native Python client tools, policy-based scoped approvals, and `on_question` | `python examples/02_client_tools_and_approvals.py` |
| [03_fork_parallel_branches.py](examples/03_fork_parallel_branches.py) | Branching a git-backed conversation (`fork_conversation`) into parallel `asyncio.gather` runs | `WORKSPACE_CWD=/path/to/repo python examples/03_fork_parallel_branches.py` |
| [04_automations_webhook_sse.py](examples/04_automations_webhook_sse.py) | HMAC-SHA256 webhook trigger (`trigger_automation_webhook`), live SSE stream, and approval gate | `AUTOMATION_ID=my-flow python examples/04_automations_webhook_sse.py` |
| [05_recall_and_team_channels.py](examples/05_recall_and_team_channels.py) | Cross-session `search_recall`, listing teammates/channels, and posting to a channel | `python examples/05_recall_and_team_channels.py` |
| [06_sync_client.py](examples/06_sync_client.py) | Synchronous `ProrootsClient` wrapper for simple scripts and cron jobs | `python examples/06_sync_client.py` |
| [07_structured_hooks_and_spawn.py](examples/07_structured_hooks_and_spawn.py) | `@tool` auto-schema, `dataclass`/Pydantic `output_schema`, `on_pre_tool_use`/`on_post_tool_use` hooks, `max_cost_usd`, and `connect_or_spawn()` | `python examples/07_structured_hooks_and_spawn.py` |
| [08_stateful_tabs_and_crew.py](examples/08_stateful_tabs_and_crew.py) | `runtime.json` auto-discovery, `set_conversation_context_mode("stateful")`, Workspaces, 15-category Crew catalog, and Hybrid Knowledge Graph stats | `python examples/08_stateful_tabs_and_crew.py` |

## API Reference

### Config, Models & Agents
- `discover_runtime_url(config_dir=None)` — inspects `<config_dir>/runtime.json` and verifies the recorded loopback port is live.
- `check_contract()` / `get_config()` / `get_version()` / `list_models()`
- Built-in standard agent constants: `AGENT_GENERAL` (`"crew-general"`), `AGENT_PLAN` (`"plan"`), `AGENT_EXPLORE` (`"explore"`).
- `list_agents()` / `get_agent(agent_id)` / `create_agent_yaml(agent_id, yaml_content)` / `delete_agent(agent_id)` / `reload_agents()`

### Conversations & Stateful Workspace Tabs
- `create_conversation(title="", cwd="")` / `get_conversation(id)` / `list_conversations(cwd="", cursor="")` / `list_conversation_messages(id, limit=0, before_id=0)` / `delete_conversation(id)`
- `set_conversation_title(id, title)` / `set_conversation_cwd(id, cwd)` / `set_conversation_workspace(id, workspace_id)`
- `set_conversation_model(id, model_ref)` / `set_conversation_agent(id, agent_id)`
- `set_conversation_tool_mode(id, mode)` — `"auto"` or `"ask"`
- `set_conversation_reasoning_effort(id, effort)` — e.g. `"low"`, `"medium"`, `"high"`
- `set_conversation_run_mode(id, run_mode)` — `""` (workspace default), `"sandbox"`, or `"full"`
- `set_conversation_context_mode(id, context_mode)` — `""` (instance default), `"classic"`, or `"stateful"`
- `get_conversation_tabs(id)` / `get_conversation_tab_content(id, tab_id)` / `update_conversation_tabs(id, payload)`
- `compact_conversation(id)` / `undo_conversation(id)` / `redo_conversation(id)` / `fork_conversation(id)`
- `upload_attachment(conv_id, filename, data, mime_type="application/octet-stream")` / `send_message(conv_id, agent_id, content, attachment_ids=None)`
- `list_commands(conversation_id="")` / `run_slash_command(conv_id, name, argument="")`

### Workspaces, Team, Multi-Project Crew, Cognitive Memory & Workbenches
- **Workspaces**: `list_workspaces` / `get_workspace` / `create_workspace` / `update_workspace` / `delete_workspace`
- **Team & Crew**: `list_team` / `hire_teammate` / `clone_teammate` / `get_teammate` / `update_teammate` / `delete_teammate` / `get_crew_catalog` / `provision_crew` / `hire_crew_teammate`
- **Channels, Work Orders & Peer Activity**: `list_channels` / `create_channel` / `get_channel` / `list_channel_messages` / `send_channel_message` / `set_channel_workspace` / `add_channel_member` / `remove_channel_member` / `delete_channel` / `list_work_orders` / `list_peer_threads` / `get_peer_thread_messages`
- **Cognitive Memory & Hybrid Knowledge Graph**: `get_user_profile` / `save_user_profile` / `list_memories` / `create_memory` / `approve_memory` / `delete_memory` / `list_agent_memories` / `create_agent_memory` / `search_recall` / `search_knowledge` / `get_knowledge_stats` / `get_knowledge` / `create_knowledge` / `delete_knowledge` / `get_knowledge_graph`
- **Code Audit**: `start_code_audit` / `list_workspace_code_audits` / `list_workspace_code_audit_branches` / `list_code_audits` / `get_code_audit` / `cancel_code_audit` / `list_code_audit_findings` / `triage_code_audit_finding` / `remediate_code_audit_findings`
- **Reverse Lab**: `list_specimens` / `ingest_specimen` / `get_specimen` / `delete_specimen` / `start_specimen_scan` / `get_specimen_scan`
- **Traffic Lab**: `get_proxy_status` / `update_proxy_config` / `list_proxy_exchanges` / `get_proxy_exchange` / `list_proxy_rules` / `create_proxy_rule` / `update_proxy_rule` / `delete_proxy_rule` / `list_proxy_intercepts` / `decide_proxy_intercept` / `replay_proxy_request` / `run_proxy_param_study`

### Zero-Boilerplate Tools, Structured Outputs, Hooks & Managed Server
- `@tool` / `tools=[my_fn]` on `run_turn()` — automatically derives JSON Schema from Python type annotations (`str`, `int`, `Literal`, `Optional`, `list`, `dict`, `dataclass`, Pydantic `BaseModel`) and docstrings, auto-declaring and clearing tools around the turn.
- `output_schema=MyDataclassOrPydanticModel` — enforces JSON Schema output on the server and automatically parses `TurnResult.structured_output` into an instance of your class.
- `on_pre_tool_use` / `on_post_tool_use` — synchronous hooks returning `HookDecision.allow(...)`, `HookDecision.deny(reason)`, or `HookDecision.modify(updated_input=..., updated_output=..., inject_context=...)`.
- Inline per-turn overrides on `run_turn()` & `send_message()`: `system_prompt`, `model_ref`, `allowed_tools`, `max_turns`, `max_cost_usd` (with `turn.cost_usd` and `turn.turns` reported on completion).
- `async with await connect_or_spawn() as client:` — attaches to an already-running `proroots` server or spawns a managed local subprocess on a free loopback port.

### Runs, Approvals & Streaming
- `run_turn(conv_id, agent_id, content, *, attachment_ids, tool_handlers, on_approval, on_question, on_event)` — all callbacks accept either plain or `async def` functions.
- `run_agent(agent_id, prompt, conversation_id="")` / `stream_run(run_id)` / `get_run(run_id)` / `list_runs()` / `get_run_events(run_id)` / `cancel_run(run_id)`
- `approve_tool_call(run_id, approval_id, allowed, scope="")` — `scope` is `""`, `"site"`, or `"session"`.
- `answer_question(run_id, question_id, answer)`

### `RunEvent.type` Values

| Event Type | Meaning / Key Fields |
|---|---|
| `run_started` | Run began (`run_id`, `agent`) |
| `model_chunk` | Streamed assistant text delta (`content`) |
| `thinking_chunk` | Streamed reasoning delta (`content`) |
| `tool_call` | Tool invocation started (`tool`, `tool_call_id`, `input`) |
| `tool_result` | Tool finished (`tool`, `tool_call_id`, `output`) |
| `approval_request` | Waiting for `approve_tool_call` (`approval_id`, `tool`, `input`) |
| `approval_granted` / `approval_denied` | Approval resolved (`approval_id`, `tool`) |
| `question_request` | Waiting for `answer_question` (`question_id`, `content`, `input`) |
| `question_answered` | Question resolved (`question_id`) |
| `client_tool_request` | Waiting for `resolve_client_tool` (`approval_id` = request ID, `tool`, `input`) |
| `hook_request` | Waiting for `resolve_client_hook` (`hook_id`, `hook_event`: `pre_tool_use` / `post_tool_use`, `tool`, `input`, `output`) |
| `tab_updated` | Stateful Workspace tab opened, updated, scrolled, pinned, or closed (`input`) |
| `memory_retrieved` | Automatic agentic memory retrieval attached relevant entries (`input`) |
| `delegate_started` / `delegate_completed` / `delegate_failed` | Sub-agent delegation lifecycle (`delegation_id`, `agent`) |
| `run_completed` | Terminal success (`prompt_tokens`, `completion_tokens`, `total_tokens`, `cost_usd`, `turns`, `structured_output`, `duration_ms`) |
| `run_failed` | Terminal failure or cancellation (`error`, `duration_ms`) |

### Automations, Recall & Team Channels
- `list_automations` / `get_automation` / `create_automation` / `update_automation` / `delete_automation` / `publish_automation`
- `run_automation(id, *, inputs, dry_run, use_draft)` / `list_automation_runs` / `get_automation_run`
- `cancel_automation_run` / `approve_automation_run(run_id, note="")` / `reject_automation_run(run_id, note="")`
- `trigger_automation_webhook(id, payload, *, webhook_secret="")` — signs JSON body with `X-Proroots-Signature: sha256=<hex>`.
- `stream_automation_run(run_id)` — async iterator of `AutomationEvent` over SSE until `run_finished`.
- `search_recall(query, limit=0)` / `list_team()` / `list_channels()` / `send_channel_message(channel_id, content)`

### Error Handling

```python
from proroots import ProrootsAPIError, ProrootsNotFoundError

try:
    await client.get_conversation("missing-id")
except ProrootsNotFoundError:
    print("Conversation does not exist (404)")
except ProrootsAPIError as exc:
    print(f"HTTP {exc.status_code} on {exc.method} {exc.path}: {exc.body}")
```

## Related Repositories

| Repository | Description |
|---|---|
| [threatwinds/proroots](https://github.com/threatwinds/proroots) | Proroots self-hosted agent runtime + ACP IDE bridge ([docs/acp.md](https://github.com/threatwinds/proroots/blob/main/docs/acp.md)) |
| [threatwinds/proroots-sdk-go](https://github.com/threatwinds/proroots-sdk-go) | Go SDK (`github.com/threatwinds/proroots-sdk-go`) |
| [threatwinds/proroots-sdk-rust](https://github.com/threatwinds/proroots-sdk-rust) | Rust SDK (`proroots`) |
| [threatwinds/proroots-sdk-ts](https://github.com/threatwinds/proroots-sdk-ts) | TypeScript / Node.js SDK (`@threatwinds/proroots`) |

## License

MIT — see [LICENSE](LICENSE).
