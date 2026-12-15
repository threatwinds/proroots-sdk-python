from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import struct
from typing import Any

import pytest

from proroots import (
    ApprovalDecision,
    AsyncProrootsClient,
    ClientToolDef,
    ProrootsError,
    ProrootsNotFoundError,
)

WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _ws_text_frame(text: str) -> bytes:
    payload = text.encode("utf-8")
    n = len(payload)
    if n < 126:
        return bytes([0x81, n]) + payload
    if n < 65536:
        return struct.pack("!BBH", 0x81, 126, n) + payload
    return struct.pack("!BBQ", 0x81, 127, n) + payload


async def test_cleartext_remote_token_refused() -> None:
    async with AsyncProrootsClient("http://example.com:8080", auth_token="secret") as client:
        with pytest.raises(ProrootsError, match="cleartext"):
            await client.get_config()


async def test_run_turn_with_client_tools_approvals_questions_and_sse() -> None:
    tool_done = asyncio.Event()
    approval_done = asyncio.Event()
    question_done = asyncio.Event()
    state: dict[str, Any] = {}
    secret = "whsec_py_test"

    async def handle_conn(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            req_line = (await reader.readline()).decode("utf-8", errors="replace").strip()
            if not req_line:
                return
            method, path, _ = req_line.split(" ", 2)
            headers: dict[str, str] = {}
            while True:
                line = (await reader.readline()).decode("utf-8", errors="replace")
                if line in {"\r\n", "\n", ""}:
                    break
                k, _, v = line.partition(":")
                headers[k.strip().lower()] = v.strip()

            cl = int(headers.get("content-length") or 0)
            body = await reader.readexactly(cl) if cl > 0 else b""

            if headers.get("upgrade", "").lower() == "websocket" and path == "/api/runs/run-1/stream":
                state["ws_auth"] = headers.get("authorization")
                key = headers["sec-websocket-key"]
                accept = base64.b64encode(hashlib.sha1((key + WS_MAGIC).encode("ascii")).digest()).decode("ascii")
                writer.write(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode("ascii")
                )
                await writer.drain()

                async def send_evt(obj: dict[str, Any]) -> None:
                    writer.write(_ws_text_frame(json.dumps(obj)))
                    await writer.drain()

                await send_evt({"type": "run_started", "run_id": "run-1"})
                await send_evt(
                    {
                        "type": "client_tool_request",
                        "run_id": "run-1",
                        "tool": "add_numbers",
                        "approval_id": "req-1",
                        "input": {"a": 20, "b": 22},
                    }
                )
                await asyncio.wait_for(tool_done.wait(), timeout=5)
                await send_evt(
                    {
                        "type": "approval_request",
                        "run_id": "run-1",
                        "tool": "browser_tabs",
                        "approval_id": "appr-1",
                        "input": {"request": "Allow JS?"},
                    }
                )
                await asyncio.wait_for(approval_done.wait(), timeout=5)
                await send_evt(
                    {
                        "type": "question_request",
                        "run_id": "run-1",
                        "question_id": "q-1",
                        "input": {"question": "Proceed?"},
                    }
                )
                await asyncio.wait_for(question_done.wait(), timeout=5)
                await send_evt({"type": "model_chunk", "run_id": "run-1", "content": "Sum is 42."})
                await send_evt(
                    {
                        "type": "run_completed",
                        "run_id": "run-1",
                        "prompt_tokens": 12,
                        "completion_tokens": 5,
                        "total_tokens": 17,
                        "duration_ms": 80,
                    }
                )
                # Send WebSocket close frame (status 1000).
                writer.write(b"\x88\x02\x03\xe8")
                await writer.drain()
                return

            def write_http(status: int, reason: str, payload: bytes = b"", content_type: str = "application/json") -> None:
                resp = (
                    f"HTTP/1.1 {status} {reason}\r\n"
                    f"Content-Type: {content_type}\r\n"
                    f"Content-Length: {len(payload)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii") + payload
                writer.write(resp)

            if method == "GET" and path == "/api/config":
                write_http(200, "OK", json.dumps({"version": "v0.3.9", "api_contract": 1, "default_agent": "crew-general"}).encode())
            elif method == "GET" and path == "/api/conversations/missing":
                write_http(404, "Not Found", b"not found", "text/plain")
            elif method == "POST" and path == "/api/conversations":
                write_http(201, "Created", json.dumps({"id": "conv-1", "title": "Py Test"}).encode())
            elif method == "POST" and path == "/api/conversations/conv-1/client-tools":
                state["declared_tools"] = json.loads(body)
                write_http(204, "No Content")
            elif method == "POST" and path == "/api/conversations/conv-1/messages":
                write_http(202, "Accepted", json.dumps({"run_id": "run-1"}).encode())
            elif method == "POST" and path == "/api/runs/run-1/client-tool-result":
                state["tool_result"] = json.loads(body)
                tool_done.set()
                write_http(204, "No Content")
            elif method == "POST" and path == "/api/runs/run-1/approve":
                state["approval"] = json.loads(body)
                approval_done.set()
                write_http(200, "OK", json.dumps({"status": "ok"}).encode())
            elif method == "POST" and path == "/api/runs/run-1/answer-question":
                state["question"] = json.loads(body)
                question_done.set()
                write_http(200, "OK", json.dumps({"status": "ok"}).encode())
            elif method == "POST" and path == "/api/hooks/automation/daily-scan":
                state["webhook_sig"] = headers.get("x-proroots-signature")
                state["webhook_body"] = body
                write_http(202, "Accepted", json.dumps({"id": "arun-1", "automation_id": "daily-scan", "status": "running"}).encode())
            elif method == "GET" and path == "/api/automation-runs/arun-1/events":
                sse = (
                    'data: {"type":"snapshot","run":{"id":"arun-1","status":"running"}}\n\n'
                    'data: {"type":"run_finished","status":"completed"}\n\n'
                ).encode()
                write_http(200, "OK", sse, "text/event-stream")
            else:
                write_http(404, "Not Found", f"unhandled {method} {path}".encode(), "text/plain")
            await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    server = await asyncio.start_server(handle_conn, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    async with server:
        async with AsyncProrootsClient(base_url, auth_token="tok-py") as client:
            cfg = await client.check_contract()
            assert cfg.default_agent == "crew-general"

            with pytest.raises(ProrootsNotFoundError):
                await client.get_conversation("missing")

            conv = await client.create_conversation("Py Test")
            await client.declare_client_tools(
                conv.id,
                [ClientToolDef(name="add_numbers", description="Add two numbers")],
            )

            turn = await client.run_turn(
                conv.id,
                cfg.default_agent,
                "Add 20 + 22",
                tool_handlers={"add_numbers": lambda args: str(int(args["a"]) + int(args["b"]))},
                on_approval=lambda ev: ApprovalDecision(allowed=True, scope="site"),
                on_question=lambda ev: "yes",
            )
            assert turn.status == "completed"
            assert turn.text == "Sum is 42."
            assert turn.total_tokens == 17
            assert state["ws_auth"] == "Bearer tok-py"
            assert state["tool_result"]["output"] == "42"
            assert state["approval"] == {"approval_id": "appr-1", "allowed": True, "scope": "site"}
            assert state["question"] == {"question_id": "q-1", "answer": "yes"}

            payload = {"target": "example.org"}
            run = await client.trigger_automation_webhook("daily-scan", payload, webhook_secret=secret)
            assert run.id == "arun-1"
            want_sig = "sha256=" + hmac.new(secret.encode("utf-8"), state["webhook_body"], hashlib.sha256).hexdigest()
            assert state["webhook_sig"] == want_sig

            ev_types = [ev.type async for ev in client.stream_automation_run(run.id)]
            assert ev_types == ["snapshot", "run_finished"]
