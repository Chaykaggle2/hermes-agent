"""Tests for the Windows-native diagnostics block in ``hermes doctor``.

These exercise ``_check_windows_native_environment`` directly so the
checks run on Linux CI (the function takes UI callbacks as parameters,
which the tests replace with list-collectors). Real native-Windows
behavior is additionally exercised via the ``test-windows`` CI job in
``.github/workflows/tests.yml``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import hermes_cli.doctor as doctor_mod


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _Collector:
    """Capture every check_ok / check_warn / check_fail / check_info call.

    Lets tests assert on the *kind* and *content* of each diagnostic
    without parsing the colored stdout block.
    """

    def __init__(self):
        self.ok = []
        self.warn = []
        self.fail = []
        self.info = []
        self.issues = []
        self.manual_issues = []

    def make_callbacks(self):
        return dict(
            check_ok=lambda text, detail="": self.ok.append((text, detail)),
            check_warn=lambda text, detail="": self.warn.append((text, detail)),
            check_fail=lambda text, detail="": self.fail.append((text, detail)),
            check_info=lambda text: self.info.append(text),
            issues=self.issues,
            manual_issues=self.manual_issues,
        )

    def all_text(self) -> str:
        parts = []
        for bucket in (self.ok, self.warn, self.fail):
            parts.extend(f"{t} {d}" for t, d in bucket)
        parts.extend(self.info)
        parts.extend(self.issues)
        parts.extend(self.manual_issues)
        return "\n".join(parts)


def _windows_env(monkeypatch, tmp_path, *, with_shim=True, with_bash=True,
                 on_path=True, utf8_optout=False, custom_bash=None):
    """Build a fake Windows environment under ``tmp_path``.

    Returns the simulated LOCALAPPDATA path so individual tests can
    inspect / mutate it further.
    """
    local_appdata = tmp_path / "AppData" / "Local"
    local_appdata.mkdir(parents=True)

    hermes_bin = local_appdata / "hermes" / "bin"
    hermes_bin.mkdir(parents=True)
    if with_shim:
        (hermes_bin / "hermes.cmd").write_text("@echo off\necho fake\n")

    git_bin = local_appdata / "hermes" / "git" / "bin"
    git_bin.mkdir(parents=True)
    if with_bash:
        (git_bin / "bash.exe").write_text("fake-bash")

    monkeypatch.setenv("LOCALAPPDATA", str(local_appdata))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "ProgramFiles"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "ProgramFilesX86"))

    path_entries = []
    if on_path:
        path_entries.append(str(hermes_bin))
    # Always include a stand-in for system32 so PATH isn't empty.
    monkeypatch.setenv("PATH", os.pathsep.join(path_entries + [str(tmp_path)]))

    if utf8_optout:
        monkeypatch.setenv("HERMES_DISABLE_WINDOWS_UTF8", "1")
    else:
        monkeypatch.delenv("HERMES_DISABLE_WINDOWS_UTF8", raising=False)

    if custom_bash is None:
        monkeypatch.delenv("HERMES_GIT_BASH_PATH", raising=False)
    else:
        monkeypatch.setenv("HERMES_GIT_BASH_PATH", str(custom_bash))

    # ``_safe_which`` is used by the diagnostic for npx / agent-browser /
    # bash discovery. Make it deterministic so the test doesn't depend on
    # whatever the host system happens to have installed.
    fake_path_table = {}

    def _fake_which(cmd):
        return fake_path_table.get(cmd)

    monkeypatch.setattr(doctor_mod, "_safe_which", _fake_which)
    return local_appdata, fake_path_table


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestWindowsShimDetection:
    def test_shim_present_and_on_path_passes(self, monkeypatch, tmp_path):
        local_appdata, fake_which = _windows_env(monkeypatch, tmp_path)
        fake_which["npx"] = str(local_appdata / "Microsoft" / "Node" / "npx.cmd")

        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        text = c.all_text()
        assert "hermes.cmd shim present" in text
        assert any("is on PATH" in t for t, _ in c.ok)
        assert not any("hermes.cmd shim not found" in t for t, _ in c.warn)

    def test_missing_shim_warns_and_records_manual_issue(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path, with_shim=False)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("hermes.cmd shim not found" in t for t, _ in c.warn)
        assert any("install.ps1" in item for item in c.manual_issues)

    def test_shim_present_but_off_path_warns(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path, on_path=False)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        # Shim is OK, but PATH lookup must warn the user to reopen PowerShell.
        assert any("hermes.cmd shim present" in t for t, _ in c.ok)
        assert any("not on this shell's PATH" in t for t, _ in c.warn)
        assert any("new PowerShell" in item for item in c.manual_issues)

    def test_missing_localappdata_skips_gracefully(self, monkeypatch):
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("LOCALAPPDATA not set" in t for t, _ in c.warn)
        # Must not raise, must not blanket-fail.
        assert c.fail == []


class TestGitBashDiscovery:
    def test_finds_portable_git_bash(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("Git Bash discovered" in t for t, _ in c.ok)
        # When discovery succeeds we hint about HERMES_GIT_BASH_PATH.
        assert any("HERMES_GIT_BASH_PATH" in t for t in c.info)

    def test_custom_bash_path_valid(self, monkeypatch, tmp_path):
        custom = tmp_path / "custom" / "bash.exe"
        custom.parent.mkdir()
        custom.write_text("custom-bash")
        _windows_env(monkeypatch, tmp_path, custom_bash=custom)

        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("HERMES_GIT_BASH_PATH" in t and str(custom) in t
                   for t, _ in c.ok)

    def test_custom_bash_path_missing_fails(self, monkeypatch, tmp_path):
        missing = tmp_path / "does" / "not" / "exist" / "bash.exe"
        _windows_env(monkeypatch, tmp_path, custom_bash=missing)

        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("HERMES_GIT_BASH_PATH set but file does not exist" in t
                   for t, _ in c.fail)
        assert any("HERMES_GIT_BASH_PATH" in item for item in c.issues)

    def test_no_bash_at_all_fails_with_install_hint(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path, with_bash=False)

        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("Git Bash not found" in t for t, _ in c.fail)
        assert any("git-scm.com" in d for _, d in c.fail)
        assert any("Git for Windows" in item for item in c.issues)


class TestUtf8OptoutWarning:
    def test_optout_set_warns(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path, utf8_optout=True)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("HERMES_DISABLE_WINDOWS_UTF8 is set" in t for t, _ in c.warn)
        assert any("Unset HERMES_DISABLE_WINDOWS_UTF8" in item
                   for item in c.manual_issues)

    def test_optout_not_set_passes(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path, utf8_optout=False)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("UTF-8 console shim enabled" in t for t, _ in c.ok)


class TestBrowserCmdResolution:
    def test_npx_resolves_to_cmd(self, monkeypatch, tmp_path):
        local_appdata, fake_which = _windows_env(monkeypatch, tmp_path)
        fake_which["npx"] = str(tmp_path / "node" / "npx.cmd")
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("npx resolves to npx.cmd" in t for t, _ in c.ok)

    def test_npx_missing_warns(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path)  # no npx in fake_which
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("npx not on PATH" in t for t, _ in c.warn)

    def test_agent_browser_missing_is_info_only(self, monkeypatch, tmp_path):
        """agent-browser absence is a soft warning — Telegram-only users
        don't need it, so doctor should hint, not nag."""
        _windows_env(monkeypatch, tmp_path)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        # Must NOT appear in the .fail bucket (would scare innocent users)
        assert not any("agent-browser" in t for t, _ in c.fail)
        # MUST appear as info, not as a hard warn.
        assert any("agent-browser" in t for t in c.info)

    def test_extensionless_resolution_warns(self, monkeypatch, tmp_path):
        """If shutil.which returns an extensionless shebang script (e.g.
        because some PATH entry shadowed the .cmd), the user must be
        warned — CreateProcessW cannot execute it on Windows."""
        local_appdata, fake_which = _windows_env(monkeypatch, tmp_path)
        fake_which["npx"] = str(tmp_path / "node" / "npx")  # no extension
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        assert any("extensionless path" in t for t, _ in c.warn)
        assert any("CreateProcessW" in d for _, d in c.warn)


class TestDashboardChatLimitation:
    def test_chat_pty_limitation_surfaced(self, monkeypatch, tmp_path):
        _windows_env(monkeypatch, tmp_path)
        c = _Collector()
        doctor_mod._check_windows_native_environment(**c.make_callbacks())

        chat_msgs = [t for t in c.info if "Dashboard /chat" in t]
        assert len(chat_msgs) == 1, (
            f"Expected exactly one dashboard /chat limitation note, got {len(chat_msgs)}"
        )
        assert "not available on native Windows" in chat_msgs[0]
        assert "WSL2" in chat_msgs[0]


class TestGuardedAtRunDoctor:
    """The Windows diagnostics block must NOT execute on POSIX hosts.

    The ``if sys.platform == "win32":`` guard in ``run_doctor`` is the
    only thing that keeps Linux users from seeing a confusing "Windows
    Native Environment" panel. This test simply asserts the guard is
    still present in the source — if it ever gets removed by accident,
    this fails loudly.
    """

    def test_guard_present_in_source(self):
        src = Path(doctor_mod.__file__).read_text(encoding="utf-8")
        # The actual guard wrapping the call.
        assert 'if sys.platform == "win32":' in src
        assert "_check_windows_native_environment(" in src
