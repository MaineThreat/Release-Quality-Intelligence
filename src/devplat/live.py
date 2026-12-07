"""Run a real DevPlat server process on a free port (used by the consistency harness, the docs runner and the
Terraform acceptance job). Environment variables such as PLAT_SEED pass through to the server."""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess  # nosec B404 - starts our own server module with a fixed argv
import sys
import time

import httpx


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def live_server(env: dict | None = None, port: int | None = None):
    port = port or free_port()
    full = {**os.environ, **(env or {})}
    proc = subprocess.Popen([sys.executable, "-m", "devplat.server", "--port", str(port)], env=full)  # nosec B603
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(200):
            try:
                if httpx.get(base + "/health", timeout=0.5).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        else:
            raise RuntimeError("devplat server did not start")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)
