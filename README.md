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

## Why

A fresh interpreter per call is wasteful when setup is expensive (model loads,
big imports, warm connections, parsed data). hotkernelpy keeps that state warm
and addressable by name from any shell call, with per-execution timeouts and
automatic interrupt for runaway loops.

## License

MIT