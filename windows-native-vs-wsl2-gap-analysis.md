# Native Windows vs WSL2 — Gap Analysis (Hermes Agent)

## Executive summary

Native Windows support in `hermes-agent` is **functionally broad but lightly tested**, while WSL2 is more battle-tested on Windows hosts.

Confirmed: only the dashboard `/chat` embedded terminal pane is explicitly WSL2-only due to POSIX PTY dependency.  
Likely high-risk gap: no Windows CI runner; most Windows logic is validated by Linux-side mocked tests.

---

## Feature parity table

Legend: ✅ supported  ◔ partial/caveat  ⚠ under-tested/risky  ❌ unsupported

| Feature / Component | Native Windows | WSL2 | Evidence |
|---|---|---|---|
| CLI/TUI core (`hermes`, `--tui`) | ✅ | ✅ | `scripts/install.ps1`, `hermes_cli/stdio.py`, `tests/tools/test_windows_native_support.py` |
| Dashboard core (sessions/jobs/metrics/config) | ✅ | ✅ | `hermes_cli/web_server.py` |
| Dashboard `/chat` embedded terminal | ❌ | ✅ | `hermes_cli/pty_bridge.py`, `hermes_cli/web_server.py:3284-3292` |
| Local terminal backend | ◔ | ✅ | `tools/environments/local.py` (Windows kill path only `proc.terminate()`) |
| Docker backend | ✅ | ✅ | `tools/environments/docker.py` |
| SSH/Modal/Daytona/Vercel/Singularity backends | ⚠ | ✅ | No clear Windows-specific integration coverage |
| Code execution tool | ◔ | ✅ | `tools/code_execution_tool.py` (Windows loopback TCP fallback vs AF_UNIX) |
| Gateway (Telegram/Discord/Slack/WhatsApp) | ✅/◔ | ✅ | Platform adapters include Windows shims; WhatsApp depends on Node bridge |
| Matrix gateway | ❌ | ✅ | `pyproject.toml` excludes matrix from `[all]` due `python-olm` build issues |
| Signal gateway | ⚠ | ✅ | `gateway/platforms/signal.py` requires external `signal-cli` daemon |
| Cron scheduler | ✅ | ✅ | `cron/scheduler.py` has `fcntl`/`msvcrt` lock branches |
| Browser tool (Playwright/Chromium) | ✅ | ✅ | `tools/browser_tool.py` Windows `.cmd` and process handling logic |
| MCP stdio/HTTP | ✅ | ✅ | `tools/mcp_tool.py` path resolution via `shutil.which` |
| Clipboard image paste | ✅ | ✅ | `hermes_cli/clipboard.py` Windows PowerShell path |
| Computer-use tool | ❌ | ❌ | macOS-only check in `tools/computer_use/tool.py` |
| Auto-start gateway at login | ✅ | ✅ | Windows `schtasks` path in `hermes_cli/gateway_windows.py`, WSL path via systemd |
| Windows CI runner | ❌ | n/a | workflows use `ubuntu-latest` only |

---

## Detailed gap list

### 1) Confirmed missing features

#### G1. Dashboard `/chat` terminal pane (POSIX PTY dependency)
- **Windows native:** ❌
- **WSL2:** ✅
- **Evidence:** `hermes_cli/pty_bridge.py` imports `fcntl`, `termios`, `ptyprocess`; `web_server.py` returns WSL guidance when PTY bridge unavailable.
- **Why:** Native Windows lacks this POSIX PTY stack; no ConPTY bridge implementation here.
- **Impact:** Dashboard chat pane unavailable natively; rest of dashboard works.
- **Mitigation:** Use WSL2 for `/chat`, or implement `pywinpty`/ConPTY bridge.
- **Priority:** **P1**

#### G2. Matrix gateway on native Windows
- **Windows native:** ❌
- **WSL2:** ✅
- **Evidence:** `pyproject.toml` notes matrix extra (`python-olm`) excluded from curated `[all]` due Windows build issues.
- **Impact:** Matrix not practically available in common Windows install path.
- **Mitigation:** Explicit docs + setup-time guard/error.
- **Priority:** **P2**

#### G3. Doctor command-install check skipped on Windows
- **Windows native:** ❌
- **WSL2:** ✅
- **Evidence:** `hermes_cli/doctor.py` command-install section is gated with `if sys.platform != "win32"`.
- **Impact:** PATH/shim install problems less discoverable.
- **Mitigation:** Add Windows-specific `hermes.cmd` + User PATH validation.
- **Priority:** **P2**

---

### 2) Partially supported / beta-risk features

