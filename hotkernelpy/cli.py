"""hotkernelpy command-line interface.

Agent-facing surface (intentionally tiny):
    exec      run Python in a persistent kernel; auto-starts server+kernel
    vars      list user-defined names in a kernel's namespace
    restart   wipe a kernel's namespace
    kernels   list named kernels and their status

Admin / bootstrap:
    serve     start (or report) the managed jupyter server
    stop      shut down the server and all its kernels
    status    server + kernel overview
    skill     install/inspect the bundled agent skill (SKILL.md)
"""

from __future__ import annotations

import os
import sys
import time
from importlib import resources
from pathlib import Path

from . import config, manager, server

DEFAULT_TIMEOUT = 30.0


# --------------------------------------------------------------------------
# exec helpers
# --------------------------------------------------------------------------

def _read_code(code_arg: str | None) -> str:
    if code_arg is not None:
        return code_arg
    if sys.stdin.isatty():
        print("error: no code given (pass a string, use --file, or pipe via stdin)",
              file=sys.stderr)
        sys.exit(2)
    return sys.stdin.read()


def _print_result(res: dict, quiet: bool = False) -> int:
    """Render an execute() result. Returns exit code (0 ok, 1 error, 124 timeout)."""
    stdout_parts = []
    stdout_parts.extend(res["streams"])
    if res["display"]:
        stdout_parts.extend(res["display"])
    if res["result"] is not None:
        stdout_parts.append(res["result"])
    blob = "".join(stdout_parts)
    if blob and not blob.endswith("\n"):
        blob += "\n"
    if blob:
        sys.stdout.write(blob)

    err = res["error"]
    if err:
        ename, evalue, traceback = err
        sys.stderr.write(f"{ename}: {evalue}\n")
        if not quiet and traceback:
            cleaned = [_strip_ansi(t) for t in traceback]
            sys.stderr.write("\n".join(cleaned) + "\n")
        return 124 if ename == "Timeout" else 1
    return 0


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------

def cmd_exec(args) -> int:
    code = _read_code(args.code)
    if args.file:
        code = Path(args.file).read_text()
    res = manager.execute(args.kernel, code, timeout=args.timeout)
    return _print_result(res, quiet=args.quiet)


VARS_CODE = (
    "import builtins as _b\n"
    "_skip = set(dir(_b)) | {'In','Out','exit','quit','get_ipython'}\n"
    "print('\\n'.join(sorted(k for k in globals()\n"
    "    if not k.startswith('_') and k not in _skip)))"
)


_ANSI = __import__("re").compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_ansi(s: str) -> str:
    return _ANSI.sub("", s)


def cmd_vars(args) -> int:
    res = manager.execute(args.kernel, VARS_CODE, timeout=args.timeout)
    # vars is introspection; treat empty as fine, errors as failures
    return _print_result(res)


def cmd_restart(args) -> int:
    kid = manager.restart_kernel(args.kernel, timeout=args.timeout)
    print(f"restarted kernel {args.kernel!r} ({kid})")
    return 0


def cmd_kernels(args) -> int:
    rows = manager.list_kernels()
    if not rows:
        print("no kernels")
        return 0
    name_w = max(len(r["name"]) for r in rows)
    state_w = max(len(r["state"]) for r in rows)
    print(f"{'NAME':<{name_w}}  {'STATE':<{state_w}}  ALIVE  KERNEL_ID")
    for r in rows:
        print(f"{r['name']:<{name_w}}  {r['state']:<{state_w}}  "
              f"{'yes' if r['alive'] else 'no':<5}   {r['id']}")
    return 0


def cmd_serve(args) -> int:
    cfg = server.start_server()
    print(f"hotkernelpy server running at http://127.0.0.1:{cfg['port']} "
          f"(pid {cfg.get('pid')})")
    return 0


def cmd_stop(args) -> int:
    if server.stop_server():
        print("hotkernelpy server stopped")
        return 0
    print("no server running")
    return 0


def cmd_status(args) -> int:
    st = server.server_status()
    if not st["up"]:
        print("server: down")
        return 0
    print(f"server: up  port {st['port']}  pid {st.get('pid')}  "
          f"kernels {st.get('kernels', '?')}")
    return 0


# --- skill -------------------------------------------------------------

def _bundled_skill_text() -> str:
    return resources.files("hotkernelpy").joinpath("skill/SKILL.md").read_text(
        encoding="utf-8"
    )


