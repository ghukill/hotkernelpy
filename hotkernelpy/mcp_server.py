"""MCP server: hot kernels as a key/value store on steroids.

A KV store is just a plain ``dict`` bound to a global name inside a named,
persistent kernel. Because it lives in a live interpreter, values can be
*any* Python object — DataFrames, open connections, fitted models, closures —
not just JSON. Values cross the MCP boundary as JSON when they can, and as a
``repr`` preview when they can't; the real object never leaves the kernel.

Run with ``hkp-mcp`` (stdio transport). Requires the ``mcp`` extra.
"""

from __future__ import annotations

import json
import keyword
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import config, manager, server
from .cli import _strip_ansi
from .client import KernelClient

SENTINEL = "\x1e__HKP_JSON__"
REGISTRY = "_hkp_kv_stores"  # underscore => hidden from `hkp vars`
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_REPR = 2000

mcp = MCPServer(
    name="hotkernelpy",
    instructions=(
        "Persistent Python kernels exposed as key/value stores. A store is a "
        "dict in a named kernel; values may be any Python object. Use "
        "kv_set(value=...) for JSON values or kv_set(expr=...) to store the "
        "result of a Python expression evaluated in the kernel (other stores "
        "and globals are in scope). Use kv_eval to compute on a stored object "
        "without pulling it out, and execute_python to run any code (imports, setup, ad-hoc work). State survives MCP server restarts until the "
        "kernel is restarted or stopped."
    ),
)


# --------------------------------------------------------------------------
# kernel-side plumbing
# --------------------------------------------------------------------------

# Prelude defines helpers inside the wrapper function, so nothing leaks into
# the user namespace except the store dicts themselves and the registry.
_PRELUDE = f"""
    import json as _json
    _g = globals()
    _reg = _g.setdefault({REGISTRY!r}, set())
    def _type(v):
        t = type(v)
        return t.__qualname__ if t.__module__ == "builtins" else f"{{t.__module__}}.{{t.__qualname__}}"
    def _enc(v, max_repr):
        out = {{"type": _type(v)}}
        try:
            out["value"] = _json.loads(_json.dumps(v, allow_nan=False))
        except Exception:
            r = repr(v)
            out["repr"] = r if len(r) <= max_repr else r[:max_repr] + f"... <{{len(r)}} chars>"
        return out
    def _store(name):
        if name not in _reg or not isinstance(_g.get(name), dict):
            raise LookupError(f"no kv store named {{name!r}} (call init_kv_store first)")
        return _g[name]
"""


def _indent(src: str, n: int = 8) -> str:
    pad = " " * n
    return "\n".join(pad + ln if ln.strip() else ln for ln in src.strip("\n").splitlines())


def _run(kernel: str, body: str, timeout: float = DEFAULT_TIMEOUT) -> Any:
    """Execute ``body`` in the kernel and return the JSON it emits via ``_emit``.

    ``body`` is the inside of a function; it should ``return`` a JSON-able
    value. Exceptions raised in the body come back as ToolError.
    """
    code = (
        "def __hkp_call():\n"
        f"{_PRELUDE}\n"
        "    try:\n"
        "        def _body():\n"
        f"{_indent(body, 12)}\n"
        "        _res = {'ok': True, 'data': _body()}\n"
        "    except BaseException as _e:\n"
        "        _res = {'ok': False, 'error': f'{type(_e).__name__}: {_e}'}\n"
        f"    print({SENTINEL!r} + _json.dumps(_res, default=repr))\n"
        "try:\n"
        "    __hkp_call()\n"
        "finally:\n"
        "    del __hkp_call\n"
    )
    res = manager.execute(kernel, code, timeout=timeout)
    if res["error"]:
        ename, evalue, _ = res["error"]
        raise ToolError(f"{ename}: {evalue}")
    out = "".join(res["streams"])
    idx = out.rfind(SENTINEL)
    if idx < 0:
        raise ToolError(f"no response from kernel; output was: {out[-500:]!r}")
    payload = json.loads(out[idx + len(SENTINEL):].splitlines()[0])
    if not payload["ok"]:
        raise ToolError(payload["error"])
    return payload["data"]


def _check_ident(name: str) -> str:
    if not name.isidentifier() or keyword.iskeyword(name) or name.startswith("_"):
        raise ToolError(
            f"{name!r} is not a valid store name (must be a public Python identifier)"
        )
    return name


