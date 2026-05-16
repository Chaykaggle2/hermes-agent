"""Behavioral tests for ``LocalEnvironment._kill_process_windows``.

These tests exercise the Windows tree-kill code path added to close the
gap described in the gap analysis (P1 — "Local terminal interrupt /
process cleanup semantics weaker on Windows"). They run on Linux CI by
flipping ``_IS_WINDOWS`` and injecting a fake ``psutil`` module — the
real ``psutil`` is also installed but the fake gives us deterministic
control over the process tree and lets us prove ``children(recursive=True)``
is consulted (instead of the old "terminate parent only" path).

The POSIX-side ``_kill_process`` is unaffected by these tests; its
behavior is covered by ``test_local_interrupt_cleanup.py``.
"""

from __future__ import annotations

import subprocess
import sys
import types
from types import SimpleNamespace

import pytest

from tools.environments import local as local_mod
from tools.environments.local import LocalEnvironment


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _FakeProc:
    def __init__(self, pid: int = 12345):
        self.pid = pid
        self.terminate_calls = 0
        self.kill_calls = 0

    def terminate(self):
        self.terminate_calls += 1

    def kill(self):
        self.kill_calls += 1

    def poll(self):
        return None


class _FakePsutilProcess:
    """Minimal psutil.Process stand-in.

    Records every method invocation so tests can assert the tree-kill
    sequence (children → wait → kill survivors → parent terminate →
    parent kill).
    """

    NoSuchProcess = type("NoSuchProcess", (Exception,), {})
    AccessDenied = type("AccessDenied", (Exception,), {})
    TimeoutExpired = type("TimeoutExpired", (Exception,), {})

    def __init__(self, pid, children=None, dies_on_terminate=True,
                 raise_on_init=None):
        if raise_on_init is not None:
            raise raise_on_init
        self.pid = pid
        self._children = children or []
        self._dies_on_terminate = dies_on_terminate
        self.terminate_calls = 0
        self.kill_calls = 0
        self.wait_calls = 0
        self.alive = True

    def children(self, recursive=False):
        assert recursive is True, "_kill_process_windows must walk the full tree"
        return list(self._children)

    def terminate(self):
        self.terminate_calls += 1
        if self._dies_on_terminate:
            self.alive = False

    def kill(self):
        self.kill_calls += 1
        self.alive = False

    def wait(self, timeout=None):
        self.wait_calls += 1
        if self.alive:
            raise _FakePsutilProcess.TimeoutExpired("still alive")
        return 0


def _install_fake_psutil(monkeypatch, *, parent, children=None, wait_alive=None):
    """Install a fake ``psutil`` module into ``sys.modules``.

    ``parent`` is the ``_FakePsutilProcess`` instance the fake ``psutil.Process``
    constructor should return. ``wait_alive`` is the list of children that
    ``wait_procs`` should report as still alive (``None`` → all dead).
    """
    children = children or []
    wait_alive = wait_alive if wait_alive is not None else []

    def _process_ctor(pid):
        # Default: the tests pass parent.pid; mismatches raise NoSuchProcess
        if pid == parent.pid:
            return parent
        raise _FakePsutilProcess.NoSuchProcess(pid)

    def _wait_procs(procs, timeout=None):
        gone = [p for p in procs if p not in wait_alive]
        alive = [p for p in procs if p in wait_alive]
        return gone, alive

    fake = types.ModuleType("psutil")
    fake.Process = _process_ctor
    fake.NoSuchProcess = _FakePsutilProcess.NoSuchProcess
    fake.AccessDenied = _FakePsutilProcess.AccessDenied
    fake.TimeoutExpired = _FakePsutilProcess.TimeoutExpired
    fake.wait_procs = _wait_procs

    monkeypatch.setitem(sys.modules, "psutil", fake)
    return fake


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestWindowsKillProcessTree:
    """The Windows ``_kill_process`` branch must walk the child tree."""

    def test_terminates_children_recursively_then_parent(self, monkeypatch):
        proc = _FakeProc(pid=1000)
        c1 = _FakePsutilProcess(pid=1001)
        c2 = _FakePsutilProcess(pid=1002)
        parent = _FakePsutilProcess(pid=1000, children=[c1, c2])
        _install_fake_psutil(monkeypatch, parent=parent)

        monkeypatch.setattr(local_mod, "_IS_WINDOWS", True)
        env = object.__new__(LocalEnvironment)
        env._kill_process(proc)

        # Both descendants got TerminateProcess
        assert c1.terminate_calls == 1
        assert c2.terminate_calls == 1
        # The parent wrapper itself got terminated
        assert parent.terminate_calls == 1
        # No one needed the hard kill because everyone died politely
        assert c1.kill_calls == 0
        assert c2.kill_calls == 0
        assert parent.kill_calls == 0
        # The original ``proc.terminate()`` must NOT have been called —
        # the tree-kill replaces it.
        assert proc.terminate_calls == 0

    def test_kills_survivors_of_polite_terminate(self, monkeypatch):
        proc = _FakeProc(pid=2000)
        # c1 dies politely, c2 ignores TerminateProcess (simulates a
        # well-behaved console app vs. one that traps the signal).
        c1 = _FakePsutilProcess(pid=2001, dies_on_terminate=True)
        c2 = _FakePsutilProcess(pid=2002, dies_on_terminate=False)
        parent = _FakePsutilProcess(pid=2000, children=[c1, c2])
        _install_fake_psutil(monkeypatch, parent=parent, wait_alive=[c2])

        monkeypatch.setattr(local_mod, "_IS_WINDOWS", True)
        env = object.__new__(LocalEnvironment)
        env._kill_process(proc)

        assert c2.kill_calls == 1, "Survivor of TerminateProcess must be hard-killed"
        assert c1.kill_calls == 0, "Polite-exiting child must not be hard-killed"

    def test_hard_kills_parent_if_terminate_times_out(self, monkeypatch):
        proc = _FakeProc(pid=3000)
        parent = _FakePsutilProcess(pid=3000, children=[], dies_on_terminate=False)
        _install_fake_psutil(monkeypatch, parent=parent)

        monkeypatch.setattr(local_mod, "_IS_WINDOWS", True)
        env = object.__new__(LocalEnvironment)
        env._kill_process(proc)

        # parent.terminate() was called once, parent.wait() raised
        # TimeoutExpired, so parent.kill() was the follow-up.
        assert parent.terminate_calls == 1
        assert parent.kill_calls == 1

    def test_parent_already_gone_is_silent(self, monkeypatch):
        """Race: the wrapper exits between subprocess.Popen and kill."""
        proc = _FakeProc(pid=4000)

        # psutil.Process(pid) raises NoSuchProcess for an exited wrapper.
        fake = types.ModuleType("psutil")
        def _ctor(_pid):
            raise _FakePsutilProcess.NoSuchProcess(_pid)
        fake.Process = _ctor
        fake.NoSuchProcess = _FakePsutilProcess.NoSuchProcess
        fake.AccessDenied = _FakePsutilProcess.AccessDenied
        fake.TimeoutExpired = _FakePsutilProcess.TimeoutExpired
        fake.wait_procs = lambda procs, timeout=None: (procs, [])
        monkeypatch.setitem(sys.modules, "psutil", fake)

        monkeypatch.setattr(local_mod, "_IS_WINDOWS", True)
        env = object.__new__(LocalEnvironment)
        env._kill_process(proc)  # must not raise

        # Nothing to do — the wrapper was already gone before we got here.
        assert proc.terminate_calls == 0
        assert proc.kill_calls == 0