def _skill_target_dir(target: str) -> Path:
    if target == "pi":
        return Path.home() / ".pi" / "agent" / "skills" / "hotkernelpy"
    if target == "agents":
        return Path.home() / ".agents" / "skills" / "hotkernelpy"
    raise SystemExit(f"unknown skill target: {target!r} (use: pi, agents)")


def cmd_skill(args) -> int:
    if args.action == "path":
        # where would it be installed?
        target = _skill_target_dir(args.target) / "SKILL.md"
        print(str(target))
        return 0

    if args.action == "check":
        installed = _skill_target_dir(args.target) / "SKILL.md"
        if not installed.exists():
            print("not installed")
            return 1
        if installed.read_text(encoding="utf-8") == _bundled_skill_text():
            print(f"up to date: {installed}")
            return 0
        print(f"stale (installed differs from bundled): {installed}")
        return 1

    if args.action == "install":
        target_dir = _skill_target_dir(args.target)
        target_file = target_dir / "SKILL.md"
        target_dir.mkdir(parents=True, exist_ok=True)
        text = _bundled_skill_text()
        if args.symlink:
            try:
                if target_file.exists() or target_file.is_symlink():
                    target_file.unlink()
                # symlink from target -> bundled resource location
                bundled = resources.files("hotkernelpy").joinpath("skill/SKILL.md")
                # resolve to a real filesystem path
                src = Path(str(bundled))
                target_file.symlink_to(src)
                print(f"symlinked skill -> {target_file}")
                return 0
            except OSError as e:
                print(f"symlink failed ({e}); falling back to copy", file=sys.stderr)
        target_file.write_text(text, encoding="utf-8")
        print(f"installed skill: {target_file}")
        if args.target == "pi":
            print("restart pi (or run /skill:hotkernelpy) to load it")
        return 0

    # default: show status
    return cmd_skill(_SkillArgs(target=args.target, action="check"))


class _SkillArgs:
    def __init__(self, target, action):
        self.target = target
        self.action = action


# --------------------------------------------------------------------------
# arg parsing (stdlib argparse, no extra deps)
# --------------------------------------------------------------------------

def build_parser():
    import argparse
    p = argparse.ArgumentParser(
        prog="hotkernelpy",
        description="A persistent, agent-friendly Python kernel backed by a headless Jupyter server.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    def add_kernel(sp):
        sp.add_argument("-k", "--kernel", default=manager.DEFAULT_KERNEL,
                        help=f"named kernel to use (default: {manager.DEFAULT_KERNEL})")

    pe = sub.add_parser("exec", help="run Python in a persistent kernel")
    pe.add_argument("code", nargs="?", default=None,
                    help="code to run; if omitted, read from stdin (or --file)")
    pe.add_argument("--file", help="read code from this file instead")
    pe.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                    help="per-execution timeout in seconds (default 30)")
    pe.add_argument("--quiet", action="store_true",
                    help="suppress traceback on error")
    add_kernel(pe)
    pe.set_defaults(func=cmd_exec)

    pv = sub.add_parser("vars", help="list user-defined names in the kernel namespace")
    add_kernel(pv)
    pv.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    pv.set_defaults(func=cmd_vars)

    pr = sub.add_parser("restart", help="wipe a kernel's namespace (state is lost)")
    add_kernel(pr)
    pr.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    pr.set_defaults(func=cmd_restart)

    pk = sub.add_parser("kernels", help="list named kernels and their status")
    pk.set_defaults(func=cmd_kernels)

    ps = sub.add_parser("serve", help="start (or report) the managed jupyter server")
    ps.set_defaults(func=cmd_serve)

    pst = sub.add_parser("stop", help="shut down the server and all kernels")
    pst.set_defaults(func=cmd_stop)

    pstt = sub.add_parser("status", help="show server + kernel overview")
    pstt.set_defaults(func=cmd_status)

    psk = sub.add_parser("skill", help="install/inspect the bundled agent skill")
    psk.add_argument("action", nargs="?", default="check",
                     choices=["install", "check", "path"],
                     help="install (copy/symlink SKILL.md), check (vs bundled), "
                          "or print the install target path")
    psk.add_argument("--target", default="pi", choices=["pi", "agents"],
                     help="which harness skills dir to target")
    psk.add_argument("--symlink", action="store_true",
                     help="symlink the skill to the bundled file (auto-updates)")
    psk.set_defaults(func=cmd_skill)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())