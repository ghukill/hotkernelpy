"""High-level facade: named kernels + autostart, backed by config + server.

This is the layer agents (and the CLI) actually use. It hides kernel ids
entirely — callers address kernels by *name* (default "main"), and ids are
persisted in ``kernels.json`` so a later process reattaches to the same
kernel and finds its namespace intact.
"""

from __future__ import annotations

import time
from typing import Optional

import requests

from . import config, server
from .client import KernelClient

DEFAULT_KERNEL = "main"


def _session(port: int, token: str):
    s = requests.Session()
    s.headers.update({"Authorization": f"token {token}"})
    return s, f"http://127.0.0.1:{port}"


def ensure_server() -> dict:
    return server.start_server()


def kernel_alive(port: int, token: str, kid: str) -> bool:
    try:
        r = requests.get(
            f"http://127.0.0.1:{port}/api/kernels/{kid}",
            headers={"Authorization": f"token {token}"}, timeout=2,
        )
        return r.status_code == 200
    except Exception:
        return False


def get_or_create_kernel(name: str = DEFAULT_KERNEL) -> tuple[dict, str, KernelClient]:
    """Return (server_cfg, kernel_id, KernelClient), creating as needed."""
    s = ensure_server()
    kernels = config.load_kernels()
    kid = kernels.get(name)
    if kid and kernel_alive(s["port"], s["token"], kid):
        return s, kid, KernelClient(s["port"], s["token"], kid)

    sess, base = _session(s["port"], s["token"])
    r = sess.post(f"{base}/api/kernels", json={"name": "python3"}, timeout=10)
    r.raise_for_status()
    kid = r.json()["id"]
    kernels[name] = kid
    config.save_kernels(kernels)
    return s, kid, KernelClient(s["port"], s["token"], kid)


def execute(name: str, code: str, timeout: float = 30.0) -> dict:
    _, _, kc = get_or_create_kernel(name)
    return kc.execute(code, timeout=timeout)


def restart_kernel(name: str = DEFAULT_KERNEL, timeout: float = 20.0) -> str:
    _, kid, kc = get_or_create_kernel(name)
    kc.restart(timeout=timeout)
    return kid


def delete_kernel(name: str) -> bool:
    s = ensure_server()
    kernels = config.load_kernels()
    kid = kernels.get(name)
    if not kid:
        return False
    KernelClient(s["port"], s["token"], kid).delete()
    kernels.pop(name, None)
    config.save_kernels(kernels)
    return True


def list_kernels() -> list[dict]:
    s = ensure_server()
    sess, base = _session(s["port"], s["token"])
    r = sess.get(f"{base}/api/kernels", timeout=5)
    r.raise_for_status()
    live = {k["id"]: k for k in r.json()}
    named = config.load_kernels()
    out = []
    named_ids = set(named.values())
    for nm, kid in named.items():
        info = live.get(kid)
        out.append({
            "name": nm, "id": kid, "alive": info is not None,
            "state": info["execution_state"] if info else "dead",
            "last_activity": info["last_activity"] if info else None,
        })
    for kid, info in live.items():
        if kid not in named_ids:
            out.append({
                "name": "(unnamed)", "id": kid, "alive": True,
                "state": info["execution_state"], "last_activity": info["last_activity"],
            })
    return out