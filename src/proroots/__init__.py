"""Thin Python SDK for Proroots agentic workflows."""

from .client import API_CONTRACT, DEFAULT_BASE_URL, AsyncProrootsClient, ProrootsClient
from .spawn import ManagedAsyncProrootsClient, connect_or_spawn
from .tools import BoundTool, schema_for, tool, tool_from_callable
from .types import (
    Agent,
    ApprovalDecision,
    AutomationEvent,
    AutomationRun,
    AutomationRunDetail,
    ClientToolDef,
    Conversation,
    ConversationMessage,
    HookDecision,
    ProrootsAPIError,
    ProrootsError,
    ProrootsNotFoundError,
    RunEvent,
    RunRecord,
    ServerConfig,
    TurnResult,
)

__all__ = [
    "API_CONTRACT",
    "DEFAULT_BASE_URL",
    "Agent",
    "ApprovalDecision",
    "AsyncProrootsClient",
    "AutomationEvent",
    "AutomationRun",
    "AutomationRunDetail",
    "BoundTool",
    "ClientToolDef",
    "Conversation",
    "ConversationMessage",
    "HookDecision",
    "ManagedAsyncProrootsClient",
    "ProrootsAPIError",
    "ProrootsClient",
    "ProrootsError",
    "ProrootsNotFoundError",
    "RunEvent",
    "RunRecord",
    "ServerConfig",
    "TurnResult",
    "connect_or_spawn",
    "schema_for",
    "tool",
    "tool_from_callable",
]
