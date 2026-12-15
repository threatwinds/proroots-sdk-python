from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Literal

import pytest

from proroots import (
    HookDecision,
    connect_or_spawn,
    schema_for,
    tool,
    tool_from_callable,
)


@dataclass
class TriageOutput:
    severity: Literal["low", "medium", "high"]
    summary: str
    score: int = 0


def _ws_frame(text: str) -> bytes:
    payload = text.encode("utf-8")
    n = len(payload)
    if n < 126:
        return bytes([0x81, n]) + payload
    return bytes([0x81, 126, (n >> 8) & 0xFF, n & 0xFF]) + payload


@pytest.mark.asyncio
async def test_tool_decorator_and_schema_inference() -> None:
    @tool
    def lookup_weather(city: str, units: Literal["celsius", "fahrenheit"] = "celsius") -> dict[str, str]:
        """Look up current weather for a city."""
        return {"city": city, "units": units}

    bt = tool_from_callable(lookup_weather)
    assert bt.definition.name == "lookup_weather"
    assert bt.definition.description == "Look up current weather for a city."
    assert bt.definition.schema["properties"]["city"] == {"type": "string"}
    assert bt.definition.schema["properties"]["units"] == {"enum": ["celsius", "fahrenheit"], "type": "string"}
    assert bt.definition.schema["required"] == ["city"]

    raw_out = await bt.handler({"city": "Madrid"})
    assert json.loads(raw_out) == {"city": "Madrid", "units": "celsius"}

    out_schema = schema_for(TriageOutput)
    assert out_schema["type"] == "object"
    assert set(out_schema["required"]) == {"severity", "summary"}


@pytest.mark.asyncio
async def test_connect_or_spawn_structured_output_hooks_and_overrides() -> None:
    captured: dict[str, object] = {"hooks": []}
    pre_done = asyncio.Event()
    tool_done = asyncio.Event()
    post_done = asyncio.Event()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            req_line = (await reader.readline()).decode("latin1").strip()
            if not req_line:
                return
            method, path, _ = req_line.split(" ", 2)
            headers: dict[str, str] = {}
            while True:
                line = (await reader.readline()).decode("latin1")
                if line in ("\r\n", "\n", ""):
                    break
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

            if headers.get("upgrade", "").lower() == "websocket":
                key = headers["sec-websocket-key"]
                accept = base64.b64encode(
                    hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
                ).decode()
                writer.write(
                    f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode()
                )
                await writer.drain()

                writer.write(_ws_frame(json.dumps({
                    "type": "hook_request", "run_id": "run-v2", "hook_id": "h-pre",
                    "hook_event": "pre_tool_use", "tool": "double_n", "input": {"n": 10},
                })))
                await writer.drain()
                await asyncio.wait_for(pre_done.wait(), timeout=5)

                writer.write(_ws_frame(json.dumps({
                    "type": "client_tool_request", "run_id": "run-v2", "approval_id": "ct-1",
                    "tool": "double_n", "input": {"n": 21},
                })))
                await writer.drain()
                await asyncio.wait_for(tool_done.wait(), timeout=5)

                writer.write(_ws_frame(json.dumps({
                    "type": "hook_request", "run_id": "run-v2", "hook_id": "h-post",
                    "hook_event": "post_tool_use", "tool": "double_n", "output": "42",
                })))
                await writer.drain()
                await asyncio.wait_for(post_done.wait(), timeout=5)

                writer.write(_ws_frame(json.dumps({
                    "type": "run_completed",
                    "prompt_tokens": 50,
                    "completion_tokens": 20,
                    "total_tokens": 70,
                    "cost_usd": 0.0025,
                    "turns": 2,
                    "structured_output": {"severity": "high", "summary": "elevated 502", "score": 95},
                    "duration_ms": 55,
                })))
                await writer.drain()
                return

            length = int(headers.get("content-length", "0"))
            raw_body = await reader.readexactly(length) if length > 0 else b""

            def send_json(code: int, obj: object | None) -> None:
                if obj is None:
                    writer.write(f"HTTP/1.1 {code} No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
                else:
                    data = json.dumps(obj).encode()
                    writer.write(
                        f"HTTP/1.1 {code} OK\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
                        + data
                    )

            if method == "GET" and path == "/api/public/version":
                send_json(200, {"version": "0.4.0", "api_contract": 1})
            elif method == "POST" and path == "/api/conversations/c1/client-tools":
                captured["declared"] = json.loads(raw_body)
                send_json(204, None)
            elif method == "DELETE" and path == "/api/conversations/c1/client-tools":
                captured["cleared"] = True
                send_json(204, None)
            elif method == "POST" and path == "/api/conversations/c1/messages":
                captured["message"] = json.loads(raw_body)
                send_json(202, {"run_id": "run-v2"})
            elif method == "POST" and path == "/api/runs/run-v2/hook-result":
                payload = json.loads(raw_body)
                captured["hooks"].append(payload)  # type: ignore[union-attr]
                if payload["hook_id"] == "h-pre":
                    pre_done.set()
                elif payload["hook_id"] == "h-post":
                    post_done.set()
                send_json(204, None)
            elif method == "POST" and path == "/api/runs/run-v2/client-tool-result":
                captured["tool_result"] = json.loads(raw_body)
                tool_done.set()
                send_json(204, None)
            else:
                send_json(404, {"error": "not found"})
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def double_n(n: int) -> str:
        """Double an integer."""
        return str(n * 2)

    async with server:
        async with await connect_or_spawn(f"http://127.0.0.1:{port}", auth_token="tok-py") as client:
            assert not client.spawned
            res = await client.run_turn(
                "c1",
                "a1",
                "Analyze incident",
                tools=[double_n],
                output_schema=TriageOutput,
                system_prompt="Strict mode",
                model_ref="openai/gpt-4o",
                allowed_tools=["double_n"],
                max_turns=4,
                max_cost_usd=0.25,
                on_pre_tool_use=lambda _ev: HookDecision.modify(updated_input={"n": 21}),
                on_post_tool_use=lambda _ev: HookDecision.modify(updated_output="42 (audited)", inject_context="verified"),
            )

    assert res.status == "completed"
    assert res.turns == 2
    assert res.cost_usd == pytest.approx(0.0025)
    assert isinstance(res.structured_output, TriageOutput)
    assert res.structured_output.severity == "high"
    assert res.structured_output.score == 95
    assert captured["cleared"] is True
    assert captured["tool_result"]["output"] == "42"  # type: ignore[index]
    assert captured["message"]["system_prompt"] == "Strict mode"  # type: ignore[index]
    assert captured["message"]["client_hooks"] == ["pre_tool_use", "post_tool_use"]  # type: ignore[index]
    assert len(captured["hooks"]) == 2  # type: ignore[arg-type]