def _lit(v: Any) -> str:
    """Python source that reconstructs JSON value ``v`` inside the kernel."""
    return f"_json.loads({json.dumps(v)!r})"


# --------------------------------------------------------------------------
# kernel lifecycle
# --------------------------------------------------------------------------

@mcp.tool()
def start_kernel(name: str = manager.DEFAULT_KERNEL) -> dict:
    """Start (or reattach to) a named persistent kernel. Idempotent."""
    existed = name in config.load_kernels()
    _, kid, _ = manager.get_or_create_kernel(name)
    reattached = existed and config.load_kernels().get(name) == kid
    return {"name": name, "kernel_id": kid, "reattached": reattached}


@mcp.tool()
def list_kernels() -> list[dict]:
    """List named kernels with their state."""
    return manager.list_kernels()


@mcp.tool()
def restart_kernel(name: str = manager.DEFAULT_KERNEL) -> dict:
    """Restart a kernel. WIPES its namespace, including all KV stores in it."""
    kid = manager.restart_kernel(name)
    return {"name": name, "kernel_id": kid, "restarted": True}


@mcp.tool()
def stop_kernel(name: str) -> dict:
    """Shut down a named kernel and forget it. Its stores are lost."""
    return {"name": name, "stopped": manager.delete_kernel(name)}


@mcp.tool()
def stop_server() -> dict:
    """Shut down the managed Jupyter server. ALL kernels and stores are lost.

    The next kernel or KV call auto-starts a fresh, empty server.
    """
    return {"stopped": server.stop_server()}


@mcp.tool()
def teardown() -> dict:
    """Stop every kernel (named and unnamed) one by one, then stop the server.

    Use this to clean up completely. ALL kernels and stores are lost. Does not
    start a server if none is running.
    """
    s = server.get_running_server()  # None (and stale state cleared) if down
    if s is None:
        return {"kernels_stopped": [], "server_stopped": False,
                "note": "no server was running"}
    names = {kid: nm for nm, kid in config.load_kernels().items()}
    stopped, failed = [], []
    for k in manager.list_kernels():
        if not k["alive"]:
            continue
        KernelClient(s["port"], s["token"], k["id"]).delete()
        entry = {"name": names.get(k["id"], "(unnamed)"), "id": k["id"]}
        if manager.kernel_alive(s["port"], s["token"], k["id"]):
            failed.append(entry)
        else:
            stopped.append(entry)
    config.save_kernels({})
    out = {"kernels_stopped": stopped, "server_stopped": server.stop_server()}
    if failed:
        out["kernels_failed"] = failed  # the server shutdown takes these down anyway
    return out


@mcp.tool()
def server_status() -> dict:
    """Report the managed Jupyter server's status."""
    return server.server_status()


# --------------------------------------------------------------------------
# KV stores
# --------------------------------------------------------------------------

@mcp.tool()
def init_kv_store(name: str, kernel: str = manager.DEFAULT_KERNEL,
                  overwrite: bool = False) -> dict:
    """Create a KV store: a dict bound to global ``name`` in ``kernel``.

    Idempotent: an existing store is left intact. If ``name`` is already bound
    to something that isn't a dict, fails unless ``overwrite=True``.
    """
    _check_ident(name)
    return _run(kernel, f"""
name, overwrite = {name!r}, {overwrite!r}
cur = _g.get(name, None)
if name in _g and not isinstance(cur, dict) and not overwrite:
    raise TypeError(f"{{name!r}} already exists as {{_type(cur)}}; pass overwrite=True to replace it")
created = not isinstance(cur, dict) or overwrite
if created:
    _g[name] = {{}}
_reg.add(name)
return {{"store": name, "kernel": {kernel!r}, "created": created, "size": len(_g[name])}}
""")


@mcp.tool()
def list_kv_stores(kernel: str = manager.DEFAULT_KERNEL) -> list[dict]:
    """List KV stores in a kernel with their sizes."""
    return _run(kernel, """
_reg.intersection_update(k for k in list(_reg) if isinstance(_g.get(k), dict))
return [{"store": k, "size": len(_g[k])} for k in sorted(_reg)]
""")


