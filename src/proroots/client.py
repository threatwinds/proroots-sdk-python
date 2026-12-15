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

from .tools import BoundTool, schema_for, tool_from_callable, validate_structured
from .types import (
    Agent,
    ApprovalDecision,
    AutomationEvent,
    AutomationRun,
    AutomationRunDetail,
    ClientToolDef,
    Conversation,
    HookDecision,
    ProrootsAPIError,
    ProrootsError,
    ProrootsNotFoundError,
    RunEvent,
    RunRecord,
    ServerConfig,
    TurnResult,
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


class AsyncProrootsClient:
    """Async thin client for a running Proroots server (API contract 1)."""

    def __init__(
        self,
        base_url: str | None = None,
        auth_token: str | None = None,
        *,
        timeout: float = 30.0,
        upload_timeout: float = 300.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        resolved_url = (base_url or os.getenv("PROROOTS_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
        resolved_token = (
            auth_token
            if auth_token is not None
            else (os.getenv("PROROOTS_AUTH_TOKEN") or os.getenv("PROROOTS_API_KEY") or "")
        ).strip()
        self.base_url = resolved_url
        self.auth_token = resolved_token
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


class ProrootsClient:
    """Synchronous convenience wrapper around AsyncProrootsClient for scripts."""

    def __init__(
        self,
        base_url: str | None = None,
        auth_token: str | None = None,
        *,
        timeout: float = 30.0,
        upload_timeout: float = 300.0,
    ) -> None:
        self._kwargs: dict[str, Any] = {
            "base_url": base_url,
            "auth_token": auth_token,
            "timeout": timeout,
            "upload_timeout": upload_timeout,
        }

    def _run(self, fn: Callable[[AsyncProrootsClient], Awaitable[Any]]) -> Any:
        async def _runner() -> Any:
            async with AsyncProrootsClient(**self._kwargs) as client:
                return await fn(client)

        return asyncio.run(_runner())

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
