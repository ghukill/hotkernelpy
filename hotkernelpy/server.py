"""Lifecycle of the headless Jupyter server process.

The server is a long-lived daemon that outlives any single agent process. It is
started on demand (autostart) the first time a kernel is needed, and reused
thereafter. A stale ``server.json`` (process gone) is detected by an HTTP ping
and cleaned up so the next call starts fresh — this is the anti-zombie guard.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from typing import Optional

import requests

from . import config

DEFAULT_PORT = 8899


def find_free_port(start: int = DEFAULT_PORT, end: int = DEFAULT_PORT + 200) -> int:
    for port in range(start, end):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_up(port: int, token: str, timeout: float = 1.0) -> bool:
    try:
        r = requests.get(
            f"http://127.0.0.1:{port}/api/kernels",
            headers={"Authorization": f"token {token}"},
            timeout=timeout,
        )
        return r.status_code == 200
    except Exception:
        return False


def get_running_server() -> Optional[dict]:
    """Return the live server config, or None (cleaning up any stale state)."""
    s = config.load_server()
    if not s:
        return None
    if http_up(s["port"], s["token"]):
        return s
    # Server recorded but not responding: it's dead. Kernels on it are dead too.
    config.clear_server()
    config.save_kernels({})
    return None


def jupyter_executable() -> str:
    candidate = os.path.join(os.path.dirname(sys.executable), "jupyter")
    if os.path.exists(candidate):
        return candidate
    return "jupyter"


def start_server(
    port: Optional[int] = None,
    token: Optional[str] = None,
    timeout: float = 30.0,
) -> dict:
    """Ensure a server is running and return its config dict. Reuses if live."""
    live = get_running_server()
    if live is not None:
        return live

    port = port or find_free_port()
    token = token or config.gen_token()
    root = str(config.root_dir())
    log = config.log_file()

    exe = jupyter_executable()
    cmd = [
        exe, "server", "--no-browser",
        f"--ServerApp.port={port}",
        f"--IdentityProvider.token={token}",
        f"--ServerApp.root_dir={root}",
        "--ServerApp.allow_origin=*",
        "--ServerApp.open_browser=False",
    ]

    log_fp = open(log, "ab")
    proc = subprocess.Popen(
        cmd,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,  # detach so the daemon survives the CLI exiting
    )
    # The child inherited the fd; the parent can close its copy.
    log_fp.close()

    cfg = {"port": port, "token": token, "pid": proc.pid, "root_dir": root}

    deadline = time.time() + timeout
    while time.time() < deadline:
        if http_up(port, token):
            config.save_server(cfg)
            return cfg
        if proc.poll() is not None:
            tail = ""
            try:
                tail = log.read_text(errors="replace")[-2000:]
            except Exception:
                pass
            raise RuntimeError(
                f"jupyter server exited early (code {proc.returncode}).\n{tail}"
            )
        time.sleep(0.2)
    # Timed out waiting; kill the half-started process.
    try:
        os.kill(proc.pid, signal.SIGTERM)
    except Exception:
        pass
    raise RuntimeError(f"jupyter server did not become ready on port {port}")


def stop_server(timeout: float = 10.0) -> bool:
    cfg = config.load_server()
    if not cfg:
        return False

    # Preferred path: ask the server to shut itself down cleanly.
    try:
        requests.post(
            f"http://127.0.0.1:{cfg['port']}/api/shutdown",
            headers={"Authorization": f"token {cfg['token']}"},
            timeout=3,
        )
    except Exception:
        pass

    pid = cfg.get("pid")
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not http_up(cfg["port"], cfg["token"], timeout=0.5):
            break
        time.sleep(0.2)
    else:
        # Still up after timeout — escalate to SIGKILL on the recorded pid.
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass

    config.clear_server()
    config.save_kernels({})
    return True


def server_status() -> dict:
    s = config.load_server()
    if not s:
        return {"up": False}
    up = http_up(s["port"], s["token"])
    info = {"up": up, "port": s["port"], "pid": s.get("pid"),
            "root_dir": s.get("root_dir")}
    if up:
        try:
            r = requests.get(
                f"http://127.0.0.1:{s['port']}/api/kernels",
                headers={"Authorization": f"token {s['token']}"},
                timeout=1.5,
            )
            info["kernels"] = len(r.json())
        except Exception:
            info["kernels"] = "?"
    return info