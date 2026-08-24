---
name: hotkernelpy
description: >
  A persistent Python kernel for agents, backed by a headless Jupyter server.
  Run Python that must keep state across calls: loaded models, parsed data,
  warm DB/API connections, big imports. Use when a task needs to define a
  variable now and use it later, iterate on data exploration, or avoid
  re-running expensive setup every turn. Backed by the `hotkernelpy` (alias
  `hkp`) CLI. Triggers on "run some python", "keep this variable", "remember
  this", "warm kernel", data exploration, or when stateful Python would beat
  one-shot scripts. Do NOT use for one-off shell/regex/file ops the bash tool
  already handles.
---

# hotkernelpy

hotkernelpy gives you a **persistent Python process** to run code in. It is not
a fresh interpreter each time — variables, imports, and loaded data **survive
between calls** and between your own restarts. The kernel is supervised by a
headless Jupyter server that lives outside your lifecycle, so if you die and
come back, you reattach to the same namespace.

You drive it through the `hotkernelpy` CLI (alias `hkp`) via the shell/bash
tool. The server and kernel **auto-start on first use** — you do not manage
them.

## How do you work?

1. Run Python by calling `hotkernelpy exec "<code>"` (or `hkp exec ...`).
   Pipe multi-line code via stdin, or pass `--file path.py`.
2. **Output**: stdout/stderr from `print()`, plus the value of the last
   *top-level* expression, are returned as text. Errors go to stderr and set a
   non-zero exit code (124 = timeout).
3. **State persists**: a variable set in one `exec` is still there in the next
   `exec`, in the next turn, and after you restart — until you `restart` it.
4. **Named kernels**: `--kernel NAME` (default `main`) gives you isolated
   namespaces. Use one for a project's data, another for throwaway scratch.
5. **Introspect** with `hotkernelpy vars` (lists user-defined names, hiding
   dunders/builtins).
6. **Reset** a namespace with `hotkernelpy restart`. Recover a runaway loop is
   automatic: `exec --timeout N` interrupts the kernel on expiry.

Key mental model: treat the kernel like a long-running REPL you can reach from
any shell call. Put **expensive setup** there once (load a model, open a
connection, parse a big file), then make many cheap `exec` calls against the
warm state.

### Gotchas

- The kernel inherits the project environment's imports (that's a feature —
  `import your_project` works).
- A bare expression only prints its value when it's a **top-level** statement.
  An expression nested inside `try/except`, `for`, `if`, etc. is *not* echoed —
  `print(...)` it explicitly. (So `vars`/`inspect` helpers use `print`.)
- Kernel memory is not durable storage. Anything painful to lose belongs on
  disk (write a file, or `import pickle`). The kernel can be restarted out
  from under you.

## Show me some fun, simple examples

A warm counter that survives across calls:

```bash
hkp exec "counter = 0; counter += 1; print('runs so far:', counter)"
# later, in a totally separate call (even after a restart of you):
hkp exec "counter += 1; print('runs so far:', counter)"   # 2, then 3, ...
```

Define a function once, reuse it forever:

```bash
hkp exec "
def fib(n):
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
print(fib(10))
"
# many calls later — no redefinition needed:
hkp exec "print(fib(30))"
```

Pay the import cost once, then explore cheaply (e.g. pandas):

```bash
hkp exec "import pandas as pd; df = pd.read_csv('data.csv'); print(df.shape)"
hkp exec "print(df.head())"                 # df is still here
hkp exec "print(df.describe())"
hkp vars                                     # see: counter, fib, df, pd ...
```

Multi-line code via stdin:

```bash
hkp exec <<'PY'
import numpy as np
xs = np.random.randn(1000)
print('mean=%.3f std=%.3f' % (xs.mean(), xs.std()))
PY
```

See what's alive, and reset when you're done:

```bash
hkp kernels              # list named kernels + live status
hkp status               # server overview
hkp restart              # wipe the 'main' namespace (state is lost)
hkp restart -k scratch   # wipe a different named kernel
```

## When to use this vs. the plain bash tool

Use hotkernelpy when:
- you'll reference a result/value in a *later* step,
- setup is expensive (large import, model load, big file parse, DB connection),
- you're exploring data and want to iterate without re-loading.

Use a one-shot shell/python for:
- `grep`/`sed`/file ops the bash tool already does,
- a single calculation you never need again,
- anything that must run in a clean namespace every time.

## Command reference

```
hkp exec [--file F] [--timeout N] [-k NAME] [CODE]   # run code (CODE, --file, or stdin)
hkp vars  [-k NAME]                                  # list user-defined names
hkp restart [-k NAME]                               # wipe a kernel's namespace
hkp kernels                                          # list named kernels + status
hkp serve | hkp stop | hkp status                    # server lifecycle (usually automatic)
hkp skill install [--target pi|agents] [--symlink]   # drop this SKILL.md into a harness
hkp skill check | hkp skill path                     # verify / locate the skill
```

State lives in `~/.config/hotkernelpy/` (server.json, kernels.json). The server
binds to 127.0.0.1 with a random token. Kernel memory is not storage — persist
anything you can't afford to lose to disk.