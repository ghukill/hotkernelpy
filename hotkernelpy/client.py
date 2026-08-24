"""Low-level Jupyter server client: REST lifecycle + WebSocket execute.

This is the protocol layer. It knows nothing about on-disk state or named
kernels — that's ``manager``'s job.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Optional

import requests
import websocket


def _jid() -> str:
    return str(uuid.uuid4())


class KernelClient:
    """Talk to one kernel on one Jupyter server over REST + WS."""

    def __init__(self, port: int, token: str, kernel_id: str):
        self.base = f"http://127.0.0.1:{port}"
        self.ws_base = f"ws://127.0.0.1:{port}"
        self.token = token
        self.kernel_id = kernel_id
        self._headers = {"Authorization": f"token {token}"}

    # --- REST -----------------------------------------------------------
    def info(self) -> dict:
        r = requests.get(
            f"{self.base}/api/kernels/{self.kernel_id}", headers=self._headers, timeout=5
        )
        r.raise_for_status()
        return r.json()

    def interrupt(self) -> None:
        try:
            requests.post(
                f"{self.base}/api/kernels/{self.kernel_id}/interrupt",
                headers=self._headers, timeout=5,
            )
        except Exception:
            pass

    def restart(self, timeout: float = 20.0) -> None:
        requests.post(
            f"{self.base}/api/kernels/{self.kernel_id}/restart",
            headers=self._headers, timeout=10,
        ).raise_for_status()
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                st = self.info()
                if st.get("execution_state") == "idle":
                    return
            except Exception:
                pass
            time.sleep(0.2)

    def delete(self) -> None:
        try:
            requests.delete(
                f"{self.base}/api/kernels/{self.kernel_id}",
                headers=self._headers, timeout=5,
            )
        except Exception:
            pass

    # --- Execute --------------------------------------------------------
    def execute(self, code: str, timeout: float = 30.0) -> dict:
        """Run ``code`` and return flattened output.

        Returns a dict with keys: streams (list[str]), result (str|None),
        display (list[str]), error (tuple|None), interrupted (bool), done (bool).
        """
        url = f"{self.ws_base}/api/kernels/{self.kernel_id}/channels"
        ws = websocket.create_connection(
            url, header=[f"Authorization: token {self.token}"]
        )
        msg_id = _jid()
        req = {
            "header": {
                "msg_id": msg_id, "msg_type": "execute_request",
                "username": "hotkernelpy", "session": _jid(), "version": "5.3",
            },
            "parent_header": {}, "metadata": {},
            "content": {
                "code": code, "silent": False, "store_history": True,
                "allow_stdin": False,
            },
        }
        ws.send(json.dumps(req))

        streams: list[str] = []
        display: list[str] = []
        result: Optional[str] = None
        error = None
        done = False
        interrupted = False

        deadline = time.time() + timeout
        while not done and time.time() < deadline:
            ws.settimeout(max(0.05, deadline - time.time()))
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                interrupted = True
                error = ("Timeout", f"execution exceeded {timeout:g}s", [])
                self.interrupt()
                break
            except Exception as e:
                error = ("ClientError", str(e), [])
                break
            try:
                m = json.loads(raw)
            except Exception:
                continue
            mt = m.get("header", {}).get("msg_type")
            # CRITICAL: only act on messages for *this* request. A fresh
            # connection first emits kernel-level status (busy/idle) with an
            # empty parent_header; matching on parent_header.msg_id ignores it.
            if m.get("parent_header", {}).get("msg_id") != msg_id:
                continue
            content = m.get("content", {})
            if mt == "stream":
                streams.append(content.get("text", ""))
            elif mt == "execute_result":
                result = content.get("data", {}).get("text/plain")
            elif mt == "display_data":
                display.append(content.get("data", {}).get("text/plain", ""))
            elif mt == "error":
                error = (
                    content.get("ename", "Error"),
                    content.get("evalue", ""),
                    content.get("traceback", []),
                )
            elif mt == "status" and content.get("execution_state") == "idle":
                done = True
        ws.close()
        return {
            "streams": streams, "result": result, "display": display,
            "error": error, "interrupted": interrupted, "done": done,
        }