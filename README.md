<div align="center">

<img src="assets/madrigal-logo.png" alt="Madrigal Logo" width="88" height="88" />

# Madrigal

**A local-first, security-hardened, low-RAM AI engineering studio — desktop app, web UI, and CLI.**

Run **Gemini, DeepSeek, OpenRouter, OpenAI, Groq, Together, Ollama, or local `llama-server`** in one unified workspace with Multi-Topology Swarm (`/council` & `/parallel`), Auto-Critic Verification Gate, Persistent Interactive Shell, Differential Stress-Tester, Lazy LSP Bridge, Live 60fps Browser Diagnostics, and Windows DPAPI secret encryption — all inside a **~50 MB Python backend** tuned for **4GB, 8GB, and 16GB+ devices**.

[![Release](https://img.shields.io/github/v/release/Tony1254-CS/Madrigal?style=flat-square&color=3b82f6)](https://github.com/Tony1254-CS/Madrigal/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20%7C%20Python%203.10%2B-18181b?style=flat-square)](#installation)
[![Security](https://img.shields.io/badge/secrets-Windows%20DPAPI-16a34a?style=flat-square)](#security-architecture)
[![Benchmarks](https://img.shields.io/badge/benchmarks-35%2F35%20offline%20%2B%20live%20chaos%20verified-0ea5e9?style=flat-square)](#verified-benchmarks)

[Download for Windows](https://github.com/Tony1254-CS/Madrigal/releases/latest) · [What's New in v1.2.0](#whats-new-in-v120-beast-mode) · [Quick Start](#quick-start) · [CLI Usage](#cli--headless-mode) · [Security](#security-architecture)

</div>

---

## Why Madrigal

Most AI coding tools force a trade-off between a thin terminal wrapper or a heavy cloud IDE. Madrigal runs **100% locally** with zero telemetry, works with **every OpenAI-compatible provider simultaneously**, stays silky-smooth even on **4GB/8GB RAM laptops**, and ships as both a native **Windows desktop app (`Madrigal.exe`)** and a **headless CLI (`madrigal_cli.py`)**.

### What's New in v1.2.0 (Beast Mode)

- **Multi-Topology Swarm (`standard`, `/council`, `/parallel`)**:
  - **`/council` (Brainstorming & System Design):** Auto-triggers on architecture/trade-off prompts (or `/council ...`), spawning **3 opposing experts in parallel** (*Principal Architect*, *Red-Team Skeptic*, *Product & Judge Strategist*) before Synthesizer produces a Decision Matrix, Mermaid architecture diagram, Critical Risks, and Execution Plan.
  - **`/parallel` (Hackathon & Full-Stack Builds):** Architect splits disjoint file-ownership tracks → `Builder-Core` and `Builder-UI-Tests` execute → Critic audits → Synthesizer merges.
  - **`standard`:** Proven `Architect → Builder → Critic → Synthesizer` loop with auto-skills injection, live tool status, and loop-breaker protection.
- **Auto-Critic Verification Gate (`goal_mode`)**: Before finishing any file-mutating `goal_mode` run, Madrigal automatically runs a clean-context Staff Reviewer (`run_independent_code_review`) + deterministic security/concurrency pre-scan; any `[Critical]` or `[High]` defect triggers an automatic repair pass before completion.
- **Persistent Interactive Shell (`shell_session`)**: Stateful `open` / `send` / `read` / `close` / `list` interactive sessions (`python -i`, `gdb`, `powershell`, `bash`, `wsl`) for CTF, reverse engineering, live debugging, and REPL exploration — bounded, idle-reaped, and cleaned up on exit.
- **Differential Stress-Tester (`stress_test`)**: Pipes `generator_cmd` into `oracle_cmd` (brute force) vs `solution_cmd` across up to 1,000 randomized cases, stopping immediately on the first mismatch or TLE with exact counterexample + avg/max latency.
- **Zero-Dep JSON-RPC 2.0 LSP Bridge (`lsp_query`)**: Lazily connects to installed `pyright-langserver`, `typescript-language-server`, `gopls`, or `rust-analyzer` for exact go-to-definition, references, and hover — with 180s idle auto-close and automatic AST fallback if no LSP server is installed.
- **Instant `<3ms` Static Security & Footgun Auditor + Closest-Line Edit Hints**: Automatically flags `eval()`/`exec()`, f-string SQL injection, unsafe `yaml.load()`, `Popen(PIPE)+wait()` deadlocks, and missing `<link rel="icon">` in `index.html` right after every edit. On `edit_file` mismatch, returns the closest matching line snippet to eliminate wasted `read_file` turns.
- **Live Browser Console / PageError / HTTP 4xx-5xx Diagnostics**: `LiveBrowser` automatically captures and reports browser `console.error`, uncaught JS `pageerror`, and `HTTP >= 400` responses (like missing favicons or broken API routes) directly to the agent.
- **Persistent Per-Project Memory (`project_memory`)**: Manages `<workdir>/.madrigal/memory.md` and auto-loads it (alongside `MADRIGAL.md` / `AGENTS.md` / `CLAUDE.md`) in every future session.
- **4GB / 8GB / 16GB Low-RAM & 60fps Smoothness Engineering**:
  - **Delta UI polling** in `ui.html` (skips full `/api/sessions/<id>` downloads during streaming — eliminates 600ms UI choppiness on every machine).
  - CSS `content-visibility: auto` on chat messages & tool cards + auto `eco-mode` on `<= 8GB` devices.
  - Auto-detects system RAM (`GlobalMemoryStatusEx` / `/proc/meminfo`): tight Edge WebView2 memory caps, `NODE_OPTIONS=--max-old-space-size=512` for child builds, automatic Chromium idle close (returns 300–600 MB RAM), and automatic Chromium close before heavy `npm`/`vite`/`cargo` builds on `<= 8GB` devices.
- **New Specialized Presets**: *CTF & Security Auditor*, *CP & Algorithm Solver*, *System Architect & Brainstorm*, *Orchestrator*, *Local Beast*, *Web Beast*, *Principal Engineer*, and *Fast Coder*.

---

## Verified Benchmarks

Every claim is backed by automated offline + live execution suites:

- **Offline Harness Benchmark (`python bench_harness.py`)**: **24/24 PASS** (AST/TS `repo_map`, `find_references`, Plan Mode guard, MCP env isolation, checkpoint undo, regression auto-rollback, git worktree subagents, isolated workspace forks, DeepSeek `reasoning_content` round-trip).
- **Offline Brutal Suite (`python bench_brutal.py`)**: **11/11 PASS** (context pruning + placeholder-mimic guard, non-vision 404 recovery, Windows process-tree timeout kill with 0 orphans, fast dev-server dedup, 5-domain skill routing, path-escape & scratchpad isolation, 12-thread concurrency + `ui.html` JS check, Swarm orphaned-tool stripping, low-RAM Node cap + `LiveBrowser` diagnostics, static security/favicon audit + closest-line edit hints).
- **Live End-to-End Systems & Chaos Stress Tests**:
  - **Aegis-VM** (155 KB statically-typed compiler + bytecode VM + cyclic Mark-Sweep GC + 50k self/mutual TCO + `try/finally` unwind + CRC32 sandbox): **12/12 PASS** (`49.8 MB` peak Python RSS, `18.5%` avg CPU).
  - **ChronosRaft** (Distributed Raft consensus + split-brain partition + stale-read block + 3x leader crashes + 20% drop / 25% reorder Jepsen chaos + `InstallSnapshot`): **7/7 PASS** (`47.2 MB` peak Python RSS, `17.8%` avg CPU).
  - **TitanDB** (On-disk 4KB binary Pager + B+Tree splits/90%-delete + WAL REDO/UNDO + MVCC/SSI Write-Skew & Phantom + SQL engine): **12/12 spec PASS**.
  - **Full-Stack 3D Website** (Vite + React + TS + Three.js WebGL + live Node API + Playwright verification): `tsc --noEmit` 0 errors, `npm run build` clean, 0 desktop/mobile 390px overflow (`56.2 MB` peak Python RSS, `20.9%` avg CPU).
  - **Live Blackbox HTTP Suite**: `/council` 3-way parallel Brainstorm Swarm + Agent `stress_test` + `.madrigal/memory.md` + Auto-Critic Gate: **2/2 PASS**.

---

## Installation

### Windows Desktop App (Recommended)

Download the latest build from [GitHub Releases](https://github.com/Tony1254-CS/Madrigal/releases/latest):

| Package | Description |
| --- | --- |
| **`Madrigal-Setup.exe`** | Standard Windows 10/11 installer (Inno Setup 6). No admin rights required. Optional desktop shortcut. |
| **`Madrigal-Windows-Portable.zip`** | Portable build. Extract anywhere and run `Madrigal.exe`. |

> **SmartScreen note:** If Windows Defender SmartScreen prompts on first launch of an unsigned build, click **More info → Run anyway**.

### Run from Source

```bash
git clone https://github.com/Tony1254-CS/Madrigal.git
cd Madrigal
python app.py
```

By default, Madrigal binds exclusively to `http://127.0.0.1:8765`, generates a per-launch 256-bit auth token, exchanges it into an `HttpOnly; SameSite=Strict` cookie, and opens your browser.

---

## Core Capabilities

| Category | Features |
| --- | --- |
| **Providers** | Gemini, DeepSeek, OpenRouter, OpenAI, Groq, Together AI, Ollama, Colab / `llama-server`, and any OpenAI-compatible API |
| **Navigation & Edits** | `repo_map` (Python AST + JS/TS/Go/RS/Java/C/C++), `find_references`, lazy JSON-RPC `lsp_query`, multi-hunk fuzzy `edit_file` (with closest-line mismatch hints), unified `apply_patch`, parallel read-only tool execution |
| **Verification & Auditing** | Post-edit diagnostics (`py_compile`/`ruff`/`mypy`, `tsc`, `cargo check`, `go vet`, `node --check`, JSON), `<3ms` static security/favicon hints, `stress_test` differential fuzzer, `review_changes` independent Staff Reviewer, `goal_mode` Auto-Critic Gate |
| **Multi-Agent & Isolation** | Multi-topology Swarm (`standard`, `/council`, `/parallel`), `delegate_task` with git worktree isolation, workspace forks, automatic checkpoints (`/undo` & `/diff`) |
| **Interactive & Browser** | Persistent `shell_session` (REPL/debugger/CTF/WSL), live 60fps localhost iframe, Playwright `LiveBrowser` with automatic console/pageerror/HTTP-4xx-5xx diagnostics & idle auto-close, offline `faster-whisper` voice transcription |
| **Memory & Low-RAM** | `.madrigal/memory.md` (`project_memory`), dynamic Observation Masking synced with `read_cache`, delta UI polling, `content-visibility: auto`, auto `<=8GB` WebView2 + Node + Chromium memory caps |

---

## Quick Start

### Desktop GUI

1. Launch **Madrigal** (`Madrigal.exe` or `python app.py`).
2. Open **Settings → Providers** and add an API key (Gemini, DeepSeek, OpenRouter, OpenAI, Groq, Together, or local Ollama/Colab URL).
3. Select your project workspace folder below the composer.
4. Click **`Default ▾`** to choose **Model**, **Effort**, **Swarm**, or a **Preset** (*Local Beast*, *Principal Engineer*, *CTF & Security Auditor*, *CP & Algorithm Solver*, *System Architect & Brainstorm*, *Web Beast*, *Fast Coder*).
5. Prefix a Swarm prompt with **`/council`** for 3-expert parallel system-design brainstorming, or **`/parallel`** for dual-track hackathon builds.

### CLI / Headless Mode

```bash
# Interactive REPL in the current directory
python madrigal_cli.py

# Single-shot headless run
python madrigal_cli.py -p "find and fix the failing unit test"

# Read-only planning mode (blocks all file writes and shell commands)
python madrigal_cli.py --mode plan -p "design the auth refactor"

# Temporary per-run model override (never overwrites config.json)
python madrigal_cli.py --model deepseek-reasoner -p "audit service.py"
```

On Windows, add `windows_app\` to your `PATH` to run `madrigal` from any folder via `madrigal.bat`.

---

## Architecture

```mermaid
flowchart LR
    UI["WebView2 / Browser UI (ui.html — Delta Poll + Eco Mode)"] --> HTTP["ExclusiveHTTPServer (127.0.0.1 + Token Auth)"]
    CLI["CLI Harness (madrigal_cli.py)"] --> CORE["Core Engine (app.py — Agent / Goal Auto-Critic / Multi-Topology Swarm)"]
    HTTP --> CORE
    CORE --> TOOLS["Workspace Tools (repo_map / edit / patch / stress_test / shell_session)"]
    CORE --> LSP["LSPBridge (JSON-RPC 2.0 + AST Fallback)"]
    CORE --> MCP["Lazy MCP Manager (describe / call on demand)"]
    CORE --> BR["LiveBrowser (60fps iframe / Playwright + Error Diagnostics)"]
    CORE --> LLM["Multi-Provider Router (Gemini / DeepSeek / OpenRouter / Local)"]
    CORE --> STORE["Local Data (%LOCALAPPDATA%\\Madrigal, DPAPI secrets, .madrigal/memory.md)"]
```

---

## Security Architecture

- **Per-launch 256-bit auth token:** Generated via `secrets.token_urlsafe(32)`, kept strictly in-process (never leaked to child MCP or terminal processes), exchanged via `303` redirect into an `HttpOnly; SameSite=Strict` cookie.
- **Exclusive loopback binding:** Uses `SO_EXCLUSIVEADDRUSE` on Windows with RAM-scaled bounded HTTP worker pools (`8` on `<=8GB`, `16` on `>8GB`) and `Handler.timeout = 15`.
- **Encrypted secrets at rest:** API keys and remote tokens in `config.json` are encrypted via **Windows DPAPI** (`crypt32.CryptProtectData`) with masked redaction on all API responses.
- **Host / Origin / CSP / SSRF guards:** Rejects DNS rebinding, `Sec-Fetch-Site: cross-site`, `Origin: null`, cloud metadata IPs (`169.254.169.254`, `168.63.129.16`, `100.100.100.200`, `::ffff:169.254.169.254`), and cross-origin API key forwarding.
- **Workspace & Scratchpad containment:** Enforces `os.path.realpath()` containment, session-scoped scratchpad reads, and blocks `config.json`/`data/` access, UNC paths, NTFS ADS colons, drive-relative paths, and reserved Windows device names.
- **Safe git & process-tree cleanup:** Runs `git` with `-c core.fsmonitor=false -c core.hooksPath=/dev/null`, and terminates entire Windows/POSIX child process trees (`taskkill /F /T`) on command timeout with zero orphan leaks.

---

## Benchmarking & Building

```bash
# Offline harness suite (24 checks)
python bench_harness.py

# Offline brutal production suite (11 checks + ui.html JS syntax)
python bench_brutal.py

# Live provider smoke test
python bench_harness.py --live
```

### Build the Windows Executable & Installer

```bat
cd windows_app
build.bat
```

Then compile `windows_app\Madrigal.iss` with **Inno Setup 6** (`ISCC.exe Madrigal.iss`) to generate `windows_app\installer\Madrigal-Setup.exe`.