#### P1. Local terminal interrupt/process cleanup semantics weaker on Windows
- **Windows native:** ◔
- **WSL2:** ✅
- **Evidence:** Windows branch in `tools/environments/local.py` uses `proc.terminate()`; POSIX branch does process-group kill.
- **Impact:** Child/orphan process risk on interrupt.
- **Mitigation:** Reuse `psutil` tree-kill strategy like `tools/process_registry.py`.
- **Priority:** **P1**

#### P2. Process registry PTY (`winpty`) path appears under-tested
- **Windows native:** ⚠
- **WSL2:** ✅
- **Evidence:** `tools/process_registry.py` uses `winpty` on Windows; POSIX-only tests are skipped on win32.
- **Impact:** Interactive background PTY regressions may go unnoticed.
- **Mitigation:** Add Windows-runner tests for `winpty` path.
- **Priority:** **P2**

#### P3. Code execution transport differs (TCP fallback)
- **Windows native:** ◔
- **WSL2:** ✅
- **Evidence:** `tools/code_execution_tool.py` uses loopback TCP on Windows.
- **Impact:** Slightly larger local attack surface than UDS.
- **Mitigation:** Strengthen auth/teardown checks and document transport difference.
- **Priority:** **P2**

#### P4. 32-bit Windows fallback to MinGit can disable bash-dependent features
- **Windows native:** ◔/❌ on x86 path
- **WSL2:** n/a
- **Evidence:** `scripts/install.ps1` notes MinGit fallback and bash-dependent feature limitations.
- **Impact:** Terminal/browser tooling may not work.
- **Mitigation:** Explicit unsupported warning at setup time.
- **Priority:** **P3**

---

### 3) Untested or under-tested areas

#### T1. No Windows CI runner
- **Evidence:** `.github/workflows/tests.yml` and `lint.yml` run on `ubuntu-latest`.
- **Impact:** Native Windows behavior is mostly mock-validated, not truly executed.
- **Mitigation:** Add `windows-latest` test and installer smoke jobs.
- **Priority:** **P0**

#### T2. Platform skips leave real Windows paths unexercised
- **Evidence:** Multiple `skipif(... win32 ...)` across PTY, doctor, shutdown forensics, process registry, browser supervisor, MCP OAuth mode bits, timezone socket tests.
- **Impact:** Hidden regressions.
- **Mitigation:** Replace/augment with Windows-specific tests where applicable.
- **Priority:** **P1**

---

### 4) Documentation gaps

#### D1. Top-level cross-platform messaging is partially stale
- **Evidence:** `CONTRIBUTING.md` early wording emphasizes macOS/Linux/WSL2 while deeper sections document native Windows footguns extensively.
- **Impact:** Mixed signals on native Windows maturity.
- **Mitigation:** Align top-level wording with current beta reality.
- **Priority:** **P3**

#### D2. Docs understate testing gap
- **Evidence:** `windows-native.md` and install docs call out beta and `/chat` PTY gap, but not absence of Windows CI runner.
- **Impact:** Users may assume stronger runtime validation than exists.
- **Mitigation:** Add explicit “Windows CI coverage status” note.
- **Priority:** **P2**

#### D3. Matrix exclusion not obvious in Windows docs
- **Evidence:** Gap appears in dependency policy and install comments, not prominently in Windows user docs.
- **Impact:** Confusing runtime/setup failures for Matrix users.
- **Mitigation:** Add “known platform exclusions” section in Windows docs.
- **Priority:** **P2**

---

### 5) Installer/setup gaps

#### I1. No mandatory post-install smoke validation in install.ps1
- **Evidence:** No enforced `hermes --version`/`doctor` sanity gate before completion.
- **Impact:** Broken installs can appear successful.
- **Mitigation:** Add final smoke checks and fail with actionable output.
- **Priority:** **P2**

#### I2. Messaging SDK auto-install behavior can miss late `.env` token setup
- **Evidence:** `install.ps1` conditions package installs on token presence during install phase.
- **Impact:** Users enabling platforms later may hit missing deps unexpectedly.
- **Mitigation:** Re-check/install in setup flow or emit clear follow-up instruction.
- **Priority:** **P3**

---

### 6) Runtime compatibility risks

#### R1. UTF-8 console shim is best-effort and can silently degrade
- **Evidence:** `hermes_cli/stdio.py` silently ignores code-page flip failures.
- **Impact:** Encoding anomalies under certain hosts/redirected contexts.
- **Mitigation:** Add diagnostic logging/warnings in doctor.
- **Priority:** **P3**

#### R2. `HERMES_DISABLE_WINDOWS_UTF8` can accidentally persist
- **Evidence:** Opt-out env var short-circuits UTF-8 setup.
- **Impact:** Unexpected cp1252 behavior with poor discoverability.
- **Mitigation:** `hermes doctor` warning when var is set.
- **Priority:** **P3**

