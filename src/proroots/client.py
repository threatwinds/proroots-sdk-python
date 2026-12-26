from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import ipaddress
import json
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any
from urllib.parse import quote, urlencode, urlparse, urlunparse

import httpx
import websockets

from .spawn import discover_runtime_url
from .tools import BoundTool, schema_for, tool_from_callable, validate_structured
from .types import (
    Agent,
    ApprovalDecision,
    AutomationEvent,
    AutomationRun,
    AutomationRunDetail,
    ClientToolDef,
    Conversation,
    ConversationMessage,
    ConversationTabsState,
    HookDecision,
    Memory,
    ProrootsAPIError,
    ProrootsError,
    ProrootsNotFoundError,
    RunEvent,
    RunRecord,
    ServerConfig,
    Teammate,
    TurnResult,
    UserProfile,
    Workspace,
)

API_CONTRACT = 1
DEFAULT_BASE_URL = "http://127.0.0.1:8080"

ToolHandler = Callable[[dict[str, Any]], str | Awaitable[str]]
ApprovalHandler = Callable[[RunEvent], ApprovalDecision | bool | Awaitable[ApprovalDecision | bool]]
QuestionHandler = Callable[[RunEvent], str | Awaitable[str]]
HookHandler = Callable[[RunEvent], HookDecision | Awaitable[HookDecision]]
EventHandler = Callable[[RunEvent], Any]


def _escape_segment(seg: str) -> str:
    if not seg or seg in {".", ".."} or any(c in seg for c in "/\\?#\r\n\x00"):
        raise ValueError(f"invalid identifier: {seg!r}")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in seg):
        raise ValueError(f"invalid identifier: {seg!r}")
    return quote(seg, safe="")


def _check_transport_security(base_url: str, auth_token: str) -> None:
    if not auth_token:
        return
    parsed = urlparse(base_url)
    scheme = (parsed.scheme or "").lower()
    if scheme in {"https", "wss"}:
        return
    host = (parsed.hostname or "").lower().strip("[]")
    if host in {"localhost", "127.0.0.1", "::1"}:
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise ProrootsError(
        f"refusing to transmit auth token over cleartext {scheme}:// to non-loopback host {host!r}; use https://"
    )


def _ws_run_url(base_url: str, run_id: str) -> str:
    seg = _escape_segment(run_id)
    parsed = urlparse(base_url)
    scheme = (parsed.scheme or "").lower()
    if scheme in {"http", "ws"}:
        ws_scheme = "ws"
    elif scheme in {"https", "wss"}:
        ws_scheme = "wss"
    else:
        raise ProrootsError(f"unsupported URL scheme: {parsed.scheme!r}")
    path = parsed.path.rstrip("/") + f"/api/runs/{seg}/stream"
    return urlunparse((ws_scheme, parsed.netloc, path, "", "", ""))


async def _maybe_await(val: Any) -> Any:
    if inspect.isawaitable(val):
        return await val
    return val


def _resolve_client_target(
    base_url: str | None, auth_token: str | None, config_dir: str | None
) -> tuple[str, str]:
    resolved_url = (
        base_url
        or os.getenv("PROROOTS_URL")
        or discover_runtime_url(config_dir)
        or DEFAULT_BASE_URL
    ).strip().rstrip("/")
    resolved_token = (
        auth_token
        if auth_token is not None
        else (os.getenv("PROROOTS_AUTH_TOKEN") or os.getenv("PROROOTS_API_KEY") or "")
    ).strip()
    return resolved_url, resolved_token


