# hotkernelpy

A persistent, agent-friendly Python kernel backed by a headless Jupyter
server. **State survives across calls** and across agent restarts — load a
model once, explore cheaply forever.

The Jupyter server is supervised out of your process's lifecycle; the CLI
persists a kernel id on disk, so a later process reattaches to the same
kernel and finds its namespace intact.

## Install

```bash
uv add hotkernelpy            # or: pip install hotkernelpy
hotkernelpy skill install     # one-time: drop the agent skill into pi
```

(Or from a git URL: `uv add "hotkernelpy @ git+https://github.com/ghukill/hotkernelpy"`.)

## Use

```bash
hkp exec "import pandas as pd; df = pd.read_csv('data.csv'); print(df.shape)"
hkp exec "print(df.head())"      # df is still here
hkp vars                          # see user-defined names
hkp restart                       # wipe the namespace
```

The server and a default kernel (`main`) **auto-start on first `exec`**. State
lives in `~/.config/hotkernelpy/`. Named kernels (`-k NAME`) give you isolated
namespaces.

## MCP server: a key/value store on steroids

```bash
uv add "hotkernelpy[mcp]"
claude mcp add hotkernelpy -- uv run --directory /path/to/hotkernelpy hkp-mcp
```

A KV store is a plain `dict` bound to a global in a named kernel, so values
can be **any Python object**: DataFrames, compiled regexes, open connections,
lambdas. Values come back as JSON when possible, otherwise as a `repr` preview.
The real object never leaves the kernel.

| Tool | What it does |
| --- | --- |
| `start_kernel` / `list_kernels` / `restart_kernel` / `stop_kernel` / `server_status` | kernel lifecycle |
| `stop_server` | shut down the Jupyter server (all kernels and stores are lost) |
| `teardown` | stop every kernel one by one, then the server; reports what it stopped |
| `init_kv_store(name, kernel)` | create the dict `name` in the kernel (idempotent) |
| `kv_set(store, key, value=... \| expr=...)` | store a JSON value, or the result of a Python expression |
| `kv_get` / `kv_keys` / `kv_delete` / `list_kv_stores` | the usual |
| `kv_eval(store, key, expr, save_as=None)` | compute on a stored object in place (`v` = value, `store` = dict) |
| `execute_python(code, kernel, timeout)` | run any Python in the kernel, notebook-cell style (output, last-expression result, traceback) |

## Why

A fresh interpreter per call is wasteful when setup is expensive (model loads,
big imports, warm connections, parsed data). hotkernelpy keeps that state warm
and addressable by name from any shell call, with per-execution timeouts and
automatic interrupt for runaway loops.

## License

MIT