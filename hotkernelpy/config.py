"""On-disk configuration and state for hotkernelpy.

Layout (global, per the XDG base dir spec):

    ~/.config/hotkernelpy/
        server.json     # {port, token, pid, root_dir} for the running server
        kernels.json     # {name: kernel_id} named kernels on that server
        server.log       # stdout/stderr of the managed jupyter server
        root/            # ServerApp.root_dir

The agent never reads these directly; the CLI manages them.
"""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

APP_NAME = "hotkernelpy"


def config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / APP_NAME


def ensure_config_dir() -> Path:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def server_file() -> Path:
    return ensure_config_dir() / "server.json"


def kernels_file() -> Path:
    return ensure_config_dir() / "kernels.json"


def log_file() -> Path:
    return ensure_config_dir() / "server.log"


def root_dir() -> Path:
    d = ensure_config_dir() / "root"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_server() -> dict:
    p = server_file()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def save_server(data: dict) -> None:
    p = server_file()
    p.write_text(json.dumps(data, indent=2))
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def clear_server() -> None:
    try:
        server_file().unlink()
    except FileNotFoundError:
        pass


def load_kernels() -> dict:
    p = kernels_file()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def save_kernels(data: dict) -> None:
    kernels_file().write_text(json.dumps(data, indent=2))


def gen_token() -> str:
    return "hkp-" + secrets.token_urlsafe(32)