@mcp.tool()
def kv_set(store: str, key: str, value: Any = None, expr: Optional[str] = None,
           kernel: str = manager.DEFAULT_KERNEL,
           max_repr: int = DEFAULT_MAX_REPR) -> dict:
    """Set ``store[key]``.

    Give exactly one of:
      - ``value``: any JSON value, stored as the equivalent Python object.
      - ``expr``:  a Python expression evaluated in the kernel's global
        namespace; its result (any object at all) is stored. E.g.
        ``"pd.read_csv('big.csv')"``, ``"open('log.txt')"``, ``"lambda x: x*2"``.
    Returns a preview of the stored value.
    """
    if (value is None) == (expr is None):
        raise ToolError("pass exactly one of `value` or `expr`")
    src = f"eval(compile({expr!r}, '<kv_set>', 'eval'), _g)" if expr else _lit(value)
    return _run(kernel, f"""
s = _store({store!r})
s[{key!r}] = {src}
return {{"store": {store!r}, "key": {key!r}, **_enc(s[{key!r}], {max_repr})}}
""")


@mcp.tool()
def kv_get(store: str, key: str, kernel: str = manager.DEFAULT_KERNEL,
           max_repr: int = DEFAULT_MAX_REPR) -> dict:
    """Get ``store[key]``: JSON ``value`` if serializable, else a ``repr`` preview."""
    return _run(kernel, f"""
s = _store({store!r})
if {key!r} not in s:
    raise KeyError({key!r})
return {{"store": {store!r}, "key": {key!r}, **_enc(s[{key!r}], {max_repr})}}
""")


@mcp.tool()
def kv_keys(store: str, kernel: str = manager.DEFAULT_KERNEL) -> list[dict]:
    """List keys in a store with the type of each value."""
    return _run(kernel, f"""
return [{{"key": k, "type": _type(v)}} for k, v in _store({store!r}).items()]
""")


@mcp.tool()
def kv_delete(store: str, key: str, kernel: str = manager.DEFAULT_KERNEL) -> dict:
    """Delete ``store[key]``. Returns whether the key existed."""
    return _run(kernel, f"""
s = _store({store!r})
existed = {key!r} in s
s.pop({key!r}, None)
return {{"store": {store!r}, "key": {key!r}, "deleted": existed}}
""")


@mcp.tool()
def kv_eval(store: str, key: str, expr: str, kernel: str = manager.DEFAULT_KERNEL,
            max_repr: int = DEFAULT_MAX_REPR, save_as: Optional[str] = None) -> dict:
    """Evaluate a Python expression against a stored object, in place.

    The value is bound as ``v`` (and the whole store as ``store``); kernel
    globals are in scope too. E.g. ``expr="v.describe()"`` or
    ``expr="v.query('age > 30').shape"``. With ``save_as``, the result is also
    stored under that key in the same store.
    """
    return _run(kernel, f"""
s = _store({store!r})
if {key!r} not in s:
    raise KeyError({key!r})
ns = dict(_g, v=s[{key!r}], store=s)
r = eval(compile({expr!r}, '<kv_eval>', 'eval'), ns)
save_as = {save_as!r}
if save_as is not None:
    s[save_as] = r
return {{"store": {store!r}, "key": {key!r}, "expr": {expr!r}, "saved_as": save_as, **_enc(r, {max_repr})}}
""")


# --------------------------------------------------------------------------
# escape hatch
# --------------------------------------------------------------------------

@mcp.tool()
def execute_python(code: str, kernel: str = manager.DEFAULT_KERNEL,
                   timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Execute arbitrary Python code in a persistent kernel, like a notebook cell.

    State persists between calls: variables, imports and function definitions
    stay in the kernel's namespace. The kernel auto-starts if needed. KV stores
    are ordinary dicts here, so ``mystore['k'] = thing`` works.

    Returns ``output`` (printed stdout/stderr), ``result`` (repr of the last
    expression, as in a notebook), ``display`` (rich display output as text),
    and on failure ``error`` plus ``traceback``. Code running past ``timeout``
    seconds is interrupted and ``timed_out`` is true; the kernel's state is kept.
    """
    res = manager.execute(kernel, code, timeout=timeout)
    out: dict[str, Any] = {
        "ok": res["error"] is None,
        "output": "".join(res["streams"]),
        "result": res["result"],
    }
    if res["display"]:
        out["display"] = res["display"]
    if res["error"]:
        ename, evalue, tb = res["error"]
        out["error"] = f"{ename}: {evalue}"
        if tb:
            text = _strip_ansi("\n".join(tb))
            out["traceback"] = text if len(text) <= 8000 else "...\n" + text[-8000:]
        out["timed_out"] = bool(res["interrupted"])
    return out


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