class AsyncProrootsClient:
    """Async thin client for a running Proroots server (API contract 1)."""

    def __init__(
        self,
        base_url: str | None = None,
        auth_token: str | None = None,
        *,
        config_dir: str | None = None,
        timeout: float = 30.0,
        upload_timeout: float = 300.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url, self.auth_token = _resolve_client_target(base_url, auth_token, config_dir)
        self.timeout = timeout
        self.upload_timeout = upload_timeout
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> AsyncProrootsClient:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.auth_token}"} if self.auth_token else {}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        content: bytes | str | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        _check_transport_security(self.base_url, self.auth_token)
        req_headers = self._auth_headers()
        if headers:
            req_headers.update(headers)
        resp = await self._client.request(
            method,
            path,
            json=json_body,
            content=content,
            headers=req_headers,
            timeout=timeout if timeout is not None else self.timeout,
        )
        if resp.status_code >= 400:
            body = resp.text.strip()[:4096]
            if resp.status_code == 404:
                raise ProrootsNotFoundError(method, path, resp.status_code, body)
            raise ProrootsAPIError(method, path, resp.status_code, body)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    # --- Server / Agents / Models ---

    async def get_config(self) -> ServerConfig:
        """Fetch server configuration from ``GET /api/config``."""
        data = await self._request("GET", "/api/config")
        return ServerConfig.from_dict(data)

    async def check_contract(self) -> ServerConfig:
        """Verify the server implements ``API_CONTRACT == 1`` and return its config."""
        cfg = await self.get_config()
        if cfg.api_contract != API_CONTRACT:
            raise ProrootsError(
                f"SDK expects API contract {API_CONTRACT}, server reports {cfg.api_contract} (version {cfg.version})"
            )
        return cfg

    async def get_version(self) -> dict[str, Any]:
        """Probe unauthenticated server version via ``GET /api/public/version``."""
        return await self._request("GET", "/api/public/version")

    async def list_models(self) -> list[dict[str, Any]]:
        """List configured models available to the workspace picker."""
        return await self._request("GET", "/api/models") or []

    async def list_agents(self) -> list[Agent]:
        """List all configured agents via ``GET /api/agents``."""
        data = await self._request("GET", "/api/agents") or []
        return [Agent.from_dict(a) for a in data]

    async def get_agent(self, agent_id: str) -> Agent:
        """Fetch a single agent definition by ID."""
        seg = _escape_segment(agent_id)
        return Agent.from_dict(await self._request("GET", f"/api/agents/{seg}"))

    async def create_agent_yaml(self, agent_id: str, yaml_content: str | bytes) -> Agent:
        """Register or update an agent from raw YAML via ``POST /api/agents``."""
        qs = f"?{urlencode({'id': agent_id})}" if agent_id else ""
        data = await self._request(
            "POST",
            f"/api/agents{qs}",
            content=yaml_content,
            headers={"Content-Type": "application/x-yaml"},
        )
        return Agent.from_dict(data)

    async def delete_agent(self, agent_id: str) -> None:
        """Delete an agent definition by ID."""
        seg = _escape_segment(agent_id)
        await self._request("DELETE", f"/api/agents/{seg}")

    async def reload_agents(self) -> dict[str, Any]:
        """Hot-reload agent YAML definitions from disk."""
        return await self._request("POST", "/api/agents/reload")

    # --- Conversations ---

    async def create_conversation(self, title: str = "", cwd: str = "") -> Conversation:
        created = Conversation.from_dict(await self._request("POST", "/api/conversations", json_body={"title": title}))
        if cwd:
            try:
                await self.set_conversation_cwd(created.id, cwd)
                created.cwd = cwd
            except Exception:
                try:
                    await self.delete_conversation(created.id)
                except Exception:
                    pass
                raise
        return created

    async def get_conversation(self, conversation_id: str) -> Conversation:
        seg = _escape_segment(conversation_id)
        return Conversation.from_dict(await self._request("GET", f"/api/conversations/{seg}"))

    async def list_conversations(
        self, *, cwd: str = "", cursor: str = ""
    ) -> tuple[list[Conversation], str]:
        params: dict[str, str] = {}
        if cwd:
            params["cwd"] = cwd
        if cursor:
            params["cursor"] = cursor
        path = "/api/conversations" + (f"?{urlencode(params)}" if params else "")
        data = await self._request("GET", path)
        if isinstance(data, dict) and isinstance(data.get("conversations"), list):
            return [Conversation.from_dict(c) for c in data["conversations"]], str(data.get("next_cursor") or "")
        if isinstance(data, list):
            return [Conversation.from_dict(c) for c in data], ""
        return [], ""

    async def delete_conversation(self, conversation_id: str) -> None:
        seg = _escape_segment(conversation_id)
        await self._request("DELETE", f"/api/conversations/{seg}")

    async def set_conversation_title(self, conversation_id: str, title: str) -> None:
        seg = _escape_segment(conversation_id)
        await self._request("PATCH", f"/api/conversations/{seg}/title", json_body={"title": title})

    async def set_conversation_cwd(self, conversation_id: str, cwd: str) -> None:
        seg = _escape_segment(conversation_id)
        await self._request("PATCH", f"/api/conversations/{seg}/cwd", json_body={"cwd": cwd})

    async def set_conversation_tool_mode(self, conversation_id: str, mode: str) -> None:
        seg = _escape_segment(conversation_id)
        await self._request("PATCH", f"/api/conversations/{seg}/tool-mode", json_body={"tool_mode": mode})

    async def set_conversation_reasoning_effort(self, conversation_id: str, effort: str) -> None:
        """Set model reasoning effort (e.g. ``'low'``, ``'medium'``, ``'high'``)."""
        seg = _escape_segment(conversation_id)
        await self._request(
            "PATCH", f"/api/conversations/{seg}/reasoning-effort", json_body={"reasoning_effort": effort}
        )

    async def set_conversation_run_mode(self, conversation_id: str, run_mode: str) -> None:
        """Set per-thread execution isolation: ``''`` (default), ``'sandbox'``, or ``'full'``."""
        seg = _escape_segment(conversation_id)
        await self._request(
            "PATCH", f"/api/conversations/{seg}/run-mode", json_body={"run_mode": run_mode}
        )

    async def set_conversation_workspace(self, conversation_id: str, workspace_id: str) -> None:
        """Bind a conversation to a workspace ID (or ``''`` to unbind)."""
        seg = _escape_segment(conversation_id)
        await self._request(
            "PATCH", f"/api/conversations/{seg}/workspace", json_body={"workspace_id": workspace_id}
        )

    async def set_conversation_model(self, conversation_id: str, model_ref: str) -> None:
        """Arm (or clear with ``''``) the model selected on a conversation."""
        seg = _escape_segment(conversation_id)
        await self._request(
            "PATCH", f"/api/conversations/{seg}/model", json_body={"model_ref": model_ref}
        )

    async def set_conversation_agent(self, conversation_id: str, agent_id: str) -> None:
        """Select an agent for a conversation via ``PATCH /api/conversations/{id}/agent``."""
        seg = _escape_segment(conversation_id)
        await self._request(
            "PATCH", f"/api/conversations/{seg}/agent", json_body={"agent_id": agent_id}
        )

    async def list_conversation_messages(
        self, conversation_id: str, *, limit: int = 0, before_id: int = 0
    ) -> dict[str, Any]:
        """Fetch paginated messages via ``GET /api/conversations/{id}/messages``."""
        seg = _escape_segment(conversation_id)
        params: dict[str, Any] = {}
        if limit > 0:
            params["limit"] = limit
        if before_id > 0:
            params["before_id"] = before_id
        qs = f"?{urlencode(params)}" if params else ""
        data = await self._request("GET", f"/api/conversations/{seg}/messages{qs}") or {}
        return {
            "messages": [ConversationMessage.from_dict(m) for m in (data.get("messages") or [])],
            "has_more": bool(data.get("has_more") or False),
            "total_messages": int(data.get("total_messages") or 0),
        }

    async def get_conversation_tabs(self, conversation_id: str) -> ConversationTabsState:
        """Inspect Stateful Workspace tabs and context mode via ``GET /api/conversations/{id}/tabs``."""
        seg = _escape_segment(conversation_id)
        data = await self._request("GET", f"/api/conversations/{seg}/tabs") or {}
        return ConversationTabsState.from_dict(data)

    async def get_conversation_tab_content(self, conversation_id: str, tab_id: str) -> dict[str, Any]:
        """Read one Stateful Workspace tab's live viewport via ``GET /api/conversations/{id}/tabs/content``."""
        seg = _escape_segment(conversation_id)
        if not tab_id.strip():
            raise ValueError("tab_id is required")
        qs = urlencode({"tab_id": tab_id})
        return await self._request("GET", f"/api/conversations/{seg}/tabs/content?{qs}") or {}

    async def update_conversation_tabs(
        self, conversation_id: str, payload: dict[str, Any]
    ) -> ConversationTabsState:
        """Execute a Stateful Workspace tab action via ``POST /api/conversations/{id}/tabs``."""
        seg = _escape_segment(conversation_id)
        data = await self._request("POST", f"/api/conversations/{seg}/tabs", json_body=payload) or {}
        return ConversationTabsState.from_dict(data)

    async def set_conversation_context_mode(
        self, conversation_id: str, context_mode: str
    ) -> ConversationTabsState:
        """Set per-conversation context mode (``''``, ``'classic'``, or ``'stateful'``)."""
        return await self.update_conversation_tabs(
            conversation_id, {"action": "set_mode", "context_mode": context_mode}
        )

    async def compact_conversation(self, conversation_id: str) -> dict[str, Any]:
        seg = _escape_segment(conversation_id)
        return await self._request("POST", f"/api/conversations/{seg}/compact", json_body={})

    async def undo_conversation(self, conversation_id: str) -> dict[str, Any]:
        seg = _escape_segment(conversation_id)
        return await self._request("POST", f"/api/conversations/{seg}/undo", json_body={})

    async def redo_conversation(self, conversation_id: str) -> dict[str, Any]:
        seg = _escape_segment(conversation_id)
        return await self._request("POST", f"/api/conversations/{seg}/redo", json_body={})

    async def fork_conversation(self, conversation_id: str) -> Conversation:
        seg = _escape_segment(conversation_id)
        return Conversation.from_dict(await self._request("POST", f"/api/conversations/{seg}/fork"))

    async def send_message(
        self,
        conversation_id: str,
        agent_id: str,
        content: str,
        *,
        attachment_ids: list[str] | None = None,
        output_schema: dict[str, Any] | type[Any] | None = None,
        system_prompt: str = "",
        model_ref: str = "",
        allowed_tools: Sequence[str] | None = None,
        max_turns: int = 0,
        max_cost_usd: float = 0.0,
        client_hooks: Sequence[str] | None = None,
    ) -> str:
        """Append a user message and start an agent run, returning ``run_id``."""
        seg = _escape_segment(conversation_id)
        body: dict[str, Any] = {"agent_id": agent_id, "content": content}
        if attachment_ids:
            body["attachment_ids"] = list(attachment_ids)
        if output_schema is not None:
            body["output_schema"] = schema_for(output_schema)
        if system_prompt:
            body["system_prompt"] = system_prompt
        if model_ref:
            body["model_ref"] = model_ref
        if allowed_tools is not None:
            body["allowed_tools"] = list(allowed_tools)
        if max_turns > 0:
            body["max_turns"] = int(max_turns)
        if max_cost_usd > 0:
            body["max_cost_usd"] = float(max_cost_usd)
        if client_hooks:
            body["client_hooks"] = list(client_hooks)
        data = await self._request("POST", f"/api/conversations/{seg}/messages", json_body=body)
        run_id = str((data or {}).get("run_id") or "")
        if not run_id:
            raise ProrootsError("message accepted but server returned no run_id")
        return run_id

    async def upload_attachment(
        self,
        conversation_id: str,
        filename: str,
        data: bytes,
        mime_type: str = "application/octet-stream",
    ) -> str:
        _check_transport_security(self.base_url, self.auth_token)
        seg = _escape_segment(conversation_id)
        path = f"/api/conversations/{seg}/attachments"
        resp = await self._client.post(
            path,
            files={"file": (filename, data, mime_type)},
            headers=self._auth_headers(),
            timeout=self.upload_timeout,
        )
        if resp.status_code >= 400:
            raise ProrootsAPIError("POST", path, resp.status_code, resp.text.strip()[:4096])
        return str((resp.json() or {}).get("id") or "")

    async def list_commands(self, conversation_id: str = "") -> list[dict[str, Any]]:
        qs = f"?{urlencode({'conversation_id': conversation_id})}" if conversation_id else ""
        return await self._request("GET", f"/api/commands{qs}") or []

    async def run_slash_command(self, conversation_id: str, name: str, argument: str = "") -> str:
        seg = _escape_segment(conversation_id)
        data = await self._request(
            "POST", f"/api/conversations/{seg}/commands", json_body={"name": name, "argument": argument}
        )
        return str((data or {}).get("run_id") or "")

    # --- Client-Contributed Tools ---

    async def declare_client_tools(
        self, conversation_id: str, tools: list[ClientToolDef | dict[str, Any]]
    ) -> None:
        """Register conversation-scoped client tools executed in this Python process."""
        seg = _escape_segment(conversation_id)
        encoded = [t.to_dict() if isinstance(t, ClientToolDef) else t for t in tools]
        await self._request("POST", f"/api/conversations/{seg}/client-tools", json_body={"tools": encoded})

    async def clear_client_tools(self, conversation_id: str) -> None:
        """Unregister all client tools previously declared for a conversation."""
        seg = _escape_segment(conversation_id)
        await self._request("DELETE", f"/api/conversations/{seg}/client-tools")

    async def resolve_client_tool(
        self, run_id: str, request_id: str, output: str = "", error: str = ""
    ) -> None:
        """Submit the output or error of a ``client_tool_request`` back to the run."""
        seg = _escape_segment(run_id)
        await self._request(
            "POST",
            f"/api/runs/{seg}/client-tool-result",
            json_body={"request_id": request_id, "output": output, "error": error},
        )

    async def resolve_client_hook(
        self, run_id: str, hook_id: str, decision: HookDecision
    ) -> None:
        """Submit a ``pre_tool_use`` or ``post_tool_use`` hook decision via ``POST /api/runs/{id}/hook-result``."""
        seg = _escape_segment(run_id)
        await self._request(
            "POST",
            f"/api/runs/{seg}/hook-result",
            json_body=decision.to_payload(hook_id),
        )

    # --- Runs & Live WebSocket Streaming ---

    async def run_agent(self, agent_id: str, prompt: str, *, conversation_id: str = "") -> str:
        seg = _escape_segment(agent_id)
        qs = f"?{urlencode({'conversation_id': conversation_id})}" if conversation_id else ""
        data = await self._request(
            "POST",
            f"/api/agents/{seg}/run{qs}",
            content=prompt,
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        return str((data or {}).get("run_id") or "")

    async def get_run(self, run_id: str) -> RunRecord:
        seg = _escape_segment(run_id)
        return RunRecord.from_dict(await self._request("GET", f"/api/runs/{seg}"))

    async def list_runs(self) -> list[RunRecord]:
        data = await self._request("GET", "/api/runs") or []
        return [RunRecord.from_dict(r) for r in data]

    async def get_run_events(self, run_id: str) -> list[RunEvent]:
        seg = _escape_segment(run_id)
        data = await self._request("GET", f"/api/runs/{seg}/events") or []
        return [RunEvent.from_dict(e) for e in data]

    async def cancel_run(self, run_id: str) -> None:
        seg = _escape_segment(run_id)
        await self._request("POST", f"/api/runs/{seg}/cancel")

    async def approve_tool_call(
        self, run_id: str, approval_id: str, allowed: bool, *, scope: str = ""
    ) -> None:
        seg = _escape_segment(run_id)
        body: dict[str, Any] = {"approval_id": approval_id, "allowed": allowed}
        if scope:
            body["scope"] = scope
        await self._request("POST", f"/api/runs/{seg}/approve", json_body=body)

    async def answer_question(self, run_id: str, question_id: str, answer: str) -> None:
        seg = _escape_segment(run_id)
        await self._request(
            "POST",
            f"/api/runs/{seg}/answer-question",
            json_body={"question_id": question_id, "answer": answer},
        )

    async def stream_run(self, run_id: str) -> AsyncIterator[RunEvent]:
        _check_transport_security(self.base_url, self.auth_token)
        ws_url = _ws_run_url(self.base_url, run_id)
        headers = self._auth_headers()
        async with websockets.connect(
            ws_url,
            additional_headers=headers or None,
            max_size=8 * 1024 * 1024,
        ) as ws:
            async for raw in ws:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                ev = RunEvent.from_dict(json.loads(raw))
                yield ev
                if ev.type in {"run_completed", "run_failed"}:
                    return

    async def run_turn(
        self,
        conversation_id: str,
        agent_id: str,
        content: str,
        *,
        attachment_ids: list[str] | None = None,
        tools: Sequence[BoundTool | Callable[..., Any]] | None = None,
        tool_handlers: Mapping[str, ToolHandler] | None = None,
        output_schema: dict[str, Any] | type[Any] | None = None,
        system_prompt: str = "",
        model_ref: str = "",
        allowed_tools: Sequence[str] | None = None,
        max_turns: int = 0,
        max_cost_usd: float = 0.0,
        on_pre_tool_use: HookHandler | None = None,
        on_post_tool_use: HookHandler | None = None,
        on_approval: ApprovalHandler | None = None,
        on_question: QuestionHandler | None = None,
        on_event: EventHandler | None = None,
    ) -> TurnResult:
        """Send a user message, stream WebSocket events, dispatch callbacks, and return the final ``TurnResult``."""
        handlers: dict[str, ToolHandler] = dict(tool_handlers or {})
        declared_auto = False
        if tools:
            bound_tools = [tool_from_callable(t) for t in tools]
            await self.declare_client_tools(conversation_id, [bt.definition for bt in bound_tools])
            declared_auto = True
            for bt in bound_tools:
                handlers[bt.definition.name] = bt.handler

        client_hooks: list[str] = []
        if on_pre_tool_use is not None:
            client_hooks.append("pre_tool_use")
        if on_post_tool_use is not None:
            client_hooks.append("post_tool_use")

        try:
            run_id = await self.send_message(
                conversation_id,
                agent_id,
                content,
                attachment_ids=attachment_ids,
                output_schema=output_schema,
                system_prompt=system_prompt,
                model_ref=model_ref,
                allowed_tools=allowed_tools,
                max_turns=max_turns,
                max_cost_usd=max_cost_usd,
                client_hooks=client_hooks or None,
            )
            res = TurnResult(run_id=run_id, status="cancelled")
            text_parts: list[str] = []
            think_parts: list[str] = []
            tasks: list[asyncio.Task[Any]] = []

            async def _handle_tool(ev: RunEvent) -> None:
                fn = handlers.get(ev.tool)
                if fn is None:
                    await self.resolve_client_tool(
                        run_id, ev.approval_id, error=f"no client tool handler registered for {ev.tool!r}"
                    )
                    return
                try:
                    args = ev.input if isinstance(ev.input, dict) else {}
                    out = await _maybe_await(fn(args))
                    await self.resolve_client_tool(run_id, ev.approval_id, output=str(out))
                except Exception as exc:
                    await self.resolve_client_tool(run_id, ev.approval_id, error=str(exc))

            async def _handle_hook(ev: RunEvent) -> None:
                dec = HookDecision.allow()
                try:
                    if ev.hook_event == "pre_tool_use" and on_pre_tool_use is not None:
                        dec = await _maybe_await(on_pre_tool_use(ev))
                    elif ev.hook_event == "post_tool_use" and on_post_tool_use is not None:
                        dec = await _maybe_await(on_post_tool_use(ev))
                except Exception as exc:
                    dec = HookDecision.deny(str(exc))
                await self.resolve_client_hook(run_id, ev.hook_id, dec)

            async def _handle_approval(ev: RunEvent) -> None:
                decision = ApprovalDecision(allowed=False)
                if on_approval is not None:
                    raw_dec = await _maybe_await(on_approval(ev))
                    if isinstance(raw_dec, ApprovalDecision):
                        decision = raw_dec
                    else:
                        decision = ApprovalDecision(allowed=bool(raw_dec))
                await self.approve_tool_call(
                    run_id, ev.approval_id, decision.allowed, scope=decision.scope
                )

            async def _handle_question(ev: RunEvent) -> None:
                ans = ""
                if on_question is not None:
                    ans = str(await _maybe_await(on_question(ev)))
                await self.answer_question(run_id, ev.question_id, ans)

            try:
                async for ev in self.stream_run(run_id):
                    res.events.append(ev)
                    if on_event is not None:
                        await _maybe_await(on_event(ev))
                    if ev.type == "model_chunk":
                        text_parts.append(ev.content)
                    elif ev.type == "thinking_chunk":
                        think_parts.append(ev.content)
                    elif ev.type == "client_tool_request":
                        tasks.append(asyncio.create_task(_handle_tool(ev)))
                    elif ev.type == "hook_request":
                        tasks.append(asyncio.create_task(_handle_hook(ev)))
                    elif ev.type == "approval_request":
                        tasks.append(asyncio.create_task(_handle_approval(ev)))
                    elif ev.type == "question_request":
                        tasks.append(asyncio.create_task(_handle_question(ev)))
                    elif ev.type == "run_completed":
                        res.status = "completed"
                        res.prompt_tokens = ev.prompt_tokens
                        res.completion_tokens = ev.completion_tokens
                        res.total_tokens = ev.total_tokens
                        res.cost_usd = ev.cost_usd
                        res.turns = ev.turns
                        res.structured_output = validate_structured(ev.structured_output, output_schema)
                        res.duration_ms = ev.duration_ms
                    elif ev.type == "run_failed":
                        res.status = "failed"
                        res.error = ev.error
            finally:
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)

            res.text = "".join(text_parts)
            res.thinking = "".join(think_parts)
            return res
        finally:
            if declared_auto:
                try:
                    await self.clear_client_tools(conversation_id)
                except Exception:
                    pass

    # --- Automations & Webhooks ---

    async def list_automations(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/api/automations") or []

    async def get_automation(self, automation_id: str) -> dict[str, Any]:
        seg = _escape_segment(automation_id)
        return await self._request("GET", f"/api/automations/{seg}")

    async def create_automation(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/automations", json_body=payload)

    async def update_automation(self, automation_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        seg = _escape_segment(automation_id)
        return await self._request("PUT", f"/api/automations/{seg}", json_body=payload)

    async def delete_automation(self, automation_id: str) -> None:
        seg = _escape_segment(automation_id)
        await self._request("DELETE", f"/api/automations/{seg}")

    async def publish_automation(self, automation_id: str) -> dict[str, Any]:
        seg = _escape_segment(automation_id)
        return await self._request("POST", f"/api/automations/{seg}/publish")

    async def run_automation(
        self,
        automation_id: str,
        *,
        inputs: dict[str, Any] | None = None,
        dry_run: bool = False,
        use_draft: bool = False,
    ) -> AutomationRun:
        seg = _escape_segment(automation_id)
        body: dict[str, Any] = {"dry_run": dry_run, "use_draft": use_draft}
        if inputs is not None:
            body["inputs"] = inputs
        return AutomationRun.from_dict(
            await self._request("POST", f"/api/automations/{seg}/run", json_body=body)
        )

    async def list_automation_runs(
        self, automation_id: str, *, status: str = "", limit: int = 0
    ) -> list[AutomationRun]:
        seg = _escape_segment(automation_id)
        params: dict[str, Any] = {}
        if status:
            params["status"] = status
        if limit > 0:
            params["limit"] = limit
        qs = f"?{urlencode(params)}" if params else ""
        data = await self._request("GET", f"/api/automations/{seg}/runs{qs}") or []
        return [AutomationRun.from_dict(r) for r in data]

    async def get_automation_run(self, run_id: str) -> AutomationRunDetail:
        seg = _escape_segment(run_id)
        data = await self._request("GET", f"/api/automation-runs/{seg}")
        return AutomationRunDetail(
            run=AutomationRun.from_dict(data.get("run") or {}),
            steps=list(data.get("steps") or []),
        )

    async def cancel_automation_run(self, run_id: str) -> None:
        seg = _escape_segment(run_id)
        await self._request("POST", f"/api/automation-runs/{seg}/cancel")

    async def approve_automation_run(self, run_id: str, note: str = "") -> AutomationRun:
        seg = _escape_segment(run_id)
        return AutomationRun.from_dict(
            await self._request("POST", f"/api/automation-runs/{seg}/approve", json_body={"note": note})
        )

    async def reject_automation_run(self, run_id: str, note: str = "") -> AutomationRun:
        seg = _escape_segment(run_id)
        return AutomationRun.from_dict(
            await self._request("POST", f"/api/automation-runs/{seg}/reject", json_body={"note": note})
        )

    async def trigger_automation_webhook(
        self, automation_id: str, payload: Any, *, webhook_secret: str = ""
    ) -> AutomationRun:
        """Fire ``POST /api/hooks/automation/{id}``, signing JSON with ``X-Proroots-Signature`` when ``webhook_secret`` is set."""
        seg = _escape_segment(automation_id)
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if webhook_secret:
            sig = hmac.new(webhook_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
            headers["X-Proroots-Signature"] = f"sha256={sig}"
        data = await self._request("POST", f"/api/hooks/automation/{seg}", content=raw, headers=headers)
        return AutomationRun.from_dict(data)

    async def stream_automation_run(self, run_id: str) -> AsyncIterator[AutomationEvent]:
        """Yield live SSE ``AutomationEvent`` updates from ``GET /api/automation-runs/{id}/events`` until ``run_finished``."""
        _check_transport_security(self.base_url, self.auth_token)
        seg = _escape_segment(run_id)
        path = f"/api/automation-runs/{seg}/events"
        headers = {**self._auth_headers(), "Accept": "text/event-stream"}
        async with self._client.stream("GET", path, headers=headers, timeout=None) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace").strip()[:4096]
                raise ProrootsAPIError("GET", path, resp.status_code, body)
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if not payload:
                    continue
                ev = AutomationEvent.from_dict(json.loads(payload))
                yield ev
                if ev.type == "run_finished":
                    return

    # --- Recall & Teams ---

    async def search_recall(self, query: str, *, limit: int = 0) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"q": query}
        if limit > 0:
            params["limit"] = limit
        return await self._request("GET", f"/api/recall?{urlencode(params)}") or []

    async def list_team(self) -> dict[str, Any]:
        return await self._request("GET", "/api/team")

    async def list_channels(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/api/team/channels") or []

    async def send_channel_message(self, channel_id: str, content: str) -> dict[str, Any]:
        seg = _escape_segment(channel_id)
        return await self._request(
            "POST", f"/api/team/channels/{seg}/messages", json_body={"content": content}
        )

    # --- Workspaces ---

    async def list_workspaces(self) -> list[Workspace]:
        data = await self._request("GET", "/api/workspaces") or []
        return [Workspace.from_dict(w) for w in data]

    async def get_workspace(self, workspace_id: str) -> Workspace:
        seg = _escape_segment(workspace_id)
        return Workspace.from_dict(await self._request("GET", f"/api/workspaces/{seg}"))

    async def create_workspace(
        self,
        name: str,
        path: str,
        *,
        sandbox: bool | None = None,
        sandbox_image: str | None = None,
        sandbox_setup: str | None = None,
    ) -> Workspace:
        body: dict[str, Any] = {"name": name, "path": path}
        if sandbox is not None:
            body["sandbox"] = sandbox
        if sandbox_image is not None:
            body["sandbox_image"] = sandbox_image
        if sandbox_setup is not None:
            body["sandbox_setup"] = sandbox_setup
        return Workspace.from_dict(await self._request("POST", "/api/workspaces", json_body=body))

    async def update_workspace(self, workspace_id: str, patch: dict[str, Any]) -> Workspace:
        seg = _escape_segment(workspace_id)
        return Workspace.from_dict(await self._request("PATCH", f"/api/workspaces/{seg}", json_body=patch))

    async def delete_workspace(self, workspace_id: str) -> None:
        seg = _escape_segment(workspace_id)
        await self._request("DELETE", f"/api/workspaces/{seg}")

    # --- Team, Multi-Project Crew, Channels, Work Orders & Peer Activity ---

    async def hire_teammate(
        self,
        name: str,
        *,
        agent_id: str = "",
        category_id: str = "",
        template_member: str = "",
        model_ref: str = "",
        workspace_id: str = "",
        structure_access: str = "",
        reports_to: str = "",
        tier: str = "",
        role: str = "",
        department: str = "",
        can_notify_human: str = "",
    ) -> Teammate:
        body: dict[str, Any] = {"name": name}
        for k, v in (
            ("agent_id", agent_id),
            ("category_id", category_id),
            ("template_member", template_member),
            ("model_ref", model_ref),
            ("workspace_id", workspace_id),
            ("structure_access", structure_access),
            ("reports_to", reports_to),
            ("tier", tier),
            ("role", role),
            ("department", department),
            ("can_notify_human", can_notify_human),
        ):
            if v:
                body[k] = v
        return Teammate.from_dict(await self._request("POST", "/api/team/teammates", json_body=body))

    async def clone_teammate(
        self,
        teammate_id: str,
        name: str,
        *,
        workspace_id: str | None = None,
        role: str | None = None,
    ) -> Teammate:
        seg = _escape_segment(teammate_id)
        body: dict[str, Any] = {"name": name}
        if workspace_id is not None:
            body["workspace_id"] = workspace_id
        if role is not None:
            body["role"] = role
        return Teammate.from_dict(
            await self._request("POST", f"/api/team/teammates/{seg}/clone", json_body=body)
        )

    async def get_teammate(self, teammate_id: str) -> Teammate:
        seg = _escape_segment(teammate_id)
        return Teammate.from_dict(await self._request("GET", f"/api/team/teammates/{seg}"))

    async def update_teammate(self, teammate_id: str, patch: dict[str, Any]) -> Teammate:
        seg = _escape_segment(teammate_id)
        return Teammate.from_dict(await self._request("PUT", f"/api/team/teammates/{seg}", json_body=patch))

    async def delete_teammate(self, teammate_id: str) -> None:
        seg = _escape_segment(teammate_id)
        await self._request("DELETE", f"/api/team/teammates/{seg}")

    async def create_channel(
        self, name: str, description: str, *, workspace_id: str = ""
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"name": name, "description": description}
        if workspace_id:
            body["workspace_id"] = workspace_id
        return await self._request("POST", "/api/team/channels", json_body=body)

    async def get_channel(self, channel_id: str) -> dict[str, Any]:
        seg = _escape_segment(channel_id)
        return await self._request("GET", f"/api/team/channels/{seg}")

    async def list_channel_messages(
        self, channel_id: str, *, limit: int = 0, before_id: int = 0
    ) -> list[ConversationMessage]:
        seg = _escape_segment(channel_id)
        params: dict[str, Any] = {}
        if limit > 0:
            params["limit"] = limit
        if before_id > 0:
            params["before_id"] = before_id
        qs = f"?{urlencode(params)}" if params else ""
        data = await self._request("GET", f"/api/team/channels/{seg}/messages{qs}")
        if isinstance(data, dict) and isinstance(data.get("messages"), list):
            return [ConversationMessage.from_dict(m) for m in data["messages"]]
        if isinstance(data, list):
            return [ConversationMessage.from_dict(m) for m in data]
        return []

    async def set_channel_workspace(self, channel_id: str, workspace_id: str) -> dict[str, Any]:
        seg = _escape_segment(channel_id)
        return await self._request(
            "PUT", f"/api/team/channels/{seg}/workspace", json_body={"workspace_id": workspace_id}
        )

    async def add_channel_member(self, channel_id: str, teammate_id: str, *, role: str = "") -> None:
        seg = _escape_segment(channel_id)
        body: dict[str, str] = {"kind": "teammate", "ref_id": teammate_id}
        if role:
            body["role"] = role
        await self._request("POST", f"/api/team/channels/{seg}/members", json_body=body)

    async def remove_channel_member(self, channel_id: str, teammate_id: str) -> None:
        c_seg = _escape_segment(channel_id)
        t_seg = _escape_segment(teammate_id)
        await self._request("DELETE", f"/api/team/channels/{c_seg}/members/teammate/{t_seg}")

    async def delete_channel(self, channel_id: str) -> None:
        seg = _escape_segment(channel_id)
        await self._request("DELETE", f"/api/team/channels/{seg}")

    async def list_work_orders(
        self, *, status: str = "", teammate_id: str = "", batch_id: str = ""
    ) -> list[dict[str, Any]]:
        params = {k: v for k, v in (("status", status), ("teammate_id", teammate_id), ("batch_id", batch_id)) if v}
        qs = f"?{urlencode(params)}" if params else ""
        data = await self._request("GET", f"/api/team/work-orders{qs}") or {}
        return list(data.get("work_orders") or [])

    async def list_peer_threads(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/api/team/peer-threads") or {}
        return list(data.get("peer_threads") or [])

    async def get_peer_thread_messages(self, thread_id: str, *, limit: int = 0) -> dict[str, Any]:
        seg = _escape_segment(thread_id)
        qs = f"?{urlencode({'limit': limit})}" if limit > 0 else ""
        return await self._request("GET", f"/api/team/peer-threads/{seg}/messages{qs}") or {}

    async def get_crew_catalog(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/api/admin/crew") or []

    async def provision_crew(
        self,
        categories: Sequence[str],
        *,
        teammates: Sequence[str] | None = None,
        model_ref: str = "",
        workspace_id: str = "",
        name_suffix: str = "",
        skip_always_general: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"categories": list(categories)}
        if teammates is not None:
            body["teammates"] = list(teammates)
        if model_ref:
            body["model_ref"] = model_ref
        if workspace_id:
            body["workspace_id"] = workspace_id
        if name_suffix:
            body["name_suffix"] = name_suffix
        if skip_always_general:
            body["skip_always_general"] = True
        return await self._request("POST", "/api/admin/crew/provision", json_body=body) or {}

    async def hire_crew_teammate(
        self,
        template_name: str,
        *,
        model_ref: str = "",
        workspace_id: str = "",
        name_suffix: str = "",
        custom_name: str = "",
    ) -> dict[str, Any]:
        seg = _escape_segment(template_name)
        body = {
            k: v
            for k, v in (
                ("model_ref", model_ref),
                ("workspace_id", workspace_id),
                ("name_suffix", name_suffix),
                ("custom_name", custom_name),
            )
            if v
        }
        return await self._request("POST", f"/api/admin/crew/teammates/{seg}/hire", json_body=body) or {}

    # --- Cognitive Memory, User Profile & Hybrid Knowledge Graph ---

    async def get_user_profile(self) -> UserProfile:
        return UserProfile.from_dict(await self._request("GET", "/api/user-profile") or {})

    async def save_user_profile(self, content: str) -> UserProfile:
        return UserProfile.from_dict(
            await self._request("POST", "/api/user-profile", json_body={"content": content}) or {}
        )

    async def list_memories(self) -> list[Memory]:
        data = await self._request("GET", "/api/memories") or []
        return [Memory.from_dict(m) for m in data]

    async def create_memory(self, content: str) -> Memory:
        return Memory.from_dict(
            await self._request("POST", "/api/memories", json_body={"content": content}) or {}
        )

    async def approve_memory(self, memory_id: str) -> Memory:
        seg = _escape_segment(memory_id)
        return Memory.from_dict(await self._request("POST", f"/api/memories/{seg}/approve") or {})

    async def delete_memory(self, memory_id: str) -> None:
        seg = _escape_segment(memory_id)
        await self._request("DELETE", f"/api/memories/{seg}")

    async def list_agent_memories(self, agent_id: str) -> list[Memory]:
        seg = _escape_segment(agent_id)
        data = await self._request("GET", f"/api/agents/{seg}/memories") or []
        return [Memory.from_dict(m) for m in data]

    async def create_agent_memory(self, agent_id: str, content: str) -> Memory:
        seg = _escape_segment(agent_id)
        return Memory.from_dict(
            await self._request("POST", f"/api/agents/{seg}/memories", json_body={"content": content}) or {}
        )

    async def search_knowledge(
        self,
        query: str = "",
        *,
        domain: str = "",
        language: str = "",
        kind: str = "",
        tag: str = "",
        space: str = "",
        workspace_id: str = "",
        teammate_id: str = "",
        agent_id: str = "",
        verified: bool = False,
        include_superseded: bool = False,
        expand_related: bool = False,
        limit: int = 0,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        for k, v in (
            ("q", query),
            ("domain", domain),
            ("language", language),
            ("kind", kind),
            ("tag", tag),
            ("space", space),
            ("workspace_id", workspace_id),
            ("teammate_id", teammate_id),
            ("agent_id", agent_id),
        ):
            if v:
                params[k] = v
        if verified:
            params["verified"] = "true"
        if include_superseded:
            params["include_superseded"] = "true"
        if expand_related:
            params["expand_related"] = "true"
        if limit > 0:
            params["limit"] = limit
        if offset > 0:
            params["offset"] = offset
        qs = f"?{urlencode(params)}" if params else ""
        return await self._request("GET", f"/api/knowledge{qs}") or {}

    async def get_knowledge_stats(self) -> dict[str, Any]:
        return await self._request("GET", "/api/knowledge/stats") or {}

    async def get_knowledge(self, entry_id: str) -> dict[str, Any]:
        seg = _escape_segment(entry_id)
        return await self._request("GET", f"/api/knowledge/{seg}") or {}

    async def create_knowledge(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/knowledge", json_body=payload) or {}

    async def delete_knowledge(self, entry_id: str) -> None:
        seg = _escape_segment(entry_id)
        await self._request("DELETE", f"/api/knowledge/{seg}")

    async def get_knowledge_graph(self, *, space: str = "", limit: int = 0) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if space:
            params["space"] = space
        if limit > 0:
            params["limit"] = limit
        qs = f"?{urlencode(params)}" if params else ""
        return await self._request("GET", f"/api/knowledge/graph{qs}") or {}

    # --- Code Audit, Reverse Lab & Traffic Lab ---

    async def start_code_audit(
        self, workspace_id: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        seg = _escape_segment(workspace_id)
        return await self._request("POST", f"/api/workspaces/{seg}/audits", json_body=options or {}) or {}

    async def list_workspace_code_audits(
        self, workspace_id: str, *, branch: str = "", limit: int = 0
    ) -> list[dict[str, Any]]:
        seg = _escape_segment(workspace_id)
        params: dict[str, Any] = {}
        if branch:
            params["branch"] = branch
        if limit > 0:
            params["limit"] = limit
        qs = f"?{urlencode(params)}" if params else ""
        data = await self._request("GET", f"/api/workspaces/{seg}/audits{qs}") or {}
        return list(data.get("scans") or [])

    async def list_workspace_code_audit_branches(self, workspace_id: str) -> dict[str, Any]:
        seg = _escape_segment(workspace_id)
        return await self._request("GET", f"/api/workspaces/{seg}/audits/branches") or {}

    async def list_code_audits(
        self, *, workspace_id: str = "", branch: str = "", limit: int = 0
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if workspace_id:
            params["workspace_id"] = workspace_id
        if branch:
            params["branch"] = branch
        if limit > 0:
            params["limit"] = limit
        qs = f"?{urlencode(params)}" if params else ""
        data = await self._request("GET", f"/api/audits{qs}") or {}
        return list(data.get("scans") or [])

    async def get_code_audit(self, scan_id: str) -> dict[str, Any]:
        seg = _escape_segment(scan_id)
        return await self._request("GET", f"/api/audits/{seg}") or {}

    async def cancel_code_audit(self, scan_id: str) -> dict[str, Any]:
        seg = _escape_segment(scan_id)
        return await self._request("POST", f"/api/audits/{seg}/cancel") or {}

    async def list_code_audit_findings(
        self, scan_id: str, **filters: Any
    ) -> dict[str, Any]:
        seg = _escape_segment(scan_id)
        params: dict[str, Any] = {}
        for k, v in filters.items():
            if v is None or v == "" or v is False:
                continue
            params[k] = "true" if v is True else v
        qs = f"?{urlencode(params)}" if params else ""
        return await self._request("GET", f"/api/audits/{seg}/findings{qs}") or {}

    async def triage_code_audit_finding(
        self, scan_id: str, finding_id: str, triage_status: str, *, note: str = ""
    ) -> dict[str, Any]:
        s_seg = _escape_segment(scan_id)
        f_seg = _escape_segment(finding_id)
        return await self._request(
            "PATCH",
            f"/api/audits/{s_seg}/findings/{f_seg}",
            json_body={"triage_status": triage_status, "note": note},
        ) or {}

    async def remediate_code_audit_findings(
        self, scan_id: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        seg = _escape_segment(scan_id)
        return await self._request("POST", f"/api/audits/{seg}/remediate", json_body=options or {}) or {}

    async def list_specimens(
        self, *, workspace_id: str = "", conversation_id: str = "", limit: int = 0
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if workspace_id:
            params["workspace_id"] = workspace_id
        if conversation_id:
            params["conversation_id"] = conversation_id
        if limit > 0:
            params["limit"] = limit
        qs = f"?{urlencode(params)}" if params else ""
        data = await self._request("GET", f"/api/relab/specimens{qs}") or {}
        return list(data.get("specimens") or [])

    async def ingest_specimen(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/relab/specimens", json_body=payload) or {}

    async def get_specimen(self, specimen_id: str) -> dict[str, Any]:
        seg = _escape_segment(specimen_id)
        return await self._request("GET", f"/api/relab/specimens/{seg}") or {}

    async def delete_specimen(self, specimen_id: str) -> None:
        seg = _escape_segment(specimen_id)
        await self._request("DELETE", f"/api/relab/specimens/{seg}")

    async def start_specimen_scan(
        self, specimen_id: str, options: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        seg = _escape_segment(specimen_id)
        return await self._request("POST", f"/api/relab/specimens/{seg}/scans", json_body=options or {}) or {}

    async def get_specimen_scan(self, scan_id: str) -> dict[str, Any]:
        seg = _escape_segment(scan_id)
        return await self._request("GET", f"/api/relab/scans/{seg}") or {}

    async def get_proxy_status(self) -> dict[str, Any]:
        return await self._request("GET", "/api/proxy/status") or {}

    async def update_proxy_config(self, config: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PUT", "/api/proxy/config", json_body=config) or {}

    async def list_proxy_exchanges(self, **filters: Any) -> dict[str, Any]:
        params: dict[str, Any] = {}
        for k, v in filters.items():
            if v is None or v == "" or v is False:
                continue
            params[k] = "true" if v is True else v
        qs = f"?{urlencode(params)}" if params else ""
        return await self._request("GET", f"/api/proxy/exchanges{qs}") or {}

    async def get_proxy_exchange(self, exchange_id: str) -> dict[str, Any]:
        seg = _escape_segment(exchange_id)
        return await self._request("GET", f"/api/proxy/exchanges/{seg}") or {}

    async def list_proxy_rules(self, *, session_id: str = "") -> dict[str, Any]:
        qs = f"?{urlencode({'session_id': session_id})}" if session_id else ""
        return await self._request("GET", f"/api/proxy/rules{qs}") or {}

    async def create_proxy_rule(self, rule: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/proxy/rules", json_body=rule) or {}

    async def update_proxy_rule(self, rule_id: str, rule: dict[str, Any]) -> dict[str, Any]:
        seg = _escape_segment(rule_id)
        return await self._request("PUT", f"/api/proxy/rules/{seg}", json_body=rule) or {}

    async def delete_proxy_rule(self, rule_id: str) -> None:
        seg = _escape_segment(rule_id)
        await self._request("DELETE", f"/api/proxy/rules/{seg}")

    async def list_proxy_intercepts(self) -> dict[str, Any]:
        return await self._request("GET", "/api/proxy/intercepts") or {}

    async def decide_proxy_intercept(self, hold_id: str, decision: dict[str, Any]) -> dict[str, Any]:
        seg = _escape_segment(hold_id)
        return await self._request("POST", f"/api/proxy/intercepts/{seg}/decide", json_body=decision) or {}

    async def replay_proxy_request(self, request_payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/proxy/replay", json_body=request_payload) or {}

    async def run_proxy_param_study(self, study_payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/proxy/studies", json_body=study_payload) or {}


class ProrootsClient:
    """Synchronous convenience wrapper around :class:`AsyncProrootsClient` for scripts."""

    def __init__(
        self,
        base_url: str | None = None,
        auth_token: str | None = None,
        *,
        config_dir: str | None = None,
        timeout: float = 30.0,
        upload_timeout: float = 300.0,
    ) -> None:
        self.base_url, self.auth_token = _resolve_client_target(base_url, auth_token, config_dir)
        self._kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "auth_token": self.auth_token,
            "config_dir": config_dir,
            "timeout": timeout,
            "upload_timeout": upload_timeout,
        }

    def close(self) -> None:
        """No-op for compatibility with ``with ProrootsClient() as client:``."""

    def __enter__(self) -> ProrootsClient:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _run(self, fn: Callable[[AsyncProrootsClient], Awaitable[Any]]) -> Any:
        async def _runner() -> Any:
            async with AsyncProrootsClient(**self._kwargs) as client:
                return await fn(client)

        return asyncio.run(_runner())

    def __getattr__(self, name: str) -> Any:
        attr = getattr(AsyncProrootsClient, name, None)
        if attr is None or name.startswith("_") or not inspect.iscoroutinefunction(attr):
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

        def _sync_method(*args: Any, **kwargs: Any) -> Any:
            return self._run(lambda c: getattr(c, name)(*args, **kwargs))

        return _sync_method

    def check_contract(self) -> ServerConfig:
        return self._run(lambda c: c.check_contract())

    def list_agents(self) -> list[Agent]:
        return self._run(lambda c: c.list_agents())

    def create_conversation(self, title: str = "", cwd: str = "") -> Conversation:
        return self._run(lambda c: c.create_conversation(title=title, cwd=cwd))

    def declare_client_tools(self, conversation_id: str, tools: list[ClientToolDef | dict[str, Any]]) -> None:
        return self._run(lambda c: c.declare_client_tools(conversation_id, tools))

    def clear_client_tools(self, conversation_id: str) -> None:
        return self._run(lambda c: c.clear_client_tools(conversation_id))

    def run_turn(self, conversation_id: str, agent_id: str, content: str, **kwargs: Any) -> TurnResult:
        return self._run(lambda c: c.run_turn(conversation_id, agent_id, content, **kwargs))

    def run_automation(self, automation_id: str, **kwargs: Any) -> AutomationRun:
        return self._run(lambda c: c.run_automation(automation_id, **kwargs))

    def trigger_automation_webhook(self, automation_id: str, payload: Any, *, webhook_secret: str = "") -> AutomationRun:
        return self._run(lambda c: c.trigger_automation_webhook(automation_id, payload, webhook_secret=webhook_secret))
