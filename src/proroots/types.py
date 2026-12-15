from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ProrootsError(Exception):
    """Base error for Proroots SDK failures."""


class ProrootsAPIError(ProrootsError):
    """Raised when the Proroots server returns an HTTP 4xx/5xx response."""

    def __init__(self, method: str, path: str, status_code: int, body: str = "") -> None:
        self.method = method
        self.path = path
        self.status_code = status_code
        self.body = body
        detail = f" {body}" if body else ""
        super().__init__(f"proroots: {method} {path}: HTTP {status_code}{detail}")


class ProrootsNotFoundError(ProrootsAPIError):
    """Raised on HTTP 404 responses."""


@dataclass(slots=True)
class ServerConfig:
    version: str = ""
    api_contract: int = 0
    default_agent: str = ""
    channel: str = ""
    update_available: bool = False
    latest_version: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServerConfig:
        return cls(
            version=str(data.get("version") or ""),
            api_contract=int(data.get("api_contract") or 0),
            default_agent=str(data.get("default_agent") or ""),
            channel=str(data.get("channel") or ""),
            update_available=bool(data.get("update_available") or False),
            latest_version=str(data.get("latest_version") or ""),
        )


@dataclass(slots=True)
class Agent:
    id: str
    name: str = ""
    description: str = ""
    model: str = ""
    model_ref: str = ""
    system_prompt: str = ""
    tools: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Agent:
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            model=str(data.get("model") or ""),
            model_ref=str(data.get("model_ref") or ""),
            system_prompt=str(data.get("system_prompt") or ""),
            tools=list(data.get("tools") or []),
        )


@dataclass(slots=True)
class ConversationMessage:
    role: str
    content: str
    id: int = 0
    agent_id: str = ""
    created_at: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConversationMessage:
        return cls(
            id=int(data.get("id") or 0),
            role=str(data.get("role") or ""),
            content=str(data.get("content") or ""),
            agent_id=str(data.get("agent_id") or ""),
            created_at=str(data.get("created_at") or ""),
        )


@dataclass(slots=True)
class Conversation:
    id: str
    title: str = ""
    cwd: str = ""
    kind: str = ""
    fork_of: str = ""
    tool_mode: str = ""
    reasoning_effort: str = ""
    run_mode: str = ""
    created_at: str = ""
    updated_at: str = ""
    messages: list[ConversationMessage] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Conversation:
        return cls(
            id=str(data.get("id") or ""),
            title=str(data.get("title") or ""),
            cwd=str(data.get("cwd") or ""),
            kind=str(data.get("kind") or ""),
            fork_of=str(data.get("fork_of") or ""),
            tool_mode=str(data.get("tool_mode") or ""),
            reasoning_effort=str(data.get("reasoning_effort") or ""),
            run_mode=str(data.get("run_mode") or ""),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
            messages=[ConversationMessage.from_dict(m) for m in (data.get("messages") or [])],
        )


@dataclass(slots=True)
class ClientToolDef:
    name: str
    description: str
    schema: dict[str, Any] = field(default_factory=lambda: {"type": "object"})

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "schema": self.schema or {"type": "object"},
        }


@dataclass(slots=True)
class RunEvent:
    type: str
    run_id: str = ""
    agent: str = ""
    delegation_id: str = ""
    parent_delegation_id: str = ""
    content: str = ""
    tool: str = ""
    tool_call_id: str = ""
    input: Any = None
    output: str = ""
    approval_id: str = ""
    question_id: str = ""
    hook_id: str = ""
    hook_event: str = ""
    message_id: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    turns: int = 0
    structured_output: Any = None
    error: str = ""
    duration_ms: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunEvent:
        return cls(
            type=str(data.get("type") or ""),
            run_id=str(data.get("run_id") or ""),
            agent=str(data.get("agent") or ""),
            delegation_id=str(data.get("delegation_id") or ""),
            parent_delegation_id=str(data.get("parent_delegation_id") or ""),
            content=str(data.get("content") or ""),
            tool=str(data.get("tool") or ""),
            tool_call_id=str(data.get("tool_call_id") or ""),
            input=data.get("input"),
            output=str(data.get("output") or ""),
            approval_id=str(data.get("approval_id") or ""),
            question_id=str(data.get("question_id") or ""),
            hook_id=str(data.get("hook_id") or ""),
            hook_event=str(data.get("hook_event") or ""),
            message_id=int(data.get("message_id") or 0),
            prompt_tokens=int(data.get("prompt_tokens") or 0),
            completion_tokens=int(data.get("completion_tokens") or 0),
            total_tokens=int(data.get("total_tokens") or 0),
            cost_usd=float(data.get("cost_usd") or 0.0),
            turns=int(data.get("turns") or 0),
            structured_output=data.get("structured_output"),
            error=str(data.get("error") or ""),
            duration_ms=int(data.get("duration_ms") or 0),
        )


