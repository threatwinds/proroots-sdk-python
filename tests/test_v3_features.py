from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path
from typing import Any

import pytest

from proroots import (
    AGENT_EXPLORE,
    AGENT_GENERAL,
    AGENT_PLAN,
    DEFAULT_BASE_URL,
    AsyncProrootsClient,
    ProrootsClient,
    discover_runtime_url,
)


def test_discover_runtime_url_live_and_stale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PROROOTS_URL", raising=False)

    # Reserve and close a port so runtime.json points to a stale listener.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]

    runtime_file = tmp_path / "runtime.json"
    runtime_file.write_text(
        json.dumps({"url": f"http://127.0.0.1:{dead_port}", "addr": f"127.0.0.1:{dead_port}", "port": dead_port}),
        encoding="utf-8",
    )
    assert discover_runtime_url(str(tmp_path)) == ""
    fallback = AsyncProrootsClient(config_dir=str(tmp_path))
    assert fallback.base_url == DEFAULT_BASE_URL

    # Active listener should be discovered automatically.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as live_sock:
        live_sock.bind(("127.0.0.1", 0))
        live_sock.listen(4)
        live_port = live_sock.getsockname()[1]
        expected = f"http://127.0.0.1:{live_port}"
        runtime_file.write_text(
            json.dumps({"url": expected, "addr": f"127.0.0.1:{live_port}", "port": live_port}),
            encoding="utf-8",
        )
        assert discover_runtime_url(str(tmp_path)) == expected
        auto_client = AsyncProrootsClient(config_dir=str(tmp_path))
        assert auto_client.base_url == expected


@pytest.mark.asyncio
async def test_v3_stateful_tabs_workspaces_team_knowledge_and_workbenches() -> None:
    assert (AGENT_GENERAL, AGENT_PLAN, AGENT_EXPLORE) == ("crew-general", "plan", "explore")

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

            length = int(headers.get("content-length", "0"))
            raw_body = await reader.readexactly(length) if length > 0 else b""

            def send_json(code: int, obj: Any) -> None:
                data = json.dumps(obj).encode("utf-8")
                writer.write(
                    f"HTTP/1.1 {code} OK\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
                    + data
                )

            if method == "POST" and path == "/api/conversations/conv-1/tabs":
                req = json.loads(raw_body)
                send_json(
                    200,
                    {
                        "enabled": True,
                        "context_mode": req.get("context_mode", "stateful"),
                        "effective_mode": req.get("context_mode", "stateful"),
                        "tabs": [{"tab_id": "editor:app.py", "kind": "editor", "path": "app.py"}],
                        "estimated_tokens": 310,
                    },
                )
            elif method == "POST" and path == "/api/workspaces":
                send_json(201, {"id": "ws-1", "name": "Core", "path": "/tmp/core", "is_repo": True})
            elif method == "POST" and path == "/api/team/teammates":
                req = json.loads(raw_body)
                send_json(201, {"id": "tm-1", "name": req["name"], "agent_id": "crew-cyber", "workspace_id": req.get("workspace_id", "")})
            elif method == "POST" and path == "/api/team/teammates/tm-1/clone":
                req = json.loads(raw_body)
                send_json(201, {"id": "tm-2", "name": req["name"], "agent_id": "crew-cyber"})
            elif method == "GET" and path == "/api/admin/crew":
                send_json(200, [{"id": "cyber", "agent_id": "crew-cyber"}])
            elif method == "POST" and path == "/api/memories":
                send_json(201, {"id": "m-1", "content": "Always run pytest", "status": "active"})
            elif method == "GET" and path.startswith("/api/knowledge"):
                send_json(200, {"count": 1, "total": 1, "results": [{"id": "k-1"}]})
            elif method == "POST" and path == "/api/workspaces/ws-1/audits":
                send_json(201, {"id": "audit-1", "status": "running"})
            elif method == "GET" and path.startswith("/api/relab/specimens"):
                send_json(200, {"specimens": [{"id": "sp-1", "name": "sample.bin"}]})
            elif method == "GET" and path == "/api/proxy/status":
                send_json(200, {"status": {"active_session_id": "default"}})
            else:
                send_json(404, {"error": f"unhandled {method} {path}"})
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    async with server:
        async with AsyncProrootsClient(base_url) as client:
            tabs = await client.set_conversation_context_mode("conv-1", "stateful")
            assert tabs.effective_mode == "stateful"
            assert len(tabs.tabs) == 1 and tabs.tabs[0].tab_id == "editor:app.py"

            ws = await client.create_workspace("Core", "/tmp/core")
            assert ws.id == "ws-1" and ws.is_repo is True

            tm = await client.hire_teammate(
                "schneier-core", category_id="cyber", template_member="schneier-1", workspace_id=ws.id
            )
            assert tm.id == "tm-1" and tm.name == "schneier-core"

            cloned = await client.clone_teammate(tm.id, "schneier-api")
            assert cloned.name == "schneier-api"

            crew = await client.get_crew_catalog()
            assert len(crew) == 1

            mem = await client.create_memory("Always run pytest")
            assert mem.id == "m-1"

            khits = await client.search_knowledge("sqlite-vec", expand_related=True, limit=5)
            assert khits["count"] == 1

            audit = await client.start_code_audit(ws.id, {"scan_mode": "incremental"})
            assert audit["id"] == "audit-1"

            specs = await client.list_specimens(workspace_id=ws.id)
            assert len(specs) == 1

            proxy = await client.get_proxy_status()
            assert proxy["status"]["active_session_id"] == "default"

    # Also verify synchronous dynamic delegation on ProrootsClient for new v0.3 methods.
    sync_client = ProrootsClient("http://127.0.0.1:9")
    assert callable(sync_client.set_conversation_context_mode)
    assert callable(sync_client.hire_teammate)
    assert callable(sync_client.search_knowledge)