class TestWindowsKillProcessFallback:
    """When psutil is unavailable, fall back to taskkill /T /F /PID."""

    def test_taskkill_used_when_psutil_missing(self, monkeypatch):
        proc = _FakeProc(pid=5000)

        # Force the ``import psutil`` line inside _kill_process_windows to fail.
        real_import = __import__

        def _fake_import(name, *a, **kw):
            if name == "psutil":
                raise ImportError("simulated missing psutil")
            return real_import(name, *a, **kw)

        monkeypatch.setattr("builtins.__import__", _fake_import)

        run_calls = []

        def _fake_run(cmd, **kwargs):
            run_calls.append((cmd, kwargs))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        monkeypatch.setattr(local_mod.subprocess, "run", _fake_run)
        monkeypatch.setattr(local_mod, "_IS_WINDOWS", True)

        env = object.__new__(LocalEnvironment)
        env._kill_process(proc)

        assert len(run_calls) == 1
        cmd, kwargs = run_calls[0]
        assert cmd[0] == "taskkill"
        assert "/T" in cmd
        assert "/F" in cmd
        assert "/PID" in cmd
        assert str(proc.pid) in cmd
        # Hard fallback should never reach the legacy proc.terminate().
        assert proc.terminate_calls == 0

    def test_taskkill_failure_falls_back_to_proc_terminate(self, monkeypatch):
        """If even taskkill blows up, we must not leave the wrapper running."""
        proc = _FakeProc(pid=6000)

        real_import = __import__

        def _fake_import(name, *a, **kw):
            if name == "psutil":
                raise ImportError("simulated missing psutil")
            return real_import(name, *a, **kw)

        monkeypatch.setattr("builtins.__import__", _fake_import)

        def _fake_run(*a, **kw):
            raise OSError("taskkill unavailable")

        monkeypatch.setattr(local_mod.subprocess, "run", _fake_run)
        monkeypatch.setattr(local_mod, "_IS_WINDOWS", True)

        env = object.__new__(LocalEnvironment)
        env._kill_process(proc)

        # Worst-case fallback === old behavior, so we're at least no worse off.
        assert proc.terminate_calls == 1


class TestPosixUnchanged:
    """Sanity: changing the Windows branch must not have moved the POSIX path."""

    def test_posix_branch_still_uses_killpg(self, monkeypatch):
        # Force _IS_WINDOWS False even on a Windows test host, and confirm
        # _kill_process never touches _kill_process_windows.
        monkeypatch.setattr(local_mod, "_IS_WINDOWS", False)

        proc = _FakeProc(pid=7000)
        proc.wait = lambda timeout=None: 0  # noqa: E731

        # Make sure if Windows path is wrongly entered we'd notice.
        def _explode(self, _proc):
            raise AssertionError("Windows kill called on POSIX branch")

        monkeypatch.setattr(LocalEnvironment, "_kill_process_windows", _explode)

        killpg_calls = []

        def _fake_killpg(pgid, sig):
            killpg_calls.append((pgid, sig))
            if sig == 0:
                raise ProcessLookupError

        monkeypatch.setattr(local_mod.os, "getpgid", lambda pid: 7000)
        monkeypatch.setattr(local_mod.os, "killpg", _fake_killpg)

        env = object.__new__(LocalEnvironment)
        env._kill_process(proc)  # must not raise

        # SIGTERM was sent to the process group via killpg.
        assert killpg_calls, "Expected POSIX branch to call os.killpg"  # windows-footgun: ok — POSIX-branch assertion
        # Sentinel: first call carries SIGTERM, not 0.
        import signal as _signal
        assert killpg_calls[0][1] == _signal.SIGTERM
