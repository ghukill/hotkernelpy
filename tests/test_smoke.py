"""Smoke tests for hotkernelpy.

Unit tests run by default and need no running server. The integration test
starts a real managed Jupyter server + kernel and exercises state persistence
across separate process calls — it is opt-in via ``HKP_INTEGRATION=1`` so it
doesn't run in plain CI without a free port / jupyter installed.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from hotkernelpy import cli, config


# --------------------------------------------------------------------------
# config: on-disk state round-trips and isolates under XDG_CONFIG_HOME
# --------------------------------------------------------------------------

def test_config_uses_xdg_config_home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.config_dir() == tmp_path / "hotkernelpy"
    # round-trip kernels
    assert config.load_kernels() == {}
    config.save_kernels({"main": "kid-123"})
    assert config.load_kernels() == {"main": "kid-123"}
    # round-trip server
    assert config.load_server() == {}
    config.save_server({"port": 8899, "token": "tok"})
    s = config.load_server()
    assert s["port"] == 8899 and s["token"] == "tok"
    # server file should be locked down
    assert (config.server_file().stat().st_mode & 0o077) == 0


def test_gen_token_shape():
    t = config.gen_token()
    assert t.startswith("hkp-") and len(t) > len("hkp-") + 16


# --------------------------------------------------------------------------
# cli helpers
# --------------------------------------------------------------------------

def test_strip_ansi():
    assert cli._strip_ansi("\x1b[31mred\x1b[0m") == "red"
    assert cli._strip_ansi("plain") == "plain"


def test_read_code_explicit():
    assert cli._read_code("print('hi')") == "print('hi')"


# --------------------------------------------------------------------------
# integration: real exec across two processes (opt-in)
# --------------------------------------------------------------------------

@pytest.mark.skipif(
    os.environ.get("HKP_INTEGRATION") != "1",
    reason="set HKP_INTEGRATION=1 to start a real Jupyter server",
)
def test_state_persists_across_processes(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    exe = os.path.join(os.path.dirname(sys.executable), "hkp")

    def run(*args):
        return subprocess.run([exe, *args], capture_output=True, text=True)

    r1 = run("exec", "counter = 41; counter += 1; print('first', counter)")
    assert r1.returncode == 0, r1.stderr
    assert "first 42" in r1.stdout

    r2 = run("exec", "counter += 1; print('second', counter)")
    assert r2.returncode == 0, r2.stderr
    assert "second 43" in r2.stdout, r2.stdout

    rv = run("vars")
    assert "counter" in rv.stdout

    # timeout path -> exit 124
    rt = run("exec", "--timeout", "2", "import time; time.sleep(10)")
    assert rt.returncode == 124, rt.stderr

    # cleanup
    run("stop")