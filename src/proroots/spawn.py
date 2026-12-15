"""Managed local Proroots server discovery and auto-spawn helper."""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from .client import DEFAULT_BASE_URL, AsyncProrootsClient
from .types import ProrootsError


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


class ManagedAsyncProrootsClient(AsyncProrootsClient):
    """An :class:`AsyncProrootsClient` that optionally owns a spawned local server process."""

    def __init__(self, *args: Any, process: subprocess.Popen[Any] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._process = process

    @property
    def spawned(self) -> bool:
        """True if this handle started a local ``proroots`` child process."""
        return self._process is not None

    async def aclose(self) -> None:
        await super().aclose()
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
    """Connect to an already-running Proroots server or spawn a local instance automatically.

    Use as an async context manager::

        async with await connect_or_spawn() as client:
            ...
    """
    probe_url = (base_url or os.getenv("PROROOTS_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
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
    env["PROROOTS_ADDR"] = addr
    env["PROROOTS_AUTH_TOKEN"] = token
    if config_dir:
        env["PROROOTS_CONFIG_DIR"] = config_dir
    if db_path:
        env["PROROOTS_DB"] = db_path
    if extra_env:
        env.update(extra_env)

    proc = subprocess.Popen(
        [bin_path],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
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
