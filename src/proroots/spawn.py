"""Managed local Proroots server discovery and auto-spawn helper."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .types import ProrootsError


def discover_runtime_url(config_dir: str | None = None) -> str:
    """Inspect ``<config_dir>/runtime.json`` (defaulting to ``PROROOTS_CONFIG_DIR``
    or ``~/.config/proroots/runtime.json``) and return the live local Proroots URL
    when its TCP port is actively accepting connections, or ``""`` if absent/stale.
    """
    raw_dir = (config_dir or os.getenv("PROROOTS_CONFIG_DIR") or "").strip()
    if raw_dir:
        base_dir = Path(raw_dir)
    else:
        try:
            base_dir = Path.home() / ".config" / "proroots"
        except Exception:
            return ""
    runtime_file = base_dir / "runtime.json"
    if not runtime_file.is_file():
        return ""
    try:
        info = json.loads(runtime_file.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if not isinstance(info, dict):
        return ""
    raw_url = str(info.get("url") or "").strip().rstrip("/")
    if not raw_url:
        return ""

    host = "127.0.0.1"
    port = int(info.get("port") or 0)
    addr = str(info.get("addr") or "").strip()
    if addr and ":" in addr:
        h, _, p = addr.rpartition(":")
        h = h.strip("[]")
        if h and h not in {"0.0.0.0", "::"}:
            host = h
        if p.isdigit():
            port = int(p)
    if port <= 0:
        parsed = urlparse(raw_url)
        if parsed.hostname:
            host = parsed.hostname
        if parsed.port:
            port = parsed.port
    if port <= 0:
        return ""

    try:
        with socket.create_connection((host, port), timeout=0.15):
            return raw_url
    except OSError:
        return ""


def _find_proroots_binary(explicit: str | None = None) -> str:
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p)
        raise ProrootsError(f"proroots binary not found at {explicit!r}")
    env_bin = (os.getenv("PROROOTS_BIN") or "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    in_path = shutil.which("proroots")
    if in_path:
        return in_path
    if sys.platform == "win32":
        local = os.getenv("LOCALAPPDATA") or ""
        if local:
            cand = Path(local) / "Programs" / "Proroots" / "proroots.exe"
            if cand.is_file():
                return str(cand)
    else:
        cand = Path.home() / ".local" / "bin" / "proroots"
        if cand.is_file():
            return str(cand)
    raise ProrootsError("could not locate proroots binary (set PROROOTS_BIN or binary_path)")


def _reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _client_base():  # delayed import avoids circular import with client.py
    from .client import DEFAULT_BASE_URL, AsyncProrootsClient

    return DEFAULT_BASE_URL, AsyncProrootsClient


class ManagedAsyncProrootsClient:
    """An :class:`AsyncProrootsClient` wrapper that optionally owns a spawned local server process."""

    def __init__(self, *args: Any, process: subprocess.Popen[Any] | None = None, **kwargs: Any) -> None:
        _, cls = _client_base()
        self._inner = cls(*args, **kwargs)
        self._process = process

    @property
    def spawned(self) -> bool:
        """True if this handle started a local ``proroots`` child process."""
        return self._process is not None

    @property
    def base_url(self) -> str:
        return self._inner.base_url

    @property
    def auth_token(self) -> str:
        return self._inner.auth_token

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def aclose(self) -> None:
        await self._inner.aclose()
        if self._process is not None:
            proc = self._process
            self._process = None
            try:
                proc.terminate()
                proc.wait(timeout=5.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass

    async def __aenter__(self) -> ManagedAsyncProrootsClient:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()


async def connect_or_spawn(
    base_url: str | None = None,
    auth_token: str | None = None,
    *,
    binary_path: str | None = None,
    config_dir: str | None = None,
    db_path: str | None = None,
    startup_timeout: float = 15.0,
    extra_env: dict[str, str] | None = None,
) -> ManagedAsyncProrootsClient:
    """Connect to an already-running Proroots server (checking ``base_url``, ``PROROOTS_URL``,
    live ``runtime.json`` discovery, and ``http://127.0.0.1:8080``) or spawn a local headless
    instance automatically.

    Use as an async context manager::

        async with await connect_or_spawn() as client:
            ...
    """
    default_url, _ = _client_base()
    candidates: list[str] = []
    if base_url and base_url.strip():
        candidates.append(base_url.strip().rstrip("/"))
    elif (os.getenv("PROROOTS_URL") or "").strip():
        candidates.append((os.getenv("PROROOTS_URL") or "").strip().rstrip("/"))
    else:
        disc = discover_runtime_url(config_dir)
        if disc:
            candidates.append(disc)
        candidates.append(default_url)

    for probe_url in candidates:
        try:
            async with httpx.AsyncClient(timeout=1.5, follow_redirects=False) as hc:
                resp = await hc.get(f"{probe_url}/api/public/version")
                if resp.status_code == 200:
                    return ManagedAsyncProrootsClient(base_url=probe_url, auth_token=auth_token)
        except Exception:
            pass

    bin_path = _find_proroots_binary(binary_path)
    port = _reserve_loopback_port()
    addr = f"127.0.0.1:{port}"
    token = (auth_token or "").strip() or secrets.token_hex(24)

    env = os.environ.copy()
    env["PROROOTS_HEADLESS"] = "1"
    env["PROROOTS_NO_BROWSER"] = "1"
    env["PROROOTS_ADDR"] = addr
    env["PROROOTS_AUTH_TOKEN"] = token
    if config_dir:
        env["PROROOTS_CONFIG_DIR"] = config_dir
    if db_path:
        env["PROROOTS_DB"] = db_path
    if extra_env:
        env.update(extra_env)

    popen_kwargs: dict[str, Any] = {
        "env": env,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    proc = subprocess.Popen([bin_path, "--headless"], **popen_kwargs)
    spawned_url = f"http://{addr}"
    deadline = time.monotonic() + startup_timeout
    try:
        async with httpx.AsyncClient(timeout=1.0, follow_redirects=False) as hc:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise ProrootsError(f"spawned proroots exited prematurely with code {proc.returncode}")
                try:
                    resp = await hc.get(f"{spawned_url}/api/public/version")
                    if resp.status_code == 200:
                        return ManagedAsyncProrootsClient(
                            base_url=spawned_url,
                            auth_token=token,
                            process=proc,
                        )
                except Exception:
                    pass
                await asyncio.sleep(0.1)
        raise ProrootsError(f"spawned proroots at {spawned_url} did not become ready within {startup_timeout}s")
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:
            pass
        raise
