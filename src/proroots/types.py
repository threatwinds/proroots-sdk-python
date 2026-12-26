from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

AGENT_GENERAL = "crew-general"
AGENT_PLAN = "plan"
AGENT_EXPLORE = "explore"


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
    default_model: str = ""
    needs_setup: bool = False
    crew_done: bool = False
    channel: str = ""
    update_available: bool = False
    latest_version: str = ""
    browser_engine: str = ""
    browser_profile_mode: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServerConfig:
        return cls(
            version=str(data.get("version") or ""),
            api_contract=int(data.get("api_contract") or 0),
            default_agent=str(data.get("default_agent") or ""),
            default_model=str(data.get("default_model") or ""),
            needs_setup=bool(data.get("needs_setup") or False),
            crew_done=bool(data.get("crew_done") or False),
            channel=str(data.get("channel") or ""),
            update_available=bool(data.get("update_available") or False),
            latest_version=str(data.get("latest_version") or ""),
            browser_engine=str(data.get("browser_engine") or ""),
            browser_profile_mode=str(data.get("browser_profile_mode") or ""),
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
    workspace_id: str = ""
    ephemeral_workspace: str = ""
    kind: str = ""
    fork_of: str = ""
    agent_id: str = ""
    model_ref: str = ""
    context_mode: str = ""
    tool_mode: str = ""
    reasoning_effort: str = ""
    run_mode: str = ""
    archived: bool = False
    bookmarked: bool = False
    tags: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    messages: list[ConversationMessage] = field(default_factory=list)
    has_more_messages: bool = False
    total_messages: int = 0
    active_run: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Conversation:
        active_raw = data.get("active_run")
        return cls(
            id=str(data.get("id") or ""),
            title=str(data.get("title") or ""),
            cwd=str(data.get("cwd") or ""),
            workspace_id=str(data.get("workspace_id") or ""),
            ephemeral_workspace=str(data.get("ephemeral_workspace") or ""),
            kind=str(data.get("kind") or ""),
            fork_of=str(data.get("fork_of") or ""),
            agent_id=str(data.get("agent_id") or ""),
            model_ref=str(data.get("model_ref") or ""),
            context_mode=str(data.get("context_mode") or ""),
            tool_mode=str(data.get("tool_mode") or ""),
            reasoning_effort=str(data.get("reasoning_effort") or ""),
            run_mode=str(data.get("run_mode") or ""),
            archived=bool(data.get("archived") or False),
            bookmarked=bool(data.get("bookmarked") or False),
            tags=list(data.get("tags") or []),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
            messages=[ConversationMessage.from_dict(m) for m in (data.get("messages") or [])],
            has_more_messages=bool(data.get("has_more_messages") or False),
            total_messages=int(data.get("total_messages") or 0),
            active_run=dict(active_raw) if isinstance(active_raw, dict) else None,
        )


@dataclass(slots=True)
class TabDescriptor:
    tab_id: str
    kind: str = ""
    title: str = ""
    path: str = ""
    url: str = ""
    offset_line: int = 0
    limit_lines: int = 0
    total_lines: int = 0
    pinned: bool = False
    updated_at: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TabDescriptor:
        return cls(
            tab_id=str(data.get("tab_id") or ""),
            kind=str(data.get("kind") or ""),
            title=str(data.get("title") or ""),
            path=str(data.get("path") or ""),
            url=str(data.get("url") or ""),
            offset_line=int(data.get("offset_line") or 0),
            limit_lines=int(data.get("limit_lines") or 0),
            total_lines=int(data.get("total_lines") or 0),
            pinned=bool(data.get("pinned") or False),
            updated_at=str(data.get("updated_at") or ""),
        )


@dataclass(slots=True)
class ConversationTabsState:
    enabled: bool = False
    context_mode: str = ""
    effective_mode: str = ""
    tabs: list[TabDescriptor] = field(default_factory=list)
    estimated_tokens: int = 0
    limits: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConversationTabsState:
        limits_raw = data.get("limits")
        return cls(
            enabled=bool(data.get("enabled") or False),
            context_mode=str(data.get("context_mode") or ""),
            effective_mode=str(data.get("effective_mode") or ""),
            tabs=[TabDescriptor.from_dict(t) for t in (data.get("tabs") or [])],
            estimated_tokens=int(data.get("estimated_tokens") or 0),
            limits=dict(limits_raw) if isinstance(limits_raw, dict) else {},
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
    sequence: int = 0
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
    receipt: str = ""
    error: str = ""
    duration_ms: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunEvent:
        return cls(
            type=str(data.get("type") or ""),
            sequence=int(data.get("sequence") or 0),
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
            receipt=str(data.get("receipt") or ""),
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


@dataclass(slots=True)
class Workspace:
    id: str
    name: str = ""
    path: str = ""
    sandbox: bool = False
    sandbox_image: str = ""
    sandbox_setup: str = ""
    conversation_count: int = 0
    is_repo: bool = False
    created_at: str = ""
    updated_at: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Workspace:
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or ""),
            path=str(data.get("path") or ""),
            sandbox=bool(data.get("sandbox") or False),
            sandbox_image=str(data.get("sandbox_image") or ""),
            sandbox_setup=str(data.get("sandbox_setup") or ""),
            conversation_count=int(data.get("conversation_count") or 0),
            is_repo=bool(data.get("is_repo") or False),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )


@dataclass(slots=True)
class Teammate:
    id: str
    name: str = ""
    agent_id: str = ""
    workspace_id: str = ""
    home_conversation_id: str = ""
    paused: bool = False
    structure_access: str = ""
    instructions: str = ""
    skills: list[str] = field(default_factory=list)
    reports_to: str = ""
    tier: str = ""
    role: str = ""
    department: str = ""
    can_notify_human: str = ""
    schedules: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Teammate:
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or ""),
            agent_id=str(data.get("agent_id") or ""),
            workspace_id=str(data.get("workspace_id") or ""),
            home_conversation_id=str(data.get("home_conversation_id") or ""),
            paused=bool(data.get("paused") or False),
            structure_access=str(data.get("structure_access") or ""),
            instructions=str(data.get("instructions") or ""),
            skills=list(data.get("skills") or []),
            reports_to=str(data.get("reports_to") or ""),
            tier=str(data.get("tier") or ""),
            role=str(data.get("role") or ""),
            department=str(data.get("department") or ""),
            can_notify_human=str(data.get("can_notify_human") or ""),
            schedules=list(data.get("schedules") or []),
        )


@dataclass(slots=True)
class Memory:
    id: str
    content: str = ""
    agent_id: str = ""
    status: str = ""
    source: str = ""
    created_at: str = ""
    updated_at: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Memory:
        return cls(
            id=str(data.get("id") or ""),
            content=str(data.get("content") or ""),
            agent_id=str(data.get("agent_id") or ""),
            status=str(data.get("status") or ""),
            source=str(data.get("source") or ""),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )


@dataclass(slots=True)
class UserProfile:
    content: str = ""
    draft_content: str = ""
    updated_at: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserProfile:
        return cls(
            content=str(data.get("content") or ""),
            draft_content=str(data.get("draft_content") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )
