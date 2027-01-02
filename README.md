<div align="center">

<img src="assets/madrigal-logo.png" alt="Madrigal" width="84" height="84" />

# Madrigal

**Local-first AI engineering studio for Windows, Web, and CLI.**

Multi-provider coding agent with multi-topology Swarm orchestration, automated code-review gates, interactive shell sessions, differential stress testing, lazy LSP & MCP integration, live browser diagnostics, and low-memory desktop performance.

[![Release](https://img.shields.io/github/v/release/Tony1254-CS/Madrigal?style=flat-square&color=2563eb)](https://github.com/Tony1254-CS/Madrigal/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Tony1254-CS/Madrigal/total?style=flat-square&color=4f46e5)](https://github.com/Tony1254-CS/Madrigal/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20%7C%20Python%203.10%2B-18181b?style=flat-square)](#installation)
[![Secrets](https://img.shields.io/badge/secrets-Windows%20DPAPI-16a34a?style=flat-square)](#security-model)

[Download v1.2.0](https://github.com/Tony1254-CS/Madrigal/releases/tag/v1.2.0) · [Features](#features) · [Quick Start](#quick-start) · [CLI Mode](#cli-mode) · [Architecture](#architecture) · [Security](#security-model)

</div>

---

<div align="center">
  <img src="assets/madrigal-home.png" alt="Madrigal Workspace" width="92%" />
</div>

<details>
<summary><strong>More Interface Previews</strong></summary>
<br />
<table>
  <tr>
    <td align="center"><img src="assets/madrigal-popover.png" alt="Model & Swarm Controls" width="100%" /><br /><sub>Model, Effort, Swarm & Preset Popover</sub></td>
    <td align="center"><img src="assets/madrigal-plus-menu.png" alt="Context Menu" width="100%" /><br /><sub>Workspace Context & Attachments</sub></td>
    <td align="center"><img src="assets/madrigal-settings.png" alt="Settings & Providers" width="100%" /><br /><sub>Multi-Provider Settings & Security</sub></td>
  </tr>
</table>
</details>

---

## Overview

Madrigal runs locally with zero telemetry and connects to **Gemini, DeepSeek, OpenRouter, OpenAI, Groq, Together AI, Ollama, or any OpenAI-compatible endpoint** from a single interface. It ships as a native Windows desktop app (`Madrigal.exe`), a localhost web UI, and a headless CLI (`madrigal_cli.py`).

### Features

- **Precision Code Navigation & Editing**
  - AST/symbol `repo_map`, cross-file `find_references`, and lazy JSON-RPC 2.0 `lsp_query` (`pyright-langserver`, `typescript-language-server`, `gopls`, `rust-analyzer`, with automatic AST fallback).
  - Multi-hunk whitespace/indent-tolerant `edit_file` (with closest-line mismatch recovery hints), unified `apply_patch`, automatic file checkpoints (`/undo`, `/diff`), and isolated workspace forks / git worktree subagents.
- **Automated Verification & Security Auditing**
  - Post-edit diagnostics across Python (`py_compile`, `ruff`, `mypy`), TypeScript (`tsc --noEmit`), JS/HTML (`node --check`), JSON, Rust (`cargo check`), and Go (`go vet`).
  - Built-in static audit hints for common security and reliability defects (`eval`/`exec`, f-string SQL queries, unsafe YAML loads, subprocess pipe deadlocks, missing HTML favicons).
  - **Auto-Critic Verification Gate** in `goal_mode`: runs a clean-context independent Staff Reviewer (`review_changes`) over session diffs before completion and triggers an automated repair pass on Critical/High findings.
  - **`stress_test` differential fuzzer**: pipes a random test generator into a brute-force oracle vs. optimized solution (up to 1,000 iterations), stopping on the first mismatch or timeout with the exact counterexample.
- **Multi-Topology Swarm Orchestration**
  - **Standard Swarm:** `Architect → Builder → Critic → Synthesizer` with session memory, auto-skill routing, and repeat-failure protection.
  - **Council Mode (`/council`):** Auto-activates on system design, RFC, and architecture trade-off prompts; runs three opposing experts in parallel (*Principal Architect*, *Red-Team Skeptic*, *Product & Judge Strategist*) and merges a decision matrix, Mermaid architecture, and execution plan.
  - **Parallel Build Mode (`/parallel`):** Splits work into disjoint Core and UI/Test builder tracks before Critic audit and synthesis.
- **Interactive Shell, Live Browser & Persistent Memory**
  - **`shell_session`**: Persistent interactive shell/REPL/debugger sessions (`powershell`, `bash`, `wsl`, `python -i`, `gdb`) with bounded buffers and full process-tree cleanup on exit.
  - **Live Browser**: 60fps localhost iframe preview + Playwright automation with automatic `console.error`, uncaught JS `pageerror`, and `HTTP >= 400` network diagnostic reporting.
  - **Project Memory (`project_memory`)**: Reads and updates `<workdir>/.madrigal/memory.md` and automatically loads project instructions (`MADRIGAL.md`, `AGENTS.md`, `CLAUDE.md`) across sessions.
- **Low-Memory & Responsive Runtime (4 GB / 8 GB / 16 GB+)**
  - Lightweight Python backend (~26–55 MB RSS at idle/active) with delta UI polling (avoids full session reloads during streaming) and CSS `content-visibility: auto`.
  - Automatic RAM detection (`<= 8 GB`) applies bounded WebView2 memory limits, `NODE_OPTIONS=--max-old-space-size=512` for child builds, Eco-Mode CSS, and automatic Playwright Chromium idle shutdown.

---

## Installation

### Windows Desktop App (`v1.2.0`)

Download from [GitHub Releases](https://github.com/Tony1254-CS/Madrigal/releases/tag/v1.2.0):

| Artifact | Size | Description |
| --- | --- | --- |
| **[`Madrigal-Setup.exe`](https://github.com/Tony1254-CS/Madrigal/releases/download/v1.2.0/Madrigal-Setup.exe)** | `52.8 MB` | Windows 10/11 installer (per-user, no admin required, optional desktop shortcut). |
| **[`Madrigal-Windows-Portable.zip`](https://github.com/Tony1254-CS/Madrigal/releases/download/v1.2.0/Madrigal-Windows-Portable.zip)** | `75.3 MB` | Portable archive — extract anywhere and run `Madrigal.exe`. |

> **Windows SmartScreen:** Releases are currently unsigned. On first launch, choose **More info → Run anyway** if prompted.

### Run from Source

Requires **Python 3.10+**.

```bash
git clone https://github.com/Tony1254-CS/Madrigal.git
cd Madrigal
pip install -r requirements.txt
python app.py
```

Madrigal binds exclusively to `http://127.0.0.1:8765`, generates a per-launch 256-bit auth token, exchanges it into an `HttpOnly; SameSite=Strict` cookie, and opens the UI.

---

## Quick Start

### Desktop & Web UI

1. Launch **Madrigal** (`Madrigal.exe` or `python app.py`).
2. Open **Settings → Providers** and configure your preferred provider (Gemini, DeepSeek, OpenRouter, OpenAI, Groq, Together, Ollama, or local endpoint).
3. Select a workspace folder below the composer.
4. Use the **`Default ▾`** menu to choose a model, reasoning effort, Swarm mode, or preset.
5. Use **`/`** commands (`/model`, `/compact`, `/diff`, `/undo`, `/git`, `/goal`, `/skill`, `/mcp`, `/export`) and **`@`** mentions (`@file`, `@git`).
   - In Swarm mode, prefix prompts with **`/council`** for 3-expert architecture/design debates or **`/parallel`** for dual-track builds.

### Built-In Agent Presets

| Preset | Designed For |
| --- | --- |
| **Orchestrator** | Complex multi-file projects, planning, and parallel tool execution |
| **Principal Engineer** | Root-cause debugging, minimal diffs, and strict invariant verification |
| **Web Beast** | Production full-stack, responsive, and 3D WebGL/Three.js applications |
| **Local Beast** | High-discipline execution tuned for local and open-weights models |
| **Fast Coder** | Low-latency targeted edits and narrow verification checks |
| **CTF & Security Auditor** | Authorized security audits, binary/crypto labs, and reproducible PoCs |
| **CP & Algorithm Solver** | Optimal complexity derivations with automated `stress_test` fuzzing |
| **System Architect & Brainstorm** | Capacity math, Mermaid architecture diagrams, failure analysis, and RFCs |

---

## CLI Mode

Run Madrigal directly in any terminal without launching the desktop UI:

```bash
# Interactive REPL in the current directory
python madrigal_cli.py

# Single-shot headless execution
python madrigal_cli.py -p "diagnose and fix the failing test suite"

# Read-only Plan Mode (blocks all file writes and shell execution)
python madrigal_cli.py --mode plan -p "plan the database migration"

# Per-run model override (does not modify config.json)
python madrigal_cli.py --model deepseek-reasoner -p "audit auth/tokens.py"
```

On Windows, add `windows_app\` to your `PATH` to invoke `madrigal` from any folder via `madrigal.bat`.

**REPL commands:** `/plan`, `/build`, `/mode`, `/model`, `/diff`, `/undo`, `/git`, `/think`, `/clear`, `/help`, `/exit`.

---

## Architecture

```mermaid
flowchart LR
    UI["WebView2 / Browser UI (ui.html)"] --> HTTP["ExclusiveHTTPServer (127.0.0.1 + Token Auth)"]
    CLI["CLI Harness (madrigal_cli.py)"] --> CORE["Core Agent Engine (app.py)"]
    HTTP --> CORE
    CORE --> TOOLS["Workspace Tools (repo_map, edit, patch, stress_test, shell_session)"]
    CORE --> LSP["LSPBridge (JSON-RPC 2.0 + AST Fallback)"]
    CORE --> MCP["Lazy MCP Manager (on-demand schemas)"]
    CORE --> BR["LiveBrowser (60fps iframe / Playwright + Diagnostics)"]
    CORE --> LLM["Multi-Provider Router (Gemini, DeepSeek, OpenRouter, Local)"]
    CORE --> STORE["Local Storage (%LOCALAPPDATA%\\Madrigal, DPAPI, .madrigal/memory.md)"]
```

---

## Security Model

- **Per-launch 256-bit authentication:** Generated via `secrets.token_urlsafe(32)`, kept strictly in-process (never leaked into child terminal or MCP environments), and exchanged into an `HttpOnly; SameSite=Strict` cookie.
- **Exclusive loopback binding:** Uses `SO_EXCLUSIVEADDRUSE` on Windows with bounded HTTP worker pools and request timeouts.
- **Encrypted secrets at rest:** API keys and tokens in `config.json` are encrypted using **Windows DPAPI** (`crypt32.CryptProtectData`) and redacted on all API responses.
- **Origin, CSRF & SSRF protection:** Rejects DNS rebinding, cross-site fetches, `Origin: null`, cloud metadata IPs (`169.254.169.254`, `168.63.129.16`, `100.100.100.200`, `::ffff:169.254.169.254`), and cross-origin credential forwarding.
- **Strict workspace containment:** Enforces `os.path.realpath()` boundaries, session-scoped scratchpad access, and blocks `config.json`/`data/` access, UNC paths, NTFS ADS streams, drive-relative paths, and reserved Windows device names.
- **Process-tree & Git hardening:** Terminates entire child process trees on timeout (zero orphan processes) and runs `git` with `-c core.fsmonitor=false -c core.hooksPath=/dev/null`.

---

## Verification & Building from Source

### Run Automated Test Suites

```bash
# Core harness verification (24 checks)
python bench_harness.py

# Production edge-case, security, concurrency & UI syntax suite (11 checks)
python bench_brutal.py

# Optional live provider smoke test
python bench_harness.py --live
```

### Build Windows Executable & Installer

```bat
cd windows_app
build.bat
```

To package the Windows installer (`windows_app\installer\Madrigal-Setup.exe`), compile `windows_app\Madrigal.iss` with **Inno Setup 6**:

```bat
ISCC.exe windows_app\Madrigal.iss
```
