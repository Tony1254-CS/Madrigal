<div align="center">

<img src="assets/madrigal-logo.png" alt="Madrigal Logo" width="88" height="88" />

# Madrigal

**A local-first, security-hardened AI coding studio — desktop app, web UI, and CLI.**

Run DeepSeek, OpenRouter, Gemini, OpenAI, Groq, Together, Ollama, or Colab / llama-server in one unified workspace with an AST repo map, lazy MCP, live 60fps browser preview, checkpoints, and DPAPI secret encryption.

[![Release](https://img.shields.io/github/v/release/Tony1254-CS/Madrigal?style=flat-square&color=3b82f6)](https://github.com/Tony1254-CS/Madrigal/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20%7C%20Python%203.10%2B-18181b?style=flat-square)](#installation)
[![Security](https://img.shields.io/badge/secrets-Windows%20DPAPI-16a34a?style=flat-square)](#security-architecture)
[![Downloads](https://img.shields.io/github/downloads/Tony1254-CS/Madrigal/total?style=flat-square&color=6366f1)](https://github.com/Tony1254-CS/Madrigal/releases)

[Download for Windows](https://github.com/Tony1254-CS/Madrigal/releases/tag/v1.0.0) · [Quick Start](#quick-start) · [CLI Usage](#cli--headless-mode) · [Security](#security-architecture) · [Report a Bug](https://github.com/Tony1254-CS/Madrigal/issues)

</div>

---

## Why Madrigal

Most AI coding tools force a choice between a thin terminal wrapper or a bloated cloud IDE. Madrigal runs **entirely on your machine** with zero telemetry, works with **every OpenAI-compatible provider simultaneously**, and ships as both a native **Windows desktop app (`Madrigal.exe`)** and a **headless CLI (`madrigal_cli.py`)**.

- **Zero-clutter Composer:** Floating pill composer with unified `Default ▾` popover (Model, Reasoning Effort, Agent Teamwork, Persona), shield permissions dropdown, inline `+` Add Context menu, and clickable telemetry popovers for **Session Statistics** and **Context Window**.
- **Built for real coding loops:** Read-only **Plan** mode vs **Build (Agent)** mode, AST/symbol **`repo_map`**, cross-file **`find_references`**, multi-hunk whitespace/indent-fuzzy **`edit_file`**, unified **`apply_patch`**, automatic checkpoints (`/undo` & `/diff`), and project-level diagnostics.
- **Tuned for DeepSeek & reasoning models:** Preserves `reasoning_content` across multi-step `tool_calls` turns, retries transient `429`/`5xx` with exponential backoff, and repairs malformed JSON tool arguments automatically.
- **Lazy MCP (saves thousands of tokens):** Lists only connected server tool *names* in the prompt, reads a tool's schema on demand (`describe_mcp_tool`), and invokes it through `call_mcp_tool`.
- **Live 60fps Split-Screen Browser:** Automatically embeds `localhost` / `127.0.0.1` apps and games in a native 60fps iframe with full keyboard/mouse control, falls back to Playwright screenshots for external sites, and includes a one-click **Open in External Browser** button.
- **Fast local project runs:** Detached background dev servers via `run_command(background=True)` + `bg_task(list|logs|kill)` so servers never hang the agent until timeout.

---

## Installation

### Windows Desktop App (Recommended)

Grab the latest build directly from [GitHub Releases](https://github.com/Tony1254-CS/Madrigal/releases/tag/v1.0.0):

| Package | Description |
| --- | --- |
| **[`Madrigal-Setup.exe`](https://github.com/Tony1254-CS/Madrigal/releases/download/v1.0.0/Madrigal-Setup.exe)** | Standard Windows 10/11 installer (`15.4 MB`). No admin rights required. Optional desktop shortcut. |
| **[`Madrigal-Windows-Portable.zip`](https://github.com/Tony1254-CS/Madrigal/releases/download/v1.0.0/Madrigal-Windows-Portable.zip)** | Portable build (`17.1 MB`). Extract anywhere and run `Madrigal.exe`. |

> **SmartScreen note:** v1.0.0 is currently unsigned. If Windows Defender SmartScreen prompts on first launch, click **More info → Run anyway**.

### Run from Source

```bash
git clone https://github.com/Tony1254-CS/Madrigal.git
cd Madrigal
python app.py
```

By default, Madrigal binds to `http://127.0.0.1:8765`, generates a per-launch 256-bit auth token, exchanges it into an `HttpOnly; SameSite=Strict` cookie, and opens your browser.

---

## Core Capabilities

| Category | Features |
| --- | --- |
| **Providers** | DeepSeek, OpenRouter, Gemini, OpenAI, Groq, Together AI, Ollama, Colab / `llama-server`, and any OpenAI-compatible API |
| **Navigation & Edits** | `repo_map` (Python AST + JS/TS/Go/RS/Java/C/C++), `find_references`, multi-hunk `edit_file` (with fuzzy indent fallback), unified `apply_patch`, parallel read-only tool execution |
| **Diagnostics** | Post-edit checks with bounded timeouts: `py_compile` / `ruff` / `mypy`, `tsc --noEmit -p tsconfig.json`, `cargo check`, `go vet`, `node --check`, JSON validation |
| **Context Control** | Dynamic token budgets, compaction with LLM summary, tool-output spooling, read-cache deduplication, loop breaker, `MADRIGAL.md` / `AGENTS.md` / `CLAUDE.md` auto-loading, `delegate_task` subagents |
| **Browser & Voice** | Live 60fps localhost iframe, Playwright screenshot automation with click/type/scroll/paste, external browser pop-out, offline `faster-whisper` voice transcription (auto-unloads after 8 min idle) |
| **Desktop Polish** | Single-instance mutex, window size persistence, active-job close warning, `faulthandler` crash dumps, rotating logs (`5 MB × 3`), global UI error boundary, Storage & Cache manager |

---

## Quick Start

### Desktop GUI

1. Launch **Madrigal**.
2. Open **Settings → Providers** and add an API key (DeepSeek, OpenRouter, Gemini, OpenAI, Groq, Together, or local Ollama/Colab URL).
3. Click the folder chip below the composer to select your project workspace.
4. Click **`Default ▾`** to switch **Model**, **Effort** (`Off / Low / Med / High`), **Agent teamwork (Swarm)**, or **Agent Mode** (`Default / Coder / Critic / CTF`).
5. Use **`/`** for commands (`/model`, `/compact`, `/diff`, `/undo`, `/git`, `/goal`, `/skill`, `/mcp`, `/export`) and **`@`** for workspace-scoped `@file` or `@git` mentions.

### CLI / Headless Mode

Run directly inside any repository without opening a GUI:

```bash
# Interactive REPL in the current directory
python madrigal_cli.py

# Or via app.py
python app.py --cli

# Single-shot headless prompt
python madrigal_cli.py -p "find and fix the failing unit test"

# Read-only planning mode (blocks all file writes and shell commands)
python madrigal_cli.py --mode plan -p "design the auth refactor"

# Temporary per-run model override (never overwrites config.json)
python madrigal_cli.py --model deepseek-reasoner -p "audit service.py"
```

On Windows, add `windows_app\` to your `PATH` to run `madrigal` from any folder via `madrigal.bat`.

**REPL commands:** `/plan`, `/build`, `/mode`, `/model`, `/diff`, `/undo`, `/git`, `/think`, `/clear`, `/help`, `/exit`.

---

## Architecture

```mermaid
flowchart LR
    UI["WebView2 / Browser UI (ui.html)"] --> HTTP["ExclusiveHTTPServer (127.0.0.1 + Token Auth)"]
    CLI["CLI Harness (madrigal_cli.py)"] --> CORE["Core Agent Engine (app.py)"]
    HTTP --> CORE
    CORE --> TOOLS["Workspace Tools (repo_map / edit / patch / bg_task)"]
    CORE --> MCP["Lazy MCP Manager (describe / call on demand)"]
    CORE --> BR["LiveBrowser (60fps iframe / Playwright)"]
    CORE --> LLM["Multi-Provider LLM Router (DeepSeek / OpenAI / Gemini / Ollama)"]
    CORE --> STORE["Local Data (%LOCALAPPDATA%\\Madrigal, DPAPI secrets)"]
```

---

## Security Architecture

Madrigal is hardened for local-first open-source use:

- **Per-launch 256-bit auth token:** Generated via `secrets.token_urlsafe(32)`, kept strictly in-process (never exported to child MCP or terminal environments), and exchanged via `303` redirect into an `HttpOnly; SameSite=Strict` cookie.
- **Exclusive loopback binding:** Uses `SO_EXCLUSIVEADDRUSE` on Windows to prevent port hijacking, plus bounded HTTP worker pools (`max_workers=32`) and `Handler.timeout = 15`.
- **Encrypted secrets at rest:** API keys and remote tokens in `config.json` are encrypted via **Windows DPAPI** (`crypt32.CryptProtectData`) with masked redaction on all API responses.
- **Host / Origin / CSP / SSRF guards:** Rejects DNS rebinding, `Sec-Fetch-Site: cross-site`, `Origin: null`, IPv4-mapped IPv6 metadata (`::ffff:169.254.169.254`), cloud metadata hosts (`169.254.169.254`, `168.63.129.16`, `100.100.100.200`), and cross-origin API key forwarding.
- **Workspace containment:** Enforces `os.path.realpath()` containment and blocks `config.json` / `data/` access across file tools, `apply_patch`, `@file`, `/api/file`, and `LiveBrowser.upload_file`. Rejects UNC paths, NTFS ADS colons, drive-relative paths, and reserved Windows device names.
- **Safe git & uploads:** Runs `git` with `-c core.fsmonitor=false -c core.hooksPath=/dev/null`, enforces a safe-inline allowlist with 64 KB chunked streaming on `/uploads/`, and enforces `Content-Disposition: attachment` for active file types.

---

## Benchmarking & Development

Run the built-in offline harness benchmark:

```bash
python bench_harness.py
```

Run an end-to-end live check against your configured provider/model:

```bash
python bench_harness.py --live
```

### Build the Windows Executable & Installer

```bat
cd windows_app
build.bat
```

Then compile `windows_app\Madrigal.iss` with **Inno Setup 6** (`ISCC.exe Madrigal.iss`) to output `windows_app\installer\Madrigal-Setup.exe`.

### Optional Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `MADRIGAL_HOST` | `127.0.0.1` | Bind address |
| `MADRIGAL_PORT` | `8765` | Server port |
| `MADRIGAL_AUTH_TOKEN` | random per launch | Fixed auth token (for remote/headless setups) |
| `MADRIGAL_NO_AUTH` | unset | Set `1` to explicitly disable auth on loopback |
| `MADRIGAL_TRUST_PROXY` | unset | Set `1` to honor `X-Forwarded-Proto` |
| `MADRIGAL_SKILLS_DIR` | unset | Extra directory for `SKILL.md` skills |

---

## Screenshots

<p align="center">
  <img src="assets/madrigal-home.png" alt="Madrigal Workspace" width="100%" />
</p>

| Unified Model, Effort & Mode Popover | Add Context & Commands Menu |
| :---: | :---: |
| <img src="assets/madrigal-popover.png" alt="Unified Default Popover" width="100%" /> | <img src="assets/madrigal-plus-menu.png" alt="Add Context Menu" width="100%" /> |

<p align="center">
  <img src="assets/madrigal-settings.png" alt="Multi-Provider Settings" width="92%" />
  <br />
  <sub>Multi-provider API accordion — keep DeepSeek, OpenRouter, Gemini, OpenAI, Groq, Together, Ollama, and Colab connected simultaneously.</sub>
</p>

---

## License & Security Note

API keys, chat sessions, uploads, logs, and browser profiles are stored locally under `%LOCALAPPDATA%\Madrigal\` (or `./data/` when running from source) and excluded by `.gitignore`.