#### R3. Some MCP command fallback paths are POSIX-biased
- **Evidence:** `tools/mcp_tool.py` fallback includes `~/.local/bin`; Windows-specific local Node fallback is less explicit.
- **Impact:** Edge-case command resolution failures.
- **Mitigation:** Add `%LOCALAPPDATA%`-aware fallback candidates.
- **Priority:** **P3**

---

## Test coverage gaps (summary)

- No first-party Windows CI runner.
- Heavy reliance on Linux-side mocked win32 tests.
- POSIX-skipped tests leave native Windows critical paths unexecuted:
  - PTY/terminal behavior
  - gateway install lifecycle (`schtasks`/Startup fallback)
  - process cleanup/interrupt semantics
  - installer end-to-end behavior

---

## Recommended roadmap to reach WSL2 parity

### Phase 1 (P0/P1): Visibility and guardrails
1. Add `windows-latest` CI job for high-signal tests.
2. Add Windows installer smoke test (`install.ps1`, then `hermes --version`).
3. Add Windows gateway install/start/status/stop/uninstall CI smoke.

### Phase 2 (P1/P2): Functional parity
4. Improve Windows process-tree termination in local terminal backend.
5. Implement ConPTY/`pywinpty` dashboard PTY bridge.
6. Add Windows command-install checks in `hermes doctor`.
7. Surface Matrix/Signal platform limitations clearly in setup/docs.

### Phase 3 (P2/P3): Hardening
8. Expand Windows-native tests for process registry PTY and browser daemon lifecycle.
9. Add doctor warnings for UTF-8 opt-out and known shell/path pitfalls.
10. Tighten MCP command fallback paths for Windows local install layout.

---

## Minimal PR plan (file-level changes)

1. **CI parity PR**
   - `/home/runner/work/hermes-agent/hermes-agent/.github/workflows/tests.yml`
   - Add `windows-latest` test + installer smoke jobs.

2. **Terminal cleanup PR**
   - `/home/runner/work/hermes-agent/hermes-agent/tools/environments/local.py`
   - `/home/runner/work/hermes-agent/hermes-agent/tests/tools/test_local_env_windows_msys.py`

3. **Dashboard PTY parity PR**
   - Add `/home/runner/work/hermes-agent/hermes-agent/hermes_cli/conpty_bridge.py`
   - Update `/home/runner/work/hermes-agent/hermes-agent/hermes_cli/web_server.py`
   - Update `/home/runner/work/hermes-agent/hermes-agent/web/src/pages/ChatPage.tsx`
   - Update docs in `/home/runner/work/hermes-agent/hermes-agent/website/docs/user-guide/windows-native.md`

4. **Doctor/docs PR**
   - `/home/runner/work/hermes-agent/hermes-agent/hermes_cli/doctor.py`
   - `/home/runner/work/hermes-agent/hermes-agent/website/docs/getting-started/installation.md`
   - `/home/runner/work/hermes-agent/hermes-agent/website/docs/user-guide/windows-native.md`
   - `/home/runner/work/hermes-agent/hermes-agent/CONTRIBUTING.md`

---

## Suggested new tests

- `/home/runner/work/hermes-agent/hermes-agent/tests/tools/test_local_env_kill_windows.py`
- `/home/runner/work/hermes-agent/hermes-agent/tests/tools/test_process_registry_winpty.py`
- `/home/runner/work/hermes-agent/hermes-agent/tests/hermes_cli/test_gateway_windows_install.py`
- `/home/runner/work/hermes-agent/hermes-agent/tests/hermes_cli/test_doctor_windows_command_install.py`
- `/home/runner/work/hermes-agent/hermes-agent/tests/hermes_cli/test_pty_bridge_windows.py`
- `/home/runner/work/hermes-agent/hermes-agent/tests/installer/test_install_ps1_smoke.py`
- `/home/runner/work/hermes-agent/hermes-agent/tests/cron/test_scheduler_lock_windows.py`

---

## Validation commands

### Native Windows (PowerShell)
- `irm https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.ps1 | iex`
- `hermes doctor`
- `hermes setup`
- `hermes chat -q "hello"`
- `hermes gateway install; hermes gateway status; hermes gateway stop; hermes gateway uninstall`
- `hermes dashboard --open` (expect `/chat` pane warning until ConPTY bridge exists)

### WSL2 (bash)
- `curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash`
- `hermes doctor`
- `hermes setup`
- `hermes chat -q "hello"`
- `hermes gateway install; hermes gateway status; hermes gateway stop; hermes gateway uninstall`
- `hermes dashboard --open` (expect working `/chat` embedded terminal)

---

## Needs verification

- End-to-end Windows behavior of background process watcher notifications.
- All `add_signal_handler` call sites wrapped for Windows `NotImplementedError`.
- Code-execution TCP endpoint teardown and isolation on Windows.
- `winpty` PTY interaction path reliability under real Windows terminals.