@dataclass(slots=True)
class RunRecord:
    id: str
    agent_id: str = ""
    conversation_id: str = ""
    trigger: str = ""
    status: str = ""
    input: str = ""
    output: str = ""
    error: str = ""
    started_at: str = ""
    finished_at: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunRecord:
        return cls(
            id=str(data.get("id") or ""),
            agent_id=str(data.get("agent_id") or ""),
            conversation_id=str(data.get("conversation_id") or ""),
            trigger=str(data.get("trigger") or ""),
            status=str(data.get("status") or ""),
            input=str(data.get("input") or ""),
            output=str(data.get("output") or ""),
            error=str(data.get("error") or ""),
            started_at=str(data.get("started_at") or ""),
            finished_at=str(data.get("finished_at") or ""),
        )


@dataclass(slots=True)
class ApprovalDecision:
    allowed: bool
    scope: str = ""


@dataclass(slots=True)
class HookDecision:
    """Decision returned by a ``pre_tool_use`` or ``post_tool_use`` hook callback."""

    action: str = "allow"
    reason: str = ""
    updated_input: dict[str, Any] | None = None
    updated_output: str | None = None
    inject_context: str = ""

    @classmethod
    def allow(cls, *, inject_context: str = "") -> HookDecision:
        return cls(action="allow", inject_context=inject_context)

    @classmethod
    def deny(cls, reason: str = "") -> HookDecision:
        return cls(action="deny", reason=reason)

    @classmethod
    def modify(
        cls,
        *,
        updated_input: dict[str, Any] | None = None,
        updated_output: str | None = None,
        inject_context: str = "",
    ) -> HookDecision:
        return cls(
            action="modify",
            updated_input=updated_input,
            updated_output=updated_output,
            inject_context=inject_context,
        )

    def to_payload(self, hook_id: str) -> dict[str, Any]:
        payload: dict[str, Any] = {"hook_id": hook_id, "action": self.action or "allow"}
        if self.reason:
            payload["reason"] = self.reason
        if self.updated_input is not None:
            payload["updated_input"] = self.updated_input
        if self.updated_output is not None:
            payload["updated_output"] = self.updated_output
        if self.inject_context:
            payload["inject_context"] = self.inject_context
        return payload


@dataclass(slots=True)
class TurnResult:
    run_id: str
    status: str = "cancelled"
    text: str = ""
    thinking: str = ""
    structured_output: Any = None
    error: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    turns: int = 0
    duration_ms: int = 0
    events: list[RunEvent] = field(default_factory=list)


@dataclass(slots=True)
class AutomationRun:
    id: str
    automation_id: str = ""
    status: str = ""
    trigger_kind: str = ""
    dry_run: bool = False
    error: str = ""
    started_at: str = ""
    finished_at: str = ""
    output: Any = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AutomationRun:
        return cls(
            id=str(data.get("id") or ""),
            automation_id=str(data.get("automation_id") or ""),
            status=str(data.get("status") or ""),
            trigger_kind=str(data.get("trigger_kind") or ""),
            dry_run=bool(data.get("dry_run") or False),
            error=str(data.get("error") or ""),
            started_at=str(data.get("started_at") or ""),
            finished_at=str(data.get("finished_at") or ""),
            output=data.get("output"),
        )


@dataclass(slots=True)
class AutomationRunDetail:
    run: AutomationRun
    steps: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class AutomationEvent:
    type: str
    raw: dict[str, Any] = field(default_factory=dict)
    run: AutomationRun | None = None
    steps: list[dict[str, Any]] = field(default_factory=list)
    step_id: str = ""
    status: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AutomationEvent:
        run_raw = data.get("run")
        return cls(
            type=str(data.get("type") or ""),
            raw=data,
            run=AutomationRun.from_dict(run_raw) if isinstance(run_raw, dict) else None,
            steps=list(data.get("steps") or []),
            step_id=str(data.get("step_id") or ""),
            status=str(data.get("status") or ""),
        )
