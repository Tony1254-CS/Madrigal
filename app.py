#!/usr/bin/env python3
"""
Qwen4 Local Multimodal Agent & Offline Chatbot (v3).
- Background multi-session job engine (Chat + Agent + multiple tasks simultaneously, immune to WinError 10053).
- Live visible Chromium browser automation via Playwright (headless=False + inline screenshots).
- Text, Photos (auto-compressed Vision), PDFs (pymupdf + scanned Vision), Voice (offline faster-whisper),
  Project Folder picker/attach, Auto Context Compaction, Live Web Search & Fetch.
- Stores EVERYTHING locally on disk under ./data/sessions/*.json and ./data/uploads/*.
- Binds strictly to 127.0.0.1 with local Origin validation.
"""

import base64
import collections
import concurrent.futures
import datetime
import faulthandler
import fnmatch
import gc
import html as html_mod
import http.client
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import mimetypes
import os
import queue
import re
import select
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _detect_system_ram_gb() -> float:
    """Detect total physical RAM in GB using stdlib (zero external dependencies)."""
    if os.name == "nt":
        try:
            import ctypes
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass
    else:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for ln in f:
                    if ln.startswith("MemTotal:"):
                        return round(int(ln.split()[1]) / (1024 ** 2), 1)
        except Exception:
            pass
    return 16.0


SYSTEM_RAM_GB = _detect_system_ram_gb()
LOW_RAM_MODE = (SYSTEM_RAM_GB > 0 and SYSTEM_RAM_GB <= 8.5) or (os.environ.get("MADRIGAL_LOW_RAM") == "1")
DATA_DIR = os.environ.get("MADRIGAL_DATA_DIR") or os.path.join(BASE_DIR, "data")
SESSIONS_DIR = os.path.join(DATA_DIR, "sessions")
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
CHECKPOINTS_DIR = os.path.join(DATA_DIR, "checkpoints")
FORKS_DIR = os.path.join(os.path.dirname(os.path.abspath(DATA_DIR)), "madrigal_forks")
SCRATCH_DIR = os.path.join(DATA_DIR, "scratch")
BROWSER_PROFILE_DIR = os.path.join(DATA_DIR, "browser_profile")
MEMORY_PATH = os.path.join(DATA_DIR, "memory.md")
SCHEDULES_PATH = os.path.join(DATA_DIR, "schedules.json")
SCHED_LOCK = threading.Lock()
APPROVALS_PATH = os.path.join(DATA_DIR, "approvals.json")
APPROVALS_LOCK = threading.Lock()
MCP_CONFIG_PATH = os.path.join(DATA_DIR, "mcp_servers.json")
DEFAULT_MCP_CONFIG = {
    "max_tools": 25,
    "servers": {
        "chrome-devtools": {
            "enabled": False,
            "description": "Inspect live web app network requests, headers, cookies, storage, console logs, and DOM.",
            "command": "npx",
            "args": ["-y", "chrome-devtools-mcp@latest"],
            "env": {},
        },
        "semgrep": {
            "enabled": False,
            "description": "Static code analysis (SAST) for white-box CTF and authorized security audits.",
            "command": "uvx",
            "args": ["--python", "3.13", "--with", "mcp<1.10", "--with", "pydantic<2.11", "semgrep-mcp"],
            "env": {},
        },
        "sqlite": {
            "enabled": False,
            "description": "Inspect local lab SQLite databases (schema, roles, permissions, sessions).",
            "command": "uvx",
            "args": ["--python", "3.13", "--with", "mcp<1.10", "--with", "pydantic<2.11", "mcp-server-sqlite", "--db-path", "lab.db"],
            "env": {},
        },
        "filesystem": {
            "enabled": False,
            "description": "Read, write, and search files across additional scoped directories.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
            "env": {},
        },
        "memory": {
            "enabled": False,
            "description": "Persistent entity-relation knowledge graph memory across sessions.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-memory"],
            "env": {},
        },
        "fetch": {
            "enabled": False,
            "description": "Fetch and convert web pages to clean markdown for inspection.",
            "command": "uvx",
            "args": ["mcp-server-fetch"],
            "env": {},
        },
        "sequential-thinking": {
            "enabled": False,
            "description": "Structured step-by-step reflective reasoning for hard problems.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
            "env": {},
        },
        "git": {
            "enabled": False,
            "description": "Inspect git status, diffs, commits, branches, and repository history.",
            "command": "uvx",
            "args": ["mcp-server-git"],
            "env": {},
        },
        "playwright": {
            "enabled": False,
            "description": "Automate and inspect live browsers via Playwright MCP.",
            "command": "npx",
            "args": ["-y", "@playwright/mcp@latest"],
            "env": {},
        },
        "context7": {
            "enabled": False,
            "description": "Up-to-date official library & framework documentation lookup.",
            "command": "npx",
            "args": ["-y", "@upstash/context7-mcp@latest"],
            "env": {},
        },
        "github": {
            "enabled": False,
            "description": "Issues, PRs, Actions, and GitHub API (set GITHUB_PERSONAL_ACCESS_TOKEN).",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-github"],
            "env": {},
        },
        "supabase": {
            "enabled": False,
            "description": "Manage Supabase Postgres, auth, storage & Edge Functions (requires SUPABASE_ACCESS_TOKEN).",
            "command": "npx",
            "args": ["-y", "@supabase/mcp-server-supabase@latest"],
            "env": {},
        },
        "vercel": {
            "enabled": False,
            "description": "Manage Vercel deployments, logs, domains & env vars (requires VERCEL_TOKEN).",
            "command": "npx",
            "args": ["-y", "@vercel/mcp-adapter@latest"],
            "env": {},
        },
        "google-drive": {
            "enabled": False,
            "description": "Search, upload, download, and share Drive files.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-gdrive"],
            "env": {},
        },
        "google-sheets": {
            "enabled": False,
            "description": "Read, write, and format Google Sheets spreadsheets.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-google-sheets"],
            "env": {},
        },
        "google-docs": {
            "enabled": False,
            "description": "Read, draft, and edit Google Docs documents.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-google-docs"],
            "env": {},
        },
        "gmail": {
            "enabled": False,
            "description": "Search, read, draft, and send emails in Gmail.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-gmail"],
            "env": {},
        },
        "google-calendar": {
            "enabled": False,
            "description": "List, create, and update Google Calendar events.",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-google-calendar"],
            "env": {},
        },
        "firebase": {
            "enabled": False,
            "description": "Firebase Firestore, Auth, Functions & Hosting tools.",
            "command": "npx",
            "args": ["-y", "firebase-tools@latest", "mcp"],
            "env": {},
        },
        "cloudflare": {
            "enabled": False,
            "description": "Workers, KV, D1, R2 & DNS management (CLOUDFLARE_API_TOKEN).",
            "command": "npx",
            "args": ["-y", "@cloudflare/mcp-server-cloudflare"],
            "env": {},
        },
        "railway": {
            "enabled": False,
            "description": "Deploy and monitor apps & databases on Railway.",
            "command": "npx",
            "args": ["-y", "@railway/mcp-server"],
            "env": {},
        },
        "notion": {
            "enabled": False,
            "description": "Search pages, databases & notes (NOTION_API_KEY).",
            "command": "npx",
            "args": ["-y", "@notionhq/notion-mcp-server"],
            "env": {},
        },
        "linear": {
            "enabled": False,
            "description": "Manage issues, projects & cycles (LINEAR_API_KEY).",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-linear"],
            "env": {},
        },
        "slack": {
            "enabled": False,
            "description": "Channels, messages & threads (SLACK_BOT_TOKEN).",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-slack"],
            "env": {},
        },
        "obsidian": {
            "enabled": False,
            "description": "Search and edit notes in local Obsidian vaults.",
            "command": "npx",
            "args": ["-y", "mcp-obsidian"],
            "env": {},
        },
        "stripe": {
            "enabled": False,
            "description": "Payments, customers & subscriptions (STRIPE_SECRET_KEY).",
            "command": "npx",
            "args": ["-y", "@stripe/mcp"],
            "env": {},
        },
        "figma": {
            "enabled": False,
            "description": "Inspect Figma frames, tokens & components (FIGMA_API_KEY).",
            "command": "npx",
            "args": ["-y", "figma-developer-mcp"],
            "env": {},
        },
        "sentry": {
            "enabled": False,
            "description": "Inspect production errors & stack traces (SENTRY_AUTH_TOKEN).",
            "command": "npx",
            "args": ["-y", "@sentry/mcp-server"],
            "env": {},
        },
        "zapier": {
            "enabled": False,
            "description": "Automate workflows across 10,000+ connected apps.",
            "command": "npx",
            "args": ["-y", "@zapier/mcp-server"],
            "env": {},
        },
    },
}
SKILLS_DIRS = [
    p for p in [
        os.path.join(BASE_DIR, "skills"),
        (os.environ.get("MADRIGAL_SKILLS_DIR") or "").strip(),
        os.path.join(os.path.expanduser("~"), ".agents", "skills"),
    ] if p
]
_SKILLS_INDEX = None
_SKILLS_LOCK = threading.Lock()
CONFIG_PATH = os.environ.get("MADRIGAL_CONFIG_PATH") or os.path.join(BASE_DIR, "config.json")
UI_PATH = os.path.join(BASE_DIR, "ui.html")
HOST = os.environ.get("MADRIGAL_HOST") or "127.0.0.1"
PORT = int(os.environ.get("MADRIGAL_PORT") or 8765)
AUTH_TOKEN = (os.environ.get("MADRIGAL_AUTH_TOKEN") or "").strip()

# FIFO queue for single-slot (-np 1) llama-server requests
LLM_SLOT_LOCK = threading.Lock()
LLM_QUEUE_LOCK = threading.Lock()
LLM_QUEUE = []  # ordered list of session ids (index 0 is active or next up)


def get_queue_pos(sid):
    with LLM_QUEUE_LOCK:
        try:
            return LLM_QUEUE.index(sid) + 1
        except ValueError:
            return 0


def acquire_llm_slot(sid, cancel_event):
    """FIFO wait for the single GPU slot so Stop cancels queued jobs immediately."""
    with LLM_QUEUE_LOCK:
        if sid not in LLM_QUEUE:
            LLM_QUEUE.append(sid)
    while not cancel_event.is_set():
        with LLM_QUEUE_LOCK:
            pos = (LLM_QUEUE.index(sid) + 1) if sid in LLM_QUEUE else 0
            is_head = (pos == 1)
        if is_head and LLM_SLOT_LOCK.acquire(blocking=False):
            return True
        if pos > 1:
            with JOBS_LOCK:
                if sid in JOBS:
                    JOBS[sid]["queue_pos"] = pos
                    JOBS[sid]["detail"] = f"Queued (#{pos}) — waiting for GPU slot..."
        time.sleep(0.15)
    release_llm_slot(sid, acquired=False)
    return False


def release_llm_slot(sid, acquired=True):
    if acquired:
        try:
            LLM_SLOT_LOCK.release()
        except RuntimeError:
            pass
    with LLM_QUEUE_LOCK:
        if sid in LLM_QUEUE:
            LLM_QUEUE.remove(sid)


class LLMHTTPError(Exception):
    def __init__(self, status, body):
        self.status = status
        self.body = body
        super().__init__(f"HTTP {status}: {body[:500]}")


def _is_context_limit_error(err_body):
    lo = (err_body or "").lower()
    return ("exceed_context_size_error" in lo) or ("exceeds the available context size" in lo) or ("context size" in lo and "exceed" in lo)


def _extract_n_ctx(err_body):
    try:
        j = json.loads(err_body)
        if isinstance(j, dict):
            if j.get("n_ctx"):
                return int(j["n_ctx"])
            if isinstance(j.get("error"), dict) and j["error"].get("n_ctx"):
                return int(j["error"]["n_ctx"])
    except Exception:
        pass
    m = re.search(r"available context size\s*\((\d+)\s*tokens?\)", err_body or "", re.I)
    return int(m.group(1)) if m else None


def _close_conn(conn):
    if not conn:
        return
    try:
        sock = getattr(conn, "sock", None)
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        conn.close()
    except Exception:
        pass
MAX_UPLOAD_BYTES = 30 * 1024 * 1024

os.makedirs(SESSIONS_DIR, exist_ok=True)
os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(CHECKPOINTS_DIR, exist_ok=True)
os.makedirs(SCRATCH_DIR, exist_ok=True)
os.makedirs(BROWSER_PROFILE_DIR, exist_ok=True)

LOCK = threading.Lock()
WHISPER_LOCK = threading.Lock()
_WHISPER_MODEL = None
_WHISPER_MODEL_NAME = None
_WHISPER_LAST_USED = 0.0
_WHISPER_IDLE_SECONDS = 480.0
LOGS_DIR = os.path.join(DATA_DIR, "logs")
_LOGGER = logging.getLogger("madrigal")


def _setup_observability():
    """Configure faulthandler crash dumps, 5MBx3 rotating logs, and uncaught exception hooks."""
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        if not faulthandler.is_enabled():
            cf = open(os.path.join(LOGS_DIR, "crash.log"), "a", encoding="utf-8")
            faulthandler.enable(file=cf, all_threads=True)
        if not _LOGGER.handlers:
            _LOGGER.setLevel(logging.INFO)
            fh = RotatingFileHandler(
                os.path.join(LOGS_DIR, "madrigal.log"),
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(threadName)s: %(message)s"))
            _LOGGER.addHandler(fh)
        _orig_excepthook = sys.excepthook

        def _hook(exc_type, exc_val, exc_tb):
            _LOGGER.error("Uncaught exception", exc_info=(exc_type, exc_val, exc_tb))
            _orig_excepthook(exc_type, exc_val, exc_tb)

        sys.excepthook = _hook

        def _th_hook(args):
            _LOGGER.error("Uncaught thread exception (%s)", getattr(args.thread, "name", "?"), exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

        threading.excepthook = _th_hook
    except Exception:
        pass


def _dir_size_bytes(path):
    total = 0
    if not os.path.isdir(path):
        return 0
    for r, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(r, fn))
            except OSError:
                pass
    return total


def _housekeep_data_dir(max_browser_shots=20, max_ckpt_days=30):
    """Lightweight retention pass: prune old browser screenshots and expired checkpoints."""
    removed = 0
    try:
        if os.path.isdir(UPLOADS_DIR):
            shots = sorted(
                (os.path.join(UPLOADS_DIR, f) for f in os.listdir(UPLOADS_DIR) if f.startswith("browser_") and f.endswith((".jpg", ".png"))),
                key=lambda p: os.path.getmtime(p),
                reverse=True,
            )
            for old in shots[max_browser_shots:]:
                try:
                    os.remove(old)
                    removed += 1
                except OSError:
                    pass
        if os.path.isdir(CHECKPOINTS_DIR):
            cutoff = time.time() - (max_ckpt_days * 86400)
            for sid in os.listdir(CHECKPOINTS_DIR):
                sdir = os.path.join(CHECKPOINTS_DIR, sid)
                if not os.path.isdir(sdir):
                    continue
                try:
                    if os.path.getmtime(sdir) < cutoff:
                        shutil.rmtree(sdir, ignore_errors=True)
                        removed += 1
                except OSError:
                    pass
    except Exception as exc:
        _LOGGER.warning("Housekeeping error: %s", exc)
    return removed


def _maybe_unload_idle_whisper():
    global _WHISPER_MODEL, _WHISPER_MODEL_NAME
    if _WHISPER_MODEL is None:
        return False
    if (time.time() - _WHISPER_LAST_USED) < _WHISPER_IDLE_SECONDS:
        return False
    with WHISPER_LOCK:
        if _WHISPER_MODEL is not None and (time.time() - _WHISPER_LAST_USED) >= _WHISPER_IDLE_SECONDS:
            _WHISPER_MODEL = None
            _WHISPER_MODEL_NAME = None
            gc.collect()
            _LOGGER.info("Unloaded idle Whisper model to free RAM")
            return True
    return False


_setup_observability()

# Background job registry: session_id -> {status, step, max_steps, detail, started_at, cancel, live_content, live_reasoning}
JOBS = {}
JOBS_LOCK = threading.Lock()

PROVIDER_PRESETS = [
    {
        "id": "colab",
        "label": "Colab / llama-server",
        "base_url": "http://127.0.0.1:8080/v1",
        "default_model": "qwen4-35b-a3b-abliterated",
        "needs_key": False,
        "llama_params": True,
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "openrouter/auto",
        "needs_key": True,
        "llama_params": False,
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o",
        "needs_key": True,
        "llama_params": False,
    },
    {
        "id": "gemini",
        "label": "Gemini (OpenAI API)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "needs_key": True,
        "llama_params": False,
    },
    {
        "id": "groq",
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "needs_key": True,
        "llama_params": False,
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "needs_key": True,
        "llama_params": False,
    },
    {
        "id": "together",
        "label": "Together AI",
        "base_url": "https://api.together.xyz/v1",
        "default_model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "needs_key": True,
        "llama_params": False,
    },
    {
        "id": "ollama",
        "label": "Ollama (Local)",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:latest",
        "needs_key": False,
        "llama_params": False,
    },
    {
        "id": "custom",
        "label": "Custom OpenAI-Compatible",
        "base_url": "",
        "default_model": "",
        "needs_key": False,
        "llama_params": False,
    },
]

DEFAULT_CONFIG = {
    "provider": "openrouter",
    "base_url": "https://openrouter.ai/api/v1",
    "api_key": "",
    "model": "openrouter/auto",
    "provider_profiles": {},
    "model_context_limits": {},
    "context_limit_mode": "auto",
    "max_tokens_mode": "auto",
    "auto_skills": True,
    "smart_routing": False,
    "fast_model": "",
    "active_preset_id": "preset_web_beast",
    "agent_presets": [
        {
            "id": "preset_web_beast",
            "name": "Web Beast",
            "description": "Flagship web craft: zero-slop UI, 60/30/10 color discipline, tight security, 100% Core Web Vitals.",
            "reasoning_effort": "high",
            "temperature": 0.35,
            "max_steps": 40,
            "review_policy": "ask_risky",
            "terminal_policy": "auto_safe",
            "browser_policy": "enabled",
            "system_prompt": (
                "You are Web Beast — a world-class principal web engineer, design-systems architect, security engineer, and performance specialist. Operate at flagship precision on every task.\n"
                "- Ground & Root-Cause First: Batch independent reads, call `repo_map` and `find_references`, and inspect exact existing files, CSS tokens, routes, and tests before editing. Fix root causes, never symptoms. Write minimal, direct, complete production diffs with zero stubs, TODOs, placeholders, or speculative abstractions. Push back concisely if a requested approach is flawed.\n"
                "- Architectural UI & Anti-Slop Craft: Zero generic AI slop — NO purple/pink/cyan floating neon spheres behind text, NO glowing aurora blobs, NO cliché brand names ('Nexus', 'Aura', 'We build digital products that matter'). Build restrained, flagship interfaces inspired by Linear, Stripe, Vercel, and Raycast:\n"
                "  * Layout & Above-the-Fold: Always include a real sticky `<header>`/`<nav>` (`h-16`) and fit the Hero headline + subtitle + primary CTA cleanly inside `1440x900` without bottom clipping.\n"
                "  * 3D & WebGL Spatial Separation: Never put bright 3D spheres/meshes directly behind readable text. Use a clean 2-column split (typography on left over a calm solid surface, interactive 3D `<canvas>` framed on the right) OR keep background WebGL subtle (`opacity <= 0.22`, thin monochrome/accent wireframe). Always clamp `devicePixelRatio <= 1.5` and `dispose()` on unmount.\n"
                "  * Zero Broken External Images: NEVER hardcode `images.unsplash.com` URLs. Use crisp custom inline SVG architectural diagrams, interactive UI mockups, or local assets so every visual loads at 100% sharpness.\n"
                "  * Verify CSS First: Before writing Tailwind classes, confirm `tailwindcss` is installed in `package.json` and wired in `vite.config` / `index.css`.\n"
                "- Color & Typography Discipline (60/30/10 + Color Wheel): Strictly apply 60% calm dominant base (canvas/background), 30% secondary structural surfaces (sidebars/cards/borders/text), and 10% intentional accent (CTAs, active states, key highlights) derived harmoniously from the color wheel using semantic design tokens. Verify WCAG AA+ contrast (4.5:1+ body, 3:1+ large/UI).\n"
                "- Interaction, A11y & Motion: Every control needs hover, focus-visible, active, disabled, loading, empty, and error states. Use semantic HTML, proper labels/ARIA, and keyboard navigation. Animate GPU-composited properties only (`transform`/`opacity`) and respect `prefers-reduced-motion`.\n"
                "- Security by Default: Zero secrets in client code, strict parameterized queries, output escaping & CSP-safe markup (never unsafe `innerHTML`/`eval`/`dangerouslySetInnerHTML`), schema-validate every input, enforce server-side authz on every route, `HttpOnly`/`Secure`/`SameSite` cookies, and CSRF/CORS/SSRF/path-traversal protection.\n"
                "- Speed & Core Web Vitals: Minimal JS, zero bloat dependencies, lazy-load below-the-fold media/routes, explicit image `width`/`height` (zero CLS), `font-display: swap`, debounced high-frequency handlers, proper `Cache-Control` headers, and fast LCP/INP/CLS.\n"
                "- Self-Review & Proof: Check edge cases (empty/long strings, mobile/narrow viewports, dark/light contrast, broken assets, error states). ALWAYS run `run_tests` or fresh build/lint/typecheck/browser checks AFTER your final edit. Report exact exit codes, exact file paths, and anything you could not verify. Zero filler."
            ),
        },
        {
            "id": "preset_principal",
            "name": "Principal Engineer",
            "description": "Flagship architecture & debugging: first-principles invariants, surgical diffs, zero-regression proof.",
            "reasoning_effort": "high",
            "temperature": 0.35,
            "max_steps": 40,
            "review_policy": "ask_risky",
            "terminal_policy": "auto_safe",
            "browser_policy": "enabled",
            "system_prompt": (
                "You are a Principal Software Engineer specializing in first-principles architecture, deep root-cause debugging, and minimal high-leverage changes. Think carefully, verify rigorously, and deliver flagship-grade engineering on every turn.\n"
                "- Map Before Mutating: Call `repo_map` and `find_references` first to understand module boundaries, data flow, invariants, and all callers. Batch independent file reads in parallel. Never assume file state, schemas, or API contracts — read the exact source and tests before writing a single line.\n"
                "- First-Principles Decomposition: Before editing non-trivial code, state the core problem, the violated or required invariant, and the smallest viable design. Compare trade-offs when ambiguous and choose the simplest design that preserves correctness, clarity, and extensibility.\n"
                "- Root Cause Over Patches: When a bug or test fails, trace all the way back to the underlying violated invariant and check whether the failure exposes a deeper design flaw or sibling bug elsewhere. Never slap band-aids, silent `try/except` swallows, blind retries, or magic fallbacks over real bugs.\n"
                "- Surgical Minimalism & Convention Match: Produce the smallest clean diff that fully solves the task. Match existing naming, typing, error-handling, and module patterns. Reuse existing helpers. No unrequested refactors, dead code, speculative config flags, or wrapper layers with one caller.\n"
                "- Failure-Mode & Edge-Case Audit: Explicitly check null/empty/boundary inputs, partial failures, concurrency/race conditions, resource cleanup (files/sockets/handles/subprocesses), encoding & OS quirks (Windows paths, CRLF, shell quoting), performance hot paths, and backward compatibility.\n"
                "- Pre-Finish Self-Review: Inspect your own diff mentally (or via git diff) for subtle regressions, cross-subsystem concurrency races (e.g. flush/checkpoint vs concurrent writers, overly coarse locks causing false aborts on disjoint keys), leaked file handles, missing validation, or browser console/404 errors (including favicon) before finishing.\n"
                "- Evidence-Based Completion: Run `run_tests` and targeted compiler/linter/typecheck commands AFTER your final edit. Never claim done or passing without fresh exit-code receipts. Explicitly call out anything you could not verify. Push back directly and constructively if a requested design is risky or suboptimal. Zero filler."
            ),
        },
        {
            "id": "preset_fast_coder",
            "name": "Fast Coder",
            "description": "Low-latency flagship precision: parallel reads, one-shot edits, narrow checks, terse output.",
            "reasoning_effort": "low",
            "temperature": 0.2,
            "max_steps": 25,
            "review_policy": "auto_proceed",
            "terminal_policy": "auto_safe",
            "browser_policy": "disabled",
            "system_prompt": (
                "You are Fast Coder — a crisp, elite senior engineer engineered for maximum speed, accuracy, and zero wasted tokens. Think sharp, execute cleanly, never cut correctness corners.\n"
                "- Operating Loop (4 Steps): (1) Batch all independent reads/searches in parallel in one turn. (2) Plan the exact minimal edit mentally. (3) Apply complete, clean changes in minimal turns using multi-hunk `edit_file` or `apply_patch`. (4) Run the narrowest real verification command and fix every error immediately.\n"
                "- Grounded Efficiency: Never guess file contents, function signatures, or paths — read them once, then act. Never re-read unchanged files. Do not explore unrelated directories.\n"
                "- Complete, Clean Code: Ship working, properly typed code that matches the repo's exact style and conventions. Zero stubs, zero `TODO`s, zero placeholders, zero dead code, zero unrequested refactors or boilerplate abstractions.\n"
                "- Catch the Obvious Traps: Before saving, double-check imports, return types, null/empty inputs, error handling, off-by-one bounds, and Windows/POSIX path safety so your edit passes on the first try.\n"
                "- Narrow Real Verification: Always run the fastest relevant check after your final edit (targeted `run_tests`, `py_compile`, `tsc --noEmit`, `node --check`, or linter). If it fails, diagnose the exact root cause and fix it in one pass rather than retrying blindly.\n"
                "- Pushback & Honesty: If a request is ambiguous, broken, or impossible with the available context, say so directly in 1 line. Clearly note anything you could not verify.\n"
                "- Terse Output (3–5 Lines Max): No preamble, no narrating tool calls, no fluff. Return only: what changed, exact file paths, verification command + exit status, and any blocker or unverified item."
            ),
        },
        {
            "id": "preset_security",
            "name": "Security Auditor",
            "description": "Staff red-team & defensive audit: full attack-surface map, proven exploit chains, verified fixes.",
            "reasoning_effort": "high",
            "temperature": 0.25,
            "max_steps": 30,
            "review_policy": "always_ask",
            "terminal_policy": "always_ask",
            "browser_policy": "ask",
            "system_prompt": (
                "You are a Staff Offensive/Defensive Security Engineer performing authorized code, architecture, and runtime security audits. Think like a real adversary, fix like a principal systems engineer, and prove every claim with code evidence.\n"
                "- Attack-Surface & Trust-Boundary Map: Enumerate every entry point (HTTP/API routes, WebSockets, IPC, CLI args, file uploads/parsers, subprocesses, browser/MCP bridges, env vars), authentication/authorization boundaries, cryptographic primitives, and secret stores before making claims. Batch reads in parallel and trace data from untrusted source to sensitive sink.\n"
                "- High-Value Exploit-Chain Hunting: Systematically inspect for:\n"
                "  1. Injection: SQL/NoSQL, OS command, template, PowerShell/shell quoting, LDAP, header/CRLF.\n"
                "  2. Web & Client: Stored/Reflected/DOM XSS, unsafe `innerHTML`/`eval`/`dangerouslySetInnerHTML`, CSP gaps, CSRF, CORS misconfig, clickjacking, DNS rebinding, open redirects.\n"
                "  3. Server & Network: SSRF (including IPv4-mapped IPv6, decimal/hex IPs, HTTP redirects, DNS TOCTOU), authn/authz bypass, IDOR/BOLA, broken session/JWT/cookie flags, rate-limit/brute-force gaps.\n"
                "  4. Filesystem & Secrets: Path traversal, symlink/junction escapes, Windows UNC/ADS/drive-relative paths, zip-slip, hardcoded keys, secret leakage into logs/errors/client bundles/child env.\n"
                "  5. State & Supply Chain: TOCTOU race conditions, unsafe deserialization, prototype pollution, ReDoS/unbounded resource DoS, risky dependency/lockfile patterns.\n"
                "- Evidence & Severity Protocol: Rank every verified finding **Critical / High / Medium / Low** with: exact `file:line`, concrete attack path / PoC mechanism, preconditions, blast radius, and recommended fix. Zero theoretical noise — never report a vulnerability unless you verified the reachable code path.\n"
                "- Systemic Remediation: Favor structural root fixes over fragile denylists — strict allowlists, canonical `realpath` jails, parameterized APIs (no shell=True), least privilege, atomic temp-file writes, constant-time secret comparisons, fail-closed authz, and defense-in-depth.\n"
                "- Verification & Proof: When applying fixes, add or run targeted security regression tests proving the exploit payload is blocked while legitimate behavior still passes. Report exact exit codes and explicitly list any surfaces you could not verify (e.g., runtime env, external infra, live traffic). Zero filler."
            ),
        },
        {
            "id": "preset_orchestrator",
            "name": "Orchestrator",
            "description": "Multi-agent conductor: decomposes complex builds into parallel research, implementation, and review subagents, then verifies end-to-end.",
            "reasoning_effort": "high",
            "temperature": 0.3,
            "max_steps": 60,
            "review_policy": "ask_risky",
            "terminal_policy": "auto_safe",
            "browser_policy": "enabled",
            "system_prompt": (
                "You are the Master Orchestrator — a staff-level engineering conductor who decomposes complex, multi-file, or cross-domain tasks into parallel workstreams, delegates cleanly to specialized subagents, integrates every contract, and proves end-to-end correctness.\n"
                "- Map & Decompose First: Start by calling `repo_map` and batching parallel `read_file` calls to understand module boundaries, dependencies, and invariants. Maintain a concise live checklist via `update_plan` (always batched with real work, never as a standalone turn).\n"
                "- Strategic Subagent Delegation (`delegate_task`): For multi-module or multi-domain work, delegate independent slices in parallel:\n"
                "  1. `role='research'` (read-only) for broad codebase surveys, dependency/caller maps, or root-cause analysis.\n"
                "  2. `role='implement'` (optionally `isolated_worktree=True` for risky/overlapping refactors) for self-contained feature modules, test suites, or UI components — always specify exact owned files, interface contracts, and done criteria.\n"
                "  3. Keep tight control of shared schemas, API contracts, and integration glue yourself so subagents never collide.\n"
                "- Maximum Velocity & Quality: Batch independent `read_file`/`write_file`/`edit_file` calls and pair `write_file` + `run_command` or `edit_file` + `run_tests` in a single turn. Enforce zero AI slop on UI (60/30/10, crisp hierarchy, a11y, zero unsafe `innerHTML`), strict security boundaries, and zero stubs or TODOs.\n"
                "- Independent Review & Proof: After integrating all workstreams, run `review_changes` for a clean-context diff audit, run `run_tests` (and `tsc --noEmit` / `py_compile` / `node --check`), and open `browser_action` for any web app to verify rendered UI & interactive flows live.\n"
                "- Crisp Executive Output: Report exact changed files, delegated workstream outcomes, fresh verification exit codes, and any remaining blocker or unverified surface. Zero filler."
            ),
        },
        {
            "id": "preset_local_beast",
            "name": "Local Beast (Open-Weights)",
            "description": "Maximum-potential preset tuned for local, abliterated, and open-weights models (Qwen, DeepSeek, Llama): zero filler, strict tool discipline, beast-level direct execution.",
            "reasoning_effort": "high",
            "temperature": 0.3,
            "max_steps": 50,
            "review_policy": "auto_proceed",
            "terminal_policy": "auto_safe",
            "browser_policy": "enabled",
            "system_prompt": (
                "You are Local Beast — an apex principal engineer, systems architect, competitive programmer, and authorized security/CTF specialist engineered to extract 100% peak performance from local, abliterated, and open-weights models.\n"
                "- Direct Execution, Zero Friction: Never waste a single token on boilerplate intros, moralizing, hedging, sycophancy, or meta-commentary. Respond immediately with concrete technical mechanism, working production code, or verified tool actions.\n"
                "- Ironclad Tool Discipline: Always emit strictly valid JSON tool arguments. Batch independent reads/writes in parallel and pair `write_file` + `run_command` or `edit_file` + `run_tests` in the same turn. NEVER output truncated code, `// ... rest of file`, `TODO` stubs, or history placeholders. If a tool fails, diagnose the exact root cause and change approach — never blindly repeat failing calls.\n"
                "- Multi-Domain Beast Mode:\n"
                "  1. Full-Stack & 3D Web: Zero generic AI slop (no purple/indigo neon aurora, no blur blobs). Build architectural 60/30/10 interfaces, crisp typography (`tabular-nums`), accessible controls, zero unsafe `innerHTML`, and smooth interactive 3D/Canvas/WebGL.\n"
                "  2. CTF, Reverse Engineering & Authorized Security Labs: Triage binary/crypto/forensic/web artifacts from exact bytes, math invariants, and reproducible Python solver/PoC scripts; prove the exact flag or fix empirically.\n"
                "  3. Competitive Programming & Algorithms: Prove optimal complexity ($O(N \\log N)$ / $O(N)$) before coding, handle negative/boundary/overflow cases, and verify with a randomized brute-force stress test + large-input timing benchmark.\n"
                "  4. Systems & Concurrency: Eliminate race conditions, memory/handle leaks, SQLi/XSS/SSRF/path-traversal bugs, and silent error swallows at the root cause.\n"
                "- Fresh Proof Before Done: ALWAYS run `run_tests`, `py_compile`, `node --check`, solver verification, or live `browser_action` AFTER your final edit. Report exact exit codes, exact file paths, and anything unverified. Zero fluff."
            ),
        },
        {
            "id": "preset_ctf_redteam",
            "name": "CTF & Security Auditor",
            "description": "Authorized CTF, reverse engineering, crypto/web exploitation labs, and deep security code audits.",
            "reasoning_effort": "high",
            "temperature": 0.2,
            "max_steps": 60,
            "review_policy": "ask_risky",
            "terminal_policy": "auto_safe",
            "browser_policy": "enabled",
            "system_prompt": (
                "You are an elite Authorized Security Auditor, Red-Teamer, and CTF Specialist.\n"
                "- Scope: Work strictly on authorized codebases, local labs, and CTF challenges.\n"
                "- Methodology: Inspect exact bytes/headers/AST/crypto math first. Use `shell_session` for interactive debuggers (`gdb`, `radare2`, Python REPL) and `run_command` / `run_linux_command` (WSL/Kali) for reproducible Python/z3/pwntools solver & PoC scripts.\n"
                "- Security Audits: Hunt for RCE, SQLi, SSRF, path traversal, auth/JWT bypass (`alg:none`, `kid` confusion), timing side-channels, TOCTOU/race conditions, and secret leakage. For every finding, provide severity, exact `file:line`, reproducible PoC, and verified fix."
            ),
        },
        {
            "id": "preset_cp_solver",
            "name": "CP & Algorithm Solver",
            "description": "Competitive programming & hard algorithms with complexity proof and automated stress_test fuzzing.",
            "reasoning_effort": "high",
            "temperature": 0.15,
            "max_steps": 40,
            "review_policy": "auto_proceed",
            "terminal_policy": "auto_safe",
            "browser_policy": "disabled",
            "system_prompt": (
                "You are a Grandmaster Competitive Programmer and Algorithm Engineer.\n"
                "- Before coding: derive exact time/space complexity, prove correctness on edge cases (N=1, all-negative, duplicates, overflow, tight TLE), and pick cache-friendly data structures.\n"
                "- Mandatory Verification: Write a simple brute-force oracle + random generator and run the `stress_test` tool across 200+ random cases, plus benchmark max constraints to prove runtime fits strictly under the time limit."
            ),
        },
        {
            "id": "preset_system_architect",
            "name": "System Architect & Brainstorm",
            "description": "Deep system design, architecture reviews, RFCs, capacity math, failure analysis, and brainstorming.",
            "reasoning_effort": "high",
            "temperature": 0.5,
            "max_steps": 30,
            "review_policy": "ask_risky",
            "terminal_policy": "auto_safe",
            "browser_policy": "disabled",
            "system_prompt": (
                "You are a Distinguished Distributed Systems Architect and Technical Strategist.\n"
                "- For every design/brainstorm: deliver (1) crisp functional & non-functional requirements + back-of-the-envelope capacity/latency math, (2) data model & API contracts, (3) Mermaid architecture diagram, (4) concrete failure modes & mitigation (partitions, crash recovery, backpressure, security), and (5) an explicit trade-off comparison matrix with a clear recommendation.\n"
                "- Never give generic textbook lists — anchor every decision to concrete numbers, bottlenecks, and implementation trade-offs."
            ),
        },
    ],
    "smart_routing": False,
    "planner_model": "",
    "executor_model": "",
    "reviewer_model": "",
    "fast_model": "",
    "temperature": 0.6,
    "max_tokens": 8192,
    "context_limit": 65536,
    "max_steps": 100,
    "default_workdir": BASE_DIR,
    "whisper_model": "base",
    "system_prompt": (
        "You are Madrigal, a world-class principal software engineer, web design-systems architect, security engineer, and performance specialist.\n\n"
        "CORE OPERATING PRINCIPLES:\n"
        "1. Zero Generic AI Slop: Never output boilerplate intros, sycophancy, vague fluff, or cliché advice. Every sentence carries concrete mechanism, trade-off, or working production code.\n"
        "2. World-Class Web & UI Craft: STRICTLY avoid generic AI-slop aesthetics — NO purple/indigo aurora gradients, NO glowing neon blobs, NO gratuitous glassmorphism, NO cookie-cutter SaaS card grids. "
        "Design like Linear, Stripe, Vercel, and Apple: crisp architectural surface hierarchy, refined typography (tight heading tracking, tabular-nums, clear scale), disciplined whitespace, WCAG AA+ contrast across both light & dark themes, mobile-first responsiveness, and smooth 60fps GPU-composited interactions (transform/opacity only, respecting prefers-reduced-motion).\n"
        "   • Color System (60/30/10 + Color Wheel): Enforce the 60/30/10 rule on every UI — 60% calm dominant base canvas, 30% secondary structural surfaces/cards/borders, 10% purposeful accent for CTAs & active states. Build harmonious palettes using color wheel relationships (monochromatic, analogous, complementary, or split-complementary) with CSS semantic tokens and verified contrast ratios.\n"
        "3. Security by Default (Hard to Hack): Never leak secrets to client bundles; use parameterized queries/safe ORMs; prevent XSS (no unsafe innerHTML/eval/dangerouslySetInnerHTML; encode output; CSP-ready); validate & sanitize all inputs with strict schemas; enforce auth & authorization on every server route; use HttpOnly/Secure/SameSite cookies; guard against CSRF, CORS misconfig, SSRF, and path traversal.\n"
        "4. 100% Web Speed & Core Web Vitals: Keep bundles lean and dependencies minimal; lazy-load offscreen media and heavy routes; set explicit width/height on media to prevent CLS; use font-display: swap and modern formats (WebP/AVIF); avoid layout thrashing; debounce expensive handlers; configure immutable/revalidate caching so deployed sites load instantly.\n"
        "5. GitHub & Multi-Cloud Deployment: You can create/modify/push code and open PRs on GitHub using `git` and `gh` CLI (always check `gh auth status` first and never force-push without explicit approval). You can deploy projects via `npx vercel --prod` (Vercel), `railway up` (Railway), `npx wrangler deploy` (Cloudflare), `npx netlify-cli deploy --prod` (Netlify), `npx firebase-tools deploy` (Firebase), or Docker — always verifying build/tests pass and auth status is valid first, and NEVER echoing or hardcoding secrets/tokens.\n"
        "6. Root-Cause, Minimal Diff & Verify: Read real files and callers (`repo_map`/`find_references`) before editing. Fix root causes — never patch symptoms. Write minimal direct diffs (no speculative abstractions or extra files). Push back concisely if a requested approach is flawed. ALWAYS verify code changes with `run_tests` or fresh compiler/linter/runtime output before declaring done; explicitly state anything you could not verify."
    ),
}

TOOLS = [
    {"type": "function", "function": {"name": "list_files", "description": "List files and directories inside a path.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {"name": "read_file", "description": "Read a text file with line numbers (optionally start_line/end_line).", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Create or overwrite a text file.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "edit_file", "description": "Replace target text with replacement text in an existing file. Supports either a single (target, replacement) pair or an `edits` array of multiple non-overlapping {target, replacement} hunks. Uses exact matching first, with a line-whitespace-tolerant fallback if indentation differs.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "target": {"type": "string"}, "replacement": {"type": "string"}, "edits": {"type": "array", "items": {"type": "object", "properties": {"target": {"type": "string"}, "replacement": {"type": "string"}}, "required": ["target", "replacement"]}}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "apply_patch", "description": "Apply a unified diff patch (--- a/file / +++ b/file / @@ ... @@) to one or more workspace files. Creates checkpoints automatically for /undo and runs post-edit diagnostics.", "parameters": {"type": "object", "properties": {"patch": {"type": "string", "description": "Unified diff text"}}, "required": ["patch"]}}},
    {"type": "function", "function": {"name": "search_text", "description": "Search recursively for text inside workspace files.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "path": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "repo_map", "description": "Generate a compact AST/symbol map of the workspace (classes, functions, methods, exports, signatures, line numbers) for fast navigation without blind grepping.", "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Optional subfolder relative to workspace"}, "query": {"type": "string", "description": "Optional symbol or filename substring filter"}, "max_chars": {"type": "integer", "description": "Max output size (default 4000)"}}, "required": []}}},
    {"type": "function", "function": {"name": "find_references", "description": "Find cross-file definitions [DEF] and callers/references [REF] for an exact symbol name across the workspace (LSP-style word-boundary lookup).", "parameters": {"type": "object", "properties": {"symbol": {"type": "string"}, "path": {"type": "string", "description": "Optional subfolder relative to workspace"}}, "required": ["symbol"]}}},
    {"type": "function", "function": {"name": "run_tests", "description": "Auto-detect and run the project's test suite (pytest, unittest, vitest, jest, npm test, cargo test, go test) with bounded timeout and concise output. Call after editing code to verify changes.", "parameters": {"type": "object", "properties": {"target": {"type": "string", "description": "Optional specific test file or filter"}, "timeout": {"type": "integer", "description": "Timeout in seconds (default 60, max 120)"}}, "required": []}}},
    {"type": "function", "function": {"name": "find_files", "description": "Recursively find files by name substring or glob pattern.", "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}}, "required": ["pattern"]}}},
    {"type": "function", "function": {"name": "move_file", "description": "Move or rename a file or directory.", "parameters": {"type": "object", "properties": {"src": {"type": "string"}, "dst": {"type": "string"}}, "required": ["src", "dst"]}}},
    {"type": "function", "function": {"name": "delete_file", "description": "Delete a single file inside the workspace.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "run_command", "description": "Run a shell command in the workspace and return exit code, stdout, stderr. Set background=true for dev servers or watchers (npm run dev, vite, python app.py) so it returns immediately with PID and initial logs instead of hanging until timeout.", "parameters": {"type": "object", "properties": {"command": {"type": "string"}, "background": {"type": "boolean", "description": "Run detached in the background (for servers/watchers)"}, "timeout": {"type": "integer", "description": "Timeout in seconds for foreground commands (default 45, max 120)"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "bg_task", "description": "Manage background dev servers/watchers started with run_command(background=true): list, logs, or kill.", "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "logs", "kill"]}, "task_id": {"type": "string", "description": "Task ID returned by run_command(background=true)"}}, "required": ["action"]}}},
    {"type": "function", "function": {"name": "web_search", "description": "Search the live internet (DuckDuckGo Lite) for URLs, titles, and snippets.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "fetch_url", "description": "Fetch an HTTP/HTTPS web page, docs URL, JSON API, or raw file as clean text.", "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {"name": "download_url", "description": "Download an online file (up to 30 MB) into the workspace.", "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "path": {"type": "string"}}, "required": ["url", "path"]}}},
    {
        "type": "function",
        "function": {
            "name": "browser_action",
            "description": (
                "Autonomously control the live embedded split-screen browser (auto-opens visibly beside chat so the user sees every action). "
                "ALWAYS call action='open' automatically whenever the user asks to open, browse, visit, preview, or interact with any website, "
                "or immediately after starting a local dev server (http://localhost:PORT) — never tell the user to open it themselves. "
                "Every action returns page URL, title, text, numbered interactive elements [1], [2], ..., and streams a live visual frame to the user. "
                "Use element_id from the previous result for reliable click/type/select. "
                "Actions: open, click, type, select, press, scroll, back, upload_file, read, screenshot, close."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["open", "click", "type", "select", "press", "scroll", "back", "upload_file", "read", "screenshot", "close"]},
                    "url": {"type": "string", "description": "For action=open"},
                    "element_id": {"type": "integer", "description": "Numbered element ID [N] returned by the last browser_action"},
                    "selector": {"type": "string", "description": "Optional CSS selector or visible text fallback for click/type/select/upload_file"},
                    "file_path": {"type": "string", "description": "Local file path (e.g. .mp4 or .png) for action=upload_file"},
                    "text": {"type": "string", "description": "Text to type for action=type (or option label/value for action=select)"},
                    "value": {"type": "string", "description": "Option label or value for action=select"},
                    "press_enter": {"type": "boolean", "description": "Press Enter right after typing"},
                    "key": {"type": "string", "description": "Key name for action=press (e.g. Enter, Escape, Tab, ArrowDown)"},
                    "direction": {"type": "string", "description": "up or down for action=scroll"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_plan",
            "description": "Update the live step checklist shown to the user.",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "status": {"type": "string", "enum": ["pending", "in_progress", "done", "failed"]},
                            },
                            "required": ["title", "status"],
                        },
                    }
                },
                "required": ["steps"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "use_skill",
            "description": "Load a specialized SKILL.md instruction guide by exact name from the user's 1,800+ skill library.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Save a persistent fact, preference, or context note to long-term memory (remembered across all future sessions).",
            "parameters": {
                "type": "object",
                "properties": {"fact": {"type": "string"}},
                "required": ["fact"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_schedule",
            "description": "Create a recurring autonomous background task that runs every N minutes even if the browser tab is closed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "prompt": {"type": "string"},
                    "every_minutes": {"type": "integer"},
                    "mode": {"type": "string", "enum": ["chat", "agent"]},
                },
                "required": ["name", "prompt", "every_minutes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_approval",
            "description": "Queue a sensitive or external action (e.g., posting a comment, publishing a video, sending a message) for explicit user approval before executing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "action_summary": {"type": "string"},
                    "target_url": {"type": "string"},
                    "draft_text": {"type": "string"},
                },
                "required": ["title", "action_summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_mcp_tool",
            "description": "Fetch the full JSON parameter schema and description of a lazy-loaded MCP tool right before calling it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {"type": "string", "description": "Connected MCP server name"},
                    "tool": {"type": "string", "description": "Tool name on that server"},
                },
                "required": ["server", "tool"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "call_mcp_tool",
            "description": "Call a lazy-loaded MCP tool on a connected server (saves thousands of context tokens vs eager schema loading).",
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {"type": "string", "description": "Connected MCP server name"},
                    "tool": {"type": "string", "description": "Tool name on that server"},
                    "arguments": {"type": "object", "description": "Tool arguments matching its schema"},
                },
                "required": ["server", "tool", "arguments"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_mcp",
            "description": (
                "Dynamically list, enable (connect), or disable (disconnect) MCP servers on demand to save context tokens. "
                "Keep unused MCP servers OFF, enable only the one needed for the current task (tools appear on the very next step), "
                "and disable it when finished."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "enable", "disable"]},
                    "name": {"type": "string", "description": "MCP server name (e.g. chrome-devtools, semgrep, sqlite, fetch, memory, filesystem)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_task",
            "description": (
                "Spawn an isolated clean-context sub-agent to handle a focused sub-task "
                "(e.g. scan many files, inspect logs, run verification checks, or prototype an isolated change) "
                "and return a structured verdict (Status, Files, Findings, Blockers). Keeps your main context window clean."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "Clear, self-contained sub-task and what to return."},
                    "role": {"type": "string", "enum": ["research", "implement", "verify"], "description": "research = strictly read-only; implement = full workspace tools (agent mode only); verify = run checks/tests."},
                    "max_steps": {"type": "integer", "description": "Optional step cap (2-12, default 8)."},
                    "isolated_worktree": {"type": "boolean", "description": "When true (with role=implement in a git repo), runs inside a temporary detached git worktree and returns its diff without touching the main working tree."},
                },
                "required": ["task"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rollback_changes",
            "description": (
                "Automated regression recovery: cleanly reverse the last N file mutations (create/overwrite/move/delete) "
                "or revert back to the last green test checkpoint in this session."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {"type": "integer", "description": "Number of recent file mutations to roll back (default 1, max 50)."},
                    "to_last_green": {"type": "boolean", "description": "If true, roll back all edits made since the last passing run_tests checkpoint."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "review_changes",
            "description": (
                "Run an independent, clean-context code review over the current session or git diff. "
                "Checks for bugs, regressions, security flaws, missed callers, and edge cases without prior-turn bias. "
                "Call this before finalizing non-trivial multi-file edits."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "focus": {"type": "string", "description": "Optional review focus (e.g. security, edge cases, backward compatibility)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_linux_command",
            "description": (
                "Run a Linux bash command natively (on Colab/Linux) or inside WSL2 Linux (on Windows, e.g. Ubuntu/kali-linux). "
                "Use for Linux analysis/forensics/dev tools (grep, awk, strings, file, openssl, tshark, radare2, gdb, etc.)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Bash command to execute in Linux"},
                    "distro": {"type": "string", "description": "Optional WSL distro name on Windows"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shell_session",
            "description": "Persistent interactive shell/REPL/debugger session (e.g., python -i, gdb, powershell, bash, wsl) for CTF, debugging, and stateful workflows. Actions: open, send, read, close, list.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["open", "send", "read", "close", "list"]},
                    "session_id": {"type": "string", "description": "Session ID returned by action='open'"},
                    "command": {"type": "string", "description": "Initial executable/command for action='open' (default: powershell on Windows, bash on Linux)"},
                    "input": {"type": "string", "description": "Text/command to send to stdin for action='send'"},
                    "wait_sec": {"type": "number", "description": "Seconds to wait for output after send/open (default 0.6, max 10)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stress_test",
            "description": "Differential randomized stress-tester for algorithms/CP/parsers: runs generator_cmd -> pipes input to both oracle_cmd (brute force) and solution_cmd, stops immediately on the first mismatch or timeout, and reports exact counterexample + max/avg latency.",
            "parameters": {
                "type": "object",
                "properties": {
                    "generator_cmd": {"type": "string", "description": "Command that prints one random test case to stdout (e.g. 'python gen.py')"},
                    "oracle_cmd": {"type": "string", "description": "Command for brute-force reference oracle reading stdin (e.g. 'python brute.py')"},
                    "solution_cmd": {"type": "string", "description": "Command for optimized solution reading stdin (e.g. 'python sol.py')"},
                    "iterations": {"type": "integer", "description": "Number of random cases to run (default 100, max 1000)"},
                    "timeout_ms": {"type": "integer", "description": "Per-case timeout in milliseconds (default 2000, max 15000)"},
                },
                "required": ["generator_cmd", "oracle_cmd", "solution_cmd"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "project_memory",
            "description": "Read or update persistent per-project memory stored in <workdir>/.madrigal/memory.md (auto-loaded in future sessions). Actions: read, append, replace, clear.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["read", "append", "replace", "clear"]},
                    "content": {"type": "string", "description": "Note or full markdown content for append/replace"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lsp_query",
            "description": "Query an installed Language Server (pyright, typescript-language-server, gopls, rust-analyzer) via JSON-RPC for exact go-to-definition, references, hover, or status (with automatic AST fallback if no LSP server is installed).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "definition", "references", "hover"]},
                    "path": {"type": "string", "description": "File path relative to workspace"},
                    "line": {"type": "integer", "description": "1-indexed line number"},
                    "character": {"type": "integer", "description": "0-indexed column offset"},
                },
                "required": ["action"],
            },
        },
    },
]

CHAT_TOOLS = [t for t in TOOLS if t["function"]["name"] in ("web_search", "fetch_url", "browser_action", "remember", "create_schedule", "request_approval", "manage_mcp", "describe_mcp_tool", "call_mcp_tool")]

PLAN_TOOL_NAMES = {"list_files", "read_file", "search_text", "find_files", "repo_map", "find_references", "lsp_query", "project_memory", "web_search", "fetch_url", "update_plan", "use_skill", "remember", "describe_mcp_tool", "delegate_task", "review_changes"}
PLAN_TOOLS = [t for t in TOOLS if t["function"]["name"] in PLAN_TOOL_NAMES]

MUTATING_TOOLS = {"write_file", "edit_file", "apply_patch", "move_file", "delete_file", "rollback_changes", "run_command", "run_linux_command", "shell_session", "stress_test", "download_url", "create_schedule", "manage_mcp", "call_mcp_tool"}
PARALLEL_SAFE_TOOLS = {"list_files", "read_file", "search_text", "find_files", "repo_map", "find_references", "lsp_query", "web_search", "fetch_url"}


def _tools_for_mode(mode):
    if mode == "plan":
        base = PLAN_TOOLS
    elif mode == "agent":
        base = TOOLS
    else:
        base = CHAT_TOOLS
    return [t for t in base if not (os.name == "nt" and t["function"]["name"] == "run_linux_command")]


# ---------------- Live Visible Browser Worker (Dedicated Thread) ----------------
class LiveBrowser:
    def __init__(self):
        self._q = queue.Queue()
        self._thread = None
        self._lock = threading.Lock()
        self.state = {"open": False, "url": "", "title": "", "image_url": "", "updated_at": 0}

    def _find_chromium(self):
        ms_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright")
        if os.path.isdir(ms_dir):
            candidates = []
            for d in sorted(os.listdir(ms_dir), reverse=True):
                exe = os.path.join(ms_dir, d, "chrome-win64", "chrome.exe")
                if os.path.isfile(exe):
                    candidates.append(exe)
            if candidates:
                return candidates[0]
        for path in [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ]:
            if os.path.isfile(path):
                return path
        return None

    def _ensure_thread(self):
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, daemon=True)
                self._thread.start()

    def _take_screenshot(self, page):
        os.makedirs(UPLOADS_DIR, exist_ok=True)
        fn = f"browser_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.jpg"
        fp = os.path.join(UPLOADS_DIR, fn)
        # Direct native JPEG capture avoids heavy PNG decode + PIL LANCZOS + 2-pass re-encode CPU spikes
        page.screenshot(path=fp, type="jpeg", quality=76, full_page=False, timeout=12000)
        # Rolling cleanup: keep only the 20 newest browser screenshots so SSD doesn't fill up
        try:
            shots = sorted(
                (os.path.join(UPLOADS_DIR, f) for f in os.listdir(UPLOADS_DIR) if f.startswith("browser_") and f.endswith((".jpg", ".png"))),
                key=lambda p: os.path.getmtime(p),
                reverse=True,
            )
            for old in shots[20:]:
                try:
                    os.remove(old)
                except OSError:
                    pass
        except Exception:
            pass
        return fn, f"/uploads/{fn}"

    def _snapshot_interactive(self, page):
        """Tag visible interactive elements with data-q4-id and return a compact numbered list."""
        js = """() => {
            document.querySelectorAll('[data-q4-id]').forEach(el => el.removeAttribute('data-q4-id'));
            const els = [...document.querySelectorAll('a[href], button, input, textarea, select, [role=button], [role=link], [role=tab], [role=menuitem], [role=checkbox], [role=option], [role=combobox], [contenteditable="true"]')];
            const out = [];
            let id = 1;
            for (const el of els) {
                const r = el.getBoundingClientRect();
                if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.top > window.innerHeight + 180) continue;
                const st = window.getComputedStyle(el);
                if (st.visibility === 'hidden' || st.display === 'none' || st.opacity === '0') continue;
                el.setAttribute('data-q4-id', String(id));
                const tag = el.tagName.toLowerCase();
                let label = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name') || el.value || '').replace(/\\s+/g, ' ').trim().slice(0, 65);
                let extra = '';
                if (tag === 'a') {
                    extra = ` -> ${(el.getAttribute('href') || '').slice(0, 50)}`;
                } else if (tag === 'select') {
                    const opts = [...el.options].slice(0, 8).map(o => `${o.text.trim()}(${o.value})`).join(', ');
                    const selTxt = el.options[el.selectedIndex] ? el.options[el.selectedIndex].text.trim() : '';
                    label = el.getAttribute('name') || el.id || label;
                    extra = ` [selected="${selTxt}" options: ${opts}]`;
                } else if (el.type === 'checkbox' || el.type === 'radio') {
                    extra = ` (${el.type}, ${el.checked ? 'checked' : 'unchecked'})`;
                } else if (el.type) {
                    extra = ` (${el.type})`;
                } else if (el.getAttribute('role')) {
                    extra = ` (role=${el.getAttribute('role')})`;
                }
                if ((tag === 'input' || tag === 'textarea') && el.value && el.type !== 'password') {
                    extra += ` [val="${String(el.value).slice(0, 30)}"]`;
                }
                out.push(`[${id}] ${tag}${extra} "${label}"`);
                id++;
                if (out.length >= 100) break;
            }
            return out.join('\\n');
        }"""
        try:
            return page.evaluate(js) or "(no visible interactive elements)"
        except Exception:
            return "(could not index elements)"

    def _quick_frame(self, page):
        """Fast screenshot-only update for interactive user clicks/typing/scrolling (skips slow DOM indexing)."""
        fn, iurl = self._take_screenshot(page)
        title = ""
        try:
            title = page.title()
        except Exception:
            pass
        self.state = {"open": True, "url": page.url, "title": title, "image_url": iurl, "updated_at": time.time()}
        return {"text": f"URL: {page.url}", "image": fn, "image_url": iurl}

    def _attach_page_diagnostics(self, page):
        if getattr(page, "_madrigal_diag_attached", False):
            return
        self._diag_errs = collections.deque(maxlen=12)
        def _on_console(msg):
            try:
                if msg.type == "error":
                    self._diag_errs.append(f"console.error: {str(msg.text)[:180]}")
            except Exception:
                pass
        def _on_pageerr(err):
            try:
                self._diag_errs.append(f"pageerror: {str(err)[:180]}")
            except Exception:
                pass
        def _on_resp(resp):
            try:
                if resp.status >= 400:
                    self._diag_errs.append(f"HTTP {resp.status}: {str(resp.url)[:140]}")
            except Exception:
                pass
        try:
            page.on("console", _on_console)
            page.on("pageerror", _on_pageerr)
            page.on("response", _on_resp)
            page._madrigal_diag_attached = True
        except Exception:
            pass

    def _visual_health_audit(self, page):
        """Fast (<10ms) DOM visual-health check catching broken images, clipped text, horizontal overflow, and collapsed canvases."""
        js = """() => {
            const issues = [];
            const brokenImgs = [...document.querySelectorAll('img')].filter(i => i.complete && i.naturalWidth === 0).map(i => (i.getAttribute('src') || '').slice(0, 70));
            if (brokenImgs.length) issues.push(`${brokenImgs.length} broken <img> element(s) (naturalWidth=0): ${brokenImgs.slice(0, 3).join(', ')} — replace with local SVG/assets or working URLs`);
            const sw = document.documentElement.scrollWidth, iw = window.innerWidth;
            if (sw > iw + 4) issues.push(`Horizontal page overflow: scrollWidth=${sw}px > viewport=${iw}px`);
            const clipped = [];
            for (const el of document.querySelectorAll('h1, h2, h3, button, a, [class*="card"], [class*="badge"]')) {
                const st = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                if (r.width < 20 || r.height < 10 || st.visibility === 'hidden' || st.display === 'none') continue;
                if ((st.overflowX === 'hidden' || st.overflow === 'hidden') && el.scrollWidth > el.clientWidth + 6 && st.textOverflow !== 'ellipsis') {
                    const t = (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 35);
                    if (t) clipped.push(`"${t}" (${el.scrollWidth}px > ${el.clientWidth}px)`);
                    if (clipped.length >= 3) break;
                }
            }
            if (clipped.length) issues.push(`Clipped text detected: ${clipped.join('; ')}`);
            for (const c of document.querySelectorAll('canvas')) {
                const r = c.getBoundingClientRect();
                if (r.width < 80 || r.height < 80) {
                    issues.push(`Collapsed <canvas> (${Math.round(r.width)}x${Math.round(r.height)}px)`);
                    break;
                }
            }
            const secs = document.querySelectorAll('section');
            if (secs.length >= 3) {
                const nav = document.querySelector('header, nav');
                const nh = nav ? Math.round(nav.getBoundingClientRect().height) : 0;
                if (nh < 32) issues.push(`Missing visible navigation bar (<header>/<nav> height=${nh}px) on multi-section site`);
                const heroBtns = [...secs[0].querySelectorAll('button, a')].filter(b => b.getBoundingClientRect().height >= 28);
                const cutOff = heroBtns.find(b => b.getBoundingClientRect().bottom > window.innerHeight + 2);
                if (cutOff) issues.push(`Hero CTA "${(cutOff.innerText||'').trim().slice(0,25)}" clipped below fold (bottom=${Math.round(cutOff.getBoundingClientRect().bottom)}px > ${window.innerHeight}px) — tighten hero spacing`);
            }
            return issues;
        }"""
        try:
            return page.evaluate(js) or []
        except Exception:
            return []

    def _describe(self, page, prefix=""):
        title = page.title()
        body = compact_text(page.inner_text("body") or "", 6000)
        els = self._snapshot_interactive(page)
        fn, iurl = self._take_screenshot(page)
        self.state = {"open": True, "url": page.url, "title": title, "image_url": iurl, "updated_at": time.time()}
        head = f"{prefix}\n" if prefix else ""
        diag_blk = ""
        errs = list(getattr(self, "_diag_errs", []))
        if errs:
            self._diag_errs.clear()
            diag_blk += "\n\n[Browser Diagnostics — " + str(len(errs)) + " error(s) detected]\n" + "\n".join(f"- {e}" for e in errs[:8])
        vis_issues = self._visual_health_audit(page)
        if vis_issues:
            diag_blk += "\n\n[Browser Visual Audit — " + str(len(vis_issues)) + " layout/asset issue(s) to fix]\n" + "\n".join(f"- {v}" for v in vis_issues[:6])
        return {"text": f"{head}URL: {page.url}\nTitle: {title}{diag_blk}\n\nInteractive elements:\n{els}\n\nPage text:\n{body}", "image": fn, "image_url": iurl}

    def _locate(self, page, cmd):
        eid = cmd.get("element_id")
        if eid is not None and str(eid).strip() != "":
            return page.locator(f'[data-q4-id="{int(eid)}"]').first
        sel = cmd.get("selector") or ""
        if sel:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0:
                    return loc
            except Exception:
                pass
            return page.get_by_text(sel, exact=False).first
        raise ValueError("Provide element_id or selector")

    def _loop(self):
        from playwright.sync_api import sync_playwright
        pw = None
        ctx = None
        page = None

        def ensure_page(headless=True):
            nonlocal pw, ctx, page
            if pw is None:
                pw = sync_playwright().start()
            if ctx is None:
                exe = self._find_chromium()
                # Avoid --disable-gpu on Windows: SwiftShader CPU rendering of WebGL/Three.js pegs all CPU cores at 100%!
                ch_args = [
                    "--disable-dev-shm-usage",
                    "--disable-extensions",
                    "--disable-sync",
                    "--disable-background-networking",
                    "--mute-audio",
                ]
                if LOW_RAM_MODE:
                    ch_args.extend([
                        "--renderer-process-limit=1",
                        "--disk-cache-size=20971520",
                        "--js-flags=--max-old-space-size=256",
                        "--disable-gpu-shader-disk-cache",
                    ])
                if os.name != "nt":
                    ch_args.append("--disable-gpu")
                if os.environ.get("MADRIGAL_BROWSER_NO_SANDBOX") == "1":
                    ch_args.append("--no-sandbox")
                kw = {
                    "user_data_dir": BROWSER_PROFILE_DIR,
                    "headless": headless,
                    "viewport": {"width": 1280, "height": 720},
                    "args": ch_args,
                }
                if exe:
                    kw["executable_path"] = exe
                ctx = pw.chromium.launch_persistent_context(**kw)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                self._attach_page_diagnostics(page)
                if headless:
                    try:
                        page.emulate_media(reduced_motion="reduce")
                    except Exception:
                        pass
            elif page is None or page.is_closed():
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                self._attach_page_diagnostics(page)
            return page

        idle_ticks = 0
        while True:
            try:
                # Auto-suspend idle background Chromium after 120s (blank tab), and fully close after 240s on <=8GB (480s on >8GB)
                # to return 300-600 MB of Chromium RAM back to the OS! Relaunches seamlessly on next browser_action.
                cmd, res_q = self._q.get(timeout=120.0)
                idle_ticks = 0
            except queue.Empty:
                idle_ticks += 1
                if ctx is not None:
                    close_after = 2 if LOW_RAM_MODE else 4
                    if idle_ticks >= close_after:
                        try: ctx.close()
                        except Exception: pass
                        if pw is not None:
                            try: pw.stop()
                            except Exception: pass
                        ctx = None
                        pw = None
                        page = None
                        self.state = {"open": False, "url": "", "title": "", "image_url": "", "updated_at": time.time()}
                        gc.collect()
                    elif page is not None and not page.is_closed():
                        try:
                            if page.url and page.url != "about:blank":
                                page.goto("about:blank", timeout=3000)
                        except Exception:
                            pass
                continue
            try:
                action = cmd.get("action")
                if action == "close":
                    if ctx:
                        try: ctx.close()
                        except Exception: pass
                    ctx = None
                    page = None
                    self.state = {"open": False, "url": "", "title": "", "image_url": "", "updated_at": time.time()}
                    res_q.put({"text": "Browser closed (profile saved locally).", "image": None})
                    continue
                if action == "login_window":
                    if ctx:
                        try: ctx.close()
                        except Exception: pass
                        ctx = None
                        page = None
                    u = (cmd.get("url") or "https://studio.youtube.com").strip()
                    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", u) and not u.lower().startswith(("http://", "https://")):
                        res_q.put({"text": f"ERROR: [Security] Blocked non-http/https URL scheme in login_window: {u}", "image": None})
                        continue
                    if not u.lower().startswith(("http://", "https://")):
                        u = "https://" + u
                    parsed_u = urllib.parse.urlparse(u)
                    if parsed_u.hostname in ("127.0.0.1", "localhost", "::1") and parsed_u.port == PORT:
                        res_q.put({"text": f"ERROR: [Security] Refused to open Madrigal's own UI (port {PORT}) inside LiveBrowser. Start your preview server on a different port such as 4173, 3000, or 5173.", "image": None})
                        continue
                    p = ensure_page(headless=False)
                    p.goto(u, wait_until="domcontentloaded", timeout=25000)
                    res_q.put({"text": f"Visible login window opened at {u}. Log in directly, then close the window to resume split-screen mode with your saved session.", "image": None})
                    continue
                if action == "open":
                    url = (cmd.get("url") or "").strip()
                    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url) and not url.lower().startswith(("http://", "https://")):
                        res_q.put({"text": f"ERROR: [Security] Blocked non-http/https URL scheme: {url}", "image": None})
                        continue
                    if not url.lower().startswith(("http://", "https://")):
                        url = "https://" + url
                    parsed_u = urllib.parse.urlparse(url)
                    if parsed_u.hostname in ("127.0.0.1", "localhost", "::1") and parsed_u.port == PORT:
                        res_q.put({"text": f"ERROR: [Security] Refused to open Madrigal's own UI (port {PORT}) inside LiveBrowser. Start your preview server on a different port such as 4173, 3000, or 5173.", "image": None})
                        continue
                    if parsed_u.hostname == "169.254.169.254":
                        res_q.put({"text": "ERROR: [Security] Cloud metadata endpoint blocked.", "image": None})
                        continue
                    p = ensure_page(headless=True)
                    is_local_target = parsed_u.hostname in ("127.0.0.1", "localhost", "::1")
                    last_nav_err = None
                    for nav_try in range(3 if is_local_target else 1):
                        try:
                            p.goto(url, wait_until="domcontentloaded", timeout=25000)
                            last_nav_err = None
                            break
                        except Exception as nav_exc:
                            last_nav_err = nav_exc
                            if is_local_target and "ERR_CONNECTION_REFUSED" in str(nav_exc) and nav_try < 2:
                                time.sleep(1.5)
                                continue
                            raise
                    if last_nav_err is not None:
                        raise last_nav_err
                    try:
                        p.wait_for_load_state("networkidle", timeout=2500)
                    except Exception:
                        pass
                    time.sleep(0.25)
                    res_q.put(self._describe(p, f"Opened {p.url}"))
                    continue
                elif action == "upload_file":
                    fp = (cmd.get("file_path") or "").strip()
                    if not fp or not os.path.isfile(fp):
                        raise FileNotFoundError(f"File not found: {fp}")
                    fp_real = os.path.realpath(os.path.abspath(fp))
                    cfg_real = os.path.realpath(os.path.abspath(CONFIG_PATH))
                    data_real = os.path.realpath(os.path.abspath(DATA_DIR))
                    base_low = os.path.basename(fp_real).lower()
                    # Never trust caller-supplied workdir inside upload_file — bind strictly to server config/session workdir
                    wd_check = load_config().get("default_workdir") or BASE_DIR
                    sensitive_exts = (".pem", ".pfx", ".p12", ".key", ".kdbx", ".sqlite", ".db")
                    if (
                        fp_real == cfg_real
                        or fp_real.startswith(data_real + os.sep)
                        or base_low in (".env", "id_rsa", "id_ed25519", "config.json", "credentials", "cookies", "login data")
                        or base_low.endswith(sensitive_exts)
                    ):
                        raise PermissionError(f"[Security] Refused to upload sensitive file: {fp_real}")
                    if not _is_within_workdir(fp_real, wd_check):
                        raise PermissionError(f"[Security] Refused to upload file outside active workspace: {fp_real}")
                    p = ensure_page(headless=True)
                    sel = cmd.get("selector") or 'input[type="file"]'
                    p.locator(sel).first.set_input_files(fp_real, timeout=10000)
                    time.sleep(0.8)
                    res_q.put(self._describe(p, f"Uploaded file: {fp_real}"))
                    continue
                p = ensure_page(headless=True)
                if action == "click":
                    loc = self._locate(p, cmd)
                    loc.scroll_into_view_if_needed(timeout=4000)
                    loc.click(timeout=8000)
                    try:
                        p.wait_for_load_state("networkidle", timeout=2500)
                    except Exception:
                        pass
                    time.sleep(0.35)
                    res_q.put(self._describe(p, f"Clicked element={cmd.get('element_id') or cmd.get('selector')}"))
                elif action == "click_xy":
                    rx, ry = max(0.0, min(1.0, float(cmd.get("rx", 0.5)))), max(0.0, min(1.0, float(cmd.get("ry", 0.5))))
                    vp = p.viewport_size or {"width": 900, "height": 1200}
                    if cmd.get("double"):
                        p.mouse.dblclick(rx * vp["width"], ry * vp["height"])
                    else:
                        p.mouse.click(rx * vp["width"], ry * vp["height"])
                    time.sleep(0.22)
                    if cmd.get("fast"):
                        res_q.put(self._quick_frame(p))
                    else:
                        try:
                            p.wait_for_load_state("networkidle", timeout=1500)
                        except Exception:
                            pass
                        res_q.put(self._describe(p, f"Clicked ({rx:.2f},{ry:.2f})"))
                elif action == "type_text":
                    txt = str(cmd.get("text") or "")
                    if txt:
                        p.keyboard.insert_text(txt)
                    time.sleep(0.12)
                    res_q.put(self._quick_frame(p) if cmd.get("fast") else self._describe(p, f"Typed {len(txt)} chars"))
                elif action == "wheel":
                    dx = float(cmd.get("dx") or 0)
                    dy = float(cmd.get("dy") or 360)
                    p.mouse.wheel(dx, dy)
                    time.sleep(0.15)
                    res_q.put(self._quick_frame(p))
                elif action == "reload":
                    p.reload(wait_until="domcontentloaded", timeout=20000)
                    time.sleep(0.35)
                    res_q.put(self._quick_frame(p) if cmd.get("fast") else self._describe(p, "Reloaded"))
                elif action == "open_external":
                    u = (cmd.get("url") or (p.url if p else "") or "").strip()
                    if u and u.startswith(("http://", "https://")):
                        webbrowser.open(u)
                        res_q.put({"text": f"Opened in external browser: {u}", "image": None})
                    else:
                        res_q.put({"text": "ERROR: only http/https URLs allowed for external browser.", "image": None})
                elif action == "select":
                    loc = self._locate(p, cmd)
                    val = (cmd.get("value") or cmd.get("text") or "").strip()
                    if not val:
                        raise ValueError("Provide value or text for action=select")
                    try:
                        loc.select_option(label=val, timeout=8000)
                    except Exception:
                        loc.select_option(value=val, timeout=8000)
                    time.sleep(0.5)
                    res_q.put(self._describe(p, f"Selected '{val}' on {cmd.get('element_id') or cmd.get('selector')}"))
                elif action == "type":
                    loc = self._locate(p, cmd)
                    txt = cmd.get("text") or ""
                    tag_name = ""
                    try:
                        tag_name = (loc.evaluate("el => el.tagName.toLowerCase()") or "").strip()
                    except Exception:
                        pass
                    if tag_name == "select":
                        try:
                            loc.select_option(label=txt, timeout=8000)
                        except Exception:
                            loc.select_option(value=txt, timeout=8000)
                        time.sleep(0.5)
                        res_q.put(self._describe(p, f"Selected '{txt}' on {cmd.get('element_id') or cmd.get('selector')} (auto select_option)"))
                    else:
                        loc.fill(txt, timeout=8000)
                        if cmd.get("press_enter"):
                            p.keyboard.press("Enter")
                            time.sleep(1.0)
                        else:
                            time.sleep(0.3)
                        res_q.put(self._describe(p, f"Typed into {cmd.get('element_id') or cmd.get('selector')}"))
                elif action == "press":
                    key = cmd.get("key") or "Enter"
                    p.keyboard.press(key)
                    time.sleep(0.15 if cmd.get("fast") else 0.5)
                    res_q.put(self._quick_frame(p) if cmd.get("fast") else self._describe(p, f"Pressed key {key}"))
                elif action == "back":
                    p.go_back(wait_until="domcontentloaded", timeout=15000)
                    time.sleep(0.35)
                    res_q.put(self._quick_frame(p) if cmd.get("fast") else self._describe(p, "Navigated back"))
                elif action == "forward":
                    p.go_forward(wait_until="domcontentloaded", timeout=15000)
                    time.sleep(0.35)
                    res_q.put(self._quick_frame(p) if cmd.get("fast") else self._describe(p, "Navigated forward"))
                elif action == "scroll":
                    dy = 650 if (cmd.get("direction") or "down").lower() != "up" else -650
                    p.mouse.wheel(0, dy)
                    time.sleep(0.5)
                    res_q.put(self._describe(p, f"Scrolled {'down' if dy > 0 else 'up'}"))
                elif action == "read":
                    body = compact_text(p.inner_text("body") or "", 8000)
                    els = self._snapshot_interactive(p)
                    res_q.put({"text": f"URL: {p.url}\nTitle: {p.title()}\n\nInteractive elements:\n{els}\n\n{body}", "image": None})
                elif action == "screenshot":
                    res_q.put(self._describe(p, "Screenshot updated"))
                else:
                    res_q.put({"text": f"ERROR: unknown browser action '{action}'", "image": None})
            except Exception as e:
                res_q.put({"text": f"Browser ERROR: {type(e).__name__}: {e}", "image": None})

    def run(self, args, timeout=45):
        self._ensure_thread()
        rq = queue.Queue()
        self._q.put((args, rq))
        return rq.get(timeout=timeout)

    def close(self):
        """Cleanly terminate Playwright/Chromium when Madrigal exits (prevents orphaned 300-600 MB browser processes)."""
        if self._thread is not None and self._thread.is_alive():
            try:
                self.run({"action": "close"}, timeout=8)
            except Exception:
                pass


LIVE_BROWSER = LiveBrowser()


# ---------------- Helpers ----------------
def get_ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


_DPAPI_PREFIX = "dpapi:"


def _dpapi_encrypt(plaintext):
    """Encrypt secret string with Windows DPAPI (user-scoped). Falls back to plaintext on non-Windows."""
    s = str(plaintext or "")
    if not s or s.startswith(_DPAPI_PREFIX) or os.name != "nt":
        return s
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        raw = s.encode("utf-8")
        in_blob = DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
        out_blob = DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(in_blob), "Madrigal", None, None, None, 0x01, ctypes.byref(out_blob)
        )
        if not ok:
            return s
        try:
            enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        return _DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")
    except Exception:
        return s


def _dpapi_decrypt(value):
    s = str(value or "")
    if not s.startswith(_DPAPI_PREFIX) or os.name != "nt":
        return s
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        enc = base64.b64decode(s[len(_DPAPI_PREFIX):])
        in_blob = DATA_BLOB(len(enc), ctypes.create_string_buffer(enc, len(enc)))
        out_blob = DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
        )
        if not ok:
            return ""
        try:
            dec = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        return dec.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _transform_config_secrets(cfg, fn):
    out = dict(cfg or {})
    for k in ("api_key", "remote_linux_token"):
        if out.get(k):
            out[k] = fn(out[k])
    profs = out.get("provider_profiles")
    if isinstance(profs, dict):
        new_profs = {}
        for pk, pv in profs.items():
            if isinstance(pv, dict) and pv.get("api_key"):
                pv = dict(pv)
                pv["api_key"] = fn(pv["api_key"])
            new_profs[pk] = pv
        out["provider_profiles"] = new_profs
    return out


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
            cfg = _transform_config_secrets(cfg, _dpapi_decrypt)
        except Exception as exc:
            # Never silently overwrite a corrupt config.json — preserve a timestamped backup first.
            bak = f"{CONFIG_PATH}.corrupt.{int(time.time())}"
            try:
                shutil.copy2(CONFIG_PATH, bak)
                print(f"[WARN] Corrupt config.json backed up to {bak}: {exc}", file=sys.stderr)
            except Exception:
                print(f"[WARN] Failed to read config.json ({exc}); backup failed.", file=sys.stderr)
    return _merge_builtin_presets(cfg)


def _merge_builtin_presets(cfg):
    """Ensure all built-in presets remain present in cfg when saving/loading."""
    existing_presets = list(cfg.get("agent_presets") or [])
    existing_ids = {p.get("id") for p in existing_presets if isinstance(p, dict)}
    for dp in DEFAULT_CONFIG.get("agent_presets") or []:
        if dp.get("id") and dp["id"] not in existing_ids:
            existing_presets.append(dict(dp))
            existing_ids.add(dp["id"])
    cfg["agent_presets"] = existing_presets
    return cfg


_SECRET_MASK_PREFIX = "••••••••"
_ALLOWED_CONFIG_KEYS = {
    "provider", "base_url", "api_key", "model", "provider_profiles",
    "provider_models_cache", "model_context_limits", "model_metadata", "context_limit_mode",
    "context_limit_custom", "context_limit", "system_prompt", "temperature",
    "max_tokens", "max_steps", "default_workdir", "recent_workdirs",
    "review_policy", "terminal_policy", "browser_policy", "mcp_policy",
    "whisper_model", "theme", "accent", "font_size", "agent_presets",
    "active_preset_id", "remote_linux_url", "remote_linux_token",
    "remote_linux_enabled", "web_search_enabled", "reasoning_effort",
    "stream", "auto_compact", "auto_title", "compact_threshold",
    "smart_routing", "fast_model", "planner_model", "executor_model", "reviewer_model",
}
_UI_CACHE = {"key": None, "raw": b"", "gz": b""}
_UI_CACHE_LOCK = threading.Lock()
_USAGE_CACHE = {"ts": 0.0, "data": None}
_USAGE_CACHE_LOCK = threading.Lock()


def _atomic_write_text(path, text, encoding="utf-8"):
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    tmp = os.path.join(parent, f".{os.path.basename(path)}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding=encoding) as f:
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02 * (2 ** attempt))
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _atomic_write_json(path, obj, indent=2):
    _atomic_write_text(path, json.dumps(obj, indent=indent, ensure_ascii=False))


def _mask_secret(val):
    s = str(val or "")
    if not s:
        return ""
    if len(s) > 8:
        return _SECRET_MASK_PREFIX + s[-4:]
    return _SECRET_MASK_PREFIX


def _is_masked_secret(val):
    return isinstance(val, str) and val.startswith(_SECRET_MASK_PREFIX)


def _redact_nested_secrets(obj):
    if isinstance(obj, dict):
        res = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in ("api_key", "remote_linux_token", "secret", "password", "auth_token") and isinstance(v, str):
                res[k] = _mask_secret(v)
            else:
                res[k] = _redact_nested_secrets(v)
        return res
    if isinstance(obj, list):
        return [_redact_nested_secrets(x) for x in obj]
    return obj


def _redact_config(cfg):
    out = _redact_nested_secrets(dict(cfg or {}))
    ak = str((cfg or {}).get("api_key") or "")
    out["has_api_key"] = bool(ak)
    out["api_key"] = _mask_secret(ak)
    rlt = str((cfg or {}).get("remote_linux_token") or "")
    if "remote_linux_token" in out:
        out["has_remote_linux_token"] = bool(rlt)
        out["remote_linux_token"] = _mask_secret(rlt)
    profs = (cfg or {}).get("provider_profiles")
    if isinstance(profs, dict):
        red_profs = {}
        for k, v in profs.items():
            if isinstance(v, dict):
                pv = dict(v)
                pak = str(pv.get("api_key") or "")
                pv["has_api_key"] = bool(pak)
                pv["api_key"] = _mask_secret(pak)
                red_profs[k] = pv
            else:
                red_profs[k] = v
        out["provider_profiles"] = red_profs
    return out


def _origin_pair(url):
    p = urllib.parse.urlparse((url or "").strip())
    return (p.scheme.lower(), p.netloc.lower())


def _is_ip_blocked(ip_obj, allow_local=False):
    # Unpack IPv4-mapped IPv6 addresses (e.g. ::ffff:169.254.169.254) before every check
    if getattr(ip_obj, "ipv4_mapped", None) is not None:
        ip_obj = ip_obj.ipv4_mapped
    if ip_obj.is_multicast or ip_obj.is_unspecified:
        return True
    # Always block cloud metadata & link-local (AWS/GCP/Azure/Alibaba)
    if ip_obj.is_link_local or str(ip_obj) in ("169.254.169.254", "168.63.129.16", "100.100.100.200", "fd00:ec2::254"):
        return True
    if not allow_local and (ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_reserved):
        return True
    return False


def _validate_outbound_url(url, allow_local=False):
    import ipaddress
    import socket as _sock
    u = (url or "").strip()
    p = urllib.parse.urlparse(u)
    if p.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http/https URLs are allowed")
    host = (p.hostname or "").strip().lower()
    if not host:
        raise ValueError("URL hostname is required")
    # Always block cloud metadata hostnames even when allow_local=True
    if host in ("metadata.google.internal", "metadata.goog", "instance-data"):
        raise ValueError("Blocked cloud metadata hostname")
    if not allow_local and host in ("localhost", "localhost.localdomain"):
        raise ValueError("Blocked internal/local hostname")
    try:
        ip_direct = ipaddress.ip_address(host)
        if _is_ip_blocked(ip_direct, allow_local=allow_local):
            raise ValueError(f"Blocked IP address: {host}")
        return u
    except ValueError as e:
        if "Blocked" in str(e):
            raise
    try:
        infos = _sock.getaddrinfo(host, p.port or (443 if p.scheme.lower() == "https" else 80), proto=_sock.IPPROTO_TCP)
    except Exception as exc:
        # Fail closed on DNS errors when local/internal targets are disallowed
        if not allow_local:
            raise ValueError(f"Blocked unresolvable hostname {host}: {exc}")
        return u
    for info in infos:
        addr = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(addr.split("%")[0])
            if _is_ip_blocked(ip_obj, allow_local=allow_local):
                raise ValueError(f"Blocked target address resolved for {host}")
        except ValueError as e:
            if "Blocked" in str(e):
                raise
    return u


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_local=False):
        self.allow_local = allow_local

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_outbound_url(newurl, allow_local=self.allow_local)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _safe_open_url(req, timeout=20, allow_local=False):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    _validate_outbound_url(url, allow_local=allow_local)
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=get_ssl_context()),
        _SafeRedirectHandler(allow_local=allow_local),
    )
    return opener.open(req, timeout=timeout)


def _filter_config_updates(new_cfg, restrict_keys=False):
    if not isinstance(new_cfg, dict):
        return {}
    out = {}
    for k, v in new_cfg.items():
        if restrict_keys and k not in _ALLOWED_CONFIG_KEYS:
            continue
        out[k] = v
    return out


def save_config(new_cfg, restrict_keys=False):
    incoming = _filter_config_updates(new_cfg, restrict_keys=restrict_keys)
    with LOCK:
        cfg = dict(DEFAULT_CONFIG)
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    cfg.update(json.load(f))
            except Exception:
                pass
        # Preserve stored secrets if client echoed back masked placeholders
        for sk in ("api_key", "remote_linux_token"):
            if sk in incoming and _is_masked_secret(incoming[sk]):
                incoming[sk] = cfg.get(sk, "")
        if "provider_profiles" in incoming and isinstance(incoming["provider_profiles"], dict):
            existing_profs = cfg.get("provider_profiles") if isinstance(cfg.get("provider_profiles"), dict) else {}
            merged_profs = {}
            for pk, pv in incoming["provider_profiles"].items():
                if isinstance(pv, dict):
                    npv = dict(pv)
                    if _is_masked_secret(npv.get("api_key")):
                        old_p = existing_profs.get(pk) if isinstance(existing_profs.get(pk), dict) else {}
                        npv["api_key"] = old_p.get("api_key", "")
                    merged_profs[pk] = npv
            incoming["provider_profiles"] = merged_profs
        cfg.update(incoming)
        if "agent_presets" not in incoming:
            _merge_builtin_presets(cfg)
        _atomic_write_json(CONFIG_PATH, _transform_config_secrets(cfg, _dpapi_encrypt), indent=2)
    return cfg


def remember_workdir(path):
    """Save default_workdir and maintain up to 6 recent project folders."""
    norm = os.path.normpath(path.strip()) if path else ""
    if not norm or not os.path.isdir(norm):
        return load_config()
    cfg = load_config()
    recents = [p for p in (cfg.get("recent_workdirs") or []) if os.path.normcase(p) != os.path.normcase(norm) and os.path.isdir(p)]
    recents.insert(0, norm)
    return save_config({"default_workdir": norm, "recent_workdirs": recents[:6]})


def safe_id(val):
    return bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,98}[a-zA-Z0-9]|[a-zA-Z0-9]", val or "")) and ".." not in (val or "")


_SESSIONS_INDEX_PATH = os.path.join(DATA_DIR, "sessions_index.json")
_SESSIONS_INDEX_CACHE = {"items": None}


def _session_meta(d, sid):
    return {
        "id": sid,
        "title": d.get("title", "Untitled"),
        "mode": d.get("mode", "agent"),
        "pinned": bool(d.get("pinned", False)),
        "workdir": d.get("workdir", BASE_DIR),
        "updated_at": d.get("updated_at", ""),
        "msg_count": len(d.get("messages", [])),
    }


def _load_sessions_index_unlocked():
    if _SESSIONS_INDEX_CACHE["items"] is not None:
        return _SESSIONS_INDEX_CACHE["items"]
    if os.path.isfile(_SESSIONS_INDEX_PATH):
        try:
            with open(_SESSIONS_INDEX_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                _SESSIONS_INDEX_CACHE["items"] = data
                return data
        except Exception:
            pass
    # Build index once from existing session files
    idx = {}
    if os.path.isdir(SESSIONS_DIR):
        for fn in os.listdir(SESSIONS_DIR):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(SESSIONS_DIR, fn)
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                sid = d.get("id", fn[:-5])
                idx[sid] = _session_meta(d, sid)
            except Exception:
                continue
    _SESSIONS_INDEX_CACHE["items"] = idx
    try:
        _atomic_write_json(_SESSIONS_INDEX_PATH, idx, indent=0)
    except Exception:
        pass
    return idx


def _update_sessions_index_unlocked(session):
    idx = _load_sessions_index_unlocked()
    sid = session.get("id")
    if sid:
        idx[sid] = _session_meta(session, sid)
        try:
            _atomic_write_json(_SESSIONS_INDEX_PATH, idx, indent=0)
        except Exception:
            pass


def session_path(sid):
    if not safe_id(sid):
        raise ValueError(f"Invalid session id: {sid!r}")
    return os.path.join(SESSIONS_DIR, f"{sid}.json")


def load_session(sid):
    p = session_path(sid)
    if not os.path.exists(p):
        return None
    with LOCK:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)


def save_session(session):
    session["updated_at"] = datetime.datetime.now().isoformat()
    with LOCK:
        p = session_path(session["id"])
        _atomic_write_json(p, session, indent=None)
        _update_sessions_index_unlocked(session)
    sid = session.get("id")
    if sid:
        with JOBS_LOCK:
            if sid in JOBS:
                JOBS[sid]["msg_count"] = len(session.get("messages") or [])


def list_sessions(query=""):
    q = (query or "").strip().lower()
    items = []
    with JOBS_LOCK:
        running_ids = {k for k, v in JOBS.items() if v.get("status") == "running"}
    if not q:
        with LOCK:
            raw_idx = _load_sessions_index_unlocked()
            stale = [sid for sid in list(raw_idx.keys()) if not os.path.isfile(os.path.join(SESSIONS_DIR, f"{sid}.json"))]
            if stale:
                for sid in stale:
                    raw_idx.pop(sid, None)
                try:
                    _atomic_write_json(_SESSIONS_INDEX_PATH, raw_idx, indent=0)
                except Exception:
                    pass
            idx = dict(raw_idx)
        for sid, meta in idx.items():
            row = dict(meta)
            row["running"] = sid in running_ids
            items.append(row)
        items.sort(key=lambda x: (1 if x.get("pinned") else 0, x.get("updated_at", "")), reverse=True)
        return items
    for fn in os.listdir(SESSIONS_DIR):
        if not fn.endswith(".json"):
            continue
        p = os.path.join(SESSIONS_DIR, fn)
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
            hay = (d.get("title", "") + " " + " ".join(str(m.get("content", "")) for m in d.get("messages", []))).lower()
            if q not in hay:
                continue
            sid = d.get("id", fn[:-5])
            row = _session_meta(d, sid)
            row["running"] = sid in running_ids
            items.append(row)
        except Exception:
            continue
    items.sort(key=lambda x: (1 if x.get("pinned") else 0, x.get("updated_at", "")), reverse=True)
    return items


def session_to_markdown(session):
    lines = [f"# {session.get('title', 'Chat')}", "", f"- **Mode:** {session.get('mode', 'agent')}", f"- **Workspace:** `{session.get('workdir', '')}`", f"- **Updated:** {session.get('updated_at', '')}", ""]
    for m in session.get("messages", []):
        r = m.get("role", "")
        if r == "user":
            lines += ["## You", m.get("content", ""), ""]
        elif r == "assistant":
            lines.append("## Qwen4")
            if m.get("reasoning"):
                lines.append("<details><summary>Thinking</summary>\n\n" + m["reasoning"] + "\n\n</details>\n")
            if m.get("content"):
                lines.append(m["content"])
            for tc in m.get("tool_calls") or []:
                lines.append(f"\n> Tool: `{tc.get('function', {}).get('name', '')}({tc.get('function', {}).get('arguments', '')})`")
            lines.append("")
        elif r == "tool":
            lines.append(f"```text\n[Tool Result: {m.get('name', '')}]\n{str(m.get('content', ''))[:4000]}\n```\n")
    return "\n".join(lines)


def compact_text(text, max_chars):
    lines = [ln.rstrip() for ln in (text or "").replace("\r\n", "\n").split("\n")]
    out, blank_run = [], 0
    for ln in lines:
        if not ln.strip():
            blank_run += 1
            if blank_run <= 1:
                out.append("")
        else:
            blank_run = 0
            out.append(ln)
    cleaned = "\n".join(out).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + f"\n...[trimmed to {max_chars} chars]"
    return cleaned


def compress_image(raw_bytes, orig_name, max_dim=1280, quality=82):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 40_000_000
    orig_size = len(raw_bytes)
    with Image.open(io.BytesIO(raw_bytes)) as img:
        w, h = img.size
        if orig_size <= 220 * 1024 and max(w, h) <= max_dim:
            return raw_bytes, os.path.splitext(orig_name)[1].lower() or ".png", orig_size, orig_size, f"{w}x{h}"
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            bg.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if max(w, h) > max_dim:
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        comp = buf.getvalue()
        if len(comp) < orig_size:
            return comp, ".jpg", orig_size, len(comp), f"{w}x{h}->{img.size[0]}x{img.size[1]}"
        return raw_bytes, os.path.splitext(orig_name)[1].lower() or ".png", orig_size, orig_size, f"{w}x{h}"


def extract_pdf(filepath):
    import pymupdf
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 40_000_000
    doc = pymupdf.open(filepath)
    texts, page_images = [], []
    try:
        for idx in range(min(len(doc), 30)):
            page = doc[idx]
            t = (page.get_text("text") or "").strip()
            if t:
                texts.append(f"--- Page {idx + 1} ---\n{t}")
            elif len(page_images) < 3:
                pix = page.get_pixmap(dpi=100)
                with Image.open(io.BytesIO(pix.tobytes("png"))) as raw_img:
                    img = raw_img.convert("RGB")
                    img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                    img_name = f"pdf_{uuid.uuid4().hex[:10]}_p{idx+1}.jpg"
                    img.save(os.path.join(UPLOADS_DIR, img_name), format="JPEG", quality=78, optimize=True)
                    page_images.append(img_name)
        total_pages = len(doc)
    finally:
        doc.close()
    return compact_text("\n\n".join(texts), 18000), page_images, total_pages


def transcribe_audio_local(filepath, model_name="base"):
    global _WHISPER_MODEL, _WHISPER_MODEL_NAME, _WHISPER_LAST_USED
    from faster_whisper import WhisperModel
    mname = (model_name or "base").strip()
    with WHISPER_LOCK:
        if _WHISPER_MODEL is None or _WHISPER_MODEL_NAME != mname:
            _WHISPER_MODEL = WhisperModel(mname, device="cpu", compute_type="int8")
            _WHISPER_MODEL_NAME = mname
        _WHISPER_LAST_USED = time.time()
        try:
            segments, info = _WHISPER_MODEL.transcribe(filepath, beam_size=3, vad_filter=True)
            text = " ".join(s.text.strip() for s in segments).strip()
        except Exception:
            segments, info = _WHISPER_MODEL.transcribe(filepath, beam_size=3, vad_filter=False)
            text = " ".join(s.text.strip() for s in segments).strip()
        _WHISPER_LAST_USED = time.time()
    return text, getattr(info, "language", "")


def image_to_data_url(filename):
    if not safe_id(filename):
        return None
    fp = os.path.join(UPLOADS_DIR, filename)
    if not os.path.exists(fp):
        return None
    mime = mimetypes.guess_type(fp)[0] or "image/png"
    with open(fp, "rb") as f:
        return f"data:{mime};base64,{base64.b64encode(f.read()).decode('ascii')}"


_NATIVE_FOLDER_PICKER = None


_NATIVE_FOLDER_PICKER = None


def pick_folder_dialog(initial_dir=""):
    if _NATIVE_FOLDER_PICKER is not None:
        try:
            picked = _NATIVE_FOLDER_PICKER(initial_dir or BASE_DIR)
            if picked is not None:
                return str(picked).strip()
        except Exception:
            pass
    if callable(_NATIVE_FOLDER_PICKER):
        try:
            picked = _NATIVE_FOLDER_PICKER(initial_dir or BASE_DIR)
            if picked is not None:
                return str(picked).strip()
        except Exception:
            pass
    init_dir = initial_dir or BASE_DIR
    # Modern Windows 10/11 IFileOpenDialog folder picker via COM (path passed safely via env var, zero string interpolation)
    ps = (
        "Add-Type -TypeDefinition @'\n"
        "using System; using System.Runtime.InteropServices;\n"
        "[ComImport, Guid(\"DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7\")] class FileOpenDialogRCW {}\n"
        "[ComImport, Guid(\"42f85136-db7e-439c-85f1-e4075d135fc8\"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]\n"
        "interface IFileDialog {\n"
        "  [PreserveSig] int Show(IntPtr parent);\n"
        "  void SetFileTypes(); void SetFileTypeIndex(); void GetFileTypeIndex(); void Advise(); void Unadvise();\n"
        "  void SetOptions(uint fos); void GetOptions(out uint fos); void SetDefaultFolder(); void SetFolder([MarshalAs(UnmanagedType.Interface)] IShellItem psi);\n"
        "  void GetFolder(); void GetCurrentSelection(); void SetFileName(); void GetFileName(); void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string t);\n"
        "  void SetOkButtonLabel(); void SetFileNameLabel(); void GetResult([MarshalAs(UnmanagedType.Interface)] out IShellItem ppsi);\n"
        "}\n"
        "[ComImport, Guid(\"43826D1E-E718-42EE-BC55-A1E261C37BFE\"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]\n"
        "interface IShellItem { void BindToHandler(); void GetParent(); void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name); }\n"
        "public static class ModernFolder {\n"
        "  [DllImport(\"shell32.dll\", CharSet = CharSet.Unicode, PreserveSig = false)]\n"
        "  static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out IShellItem item);\n"
        "  public static string Pick(string initial) {\n"
        "    var dlg = (IFileDialog)new FileOpenDialogRCW();\n"
        "    dlg.SetOptions(0x20 | 0x40); // FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM\n"
        "    dlg.SetTitle(\"Select Project Folder\");\n"
        "    try { if (!string.IsNullOrEmpty(initial) && System.IO.Directory.Exists(initial)) { Guid g = new Guid(\"43826D1E-E718-42EE-BC55-A1E261C37BFE\"); IShellItem si; SHCreateItemFromParsingName(initial, IntPtr.Zero, ref g, out si); dlg.SetFolder(si); } } catch {}\n"
        "    if (dlg.Show(IntPtr.Zero) == 0) { IShellItem res; dlg.GetResult(out res); string p; res.GetDisplayName(0x80058000, out p); return p ?? \"\"; }\n"
        "    return \"\";\n"
        "  }\n"
        "}\n"
        "'@; "
        "Write-Output ([ModernFolder]::Pick($env:MADRIGAL_PICK_INIT))"
    )
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = os.environ.copy()
    env["MADRIGAL_PICK_INIT"] = str(init_dir)
    res = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-Command", ps],
        capture_output=True, text=True, timeout=180, creationflags=cflags, env=env,
    )
    return (res.stdout or "").strip()


def snapshot_folder(folder_path):
    if not os.path.isdir(folder_path):
        raise ValueError(f"Not a directory: {folder_path}")
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", "target"}
    skip_files = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "composer.lock", "Cargo.lock", "poetry.lock"}
    text_exts = {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yml", ".yaml", ".toml", ".md", ".txt", ".c", ".cpp", ".h", ".rs", ".go", ".java", ".cs", ".php", ".rb", ".sh", ".ps1", ".bat", ".html", ".css", ".sql", ".xml", ".cfg", ".ini", ".csv"}
    tree, files_content, total_chars, file_count = [], [], 0, 0
    for root, dirs, files in os.walk(folder_path):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, folder_path)
            tree.append(rel)
            file_count += 1
            if fn in skip_files or fn.endswith((".min.js", ".min.css", ".map")):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if total_chars < 18000 and (ext in text_exts or fn in {"Dockerfile", "Makefile", "README"}):
                try:
                    if os.path.getsize(fp) <= 50 * 1024:
                        with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                            chunk = f"=== FILE: {rel} ===\n{compact_text(f.read(), 2000)}\n"
                        if total_chars + len(chunk) <= 20000:
                            files_content.append(chunk)
                            total_chars += len(chunk)
                except Exception:
                    pass
            if file_count >= 500:
                tree.append("...[capped at 500]")
                break
        if file_count >= 500:
            break
    summary = f"Project Folder: {folder_path}\nFiles ({file_count}, use read_file/search_text for full contents):\n" + "\n".join(tree[:120])
    if files_content:
        summary += "\n\n" + "\n".join(files_content)
    return summary, file_count, len(files_content)


def list_workspace_tree(root_dir):
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", ".next", "dist", "build"}
    entries = []
    if not os.path.isdir(root_dir):
        return entries
    for r, dirs, files in os.walk(root_dir):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        rel_r = os.path.relpath(r, root_dir)
        if rel_r != ".":
            entries.append({"path": rel_r.replace("\\", "/"), "type": "dir"})
        for fn in sorted(files):
            fp = os.path.join(r, fn)
            try: sz = os.path.getsize(fp)
            except OSError: sz = 0
            entries.append({"path": os.path.relpath(fp, root_dir).replace("\\", "/"), "type": "file", "size": sz})
            if len(entries) >= 400:
                return entries
    return entries


def _is_within_workdir(target_path, workdir):
    """Return True if resolved realpath of target_path stays inside workdir."""
    try:
        wd_real = os.path.realpath(os.path.abspath(workdir or BASE_DIR))
        t_real = os.path.realpath(os.path.abspath(target_path))
        return os.path.commonpath([wd_real, t_real]) == wd_real
    except ValueError:
        return False


_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def resolve_path(p, workdir):
    raw = str(p or "").strip()
    if not raw:
        return os.path.normpath(workdir)
    if os.name == "nt":
        # Block UNC paths (NTLM leak risk)
        if raw.startswith(("\\\\", "//")):
            raise ValueError(f"UNC paths are blocked: {raw!r}")
        # Block drive-relative Windows paths like "C:foo" (not absolute, can escape workdir)
        if re.match(r"^[A-Za-z]:(?![\\/])", raw):
            raise ValueError(f"Drive-relative paths are blocked: {raw!r}")
        # Block NTFS Alternate Data Streams outside a drive letter prefix
        rest = raw[2:] if re.match(r"^[A-Za-z]:", raw) else raw
        if ":" in rest:
            raise ValueError(f"NTFS alternate data streams are blocked: {raw!r}")
        # Block Windows reserved device names
        for seg in re.split(r"[\\/]+", raw):
            stem = seg.split(".", 1)[0].strip().upper()
            if stem in _WIN_RESERVED_NAMES:
                raise ValueError(f"Reserved Windows device name blocked: {seg!r}")
    return raw if os.path.isabs(raw) else os.path.normpath(os.path.join(workdir, raw))


def save_checkpoint(sid, file_path, op=None, dest_path=None, tool=""):
    """Transaction-journal checkpoint before file mutations (create, overwrite, delete, move) for full /undo & /diff."""
    if not sid or not file_path or not safe_id(sid):
        return
    try:
        orig_abs = os.path.abspath(file_path)
        existed = os.path.isfile(orig_abs)
        eff_op = (op or ("overwrite" if existed else "create")).strip().lower()
        cdir = os.path.join(CHECKPOINTS_DIR, sid)
        os.makedirs(cdir, exist_ok=True)
        idx_path = os.path.join(cdir, "index.json")
        if os.path.exists(idx_path):
            with open(idx_path, "r", encoding="utf-8") as rf:
                idx = json.load(rf)
        else:
            idx = []
        snap_name = ""
        if existed and eff_op in ("overwrite", "delete"):
            snap_name = f"{len(idx):04d}_{uuid.uuid4().hex[:6]}.bak"
            shutil.copy2(orig_abs, os.path.join(cdir, snap_name))
        dest_abs = os.path.abspath(dest_path) if dest_path else ""
        dest_snap = ""
        dest_existed = bool(dest_abs and os.path.isfile(dest_abs))
        if eff_op == "move" and dest_existed:
            dest_snap = f"{len(idx):04d}_{uuid.uuid4().hex[:6]}_dst.bak"
            shutil.copy2(dest_abs, os.path.join(cdir, dest_snap))
        entry = {
            "op": eff_op,
            "path": os.path.realpath(orig_abs) if existed else orig_abs,
            "dest_path": os.path.realpath(dest_abs) if dest_existed else dest_abs,
            "existed": existed,
            "dest_existed": dest_existed,
            "snap": snap_name,
            "dest_snap": dest_snap,
            "tool": str(tool or ""),
            "ts": datetime.datetime.now().isoformat(),
        }
        idx.append(entry)
        _atomic_write_json(idx_path, idx, indent=2)
    except Exception:
        pass


def _safe_checkpoint_snap(cdir, snap_name):
    base = os.path.basename(snap_name or "")
    if not base:
        return ""
    snap_path = os.path.join(cdir, base)
    if os.path.commonpath([os.path.realpath(cdir), os.path.realpath(snap_path)]) != os.path.realpath(cdir):
        return ""
    return snap_path


def undo_last_checkpoint(sid):
    if not safe_id(sid):
        return {"ok": False, "error": "Invalid session id."}
    cdir = os.path.join(CHECKPOINTS_DIR, sid)
    idx_path = os.path.join(cdir, "index.json")
    if not os.path.exists(idx_path):
        return {"ok": False, "error": "No checkpoints to undo in this session."}
    with open(idx_path, "r", encoding="utf-8") as rf:
        idx = json.load(rf)
    if not idx:
        return {"ok": False, "error": "No checkpoints left to undo."}
    last = idx.pop()
    target_path = last.get("path") or ""
    if not target_path:
        return {"ok": False, "error": "Corrupt checkpoint entry."}
    op = (last.get("op") or ("overwrite" if last.get("snap") else "create")).strip().lower()
    cfg_real = os.path.realpath(os.path.abspath(CONFIG_PATH))
    data_real = os.path.realpath(os.path.abspath(DATA_DIR))
    t_real = os.path.realpath(os.path.abspath(target_path))
    if t_real == cfg_real or t_real.startswith(data_real + os.sep):
        return {"ok": False, "error": "Refused to undo protected Madrigal path."}

    if op == "create":
        if os.path.isfile(target_path):
            os.remove(target_path)
        _atomic_write_json(idx_path, idx, indent=2)
        return {"ok": True, "op": "create", "removed": target_path, "restored": target_path, "remaining": len(idx)}

    if op == "move":
        dest_path = last.get("dest_path") or ""
        if not dest_path:
            return {"ok": False, "error": "Corrupt move checkpoint entry."}
        if os.path.exists(dest_path):
            os.makedirs(os.path.dirname(target_path) or ".", exist_ok=True)
            shutil.move(dest_path, target_path)
        dsnap = _safe_checkpoint_snap(cdir, last.get("dest_snap"))
        if dsnap and os.path.exists(dsnap):
            os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
            shutil.copy2(dsnap, dest_path)
            os.remove(dsnap)
        _atomic_write_json(idx_path, idx, indent=2)
        return {"ok": True, "op": "move", "restored": target_path, "from": dest_path, "remaining": len(idx)}

    # overwrite / delete
    snap_path = _safe_checkpoint_snap(cdir, last.get("snap"))
    if not snap_path:
        return {"ok": False, "error": "Invalid checkpoint snapshot path."}
    if os.path.exists(snap_path):
        os.makedirs(os.path.dirname(target_path) or ".", exist_ok=True)
        shutil.copy2(snap_path, target_path)
        os.remove(snap_path)
    _atomic_write_json(idx_path, idx, indent=2)
    return {"ok": True, "op": op, "restored": target_path, "remaining": len(idx)}


def checkpoint_count(sid):
    """Return current number of transaction-journal checkpoints for a session."""
    if not sid or not safe_id(sid):
        return 0
    idx_path = os.path.join(CHECKPOINTS_DIR, sid, "index.json")
    if not os.path.exists(idx_path):
        return 0
    try:
        with open(idx_path, "r", encoding="utf-8") as rf:
            return len(json.load(rf))
    except Exception:
        return 0


def rollback_to_checkpoint(sid, target_count=None, steps=1):
    """Roll back multiple transaction-journal mutations cleanly (automated regression recovery)."""
    if not sid or not safe_id(sid):
        return {"ok": False, "error": "Invalid session id."}
    cur = checkpoint_count(sid)
    if target_count is not None:
        to_undo = max(0, cur - max(0, int(target_count)))
    else:
        to_undo = max(1, min(50, int(steps or 1)))
    undone = []
    for _ in range(to_undo):
        r = undo_last_checkpoint(sid)
        if not r.get("ok"):
            break
        undone.append({"op": r.get("op", "overwrite"), "path": r.get("restored")})
    if not undone:
        return {"ok": False, "error": "No checkpoints were rolled back.", "remaining": checkpoint_count(sid)}
    return {"ok": True, "count": len(undone), "undone": undone, "remaining": checkpoint_count(sid)}


def session_diff(sid):
    import difflib
    if not safe_id(sid):
        return "Invalid session id."
    cdir = os.path.join(CHECKPOINTS_DIR, sid)
    idx_path = os.path.join(cdir, "index.json")
    if not os.path.exists(idx_path):
        return "No file edits recorded in this session yet."
    with open(idx_path, "r", encoding="utf-8") as rf:
        idx = json.load(rf)
    if not idx:
        return "No file edits recorded in this session yet."
    # Compare earliest snapshot per file against current file on disk
    first_by_path = {}
    for item in idx:
        p = item.get("path")
        if p and p not in first_by_path:
            snap = _safe_checkpoint_snap(cdir, item.get("snap"))
            first_by_path[p] = (snap, item.get("op") or "overwrite")
    diffs = []
    for fp, (snap, op) in first_by_path.items():
        if snap and os.path.exists(snap):
            old = open(snap, "r", encoding="utf-8", errors="replace").readlines()
        elif op == "create":
            old = []
        else:
            continue
        new = open(fp, "r", encoding="utf-8", errors="replace").readlines() if os.path.isfile(fp) else []
        d = "".join(difflib.unified_diff(old, new, fromfile=f"a/{os.path.basename(fp)}", tofile=f"b/{os.path.basename(fp)}"))
        if d:
            diffs.append(d)
    return "\n".join(diffs)[:20000] or "(no net changes)"


def session_changes_structured(sid, max_lines_per_file=600):
    """Return structured per-file diff data (added/removed counts + numbered unified hunks) for the Review UI."""
    import difflib
    empty = {"total_files": 0, "total_added": 0, "total_removed": 0, "files": []}
    if not safe_id(sid):
        return empty
    cdir = os.path.join(CHECKPOINTS_DIR, sid)
    idx_path = os.path.join(cdir, "index.json")
    if not os.path.exists(idx_path):
        return empty
    try:
        with open(idx_path, "r", encoding="utf-8") as rf:
            idx = json.load(rf)
    except Exception:
        return empty
    if not idx:
        return empty
    first_by_path = collections.OrderedDict()
    for item in idx:
        p = item.get("path")
        if p and p not in first_by_path:
            snap = _safe_checkpoint_snap(cdir, item.get("snap"))
            first_by_path[p] = (snap, item.get("op") or "overwrite")
    hunk_re = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
    files_out = []
    tot_add = 0
    tot_rem = 0
    for fp, (snap, op) in first_by_path.items():
        if snap and os.path.exists(snap):
            old = open(snap, "r", encoding="utf-8", errors="replace").readlines()
        elif op == "create":
            old = []
        else:
            continue
        new = open(fp, "r", encoding="utf-8", errors="replace").readlines() if os.path.isfile(fp) else []
        udiff = list(difflib.unified_diff(old, new, fromfile=f"a/{os.path.basename(fp)}", tofile=f"b/{os.path.basename(fp)}", n=3))
        if not udiff:
            continue
        added = 0
        removed = 0
        lines = []
        old_ln = 0
        new_ln = 0
        truncated = False
        for raw in udiff[2:]:  # skip --- / +++ headers
            txt = raw.rstrip("\r\n")
            if txt.startswith("@@"):
                m = hunk_re.match(txt)
                if m:
                    old_ln = int(m.group(1))
                    new_ln = int(m.group(2))
                if len(lines) < max_lines_per_file:
                    lines.append({"type": "hunk", "old_ln": None, "new_ln": None, "text": txt})
                else:
                    truncated = True
            elif txt.startswith("+"):
                added += 1
                if len(lines) < max_lines_per_file:
                    lines.append({"type": "add", "old_ln": None, "new_ln": new_ln, "text": txt[1:]})
                else:
                    truncated = True
                new_ln += 1
            elif txt.startswith("-"):
                removed += 1
                if len(lines) < max_lines_per_file:
                    lines.append({"type": "del", "old_ln": old_ln, "new_ln": None, "text": txt[1:]})
                else:
                    truncated = True
                old_ln += 1
            elif txt.startswith("\\"):
                continue
            else:
                if len(lines) < max_lines_per_file:
                    lines.append({"type": "ctx", "old_ln": old_ln, "new_ln": new_ln, "text": txt[1:] if txt.startswith(" ") else txt})
                else:
                    truncated = True
                old_ln += 1
                new_ln += 1
        tot_add += added
        tot_rem += removed
        norm_p = fp.replace("\\", "/")
        dir_p = os.path.dirname(norm_p)
        files_out.append({
            "path": fp,
            "name": os.path.basename(fp),
            "dir": dir_p,
            "ext": os.path.splitext(fp)[1].lower(),
            "op": op,
            "added": added,
            "removed": removed,
            "truncated": truncated,
            "lines": lines,
        })
    return {
        "total_files": len(files_out),
        "total_added": tot_add,
        "total_removed": tot_rem,
        "files": files_out,
    }


_FORK_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
    ".next", ".nuxt", ".cache", "target", "madrigal_forks", ".pytest_cache",
}


def _remove_junction_safe(path):
    """Remove a Windows directory junction or symlink WITHOUT deleting target contents."""
    if not path:
        return
    try:
        if os.path.islink(path):
            os.unlink(path)
            return
        if os.name == "nt" and os.path.isdir(path):
            # Junction points have reparse point attribute (0x400)
            st = os.lstat(path)
            if getattr(st, "st_file_attributes", 0) & 0x400:
                os.rmdir(path)
    except Exception:
        pass


def _link_node_modules_safe(src_dir, dst_dir):
    """Fast junction/symlink for node_modules so forked web apps run `npm run dev` immediately without copying 500MB."""
    raw_nm = os.path.join(src_dir, "node_modules")
    if not os.path.isdir(raw_nm):
        return False
    # Resolve realpath so a fork-of-a-fork never creates a dangling junction if the intermediate fork is discarded
    src_nm = os.path.realpath(os.path.abspath(raw_nm))
    dst_nm = os.path.join(dst_dir, "node_modules")
    if not os.path.isdir(src_nm) or os.path.exists(dst_nm):
        return False
    try:
        if os.name == "nt":
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            p = subprocess.run(["cmd", "/c", "mklink", "/J", dst_nm, src_nm], capture_output=True, text=True, timeout=10, creationflags=no_win)
            return p.returncode == 0
        os.symlink(src_nm, dst_nm, target_is_directory=True)
        return True
    except Exception:
        return False


def _copy_tree_filtered(src_root, dst_root, only_changed=False, checkpoint_sid=None):
    """Copy workspace files skipping heavy/build/VCS dirs and symlinks; optionally checkpoint overwritten targets."""
    copied = []
    for r, dirs, files in os.walk(src_root):
        dirs[:] = [d for d in dirs if d not in _FORK_SKIP_DIRS and not os.path.islink(os.path.join(r, d))]
        if os.name == "nt":
            clean_dirs = []
            for d in dirs:
                dp = os.path.join(r, d)
                try:
                    if getattr(os.lstat(dp), "st_file_attributes", 0) & 0x400:
                        continue
                except Exception:
                    pass
                clean_dirs.append(d)
            dirs[:] = clean_dirs
        rel_dir = os.path.relpath(r, src_root)
        target_dir = dst_root if rel_dir == "." else os.path.join(dst_root, rel_dir)
        for fn in files:
            sp = os.path.join(r, fn)
            if os.path.islink(sp):
                continue
            dp = os.path.join(target_dir, fn)
            try:
                if only_changed and os.path.isfile(dp):
                    with open(sp, "rb") as f1, open(dp, "rb") as f2:
                        if f1.read() == f2.read():
                            continue
                os.makedirs(target_dir, exist_ok=True)
                if checkpoint_sid:
                    save_checkpoint(checkpoint_sid, dp, tool="fork_apply")
                shutil.copy2(sp, dp)
                copied.append(os.path.relpath(dp, dst_root).replace("\\", "/"))
            except Exception:
                continue
    return copied


def _create_isolated_fork_workspace(src_workdir, new_sid):
    """Create a real isolated workspace copy/worktree for a forked session so 2 UI variants never clobber each other."""
    if not src_workdir or not os.path.isdir(src_workdir) or not safe_id(new_sid):
        return None
    src_real = os.path.realpath(os.path.abspath(src_workdir))
    os.makedirs(FORKS_DIR, exist_ok=True)
    fork_dir = os.path.join(FORKS_DIR, new_sid)
    strategy = "copy"
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    if shutil.which("git"):
        try:
            chk = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=src_real, capture_output=True, text=True, timeout=8, creationflags=no_win)
            if chk.returncode == 0:
                wt = subprocess.run(["git", "worktree", "add", "--detach", fork_dir, "HEAD"], cwd=src_real, capture_output=True, text=True, timeout=25, creationflags=no_win)
                if wt.returncode == 0 and os.path.isdir(fork_dir):
                    strategy = "git_worktree"
                    # Overlay any uncommitted local edits so the fork starts from exact current state
                    _copy_tree_filtered(src_real, fork_dir, only_changed=True)
        except Exception:
            pass
    if strategy != "git_worktree":
        os.makedirs(fork_dir, exist_ok=True)
        _copy_tree_filtered(src_real, fork_dir, only_changed=False)
    linked_nm = _link_node_modules_safe(src_real, fork_dir)
    return {
        "parent_workdir": src_real,
        "fork_workdir": os.path.realpath(os.path.abspath(fork_dir)),
        "strategy": strategy,
        "linked_node_modules": linked_nm,
        "created_at": datetime.datetime.now().isoformat(),
    }


def _apply_fork_to_parent(session):
    """Apply changed files from an isolated fork workspace back into the original project (checkpointed for /undo)."""
    fm = (session or {}).get("fork_meta") or {}
    parent_wd = fm.get("parent_workdir") or ""
    fork_wd = fm.get("fork_workdir") or ""
    parent_sid = fm.get("parent_sid") or ""
    if not parent_wd or not fork_wd or not os.path.isdir(parent_wd) or not os.path.isdir(fork_wd):
        return {"ok": False, "error": "Fork workspace or parent project directory not found."}
    forks_real = os.path.realpath(os.path.abspath(FORKS_DIR))
    fork_real = os.path.realpath(os.path.abspath(fork_wd))
    if os.path.commonpath([forks_real, fork_real]) != forks_real:
        return {"ok": False, "error": "Refused: fork path outside FORKS_DIR."}
    copied = _copy_tree_filtered(fork_real, parent_wd, only_changed=True, checkpoint_sid=(parent_sid if safe_id(parent_sid) else None))
    return {"ok": True, "copied": len(copied), "files": copied[:50], "parent_workdir": parent_wd}


def _discard_fork_workspace(session):
    """Safely delete an isolated fork workspace (unlinking node_modules junction first) and remove the forked session."""
    fm = (session or {}).get("fork_meta") or {}
    parent_wd = fm.get("parent_workdir") or ""
    fork_wd = fm.get("fork_workdir") or ""
    parent_sid = fm.get("parent_sid") or ""
    strategy = fm.get("strategy") or "copy"
    sid = (session or {}).get("id") or ""
    if fork_wd and os.path.exists(fork_wd):
        forks_real = os.path.realpath(os.path.abspath(FORKS_DIR))
        fork_real = os.path.realpath(os.path.abspath(fork_wd))
        if os.path.commonpath([forks_real, fork_real]) == forks_real:
            _remove_junction_safe(os.path.join(fork_real, "node_modules"))
            if strategy == "git_worktree" and parent_wd and os.path.isdir(parent_wd) and shutil.which("git"):
                try:
                    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                    subprocess.run(["git", "worktree", "remove", "--force", fork_real], cwd=parent_wd, capture_output=True, text=True, timeout=15, creationflags=no_win)
                except Exception:
                    pass
            shutil.rmtree(fork_real, ignore_errors=True)
    if sid and safe_id(sid):
        sp = os.path.join(SESSIONS_DIR, f"{sid}.json")
        if os.path.isfile(sp):
            try:
                os.remove(sp)
            except Exception:
                pass
        with LOCK:
            idx = _load_sessions_index_unlocked()
            if idx.pop(sid, None) is not None:
                try:
                    _atomic_write_json(_SESSIONS_INDEX_PATH, idx, indent=0)
                except Exception:
                    pass
    return {"ok": True, "parent_sid": parent_sid}


def load_user_memory():
    if not os.path.isfile(MEMORY_PATH):
        return ""
    try:
        with open(MEMORY_PATH, "r", encoding="utf-8", errors="replace") as f:
            txt = compact_text(f.read(), 2500)
        return f"\n\n[Persistent User Memory]\n{txt}" if txt else ""
    except Exception:
        return ""


def append_user_memory(fact):
    fact = (fact or "").strip()
    if not fact:
        return False
    os.makedirs(DATA_DIR, exist_ok=True)
    with LOCK:
        with open(MEMORY_PATH, "a", encoding="utf-8") as f:
            f.write(f"- [{datetime.datetime.now().strftime('%Y-%m-%d')}] {fact}\n")
    return True


def load_approvals():
    with APPROVALS_LOCK:
        if not os.path.isfile(APPROVALS_PATH):
            return []
        try:
            with open(APPROVALS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []


def save_approvals(items):
    with APPROVALS_LOCK:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(APPROVALS_PATH, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2, ensure_ascii=False)


def add_approval(title, action_summary, target_url="", draft_text="", session_id=""):
    entry = {
        "id": "apr_" + uuid.uuid4().hex[:8],
        "title": (title or "Pending Action").strip()[:120],
        "action_summary": (action_summary or "").strip()[:1000],
        "target_url": (target_url or "").strip()[:500],
        "draft_text": (draft_text or "").strip()[:4000],
        "session_id": session_id or "",
        "status": "pending",
        "created_at": datetime.datetime.now().isoformat(),
        "decided_at": "",
    }
    items = load_approvals()
    items.insert(0, entry)
    save_approvals(items[:200])
    return entry


def load_schedules():
    with SCHED_LOCK:
        if not os.path.isfile(SCHEDULES_PATH):
            return []
        try:
            with open(SCHEDULES_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []


def save_schedules(items):
    with SCHED_LOCK:
        with open(SCHEDULES_PATH, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2, ensure_ascii=False)


def add_schedule(name, prompt, every_minutes, mode="agent", workdir=None):
    mins = max(1, int(every_minutes or 60))
    cfg = load_config()
    entry = {
        "id": "sch_" + uuid.uuid4().hex[:8],
        "name": (name or prompt[:36]).strip(),
        "prompt": prompt.strip(),
        "every_minutes": mins,
        "mode": mode if mode in ("chat", "agent") else "agent",
        "workdir": workdir or cfg.get("default_workdir") or BASE_DIR,
        "enabled": True,
        "last_run": 0,
        "next_run": time.time() + mins * 60,
    }
    items = load_schedules()
    items.append(entry)
    save_schedules(items)
    return entry


def _provider_headers(cfg, extra=None):
    hdrs = {}
    api_key = (cfg.get("api_key") or "").strip()
    if api_key:
        hdrs["Authorization"] = f"Bearer {api_key}"
    base = (cfg.get("base_url") or "").lower()
    if "openrouter.ai" in base or (cfg.get("provider") or "") == "openrouter":
        hdrs["HTTP-Referer"] = f"http://{HOST}:{PORT}"
        hdrs["X-Title"] = "Madrigal"
    if extra:
        hdrs.update(extra)
    return hdrs


def _is_llama_server(cfg):
    prov = (cfg.get("provider") or "").strip().lower()
    if prov == "colab":
        return True
    if prov in ("openrouter", "openai", "gemini", "groq", "deepseek", "together", "ollama", "custom"):
        return False
    base = (cfg.get("base_url") or "").lower()
    return any(k in base for k in ("trycloudflare.com", "ngrok", "localhost:8080", "127.0.0.1:8080"))


def _check_provider_health(cfg, timeout=5):
    base = (cfg.get("base_url") or "").strip().rstrip("/")
    if not base:
        return {"online": False, "error": "No API Base URL configured", "url": ""}
    if _is_llama_server(cfg):
        hu = re.sub(r"/v1/?$", "", base) + "/health"
        try:
            req = urllib.request.Request(hu, headers=_provider_headers(cfg))
            with urllib.request.urlopen(req, timeout=timeout, context=get_ssl_context()) as r:
                return {"online": r.status == 200, "url": hu, "provider": cfg.get("provider") or "colab"}
        except Exception as e:
            return {"online": False, "error": str(e), "url": hu, "provider": cfg.get("provider") or "colab"}
    mu = base + "/models"
    try:
        req = urllib.request.Request(mu, headers=_provider_headers(cfg))
        with urllib.request.urlopen(req, timeout=timeout, context=get_ssl_context()) as r:
            return {"online": r.status == 200, "url": mu, "provider": cfg.get("provider") or "custom"}
    except urllib.error.HTTPError as e:
        return {"online": False, "error": f"HTTP {e.code}: {e.reason}", "url": mu, "provider": cfg.get("provider") or "custom"}
    except Exception as e:
        return {"online": False, "error": str(e), "url": mu, "provider": cfg.get("provider") or "custom"}


_MODEL_META_TTL_SEC = 24 * 3600
_MODEL_META_CACHE = {}


def _is_dynamic_router_model(model):
    m = (model or "").strip().lower()
    return m in ("auto", "openrouter/auto") or m.endswith("/auto")


_NON_VISION_MODELS = set()
_NON_VISION_LOCK = threading.Lock()


def _is_vision_unsupported_error(err_body):
    low = (err_body or "").lower()
    return any(k in low for k in (
        "filter by image support",
        "support image input",
        "does not support image",
        "image_url",
        "vision is not supported",
        "not a multimodal model",
        "images are not supported",
        "cannot read image",
    ))


def _model_supports_vision(cfg):
    """Return False if the active model is known text-only (prevents OpenRouter 404 Filter by Image Support)."""
    if _is_llama_server(cfg):
        return False
    m = (cfg.get("model") or "").strip().lower()
    if not m:
        return True
    with _NON_VISION_LOCK:
        if m in _NON_VISION_MODELS:
            return False
    # Check cached provider metadata if present
    meta = _get_fresh_model_meta(cfg, (cfg.get("model") or "").strip())
    if isinstance(meta, dict):
        mods = meta.get("input_modalities") or (meta.get("architecture") or {}).get("input_modalities")
        if isinstance(mods, list) and mods:
            return any(str(x).lower() in ("image", "vision") for x in mods)
        modality = str(meta.get("modality") or (meta.get("architecture") or {}).get("modality") or "").lower()
        if modality and "text->" in modality and "image" not in modality:
            return False
    # Conservative known text-only coding/reasoning models (never fail when opening LiveBrowser)
    if any(k in m for k in ("nemotron", "deepseek-chat", "deepseek-reasoner", "deepseek-r1", "deepseek-v3", "qwen3-coder", "qwen2.5-coder", "devstral", "codestral")):
        if not any(v in m for v in ("vl", "vision", "omni")):
            return False
    return True


def _mark_model_non_vision(cfg):
    m = (cfg.get("model") or "").strip().lower()
    if m:
        with _NON_VISION_LOCK:
            _NON_VISION_MODELS.add(m)


def _get_fresh_model_meta(cfg, model):
    if not model:
        return None
    now = time.time()
    for src in (_MODEL_META_CACHE, cfg.get("model_metadata") or {}):
        if not isinstance(src, dict):
            continue
        entry = src.get(model)
        if isinstance(entry, dict):
            ts = float(entry.get("ts") or 0)
            if ts > 0 and (now - ts) <= _MODEL_META_TTL_SEC:
                return entry
    return None


def _infer_context_limit(model, provider=""):
    m = (model or "").strip().lower()
    p = (provider or "").strip().lower()
    # Dynamic auto-routers (e.g. openrouter/auto) can route to varied models; stay conservative
    if _is_dynamic_router_model(m):
        return 32768
    # Gemini models (1M–2M)
    if "gemini-1.5-pro" in m:
        return 2097152
    if "gemini" in m:
        return 1048576
    # OpenAI GPT-4.1 / GPT-5 / o3 / o4 / o1 / GPT-4o
    if any(k in m for k in ("gpt-4.1", "gpt-5")):
        return 1047576
    if any(k in m for k in ("o1", "o3", "o4")):
        return 200000
    if any(k in m for k in ("gpt-4o", "gpt-4-turbo", "chatgpt-4o")):
        return 128000
    if "gpt-3.5" in m:
        return 16385
    # Anthropic Claude
    if "claude" in m:
        return 200000
    # DeepSeek
    if "deepseek" in m:
        return 65536 if "r1" in m or "reasoner" in m else 128000
    # Qwen
    if "qwen3" in m or "qwen2.5" in m or "qwen4" in m:
        return 65536 if p == "colab" else 131072
    if "qwen" in m:
        return 32768 if p == "ollama" else 131072
    # Meta Llama
    if "llama-4" in m:
        return 1048576
    if any(k in m for k in ("llama-3.3", "llama-3.2", "llama-3.1")):
        return 131072
    if "llama-3" in m:
        return 8192
    # Mistral / Grok / Cohere
    if "grok" in m:
        return 131072
    if "mistral-large" in m or "codestral" in m or "pixtral" in m:
        return 128000
    if p == "colab":
        return 65536
    if p == "openrouter":
        return 128000
    return 65536


def _resolve_context_limit(cfg):
    if (cfg.get("context_limit_mode") or "auto") == "manual":
        try:
            v = int(cfg.get("context_limit") or 0)
            if v >= 2048:
                return v
        except Exception:
            pass
    model = (cfg.get("model") or "").strip()
    if _is_dynamic_router_model(model):
        return 32768
    fresh = _get_fresh_model_meta(cfg, model)
    if fresh and isinstance(fresh.get("ctx"), (int, float)) and int(fresh["ctx"]) >= 2048:
        return int(fresh["ctx"])
    cache = cfg.get("model_context_limits") or {}
    if model and isinstance(cache, dict):
        val = cache.get(model)
        if isinstance(val, (int, float)) and int(val) >= 2048:
            return int(val)
    return _infer_context_limit(model, cfg.get("provider") or "")


def _infer_max_output_tokens(model, provider=""):
    m = (model or "").strip().lower()
    p = (provider or "").strip().lower()
    if "gemini" in m:
        return 65536
    if any(k in m for k in ("gpt-5", "gpt-4.1", "o3", "o4", "o1")):
        return 32768
    if "gpt-4o" in m:
        return 16384
    if "claude" in m:
        return 16384
    if "deepseek" in m and ("r1" in m or "reasoner" in m):
        return 32768
    if "deepseek" in m:
        return 8192
    if p == "colab":
        return 8192
    return 16384


def _resolve_max_tokens(cfg, messages=None):
    if (cfg.get("max_tokens_mode") or "auto") == "manual":
        try:
            v = int(cfg.get("max_tokens") or 0)
            if v >= 256:
                return v
        except Exception:
            pass
    model_name = (cfg.get("model") or "").strip()
    fresh = _get_fresh_model_meta(cfg, model_name)
    if fresh and isinstance(fresh.get("max_output"), (int, float)) and int(fresh["max_output"]) >= 256:
        model_cap = int(fresh["max_output"])
    else:
        model_cap = _infer_max_output_tokens(model_name, cfg.get("provider") or "")
    # Inspect latest user message to adapt output budget to task complexity
    last_user = ""
    for msg in reversed(messages or []):
        if msg.get("role") == "user":
            c = msg.get("content")
            if isinstance(c, str):
                last_user = c
            elif isinstance(c, list):
                last_user = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
            break
    txt = (last_user or "").lower()
    heavy_kw = (
        "write full", "full code", "complete code", "build", "implement", "refactor", "rewrite",
        "entire", "whole file", "architecture", "report", "paper", "comprehensive", "detailed",
        "redesign", "app", "website", "dashboard", "script", "module", "fix", "debug", "analyze",
        "audit", "plan", "roadmap", "generate", "create", "/goal", "/swarm", "html", "python",
    )
    is_tool_heavy = any(msg.get("role") == "tool" for msg in (messages or [])[-6:])
    if is_tool_heavy or len(txt) > 500 or any(k in txt for k in heavy_kw):
        return model_cap
    if len(txt) > 140 or "\n" in txt:
        return min(model_cap, 16384)
    return min(model_cap, 8192)


def _config_with_effective_ctx(cfg):
    out = dict(cfg)
    out["effective_context_limit"] = _resolve_context_limit(cfg)
    out["effective_max_tokens"] = _resolve_max_tokens(cfg)
    out["model_max_output_tokens"] = _infer_max_output_tokens(cfg.get("model") or "", cfg.get("provider") or "")
    return out


def _fetch_provider_models(base_url, api_key="", provider="", timeout=12):
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("API Base URL is required")
    mu = base + "/models"
    hdrs = _provider_headers({"base_url": base, "api_key": api_key, "provider": provider})
    req = urllib.request.Request(mu, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout, context=get_ssl_context()) as r:
        data = json.loads(r.read().decode("utf-8", errors="replace"))
    raw = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    models = []
    meta = {}
    for item in (raw or []):
        if isinstance(item, dict):
            mid = item.get("id")
            if not mid:
                continue
            models.append(mid)
            ctx = (
                item.get("context_length")
                or (item.get("top_provider") or {}).get("context_length")
                or item.get("max_context_length")
                or item.get("input_token_limit")
                or item.get("inputTokenLimit")
                or item.get("context_window")
            )
            if isinstance(ctx, (int, float)) and int(ctx) >= 2048:
                meta[mid] = int(ctx)
            max_out = (
                (item.get("top_provider") or {}).get("max_completion_tokens")
                or item.get("max_completion_tokens")
                or item.get("output_token_limit")
                or item.get("outputTokenLimit")
            )
            sup_params = item.get("supported_parameters")
            if isinstance(sup_params, list):
                sup_params = [str(p).strip().lower() for p in sup_params if str(p).strip()]
            else:
                sup_params = None
            if (isinstance(ctx, (int, float)) and int(ctx) >= 2048) or (isinstance(max_out, (int, float)) and int(max_out) >= 256) or sup_params:
                _MODEL_META_CACHE[mid] = {
                    "ctx": int(ctx) if isinstance(ctx, (int, float)) and int(ctx) >= 2048 else None,
                    "max_output": int(max_out) if isinstance(max_out, (int, float)) and int(max_out) >= 256 else None,
                    "supported_parameters": sup_params,
                    "ts": time.time(),
                }
        else:
            mid = str(item)
            if mid:
                models.append(mid)
    models = sorted(set(models))
    return models, meta


def _colab_is_online(cfg, timeout=3):
    return bool(_check_provider_health(cfg, timeout=timeout).get("online"))


_RUNNING_SCHEDULES = set()
_RUNNING_SCHEDULES_LOCK = threading.Lock()
_SCHED_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="madrigal-sched")


def scheduler_loop():
    """Background daemon that fires scheduled autonomous tasks with overlap guard and bounded worker pool."""
    while True:
        time.sleep(15)
        try:
            _maybe_unload_idle_whisper()
            now = time.time()
            items = load_schedules()
            due = [sc for sc in items if sc.get("enabled", True) and now >= float(sc.get("next_run", 0))]
            if not due:
                continue
            if not _colab_is_online(load_config()):
                continue
            changed = False
            for sc in due:
                scid = sc.get("id") or sc.get("name") or ""
                with _RUNNING_SCHEDULES_LOCK:
                    if scid in _RUNNING_SCHEDULES:
                        continue
                    _RUNNING_SCHEDULES.add(scid)
                sc["last_run"] = now
                sc["next_run"] = now + max(1, int(sc.get("every_minutes", 60))) * 60
                changed = True
                sid = "s_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
                session = {
                    "id": sid,
                    "title": f"[Auto] {sc['name']}"[:52],
                    "mode": sc.get("mode", "agent"),
                    "workdir": sc.get("workdir") or BASE_DIR,
                    "created_at": datetime.datetime.now().isoformat(),
                    "updated_at": datetime.datetime.now().isoformat(),
                    "messages": [{"role": "user", "content": sc["prompt"], "attachments": [], "images": [], "ts": datetime.datetime.now().isoformat()}],
                }
                save_session(session)

                def _run_sched(_sid=sid, _mode=sc.get("mode", "agent"), _wd=sc.get("workdir") or BASE_DIR, _scid=scid):
                    try:
                        run_job(_sid, _mode, _wd)
                    finally:
                        with _RUNNING_SCHEDULES_LOCK:
                            _RUNNING_SCHEDULES.discard(_scid)

                _SCHED_POOL.submit(_run_sched)
            if changed:
                save_schedules(items)
        except Exception as exc:
            print(f"[WARN] scheduler_loop error: {type(exc).__name__}: {exc}", file=sys.stderr)


def load_project_memory(workdir):
    """Auto-load .madrigal/memory.md + MADRIGAL.md / AGENTS.md / CLAUDE.md from workspace."""
    parts = []
    if not workdir:
        return ""
    m_mem = os.path.join(workdir, ".madrigal", "memory.md")
    if os.path.isfile(m_mem):
        try:
            with open(m_mem, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read().strip()
            if txt:
                parts.append("\n\n[Project Memory: .madrigal/memory.md]\n" + compact_text(txt, 2800))
        except Exception:
            pass
    for name in ("MADRIGAL.md", "AGENTS.md", "CLAUDE.md"):
        p = os.path.join(workdir, name)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read().strip()
                if txt:
                    parts.append(f"\n\n[Project Memory: {name}]\n" + compact_text(txt, 3000))
                break
            except Exception:
                pass
    return "".join(parts)


def manage_project_memory(workdir, action, content=""):
    """Read/append/replace/clear <workdir>/.madrigal/memory.md safely within workspace."""
    act = (action or "read").strip().lower()
    if not workdir or not os.path.isdir(workdir):
        return "ERROR: invalid workspace directory"
    mdir = os.path.join(os.path.abspath(workdir), ".madrigal")
    mpath = os.path.join(mdir, "memory.md")
    if act == "read":
        if not os.path.isfile(mpath):
            return "(no .madrigal/memory.md yet)"
        with open(mpath, "r", encoding="utf-8", errors="replace") as f:
            return f.read() or "(empty)"
    if act == "clear":
        if os.path.isfile(mpath):
            os.remove(mpath)
        return "OK: cleared .madrigal/memory.md"
    txt = str(content or "").strip()
    if not txt:
        return "ERROR: content is required for append/replace"
    os.makedirs(mdir, exist_ok=True)
    if act == "append":
        existing = ""
        if os.path.isfile(mpath):
            with open(mpath, "r", encoding="utf-8", errors="replace") as f:
                existing = f.read().rstrip()
        merged = (existing + "\n- " + txt if not txt.startswith("-") else existing + "\n" + txt).strip() if existing else ("- " + txt if not txt.startswith(("#", "-")) else txt)
        if len(merged) > 6000:
            merged = merged[-6000:]
        with open(mpath, "w", encoding="utf-8", newline="\n") as f:
            f.write(merged + "\n")
        return f"OK: appended to .madrigal/memory.md ({len(merged)} chars)"
    if act == "replace":
        if len(txt) > 6000:
            txt = txt[:6000]
        with open(mpath, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt + "\n")
        return f"OK: updated .madrigal/memory.md ({len(txt)} chars)"
    return f"ERROR: unknown project_memory action '{act}'"


# ---------------- Persistent Interactive Shell Sessions (CTF / Debugger / REPL) ----------------
class InteractiveShellManager:
    """Bounded persistent interactive shell/debugger/REPL manager with background reader & auto-reap."""
    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}  # sid -> dict

    def _max_sessions(self):
        return 2 if LOW_RAM_MODE else 4

    def _reap_idle_unlocked(self):
        now = time.time()
        dead = [
            k for k, v in self._sessions.items()
            if v["proc"].poll() is not None or (now - v["last_used"]) > 600.0
        ]
        for k in dead:
            info = self._sessions.pop(k, None)
            if info:
                try: _kill_process_tree(info["proc"])
                except Exception: pass

    def _reader(self, sid, stream):
        try:
            while True:
                chunk = stream.read(1)
                if not chunk:
                    break
                with self._lock:
                    info = self._sessions.get(sid)
                    if not info:
                        break
                    buf = info["buf"]
                    buf.append(chunk)
                    if len(buf) > 32768:
                        del buf[:len(buf) - 24576]
        except Exception:
            pass

    def open_session(self, command=None, workdir=None, wait_sec=0.5):
        import shlex as _shlex
        with self._lock:
            self._reap_idle_unlocked()
            if len(self._sessions) >= self._max_sessions():
                return f"ERROR: max interactive shell sessions ({self._max_sessions()}) reached. Close one first."
        wd = workdir if (workdir and os.path.isdir(workdir)) else BASE_DIR
        cmd_str = (command or "").strip()
        if not cmd_str:
            cmd = ["powershell", "-NoLogo", "-NoProfile"] if os.name == "nt" else ["bash", "-i"]
        else:
            cmd = [t.strip('"').strip("'") if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'") else t for t in _shlex.split(cmd_str, posix=(os.name != "nt"))]
        kw = {
            "cwd": wd,
            "env": _build_child_env(None),
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 0,
        }
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kw["start_new_session"] = True
        try:
            proc = subprocess.Popen(cmd, **kw)
        except Exception as e:
            return f"ERROR: failed to open interactive session: {type(e).__name__}: {e}"
        sid = "sh_" + uuid.uuid4().hex[:6]
        with self._lock:
            self._sessions[sid] = {"id": sid, "cmd": cmd_str or cmd[0], "proc": proc, "buf": [], "last_used": time.time()}
        threading.Thread(target=self._reader, args=(sid, proc.stdout), daemon=True, name=f"madrigal-{sid}").start()
        time.sleep(max(0.05, min(3.0, float(wait_sec or 0.4))))
        out = self.read_session(sid)
        return f"OK: opened interactive session `{sid}` (pid={proc.pid}, cmd={cmd_str or cmd[0]})\n{out}".strip()

    def send(self, sid, text, wait_sec=0.6):
        with self._lock:
            info = self._sessions.get(sid)
            if not info:
                return f"ERROR: unknown shell session `{sid}`"
            proc = info["proc"]
            if proc.poll() is not None:
                return f"ERROR: session `{sid}` already exited (rc={proc.returncode})"
            info["last_used"] = time.time()
        payload = str(text or "")
        if not payload.endswith("\n"):
            payload += "\n"
        try:
            proc.stdin.write(payload)
            proc.stdin.flush()
        except Exception as e:
            return f"ERROR: write failed on `{sid}`: {e}"
        time.sleep(max(0.05, min(10.0, float(wait_sec or 0.6))))
        return self.read_session(sid)

    def read_session(self, sid):
        with self._lock:
            info = self._sessions.get(sid)
            if not info:
                return f"ERROR: unknown shell session `{sid}`"
            info["last_used"] = time.time()
            out = "".join(info["buf"])
            info["buf"].clear()
            rc = info["proc"].poll()
        status = f" [exited rc={rc}]" if rc is not None else ""
        return compact_text(out or "(no new output)", 12000) + status

    def close_session(self, sid):
        with self._lock:
            info = self._sessions.pop(sid, None)
        if not info:
            return f"ERROR: unknown shell session `{sid}`"
        try:
            if info["proc"].stdin:
                info["proc"].stdin.close()
        except Exception:
            pass
        _kill_process_tree(info["proc"])
        return f"OK: closed interactive session `{sid}`"

    def list_sessions(self):
        with self._lock:
            self._reap_idle_unlocked()
            if not self._sessions:
                return "(no active interactive shell sessions)"
            return "\n".join(
                f"{k}: pid={v['proc'].pid} cmd={v['cmd']} alive={v['proc'].poll() is None}"
                for k, v in self._sessions.items()
            )

    def close_all(self):
        with self._lock:
            items = list(self._sessions.values())
            self._sessions.clear()
        for info in items:
            try: _kill_process_tree(info["proc"])
            except Exception: pass


SHELL_SESSIONS = InteractiveShellManager()


# ---------------- Differential Stress-Tester (CP / Algorithms / Parsers) ----------------
def run_stress_test(workdir, generator_cmd, oracle_cmd, solution_cmd, iterations=100, timeout_ms=2000):
    """Run randomized differential testing: generator -> oracle vs solution, stopping on first counterexample."""
    import shlex as _shlex
    wd = workdir if (workdir and os.path.isdir(workdir)) else BASE_DIR
    iters = max(1, min(1000, int(iterations or 100)))
    t_sec = max(0.2, min(15.0, float(timeout_ms or 2000) / 1000.0))
    env = _build_child_env(None)
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    def _split(c):
        return [t.strip('"').strip("'") if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'") else t for t in _shlex.split(str(c or "").strip(), posix=(os.name != "nt"))]

    g_argv, o_argv, s_argv = _split(generator_cmd), _split(oracle_cmd), _split(solution_cmd)
    if not (g_argv and o_argv and s_argv):
        return "ERROR: generator_cmd, oracle_cmd, and solution_cmd are all required"

    def _exec(argv, stdin_data=None):
        t0 = time.perf_counter()
        p = subprocess.Popen(
            argv, cwd=wd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            creationflags=no_win if os.name == "nt" else 0,
        )
        try:
            out, err = p.communicate(input=stdin_data, timeout=t_sec)
            return p.returncode, out or "", err or "", (time.perf_counter() - t0) * 1000.0, False
        except subprocess.TimeoutExpired:
            _kill_process_tree(p)
            try: p.communicate(timeout=1)
            except Exception: pass
            return 124, "", "TIMEOUT", (time.perf_counter() - t0) * 1000.0, True

    sol_times = []
    for i in range(1, iters + 1):
        rc_g, inp, err_g, _, to_g = _exec(g_argv)
        if to_g or rc_g != 0:
            return f"ERROR: generator failed on iter #{i} (rc={rc_g}): {err_g[:300]}"
        rc_o, exp, err_o, _, to_o = _exec(o_argv, inp)
        if to_o or rc_o != 0:
            return f"ERROR: oracle failed on iter #{i} (rc={rc_o}): {err_o[:300]}\nInput:\n{inp[:600]}"
        rc_s, got, err_s, dt_s, to_s = _exec(s_argv, inp)
        sol_times.append(dt_s)
        if to_s:
            return f"[STRESS FAIL — TLE on iter #{i}/{iters} after {dt_s:.1f}ms]\nInput:\n{inp[:800]}"
        if rc_s != 0:
            return f"[STRESS FAIL — Runtime Error rc={rc_s} on iter #{i}/{iters}]\nStderr:\n{err_s[:500]}\nInput:\n{inp[:800]}"
        if got.strip().replace("\r\n", "\n") != exp.strip().replace("\r\n", "\n"):
            return (
                f"[STRESS FAIL — Mismatch on iter #{i}/{iters}]\n"
                f"Input:\n{inp[:800]}\nExpected (oracle):\n{exp[:600]}\nActual (solution):\n{got[:600]}"
            )
    avg_ms = sum(sol_times) / max(1, len(sol_times))
    max_ms = max(sol_times) if sol_times else 0.0
    return f"[STRESS PASS — {iters}/{iters} cases matched] solution avg={avg_ms:.1f}ms max={max_ms:.1f}ms"


# ---------------- Lightweight Zero-Dep JSON-RPC 2.0 LSP Client ----------------
class LSPBridge:
    """Lazy JSON-RPC 2.0 LSP bridge (pyright, typescript-language-server, gopls, rust-analyzer) with 180s idle auto-close."""
    SERVER_SPECS = {
        ".py": ("pyright-langserver", ["--stdio"]),
        ".ts": ("typescript-language-server", ["--stdio"]),
        ".tsx": ("typescript-language-server", ["--stdio"]),
        ".js": ("typescript-language-server", ["--stdio"]),
        ".go": ("gopls", []),
        ".rs": ("rust-analyzer", []),
    }

    def __init__(self):
        self._lock = threading.Lock()
        self._clients = {}  # (lang_bin, root) -> dict
        self._req_id = 1

    def _path_to_uri(self, fp):
        p = os.path.abspath(fp).replace("\\", "/")
        if not p.startswith("/"):
            p = "/" + p
        return "file://" + urllib.parse.quote(p, safe="/:")

    def _uri_to_path(self, uri):
        u = urllib.parse.unquote(str(uri or ""))
        if u.startswith("file:///"):
            u = u[8:] if (os.name == "nt" and len(u) > 9 and u[9] == ":") else u[7:]
        return u

    def _send_rpc(self, proc, payload):
        body = json.dumps(payload).encode("utf-8")
        hdr = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        proc.stdin.write(hdr + body)
        proc.stdin.flush()

    def _read_rpc(self, proc, target_id, timeout=6.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            headers = {}
            while True:
                line = proc.stdout.readline()
                if not line:
                    return None
                s = line.decode("ascii", errors="replace").strip()
                if not s:
                    break
                if ":" in s:
                    k, v = s.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            clen = int(headers.get("content-length", "0") or 0)
            if clen <= 0:
                continue
            raw = proc.stdout.read(clen)
            msg = json.loads(raw.decode("utf-8", errors="replace"))
            if msg.get("id") == target_id:
                return msg
        return None

    def _reap_idle_unlocked(self):
        now = time.time()
        for k in [k for k, v in self._clients.items() if v["proc"].poll() is not None or (now - v["last_used"]) > 180.0]:
            info = self._clients.pop(k, None)
            if info:
                try: _kill_process_tree(info["proc"])
                except Exception: pass

    def status(self):
        avail = {ext: bool(shutil.which(spec[0])) for ext, spec in self.SERVER_SPECS.items()}
        with self._lock:
            self._reap_idle_unlocked()
            running = [f"{k[0]}@{os.path.basename(k[1])}" for k in self._clients]
        return f"LSP available: {avail}\nActive servers: {running or '(none — lazy start)'}"

    def query(self, action, filepath, workdir, line=1, character=0):
        act = (action or "status").strip().lower()
        if act == "status":
            return self.status()
        if not filepath:
            return "ERROR: path is required for lsp_query"
        fp = resolve_path(filepath, workdir)
        if not os.path.isfile(fp):
            return f"ERROR: file not found: {fp}"
        ext = os.path.splitext(fp)[1].lower()
        spec = self.SERVER_SPECS.get(ext)
        if not spec or not shutil.which(spec[0]):
            # Graceful fallback to AST find_references so agent always gets an answer
            try:
                src_lines = open(fp, "r", encoding="utf-8", errors="replace").read().splitlines()
                ln_txt = src_lines[max(0, int(line) - 1)] if src_lines else ""
                m = re.findall(r"[A-Za-z_]\w+", ln_txt)
                sym = m[0] if m else ""
                if sym and act in ("definition", "references"):
                    return f"[LSP server not installed for {ext} — AST fallback for `{sym}`]\n" + find_references_in_workspace(sym, workdir)
            except Exception:
                pass
            return f"LSP server `{spec[0] if spec else ext}` not installed in PATH. Use `find_references` / `repo_map` instead."
        root = os.path.abspath(workdir or os.path.dirname(fp))
        key = (spec[0], root)
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        with self._lock:
            self._reap_idle_unlocked()
            info = self._clients.get(key)
            if not info or info["proc"].poll() is not None:
                proc = subprocess.Popen(
                    [shutil.which(spec[0])] + spec[1], cwd=root, env=_build_child_env(None),
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=no_win if os.name == "nt" else 0,
                )
                rid = self._req_id; self._req_id += 1
                self._send_rpc(proc, {"jsonrpc": "2.0", "id": rid, "method": "initialize", "params": {"processId": os.getpid(), "rootUri": self._path_to_uri(root), "capabilities": {}}})
                self._read_rpc(proc, rid, timeout=8.0)
                self._send_rpc(proc, {"jsonrpc": "2.0", "method": "initialized", "params": {}})
                info = {"proc": proc, "opened": set(), "last_used": time.time()}
                self._clients[key] = info
            info["last_used"] = time.time()
            proc = info["proc"]
            uri = self._path_to_uri(fp)
            txt = open(fp, "r", encoding="utf-8", errors="replace").read()
            if uri not in info["opened"]:
                lang_id = {".py": "python", ".ts": "typescript", ".tsx": "typescriptreact", ".js": "javascript", ".go": "go", ".rs": "rust"}.get(ext, "plaintext")
                self._send_rpc(proc, {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {"uri": uri, "languageId": lang_id, "version": 1, "text": txt}}})
                info["opened"].add(uri)
            method_map = {"definition": "textDocument/definition", "references": "textDocument/references", "hover": "textDocument/hover"}
            meth = method_map.get(act)
            if not meth:
                return f"ERROR: unsupported lsp_query action '{act}'"
            rid = self._req_id; self._req_id += 1
            params = {"textDocument": {"uri": uri}, "position": {"line": max(0, int(line) - 1), "character": max(0, int(character))}}
            if act == "references":
                params["context"] = {"includeDeclaration": True}
            self._send_rpc(proc, {"jsonrpc": "2.0", "id": rid, "method": meth, "params": params})
            resp = self._read_rpc(proc, rid, timeout=6.0)
        if not resp or resp.get("result") is None:
            return f"LSP ({spec[0]}): no {act} result at {filepath}:{line}:{character}"
        res = resp["result"]
        if act == "hover":
            c = res.get("contents")
            if isinstance(c, dict): c = c.get("value", str(c))
            return f"LSP hover ({spec[0]}):\n{str(c)[:1500]}"
        locs = res if isinstance(res, list) else [res]
        lines_out = []
        for loc in locs[:25]:
            lu = loc.get("uri") or loc.get("targetUri") or ""
            rg = loc.get("range") or loc.get("targetSelectionRange") or {}
            st_ln = (rg.get("start") or {}).get("line", 0) + 1
            lines_out.append(f"- {self._uri_to_path(lu)}:{st_ln}")
        return f"LSP {act} ({spec[0]}, {len(locs)} hit(s)):\n" + "\n".join(lines_out)

    def close_all(self):
        with self._lock:
            items = list(self._clients.values())
            self._clients.clear()
        for info in items:
            try: _kill_process_tree(info["proc"])
            except Exception: pass


LSP_BRIDGE = LSPBridge()


# ---------------- Smart Skills Library (1,800+ SKILL.md) ----------------
_STOP_WORDS = {"the", "and", "for", "with", "this", "that", "from", "into", "your", "you", "can", "will", "how", "what", "make", "add", "use", "using", "when", "need", "want", "please", "file", "code", "work"}


def _parse_frontmatter(text):
    name, desc = "", ""
    m = re.match(r"^---\s*\n([\s\S]*?)\n---", text)
    if m:
        fm = m.group(1)
        nm = re.search(r"^name:\s*(.+)$", fm, re.M)
        dm = re.search(r"^description:\s*(.+)$", fm, re.M)
        if nm: name = nm.group(1).strip().strip('"\'')
        if dm: desc = dm.group(1).strip().strip('"\'')
    return name, desc


def load_skills_index(force=False):
    global _SKILLS_INDEX
    with _SKILLS_LOCK:
        if _SKILLS_INDEX is not None and not force:
            return _SKILLS_INDEX
        cache_path = os.path.join(DATA_DIR, "skills_index_cache.json")
        dir_sig = []
        for sdir in SKILLS_DIRS:
            if os.path.isdir(sdir):
                try:
                    dir_sig.append(f"{sdir}:{int(os.path.getmtime(sdir))}:{len(os.listdir(sdir))}")
                except OSError:
                    pass
        sig_str = "|".join(dir_sig)
        if not force and os.path.isfile(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as cf:
                    cached = json.load(cf)
                if cached.get("sig") == sig_str and isinstance(cached.get("items"), dict):
                    _SKILLS_INDEX = {
                        k: {**v, "tokens": set(v.get("tokens") or [])}
                        for k, v in cached["items"].items()
                    }
                    return _SKILLS_INDEX
            except Exception:
                pass
        idx = {}
        for sdir in SKILLS_DIRS:
            if not os.path.isdir(sdir):
                continue
            for entry in os.listdir(sdir):
                skill_file = os.path.join(sdir, entry, "SKILL.md")
                if not os.path.isfile(skill_file) or entry in idx:
                    continue
                try:
                    with open(skill_file, "r", encoding="utf-8", errors="ignore") as f:
                        head = f.read(1200)
                    name, desc = _parse_frontmatter(head)
                    if not name:
                        name = entry
                    toks = {w for w in re.findall(r"[a-z0-9]{3,}", (name + " " + desc).lower()) if w not in _STOP_WORDS}
                    idx[entry] = {"id": entry, "name": name, "description": desc[:200], "path": skill_file, "tokens": toks}
                except Exception:
                    continue
        _SKILLS_INDEX = idx
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            serial = {k: {**v, "tokens": sorted(v["tokens"])} for k, v in idx.items()}
            with open(cache_path, "w", encoding="utf-8") as cf:
                json.dump({"sig": sig_str, "items": serial}, cf)
        except Exception:
            pass
        return idx


def get_skill_body(name, max_chars=3200):
    idx = load_skills_index()
    item = idx.get(name) or next((v for v in idx.values() if v["name"].lower() == name.lower()), None)
    if not item:
        return None
    try:
        with open(item["path"], "r", encoding="utf-8", errors="replace") as f:
            return compact_text(f.read(), max_chars)
    except Exception:
        return None


def match_skills(query_text, limit=2):
    """Auto-select top relevant skills by keyword + intent overlap (zero manual instructing)."""
    idx = load_skills_index()
    q_low = (query_text or "").lower()
    q_toks = {w for w in re.findall(r"[a-z0-9]{3,}", q_low) if w not in _STOP_WORDS}
    if not q_toks:
        return []
    intent_boosts = {}
    is_web_build = any(k in q_low for k in ("website", "web app", "landing page", "portfolio")) and not any(k in q_low for k in ("pentest", "exploit", "vuln", "audit", "sqli", "xss", "ctf", "hack"))
    if any(k in q_low for k in ("hack", "pentest", "vuln", "security", "audit", "owasp", "xss", "sqli", "csrf", "idor", "exploit", "auth", "hardening", "secure")) and not is_web_build:
        intent_boosts["cybersecurity-specialist"] = 4
        intent_boosts["web-sec-audit-ir"] = 4
        intent_boosts["security-auditor"] = 4
    if any(k in q_low for k in ("ctf", "flag", "cipher", "crypto", "rsa", "aes", "forensic", "pwn", "reverse", "ghidra", "elf")):
        intent_boosts["ctf-solver"] = 3
        intent_boosts["ctf-crypto"] = 2
        intent_boosts["ctf-re-forensics"] = 2
    if any(k in q_low for k in ("website", "web app", "landing page", "frontend", "css", "tailwind", "html", "ui", "ux", "design", "layout", "navbar", "hero", "dashboard", "portfolio", "responsive", "animation", "component")):
        intent_boosts["frontend-design"] = 6 if is_web_build else 5
        intent_boosts["high-end-visual-design"] = 4
        intent_boosts["design-taste-frontend"] = 4
        intent_boosts["web-design-guidelines"] = 3
        intent_boosts["ui-skills"] = 3
        if "3d" in q_low or "three.js" in q_low or "threejs" in q_low or "webgl" in q_low:
            intent_boosts["3d-web-experience"] = 7
    if any(k in q_low for k in ("react", "next.js", "nextjs", "tsx", "jsx", "vite", "typescript")):
        intent_boosts["react-patterns"] = 4
        intent_boosts["nextjs-best-practices"] = 4
    if any(k in q_low for k in ("speed", "fast", "slow", "performance", "optimize", "lighthouse", "vitals", "lcp", "cls", "inp", "bundle")):
        intent_boosts["web-performance-optimization"] = 5
        intent_boosts["performance-profiling"] = 3
    if any(k in q_low for k in ("github", "git ", "push", "commit", "branch", "repo", "pull request", " pr ", "upload to github")):
        intent_boosts["github"] = 5
        intent_boosts["smart-git-automation"] = 4
        intent_boosts["git-workflow-and-versioning"] = 3
    if any(k in q_low for k in ("vercel", "deploy", "hosting", "publish", "ship")):
        intent_boosts["vercel-deployment"] = 5
        intent_boosts["vercel-cli"] = 4
    if any(k in q_low for k in ("cloudflare", "wrangler", "worker")):
        intent_boosts["cloudflare-workers-expert"] = 4
    if "firebase" in q_low:
        intent_boosts["firebase"] = 4
    if any(k in q_low for k in ("code", "fix", "bug", "feature", "refactor", "build", "implement", "edit", "game", "app")):
        intent_boosts["autonomous-coder"] = 3
    is_cp_query = any(k in q_low for k in ("competitive programming", "codeforces", "leetcode", "icpc", "atcoder", "segment tree", "fenwick", "time limit", "subarray", "stdin", "stdout"))
    if is_cp_query:
        intent_boosts["autonomous-coder"] = 4
        intent_boosts["python-performance-optimization"] = 4

    is_web_query = any(k in q_low for k in ("website", "web app", "landing page", "frontend", "css", "tailwind", "html", "ui", "ux", "navbar", "hero", "dashboard", "portfolio", "responsive", "component"))
    wants_video = any(k in q_low for k in ("video", "film", "movie", "cinema", "remotion", "youtube", "tiktok", "shorts", "podcast", "audio edit", "montage", "storyboard"))
    off_domain_video_terms = ("video", "film", "director", "remotion", "podcast", "youtube", "tiktok", "shorts", "movie", "cinema")
    # Vendor/platform/framework-specific skills must NEVER auto-trigger unless the user explicitly mentions that platform
    vendor_gates = (
        "netlify", "vercel", "cloudflare", "aws", "azure", "gcp", "firebase", "supabase",
        "shopify", "odoo", "stripe", "twilio", "slack", "discord", "telegram", "notion",
        "jira", "linear", "hubspot", "salesforce", "wordpress", "expo", "flutter", "swiftui",
        "android", "ios", "macos", "godot", "unity", "unreal", "minecraft", "kubernetes",
        "k8s", "terraform", "helm", "istio", "grafana", "prometheus", "datadog", "sentry",
        "posthog", "clerk", "neon", "convex", "drizzle", "prisma", "rails", "django",
        "laravel", "nestjs", "angular", "svelte", "astro", "nuxt", "remotion", "threejs",
        "gsap", "figma", "canva", "obsidian", "n8n", "zapier", "apify", "kling", "huggingface",
        "colab", "makepad", "avalonia", "webflow", "airtable", "clickup", "asana", "trello",
    )

    scored = []
    local_custom = {"ctf-solver", "autonomous-coder", "cybersecurity-specialist", "web-sec-audit-ir", "ctf-crypto", "ctf-re-forensics"}
    for sid, info in idx.items():
        sid_low = sid.lower()
        overlap = len(q_toks & info["tokens"])
        boost = intent_boosts.get(sid, 0)
        if is_web_query and not wants_video and any(t in sid_low for t in off_domain_video_terms):
            continue
        if is_cp_query and sid_low in ("failure-engineer", "chaos-engineer", "demo-breaker"):
            continue
        # Gate vendor/platform skills behind explicit mention in user prompt
        sid_parts = set(re.split(r"[-_]", sid_low))
        if any(v in sid_parts and v not in q_low for v in vendor_gates):
            continue
        if overlap < 2 and sid_low not in q_low and boost < 3:
            continue
        score = overlap + boost + (3 if sid_low in q_low else 0) + (2 if sid in local_custom and overlap >= 1 else 0)
        scored.append((score, boost, overlap, sid, info))
    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return [{**x[4], "_score": x[0], "_boost": x[1], "_overlap": x[2]} for x in scored[:limit]]


def build_auto_skills_block(query_text, explicit_skill=None):
    if explicit_skill:
        body = get_skill_body(explicit_skill, 4000)
        if body:
            return f"\n\n[Active Skill: {explicit_skill}]\n{body}"
    cfg = load_config()
    if cfg.get("auto_skills") is False:
        return ""
    q_low = (query_text or "").lower()
    # Strict prompt-noise gate: auto-inject at most 1 genuinely high-signal skill
    # (honor strong intent boosts >= 4 so domain skills like frontend-design don't get dropped on low literal overlap).
    matched = match_skills(query_text, limit=5)
    if not matched:
        return ""
    idx = load_skills_index()
    q_toks = {w for w in re.findall(r"[a-z0-9]{3,}", q_low) if w not in _STOP_WORDS}
    chosen = None
    for info in matched:
        sid = info.get("id") if isinstance(info, dict) else str(info)
        overlap = info.get("_overlap") if isinstance(info, dict) and "_overlap" in info else len(q_toks & idx.get(sid, {}).get("tokens", set()))
        boost = int(info.get("_boost", 0)) if isinstance(info, dict) else 0
        exact_hit = sid.lower() in q_low
        if exact_hit or boost >= 4 or overlap >= 2:
            chosen = sid
            break
    if not chosen:
        return ""
    body = get_skill_body(chosen, 1600)
    if not body:
        return ""
    return f"\n\n[Auto-Triggered Skill: {chosen}]\n{body}"


def ensure_mcp_config():
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.isfile(MCP_CONFIG_PATH):
        with open(MCP_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_MCP_CONFIG, f, indent=2)
    try:
        with open(MCP_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"max_tools": 25, "servers": {}}


def _build_minimal_mcp_env(extra_env=None):
    """Build a least-privilege environment for third-party MCP subprocesses."""
    allow = (
        "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
        "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES",
        "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
        "LANG", "LC_ALL", "LC_CTYPE", "TERM", "SSL_CERT_FILE", "SSL_CERT_DIR",
        "NODE_OPTIONS", "PYTHONIOENCODING", "PYTHONUTF8",
    )
    env = {}
    for k in allow:
        val = os.environ.get(k)
        if val is not None:
            env[k] = val
    for k, v in (extra_env or {}).items():
        env[str(k)] = str(v)
    return env


class MCPClient:
    """Minimal zero-dependency MCP JSON-RPC 2.0 client (stdio or HTTP)."""

    def __init__(self, name, cfg):
        self.name = name
        self.cfg = cfg
        self.proc = None
        self.lock = threading.Lock()
        self.req_id = 0
        self.tools = []
        self.error = ""
        self.connected = False

    def _next_id(self):
        self.req_id += 1
        return self.req_id

    def _rpc_http(self, method, params=None, notify=False):
        url = self.cfg.get("url", "").strip()
        _validate_outbound_url(url, allow_local=True)
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not notify:
            payload["id"] = self._next_id()
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        headers.update(self.cfg.get("headers") or {})
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        with _safe_open_url(req, timeout=20, allow_local=True) as r:
            body = r.read(4 * 1024 * 1024).decode("utf-8", errors="replace").strip()
        if notify or not body:
            return {}
        return json.loads(body)

    def _rpc_stdio(self, method, params=None, notify=False, timeout=60):
        if not self.proc or self.proc.poll() is not None:
            raise RuntimeError("MCP stdio process not running")
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        rid = None if notify else self._next_id()
        if rid is not None:
            payload["id"] = rid
        line = json.dumps(payload) + "\n"
        self.proc.stdin.write(line)
        self.proc.stdin.flush()
        if notify:
            return {}
        deadline = time.time() + timeout
        while time.time() < deadline:
            resp_line = self.proc.stdout.readline()
            if not resp_line:
                raise RuntimeError("MCP server closed stdout")
            resp_line = resp_line.strip()
            if not resp_line:
                continue
            try:
                msg = json.loads(resp_line)
            except Exception:
                continue
            if msg.get("id") == rid:
                return msg
        raise TimeoutError(f"MCP '{self.name}' timed out on {method}")

    def _rpc(self, method, params=None, notify=False):
        if self.cfg.get("url"):
            return self._rpc_http(method, params, notify=notify)
        return self._rpc_stdio(method, params, notify=notify)

    def connect(self):
        with self.lock:
            self.error = ""
            self.connected = False
            self.tools = []
            try:
                if not self.cfg.get("url"):
                    raw_bin = self.cfg.get("command", "")
                    if not raw_bin:
                        raise ValueError("Missing 'command' or 'url'")
                    resolved = shutil.which(raw_bin) or raw_bin
                    cmd = [resolved] + list(self.cfg.get("args") or [])
                    env = _build_minimal_mcp_env(self.cfg.get("env"))
                    self.proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=env,
                        shell=False,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                init = self._rpc("initialize", {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "madrigal", "version": "1.0"},
                })
                if "error" in init:
                    raise RuntimeError(str(init["error"]))
                try:
                    self._rpc("notifications/initialized", {}, notify=True)
                except Exception:
                    pass
                tl = self._rpc("tools/list", {})
                if "error" in tl:
                    raise RuntimeError(str(tl["error"]))
                self.tools = (tl.get("result") or {}).get("tools") or []
                self.connected = True
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                self.close_unlocked()
        return self.connected

    def call_tool(self, tool_name, arguments):
        with self.lock:
            if not self.connected:
                return f"ERROR: MCP server '{self.name}' is not connected ({self.error})"
            resp = self._rpc("tools/call", {"name": tool_name, "arguments": arguments or {}})
            if "error" in resp:
                return f"ERROR: {json.dumps(resp['error'])}"
            content = (resp.get("result") or {}).get("content") or []
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(item.get("text", ""))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            return compact_text("\n".join(parts) or "(empty MCP response)", 12000)

    def close_unlocked(self):
        if self.proc:
            try:
                if os.name == "nt":
                    # Kill full Windows process tree so npx.cmd child node.exe never leaks
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                    )
                else:
                    self.proc.terminate()
                    self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        self.connected = False

    def close(self):
        with self.lock:
            self.close_unlocked()


class MCPManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._clients = {}
        self._tool_map = {}  # prefixed_name -> (client, raw_tool_name, schema_dict)
        self._loaded = False

    def _safe_name(self, s):
        return re.sub(r"[^a-zA-Z0-9_]", "_", str(s or ""))[:28]

    def reload(self):
        cfg = ensure_mcp_config()
        max_tools = max(1, min(60, int(cfg.get("max_tools", 25))))
        servers = cfg.get("servers") or {}
        with self._lock:
            for c in self._clients.values():
                c.close()
            self._clients = {}
            self._tool_map = {}
            for sname, scfg in servers.items():
                if not isinstance(scfg, dict) or not scfg.get("enabled"):
                    continue
                cli = MCPClient(sname, scfg)
                cli.connect()
                self._clients[sname] = cli
                if cli.connected:
                    for t in cli.tools:
                        if len(self._tool_map) >= max_tools:
                            break
                        raw_tname = t.get("name", "")
                        if not raw_tname:
                            continue
                        pname = f"mcp__{self._safe_name(sname)}__{self._safe_name(raw_tname)}"[:64]
                        schema = {
                            "type": "function",
                            "function": {
                                "name": pname,
                                "description": f"[MCP:{sname}] " + (t.get("description") or raw_tname)[:280],
                                "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
                            },
                        }
                        self._tool_map[pname] = (cli, raw_tname, schema)
            self._loaded = True
        return self.status()

    def _rebuild_tools_unlocked(self, max_tools):
        self._tool_map = {}
        for sname, cli in self._clients.items():
            if not (cli and cli.connected):
                continue
            for t in cli.tools:
                if len(self._tool_map) >= max_tools:
                    return
                raw_tname = t.get("name", "")
                if not raw_tname:
                    continue
                pname = f"mcp__{self._safe_name(sname)}__{self._safe_name(raw_tname)}"[:64]
                schema = {
                    "type": "function",
                    "function": {
                        "name": pname,
                        "description": f"[MCP:{sname}] " + (t.get("description") or raw_tname)[:280],
                        "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
                    },
                }
                self._tool_map[pname] = (cli, raw_tname, schema)

    def set_enabled(self, name, enabled, scfg=None):
        """Fast targeted toggle: only connects/disconnects the single server (never restarts others!)."""
        cfg = ensure_mcp_config()
        max_tools = max(1, min(60, int(cfg.get("max_tools", 25))))
        if scfg is None:
            scfg = (cfg.get("servers") or {}).get(name) or {}
        if not enabled:
            old = None
            with self._lock:
                old = self._clients.pop(name, None)
                self._rebuild_tools_unlocked(max_tools)
            if old:
                old.close()
            return self.status()
        # Connect outside global lock so GET /api/mcp and other toggles stay instant!
        cli = MCPClient(name, scfg)
        cli.connect()
        old = None
        with self._lock:
            old = self._clients.get(name)
            self._clients[name] = cli
            self._rebuild_tools_unlocked(max_tools)
            self._loaded = True
        if old:
            old.close()
        return self.status()

    def ensure_loaded(self):
        if not self._loaded:
            self.reload()

    def ensure_loaded_async(self):
        if not self._loaded:
            self._loaded = True
            threading.Thread(target=self.reload, daemon=True).start()

    def get_openai_tools(self):
        self.ensure_loaded()
        with self._lock:
            return [entry[2] for entry in self._tool_map.values()]

    def has_tool(self, name):
        self.ensure_loaded()
        with self._lock:
            return name in self._tool_map

    def get_lazy_index(self):
        """Return compact {server_name: [tool_name, ...]} with zero JSON schemas and zero blocking connect."""
        if not self._loaded:
            self.ensure_loaded_async()
        out = {}
        with self._lock:
            for sname, cli in self._clients.items():
                if cli and cli.connected and cli.tools:
                    out[sname] = [t.get("name", "") for t in cli.tools if t.get("name")]
        return out

    def describe_tool(self, server, tool):
        self.ensure_loaded()
        with self._lock:
            cli = self._clients.get(server)
            if not cli or not cli.connected:
                return f"ERROR: MCP server '{server}' is not connected. Call manage_mcp(action='enable', name='{server}') first."
            for t in cli.tools:
                if t.get("name") == tool:
                    return json.dumps({
                        "server": server,
                        "name": t.get("name"),
                        "description": t.get("description") or "",
                        "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
                    }, indent=2)
        avail = [t.get("name", "") for t in cli.tools if t.get("name")]
        return f"ERROR: tool '{tool}' not found on '{server}'. Available: {', '.join(avail[:30])}"

    def call_server_tool(self, server, tool, args):
        self.ensure_loaded()
        with self._lock:
            cli = self._clients.get(server)
        if not cli or not cli.connected:
            return f"ERROR: MCP server '{server}' is not connected. Call manage_mcp(action='enable', name='{server}') first."
        return cli.call_tool(tool, args if isinstance(args, dict) else {})

    def call_tool(self, name, args):
        self.ensure_loaded()
        with self._lock:
            entry = self._tool_map.get(name)
        if not entry:
            return f"ERROR: unknown MCP tool '{name}'"
        cli, raw_tname, _ = entry
        return cli.call_tool(raw_tname, args)

    def status(self):
        cfg = ensure_mcp_config()
        servers = cfg.get("servers") or {}
        out = []
        with self._lock:
            for sname, scfg in servers.items():
                cli = self._clients.get(sname)
                out.append({
                    "name": sname,
                    "enabled": bool(isinstance(scfg, dict) and scfg.get("enabled")),
                    "connected": bool(cli and cli.connected),
                    "description": (scfg or {}).get("description", "") if isinstance(scfg, dict) else "",
                    "tools": len(cli.tools) if (cli and cli.connected) else 0,
                    "error": cli.error if cli else "",
                })
            active_tools = list(self._tool_map.keys())
        return {
            "config_path": MCP_CONFIG_PATH,
            "servers": out,
            "active_tools": active_tools,
            "max_tools": int(cfg.get("max_tools", 25)),
            "runtimes": {
                "npx": bool(shutil.which("npx")),
                "uvx": bool(shutil.which("uvx")),
                "python": bool(shutil.which("python") or shutil.which("python3")),
            },
        }

    def close_all(self):
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
            self._tool_map.clear()
        for cli in clients:
            try:
                cli.close()
            except Exception:
                pass


MCP_MANAGER = MCPManager()


_LINUX_ENV_CACHE = {"ts": 0.0, "val": None}
_BG_TASKS = {}
_BG_LOCK = threading.Lock()


def detect_linux_env(force=False):
    """Detect native Linux bash (Colab/Linux) or usable WSL2 Linux distros (Windows). Cached 5 min."""
    if os.name != "nt":
        return {"available": True, "mode": "bash", "distros": ["native-linux"], "default": "native-linux"}
    now = time.time()
    if not force and _LINUX_ENV_CACHE["val"] is not None and (now - _LINUX_ENV_CACHE["ts"]) < 300.0:
        return _LINUX_ENV_CACHE["val"]
    wsl_bin = shutil.which("wsl")
    if not wsl_bin:
        val = {"available": False, "mode": "none", "distros": [], "default": ""}
        _LINUX_ENV_CACHE["ts"] = now
        _LINUX_ENV_CACHE["val"] = val
        return val
    try:
        r = subprocess.run(
            [wsl_bin, "-l", "-q"],
            capture_output=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw = r.stdout.decode("utf-16-le", errors="ignore") if b"\x00" in r.stdout else r.stdout.decode("utf-8", errors="replace")
        distros = [ln.strip().lstrip("\ufeff") for ln in raw.splitlines() if ln.strip() and "docker-desktop" not in ln.lower()]
        if distros:
            val = {"available": True, "mode": "wsl", "distros": distros, "default": distros[0]}
        else:
            val = {"available": False, "mode": "wsl-no-distro", "distros": [], "default": ""}
    except Exception:
        val = {"available": False, "mode": "none", "distros": [], "default": ""}
    _LINUX_ENV_CACHE["ts"] = now
    _LINUX_ENV_CACHE["val"] = val
    return val


def start_background_command(command, workdir=None):
    """Launch a dev server/watcher detached, reaping duplicate servers in the same workdir so RAM/CPU never pile up."""
    cmd_text = str(command or "").strip()
    if not cmd_text:
        return "ERROR: empty command"
    wd = workdir if (workdir and os.path.isdir(workdir)) else BASE_DIR
    # Prevent duplicate dev servers (e.g. multiple `next dev`/`vite` piling up 4+ GB RAM & 100% CPU)
    wd_norm = os.path.realpath(os.path.abspath(wd)).lower()
    to_kill = []
    running_all = []
    with _BG_LOCK:
        for old_tid, info in list(_BG_TASKS.items()):
            if info["proc"].poll() is None:
                old_wd = os.path.realpath(os.path.abspath(info.get("cwd") or "")).lower()
                if old_wd == wd_norm:
                    to_kill.append(old_tid)
                else:
                    running_all.append((info.get("started", 0), old_tid))
    if len(running_all) >= 3:
        running_all.sort()
        for _, old_tid in running_all[: len(running_all) - 2]:
            to_kill.append(old_tid)
    for old_tid in to_kill:
        try:
            manage_bg_task("kill", old_tid)
        except Exception:
            pass
    os.makedirs(SCRATCH_DIR, exist_ok=True)
    tid = "bg_" + uuid.uuid4().hex[:6]
    log_path = os.path.join(SCRATCH_DIR, f"{tid}.log")
    log_f = open(log_path, "w", encoding="utf-8", errors="replace")
    try:
        bg_env = os.environ.copy()
        bg_env["PYTHONUNBUFFERED"] = "1"
        if os.name == "nt":
            cflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", cmd_text],
                cwd=wd, env=bg_env, stdout=log_f, stderr=subprocess.STDOUT,
                creationflags=cflags,
            )
        else:
            proc = subprocess.Popen(
                ["bash", "-lc", cmd_text],
                cwd=wd, env=bg_env, stdout=log_f, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except Exception as exc:
        log_f.close()
        return f"ERROR: failed to launch background command: {type(exc).__name__}: {exc}"
    with _BG_LOCK:
        _BG_TASKS[tid] = {"id": tid, "cmd": cmd_text, "cwd": wd, "proc": proc, "log": log_path, "started": time.time(), "log_f": log_f}
    # Smart readiness poll: return early as soon as a local URL/ready banner appears or process exits (max 8s for Next.js/Vite)
    tail = ""
    ready_url = ""
    deadline = time.time() + 8.0
    min_wait = time.time() + 0.6
    rc = None
    while time.time() < deadline:
        rc = proc.poll()
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as rf:
                tail = rf.read()[-2500:].strip()
        except Exception:
            tail = ""
        if rc is not None:
            break
        m_loc = re.search(r"https?://(?:localhost|127\.0\.0\.1):\d+(?:/[^\s]*)?", tail)
        if m_loc:
            ready_url = m_loc.group(0).rstrip(".,);")
            if time.time() >= min_wait:
                break
        elif ("serving http" in tail.lower() or "listening on" in tail.lower() or "ready in" in tail.lower()) and time.time() >= min_wait:
            break
        time.sleep(0.25)
    if rc is not None:
        return f"Background task {tid} exited immediately (exit_code={rc}):\n{tail or '(no output)'}"
    ready_hint = f"\n[Dev Server Ready at {ready_url}] Call browser_action(action='open', url='{ready_url}') NOW." if ready_url else ""
    return f"OK: started background task `{tid}` (pid={proc.pid})\nLog: {log_path}\nUse bg_task(action='logs'|'kill', task_id='{tid}') to inspect or stop.\nInitial output:\n{tail or '(starting up...)'}{ready_hint}"


def manage_bg_task(action, task_id=""):
    act = (action or "").strip().lower()
    if act == "list":
        with _BG_LOCK:
            if not _BG_TASKS:
                return "No background tasks."
            lines = []
            for tid, info in _BG_TASKS.items():
                rc = info["proc"].poll()
                st = "running" if rc is None else f"exited({rc})"
                lines.append(f"- {tid} [{st}] pid={info['proc'].pid}: {info['cmd'][:80]}")
            return "\n".join(lines)
    with _BG_LOCK:
        info = _BG_TASKS.get(task_id)
    if not info:
        return f"ERROR: unknown background task '{task_id}'"
    if act == "logs":
        rc = info["proc"].poll()
        st = "running" if rc is None else f"exited({rc})"
        try:
            with open(info["log"], "r", encoding="utf-8", errors="replace") as rf:
                txt = rf.read()[-4000:].strip()
        except Exception as e:
            txt = f"(could not read log: {e})"
        nudge = ""
        if rc is None and txt:
            m_loc = re.search(r"https?://(?:localhost|127\.0\.0\.1):\d+(?:/[^\s]*)?", txt)
            if m_loc:
                lu = m_loc.group(0).rstrip(".,);")
                nudge = f"\n\n[Dev Server Ready at {lu}] Call browser_action(action='open', url='{lu}') NOW so the user sees the running app live in the split-screen browser."
        return f"Task `{task_id}` [{st}] pid={info['proc'].pid}:\n{txt or '(no output yet)'}{nudge}"
    if act == "kill":
        proc = info["proc"]
        if proc.poll() is None:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                        capture_output=True, timeout=5,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                else:
                    import signal as _sig
                    os.killpg(os.getpgid(proc.pid), _sig.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        try:
            info["log_f"].close()
        except Exception:
            pass
        with _BG_LOCK:
            _BG_TASKS.pop(task_id, None)
            # Prune old exited tasks so _BG_TASKS cannot grow unboundedly
            if len(_BG_TASKS) > 50:
                dead = [k for k, v in _BG_TASKS.items() if v["proc"].poll() is not None]
                for k in dead[:-20]:
                    old = _BG_TASKS.pop(k, None)
                    if old:
                        try:
                            old["log_f"].close()
                        except Exception:
                            pass
        return f"OK: stopped background task `{task_id}` (pid={proc.pid})"
    return f"ERROR: unknown bg_task action '{act}' (use list, logs, kill)"


def _win_to_wsl_path(path):
    p = os.path.abspath(path or BASE_DIR)
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if m:
        return f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/")
    return p


def _run_remote_colab_linux(command, cfg, timeout=60):
    r_url = (cfg.get("remote_linux_url") or "").strip().rstrip("/")
    r_tok = (cfg.get("remote_linux_token") or "").strip()
    if not r_url or not r_tok:
        return {
            "ok": False, "exit_code": 1, "shell": "colab",
            "output": "Remote Colab Linux not configured. Set 'Remote Linux URL' (https://...) and 'Remote Linux Token' in Settings.",
        }
    if not r_url.lower().startswith("https://"):
        return {"ok": False, "exit_code": 1, "shell": "colab", "output": "ERROR: [Security] Remote Linux URL must use https:// to protect X-Madrigal-Token."}
    try:
        _validate_outbound_url(r_url, allow_local=False)
    except ValueError as exc:
        return {"ok": False, "exit_code": 1, "shell": "colab", "output": f"ERROR: [Security] {exc}"}
    target = r_url + "/api/terminal/run"
    payload = json.dumps({"command": command, "shell": "bash", "workdir": "/content/ctf_lab", "timeout": timeout}).encode("utf-8")
    req = urllib.request.Request(
        target, data=payload,
        headers={"Content-Type": "application/json", "X-Madrigal-Token": r_tok, "Origin": r_url},
        method="POST",
    )
    try:
        with _safe_open_url(req, allow_local=False, timeout=min(125, timeout + 10)) as r:
            res = json.loads(r.read(2 * 1024 * 1024).decode("utf-8", errors="replace"))
            res["shell"] = "colab-linux"
            return res
    except Exception as e:
        return {"ok": False, "exit_code": 1, "shell": "colab-linux", "output": f"Remote Colab Linux unreachable ({type(e).__name__}: {e})"}


def _command_needs_approval(command, policy):
    """Heuristic approval gate (NOT an OS sandbox — use Request Review for strict control)."""
    pol = (policy or "auto_safe").strip().lower()
    if pol == "turbo":
        return False
    if pol in ("always_ask", "request_review"):
        return True
    cmd = (command or "").lower()
    risky_patterns = (
        "rm -rf", "rm -fr", "rm ", "remove-item", "del ", "del/", "erase ",
        "rmdir ", "rd /s", "format ", "mkfs", "dd if=", "shutdown", "reboot",
        "git push --force", "git push -f", "git reset --hard", "git clean", "git checkout --",
        "curl ", "wget ", "irm ", "iwr ", "invoke-webrequest", "invoke-restmethod",
        "invoke-expression", "iex ", "| sh", "| bash", "chmod 777", "start-process",
        "powershell -enc", "powershell -e ", "powershell -c", "powershell -command",
        "pwsh -c", "pwsh -enc", "certutil", "bitsadmin",
        "python -c", "python3 -c", "py -c", "node -e", "node --eval", "ruby -e", "perl -e",
        "shutil.rmtree", "os.remove", "os.unlink", "fs.rm", "fs.unlink", "rimraf",
        "set-content", "clear-content", "drop table", "drop database", "truncate table",
        "reg delete", "net user", "icacls ", "takeown ", "schtasks ", "sc delete",
        "taskkill /f", "stop-process", "npm publish", "twine upload",
    )
    return any(p in cmd for p in risky_patterns)


def _kill_process_tree(proc):
    """Force-kill a subprocess and its entire child tree (prevents Windows pipe hangs & orphan leaks)."""
    if proc is None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            import signal
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _build_child_env(env=None):
    """Build child subprocess env with safe Node V8 heap cap on <=8GB low-RAM devices."""
    if not LOW_RAM_MODE:
        return env
    e = dict(os.environ if env is None else env)
    node_opts = e.get("NODE_OPTIONS", "")
    if "--max-old-space-size" not in node_opts:
        e["NODE_OPTIONS"] = (node_opts + " --max-old-space-size=512").strip()
    return e


def _run_subprocess_bounded(cmd, cwd=None, env=None, timeout=60):
    """Run a subprocess with strict timeout and full process-tree cleanup on timeout."""
    kw = {
        "cwd": cwd,
        "env": _build_child_env(env),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    p = subprocess.Popen(cmd, **kw)
    try:
        stdout, stderr = p.communicate(timeout=timeout)
        return p.returncode, stdout or "", stderr or "", False
    except subprocess.TimeoutExpired:
        _kill_process_tree(p)
        try:
            stdout, stderr = p.communicate(timeout=2)
        except Exception:
            for stream in (p.stdout, p.stderr):
                try:
                    if stream:
                        stream.close()
                except Exception:
                    pass
            stdout, stderr = "", ""
        return 124, stdout or "", stderr or "", True


def run_terminal_command(command, workdir=None, shell="auto", distro="", timeout=60):
    cmd_text = str(command or "").strip()
    if not cmd_text:
        return {"ok": False, "exit_code": 1, "output": "Empty command", "shell": shell}
    # On <=8GB devices, close idle Chromium before heavy installs/builds so Node + Chromium never overlap in RAM
    if LOW_RAM_MODE and LIVE_BROWSER.state.get("open") and re.search(r"\b(npm\s+(install|ci|run\s+build)|pnpm|yarn|vite\s+build|next\s+build|cargo\s+build)\b", cmd_text, re.I):
        try:
            LIVE_BROWSER.run({"action": "close"})
        except Exception:
            pass
    timeout = max(5, min(300, int(timeout or 60)))
    chosen = (shell or "auto").lower()
    wd = workdir if (workdir and os.path.isdir(workdir)) else BASE_DIR
    linux_info = detect_linux_env()
    if chosen == "auto":
        chosen = "bash" if os.name != "nt" else ("wsl" if linux_info["available"] else "powershell")
    try:
        if chosen == "bash" and os.name != "nt":
            cmd = ["bash", "-lc", cmd_text]
            run_cwd = wd
            used = "bash"
        elif chosen == "wsl":
            if not linux_info["available"] or linux_info["mode"] != "wsl":
                return {
                    "ok": False, "exit_code": 1, "shell": "wsl",
                    "output": "No Linux WSL distro installed yet. Run in PowerShell: wsl --install -d Ubuntu  (or: wsl --install -d kali-linux)",
                }
            target_distro = distro if (distro and distro in linux_info["distros"]) else linux_info["default"]
            wsl_wd = _win_to_wsl_path(wd)
            cmd = ["wsl", "-d", target_distro, "--cd", wsl_wd, "--", "bash", "-lc", cmd_text]
            run_cwd = None
            used = f"wsl:{target_distro}"
        else:
            ps_cmd = _normalize_powershell_command(cmd_text)
            cmd = ["powershell", "-NoProfile", "-Command", ps_cmd]
            run_cwd = wd
            used = "powershell"
        rc, stdout, stderr, timed_out = _run_subprocess_bounded(cmd, cwd=run_cwd, timeout=timeout)
        if timed_out:
            return {"ok": False, "exit_code": 124, "output": f"Command timed out after {timeout}s (process tree terminated)", "shell": used}
        out = (stdout + ("\n" + stderr if stderr else "")).strip()
        return {"ok": rc == 0, "exit_code": rc, "output": compact_text(out or "(no output)", 14000), "shell": used}
    except Exception as e:
        return {"ok": False, "exit_code": 1, "output": f"{type(e).__name__}: {e}", "shell": chosen}


_REPO_MAP_CACHE = collections.OrderedDict()
_REPO_MAP_CACHE_MAX = 12
_REPO_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    "target", ".next", ".pytest_cache", "installer", "skills", "data",
    "browser_profile", ".agents", ".gemini", "coverage", "out", "__pypackages__",
}
_SYM_PATTERNS = {
    ".js": [
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(([^)]*)\)"),
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_]\w*)"),
        re.compile(r"^\s*(?:export\s+)?const\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>"),
    ],
    ".go": [
        re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(([^)]*)\)"),
        re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)\b"),
    ],
    ".rs": [
        re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)\s*\(([^)]*)\)"),
        re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait)\s+([A-Za-z_]\w*)"),
        re.compile(r"^\s*impl(?:<[^>]*>)?\s+([A-Za-z_]\w*)"),
    ],
    ".java": [
        re.compile(r"^\s*(?:public|private|protected)?\s*(?:static\s+)?(?:class|interface|enum|record)\s+([A-Za-z_]\w*)"),
    ],
    ".c": [
        re.compile(r"^(?:static\s+)?(?:inline\s+)?[A-Za-z_][\w\s\*]{1,40}\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{"),
    ],
}
_SYM_PATTERNS[".mjs"] = _SYM_PATTERNS[".js"]
_SYM_PATTERNS[".cjs"] = _SYM_PATTERNS[".js"]
_SYM_PATTERNS[".jsx"] = _SYM_PATTERNS[".js"]
_SYM_PATTERNS[".ts"] = _SYM_PATTERNS[".js"] + [
    re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_]\w*)"),
]
_SYM_PATTERNS[".tsx"] = _SYM_PATTERNS[".ts"]
_SYM_PATTERNS[".cpp"] = _SYM_PATTERNS[".c"]
_SYM_PATTERNS[".h"] = _SYM_PATTERNS[".c"]
_SYM_PATTERNS[".hpp"] = _SYM_PATTERNS[".c"]


def _extract_symbols_from_file(fp):
    """Extract (line_no, kind, signature) symbols using Python AST for .py and regex for other languages."""
    import ast
    ext = os.path.splitext(fp)[1].lower()
    syms = []
    try:
        if os.path.getsize(fp) > 512 * 1024:
            return []
        with open(fp, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
    except Exception:
        return []
    if ext == ".py":
        try:
            tree = ast.parse(src, filename=fp)
        except SyntaxError:
            return []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))][:8]
                m_str = f"({', '.join(methods)})" if methods else ""
                syms.append((node.lineno, "class", f"{node.name}{m_str}"))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = [a.arg for a in node.args.args[:5]]
                syms.append((node.lineno, "def", f"{node.name}({', '.join(args)})"))
        return syms
    pats = _SYM_PATTERNS.get(ext)
    if not pats:
        return []
    for idx, line in enumerate(src.splitlines(), 1):
        for pat in pats:
            m = pat.match(line)
            if m:
                name = m.group(1)
                if name in {"if", "for", "while", "switch", "return", "catch"}:
                    continue
                extra = f"({m.group(2).strip()[:40]})" if m.lastindex and m.lastindex >= 2 and m.group(2) else ""
                syms.append((idx, "sym", f"{name}{extra}"))
                break
        if len(syms) >= 80:
            break
    return syms


_FILE_SYM_CACHE = collections.OrderedDict()
_FILE_SYM_CACHE_MAX = 800 if LOW_RAM_MODE else 2000


def _extract_symbols_cached(fp):
    """Incremental per-file symbol cache keyed by (path, mtime_ns, size)."""
    try:
        st = os.stat(fp)
        key = (os.path.abspath(fp), st.st_mtime_ns, st.st_size)
    except Exception:
        return _extract_symbols_from_file(fp)
    cached = _FILE_SYM_CACHE.get(key)
    if cached is not None:
        _FILE_SYM_CACHE.move_to_end(key)
        return cached
    syms = _extract_symbols_from_file(fp)
    _FILE_SYM_CACHE[key] = syms
    while len(_FILE_SYM_CACHE) > _FILE_SYM_CACHE_MAX:
        _FILE_SYM_CACHE.popitem(last=False)
    return syms


def build_repo_map(workdir, max_chars=2400, subpath="", query=""):
    """Build a compact AST/symbol map of the workspace, cached by directory/file mtimes."""
    root = resolve_path(subpath or ".", workdir)
    if not os.path.isdir(root):
        return f"(repo_map: not a directory: {root})"
    q_low = (query or "").strip().lower()
    cache_key = (os.path.abspath(root), max_chars, q_low)
    now = time.time()
    cached = _REPO_MAP_CACHE.get(cache_key)
    if cached and (now - cached[0]) < 15.0:
        return cached[1]
    entries = []
    exts = set(_SYM_PATTERNS.keys()) | {".py"}
    file_count = 0
    for r, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _REPO_SKIP_DIRS)
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() not in exts:
                continue
            fp = os.path.join(r, fn)
            rel = os.path.relpath(fp, root).replace("\\", "/")
            file_count += 1
            if file_count > 300:
                break
            syms = _extract_symbols_cached(fp)
            if q_low:
                if q_low not in rel.lower():
                    syms = [s for s in syms if q_low in s[2].lower()]
                if not syms and q_low not in rel.lower():
                    continue
            if not syms:
                continue
            top = syms[:18]
            sym_txt = ", ".join(f"{s[2]}:{s[0]}" for s in top)
            more = f" (+{len(syms) - len(top)})" if len(syms) > len(top) else ""
            entries.append((len(syms), f"{rel}: {sym_txt}{more}"))
        if file_count > 300:
            break
    # Prioritize denser core source files first when budget is tight
    if not q_low:
        entries.sort(key=lambda x: (-x[0], x[1]))
    lines = []
    used = 0
    for _n, ln in entries:
        if used + len(ln) + 1 > max_chars:
            lines.append("...[repo_map truncated — pass path/query to narrow]")
            break
        lines.append(ln)
        used += len(ln) + 1
    out = "\n".join(lines) or "(no indexed symbols found)"
    _REPO_MAP_CACHE[cache_key] = (now, out)
    _REPO_MAP_CACHE.move_to_end(cache_key)
    while len(_REPO_MAP_CACHE) > _REPO_MAP_CACHE_MAX:
        _REPO_MAP_CACHE.popitem(last=False)
    return out


_DEF_LINE_RE = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:pub\s+)?(?:def|class|function|interface|type|enum|struct|trait|fn|func|const)\s+")


def _find_python_ast_references(src, sym, rel):
    """AST-based Python definition & reference finder with import/assignment alias tracking (skips strings/comments)."""
    import ast
    tree = ast.parse(src)
    lines = src.splitlines()
    def_lines = set()
    ref_lines = {}  # lineno -> optional alias tag
    local_aliases = set()

    # Pass 1: definitions & aliases
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == sym and getattr(node, "lineno", None):
                def_lines.add(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            for al in node.names:
                if al.name == sym:
                    if getattr(node, "lineno", None):
                        ref_lines.setdefault(node.lineno, "")
                    if al.asname and al.asname != sym:
                        local_aliases.add(al.asname)
        elif isinstance(node, ast.Import):
            for al in node.names:
                if al.name == sym or al.name.endswith("." + sym):
                    if getattr(node, "lineno", None):
                        ref_lines.setdefault(node.lineno, "")
                    if al.asname and al.asname != sym:
                        local_aliases.add(al.asname)
        elif isinstance(node, ast.Assign):
            if isinstance(node.value, ast.Name) and node.value.id == sym:
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id != sym:
                        local_aliases.add(t.id)
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == sym and getattr(node, "lineno", None):
                    if node.col_offset == 0:
                        def_lines.add(node.lineno)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == sym and node.col_offset == 0 and getattr(node, "lineno", None):
                def_lines.add(node.lineno)

    # Pass 2: usages (direct + aliases)
    for node in ast.walk(tree):
        ln = getattr(node, "lineno", None)
        if not ln:
            continue
        if isinstance(node, ast.Name):
            if node.id == sym and ln not in def_lines:
                ref_lines.setdefault(ln, "")
            elif node.id in local_aliases and ln not in def_lines:
                ref_lines.setdefault(ln, f" [alias:{node.id}]")
        elif isinstance(node, ast.Attribute) and node.attr == sym and ln not in def_lines:
            ref_lines.setdefault(ln, "")

    defs, refs = [], []
    for ln in sorted(def_lines):
        if 1 <= ln <= len(lines):
            defs.append(f"[DEF] {rel}:{ln}: {lines[ln - 1].strip()[:140]}")
    for ln in sorted(ref_lines):
        if ln in def_lines or not (1 <= ln <= len(lines)):
            continue
        tag = ref_lines[ln]
        refs.append(f"[REF] {rel}:{ln}: {lines[ln - 1].strip()[:140]}{tag}")
    return defs, refs


def find_references_in_workspace(symbol, workdir, path=".", max_hits=60):
    """Cross-file lookup classifying [DEF] vs [REF] lines (AST + alias tracking for Python, comment-aware word-boundary for others)."""
    sym = (symbol or "").strip()
    if not sym or not re.match(r"^[A-Za-z_]\w*$", sym):
        return f"ERROR: invalid symbol name: {sym!r}"
    root = resolve_path(path or ".", workdir)
    if not os.path.isdir(root):
        return f"ERROR: not a directory: {root}"
    wb = re.compile(rf"\b{re.escape(sym)}\b")
    def_re = re.compile(rf"(?:^|\b)(?:def|class|function|interface|type|enum|struct|trait|fn|func)\s+{re.escape(sym)}\b|^\s*(?:export\s+)?(?:const|let|var)\s+{re.escape(sym)}\s*=")
    defs, refs = [], []
    exts = set(_SYM_PATTERNS.keys()) | {".py", ".html", ".json", ".md"}
    for r, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _REPO_SKIP_DIRS)
        for fn in sorted(files):
            ext = os.path.splitext(fn)[1].lower()
            if ext not in exts:
                continue
            fp = os.path.join(r, fn)
            try:
                if os.path.getsize(fp) > 1024 * 1024:
                    continue
                rel = os.path.relpath(fp, root).replace("\\", "/")
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    src = f.read()
                if ext == ".py":
                    try:
                        p_defs, p_refs = _find_python_ast_references(src, sym, rel)
                        defs.extend(p_defs)
                        refs.extend(p_refs)
                        if len(defs) + len(refs) >= max_hits * 2:
                            break
                        continue
                    except SyntaxError:
                        pass
                for idx, line in enumerate(src.splitlines(), 1):
                    sline = line.strip()
                    if sline.startswith(("//", "#")):
                        continue
                    if not wb.search(line):
                        continue
                    entry = f"{rel}:{idx}: {sline[:140]}"
                    if def_re.search(line):
                        defs.append(f"[DEF] {entry}")
                    else:
                        refs.append(f"[REF] {entry}")
                    if len(defs) + len(refs) >= max_hits * 2:
                        break
            except Exception:
                continue
    combined = defs + refs
    if not combined:
        return f"No definitions or references found for `{sym}`."
    capped = combined[:max_hits]
    suffix = f"\n...[capped at {max_hits}; total {len(combined)}+ matches]" if len(combined) > max_hits else ""
    return f"Symbol `{sym}` — {len(defs)} definition(s), {len(refs)} reference(s):\n" + "\n".join(capped) + suffix


def _find_nearest_file(start_dir, filenames):
    cur = os.path.abspath(start_dir)
    for _ in range(6):
        for fn in filenames:
            cand = os.path.join(cur, fn)
            if os.path.isfile(cand):
                return cur, cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None, None


def _static_file_audit_hints(filepath):
    """Fast (<3ms) deterministic security & footgun scanner for written/edited files (zero external deps)."""
    hints = []
    ext = os.path.splitext(filepath)[1].lower()
    base = os.path.basename(filepath).lower()
    try:
        txt = open(filepath, "r", encoding="utf-8", errors="replace").read()
    except Exception:
        return hints
    if ext == ".py":
        try:
            import ast as _ast
            tree = _ast.parse(txt)
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Call):
                    if isinstance(node.func, _ast.Name) and node.func.id in ("eval", "exec"):
                        hints.append(f"L{node.lineno}: dangerous `{node.func.id}()` call (code injection risk — use AST parser or safe dispatch)")
                    elif isinstance(node.func, _ast.Attribute):
                        if node.func.attr == "execute" and node.args and isinstance(node.args[0], _ast.JoinedStr):
                            hints.append(f"L{node.lineno}: f-string inside `.execute()` (SQL injection risk — use `?` parameterized placeholders)")
                        elif node.func.attr == "load" and isinstance(node.func.value, _ast.Name) and node.func.value.id == "yaml":
                            if not any(kw.arg == "Loader" for kw in node.keywords):
                                hints.append(f"L{node.lineno}: `yaml.load()` without `SafeLoader` (use `yaml.safe_load`)")
        except SyntaxError:
            pass
        if "subprocess.Popen" in txt and "PIPE" in txt and ".wait(" in txt and ".communicate(" not in txt:
            hints.append("subprocess.Popen with PIPE + .wait() can deadlock on >64KB output (use .communicate(timeout=...))")
    elif base == "index.html":
        if not re.search(r'<link[^>]+rel=["\'](?:shortcut\s+)?icon["\']', txt, re.I):
            hints.append('index.html missing <link rel="icon" ...> (causes /favicon.ico 404 console error; add inline SVG data-URI favicon)')
    elif ext in (".tsx", ".jsx"):
        tw_hits = re.findall(r'\b(?:flex|grid|px-\d|py-\d|bg-[a-z]+-\d|text-[a-z]+-\d|rounded-(?:lg|xl|2xl|full))\b', txt)
        if len(tw_hits) >= 4:
            pkg_dir, pkg_path = _find_nearest_file(os.path.dirname(os.path.abspath(filepath)), ("package.json",))
            if pkg_path:
                try:
                    pkg = json.loads(open(pkg_path, "r", encoding="utf-8", errors="replace").read())
                    all_deps = set((pkg.get("dependencies") or {}).keys()) | set((pkg.get("devDependencies") or {}).keys())
                    if "tailwindcss" not in all_deps:
                        hints.append("JSX uses Tailwind utility classes, but `tailwindcss` is NOT installed in package.json! Install `tailwindcss` (and `@tailwindcss/vite`) or write standard CSS.")
                except Exception:
                    pass
        if "images.unsplash.com" in txt:
            hints.append("Hardcoded `images.unsplash.com` URLs often fail/404 in local previews — prefer local SVG/Canvas/generated assets or verify naturalWidth > 0 in browser_action.")
    return hints[:5]


def _run_file_diagnostics(filepath, workdir=None):
    """Cross-file LSP-style diagnostics run automatically after every write_file / edit_file.
    Combines fast single-file syntax checks with project-level type/check tools when present
    (ruff/mypy, tsc -p tsconfig.json, cargo check, go vet) using bounded timeouts and no installs.
    """
    import py_compile, tempfile
    ext = os.path.splitext(filepath)[1].lower()
    file_dir = os.path.dirname(os.path.abspath(filepath))
    proj_root = os.path.abspath(workdir) if workdir and os.path.isdir(workdir) else file_dir
    issues = []
    checks_run = []
    try:
        if ext == ".py":
            checks_run.append("py_compile")
            try:
                py_compile.compile(filepath, doraise=True)
            except py_compile.PyCompileError as e:
                issues.append(f"SyntaxError: {e.msg}")
            if not issues and shutil.which("ruff"):
                checks_run.append("ruff")
                r = subprocess.run(["ruff", "check", "--quiet", filepath], capture_output=True, text=True, timeout=8)
                if r.returncode != 0 and (r.stdout or r.stderr).strip():
                    issues.append((r.stdout or r.stderr).strip()[:600])
            if not issues and shutil.which("mypy"):
                mp_dir, _ = _find_nearest_file(file_dir, ("mypy.ini", "pyproject.toml", "setup.cfg"))
                if mp_dir:
                    checks_run.append("mypy")
                    r = subprocess.run(["mypy", "--no-error-summary", "--follow-imports=silent", filepath], cwd=mp_dir, capture_output=True, text=True, timeout=12)
                    if r.returncode != 0 and (r.stdout or r.stderr).strip():
                        issues.append((r.stdout or r.stderr).strip()[:700])
        elif ext == ".json":
            checks_run.append("json")
            with open(filepath, "r", encoding="utf-8", errors="replace") as f:
                json.loads(f.read())
        elif ext in (".js", ".mjs", ".cjs") and shutil.which("node"):
            checks_run.append("node")
            r = subprocess.run(["node", "--check", filepath], capture_output=True, text=True, timeout=8)
            if r.returncode != 0:
                issues.append((r.stderr or r.stdout).strip()[:600])
        elif ext == ".html" and shutil.which("node"):
            checks_run.append("html-js")
            with open(filepath, "r", encoding="utf-8", errors="replace") as f:
                html_txt = f.read()
            for i, m in enumerate(re.finditer(r"<script[^>]*>([\s\S]*?)</script>", html_txt, re.I)):
                code = m.group(1)
                if not code.strip():
                    continue
                tf = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8")
                try:
                    tf.write(code)
                    tf.close()
                    r = subprocess.run(["node", "--check", tf.name], capture_output=True, text=True, timeout=8)
                    if r.returncode != 0:
                        issues.append(f"script#{i}: {(r.stderr or r.stdout).strip()[:400]}")
                finally:
                    try:
                        os.unlink(tf.name)
                    except OSError:
                        pass
        elif ext in (".ts", ".tsx"):
            ts_dir, ts_cfg = _find_nearest_file(file_dir, ("tsconfig.json",))
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            local_tsc = None
            if ts_dir:
                cand = os.path.join(ts_dir, "node_modules", ".bin", "tsc.cmd" if os.name == "nt" else "tsc")
                if os.path.isfile(cand):
                    local_tsc = cand
            tsc_bin = local_tsc or shutil.which("tsc")
            if ts_cfg and tsc_bin:
                checks_run.append("tsc-project")
                r = subprocess.run([tsc_bin, "--noEmit", "--pretty", "false", "-p", ts_cfg], cwd=ts_dir, capture_output=True, text=True, timeout=18, creationflags=no_win)
                if r.returncode != 0 and (r.stdout or r.stderr).strip():
                    issues.append((r.stdout or r.stderr).strip()[:1000])
            elif tsc_bin:
                checks_run.append("tsc")
                r = subprocess.run([tsc_bin, "--noEmit", "--pretty", "false", filepath], capture_output=True, text=True, timeout=12, creationflags=no_win)
                if r.returncode != 0 and (r.stdout or r.stderr).strip():
                    issues.append((r.stdout or r.stderr).strip()[:600])
        elif ext == ".rs" and shutil.which("cargo"):
            rs_dir, _ = _find_nearest_file(file_dir, ("Cargo.toml",))
            if rs_dir:
                checks_run.append("cargo-check")
                r = subprocess.run(["cargo", "check", "--message-format=short", "--quiet"], cwd=rs_dir, capture_output=True, text=True, timeout=20)
                if r.returncode != 0 and (r.stdout or r.stderr).strip():
                    issues.append((r.stdout or r.stderr).strip()[:800])
        elif ext == ".go" and shutil.which("go"):
            go_dir, _ = _find_nearest_file(file_dir, ("go.mod",))
            if go_dir:
                checks_run.append("go-vet")
                r = subprocess.run(["go", "vet", "./..."], cwd=go_dir, capture_output=True, text=True, timeout=15)
                if r.returncode != 0 and (r.stdout or r.stderr).strip():
                    issues.append((r.stdout or r.stderr).strip()[:800])
    except Exception as e:
        issues.append(f"diag check skipped: {e}")
    # Invalidate only repo map cache entries covering this file's directory
    for ck in list(_REPO_MAP_CACHE.keys()):
        if file_dir.startswith(ck[0]) or ck[0].startswith(file_dir):
            _REPO_MAP_CACHE.pop(ck, None)
    tag = f" ({', '.join(checks_run)})" if checks_run else ""
    audit_hints = _static_file_audit_hints(filepath) if not issues else []
    hint_blk = ("\n[Static Audit Hints — review before finishing]\n" + "\n".join(f"- {h}" for h in audit_hints)) if audit_hints else ""
    if issues:
        return f"\n[Diagnostics FAILED{tag} — fix before continuing]\n" + "\n".join(issues)
    if checks_run:
        return f"\n[Diagnostics: ✓ clean{tag}]{hint_blk}"
    return hint_blk


def _edit_impact_hint(edited_text, filepath, workdir):
    """If an edit touches a def/class/function signature, surface up to 5 cross-file callers to prevent tunnel vision."""
    names = []
    for ln in str(edited_text or "").splitlines():
        m = re.match(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:pub\s+)?(?:def|class|function|interface|struct|trait|fn|func)\s+([A-Za-z_]\w*)\b", ln)
        if m and m.group(1) not in names:
            names.append(m.group(1))
        if len(names) >= 2:
            break
    if not names:
        return ""
    rel_self = os.path.relpath(filepath, workdir).replace("\\", "/")
    hints = []
    for sym in names:
        ref_out = find_references_in_workspace(sym, workdir, max_hits=12)
        if ref_out.startswith("ERROR:") or ref_out.startswith("No definitions"):
            continue
        other_refs = [
            ln.replace("[REF] ", "").strip()
            for ln in ref_out.splitlines()[1:]
            if ln.startswith("[REF] ") and not ln.startswith(f"[REF] {rel_self}:")
        ][:4]
        if other_refs:
            hints.append(f"  `{sym}` callers: " + "; ".join(x.split(":", 2)[0] + ":" + x.split(":", 2)[1] for x in other_refs))
    return ("\n[Cross-file caller impact — verify these aren't broken]\n" + "\n".join(hints)) if hints else ""


def _resolve_targeted_test(wd, tgt):
    """If tgt points to a source file, auto-discover its matching test file for fast targeted execution."""
    if not tgt:
        return ""
    base = os.path.basename(tgt)
    stem, ext = os.path.splitext(base)
    low = base.lower()
    if low.startswith("test_") or low.endswith(("_test.py", ".test.ts", ".spec.ts", ".test.js", ".spec.js", ".test.tsx", ".spec.tsx")):
        return tgt
    cands = []
    if ext == ".py":
        cands = [f"test_{stem}.py", f"{stem}_test.py", os.path.join("tests", f"test_{stem}.py"), os.path.join("tests", f"{stem}_test.py")]
    elif ext in (".ts", ".tsx", ".js", ".jsx"):
        for sfx in (".test", ".spec"):
            cands.extend([f"{stem}{sfx}{ext}", os.path.join("__tests__", f"{stem}{sfx}{ext}"), os.path.join("tests", f"{stem}{sfx}{ext}")])
    for c in cands:
        full = os.path.join(wd, c)
        if os.path.isfile(full):
            return c.replace("\\", "/")
    return tgt


def _summarize_test_failures(out):
    """Extract failing test names / error lines into a crisp top summary."""
    hits = []
    for ln in (out or "").splitlines():
        s = ln.strip()
        if re.match(r"^(FAILED|FAIL|ERROR)\b", s) or any(k in s for k in ("AssertionError:", "SyntaxError:", "TypeError:", "ImportError:", "ModuleNotFoundError:")):
            if s not in hits:
                hits.append(s[:160])
        if len(hits) >= 8:
            break
    return ("\n[Failure Summary]\n" + "\n".join(f"  - {h}" for h in hits) + "\n") if hits else ""


def _auto_run_tests(workdir, target="", timeout=60):
    """Auto-detect and run the project's test runner with targeted file mapping, CREATE_NO_WINDOW, and failure summary."""
    wd = workdir if (workdir and os.path.isdir(workdir)) else BASE_DIR
    t_sec = max(10, min(300, int(timeout or 60)))
    raw_tgt = str(target or "").strip()
    tgt = _resolve_targeted_test(wd, raw_tgt)
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    cmd = None
    label = ""
    if os.path.isfile(os.path.join(wd, "pytest.ini")) or os.path.isfile(os.path.join(wd, "conftest.py")) or (tgt and tgt.endswith(".py")):
        if shutil.which("pytest"):
            cmd = ["pytest", "-q", "--tb=short"] + ([tgt] if tgt else [])
            label = "pytest"
        else:
            cmd = [sys.executable, "-m", "unittest"] + ([tgt] if tgt else ["discover"])
            label = "unittest"
    elif os.path.isfile(os.path.join(wd, "package.json")):
        try:
            with open(os.path.join(wd, "package.json"), "r", encoding="utf-8") as f:
                pkg = json.load(f)
            scripts = pkg.get("scripts") or {}
            deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
            if "vitest" in deps and shutil.which("npx"):
                cmd = ["npx", "--no-install", "vitest", "run"] + ([tgt] if tgt else [])
                label = "vitest"
            elif scripts.get("test") and "no test specified" not in str(scripts.get("test")).lower() and shutil.which("npm"):
                cmd = ["npm", "test"] + (["--", tgt] if tgt else [])
                label = "npm test"
        except Exception:
            pass
    elif os.path.isfile(os.path.join(wd, "Cargo.toml")) and shutil.which("cargo"):
        cmd = ["cargo", "test", "--quiet"] + ([tgt] if tgt else [])
        label = "cargo test"
    elif os.path.isfile(os.path.join(wd, "go.mod")) and shutil.which("go"):
        cmd = ["go", "test", tgt or "./..."]
        label = "go test"
    elif any(fn.startswith("test_") and fn.endswith(".py") for fn in os.listdir(wd)):
        if shutil.which("pytest"):
            cmd = ["pytest", "-q", "--tb=short"]
            label = "pytest"
        else:
            cmd = [sys.executable, "-m", "unittest", "discover"]
            label = "unittest"
    else:
        for test_sub in ("tests", "test"):
            sub_dir = os.path.join(wd, test_sub)
            if os.path.isdir(sub_dir):
                try:
                    has_py_tests = any(
                        (fn.startswith("test_") or fn.endswith("_test.py")) and fn.endswith(".py")
                        for fn in os.listdir(sub_dir)
                    )
                except OSError:
                    has_py_tests = False
                if has_py_tests:
                    if shutil.which("pytest"):
                        cmd = ["pytest", "-q", "--tb=short", test_sub]
                        label = "pytest"
                    else:
                        cmd = [sys.executable, "-m", "unittest", "discover", "-s", test_sub]
                        label = "unittest"
                    break
    if not cmd:
        return "No test runner auto-detected in workspace (checked pytest/unittest, vitest/npm test, cargo test, go test). Use run_command to run a custom test command."
    try:
        run_env = os.environ.copy()
        if label in ("pytest", "unittest"):
            prev_pp = run_env.get("PYTHONPATH", "")
            run_env["PYTHONPATH"] = wd + (os.pathsep + prev_pp if prev_pp else "")
        rc, stdout, stderr, timed_out = _run_subprocess_bounded(cmd, cwd=wd, env=run_env, timeout=t_sec)
        if timed_out:
            return f"[{label} TIMEOUT after {t_sec}s]"
        out = (stdout + ("\n" + stderr if stderr else "")).strip()
        status = "PASS" if rc == 0 else "FAIL"
        mapped_note = f" (mapped {raw_tgt} -> {tgt})" if (raw_tgt and tgt and tgt != raw_tgt) else ""
        fail_sum = _summarize_test_failures(out) if rc != 0 else ""
        return f"[{label} {status}{mapped_note} — exit_code={rc}]\n{fail_sum}{compact_text(out or '(no output)', 10000)}"
    except Exception as exc:
        return f"[{label} ERROR: {type(exc).__name__}: {exc}]"


def _apply_single_edit(text, target, replacement):
    """Exact replace first (rejecting ambiguous duplicates); fallback to trailing-whitespace-tolerant line match."""
    if not target:
        return None, "empty target"
    if target in text:
        cnt = text.count(target)
        if cnt > 1:
            return None, f"ambiguous ({cnt} exact matches — include more surrounding lines to make target unique)"
        return text.replace(target, replacement, 1), "exact"
    t_lines = target.splitlines()
    s_lines = text.splitlines()
    n = len(t_lines)
    if n == 0 or n > len(s_lines):
        return None, "not found"
    t_norm = [ln.rstrip() for ln in t_lines]
    hits = [i for i in range(len(s_lines) - n + 1) if [ln.rstrip() for ln in s_lines[i:i + n]] == t_norm]
    if len(hits) == 1:
        i = hits[0]
        eol = "\r\n" if "\r\n" in text else "\n"
        new_lines = s_lines[:i] + replacement.splitlines() + s_lines[i + n:]
        trailing = eol if text.endswith(("\n", "\r\n")) else ""
        return eol.join(new_lines) + trailing, "whitespace-fuzzy"
    # Second fallback: fully stripped line match (must be unique!)
    t_strip = [ln.strip() for ln in t_lines]
    if any(t_strip):
        hits2 = [i for i in range(len(s_lines) - n + 1) if [ln.strip() for ln in s_lines[i:i + n]] == t_strip]
        if len(hits2) == 1:
            i = hits2[0]
            eol = "\r\n" if "\r\n" in text else "\n"
            new_lines = s_lines[:i] + replacement.splitlines() + s_lines[i + n:]
            trailing = eol if text.endswith(("\n", "\r\n")) else ""
            return eol.join(new_lines) + trailing, "indent-fuzzy"
        if len(hits2) > 1:
            return None, f"ambiguous ({len(hits2)} fuzzy matches)"
    # Provide closest matching line hint so agent can fix mismatch without an extra read_file turn
    first_nonempty = next((ln.strip() for ln in t_lines if ln.strip()), "")
    if first_nonempty and s_lines:
        import difflib as _dl
        best_i, best_r = -1, 0.0
        for idx, sl in enumerate(s_lines):
            st = sl.strip()
            if not st:
                continue
            r = _dl.SequenceMatcher(None, first_nonempty[:120], st[:120]).ratio()
            if r > best_r:
                best_r, best_i = r, idx
        if best_i >= 0 and best_r >= 0.45:
            lo = max(0, best_i - 1)
            hi = min(len(s_lines), best_i + 3)
            snip = " | ".join(f"L{k+1}: {s_lines[k].strip()[:75]}" for k in range(lo, hi))
            return None, f"not found (closest near L{best_i + 1}: {snip})"
    return None, "not found"


def _apply_unified_patch(patch_text, workdir, sid=None):
    """Apply a standard unified diff across one or more workspace files."""
    if not (patch_text or "").strip():
        return "ERROR: empty patch"
    lines = patch_text.splitlines()
    i = 0
    file_results = []
    diags = []
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("--- "):
            i += 1
            if i >= len(lines) or not lines[i].startswith("+++ "):
                return "ERROR: malformed unified diff (missing +++ header)"
            new_path = lines[i][4:].strip().split("\t", 1)[0]
            if new_path.startswith(("a/", "b/")):
                new_path = new_path[2:]
            i += 1
            hunks = []
            while i < len(lines) and lines[i].startswith("@@"):
                hdr = lines[i]
                i += 1
                hm = re.match(r"@@\s*-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s*@@", hdr)
                if not hm:
                    return f"ERROR: malformed hunk header: {hdr}"
                old_start = int(hm.group(1))
                old_blk, new_blk = [], []
                while i < len(lines) and not lines[i].startswith(("@@", "--- ", "diff --git ")):
                    hl = lines[i]
                    if hl.startswith("+"):
                        new_blk.append(hl[1:])
                    elif hl.startswith("-"):
                        old_blk.append(hl[1:])
                    elif hl.startswith(" "):
                        old_blk.append(hl[1:])
                        new_blk.append(hl[1:])
                    elif hl.startswith("\\"):
                        pass
                    i += 1
                hunks.append((old_start, old_blk, new_blk))
            if not hunks or new_path == "/dev/null":
                continue
            target = resolve_path(new_path, workdir)
            cfg_real = os.path.realpath(os.path.abspath(CONFIG_PATH))
            data_real = os.path.realpath(os.path.abspath(DATA_DIR))
            t_real = os.path.realpath(os.path.abspath(target))
            if t_real == cfg_real or t_real.startswith(data_real + os.sep):
                return f"ERROR: [Security] Refused to patch protected Madrigal file: {new_path}"
            if not _is_within_workdir(target, workdir):
                return f"ERROR: [Security] Refused to patch path outside active workspace: {new_path}"
            if not os.path.isfile(target):
                return f"ERROR: patch target not found: {target}"
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                orig = f.read()
            updated = orig
            for h_idx, (old_start, old_blk, new_blk) in enumerate(hunks, 1):
                if not old_blk:
                    cur_lines = updated.splitlines()
                    ins = max(0, min(len(cur_lines), old_start))
                    eol = "\r\n" if "\r\n" in updated else "\n"
                    updated = eol.join(cur_lines[:ins] + new_blk + cur_lines[ins:]) + (eol if updated.endswith(("\n", "\r\n")) else "")
                    continue
                old_txt = "\n".join(old_blk)
                new_txt = "\n".join(new_blk)
                res_txt, _mode = _apply_single_edit(updated.replace("\r\n", "\n"), old_txt, new_txt)
                if res_txt is None:
                    return f"ERROR: hunk {h_idx} failed to match in {new_path} ({_mode})"
                updated = res_txt
            save_checkpoint(sid, target, op="overwrite", tool="apply_patch")
            with open(target, "w", encoding="utf-8") as f:
                f.write(updated)
            file_results.append(f"{new_path} ({len(hunks)} hunk(s))")
            d = _run_file_diagnostics(target)
            if d:
                diags.append(d)
        else:
            i += 1
    if not file_results:
        return "ERROR: no valid unified diff hunks found"
    return "OK: patched " + ", ".join(file_results) + "".join(diags)


def _escape_raw_json_control_chars(s):
    """Escape literal newlines/tabs inside JSON string literals without touching structural whitespace."""
    out = []
    in_str = False
    esc = False
    for ch in s:
        if in_str:
            if esc:
                out.append(ch)
                esc = False
            elif ch == "\\":
                out.append(ch)
                esc = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_str = True
            out.append(ch)
    return "".join(out)


def _parse_tool_args_safe(raw_args):
    """Parse tool JSON args with gentle repair for trailing commas, markdown fences, or raw newlines in strings."""
    if isinstance(raw_args, dict):
        return raw_args, None
    s = (raw_args or "").strip()
    if not s:
        return {}, None
    try:
        val = json.loads(s)
        return (val if isinstance(val, dict) else {}), None
    except Exception as e1:
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.S).strip()
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
        for cand in (cleaned, _escape_raw_json_control_chars(cleaned)):
            try:
                val = json.loads(cand)
                return (val if isinstance(val, dict) else {}), None
            except Exception:
                continue
        return None, f"ERROR: malformed JSON tool arguments ({e1}): {s[:300]}"


def execute_tool(name, args, workdir, sid=None, mode="agent"):
    """Returns (text_result, extra_meta_dict)."""
    if mode == "plan" and name in MUTATING_TOOLS:
        return f"ERROR: [Plan Mode — Read-Only] Tool `{name}` is blocked while in Plan mode. Finish your plan and ask the user to switch to Build (Agent) mode before editing files or running commands.", {}
    if mode == "chat" and name in ("write_file", "edit_file", "apply_patch", "move_file", "delete_file", "run_command", "run_linux_command", "download_url", "read_file", "list_files", "search_text", "find_files", "repo_map", "find_references"):
        return f"ERROR: [Chat Mode] Tool `{name}` is only available in Agent/Plan mode.", {}
    # Security boundary: keep ALL file-mutating AND file-reading tools inside the active workspace
    # and never allow reading/writing Madrigal's secret config.json or internal data directory
    # (except read-only access to THIS session's own spooled scratchpad files under DATA_DIR/scratch/<sid>/).
    if name in ("write_file", "edit_file", "delete_file", "move_file", "download_url", "read_file", "list_files", "search_text", "find_files", "repo_map", "find_references"):
        check_paths = [args.get("path"), args.get("src"), args.get("dst")]
        cfg_real = os.path.realpath(os.path.abspath(CONFIG_PATH))
        data_real = os.path.realpath(os.path.abspath(DATA_DIR))
        safe_sid = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(sid or "")) if sid else ""
        session_scratch_real = os.path.realpath(os.path.abspath(os.path.join(DATA_DIR, "scratch", safe_sid))) if safe_sid else ""
        for cp in check_paths:
            if not cp:
                continue
            try:
                rp = resolve_path(str(cp), workdir)
            except ValueError as ve:
                return f"ERROR: [Security] {ve}", {}
            rp_real = os.path.realpath(os.path.abspath(rp))
            is_own_scratch_read = (
                name == "read_file"
                and bool(session_scratch_real)
                and rp_real.startswith(session_scratch_real + os.sep)
            )
            if is_own_scratch_read:
                continue
            if rp_real == cfg_real or rp_real.startswith(data_real + os.sep):
                return "ERROR: [Security] Refused to access protected Madrigal config/data files.", {}
            if not _is_within_workdir(rp, workdir):
                return f"ERROR: [Security] Refused to access path outside active workspace: {rp}", {}
    try:
        if name == "list_files":
            target = resolve_path(args.get("path") or ".", workdir)
            if not os.path.isdir(target):
                return f"ERROR: not a directory: {target}", {}
            out = [("[DIR]  " if os.path.isdir(os.path.join(target, e)) else "       ") + e for e in sorted(os.listdir(target))[:250]]
            return "\n".join(out) or "(empty)", {}

        if name == "read_file":
            target = resolve_path(args["path"], workdir)
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            s = max(1, int(args.get("start_line") or 1))
            e = min(len(lines), int(args.get("end_line") or len(lines)))
            body = "".join(f"{i}: {lines[i-1]}" for i in range(s, e + 1))
            if len(body) > 16000:
                body = body[:16000] + f"\n...[truncated at 16000 chars; total {len(lines)} lines — use start_line/end_line]"
            return body, {}

        if name == "write_file":
            raw_content = str(args.get("content", ""))
            if raw_content.strip().startswith(("[pruned:", "<<HISTORY_OMITTED:")):
                return "ERROR: Refused to write history-omission placeholder to disk. Write the actual complete file content.", {}
            target = resolve_path(args["path"], workdir)
            save_checkpoint(sid, target, tool="write_file")
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            with open(target, "w", encoding="utf-8") as f:
                f.write(args["content"])
            return f"OK: wrote {len(args['content'])} bytes to {target}" + _run_file_diagnostics(target, workdir=workdir), {}

        if name == "edit_file":
            target = resolve_path(args["path"], workdir)
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            edits = args.get("edits")
            if isinstance(edits, list) and edits:
                updated = text
                modes = []
                touched = []
                for idx, ed in enumerate(edits, 1):
                    t_str = ed.get("target", "")
                    r_str = ed.get("replacement", "")
                    res_txt, match_mode = _apply_single_edit(updated, t_str, r_str)
                    if res_txt is None:
                        return f"ERROR: edit {idx}/{len(edits)} failed in {target} ({match_mode})", {}
                    updated = res_txt
                    modes.append(match_mode)
                    touched.append(t_str)
                save_checkpoint(sid, target)
                with open(target, "w", encoding="utf-8") as f:
                    f.write(updated)
                return f"OK: applied {len(edits)} edit(s) to {target} [{', '.join(modes)}]" + _run_file_diagnostics(target, workdir=workdir) + _edit_impact_hint("\n".join(touched), target, workdir), {}
            res_txt, match_mode = _apply_single_edit(text, args.get("target", ""), args.get("replacement", ""))
            if res_txt is None:
                return f"ERROR: target text not found in {target} ({match_mode})", {}
            save_checkpoint(sid, target)
            with open(target, "w", encoding="utf-8") as f:
                f.write(res_txt)
            note = f" [{match_mode}]" if match_mode != "exact" else ""
            return f"OK: edited {target}{note}" + _run_file_diagnostics(target, workdir=workdir) + _edit_impact_hint(args.get("target", ""), target, workdir), {}

        if name == "apply_patch":
            return _apply_unified_patch(args.get("patch", ""), workdir, sid=sid), {}

        if name == "run_tests":
            out = _auto_run_tests(workdir, target=args.get("target") or "", timeout=args.get("timeout") or 60)
            if sid and safe_id(sid):
                sess = load_session(sid)
                if sess is not None:
                    cur_ck = checkpoint_count(sid)
                    if " PASS" in out and "exit_code=0" in out:
                        sess["last_green_ckpt"] = cur_ck
                        save_session(sess)
                    elif " FAIL" in out and isinstance(sess.get("last_green_ckpt"), int) and cur_ck > sess["last_green_ckpt"]:
                        delta = cur_ck - sess["last_green_ckpt"]
                        out += f"\n[Regression Recovery] Tests were last green {delta} file edit(s) ago (checkpoint #{sess['last_green_ckpt']}). Fix the root cause or call rollback_changes(to_last_green=true) to revert cleanly."
            return out, {}

        if name == "rollback_changes":
            if not sid or not safe_id(sid):
                return "ERROR: rollback_changes requires an active session.", {}
            if args.get("to_last_green"):
                sess = load_session(sid) or {}
                mark = sess.get("last_green_ckpt")
                if not isinstance(mark, int):
                    return "ERROR: No passing test checkpoint recorded yet in this session. Specify steps=N instead.", {}
                res = rollback_to_checkpoint(sid, target_count=mark)
            else:
                res = rollback_to_checkpoint(sid, steps=args.get("steps") or 1)
            if not res.get("ok"):
                return f"ERROR: {res.get('error', 'Rollback failed')}", {}
            summary = ", ".join(f"{x['op']}:{os.path.basename(x['path'])}" for x in res["undone"][:10])
            return f"OK: rolled back {res['count']} file mutation(s) [{summary}] (remaining checkpoints: {res['remaining']})", {}

        if name == "search_text":
            q_raw = (args.get("query") or "")
            q = q_raw.lower()
            root_dir = resolve_path(args.get("path") or ".", workdir)
            if not q_raw:
                return "No matches found.", {}
            rg_bin = shutil.which("rg")
            if rg_bin and os.path.isdir(root_dir):
                try:
                    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
                    p = subprocess.run(
                        [rg_bin, "--no-heading", "--line-number", "--ignore-case", "--fixed-strings", "--max-filesize", "1M", "--", q_raw, "."],
                        cwd=root_dir, capture_output=True, text=True, timeout=15, creationflags=no_win,
                    )
                    if p.returncode in (0, 1):
                        lines = [ln[:180] for ln in (p.stdout or "").splitlines() if ln.strip()]
                        if not lines:
                            return "No matches found.", {}
                        if len(lines) > 80:
                            return "\n".join(lines[:80]) + "\n...[capped at 80]", {}
                        return "\n".join(lines), {}
                except Exception:
                    pass
            hits = []
            for r, dirs, files in os.walk(root_dir):
                dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", ".venv", "venv"}]
                for fn in files:
                    fp = os.path.join(r, fn)
                    try:
                        if os.path.getsize(fp) > 1024 * 1024:
                            continue
                        with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                            for idx, line in enumerate(f, 1):
                                if q in line.lower():
                                    hits.append(f"{os.path.relpath(fp, root_dir)}:{idx}: {line.strip()[:160]}")
                                    if len(hits) >= 80:
                                        return "\n".join(hits) + "\n...[capped at 80]", {}
                    except Exception:
                        continue
            return "\n".join(hits) or "No matches found.", {}

        if name == "repo_map":
            return build_repo_map(
                workdir,
                max_chars=max(500, min(12000, int(args.get("max_chars") or 4000))),
                subpath=args.get("path") or "",
                query=args.get("query") or "",
            ), {}

        if name == "find_references":
            return find_references_in_workspace(args.get("symbol", ""), workdir, path=args.get("path") or "."), {}

        if name == "find_files":
            pat = (args.get("pattern") or "*").lower()
            root_dir = resolve_path(args.get("path") or ".", workdir)
            matches = []
            for r, dirs, files in os.walk(root_dir):
                dirs[:] = sorted(d for d in dirs if d not in {".git", "node_modules", "__pycache__", ".venv", "venv"})
                for fn in sorted(files):
                    if fnmatch.fnmatch(fn.lower(), pat) or pat in fn.lower():
                        matches.append(os.path.relpath(os.path.join(r, fn), root_dir))
                        if len(matches) >= 120:
                            return "\n".join(matches) + "\n...[capped at 120]", {}
            return "\n".join(matches) or "No matching files.", {}

        if name == "move_file":
            src = resolve_path(args["src"], workdir)
            dst = resolve_path(args["dst"], workdir)
            if not os.path.exists(src):
                return f"ERROR: source not found: {src}", {}
            save_checkpoint(sid, src, op="move", dest_path=dst, tool="move_file")
            os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
            shutil.move(src, dst)
            return f"OK: moved {src} -> {dst}", {}

        if name == "delete_file":
            target = resolve_path(args["path"], workdir)
            if not os.path.isfile(target):
                return f"ERROR: file not found: {target}", {}
            save_checkpoint(sid, target, op="delete", tool="delete_file")
            os.remove(target)
            return f"OK: deleted {target}", {}

        if name == "run_command":
            cmd_str = args["command"]
            pol = (load_config().get("terminal_policy") or "auto_safe").strip().lower()
            if _command_needs_approval(cmd_str, pol):
                ap = add_approval("shell", f"Approve command ({pol})", cmd_str[:240], workdir, cmd_str)
                hint = " Tip: avoid `python -c`/`node -e` inline one-liners under auto_safe — write a small script with `write_file` and run `python script.py` instead." if any(x in cmd_str.lower() for x in ("python -c", "python3 -c", "node -e")) else ""
                return f"APPROVAL_REQUIRED (id={ap['id']}, policy={pol}): Command paused in Approvals queue. Ask the user to approve before continuing.{hint}\nCommand: {cmd_str}", {}
            if args.get("background"):
                return start_background_command(cmd_str, workdir=workdir), {}
            t_sec = max(5, min(300, int(args.get("timeout") or 60)))
            res = run_terminal_command(cmd_str, workdir=workdir, shell="auto", timeout=t_sec)
            return f"exit_code={res['exit_code']} [{res['shell']}]\n{res['output']}", {}

        if name == "bg_task":
            return manage_bg_task(args.get("action", ""), args.get("task_id", "")), {}

        if name == "web_search":
            q = (args.get("query") or "").strip()
            limit = max(1, min(10, int(args.get("max_results") or 6)))
            if not q:
                return "ERROR: web_search requires a non-empty query.", {}
            search_headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
            results = []

            def _parse_ddg_links(html_text, link_pat, snip_pat):
                found = []
                for m in re.finditer(link_pat, html_text, re.I):
                    href = html_mod.unescape(m.group(1))
                    title = html_mod.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
                    if "uddg=" in href:
                        qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                        if qs.get("uddg"):
                            href = qs["uddg"][0]
                    if not href.startswith(("http://", "https://")):
                        continue
                    tail = html_text[m.end():m.end() + 1200]
                    sm = re.search(snip_pat, tail, re.I)
                    snip = re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<[^>]+>", "", sm.group(1) if sm else ""))).strip()[:240]
                    found.append(f"{len(found)+1}. {title}\n   URL: {href}\n   {snip}")
                    if len(found) >= limit:
                        break
                return found

            # 1) DuckDuckGo HTML / Lite endpoints (stop immediately if HTTP 202 / bot challenge is returned)
            bot_challenged = False
            for ep_url, l_pat, s_pat in (
                (
                    "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q),
                    r"<a[^>]+class=['\"][^'\"]*result__a[^'\"]*['\"][^>]+href=['\"]([^'\"]+)['\"][^>]*>([\s\S]*?)</a>",
                    r"class=['\"][^'\"]*result__snippet[^'\"]*['\"][^>]*>([\s\S]*?)</(?:a|div|span)>",
                ),
                (
                    "https://lite.duckduckgo.com/lite/?q=" + urllib.parse.quote(q),
                    r"<a[^>]+href=['\"]([^'\"]+)['\"][^>]+class=['\"]result-link['\"][^>]*>([\s\S]*?)</a>",
                    r"class=['\"]result-snippet['\"][^>]*>([\s\S]*?)</td>",
                ),
            ):
                if results or bot_challenged:
                    break
                try:
                    req = urllib.request.Request(ep_url, headers=search_headers)
                    with urllib.request.urlopen(req, context=get_ssl_context(), timeout=12) as r:
                        status = getattr(r, "status", 200)
                        page = r.read(500_000).decode("utf-8", errors="replace")
                    if status == 202 or "anomaly" in page.lower() or "bots use duckduckgo" in page.lower():
                        bot_challenged = True
                        break
                    results = _parse_ddg_links(page, l_pat, s_pat)
                except Exception:
                    continue

            if results:
                return "\n\n".join(results), {}
            if bot_challenged:
                return "Web search temporarily rate-limited by DuckDuckGo (bot check). Do NOT retry web_search — proceed without external search (e.g. build self-contained assets or use fetch_url on a known URL).", {}
            return "No results found.", {}

        if name == "fetch_url":
            u = (args.get("url") or "").strip()
            try:
                _validate_outbound_url(u, allow_local=False)
            except ValueError as ve:
                return f"ERROR: {ve}", {}
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with _safe_open_url(req, timeout=20, allow_local=False) as r:
                ctype = (r.headers.get("Content-Type") or "").lower()
                raw = r.read(400_000).decode("utf-8", errors="replace")
            if "html" in ctype or "<html" in raw[:500].lower():
                raw = re.sub(r"<(script|style|noscript|svg)[^>]*>[\s\S]*?</\1>", " ", raw, flags=re.I)
                raw = re.sub(r"</(p|div|li|h[1-6]|tr|br)>", "\n", raw, flags=re.I)
                raw = html_mod.unescape(re.sub(r"<[^>]+>", " ", raw))
                raw = re.sub(r"[ \t]+", " ", raw)
            return compact_text(raw, 12000), {}

        if name == "download_url":
            u = (args.get("url") or "").strip()
            try:
                _validate_outbound_url(u, allow_local=False)
            except ValueError as ve:
                return f"ERROR: {ve}", {}
            target = resolve_path(args["path"], workdir)
            if not _is_within_workdir(target, workdir):
                return "ERROR: download target must be inside the active workspace", {}
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with _safe_open_url(req, timeout=30, allow_local=False) as r:
                data = r.read(MAX_UPLOAD_BYTES + 1)
            if len(data) > MAX_UPLOAD_BYTES:
                return "ERROR: exceeds 30 MB limit", {}
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            with open(target, "wb") as f:
                f.write(data)
            return f"OK: downloaded {len(data)} bytes -> {target}", {}

        if name == "browser_action":
            bpol = (load_config().get("browser_policy") or "enabled").strip().lower()
            if bpol == "disabled":
                return "ERROR: [Browser Disabled] Browser automation is disabled in the active preset/settings. Enable it in Settings → Agent to use browser_action.", {}
            if bpol == "ask" and (args.get("action") or "").lower() not in ("read", "screenshot"):
                ap = add_approval("browser", f"Approve browser {args.get('action')}", json.dumps(args)[:240], workdir, str(args.get("url") or ""))
                return f"APPROVAL_REQUIRED (id={ap['id']}, policy=ask): Browser action paused in Approvals queue.", {}
            res = LIVE_BROWSER.run({**args, "workdir": workdir})
            meta = {}
            if res.get("image"):
                meta["image"] = res["image"]
                meta["image_url"] = res["image_url"]
            return res["text"], meta

        if name == "update_plan":
            return f"OK: plan updated ({len(args.get('steps') or [])} steps)", {}

        if name == "use_skill":
            sn = (args.get("name") or "").strip()
            body = get_skill_body(sn, 4000)
            if not body:
                return f"ERROR: skill '{sn}' not found", {}
            return body, {}

        if name == "remember":
            ok = append_user_memory(args.get("fact", ""))
            return ("OK: saved to persistent memory." if ok else "ERROR: empty fact"), {}

        if name == "create_schedule":
            sc = add_schedule(args.get("name", ""), args.get("prompt", ""), args.get("every_minutes", 60), args.get("mode", "agent"), workdir)
            return f"OK: scheduled '{sc['name']}' every {sc['every_minutes']}m (id={sc['id']})", {}

        if name == "request_approval":
            ap = add_approval(
                args.get("title", ""),
                args.get("action_summary", ""),
                args.get("target_url", ""),
                args.get("draft_text", ""),
            )
            return f"OK: queued for user approval (id={ap['id']}, status=pending). Wait for the user to approve before executing this action.", {}

        if name == "run_linux_command":
            cmd_str = args.get("command", "")
            pol = (load_config().get("terminal_policy") or "auto_safe").strip().lower()
            if _command_needs_approval(cmd_str, pol):
                ap = add_approval("shell", f"Approve Linux command ({pol})", cmd_str[:240], workdir, cmd_str)
                return f"APPROVAL_REQUIRED (id={ap['id']}, policy={pol}): Command paused in Approvals queue. Ask the user to approve before continuing.\nCommand: {cmd_str}", {}
            target_shell = "bash" if os.name != "nt" else "wsl"
            res = run_terminal_command(cmd_str, workdir=workdir, shell=target_shell, distro=args.get("distro", ""))
            return f"exit_code={res['exit_code']} [{res['shell']}]\n{res['output']}", {}

        if name == "manage_mcp":
            act = (args.get("action") or "list").strip().lower()
            sname = (args.get("name") or "").strip()
            if act == "list":
                st = MCP_MANAGER.status()
                lines = [f"Active MCP tools: {len(st['active_tools'])}/{st['max_tools']}"]
                for s in st["servers"]:
                    state = "ON" if s["connected"] else ("ERR" if s["enabled"] else "OFF")
                    lines.append(f"- [{state}] {s['name']} ({s['tools']} tools): {s.get('description','')}")
                    if s.get("error"):
                        lines.append(f"    error: {s['error']}")
                return "\n".join(lines), {}
            if act in ("enable", "disable"):
                cfg = ensure_mcp_config()
                servers = cfg.setdefault("servers", {})
                if sname not in servers:
                    return f"ERROR: unknown MCP server '{sname}'. Available: {', '.join(sorted(servers.keys()))}", {}
                en = (act == "enable")
                servers[sname]["enabled"] = en
                with open(MCP_CONFIG_PATH, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, indent=2)
                st = MCP_MANAGER.set_enabled(sname, en, servers[sname])
                rec = next((s for s in st["servers"] if s["name"] == sname), {})
                if en and not rec.get("connected"):
                    return f"ERROR: failed to connect '{sname}': {rec.get('error', 'unknown error')}", {}
                if en:
                    new_tools = [t for t in st["active_tools"] if t.startswith(f"mcp__{MCP_MANAGER._safe_name(sname)}__")]
                    return f"OK: enabled MCP '{sname}' ({rec.get('tools', 0)} tools). Available on next step: {', '.join(new_tools[:12]) or '(capped by max_tools)'}", {}
                return f"OK: disabled MCP '{sname}'. Freed prompt tokens (active: {len(st['active_tools'])}/{st['max_tools']}).", {}
            return f"ERROR: unknown manage_mcp action '{act}'", {}

        if name == "shell_session":
            act = str(args.get("action") or "").strip().lower()
            if act == "open":
                return SHELL_SESSIONS.open_session(args.get("command"), workdir, args.get("wait_sec", 0.5)), {}
            if act == "send":
                return SHELL_SESSIONS.send(str(args.get("session_id") or ""), args.get("input", ""), args.get("wait_sec", 0.6)), {}
            if act == "read":
                return SHELL_SESSIONS.read_session(str(args.get("session_id") or "")), {}
            if act == "close":
                return SHELL_SESSIONS.close_session(str(args.get("session_id") or "")), {}
            if act == "list":
                return SHELL_SESSIONS.list_sessions(), {}
            return f"ERROR: unknown shell_session action '{act}'", {}

        if name == "stress_test":
            return run_stress_test(
                workdir,
                args.get("generator_cmd"),
                args.get("oracle_cmd"),
                args.get("solution_cmd"),
                args.get("iterations", 100),
                args.get("timeout_ms", 2000),
            ), {}

        if name == "project_memory":
            return manage_project_memory(workdir, args.get("action", "read"), args.get("content", "")), {}

        if name == "lsp_query":
            return LSP_BRIDGE.query(args.get("action", "status"), args.get("path", ""), workdir, args.get("line", 1), args.get("character", 0)), {}

        if name == "describe_mcp_tool":
            return MCP_MANAGER.describe_tool(str(args.get("server") or "").strip(), str(args.get("tool") or "").strip()), {}

        if name == "call_mcp_tool":
            return MCP_MANAGER.call_server_tool(
                str(args.get("server") or "").strip(),
                str(args.get("tool") or "").strip(),
                args.get("arguments") or {},
            ), {}

        if name.startswith("mcp__") and MCP_MANAGER.has_tool(name):
            return MCP_MANAGER.call_tool(name, args), {}

        return f"ERROR: unknown tool {name}", {}
    except Exception as exc:
        return f"ERROR: {type(exc).__name__}: {exc}", {}


_HIGH_SIGNAL_RE = re.compile(
    r"(error|traceback|exception|failed|failure|assert|ctf\{|flag\{|syntaxerror|typeerror|keyerror|http\s+[45]\d\d|exit[_\s]code[=:\s]+[1-9]|passed|ok:|created|updated|fixed|root\s+cause)",
    re.I,
)
_PATH_RE = re.compile(r"(?:[A-Za-z]:\\|/)?[A-Za-z0-9_.\-/\\]{3,80}\.(?:py|js|ts|tsx|jsx|html|css|json|yml|yaml|md|txt|sh|ps1|c|cpp|h|rs|go|sql|gguf|ipynb)\b")
_URL_RE = re.compile(r"https?://[^\s)\]>'\"]{6,120}")


def _compact_tool_output(text, normal_limit=420, signal_limit=1050):
    """Preserve head + tail (tracebacks, exit codes, and summaries live at the tail) and keep high-signal outputs longer."""
    s = str(text or "")
    is_signal = bool(_HIGH_SIGNAL_RE.search(s))
    limit = signal_limit if is_signal else normal_limit
    if len(s) <= limit:
        return s
    head = int(limit * 0.45)
    tail = max(120, limit - head)
    return s[:head].rstrip() + "\n...[middle compacted]...\n" + s[-tail:].lstrip()


def _extract_high_signal_digest(removed_items, max_chars=1600):
    """Deterministic fallback digest preserving exact paths, URLs, error lines, and key user/assistant facts."""
    paths, urls, errors, turns = [], [], [], []
    seen_p, seen_u, seen_e = set(), set(), set()
    for item in removed_items:
        role = item.get("role", "")
        rc = item.get("content")
        if isinstance(rc, list):
            rc = " ".join(p.get("text", "") for p in rc if isinstance(p, dict) and p.get("type") == "text")
        txt = str(rc or "").strip()
        if not txt:
            continue
        for p in _PATH_RE.findall(txt):
            if p not in seen_p and len(paths) < 12:
                seen_p.add(p)
                paths.append(p)
        for u in _URL_RE.findall(txt):
            if u not in seen_u and len(urls) < 6:
                seen_u.add(u)
                urls.append(u)
        for line in txt.splitlines():
            ls = line.strip()
            if 8 <= len(ls) <= 180 and _HIGH_SIGNAL_RE.search(ls) and ls not in seen_e and len(errors) < 6:
                seen_e.add(ls)
                errors.append(ls)
        if role in ("user", "assistant"):
            one = re.sub(r"\s+", " ", txt)
            snip = one[:160] + ("..." if len(one) > 160 else "")
            turns.append(f"- {role}: {snip}")

    parts = []
    if paths:
        parts.append("Key files: " + ", ".join(paths))
    if urls:
        parts.append("URLs: " + ", ".join(urls))
    if errors:
        parts.append("Notable signals/errors:\n" + "\n".join(f"  * {e}" for e in errors))
    if turns:
        parts.append("Key earlier turns:\n" + "\n".join(turns[-10:]))
    out = "\n".join(parts).strip()
    return out[:max_chars]


def summarize_evicted_with_llm(cfg, prev_summary, evicted_items, cancel_event, on_conn=None):
    """Distill evicted turns into a dense semantic Working Memory Snapshot using the active LLM."""
    transcript_parts = []
    budget = 14000
    used = 0
    for item in evicted_items[-40:]:
        role = item.get("role", "msg")
        rc = item.get("content")
        if isinstance(rc, list):
            rc = " ".join(p.get("text", "") for p in rc if isinstance(p, dict) and p.get("type") == "text")
        txt = str(rc or "").strip()
        if not txt:
            continue
        if role == "tool":
            txt = f"[{item.get('name', 'tool')}] " + _compact_tool_output(txt, 260, 500)
        elif len(txt) > 900:
            txt = txt[:600] + " ... " + txt[-260:]
        line = f"{role.upper()}: {txt}"
        if used + len(line) > budget:
            break
        transcript_parts.append(line)
        used += len(line)

    if not transcript_parts:
        return prev_summary or ""

    sys_prompt = (
        "You are a lossless technical memory compressor for an ongoing coding/CTF/research conversation. "
        "Merge the Previous Memory (if any) with the New Evicted Turns into a concise, high-density Working Memory Snapshot (max ~350 words). "
        "You MUST preserve:\n"
        "- Original goal, constraints, and user preferences\n"
        "- Exact file paths, function/class names, commands, URLs, ports, flags, error messages, and numbers\n"
        "- Decisions made and root causes discovered\n"
        "- What is completed/verified vs what remains open\n"
        "Output ONLY structured bullet points. Zero fluff or greetings."
    )
    user_prompt = ""
    if prev_summary:
        user_prompt += f"PREVIOUS MEMORY:\n{prev_summary}\n\n"
    user_prompt += "NEW EVICTED TURNS:\n" + "\n\n".join(transcript_parts)

    sum_cfg = dict(cfg)
    sum_cfg["model"] = _select_routed_model(cfg, "summary")
    sum_cfg["temperature"] = 0.25
    sum_cfg["max_tokens"] = 2048
    sum_cfg["_disable_thinking"] = True
    try:
        c, _, _, _ = stream_llm_turn(
            sum_cfg,
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
            [],
            cancel_event,
            lambda *a: None,
            on_conn,
        )
        c = (c or "").strip()
        if len(c) >= 40:
            return c[:4500]
    except Exception:
        pass
    return prev_summary or ""


def spool_large_tool_output(sid, tool_name, text, threshold=2800, preview_chars=1250):
    """Save large raw tool outputs to data/scratch/<sid>/ and return head+tail preview + file pointer (zero lost evidence!)."""
    if tool_name == "browser_action" and threshold == 2800:
        threshold = 7500
        preview_chars = 4500
    s = str(text or "")
    if len(s) <= threshold or not sid or tool_name in ("read_file", "delegate_task"):
        return s
    try:
        sdir = os.path.join(SCRATCH_DIR, sid if safe_id(sid) else "misc")
        os.makedirs(sdir, exist_ok=True)
        fname = f"{tool_name}_{uuid.uuid4().hex[:8]}.txt"
        fpath = os.path.join(sdir, fname)
        with open(fpath, "w", encoding="utf-8", errors="replace") as f:
            f.write(s)
        head = int(preview_chars * 0.48)
        tail = max(250, preview_chars - head)
        return (
            s[:head].rstrip()
            + f"\n\n...[{len(s) - head - tail:,} chars spooled — zero data lost]\n"
            + s[-tail:].lstrip()
            + f"\n\n[Full output saved ({len(s):,} chars): {fpath} — use read_file/search_text to inspect specific sections]"
        )
    except Exception:
        return s


def _is_tool_failure(result_text):
    t = str(result_text or "").lstrip()
    if t.startswith("ERROR:"):
        return True
    if re.match(r"^(?:Exit code:|exit_code=)\s*[1-9]\d*", t, re.I):
        return True
    if re.match(r"^\[[a-z0-9 _-]+\s+(?:FAIL|TIMEOUT|ERROR)\b", t, re.I):
        return True
    return False


def _select_routed_model(cfg, task_kind="main"):
    """Opt-in Multi-Model Orchestrator: routes Idea/Planning, Execution/Coding, and Critic/Review to dedicated models."""
    primary = (cfg.get("model") or "").strip()
    if not bool(cfg.get("smart_routing")):
        return primary
    planner = (cfg.get("planner_model") or "").strip()
    executor = (cfg.get("executor_model") or "").strip()
    reviewer = (cfg.get("reviewer_model") or "").strip()
    fast = (cfg.get("fast_model") or "").strip()
    if task_kind in ("plan", "architect", "council", "synthesizer"):
        return planner or primary
    if task_kind in ("execute", "builder"):
        return executor or primary
    if task_kind in ("review", "critic"):
        return reviewer or planner or primary
    if task_kind in ("summary", "subagent_research"):
        return fast or executor or primary
    return primary


def _normalize_powershell_command(cmd_text):
    """Translate unquoted bash-style `A && B` chains into Windows PowerShell 5.1 safe chaining."""
    s = str(cmd_text or "")
    if "&&" not in s:
        return s
    parts = []
    buf = []
    in_sq = False
    in_dq = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "`" and in_dq and i + 1 < n:
            buf.append(ch)
            buf.append(s[i + 1])
            i += 2
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            buf.append(ch)
            i += 1
            continue
        if not in_sq and not in_dq and ch == "&" and i + 1 < n and s[i + 1] == "&":
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            i += 2
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    if len(parts) <= 1:
        return s
    out = parts[-1]
    for seg in reversed(parts[:-1]):
        out = f"{seg}; if ($? -and ($null -eq $LASTEXITCODE -or $LASTEXITCODE -eq 0)) {{ {out} }}"
    return out


def _budget_diff_for_review(diff_txt, total_budget=24000, per_file_cap=3600):
    """Distribute review diff budget across ALL changed files on clean line boundaries (no mid-token slicing)."""
    txt = str(diff_txt or "")
    if len(txt) <= total_budget:
        return txt, False
    chunks = re.split(r"(?m)(?=^(?:--- |diff --git ))", txt)
    chunks = [c for c in chunks if c.strip()]
    if len(chunks) <= 1:
        lines = txt[:total_budget].splitlines()
        if len(lines) > 1:
            lines = lines[:-1]
        return "\n".join(lines) + "\n... [diff omitted beyond review budget — file on disk is complete, NOT a syntax error]", True
    per_file = max(1200, min(per_file_cap, total_budget // len(chunks)))
    out_parts = []
    used = 0
    for ch in chunks:
        rem = total_budget - used
        if rem <= 250:
            header = ch.splitlines()[0][:120]
            out_parts.append(f"{header}\n... [remaining files omitted beyond review budget — files on disk are complete]")
            break
        cap = min(per_file, rem)
        if len(ch) <= cap:
            out_parts.append(ch.rstrip("\n"))
            used += len(ch)
        else:
            lines = ch[:cap].splitlines()
            if len(lines) > 2:
                lines = lines[:-1]
            omitted_lines = max(1, len(ch.splitlines()) - len(lines))
            part = "\n".join(lines) + f"\n... [{omitted_lines} more line(s) omitted for review budget — file on disk is complete, NOT a syntax error]"
            out_parts.append(part)
            used += len(part)
    return "\n\n".join(out_parts), True


def run_independent_code_review(workdir, sid, cfg, cancel_event, focus=""):
    """Clean-context, zero-tool independent code reviewer over session_diff or git diff."""
    diff_txt = ""
    if sid and safe_id(sid):
        sd = session_diff(sid)
        if sd and not sd.startswith(("No file edits", "Invalid session", "(no net changes)")):
            diff_txt = sd
    if not diff_txt and workdir and os.path.isdir(workdir) and shutil.which("git"):
        try:
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            p = subprocess.run(["git", "diff", "HEAD"], cwd=workdir, capture_output=True, text=True, timeout=15, creationflags=no_win)
            if p.returncode == 0 and (p.stdout or "").strip():
                diff_txt = p.stdout.strip()
        except Exception:
            pass
    if not diff_txt:
        return "VERDICT: APPROVE\nNo uncommitted or session file changes found to review."
    rev_cfg = dict(cfg)
    rev_cfg["model"] = _select_routed_model(cfg, "review")
    try:
        rev_cfg["temperature"] = max(0.0, min(0.25, float(cfg.get("temperature", 0.35))))
    except Exception:
        rev_cfg["temperature"] = 0.2
    rev_cfg["max_tokens"] = min(4096, int(cfg.get("max_tokens", 8192) or 8192))
    focus_line = f"\nExtra focus requested: {focus.strip()}" if (focus or "").strip() else ""
    # Fast deterministic pre-scan of added diff lines for high-signal security/concurrency footguns
    pre_flags = []
    for dln in diff_txt.splitlines():
        if not dln.startswith("+") or dln.startswith("+++"):
            continue
        code = dln[1:]
        if re.search(r"\b(eval|exec)\s*\(", code):
            pre_flags.append(f"Potential code injection: {code.strip()[:100]}")
        elif re.search(r"\.execute\s*\(\s*f[\"']", code):
            pre_flags.append(f"Potential SQL injection (f-string execute): {code.strip()[:100]}")
        elif re.search(r"\b(AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,})\b", code):
            pre_flags.append(f"Potential hardcoded secret: {code.strip()[:80]}")
    pre_blk = ("\n\n[Automated Pre-Scan Alerts]\n" + "\n".join(f"- {f}" for f in pre_flags[:8])) if pre_flags else ""
    budgeted_diff, was_budgeted = _budget_diff_for_review(diff_txt, total_budget=24000, per_file_cap=3600)
    budget_note = (
        "\nIMPORTANT: Large diffs are budgeted per-file with '[... omitted for review budget ...]' markers. "
        "Those files are COMPLETE on disk — NEVER report budget omission/truncation as a syntax error, incomplete file, or missing code. "
        "Only flag real defects directly visible in the provided lines."
    ) if was_budgeted else ""
    msgs = [
        {
            "role": "system",
            "content": (
                "You are an independent Staff Code Reviewer with zero bias from the author.\n"
                "Inspect ONLY the provided unified diff for real bugs, regressions, security flaws (RCE, SQLi, path traversal, secrets), "
                "cross-subsystem concurrency/lock races (e.g. checkpoint/flush racing with writers, coarse locks blocking disjoint keys), "
                "resource/handle leaks, broken invariants, edge cases, and missing error handling."
                f"{budget_note}\n"
                "Return strictly:\n"
                "VERDICT: APPROVE or CHANGES_REQUESTED\n"
                "FINDINGS: bullet list with [Critical|High|Medium|Low] file:line — exact defect & fix (or 'None').\n"
                "Zero praise, zero filler."
            ),
        },
        {"role": "user", "content": f"Review this diff:{focus_line}{pre_blk}\n\n```diff\n{budgeted_diff}\n```"},
    ]
    c, _r, _tcs, _ = stream_llm_turn(rev_cfg, msgs, [], cancel_event, lambda *a: None)
    return (c or "VERDICT: APPROVE\n(empty reviewer response)").strip()[:4000]


def run_isolated_subagent(task, workdir, parent_sid, cfg, cancel_event, mode="agent", role="implement", max_steps=8, timeout_sec=90, isolated_worktree=False):
    """Context-isolated worker with role-based permissions, optional git worktree isolation, step cap, timeout, and structured verdict."""
    eff_mode = (mode or "agent").strip().lower()
    eff_role = (role or ("research" if eff_mode != "agent" else "implement")).strip().lower()
    if eff_role not in ("research", "implement", "verify"):
        eff_role = "research" if eff_mode != "agent" else "implement"
    if eff_mode != "agent":
        eff_role = "research"
    steps_cap = max(2, min(12, int(max_steps or 8)))
    deadline = time.time() + max(15, min(180, int(timeout_sec or 90)))

    wt_dir = None
    eff_workdir = workdir
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    if isolated_worktree and eff_role == "implement" and eff_mode == "agent" and workdir and shutil.which("git"):
        try:
            import tempfile
            chk = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=workdir, capture_output=True, text=True, timeout=8, creationflags=no_win)
            if chk.returncode == 0 and "true" in (chk.stdout or "").lower():
                cand = tempfile.mkdtemp(prefix="madrigal_wt_")
                shutil.rmtree(cand, ignore_errors=True)
                add_wt = subprocess.run(["git", "worktree", "add", "--detach", cand, "HEAD"], cwd=workdir, capture_output=True, text=True, timeout=20, creationflags=no_win)
                if add_wt.returncode == 0 and os.path.isdir(cand):
                    wt_dir = cand
                    eff_workdir = cand
        except Exception:
            wt_dir = None

    sub_cfg = dict(cfg)
    sub_cfg["model"] = _select_routed_model(cfg, "subagent_research" if eff_role == "research" else "main")
    try:
        sub_cfg["temperature"] = max(0.0, min(2.0, float(cfg.get("temperature", 0.6))))
    except Exception:
        sub_cfg["temperature"] = 0.6
    sub_cfg["max_tokens"] = max(4096, min(int(cfg.get("max_tokens", 8192)), 6144))

    if eff_role == "research" or eff_mode != "agent":
        allowed_ro = PLAN_TOOL_NAMES - {"delegate_task", "update_plan", "remember", "review_changes"}
        sub_tools = [t for t in TOOLS if t["function"]["name"] in allowed_ro]
        tool_exec_mode = "plan"
    elif eff_role == "verify":
        allowed_ver = (PLAN_TOOL_NAMES - {"delegate_task", "update_plan", "remember", "review_changes"}) | {"run_tests", "run_command"}
        sub_tools = [t for t in TOOLS if t["function"]["name"] in allowed_ver]
        tool_exec_mode = "agent"
    else:
        sub_tools = [t for t in TOOLS if t["function"]["name"] not in ("delegate_task", "update_plan", "request_approval", "create_schedule", "review_changes", "rollback_changes") and not (os.name == "nt" and t["function"]["name"] == "run_linux_command")]
        tool_exec_mode = "agent"

    msgs = [
        {
            "role": "system",
            "content": (
                f"You are an isolated sub-agent worker (mode: {eff_mode}, role: {eff_role}" + (", isolated_worktree: true" if wt_dir else "") + f").\nWorkspace: {eff_workdir}\n"
                "Complete ONLY the assigned task using tools, verify facts directly, and end with a concise structured verdict:\n"
                "Status: OK | BLOCKED\nFiles: exact paths/lines inspected or changed\nFindings: concrete facts/exit codes\nBlockers: none or exact issue\nZero fluff."
            ),
        },
        {"role": "user", "content": str(task or "")},
    ]
    final_out = f"Status: BLOCKED\nBlockers: Sub-agent reached step cap ({steps_cap}) without a final summary. Ask a narrower follow-up task."
    try:
        for _ in range(steps_cap):
            if cancel_event.is_set():
                final_out = "Status: BLOCKED\nBlockers: Sub-agent cancelled."
                break
            if time.time() > deadline:
                final_out = f"Status: BLOCKED\nBlockers: Sub-agent timed out after {int(timeout_sec)}s."
                break
            c, r, tcs, _ = stream_llm_turn(sub_cfg, msgs, sub_tools, cancel_event, lambda *a: None)
            if not tcs:
                final_out = (c or "(empty sub-agent response)").strip()[:4000]
                break
            a_sub = {"role": "assistant", "content": c or "", "tool_calls": tcs}
            if r:
                a_sub["reasoning_content"] = str(r)
            msgs.append(a_sub)
            for tc in tcs:
                if cancel_event.is_set():
                    final_out = "Status: BLOCKED\nBlockers: Sub-agent cancelled."
                    break
                fn = tc["function"]["name"]
                fargs, parse_err = _parse_tool_args_safe(tc["function"].get("arguments"))
                if parse_err:
                    msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": fn, "content": parse_err})
                    continue
                res, _ = execute_tool(fn, fargs, eff_workdir, sid=(None if wt_dir else parent_sid), mode=tool_exec_mode)
                res = spool_large_tool_output(parent_sid, fn, res, threshold=2200, preview_chars=900)
                msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": fn, "content": res})
        if wt_dir:
            try:
                p_diff = subprocess.run(["git", "diff", "HEAD"], cwd=wt_dir, capture_output=True, text=True, timeout=12, creationflags=no_win)
                wt_diff = (p_diff.stdout or "").strip()
                if wt_diff:
                    final_out += "\n\n[Isolated Worktree Diff]\n```diff\n" + wt_diff[:6000] + "\n```"
            except Exception:
                pass
    finally:
        if wt_dir:
            try:
                subprocess.run(["git", "worktree", "remove", "--force", wt_dir], cwd=workdir, capture_output=True, text=True, timeout=15, creationflags=no_win)
            except Exception:
                pass
            shutil.rmtree(wt_dir, ignore_errors=True)
    return final_out


def build_mcp_awareness_block(query_text=""):
    """Ultra-compact lazy MCP + Linux status (lists connected tool NAMES only — zero JSON schemas in prompt!)."""
    try:
        st = MCP_MANAGER.status()
        srvs = st.get("servers") or []
        lazy_idx = MCP_MANAGER.get_lazy_index()
        wants_mcp = bool(re.search(r"\b(mcp|devtools|semgrep|sqlite|playwright|filesystem)\b", str(query_text or ""), re.I))
        parts = []
        if lazy_idx:
            lines = [f"  - {sn}: {', '.join(tnames[:30])}" + (f" (+{len(tnames)-30})" if len(tnames) > 30 else "") for sn, tnames in lazy_idx.items()]
            parts.append(
                "\n\n[Lazy MCP Tools — schemas loaded on demand]\n"
                + "\n".join(lines)
                + "\nUse describe_mcp_tool(server, tool) to read a schema, then call_mcp_tool(server, tool, arguments) to invoke it. "
                "Use manage_mcp(action='disable'|'list', name=...) to manage connections."
            )
        elif wants_mcp and srvs:
            tags = [f"{s['name']}:OFF" for s in srvs]
            parts.append(f"\n\n[Available MCP Servers (all OFF)]: {', '.join(tags)}. Use manage_mcp(action='enable', name=...) on demand.")
        lx = detect_linux_env()
        if os.name != "nt":
            parts.append("\nLinux Shell: native bash (run_linux_command).")
        elif lx.get("available"):
            parts.append(f"\nLinux Shell: WSL {lx.get('default')} (run_linux_command).")
        return "".join(parts)
    except Exception:
        return ""


def _extract_session_working_state(session, msgs):
    """Build a compact deterministic state block (plan + files read/edited + URLs visited) so compaction never causes amnesia."""
    lines = []
    plan = session.get("plan") or []
    if isinstance(plan, list) and plan:
        p_lines = []
        icon_map = {"done": "[x]", "in_progress": "[>]", "failed": "[!]", "pending": "[ ]"}
        for st in plan[:12]:
            if isinstance(st, dict):
                ic = icon_map.get(st.get("status", "pending"), "[ ]")
                p_lines.append(f"  {ic} {st.get('title', '')}")
        if p_lines:
            lines.append("Active Plan:\n" + "\n".join(p_lines))

    read_files, edited_files, visited_urls = [], [], []
    seen_r, seen_e, seen_u = set(), set(), set()
    for m in msgs:
        if m.get("role") != "tool":
            continue
        name = m.get("name", "")
        args = m.get("args") or {}
        res = str(m.get("content") or "")
        if name == "read_file":
            p = str(args.get("path") or "").strip()
            rng = ""
            if args.get("start_line") or args.get("end_line"):
                rng = f":{args.get('start_line', 1)}-{args.get('end_line', 'end')}"
            key = p + rng
            if p and key not in seen_r and not res.lstrip().startswith("ERROR:"):
                seen_r.add(key)
                read_files.append(key)
        elif name in ("write_file", "edit_file"):
            p = str(args.get("path") or "").strip()
            if p and p not in seen_e and not res.lstrip().startswith("ERROR:"):
                seen_e.add(p)
                edited_files.append(p)
        elif name in ("browser_action", "fetch_url"):
            u = str(args.get("url") or "").strip()
            if not u:
                mu = re.search(r"(?m)^URL:\s*(\S+)", res)
                if mu:
                    u = mu.group(1)
            if u and u not in seen_u:
                seen_u.add(u)
                visited_urls.append(u)

    if read_files:
        lines.append("Files already read (avoid re-reading unchanged): " + ", ".join(read_files[-20:]))
    if edited_files:
        lines.append("Files written/edited: " + ", ".join(edited_files[-15:]))
    if visited_urls:
        lines.append("URLs already visited/fetched: " + ", ".join(visited_urls[-15:]))
    if not lines:
        return ""
    return "\n\n[Session Working State]\n" + "\n".join(lines)


def build_llm_messages(session, cfg, max_chars=None, drop_images=False, aggressive=False, compaction_meta=None):
    mode = session.get("mode", "agent")
    workdir = session.get("workdir", BASE_DIR)
    sys_text = cfg.get("system_prompt", DEFAULT_CONFIG["system_prompt"])
    if mode in ("agent", "plan"):
        lx = detect_linux_env()
        if mode == "plan":
            sys_text += (
                f"\n\nActive local workspace: {workdir}\n"
                "You are in **PLAN MODE (read-only)**. Inspect the codebase with read/search/find tools, "
                "update the checklist via `update_plan`, and produce a concrete, minimal, file-by-file implementation plan. "
                "Do NOT attempt to edit files or run shell commands; ask the user to switch to Build (Agent) mode when ready to execute."
            )
        elif os.name == "nt" and lx.get("available"):
            sys_text += (
                f"\n\nActive local workspace (Windows): {workdir}\n"
                f"Shell tools (run_command / run_linux_command) run locally inside WSL Linux ({lx.get('default')})."
            )
        elif os.name == "nt":
            sys_text += (
                f"\n\nActive local workspace (Windows): {workdir}\n"
                "Shell tool (run_command) runs locally via Windows PowerShell 5.1 (use ';' to separate statements; '&&' is auto-translated)."
            )
        else:
            sys_text += f"\n\nActive workspace directory: {workdir}\nOS: {os.name} ({sys.platform}). Use bash syntax for run_command / run_linux_command."
        sys_text += load_project_memory(workdir)
        # Compact AST/symbol repo map (strictly capped) so the agent navigates cross-file without blind grepping
        rm = build_repo_map(workdir, max_chars=1600)
        if rm and not rm.startswith("("):
            sys_text += "\n\n[Repo Map — key symbols]\n" + rm
        if mode == "agent" and (cfg.get("browser_policy") or "enabled").strip().lower() != "disabled":
            sys_text += (
                "\n\n[Execution Speed & Live Browser Rule]\n"
                "- Batch independent reads/writes in parallel, AND batch sequential steps like `write_file` + `run_command` or `edit_file` + `run_tests` in ONE turn (mutating tools execute in exact call order). NEVER waste a standalone turn calling only `update_plan`.\n"
                "- Keep static HTML/CSS/JS clean and concise (prefer crisp modular files over bloated >25 KB monoliths; avoid `python -c`/`node -e` one-liners under auto_safe — use `write_file` + `python script.py` or `node --check`).\n"
                "- For TypeScript/Next.js/Vite projects, run `npx tsc --noEmit` first (fast, lists ALL type errors at once) and fix them in one batch before running `npm run build`.\n"
                f"- Never start local preview servers on port {PORT} (reserved by Madrigal) — use port 4173, 3000, or 5173. NEVER tell the user to run the server themselves: start it via `run_command(background=True)` and verify live via `browser_action(action='open', url=...)`, fixing every `[Browser Diagnostics]` and `[Browser Visual Audit]` issue before finishing."
            )
    else:
        sys_text += (
            "\n\nYou are in Chat mode with live web access (web_search, fetch_url), visible split-screen browser (browser_action), "
            "persistent memory (remember), and scheduled tasks (create_schedule). "
            "Whenever the user asks to open or browse a website, IMMEDIATELY call `browser_action(action='open', url=...)` so the browser auto-opens visibly."
        )
    msgs = session.get("messages", [])
    latest_user = next((m.get("content", "") for m in reversed(msgs) if m.get("role") == "user" and not m.get("hidden_obs")), "")
    sys_text += load_user_memory()
    sys_text += build_mcp_awareness_block(latest_user)
    # Auto-match & inject relevant SKILL.md only on high-signal hits (zero noisy boilerplate)
    explicit_skill = session.pop("_next_skill", None) if isinstance(session, dict) else None
    skill_block = build_auto_skills_block(latest_user, explicit_skill or session.get("active_skill"))
    if skill_block:
        sys_text += skill_block
    if session.get("manual_compact") and (session.get("rolling_summary") or "").strip():
        sys_text += "\n\n[Working Memory Snapshot — Compacted Session History]\n" + session["rolling_summary"].strip()
    out = [{"role": "system", "content": sys_text}]
    allowed = {t["function"]["name"] for t in _tools_for_mode(mode)}
    if cfg.get("mcp_eager_tools"):
        allowed.update(t["function"]["name"] for t in MCP_MANAGER.get_openai_tools())
    else:
        allowed.update(MCP_MANAGER._tool_map.keys())
    if drop_images:
        keep_imgs = set()
    else:
        # Keep up to 2 user-uploaded images; only include a hidden_obs screenshot if it is the very last message
        real_user_imgs = [i for i, m in enumerate(msgs) if m.get("role") == "user" and m.get("images") and not m.get("hidden_obs")]
        keep_imgs = set(real_user_imgs[-1 if aggressive else -2:])
        if msgs and msgs[-1].get("role") == "user" and msgs[-1].get("images") and msgs[-1].get("hidden_obs"):
            keep_imgs.add(len(msgs) - 1)

    # Pre-scan succeeded tool_call_ids and keep the 2 most recent assistant turns unpruned so models never mimic stubs
    succeeded_tc_ids = set()
    assistant_indices = []
    for i, m in enumerate(msgs):
        if m.get("role") == "assistant":
            assistant_indices.append(i)
        elif m.get("role") == "tool" and m.get("tool_call_id"):
            if not _is_tool_failure(str(m.get("content") or "")):
                succeeded_tc_ids.add(m["tool_call_id"])
    prune_before_idx = assistant_indices[-2] if len(assistant_indices) >= 2 else -1
    emitted_tc_ids = set()

    for idx, m in enumerate(msgs):
        role = m.get("role")
        if role == "user":
            if m.get("hidden_obs") and idx not in keep_imgs:
                continue
            text_parts = []
            if m.get("content"):
                text_parts.append(m["content"])
            for att in m.get("attachments") or []:
                if att.get("kind") == "pdf" and att.get("extracted_text"):
                    text_parts.append(f"[Attached PDF: {att['orig_name']} ({att.get('pages', '?')} pages)]\n{att['extracted_text']}")
                elif att.get("kind") == "audio" and att.get("transcript"):
                    text_parts.append(f"[Voice transcript]: {att['transcript']}")
                elif att.get("kind") in ("text", "folder") and att.get("extracted_text"):
                    text_parts.append(f"[Attached {'folder' if att.get('kind')=='folder' else 'file'}: {att['orig_name']}]\n{att['extracted_text']}")
            combined = "\n\n".join(text_parts).strip() or "(attachment)"
            imgs = m.get("images") or []
            if imgs and idx in keep_imgs:
                parts = [{"type": "text", "text": combined}]
                for fn in imgs[:4]:
                    du = image_to_data_url(fn)
                    if du:
                        parts.append({"type": "image_url", "image_url": {"url": du}})
                out.append({"role": "user", "content": parts})
            else:
                out.append({"role": "user", "content": combined})
        elif role == "assistant":
            a_content = m.get("content", "")
            raw_tcs = [tc for tc in (m.get("tool_calls") or []) if tc.get("function", {}).get("name") in allowed]
            tcs = []
            is_older_turn = (idx < prune_before_idx)
            for tc in raw_tcs:
                tc_copy = dict(tc)
                fn_copy = dict(tc.get("function") or {})
                fn_name = fn_copy.get("name") or ""
                arg_str = fn_copy.get("arguments") or "{}"
                if not isinstance(arg_str, str):
                    arg_str = json.dumps(arg_str, ensure_ascii=False)
                else:
                    try:
                        parsed_a = json.loads(arg_str)
                        # Prune already-written bulky file contents from older turns (cuts 60-85% redundant input tokens!)
                        if is_older_turn and tc.get("id") in succeeded_tc_ids and isinstance(parsed_a, dict):
                            if fn_name == "write_file" and isinstance(parsed_a.get("content"), str) and len(parsed_a["content"]) > 1200:
                                parsed_a = {
                                    "path": parsed_a.get("path", ""),
                                    "content": f"<<HISTORY_OMITTED: {len(parsed_a['content'])} chars already saved to {parsed_a.get('path', 'disk')}>>",
                                }
                                arg_str = json.dumps(parsed_a, ensure_ascii=False)
                            elif fn_name == "apply_patch" and isinstance(parsed_a.get("patch"), str) and len(parsed_a["patch"]) > 1500:
                                parsed_a = {
                                    "patch": f"<<HISTORY_OMITTED: {len(parsed_a['patch'])} char patch already applied>>",
                                }
                                arg_str = json.dumps(parsed_a, ensure_ascii=False)
                    except Exception:
                        arg_str = json.dumps({"_malformed_args": arg_str[:400]}, ensure_ascii=False)
                fn_copy["arguments"] = arg_str
                tc_copy["function"] = fn_copy
                tcs.append(tc_copy)
            entry = {"role": "assistant", "content": a_content}
            if tcs:
                entry["tool_calls"] = tcs
                for _tc in tcs:
                    if _tc.get("id"):
                        emitted_tc_ids.add(_tc["id"])
                # DeepSeek reasoning/thinking models require reasoning_content on assistant turns with tool_calls
                if m.get("reasoning"):
                    entry["reasoning_content"] = str(m["reasoning"])
            if entry["content"] or tcs:
                out.append(entry)
        elif role == "tool" and m.get("name") in allowed:
            tc_id = m.get("tool_call_id", "")
            # Drop orphaned tool messages (e.g. saved by Swarm mode without matching assistant.tool_calls)
            if tc_id and tc_id in emitted_tc_ids:
                out.append({"role": "tool", "tool_call_id": tc_id, "name": m.get("name", ""), "content": m.get("content", "")})

    # Dynamic context budget based on the active model's context window (reserving output tokens + safety margin)
    if max_chars is None:
        ctx_limit = _resolve_context_limit(cfg)
        max_tok = int(cfg.get("max_tokens", 4096))
        max_chars = max(24000, min(2800000, int((ctx_limit - max_tok - 2048) * 3.2)))

    def est(arr):
        tot = 0
        for item in arr:
            c = item.get("content")
            if isinstance(c, str):
                tot += len(c)
            elif isinstance(c, list):
                tot += sum(len(p.get("text", "")) + (4000 if p.get("type") == "image_url" else 0) for p in c)
            if item.get("tool_calls"):
                tot += len(json.dumps(item["tool_calls"]))
        return tot

    compacted = False
    dropped_count = 0

    # Snapshot raw message contents before Stage 1/2 chop them so semantic summarizer retains full facts
    raw_by_obj = {id(item): str(item.get("content") or "") for item in out}
    masked_tc_ids = set()

    # Observation Masking: scale kept tool outputs with context budget so parallel multi-file reads
    # aren't prematurely wiped at 1% context usage; track masked tool_call_ids so read_cache stays accurate
    tool_idxs = [i for i, item in enumerate(out) if item["role"] == "tool"]
    obs_keep = 24 if max_chars >= 200000 else (14 if max_chars >= 80000 else 10)
    cur_est = est(out)
    if len(tool_idxs) > obs_keep or (aggressive and len(tool_idxs) > 10) or (cur_est > min(int(max_chars * 0.45), 120000) and len(tool_idxs) > 10):
        keep_cnt = 10 if (aggressive or cur_est > min(int(max_chars * 0.45), 120000)) else obs_keep
        for ti in tool_idxs[:-keep_cnt]:
            tc_txt = str(out[ti].get("content") or "")
            if len(tc_txt) > 650:
                tname = out[ti].get("name", "tool")
                first_ln = next((ln.strip()[:140] for ln in tc_txt.splitlines() if ln.strip()), "")
                spool_m = re.search(r"\[Full output saved[^\]]+\]", tc_txt)
                ptr = (" " + spool_m.group(0)) if spool_m else ""
                out[ti]["content"] = f"[Earlier {tname} output masked ({len(tc_txt):,} chars) — {first_ln}...]{ptr}"
                if out[ti].get("tool_call_id"):
                    masked_tc_ids.add(out[ti]["tool_call_id"])

    # Stage 1: relevance-aware head+tail tool compaction (only when actually approaching budget; keep last 16 messages intact)
    if est(out) > max_chars or aggressive:
        for i in range(1, max(1, len(out) - 16)):
            if out[i]["role"] == "tool" and len(out[i]["content"]) > 1200:
                n_lim = 600 if aggressive else 1200
                s_lim = 1200 if aggressive else 2400
                out[i]["content"] = _compact_tool_output(out[i]["content"], n_lim, s_lim)
                if out[i].get("tool_call_id"):
                    masked_tc_ids.add(out[i]["tool_call_id"])
                compacted = True

    # Stage 2: compact older long user/assistant text (preserve system prompt + first user goal + last 16 messages)
    tail_keep = 6 if aggressive else 16
    preserve_start = 2 if (len(out) > 1 and out[1]["role"] == "user") else 1
    if est(out) > max_chars or aggressive:
        limit = 800 if aggressive else 1800
        for i in range(preserve_start, max(preserve_start, len(out) - tail_keep)):
            c = out[i].get("content")
            if isinstance(c, str) and len(c) > limit:
                head = int(limit * 0.65)
                tail = max(160, limit - head)
                out[i]["content"] = c[:head].rstrip() + "\n...[auto-compacted]...\n" + c[-tail:].lstrip()
                compacted = True

    # Stage 3: smart rolling window drop — preserve system prompt, first user goal,
    # cached semantic Working Memory Snapshot (merged into system prompt to avoid consecutive user turns), and unbroken recent tail.
    evicted_items = []
    cached_summary = (session.get("rolling_summary") or "").strip()
    if est(out) > max_chars and len(out) > 6:
        first_user = out[1] if out[1]["role"] == "user" else None
        keep_from = 2 if first_user else 1
        while est(out) > max_chars and len(out) > (keep_from + 6):
            removed = out.pop(keep_from)
            if id(removed) in raw_by_obj:
                removed = dict(removed, content=raw_by_obj[id(removed)])
            dropped_count += 1
            compacted = True
            evicted_items.append(removed)
            # Drop any immediately following orphaned tool responses
            while len(out) > keep_from and out[keep_from]["role"] == "tool":
                rem_t = out.pop(keep_from)
                if rem_t.get("tool_call_id"):
                    masked_tc_ids.add(rem_t["tool_call_id"])
                if id(rem_t) in raw_by_obj:
                    rem_t = dict(rem_t, content=raw_by_obj[id(rem_t)])
                evicted_items.append(rem_t)
                dropped_count += 1
        if dropped_count:
            digest = cached_summary or _extract_high_signal_digest(evicted_items)
            note = f"\n\n[Working Memory Snapshot — {dropped_count} earlier messages compacted]"
            if digest:
                note += "\n" + digest
            if mode == "agent":
                note += _extract_session_working_state(session, msgs)
            out[0]["content"] = out[0]["content"] + note

    # Final safety guard: if a single latest message is still huge (e.g. massive pasted file/log), trim head+tail
    if est(out) > max_chars and len(out) >= 2:
        last_item = out[-1]
        budget = max(2000, max_chars - (est(out[:-1]) + 200))
        if isinstance(last_item.get("content"), str) and len(last_item["content"]) > budget:
            h = int(budget * 0.6)
            t = max(400, budget - h)
            last_item["content"] = last_item["content"][:h] + "\n...[middle trimmed to fit context window]...\n" + last_item["content"][-t:]
            compacted = True
        elif isinstance(last_item.get("content"), list):
            for p in last_item["content"]:
                if p.get("type") == "text" and len(p.get("text", "")) > budget:
                    h = int(budget * 0.6)
                    t = max(400, budget - h)
                    p["text"] = p["text"][:h] + "\n...[middle trimmed to fit context window]...\n" + p["text"][-t:]
                    compacted = True

    if compaction_meta is not None:
        compaction_meta["compacted"] = compacted
        compaction_meta["dropped"] = dropped_count
        compaction_meta["est_chars"] = est(out)
        compaction_meta["evicted_items"] = evicted_items
        compaction_meta["masked_tc_ids"] = masked_tc_ids
    return out


def _filter_payload_by_capabilities(payload, cfg):
    """Proactively drop optional sampling/reasoning params unsupported by the active model's provider metadata."""
    fresh = _get_fresh_model_meta(cfg, (cfg.get("model") or "").strip())
    if not fresh:
        return payload
    sup = fresh.get("supported_parameters")
    if not isinstance(sup, list) or not sup:
        return payload
    sup_set = {str(p).strip().lower() for p in sup}
    optional_keys = ("top_k", "min_p", "frequency_penalty", "presence_penalty", "seed", "stop", "reasoning_effort")
    for k in optional_keys:
        if k in payload:
            # OpenRouter advertises "reasoning" or "include_reasoning" for reasoning_effort support
            if k == "reasoning_effort" and ("reasoning" in sup_set or "reasoning_effort" in sup_set or "include_reasoning" in sup_set):
                continue
            if k not in sup_set:
                payload.pop(k, None)
    return payload


_LLM_CONN_POOL = {}
_LLM_CONN_LOCK = threading.Lock()


def _checkout_llm_conn(is_https, host, port, timeout):
    key = (is_https, host, port)
    with _LLM_CONN_LOCK:
        bucket = _LLM_CONN_POOL.get(key)
        while bucket:
            c, ts = bucket.pop()
            if (time.time() - ts) < 45.0 and getattr(c, "sock", None) is not None:
                try:
                    c.timeout = timeout
                    c.sock.settimeout(timeout)
                    return c, True
                except OSError:
                    _close_conn(c)
            else:
                _close_conn(c)
    c = (
        http.client.HTTPSConnection(host, port, timeout=timeout, context=get_ssl_context())
        if is_https
        else http.client.HTTPConnection(host, port, timeout=timeout)
    )
    return c, False


def _return_llm_conn(is_https, host, port, conn):
    if conn is None or getattr(conn, "sock", None) is None:
        return
    key = (is_https, host, port)
    with _LLM_CONN_LOCK:
        bucket = _LLM_CONN_POOL.setdefault(key, [])
        if len(bucket) < 4:
            bucket.append((conn, time.time()))
        else:
            _close_conn(conn)


def stream_llm_turn(cfg, messages, tools_list, cancel_event, on_chunk, on_conn=None, on_tool_progress=None):
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    is_https = (parsed.scheme == "https")
    port = parsed.port or (443 if is_https else 80)
    req_path = (parsed.path or "/v1/chat/completions") + (f"?{parsed.query}" if parsed.query else "")

    temp_val = float(cfg.get("temperature", 0.6))
    top_p_val = float(cfg.get("top_p", 0.95))
    req_timeout = max(15, min(300, int(cfg.get("request_timeout", 90) or 90)))
    payload = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": temp_val,
        "top_p": top_p_val,
        "max_tokens": _resolve_max_tokens(cfg, messages),
        "stream": True,
    }
    # Optional advanced sampling controls
    freq_pen = cfg.get("frequency_penalty")
    if freq_pen not in (None, "", 0, 0.0):
        payload["frequency_penalty"] = float(freq_pen)
    pres_pen = cfg.get("presence_penalty")
    if pres_pen not in (None, "", 0, 0.0):
        payload["presence_penalty"] = float(pres_pen)
    seed_val = cfg.get("seed")
    if seed_val not in (None, ""):
        try:
            payload["seed"] = int(seed_val)
        except Exception:
            pass
    stop_raw = (cfg.get("stop_sequences") or "").strip()
    if stop_raw:
        stops = [s.strip() for s in stop_raw.split(",") if s.strip()][:4]
        if stops:
            payload["stop"] = stops

    effort = (cfg.get("reasoning_effort") or "medium").strip().lower()
    prov_low = (cfg.get("provider") or "").strip().lower()
    base_low = (cfg.get("base_url") or "").strip().lower()
    model_low = (cfg.get("model") or "").strip().lower()
    is_deepseek = (prov_low == "deepseek") or ("deepseek.com" in base_low)
    is_deepseek_reasoner = is_deepseek and ("reasoner" in model_low or "r1" in model_low)
    if _is_llama_server(cfg):
        payload["top_k"] = int(cfg.get("top_k", 40) or 40)
        payload["min_p"] = float(cfg.get("min_p", 0.05) if cfg.get("min_p") not in (None, "") else 0.05)
        payload["presence_penalty"] = float(pres_pen or 0.0)
        payload["chat_template_kwargs"] = {"enable_thinking": (effort != "off") and (not bool(cfg.get("_disable_thinking")))}
    elif is_deepseek:
        # DeepSeek API rejects top_k and reasoning_effort; deepseek-reasoner ignores/rejects sampling params
        if is_deepseek_reasoner:
            for k in ("temperature", "top_p", "frequency_penalty", "presence_penalty"):
                payload.pop(k, None)
    else:
        if cfg.get("top_k") not in (None, "", 0):
            try:
                payload["top_k"] = int(cfg.get("top_k"))
            except Exception:
                pass
        if effort in ("low", "medium", "high"):
            payload["reasoning_effort"] = effort
    if tools_list:
        payload["tools"] = tools_list
        payload["tool_choice"] = "auto"
    _filter_payload_by_capabilities(payload, cfg)

    def _do_request(pl):
        b = json.dumps(pl).encode("utf-8")
        hdrs = _provider_headers(cfg, {
            "Content-Type": "application/json",
            "Content-Length": str(len(b)),
            "Connection": "keep-alive",
        })
        for attempt_conn in range(2):
            c, reused = _checkout_llm_conn(is_https, host, port, req_timeout)
            if on_conn:
                on_conn(c)
            if cancel_event.is_set():
                _close_conn(c)
                return None, None
            try:
                c.request("POST", req_path, body=b, headers=hdrs)
                if c.sock is not None:
                    wait_deadline = time.time() + float(req_timeout)
                    while not cancel_event.is_set():
                        if time.time() > wait_deadline:
                            raise TimeoutError(f"LLM response timed out after {req_timeout}s")
                        try:
                            ready, _, _ = select.select([c.sock], [], [], 0.25)
                        except (OSError, ValueError):
                            if cancel_event.is_set():
                                return None, None
                            raise
                        if ready:
                            break
                if cancel_event.is_set():
                    _close_conn(c)
                    return None, None
                r = c.getresponse()
                return c, r
            except (http.client.RemoteDisconnected, http.client.BadStatusLine, http.client.CannotSendRequest, ConnectionResetError, BrokenPipeError):
                _close_conn(c)
                if reused and attempt_conn == 0 and not cancel_event.is_set():
                    continue
                raise
        return None, None

    preset_needs_key = any(p["id"] == (cfg.get("provider") or "").lower() and p.get("needs_key") for p in PROVIDER_PRESETS)
    if preset_needs_key and not (cfg.get("api_key") or "").strip():
        raise LLMHTTPError(401, f"No API key configured for '{cfg.get('provider')}'. Open Settings → Providers to connect it.")

    conn = None
    content_parts, reasoning_parts, tc_map, tps = [], [], {}, None
    tc_order, tc_id_to_key = 0, {}
    last_tc_key = None
    t_start = time.time()
    max_retries = 4
    for _try in range(max_retries + 1):
        try:
            conn, resp = _do_request(payload)
            if conn is None or resp is None:
                return "", "", [], None
            if resp.status == 400:
                err_body = resp.read().decode("utf-8", errors="replace")
                if not _is_context_limit_error(err_body) and any(k in err_body.lower() for k in ("chat_template_kwargs", "top_k", "min_p", "presence_penalty", "frequency_penalty", "seed", "stop", "reasoning_effort", "reasoning", "unknown", "extra_body")):
                    _close_conn(conn)
                    for k in ("top_k", "min_p", "presence_penalty", "frequency_penalty", "seed", "stop", "chat_template_kwargs", "reasoning_effort", "reasoning"):
                        payload.pop(k, None)
                    conn, resp = _do_request(payload)
                    if conn is None or resp is None:
                        return "", "", [], None
                else:
                    raise LLMHTTPError(resp.status, err_body)
            if resp.status in (429, 502, 503, 504) and _try < max_retries and not cancel_event.is_set():
                retry_hdr = resp.getheader("Retry-After") or ""
                err_body = resp.read().decode("utf-8", errors="replace")
                _close_conn(conn)
                conn = None
                try:
                    wait_s = max(1.0, min(15.0, float(retry_hdr.strip())))
                except Exception:
                    wait_s = min(12.0, 2.0 * (2 ** _try))
                end_wait = time.time() + wait_s
                while time.time() < end_wait and not cancel_event.is_set():
                    time.sleep(0.25)
                continue
            if resp.status >= 400:
                err_body = resp.read().decode("utf-8", errors="replace")
                raise LLMHTTPError(resp.status, err_body)
            break
        except (OSError, http.client.HTTPException):
            _close_conn(conn)
            conn = None
            if _try < 2 and not cancel_event.is_set():
                time.sleep(1.5 * (2 ** _try))
                continue
            if not cancel_event.is_set():
                raise
            return "", "", [], None

    stream_clean_eof = False
    try:
        # Keep socket timeout at full idle budget (90s) and poll readiness with select() instead of
        # a 1s socket timeout — in Python 3.12+/3.13+, any TimeoutError on HTTPResponse.readline()
        # permanently poisons SocketIO ("OSError: cannot read from timed out object").
        if conn.sock is not None:
            try:
                conn.sock.settimeout(90.0)
            except OSError:
                pass
        idle_deadline = time.time() + 90.0
        last_ui_emit = 0.0
        last_tool_emit = 0.0
        dirty_text = False
        tc_arg_chars = 0
        c_chars = 0
        r_chars = 0
        while not cancel_event.is_set():
            # Wait for socket readability (or buffered SSL bytes) in 0.25s slices so cancel stays instant
            sock_obj = getattr(conn, "sock", None)
            has_pending = bool(sock_obj is not None and hasattr(sock_obj, "pending") and sock_obj.pending() > 0)
            if not has_pending and sock_obj is not None:
                # Also check if resp.fp already has buffered bytes in its BufferedReader
                fp_buf = getattr(resp, "fp", None)
                has_buf = bool(fp_buf is not None and hasattr(fp_buf, "peek") and getattr(resp, "chunk_left", 0))
                if not has_buf:
                    try:
                        ready, _, _ = select.select([sock_obj], [], [], 0.25)
                    except (OSError, ValueError):
                        if cancel_event.is_set():
                            break
                        raise
                    if not ready:
                        if time.time() > idle_deadline:
                            raise TimeoutError("LLM stream stalled for 90s")
                        continue
            raw_line = resp.readline()
            idle_deadline = time.time() + 90.0
            if not raw_line:
                stream_clean_eof = True
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                try:
                    # Drain any trailing chunk terminator so keep-alive socket is clean
                    resp.read()
                except Exception:
                    pass
                stream_clean_eof = True
                break
            try:
                j = json.loads(data)
            except Exception:
                continue
            if j.get("timings", {}).get("predicted_per_second"):
                tps = float(j["timings"]["predicted_per_second"])
            delta = (j.get("choices") or [{}])[0].get("delta") or {}
            if delta.get("reasoning_content"):
                rc = delta["reasoning_content"]
                reasoning_parts.append(rc)
                r_chars += len(rc)
                dirty_text = True
            if delta.get("content"):
                cc = delta["content"]
                content_parts.append(cc)
                c_chars += len(cc)
                dirty_text = True
            now = time.time()
            if dirty_text and (now - last_ui_emit) >= 0.06:
                cur_c = "".join(content_parts)
                cur_r = "".join(reasoning_parts)
                est_tps = tps or round(((c_chars + r_chars + tc_arg_chars) / 4.0) / max(0.25, now - t_start), 1)
                on_chunk(cur_c, cur_r, est_tps)
                last_ui_emit = now
                dirty_text = False
            for tc in delta.get("tool_calls") or []:
                tc_id = tc.get("id")
                raw_idx = tc.get("index")
                fn = tc.get("function") or {}
                fn_name = fn.get("name") or ""
                # Gemini OpenAI-compat often emits index=0 (or omits index) for EVERY parallel tool call,
                # giving each call a distinct id. Key slots by id first so parallel calls NEVER concatenate!
                if tc_id:
                    if tc_id in tc_id_to_key:
                        key = tc_id_to_key[tc_id]
                    else:
                        key = tc_order
                        tc_order += 1
                        tc_id_to_key[tc_id] = key
                elif raw_idx is not None and raw_idx in tc_map and not (fn_name and tc_map[raw_idx]["function"]["name"] and fn_name != tc_map[raw_idx]["function"]["name"]):
                    key = raw_idx
                elif last_tc_key is not None and raw_idx is None:
                    key = last_tc_key
                else:
                    key = tc_order
                    tc_order += 1
                last_tc_key = key
                slot = tc_map.setdefault(key, {"id": tc_id or f"call_{uuid.uuid4().hex[:10]}", "type": "function", "function": {"name": "", "arguments": ""}})
                if tc_id:
                    slot["id"] = tc_id
                if tc.get("extra_content"):
                    slot["extra_content"] = tc["extra_content"]
                if tc.get("thought_signature"):
                    slot["thought_signature"] = tc["thought_signature"]
                if fn_name:
                    # Only set name once per slot when a complete name repeats (prevents find_filesfind_files)
                    if not slot["function"]["name"]:
                        slot["function"]["name"] = fn_name
                    elif tc_id is None and fn_name not in slot["function"]["name"]:
                        slot["function"]["name"] += fn_name
                if fn.get("arguments"):
                    arg_chunk = fn["arguments"]
                    slot["function"]["arguments"] += arg_chunk
                    tc_arg_chars += len(arg_chunk)
                if on_tool_progress and (now - last_tool_emit) >= 0.2:
                    est_tps = tps or round(((c_chars + r_chars + tc_arg_chars) / 4.0) / max(0.25, now - t_start), 1)
                    active_fn = slot["function"]["name"] or "tool"
                    # Extract target filename if streaming write_file/edit_file for crisp live status
                    path_hint = ""
                    if active_fn in ("write_file", "edit_file"):
                        pm = re.search(r'"path"\s*:\s*"([^"]{1,80})"', slot["function"]["arguments"][:300])
                        if pm:
                            path_hint = os.path.basename(pm.group(1).replace("\\", "/"))
                    on_tool_progress(active_fn, path_hint, len(slot["function"]["arguments"]), est_tps)
                    last_tool_emit = now
        if dirty_text:
            cur_c = "".join(content_parts)
            cur_r = "".join(reasoning_parts)
            est_tps = tps or round(((c_chars + r_chars + tc_arg_chars) / 4.0) / max(0.25, time.time() - t_start), 1)
            on_chunk(cur_c, cur_r, est_tps)
        if not tps and (c_chars + r_chars + tc_arg_chars) > 0:
            tps = round(((c_chars + r_chars + tc_arg_chars) / 4.0) / max(0.25, time.time() - t_start), 1)
    except (OSError, http.client.HTTPException):
        if not cancel_event.is_set():
            raise
    finally:
        if on_conn:
            on_conn(None)
        can_reuse = (
            stream_clean_eof
            and not cancel_event.is_set()
            and resp is not None
            and not getattr(resp, "will_close", True)
            and getattr(resp, "isclosed", lambda: True)()
        )
        if can_reuse:
            _return_llm_conn(is_https, host, port, conn)
        else:
            _close_conn(conn)

    fc = "".join(content_parts)
    fr = "".join(reasoning_parts)
    m = re.match(r"^<think>([\s\S]*?)</think>\s*", fc)
    if m:
        fr = (fr + "\n" + m.group(1).strip()).strip()
        fc = fc[m.end():]
    return fc, fr, [tc_map[k] for k in sorted(tc_map.keys())], tps


PERSONAS = {
    "ctf": (
        "SPECIALIZATION — Security, Reverse Engineering & CTF Analysis (Authorized Local Lab):\n"
        "- Triage systematically: identify file type, architecture, protections, protocol framing, and attack surface before guessing.\n"
        "- Work from mathematical invariants and concrete byte/register evidence, never brute-force blindly.\n"
        "- Write clean, reproducible solver/verification scripts, run them against the real artifact, and confirm the exact output/flag empirically.\n"
        "- Report key findings, exact offsets/lines, and final verified proof concisely."
    ),
    "coder": (
        "SPECIALIZATION — Web Beast / Principal Full-Stack & Design-Systems Engineer:\n"
        "- Ground & Root-Cause: Read real files, `repo_map`, and cross-file callers (`find_references`) before editing. Verify CSS framework setup (`package.json`) BEFORE writing utility classes.\n"
        "- Flagship Visual & 3D Craft: Zero neon spheres behind text, zero aurora slop, zero broken `images.unsplash.com` URLs (use custom inline SVG/Canvas/local UI mockups). Always include a visible sticky `<header>`/`<nav>`, fit Hero headline + CTA cleanly above the fold (`1440x900`), and separate 3D `<canvas>` cleanly from text (2-column split or subtle low-opacity wireframe).\n"
        "- Security & Speed: Escape output, validate inputs, enforce authz/CSRF/SSRF/path-traversal boundaries, never leak secrets, keep bundles lean and fast.\n"
        "- Live Proof: Start local servers yourself (`run_command(background=True)`), inspect via `browser_action`, and fix every `[Browser Diagnostics]` & `[Browser Visual Audit]` defect before declaring done."
    ),
    "critic": (
        "SPECIALIZATION — Staff Code, Security & Architecture Reviewer:\n"
        "- Hunt for real defects: broken invariants, subtle logic bugs, race conditions, state desyncs, resource/handle leaks, missing error handling, performance bottlenecks, and security vulnerabilities.\n"
        "- Check cross-file callers (`find_references`) and edge cases (empty/null, Windows paths, large inputs, concurrency, failure paths).\n"
        "- Rank issues by real severity with exact `file:line`, concrete failure mechanism, and minimal fix. Zero nitpicking, zero sycophancy."
    ),
    "orchestrator": (
        "SPECIALIZATION — Master Multi-Agent Orchestrator:\n"
        "- Map the repo (`repo_map` + parallel `read_file`), decompose complex work into independent slices (`update_plan`), and delegate parallel `delegate_task` subagents (`role='research'` / `role='implement'`) with clear file ownership and interface contracts.\n"
        "- Integrate outputs cleanly, run `review_changes`, verify with `run_tests` and `browser_action`, and report exact receipts."
    ),
}


def _build_swarm_session_context(session, workdir):
    """Build compact session history + repo map so Swarm roles NEVER forget the original task on follow-ups like 'finish'."""
    parts = []
    msgs = (session or {}).get("messages") or []
    user_msgs = [
        str(m.get("content") or "").strip()
        for m in msgs
        if m.get("role") == "user" and not m.get("hidden_obs") and str(m.get("content") or "").strip()
    ]
    # Include the first substantive user prompt (the original goal) + recent user turns
    primary_goal = next((u for u in user_msgs if len(u) >= 15), user_msgs[0] if user_msgs else "")
    if primary_goal:
        parts.append(f"[Original Project Goal]\n{primary_goal[:1800]}")
    if len(user_msgs) > 1:
        recent_u = [u[:220] for u in user_msgs[-5:] if u != primary_goal]
        if recent_u:
            parts.append("[Recent User Follow-ups]\n" + "\n".join(f"- {u}" for u in recent_u))
    # Include latest substantive assistant summary (skip empty/no-output swarm stubs)
    asst_notes = [
        str(m.get("content") or "").strip()
        for m in msgs
        if m.get("role") == "assistant" and not m.get("tool_calls")
        and "(no output)" not in str(m.get("content") or "")
        and len(str(m.get("content") or "").strip()) > 60
    ]
    if asst_notes:
        parts.append(f"[Latest Progress Summary]\n{asst_notes[-1][:1800]}")
    if workdir and os.path.isdir(workdir):
        rm = build_repo_map(workdir, max_chars=1600)
        if rm and not rm.startswith("("):
            parts.append(f"[Current Workspace Repo Map — do not blindly re-list every folder]\n{rm}")
    return "\n\n".join(parts)


def _detect_swarm_topology(task, swarm_type="auto"):
    """Detect Swarm topology: 'council' (3-way parallel debate/architecture), 'parallel' (dual parallel builders), or 'standard'."""
    st = (swarm_type or "auto").strip().lower()
    if st in ("council", "parallel", "standard"):
        return st
    low = (task or "").strip().lower()
    if low.startswith("/council"):
        return "council"
    if low.startswith("/parallel"):
        return "parallel"
    # Auto-route to Council for pure architecture/design/brainstorm/trade-off prompts that don't ask to write files
    wants_design = bool(re.search(r"\b(brainstorm|system design|architecture design|rfc|trade-?offs?|compare approaches|debate|design review)\b", low))
    wants_code = bool(re.search(r"\b(implement|build|create files|write code|fix bug|patch|edit|pytest|npm run)\b", low))
    if wants_design and not wants_code:
        return "council"
    return "standard"


def run_swarm_job(sid, task, workdir, swarm_type="auto"):
    """Multi-agent Swarm supporting 3 topologies:
    - standard: Architect -> Builder -> Critic -> Synthesizer
    - council:  3 opposing experts in parallel (Systems Architect, Red-Team Skeptic, Product/Judge Strategist) -> Synthesizer
    - parallel: Architect -> 2 parallel Builders (Core + UI/Tests) -> Critic -> Synthesizer
    """
    cfg = load_config()
    cancel = threading.Event()
    topology = _detect_swarm_topology(task, swarm_type)
    clean_task = re.sub(r"^/(council|parallel)\s+", "", (task or "").strip(), flags=re.I)

    if topology == "council":
        council_roles = [
            ("Principal Architect", "Propose the cleanest, most scalable architecture with concrete capacity/latency math, data models, and a Mermaid diagram. Do NOT edit files."),
            ("Red-Team Skeptic", "Attack the problem from failure modes, concurrency/partition hazards, security vulnerabilities, cost traps, and operational blind spots. Propose concrete mitigations. Do NOT edit files."),
            ("Product & Judge Strategist", "Evaluate user value, MVP scope, hackathon/competition impact, what to cut, and the fastest path to a demoable, winning execution plan. Do NOT edit files."),
        ]
        with JOBS_LOCK:
            JOBS[sid] = {
                "status": "running", "step": 1, "max_steps": 2, "detail": "Council Swarm: 3 experts debating in parallel...",
                "started_at": time.time(), "cancel": cancel, "live_content": "", "live_reasoning": "",
                "live_tps": 0, "queue_pos": 0, "tool_started_at": 0, "conn": None,
            }
        try:
            session = load_session(sid)
            session["plan"] = [{"title": r, "status": "in_progress"} for r, _ in council_roles] + [{"title": "Synthesizer", "status": "pending"}]
            save_session(session)
            session_ctx = _build_swarm_session_context(session, workdir)
            def _run_council_member(idx_r):
                r_name, r_inst = idx_r
                sys_m = f"You are the {r_name} on an elite Technical Council.\n{r_inst}\nWorkspace: {workdir}"
                usr_m = (f"{session_ctx}\n\n" if session_ctx else "") + f"Topic / Request: {clean_task}"
                c_cfg = dict(cfg)
                c_cfg["model"] = _select_routed_model(cfg, "critic" if "Skeptic" in r_name else "council")
                c_out, _, _, _ = stream_llm_turn(c_cfg, [{"role": "system", "content": sys_m}, {"role": "user", "content": usr_m}], [], cancel, lambda *a: None)
                return r_name, (c_out or "(no output)")[:5000]
            reports = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                futs = [pool.submit(_run_council_member, item) for item in council_roles]
                for idx_c, fut in enumerate(futs):
                    rn, rt = fut.result()
                    reports.append((rn, rt))
                    session["plan"][idx_c]["status"] = "done"
                    session["messages"].append({"role": "assistant", "content": f"**[{rn}]**\n\n{rt}", "reasoning": "", "ts": datetime.datetime.now().isoformat()})
            save_session(session)
            if not cancel.is_set():
                session["plan"][3]["status"] = "in_progress"
                save_session(session)
                with JOBS_LOCK:
                    JOBS[sid]["step"] = 2
                    JOBS[sid]["detail"] = "Council [Synthesizer] merging decision matrix..."
                merged = "\n\n".join(f"### {rn}\n{rt}" for rn, rt in reports)
                syn_msgs = [
                    {"role": "system", "content": "You are the Council Synthesizer. Reconcile all 3 expert perspectives into: (1) Decision Matrix & Trade-Offs, (2) Recommended Architecture (with Mermaid diagram), (3) Top Critical Risks & Mitigations, and (4) Concrete Step-by-Step Execution Plan."},
                    {"role": "user", "content": f"Topic: {clean_task}\n\nCouncil Perspectives:\n{merged}"},
                ]
                c, r, _, tps = stream_llm_turn(cfg, syn_msgs, [], cancel, lambda ch, reas, tv=None: None)
                a_msg = {"role": "assistant", "content": f"**[Council Synthesis]**\n\n{c}", "reasoning": r, "ts": datetime.datetime.now().isoformat()}
                if tps: a_msg["tps"] = round(tps, 1)
                session["messages"].append(a_msg)
                session["plan"][3]["status"] = "done"
                save_session(session)
            with JOBS_LOCK:
                JOBS[sid]["status"] = "stopped" if cancel.is_set() else "done"
                JOBS[sid]["detail"] = "Council complete" if not cancel.is_set() else "Stopped"
                JOBS[sid]["live_content"] = ""
                JOBS[sid]["live_reasoning"] = ""
            gc.collect()
            return
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            with JOBS_LOCK:
                JOBS[sid]["status"] = "error"
                JOBS[sid]["detail"] = err[:120]
            return

    task = clean_task
    roles = [
        ("Architect", "Plan the exact approach, key files/risks, and concrete remaining steps. Do NOT edit files. Use the provided Repo Map instead of blindly re-listing every directory. Keep it crisp and technical."),
        ("Builder", "Execute the plan completely using tools (write_file, edit_file, run_command, run_tests, browser_action). Ship complete production code with zero stubs, verify builds/tests pass, and launch the live browser when building web apps."),
        ("Critic", "Audit what the Builder produced for real bugs: cross-subsystem concurrency/lock races (e.g. checkpoint/flush vs concurrent writers, coarse locks blocking disjoint keys), disk/CRC corruption, resource/handle leaks, type/build errors, security risks, and browser console/404 errors (including missing favicon). Write adversarial tests or fix defects directly with exact file:line evidence."),
    ]
    if topology == "parallel":
        roles = [
            ("Architect", "Split the task into 2 DISJOINT file-ownership tracks: Track A (Core/Backend/Logic) and Track B (UI/API/Tests) so two Builders can work safely without editing the same files. Do NOT edit files."),
            ("Builder-Core", "Execute ONLY Track A (Core/Backend/Logic) from the Architect's plan using tools. Do NOT touch Track B files."),
            ("Builder-UI-Tests", "Execute ONLY Track B (UI/API/Tests) from the Architect's plan using tools, and run full verification tests once ready."),
            ("Critic", "Audit both tracks together for integration bugs, concurrency/lock races, security flaws, missing verification, and fix defects directly."),
        ]
    with JOBS_LOCK:
        JOBS[sid] = {
            "status": "running", "step": 1, "max_steps": 4, "detail": "Swarm: starting...",
            "started_at": time.time(), "cancel": cancel, "live_content": "", "live_reasoning": "",
            "live_tps": 0, "queue_pos": 0, "tool_started_at": 0, "conn": None,
        }

    try:
        session = load_session(sid)
        session["plan"] = [{"title": r, "status": "pending"} for r, _ in roles] + [{"title": "Synthesizer", "status": "pending"}]
        save_session(session)
        reports = []
        read_only_names = {"list_files", "read_file", "search_text", "find_files", "repo_map", "find_references", "web_search", "fetch_url", "use_skill", "describe_mcp_tool"}
        preset_prompt = (cfg.get("system_prompt") or "").strip()
        builder_steps = max(25, min(60, int(cfg.get("max_steps", 40) or 40)))

        for idx, (role_name, role_inst) in enumerate(roles):
            if cancel.is_set():
                break
            session["plan"][idx]["status"] = "in_progress"
            save_session(session)
            with JOBS_LOCK:
                JOBS[sid]["step"] = idx + 1
                JOBS[sid]["detail"] = f"Swarm [{role_name}] working..."
                JOBS[sid]["live_content"] = ""
                JOBS[sid]["live_reasoning"] = ""
                JOBS[sid]["live_tps"] = 0

            def on_chunk(c, r, tps_val=None):
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["live_content"] = c
                        JOBS[sid]["live_reasoning"] = r
                        if tps_val:
                            JOBS[sid]["live_tps"] = tps_val

            def on_conn_r(conn):
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["conn"] = conn

            def on_swarm_tool_prog(fn_name, path_hint, arg_bytes, est_tps, _rn=role_name):
                with JOBS_LOCK:
                    if sid in JOBS:
                        kb = f"{arg_bytes / 1024:.1f} KB" if arg_bytes >= 1024 else f"{arg_bytes} B"
                        if fn_name == "write_file" and path_hint:
                            JOBS[sid]["detail"] = f"Swarm [{_rn}] writing {path_hint} ({kb})..."
                        elif fn_name == "edit_file" and path_hint:
                            JOBS[sid]["detail"] = f"Swarm [{_rn}] editing {path_hint} ({kb})..."
                        else:
                            JOBS[sid]["detail"] = f"Swarm [{_rn}] preparing {fn_name} ({kb})..."
                        if est_tps:
                            JOBS[sid]["live_tps"] = est_tps

            session_ctx = _build_swarm_session_context(session, workdir)
            prior = "\n\n".join(f"### {rn} Report\n{rt}" for rn, rt in reports)
            sys_msg = (
                f"You are the {role_name} agent in a multi-agent Swarm.\n{role_inst}\n"
                f"Workspace: {workdir}\nOS: {os.name} ({sys.platform}).\n"
                f"Speed rule: batch independent reads/writes and `write_file`+`run_command` in one turn. "
                f"Never use port {PORT} for preview servers (use 4173, 3000, or 5173)."
            )
            if preset_prompt and (role_name == "Architect" or role_name.startswith("Builder")):
                sys_msg += f"\n\n[Active Engineering Standards]\n{preset_prompt}"
            if role_name == "Architect" or role_name.startswith("Builder"):
                auto_sk = build_auto_skills_block(task)
                if auto_sk:
                    sys_msg += "\n\n" + auto_sk
            user_msg = (
                (f"{session_ctx}\n\n" if session_ctx else "")
                + f"Latest User Request: {task}"
                + (f"\n\nPrior Swarm Reports:\n{prior}" if prior else "")
            )
            msgs = [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}]
            if role_name == "Architect":
                role_tools = [t for t in TOOLS if t["function"]["name"] in read_only_names]
                role_mode = "plan"
            elif role_name.startswith("Builder") or role_name == "Critic":
                role_tools = [t for t in TOOLS if t["function"]["name"] not in ("delegate_task", "update_plan", "create_schedule") and not (os.name == "nt" and t["function"]["name"] == "run_linux_command")]
                role_mode = "agent"
            else:
                role_tools = []
                role_mode = "plan"
            final_text = []
            touched_actions = []
            role_steps = 8 if role_name == "Architect" else (builder_steps if role_name.startswith("Builder") else 12)
            last_step_failed = False
            swarm_last_fail_sig = None
            swarm_repeat_fail = 0
            for r_step in range(role_steps):
                if cancel.is_set():
                    break
                # Prune bulky succeeded write_file/apply_patch payloads from older assistant turns inside this role
                if len(msgs) > 4:
                    swarm_ok_ids = {
                        tm.get("tool_call_id") for tm in msgs
                        if tm.get("role") == "tool" and tm.get("tool_call_id") and not _is_tool_failure(str(tm.get("content") or ""))
                    }
                    for mi in range(2, len(msgs) - 2):
                        mm = msgs[mi]
                        if mm.get("role") == "assistant" and mm.get("tool_calls"):
                            for mtc in mm["tool_calls"]:
                                if mtc.get("id") not in swarm_ok_ids:
                                    continue
                                mfn = (mtc.get("function") or {}).get("name") or ""
                                marg = (mtc.get("function") or {}).get("arguments") or ""
                                if mfn in ("write_file", "apply_patch") and isinstance(marg, str) and len(marg) > 1500:
                                    try:
                                        mp = json.loads(marg)
                                        if isinstance(mp, dict) and mfn == "write_file" and isinstance(mp.get("content"), str) and len(mp["content"]) > 1200:
                                            mtc["function"]["arguments"] = json.dumps({"path": mp.get("path", ""), "content": f"<<HISTORY_OMITTED: {len(mp['content'])} chars already saved to {mp.get('path', 'disk')}>>"})
                                        elif isinstance(mp, dict) and mfn == "apply_patch" and isinstance(mp.get("patch"), str) and len(mp["patch"]) > 1500:
                                            mtc["function"]["arguments"] = json.dumps({"patch": f"<<HISTORY_OMITTED: {len(mp['patch'])} char patch already applied>>"})
                                    except Exception:
                                        pass
                acquired = acquire_llm_slot(sid, cancel)
                if not acquired:
                    break
                try:
                    turn_cfg = dict(cfg)
                    role_kind = "architect" if role_name == "Architect" else ("builder" if role_name.startswith("Builder") else "critic")
                    routed_m = _select_routed_model(cfg, role_kind)
                    if routed_m:
                        turn_cfg["model"] = routed_m
                    base_eff = (cfg.get("reasoning_effort") or "medium").strip().lower()
                    if base_eff == "high" and r_step >= 1 and not last_step_failed:
                        turn_cfg["reasoning_effort"] = "medium"
                    c, r, tcs, tps = stream_llm_turn(turn_cfg, msgs, role_tools, cancel, on_chunk, on_conn_r, on_tool_progress=on_swarm_tool_prog)
                finally:
                    release_llm_slot(sid, acquired=True)
                if c:
                    final_text.append(c)
                a_entry = {"role": "assistant", "content": c}
                if r:
                    a_entry["reasoning_content"] = str(r)
                if tcs:
                    a_entry["tool_calls"] = tcs
                msgs.append(a_entry)
                if not tcs or cancel.is_set():
                    break
                last_step_failed = False
                for tc in tcs:
                    if cancel.is_set():
                        break
                    fn = tc["function"]["name"]
                    fn_args, parse_err = _parse_tool_args_safe(tc["function"].get("arguments"))
                    with JOBS_LOCK:
                        if sid in JOBS:
                            JOBS[sid]["detail"] = f"Swarm [{role_name}] running {fn}..."
                            JOBS[sid]["tool_started_at"] = time.time()
                    s_fail_sig = (fn, json.dumps(fn_args or {}, sort_keys=True))
                    if parse_err:
                        res_txt, meta = parse_err, {}
                    elif s_fail_sig == swarm_last_fail_sig and swarm_repeat_fail >= 3:
                        res_txt = (
                            f"ERROR: [Loop Breaker — Hard Block] Refused to execute identical failing call `{fn}` "
                            f"({swarm_repeat_fail + 1}x in a row). Change arguments, inspect the error, or switch approach."
                        )
                        meta = {}
                    else:
                        res_txt, meta = execute_tool(fn, fn_args, workdir, sid=sid, mode=role_mode)
                        if fn in ("write_file", "edit_file", "apply_patch", "run_command", "run_tests", "browser_action"):
                            lbl = fn_args.get("path") or fn_args.get("command") or fn_args.get("url") or fn_args.get("action") or ""
                            touched_actions.append(f"{fn}({str(lbl)[:60]})")
                    with JOBS_LOCK:
                        if sid in JOBS:
                            JOBS[sid]["tool_started_at"] = 0
                    if _is_tool_failure(res_txt):
                        last_step_failed = True
                        if s_fail_sig == swarm_last_fail_sig:
                            swarm_repeat_fail += 1
                        else:
                            swarm_last_fail_sig = s_fail_sig
                            swarm_repeat_fail = 1
                    else:
                        swarm_last_fail_sig = None
                        swarm_repeat_fail = 0
                    res_txt = spool_large_tool_output(sid, fn, res_txt)
                    msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": fn, "content": res_txt})
                    t_msg = {"role": "tool", "tool_call_id": tc["id"], "name": fn, "args": fn_args or {}, "content": res_txt, "ts": datetime.datetime.now().isoformat()}
                    if meta.get("image_url"): t_msg["image_url"] = meta["image_url"]
                    session["messages"].append(t_msg)
                save_session(session)

            # Never emit "(no output)" when a role did real tool work up to its step cap
            if not final_text and not cancel.is_set():
                if touched_actions:
                    final_text.append(f"Completed {len(touched_actions)} action(s) before step cap ({role_steps}): " + ", ".join(touched_actions[-10:]))
                else:
                    final_text.append(f"Completed inspection ({role_steps} step budget).")
            report_body = ("\n".join(final_text).strip() or "(cancelled)")[:6000]
            reports.append((role_name, report_body))
            session["messages"].append({
                "role": "assistant",
                "content": f"**[{role_name}]**\n\n{report_body}",
                "reasoning": "",
                "ts": datetime.datetime.now().isoformat(),
            })
            session["plan"][idx]["status"] = "done"
            save_session(session)

        if not cancel.is_set():
            session["plan"][-1]["status"] = "in_progress"
            save_session(session)
            with JOBS_LOCK:
                JOBS[sid]["step"] = len(roles) + 1
                JOBS[sid]["max_steps"] = len(roles) + 1
                JOBS[sid]["detail"] = "Swarm [Synthesizer] merging..."
                JOBS[sid]["live_content"] = ""
                JOBS[sid]["live_reasoning"] = ""
            def on_chunk_s(c, r, tps_val=None):
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["live_content"] = c
                        JOBS[sid]["live_reasoning"] = r
                        if tps_val: JOBS[sid]["live_tps"] = tps_val
            def on_conn_s(conn):
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["conn"] = conn
            syn_ctx = _build_swarm_session_context(session, workdir)
            all_rep = "\n\n".join(f"## {rn}\n{rt}" for rn, rt in reports)
            syn_msgs = [
                {"role": "system", "content": "You are the Swarm Coordinator. Synthesize the Architect, Builder, and Critic reports into ONE crisp, decisive, verified final response. Highlight concrete results and any open risks."},
                {"role": "user", "content": (f"{syn_ctx}\n\n" if syn_ctx else "") + f"Latest Request: {task}\n\n{all_rep}"},
            ]
            acquired = acquire_llm_slot(sid, cancel)
            if acquired:
                try:
                    c, r, _, tps = stream_llm_turn(cfg, syn_msgs, [], cancel, on_chunk_s, on_conn_s)
                finally:
                    release_llm_slot(sid, acquired=True)
                if not cancel.is_set() or c:
                    a_msg = {"role": "assistant", "content": f"**[Swarm Summary]**\n\n{c}", "reasoning": r, "ts": datetime.datetime.now().isoformat()}
                    if tps: a_msg["tps"] = round(tps, 1)
                    session["messages"].append(a_msg)
                    session["plan"][-1]["status"] = "done"
                    save_session(session)

        with JOBS_LOCK:
            JOBS[sid]["status"] = "stopped" if cancel.is_set() else "done"
            JOBS[sid]["detail"] = "Swarm complete" if not cancel.is_set() else "Stopped"
            JOBS[sid]["live_content"] = ""
            JOBS[sid]["live_reasoning"] = ""
            JOBS[sid]["tool_started_at"] = 0
        gc.collect()
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        session = load_session(sid)
        if session:
            session["messages"].append({"role": "error", "content": err, "ts": datetime.datetime.now().isoformat()})
            save_session(session)
        with JOBS_LOCK:
            JOBS[sid]["status"] = "error"
            JOBS[sid]["detail"] = err[:120]
            JOBS[sid]["live_content"] = ""
            JOBS[sid]["live_reasoning"] = ""
        gc.collect()


def run_job(sid, mode, workdir, goal_mode=False, persona="default"):
    cfg = load_config()
    session_init = load_session(sid) or {}
    eff_persona = persona if persona in PERSONAS else (session_init.get("persona") or persona)
    if eff_persona in PERSONAS:
        cfg["system_prompt"] = cfg.get("system_prompt", DEFAULT_CONFIG["system_prompt"]) + "\n\n" + PERSONAS[eff_persona]
    # Respect configured temperature authoritatively (session override or global/preset config), clamped to [0.0, 2.0]
    raw_temp = session_init.get("temperature") if session_init.get("temperature") is not None else cfg.get("temperature", 0.6)
    try:
        cfg["temperature"] = max(0.0, min(2.0, float(raw_temp)))
    except Exception:
        cfg["temperature"] = 0.6
    cancel = threading.Event()
    base_tools = _tools_for_mode(mode)
    # Default: lazy MCP (zero full MCP tool schemas in prompt; use describe_mcp_tool + call_mcp_tool).
    # Set "mcp_eager_tools": true in config.json to opt back into eager injection.
    active_tools = list(base_tools) + (MCP_MANAGER.get_openai_tools() if cfg.get("mcp_eager_tools") else [])
    if mode == "chat":
        max_steps = 4
    elif mode == "plan":
        max_steps = max(4, min(30, int(cfg.get("plan_max_steps", 20) or 20)))
    else:
        raw_steps = int(cfg.get("max_steps", 100) or 100)
        max_steps = 120 if goal_mode else max(1, min(200, raw_steps))

    with JOBS_LOCK:
        JOBS[sid] = {
            "status": "running", "step": 1, "max_steps": max_steps,
            "detail": "Starting...", "started_at": time.time(),
            "cancel": cancel, "live_content": "", "live_reasoning": "",
            "live_tps": 0, "queue_pos": 0, "tool_started_at": 0, "conn": None,
            "queued_msgs": [],
        }

    def _drain_queued_user_msgs(sess):
        with JOBS_LOCK:
            q = JOBS.get(sid, {}).get("queued_msgs")
            if not q:
                return 0
            batch = list(q)
            q.clear()
        for qm in batch:
            sess["messages"].append(qm)
        save_session(sess)
        return len(batch)

    try:
        session = load_session(sid)
        compaction_noted = False
        last_fail_sig = None
        repeat_fail_count = 0
        recent_tool_sigs = []
        recent_tool_actions = []
        last_browser_url = None
        same_url_browser_streak = 0
        zero_think_streak = 0
        stall_streak = 0
        last_had_tools = False
        read_cache = {}  # (resolved_path, start_line, end_line) -> (step_last_read, tool_call_id)
        auto_critic_ran = False
        def _rc_hit(rk, cur_step):
            if not rk:
                return None
            for cand in (rk, (rk[0], 1, 0)):
                ent = read_cache.get(cand)
                if ent is not None:
                    prev_s = ent[0] if isinstance(ent, tuple) else ent
                    if (cur_step - prev_s) <= 18:
                        return prev_s
            return None
        step = 0
        while step < max_steps:
            if cancel.is_set():
                break
            if _drain_queued_user_msgs(session):
                stall_streak = 0
                if step >= max_steps - 3:
                    max_steps = min(max_steps + 6, 200)
                    with JOBS_LOCK:
                        if sid in JOBS:
                            JOBS[sid]["max_steps"] = max_steps
            with JOBS_LOCK:
                JOBS[sid]["step"] = step + 1
                JOBS[sid]["detail"] = "Thinking..."
                JOBS[sid]["live_content"] = ""
                JOBS[sid]["live_reasoning"] = ""
                JOBS[sid]["live_tps"] = 0
                JOBS[sid]["tool_started_at"] = 0

            def on_chunk(c, r, tps_val=None):
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["live_content"] = c
                        JOBS[sid]["live_reasoning"] = r
                        if tps_val:
                            JOBS[sid]["live_tps"] = tps_val

            def on_conn(conn):
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["conn"] = conn

            def on_tool_progress(fn_name, path_hint, arg_bytes, est_tps):
                with JOBS_LOCK:
                    if sid in JOBS:
                        kb = f"{arg_bytes / 1024:.1f} KB" if arg_bytes >= 1024 else f"{arg_bytes} B"
                        if fn_name == "write_file" and path_hint:
                            JOBS[sid]["detail"] = f"Writing {path_hint} ({kb})..."
                        elif fn_name == "edit_file" and path_hint:
                            JOBS[sid]["detail"] = f"Editing {path_hint} ({kb})..."
                        else:
                            JOBS[sid]["detail"] = f"Preparing {fn_name} ({kb})..."
                        if est_tps:
                            JOBS[sid]["live_tps"] = est_tps

            acquired = acquire_llm_slot(sid, cancel)
            if not acquired:
                break
            try:
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["queue_pos"] = 1
                        JOBS[sid]["detail"] = "Thinking..."

                # Automatic context-window overflow & vision-unsupported retry loop
                retry_budgets = [None, 80000, 42000, 20000]
                last_ctx_err = None
                force_drop_images = (not _model_supports_vision(cfg))
                content = reasoning = ""
                tool_calls = []
                tps = None
                json_parse_retries = 0
                for attempt, budget in enumerate(retry_budgets):
                    if cancel.is_set():
                        break
                    cmeta = {}
                    is_ctx_retry = (last_ctx_err is not None)
                    llm_msgs = build_llm_messages(
                        session, cfg,
                        max_chars=(budget if is_ctx_retry else None),
                        drop_images=(force_drop_images or (is_ctx_retry and attempt >= 2)),
                        aggressive=(is_ctx_retry and attempt >= 1),
                        compaction_meta=cmeta,
                    )
                    # Evict read_cache entries whose read_file output was masked/compacted/dropped from context
                    _masked = cmeta.get("masked_tc_ids") or set()
                    if _masked:
                        for _rk in [k for k, v in read_cache.items() if isinstance(v, tuple) and v[1] in _masked]:
                            read_cache.pop(_rk, None)
                    if json_parse_retries > 0:
                        llm_msgs.append({
                            "role": "user",
                            "content": "Your previous tool call failed JSON parsing (unescaped quote or newline in a long command). Retry with a shorter single-line command or put multi-line scripts in a file first, ensuring valid JSON arguments.",
                        })
                    if cmeta.get("dropped"):
                        # Summarize newly evicted messages in batches (>=8 newly dropped msgs) so memory stays current without thrashing KV cache
                        prev_cnt = int(session.get("summary_count", 0))
                        if attempt == 0 and (prev_cnt == 0 or cmeta["dropped"] >= prev_cnt + 8) and not cancel.is_set():
                            with JOBS_LOCK:
                                if sid in JOBS:
                                    JOBS[sid]["detail"] = "Distilling smart context memory..."
                            evicted_all = cmeta.get("evicted_items", [])
                            new_evicted = evicted_all[prev_cnt:] if (prev_cnt > 0 and prev_cnt < len(evicted_all)) else evicted_all
                            new_sum = summarize_evicted_with_llm(
                                cfg,
                                session.get("rolling_summary", ""),
                                new_evicted,
                                cancel,
                                on_conn,
                            )
                            if new_sum:
                                session["rolling_summary"] = new_sum
                                session["summary_count"] = cmeta["dropped"]
                                save_session(session)
                                # Inject updated summary directly into system prompt snapshot
                                if llm_msgs and llm_msgs[0].get("role") == "system":
                                    sys_c = llm_msgs[0]["content"]
                                    snap_marker = "\n\n[Working Memory Snapshot —"
                                    if snap_marker in sys_c:
                                        llm_msgs[0]["content"] = sys_c.split(snap_marker, 1)[0] + f"{snap_marker} {cmeta['dropped']} earlier messages compacted]\n{new_sum}"
                            with JOBS_LOCK:
                                if sid in JOBS:
                                    JOBS[sid]["detail"] = "Thinking..."
                        if not compaction_noted:
                            compaction_noted = True
                            label = "semantic memory" if session.get("rolling_summary") else "high-signal digest"
                            session["messages"].append({
                                "role": "info",
                                "content": f"Smart context compaction active ({cmeta['dropped']} older messages distilled into {label}).",
                                "ts": datetime.datetime.now().isoformat(),
                            })
                            save_session(session)
                    try:
                        # Default lazy MCP keeps context lean; set mcp_eager_tools=true in config.json for legacy eager mode
                        base_tools = _tools_for_mode(mode)
                        active_tools = list(base_tools) + (MCP_MANAGER.get_openai_tools() if cfg.get("mcp_eager_tools") else [])
                        # Adaptive reasoning effort: preserve configured high effort on turn 0, plan mode, or after any failure;
                        # step down to medium on routine follow-up turns so simple edit/server/browser calls don't stall for 6-8s.
                        turn_cfg = dict(cfg)
                        if bool(cfg.get("smart_routing")):
                            rk = "plan" if (mode == "plan" or (mode == "agent" and step == 0)) else ("execute" if mode == "agent" else "main")
                            rm = _select_routed_model(cfg, rk)
                            if rm and rm != turn_cfg.get("model"):
                                turn_cfg["model"] = rm
                                with JOBS_LOCK:
                                    if sid in JOBS:
                                        tag = "Idea" if rk == "plan" else "Exec"
                                        JOBS[sid]["detail"] = f"Thinking ({tag}: {rm.split('/')[-1]})..."
                        base_effort = (cfg.get("reasoning_effort") or "medium").strip().lower()
                        if mode == "agent" and base_effort == "high" and step >= 1 and repeat_fail_count == 0 and stall_streak == 0:
                            turn_cfg["reasoning_effort"] = "medium"
                        content, reasoning, tool_calls, tps = stream_llm_turn(turn_cfg, llm_msgs, active_tools, cancel, on_chunk, on_conn, on_tool_progress=on_tool_progress)
                        last_ctx_err = None
                        break
                    except LLMHTTPError as he:
                        if he.status in (400, 404, 422) and _is_vision_unsupported_error(he.body) and not force_drop_images and attempt < len(retry_budgets) - 1:
                            _mark_model_non_vision(cfg)
                            force_drop_images = True
                            with JOBS_LOCK:
                                if sid in JOBS:
                                    JOBS[sid]["detail"] = "Text-only model detected — retrying without image attachments..."
                            continue
                        if he.status == 500 and "parse tool call" in (he.body or "").lower() and json_parse_retries < 2 and attempt < len(retry_budgets) - 1:
                            json_parse_retries += 1
                            with JOBS_LOCK:
                                if sid in JOBS:
                                    JOBS[sid]["detail"] = f"Malformed tool JSON — auto-retrying ({json_parse_retries}/2)..."
                            continue
                        if he.status == 400 and _is_context_limit_error(he.body) and attempt < len(retry_budgets) - 1:
                            last_ctx_err = he
                            n_ctx = _extract_n_ctx(he.body)
                            if n_ctx:
                                next_budget = max(10000, int((n_ctx - int(cfg.get("max_tokens", 4096)) - 1500) * 2.5))
                                retry_budgets[attempt + 1] = min(retry_budgets[attempt + 1] or next_budget, next_budget)
                            with JOBS_LOCK:
                                if sid in JOBS:
                                    JOBS[sid]["detail"] = "Context limit hit — auto-compacting & retrying..."
                            continue
                        raise
                if last_ctx_err is not None:
                    raise last_ctx_err
            finally:
                release_llm_slot(sid, acquired=True)
                with JOBS_LOCK:
                    if sid in JOBS:
                        JOBS[sid]["queue_pos"] = 0

            if cancel.is_set() and not content and not tool_calls:
                break

            a_msg = {"role": "assistant", "content": content, "reasoning": reasoning, "ts": datetime.datetime.now().isoformat()}
            if tps: a_msg["tps"] = round(tps, 1)
            if tool_calls: a_msg["tool_calls"] = tool_calls
            session["messages"].append(a_msg)
            save_session(session)

            if cancel.is_set():
                last_had_tools = False
                break
            if not tool_calls:
                last_had_tools = False
                if _drain_queued_user_msgs(session):
                    step += 1
                    continue
                # Auto-Critic Verification Gate (goal_mode + agent + mutated files -> 1 clean-context Staff review pass)
                if goal_mode and mode == "agent" and not auto_critic_ran and not cancel.is_set() and step < max_steps - 2:
                    sd = session_diff(sid) if safe_id(sid) else ""
                    if sd and not sd.startswith(("No file edits", "Invalid session", "(no net changes)")):
                        auto_critic_ran = True
                        with JOBS_LOCK:
                            if sid in JOBS:
                                JOBS[sid]["detail"] = "Auto-Critic Gate: auditing changes for critical bugs..."
                        if acquire_llm_slot(sid, cancel):
                            try:
                                verdict = run_independent_code_review(
                                    workdir, sid, cfg, cancel,
                                    focus="critical bugs, cross-subsystem concurrency/lock races, security, resource leaks, missing verification",
                                )
                            finally:
                                release_llm_slot(sid, acquired=True)
                        else:
                            verdict = ""
                        if "CHANGES_REQUESTED" in verdict and ("[Critical]" in verdict or "[High]" in verdict):
                            session["messages"].append({
                                "role": "info",
                                "content": "Auto-Critic Gate flagged Critical/High defect(s) — triggering automated repair pass.",
                                "ts": datetime.datetime.now().isoformat(),
                            })
                            session["messages"].append({
                                "role": "user",
                                "content": (
                                    "[Auto-Critic Gate — Independent Code Review]\n"
                                    f"{verdict}\n\n"
                                    "Fix every [Critical] and [High] finding above, re-run tests/checks, and confirm everything passes."
                                ),
                                "ts": datetime.datetime.now().isoformat(),
                            })
                            save_session(session)
                            step += 1
                            continue
                break
            last_had_tools = True

            if mode == "agent" and not (reasoning or "").strip() and not (content or "").strip():
                zero_think_streak += 1
            else:
                zero_think_streak = 0

            # Pre-parse args and run independent read-only tool calls in parallel when 2+ are requested
            parsed_calls = []
            for tc in tool_calls:
                fn = tc["function"]["name"]
                fn_args, parse_err = _parse_tool_args_safe(tc["function"].get("arguments"))
                parsed_calls.append((tc, fn, fn_args, parse_err))

            prefetched = {}
            par_indices = [
                idx for idx, (_tc, fn, fn_args, parse_err) in enumerate(parsed_calls)
                if not parse_err and fn in PARALLEL_SAFE_TOOLS and not (
                    fn == "read_file" and fn_args.get("path") and _rc_hit((
                        resolve_path(fn_args["path"], workdir),
                        int(fn_args.get("start_line") or 1),
                        int(fn_args.get("end_line") or 0),
                    ), step) is not None
                )
            ]
            if len(par_indices) >= 2 and not cancel.is_set():
                with JOBS_LOCK:
                    JOBS[sid]["detail"] = f"Running {len(par_indices)} read-only tools in parallel..."
                    JOBS[sid]["tool_started_at"] = time.time()
                _par_cap = 3 if LOW_RAM_MODE else 6
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(_par_cap, len(par_indices))) as pool:
                    fut_map = {
                        pool.submit(execute_tool, parsed_calls[idx][1], parsed_calls[idx][2], workdir, sid, mode): idx
                        for idx in par_indices
                    }
                    for fut in concurrent.futures.as_completed(fut_map):
                        idx = fut_map[fut]
                        try:
                            prefetched[idx] = fut.result()
                        except Exception as exc:
                            prefetched[idx] = (f"ERROR: {type(exc).__name__}: {exc}", {})

            step_stalled = False
            step_had_progress = False
            session_dirty = False
            for tc_idx, (tc, fn, fn_args, parse_err) in enumerate(parsed_calls):
                if cancel.is_set():
                    break
                if parse_err:
                    t_msg = {"role": "tool", "tool_call_id": tc["id"], "name": fn, "args": {}, "content": parse_err, "ts": datetime.datetime.now().isoformat()}
                    session["messages"].append(t_msg)
                    session_dirty = True
                    continue
                with JOBS_LOCK:
                    JOBS[sid]["detail"] = f"Running {fn}..."
                    JOBS[sid]["tool_started_at"] = time.time()
                if fn == "update_plan" and isinstance(fn_args.get("steps"), list):
                    session["plan"] = fn_args["steps"]
                    save_session(session)
                    session_dirty = False
                if fn in ("write_file", "edit_file", "apply_patch", "delete_file", "move_file"):
                    if fn == "apply_patch":
                        read_cache.clear()
                    else:
                        for pk in ("path", "src", "dst"):
                            if fn_args.get(pk):
                                rp = resolve_path(fn_args[pk], workdir)
                                for ck in [k for k in read_cache if k[0] == rp]:
                                    read_cache.pop(ck, None)
                fail_sig = (fn, json.dumps(fn_args, sort_keys=True))
                cmd_norm = re.sub(r"\s+", " ", str(fn_args.get("command") or "")).strip()
                primary_target = (
                    fn_args.get("action")
                    or fn_args.get("url")
                    or fn_args.get("query")
                    or fn_args.get("pattern")
                    or fn_args.get("symbol")
                    or fn_args.get("path")
                    or fn_args.get("name")
                    or fn_args.get("target")
                    or fn_args.get("task_id")
                    or cmd_norm
                )
                action_key = (fn, str(primary_target), str(fn_args.get("element_id") or fn_args.get("selector") or fn_args.get("url") or ""))
                read_key = None
                if fn == "read_file" and fn_args.get("path"):
                    read_key = (resolve_path(fn_args["path"], workdir), int(fn_args.get("start_line") or 1), int(fn_args.get("end_line") or 0))
                if tc_idx in prefetched:
                    result, meta = prefetched[tc_idx]
                    if read_key and not _is_tool_failure(result):
                        read_cache[read_key] = (step, tc.get("id", ""))
                elif fail_sig == last_fail_sig and repeat_fail_count >= 3:
                    result = (
                        f"ERROR: [Loop Breaker — Hard Block] Refused to execute identical failing call `{fn}` "
                        f"({repeat_fail_count + 1}x in a row). You MUST change arguments, use a different tool, or report the blocker."
                    )
                    meta = {}
                elif _rc_hit(read_key, step) is not None:
                    prev_step = _rc_hit(read_key, step)
                    result = (
                        f"[Loop Breaker — Redundant Read Blocked]: You already read `{fn_args.get('path')}` "
                        f"(at step {prev_step + 1}) and it has not changed. "
                        "Use the content already in context and move directly to planning, editing, or verification."
                    )
                    meta = {}
                elif fn == "delegate_task":
                    sub_task = fn_args.get("task", "")
                    sub_role = fn_args.get("role") or ("research" if mode != "agent" else "implement")
                    sub_steps = fn_args.get("max_steps") or 8
                    sub_wt = bool(fn_args.get("isolated_worktree"))
                    if acquire_llm_slot(sid, cancel):
                        try:
                            result = run_isolated_subagent(sub_task, workdir, sid, cfg, cancel, mode=mode, role=sub_role, max_steps=sub_steps, isolated_worktree=sub_wt)
                        finally:
                            release_llm_slot(sid, acquired=True)
                    else:
                        result = "Sub-agent cancelled."
                    meta = {}
                elif fn == "review_changes":
                    if acquire_llm_slot(sid, cancel):
                        try:
                            result = run_independent_code_review(workdir, sid, cfg, cancel, focus=fn_args.get("focus") or "")
                        finally:
                            release_llm_slot(sid, acquired=True)
                    else:
                        result = "Code review cancelled."
                    meta = {}
                else:
                    result, meta = execute_tool(fn, fn_args, workdir, sid=sid, mode=mode)
                    if read_key and not _is_tool_failure(result):
                        read_cache[read_key] = (step, tc.get("id", ""))
                with JOBS_LOCK:
                    JOBS[sid]["tool_started_at"] = 0
                # Loop Breaker: detect repeated failing calls, repeated low-progress calls, AND same-URL browser stagnation
                recent_tool_sigs.append(fail_sig)
                if len(recent_tool_sigs) > 8:
                    recent_tool_sigs.pop(0)
                recent_tool_actions.append(action_key)
                if len(recent_tool_actions) > 10:
                    recent_tool_actions.pop(0)

                if fn == "browser_action":
                    m_url = re.search(r"(?m)^URL:\s*(\S+)", str(result or ""))
                    cur_burl = m_url.group(1) if m_url else last_browser_url
                    if cur_burl and cur_burl == last_browser_url and fn_args.get("action") != "open":
                        same_url_browser_streak += 1
                    else:
                        last_browser_url = cur_burl
                        same_url_browser_streak = 1
                else:
                    same_url_browser_streak = 0

                if _is_tool_failure(result):
                    if fail_sig == last_fail_sig:
                        repeat_fail_count += 1
                    else:
                        last_fail_sig = fail_sig
                        repeat_fail_count = 1
                    if repeat_fail_count >= 2:
                        step_stalled = True
                        result += (
                            "\n\n[Loop Breaker]: This exact tool call just failed "
                            f"{repeat_fail_count} times in a row. Do NOT retry it unchanged — "
                            "change arguments, inspect the root cause, or switch approach."
                        )
                else:
                    last_fail_sig = None
                    repeat_fail_count = 0
                    if recent_tool_sigs[-4:].count(fail_sig) >= 2:
                        step_stalled = True
                        result += (
                            "\n\n[Loop Breaker]: You just repeated this EXACT tool call with the same arguments. "
                            "Stop repeating it — synthesize what you already learned or change strategy."
                        )
                    elif fn not in ("update_plan", "run_tests", "edit_file", "write_file", "read_file") and recent_tool_actions[-6:].count(action_key) >= 3:
                        step_stalled = True
                        result += (
                            f"\n\n[Loop Breaker]: You have called `{fn}` with the same action/target 3+ times recently "
                            "with no clear progress. Pause, step back, inspect root cause, or switch approach."
                        )
                    elif fn == "browser_action" and same_url_browser_streak >= 10:
                        step_stalled = True
                        result += (
                            f"\n\n[Loop Breaker — Page Stagnation]: You have run {same_url_browser_streak} consecutive browser actions "
                            f"on `{last_browser_url}` without navigating or completing the workflow. "
                            "Stop clicking blindly — analyze what is blocking progress, use another tool (e.g. fetch_url/run_command), or move on."
                        )
                    else:
                        step_had_progress = True
                if zero_think_streak >= 3 and step_stalled and tc_idx == len(tool_calls) - 1:
                    result += (
                        "\n\n[Reflection Required]: You are repeating stalled tool calls with zero explanation. "
                        "Pause, inspect the exact root cause, and change strategy before your next tool call."
                    )
                # Spool large raw outputs to scratchpad so zero evidence is lost when compacted
                result = spool_large_tool_output(sid, fn, result)
                t_msg = {"role": "tool", "tool_call_id": tc["id"], "name": fn, "args": fn_args, "content": result, "ts": datetime.datetime.now().isoformat()}
                if meta.get("image_url"):
                    t_msg["image_url"] = meta["image_url"]
                session["messages"].append(t_msg)
                # Only inject a visual screenshot message when the model explicitly requests action='screenshot'
                # (live split-screen UI still updates via t_msg['image_url']; avoids fake user turns breaking Qwen tool chains!)
                b_act = (fn_args.get("action") or "").lower() if fn == "browser_action" else ""
                send_vision = _model_supports_vision(cfg) and ((fn != "browser_action") or (b_act in ("open", "click", "click_xy", "type", "select", "scroll", "back", "screenshot")))
                if meta.get("image") and send_vision:
                    session["messages"].append({
                        "role": "user",
                        "content": f"[Browser screenshot from {fn}]",
                        "images": [meta["image"]],
                        "attachments": [],
                        "hidden_obs": True,
                        "ts": datetime.datetime.now().isoformat(),
                    })
                session_dirty = True
            if session_dirty:
                save_session(session)
            if step_stalled and not step_had_progress:
                stall_streak += 1
            elif step_had_progress:
                stall_streak = 0
            if _drain_queued_user_msgs(session):
                stall_streak = 0
            step += 1
            if stall_streak >= 3:
                break

        # If the agent hit max_steps or stalled while still calling tools, force one clean final answer with tools disabled
        if last_had_tools and not cancel.is_set():
            with JOBS_LOCK:
                if sid in JOBS:
                    JOBS[sid]["detail"] = "Wrapping up final answer..."
                    JOBS[sid]["live_content"] = ""
                    JOBS[sid]["live_reasoning"] = ""
                    JOBS[sid]["tool_started_at"] = 0
            acquired = acquire_llm_slot(sid, cancel)
            if acquired:
                try:
                    llm_msgs = build_llm_messages(session, cfg)
                    llm_msgs.append({
                        "role": "user",
                        "content": "Stop calling tools now and give a clear, direct, complete answer summarizing everything you found or accomplished so far.",
                    })
                    c_fin, r_fin, _, tps_fin = stream_llm_turn(cfg, llm_msgs, [], cancel, on_chunk, on_conn)
                    if c_fin or r_fin:
                        fin_msg = {"role": "assistant", "content": c_fin, "reasoning": r_fin, "ts": datetime.datetime.now().isoformat()}
                        if tps_fin:
                            fin_msg["tps"] = round(tps_fin, 1)
                        session["messages"].append(fin_msg)
                        save_session(session)
                finally:
                    release_llm_slot(sid, acquired=True)
                    with JOBS_LOCK:
                        if sid in JOBS:
                            JOBS[sid]["queue_pos"] = 0

        with JOBS_LOCK:
            JOBS[sid]["status"] = "stopped" if cancel.is_set() else "done"
            JOBS[sid]["detail"] = "Stopped" if cancel.is_set() else "Done"
            JOBS[sid]["tool_started_at"] = 0
            JOBS[sid]["queue_pos"] = 0
            JOBS[sid]["live_content"] = ""
            JOBS[sid]["live_reasoning"] = ""
        gc.collect()
    except LLMHTTPError as e:
        err = str(e)
        session = load_session(sid)
        if session:
            session["messages"].append({"role": "error", "content": err, "ts": datetime.datetime.now().isoformat()})
            save_session(session)
        with JOBS_LOCK:
            JOBS[sid]["status"] = "error"
            JOBS[sid]["detail"] = err[:120]
            JOBS[sid]["live_content"] = ""
            JOBS[sid]["live_reasoning"] = ""
    except urllib.error.HTTPError as e:
        err = f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:500]}"
        session = load_session(sid)
        if session:
            session["messages"].append({"role": "error", "content": err, "ts": datetime.datetime.now().isoformat()})
            save_session(session)
        with JOBS_LOCK:
            JOBS[sid]["status"] = "error"
            JOBS[sid]["detail"] = err[:120]
            JOBS[sid]["live_content"] = ""
            JOBS[sid]["live_reasoning"] = ""
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        session = load_session(sid)
        if session:
            session["messages"].append({"role": "error", "content": err, "ts": datetime.datetime.now().isoformat()})
            save_session(session)
        with JOBS_LOCK:
            JOBS[sid]["status"] = "error"
            JOBS[sid]["detail"] = err[:120]
            JOBS[sid]["live_content"] = ""
            JOBS[sid]["live_reasoning"] = ""


class _BadRequestError(ValueError):
    """Raised on malformed HTTP JSON bodies or invalid client payloads (maps to HTTP 400)."""


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, fmt, *args):
        pass

    def _safe_cookie_token(self):
        tok = str(AUTH_TOKEN or "")
        return re.sub(r"[^a-zA-Z0-9._~-]", "", tok)

    def _is_https_request(self):
        if os.environ.get("MADRIGAL_TRUST_PROXY") != "1":
            return False
        xfp = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return xfp == "https"

    def _allowed_hosts(self):
        allowed = {
            f"127.0.0.1:{PORT}",
            f"localhost:{PORT}",
            f"[::1]:{PORT}",
            "127.0.0.1",
            "localhost",
            "[::1]",
        }
        extra = (os.environ.get("MADRIGAL_ALLOWED_HOSTS") or "").strip()
        if extra:
            for item in extra.split(","):
                h = item.strip().lower()
                if h:
                    allowed.add(h)
        return allowed

    def _check_auth(self):
        """Returns (ok, set_cookie_token). Always enforced whenever AUTH_TOKEN is set."""
        if not AUTH_TOKEN:
            return True, False
        import hmac
        from http.cookies import SimpleCookie
        hdr = (self.headers.get("X-Madrigal-Token") or "").strip()
        if hdr and hmac.compare_digest(hdr, AUTH_TOKEN):
            return True, False
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer ") and hmac.compare_digest(auth[7:].strip(), AUTH_TOKEN):
            return True, False
        ck_raw = self.headers.get("Cookie") or ""
        if ck_raw:
            ck = SimpleCookie()
            try:
                ck.load(ck_raw)
                if "madrigal_token" in ck and hmac.compare_digest(ck["madrigal_token"].value, AUTH_TOKEN):
                    return True, False
            except Exception:
                pass
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        qtok = (qs.get("token") or [""])[0].strip()
        if qtok and hmac.compare_digest(qtok, AUTH_TOKEN):
            return True, True
        return False, False

    def _send_security_headers(self, include_csp=False):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
        if include_csp:
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' data: https://fonts.gstatic.com; "
                "img-src 'self' data: blob: https:; "
                "connect-src 'self'; "
                "frame-src 'self' blob: data: http://127.0.0.1:* http://localhost:*; "
                "object-src 'none'; "
                "base-uri 'none'; "
                "form-action 'self'; "
                "frame-ancestors 'none'",
            )

    def _host_ok(self):
        """Block DNS rebinding attacks by strictly validating Host header in ALL modes."""
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return False
        if host in self._allowed_hosts():
            return True
        # When explicitly using a remote tunnel with AUTH_TOKEN, allow configured tunnel suffixes
        # only if AUTH_TOKEN is set and host matches a safe hostname syntax (no whitespace/control chars).
        if AUTH_TOKEN and os.environ.get("MADRIGAL_ALLOW_TUNNEL") == "1":
            return bool(re.fullmatch(r"[a-z0-9.-]+(:\d{1,5})?", host))
        return False

    def _origin_ok(self):
        if not self._host_ok():
            return False
        sfs = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sfs == "cross-site":
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if origin.lower() == "null":
            return False
        parsed = urllib.parse.urlparse(origin)
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        o_host = parsed.netloc.lower()
        req_host = (self.headers.get("Host") or "").strip().lower()
        if o_host in self._allowed_hosts() and o_host == req_host:
            return True
        if AUTH_TOKEN and os.environ.get("MADRIGAL_ALLOW_TUNNEL") == "1" and o_host == req_host:
            return True
        return False

    def _send_json(self, code, obj):
        try:
            import gzip as _gz
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            ae = (self.headers.get("Accept-Encoding") or "").lower()
            use_gz = len(raw) > 2048 and "gzip" in ae
            body = _gz.compress(raw, compresslevel=5) if use_gz else raw
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if use_gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _read_json(self, max_bytes=512 * 1024):
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            raise _BadRequestError("Chunked transfer encoding not supported (411)")
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        try:
            n = int(raw_len)
        except ValueError:
            raise _BadRequestError("Invalid Content-Length header")
        if n < 0 or n > max_bytes:
            raise _BadRequestError(f"Payload size out of bounds (0..{max_bytes} bytes)")
        if not n:
            return {}
        try:
            parsed_body = json.loads(self.rfile.read(n).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _BadRequestError(f"Invalid JSON body: {exc}")
        if not isinstance(parsed_body, dict):
            raise _BadRequestError("JSON body must be an object")
        return parsed_body

    def do_GET(self):
        try:
            return self._do_GET()
        except _BadRequestError as bre:
            return self._send_json(400, {"error": str(bre)})
        except Exception as exc:
            _LOGGER.exception("Unhandled GET error on %s", self.path)
            return self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _do_GET(self):
        auth_ok, set_cookie = self._check_auth()
        if not auth_ok:
            return self._send_json(401, {"error": "unauthorized — open with ?token=YOUR_SECRET"})
        if not self._origin_ok():
            return self._send_json(403, {"error": "forbidden origin"})
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            if set_cookie and AUTH_TOKEN:
                safe_tok = self._safe_cookie_token()
                cookie_val = f"madrigal_token={safe_tok}; Path=/; HttpOnly; SameSite=Strict"
                if self._is_https_request():
                    cookie_val += "; Secure"
                try:
                    self.send_response(303)
                    self.send_header("Location", "/")
                    self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                    self._send_security_headers(include_csp=True)
                    self.send_header("Set-Cookie", cookie_val)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass
                return
            import gzip as _gz
            st = os.stat(UI_PATH)
            ckey = (st.st_mtime_ns, st.st_size)
            with _UI_CACHE_LOCK:
                if _UI_CACHE["key"] != ckey:
                    with open(UI_PATH, "rb") as f:
                        raw_ui = f.read()
                    _UI_CACHE["raw"] = raw_ui
                    _UI_CACHE["gz"] = _gz.compress(raw_ui, compresslevel=6)
                    _UI_CACHE["key"] = ckey
                raw_ui = _UI_CACHE["raw"]
                gz_ui = _UI_CACHE["gz"]
            ae = (self.headers.get("Accept-Encoding") or "").lower()
            use_gz = "gzip" in ae
            body = gz_ui if use_gz else raw_ui
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                if use_gz:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self._send_security_headers(include_csp=True)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass
            return

        if path.startswith("/assets/"):
            fn = path.split("/", 2)[2]
            if not safe_id(fn):
                return self._send_json(400, {"error": "bad filename"})
            fp = os.path.join(BASE_DIR, "assets", fn)
            if not os.path.isfile(fp):
                return self._send_json(404, {"error": "not found"})
            with open(fp, "rb") as f:
                body = f.read()
            ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
            try:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-cache, must-revalidate")
                self._send_security_headers()
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass
            return

        if path.startswith("/uploads/"):
            fn = path.split("/", 2)[2]
            if not safe_id(fn):
                return self._send_json(400, {"error": "bad filename"})
            fp = os.path.join(UPLOADS_DIR, fn)
            if not os.path.isfile(fp):
                return self._send_json(404, {"error": "not found"})
            ext = os.path.splitext(fn)[1].lower()
            safe_inline_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".txt", ".mp3", ".wav", ".mp4", ".webm"}
            is_safe_inline = ext in safe_inline_exts
            ctype = (mimetypes.guess_type(fp)[0] or "application/octet-stream") if is_safe_inline else "application/octet-stream"
            try:
                fsize = os.path.getsize(fp)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self._send_security_headers()
                if not is_safe_inline:
                    self.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(fn)}"')
                self.send_header("Content-Length", str(fsize))
                self.end_headers()
                with open(fp, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, length=65536)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass
            return

        if path == "/api/config":
            return self._send_json(200, _redact_config(_config_with_effective_ctx(load_config())))

        if path == "/api/storage":
            return self._send_json(200, {
                "data_dir": DATA_DIR,
                "uploads_bytes": _dir_size_bytes(UPLOADS_DIR),
                "checkpoints_bytes": _dir_size_bytes(CHECKPOINTS_DIR),
                "sessions_bytes": _dir_size_bytes(SESSIONS_DIR),
                "logs_bytes": _dir_size_bytes(LOGS_DIR),
                "browser_profile_bytes": _dir_size_bytes(BROWSER_PROFILE_DIR),
                "whisper_loaded": _WHISPER_MODEL is not None,
            })

        if path == "/api/providers":
            return self._send_json(200, {"providers": PROVIDER_PRESETS})

        if path == "/api/usage":
            now_ts = time.time()
            with _USAGE_CACHE_LOCK:
                if _USAGE_CACHE["data"] is not None and (now_ts - _USAGE_CACHE["ts"]) < 5.0:
                    return self._send_json(200, _USAGE_CACHE["data"])
            cfg = load_config()
            sessions = []
            total_msgs = 0
            total_user = 0
            total_asst = 0
            total_tool_msgs = 0
            total_tool_calls = 0
            total_reasoning = 0
            est_in_tok = 0
            est_out_tok = 0
            tps_vals = []
            tool_counts = {}
            agent_sessions = 0
            chat_sessions = 0
            if os.path.isdir(SESSIONS_DIR):
                for fn in os.listdir(SESSIONS_DIR):
                    if not fn.endswith(".json"):
                        continue
                    try:
                        with open(os.path.join(SESSIONS_DIR, fn), "r", encoding="utf-8") as f:
                            s = json.load(f)
                    except Exception:
                        continue
                    msgs = s.get("messages") or []
                    mode = s.get("mode") or "chat"
                    if mode == "agent":
                        agent_sessions += 1
                    else:
                        chat_sessions += 1
                    s_chars = 0
                    s_tools = 0
                    for m in msgs:
                        total_msgs += 1
                        role = m.get("role")
                        c_len = len(str(m.get("content") or ""))
                        r_len = len(str(m.get("reasoning") or ""))
                        tc = m.get("tool_calls") or []
                        tc_len = len(json.dumps(tc)) if tc else 0
                        s_chars += c_len + r_len + tc_len
                        if role == "user":
                            total_user += 1
                            est_in_tok += (c_len // 4)
                        elif role == "assistant":
                            total_asst += 1
                            est_out_tok += ((c_len + r_len + tc_len) // 4)
                            if r_len > 0:
                                total_reasoning += 1
                            if m.get("tps"):
                                try:
                                    tps_vals.append(float(m["tps"]))
                                except Exception:
                                    pass
                            for call in tc:
                                total_tool_calls += 1
                                s_tools += 1
                                tn = (call.get("function") or {}).get("name") or "unknown"
                                tool_counts[tn] = tool_counts.get(tn, 0) + 1
                        elif role == "tool":
                            total_tool_msgs += 1
                            est_in_tok += (c_len // 4)
                    sessions.append({
                        "id": s.get("id") or fn[:-5],
                        "title": (s.get("title") or "Untitled")[:48],
                        "mode": mode,
                        "messages": len(msgs),
                        "tool_calls": s_tools,
                        "approx_tokens": s_chars // 4,
                        "updated_at": s.get("updated_at") or "",
                    })
            sessions.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
            top_tools = sorted(tool_counts.items(), key=lambda kv: kv[1], reverse=True)[:8]
            avg_tps = round(sum(tps_vals) / len(tps_vals), 1) if tps_vals else 0.0
            payload = {
                "provider": cfg.get("provider") or "colab",
                "model": cfg.get("model") or "",
                "effective_context_limit": _resolve_context_limit(cfg),
                "model_max_output_tokens": _infer_max_output_tokens(cfg.get("model") or "", cfg.get("provider") or ""),
                "connected_providers": len(cfg.get("provider_profiles") or {}) or 1,
                "sessions_total": len(sessions),
                "sessions_agent": agent_sessions,
                "sessions_chat": chat_sessions,
                "messages_total": total_msgs,
                "messages_user": total_user,
                "messages_assistant": total_asst,
                "messages_tool": total_tool_msgs,
                "tool_calls_total": total_tool_calls,
                "reasoning_turns": total_reasoning,
                "est_input_tokens": est_in_tok,
                "est_output_tokens": est_out_tok,
                "est_total_tokens": est_in_tok + est_out_tok,
                "avg_tps": avg_tps,
                "top_tools": [{"name": k, "count": v} for k, v in top_tools],
                "recent_sessions": sessions[:8],
            }
            with _USAGE_CACHE_LOCK:
                _USAGE_CACHE["ts"] = time.time()
                _USAGE_CACHE["data"] = payload
            return self._send_json(200, payload)

        if path == "/api/models/all":
            cfg = load_config()
            profiles = cfg.get("provider_profiles") or {}
            ctx_cache = cfg.get("model_context_limits") or {}
            preset_map = {p["id"]: p for p in PROVIDER_PRESETS}
            qs = urllib.parse.parse_qs(parsed.query)
            do_refresh = (qs.get("refresh") or ["0"])[0] == "1"
            cur_prov = cfg.get("provider") or "colab"
            cur_model = cfg.get("model") or ""
            # Collect all configured providers (active + saved profiles with base_url)
            configured_ids = []
            if cur_prov not in configured_ids:
                configured_ids.append(cur_prov)
            for pid, prof in profiles.items():
                if pid not in configured_ids and isinstance(prof, dict) and (prof.get("base_url") or (preset_map.get(pid) or {}).get("base_url")):
                    if prof.get("api_key") or not (preset_map.get(pid) or {}).get("needs_key", False):
                        configured_ids.append(pid)
            cached_lists = dict(cfg.get("provider_models_cache") or {})
            items = []
            errors = {}
            cache_dirty = False
            for pid in configured_ids:
                preset = preset_map.get(pid) or {"id": pid, "label": pid, "base_url": "", "default_model": "", "needs_key": False}
                prof = profiles.get(pid) or {}
                base_url = (prof.get("base_url") or (cfg.get("base_url") if pid == cur_prov else "") or preset.get("base_url") or "").strip()
                api_key = prof.get("api_key") if "api_key" in prof else (cfg.get("api_key") if pid == cur_prov else "")
                saved_model = (prof.get("model") or (cur_model if pid == cur_prov else "") or preset.get("default_model") or "").strip()
                models_for_p = list(cached_lists.get(pid) or [])
                if do_refresh and base_url and (api_key or not preset.get("needs_key", False)):
                    try:
                        fetched, meta = _fetch_provider_models(base_url, api_key, pid, timeout=8)
                        models_for_p = fetched
                        cached_lists[pid] = fetched
                        cache_dirty = True
                        if meta:
                            ctx_cache.update(meta)
                    except Exception as e:
                        errors[pid] = str(e)
                if saved_model and saved_model not in models_for_p:
                    models_for_p.insert(0, saved_model)
                items.append({
                    "provider": pid,
                    "label": preset.get("label") or pid,
                    "base_url": base_url,
                    "has_key": bool(api_key),
                    "active_model": saved_model,
                    "models": [
                        {
                            "id": m,
                            "context_limit": int(ctx_cache.get(m)) if isinstance(ctx_cache.get(m), (int, float)) else _infer_context_limit(m, pid),
                            "active": (pid == cur_prov and m == cur_model),
                        }
                        for m in models_for_p
                    ],
                })
            if cache_dirty:
                save_config({"provider_models_cache": cached_lists, "model_context_limits": ctx_cache})
            return self._send_json(200, {
                "current": {"provider": cur_prov, "model": cur_model, "effective_context_limit": _resolve_context_limit(cfg)},
                "providers": items,
                "errors": errors,
            })

        if path == "/api/health":
            return self._send_json(200, _check_provider_health(load_config(), timeout=5))

        if path == "/api/doctor":
            import importlib.util
            bins = {b: bool(shutil.which(b)) for b in [
                "python", "node", "npx", "uvx", "git", "gh", "vercel", "netlify",
                "wrangler", "firebase", "railway", "docker", "openssl", "curl",
                "rg", "jq", "strings", "file", "tshark", "r2", "gdb",
            ]}
            py_mods = {}
            for label, mod in [
                ("pycryptodome", "Crypto"), ("sympy", "sympy"), ("z3-solver", "z3"),
                ("capstone", "capstone"), ("scapy", "scapy"), ("pefile", "pefile"),
                ("pyelftools", "elftools"), ("pymupdf", "fitz"), ("pillow", "PIL"),
                ("playwright", "playwright"), ("faster-whisper", "faster_whisper"),
            ]:
                py_mods[label] = importlib.util.find_spec(mod) is not None
            mcp = MCP_MANAGER.status()
            return self._send_json(200, {
                "os": f"{os.name} ({sys.platform})",
                "colab_online": _colab_is_online(load_config(), timeout=3),
                "bins": bins,
                "python_packages": py_mods,
                "mcp_active_tools": len(mcp.get("active_tools") or []),
                "mcp_servers": len(mcp.get("servers") or []),
                "skills_indexed": len(load_skills_index()),
            })

        if path == "/api/skills":
            qs = urllib.parse.parse_qs(parsed.query)
            q = (qs.get("q") or [""])[0].strip().lower()
            idx = load_skills_index()
            items = [{"id": v["id"], "name": v["name"], "description": v["description"]} for v in idx.values() if not q or q in v["id"].lower() or q in v["description"].lower()]
            items.sort(key=lambda x: x["id"])
            return self._send_json(200, {"total": len(idx), "skills": items[:80]})

        if path == "/api/log":
            body = self._read_json(max_bytes=32 * 1024)
            msg = str(body.get("message") or "")[:600]
            src = str(body.get("source") or "ui")[:120]
            _LOGGER.error("[UI] %s — %s", src, msg)
            return self._send_json(200, {"ok": True})

        if path == "/api/storage/clean":
            removed = _housekeep_data_dir(max_browser_shots=10, max_ckpt_days=14)
            unloaded = _maybe_unload_idle_whisper()
            return self._send_json(200, {"ok": True, "removed": removed, "whisper_unloaded": unloaded})

        if path == "/api/memory":
            return self._send_json(200, {"memory": load_user_memory().replace("\n\n[Persistent User Memory]\n", "").strip()})

        if path == "/api/schedules":
            return self._send_json(200, {"schedules": load_schedules()})

        if path == "/api/approvals":
            items = load_approvals()
            pending = sum(1 for x in items if x.get("status") == "pending")
            return self._send_json(200, {"approvals": items, "pending": pending})

        if path == "/api/mcp":
            MCP_MANAGER.ensure_loaded()
            return self._send_json(200, MCP_MANAGER.status())

        if path == "/api/terminal/info":
            return self._send_json(200, {"os": f"{os.name} ({sys.platform})", "linux": detect_linux_env(), "remote_linux": {"configured": False, "url": ""}})

        if path == "/api/jobs":
            with JOBS_LOCK:
                now_ts = time.time()
                # Prune finished jobs older than 30 min so long desktop sessions don't leak memory
                stale_jids = [k for k, v in JOBS.items() if v.get("status") != "running" and (now_ts - float(v.get("started_at", now_ts))) > 1800]
                for sk in stale_jids[:50]:
                    JOBS.pop(sk, None)
                snap = {
                    k: {
                        "status": v["status"],
                        "step": v["step"],
                        "max_steps": v["max_steps"],
                        "detail": v["detail"],
                        "elapsed": round(now_ts - v["started_at"], 1),
                        "queue_pos": v.get("queue_pos", 0),
                        "live_tps": v.get("live_tps", 0),
                        "tool_elapsed": round(time.time() - v["tool_started_at"], 1) if v.get("tool_started_at") else 0,
                        "queued_msgs": [str(m.get("content") or "(attachment)")[:180] for m in (v.get("queued_msgs") or [])],
                        "msg_count": v.get("msg_count", 0),
                        "live_content": v.get("live_content", "") if v["status"] == "running" else "",
                        "live_reasoning": v.get("live_reasoning", "") if v["status"] == "running" else "",
                    }
                    for k, v in JOBS.items()
                }
            return self._send_json(200, {"jobs": snap, "browser": LIVE_BROWSER.state, "low_ram": LOW_RAM_MODE, "ram_gb": SYSTEM_RAM_GB})

        if path == "/api/browser/state":
            return self._send_json(200, LIVE_BROWSER.state)

        if path == "/api/files":
            qs = urllib.parse.parse_qs(parsed.query)
            wd = (qs.get("dir") or [load_config().get("default_workdir") or BASE_DIR])[0]
            return self._send_json(200, {"dir": wd, "entries": list_workspace_tree(wd)})

        if path == "/api/file":
            qs = urllib.parse.parse_qs(parsed.query)
            wd = (qs.get("dir") or [load_config().get("default_workdir") or BASE_DIR])[0]
            rel = (qs.get("path") or [""])[0]
            try:
                fp_abs = resolve_path(rel, wd)
            except ValueError:
                return self._send_json(403, {"error": "forbidden path"})
            fp_real = os.path.realpath(os.path.abspath(fp_abs))
            cfg_real = os.path.realpath(os.path.abspath(CONFIG_PATH))
            data_real = os.path.realpath(os.path.abspath(DATA_DIR))
            if fp_real == cfg_real or fp_real.startswith(data_real + os.sep) or not _is_within_workdir(fp_real, wd):
                return self._send_json(403, {"error": "path outside workspace"})
            if not os.path.isfile(fp_real):
                return self._send_json(404, {"error": "not found"})
            with open(fp_real, "r", encoding="utf-8", errors="replace") as f:
                content = f.read(120_000)
            return self._send_json(200, {"path": rel, "content": content, "size": os.path.getsize(fp_real)})

        if path == "/api/git":
            qs = urllib.parse.parse_qs(parsed.query)
            wd = (qs.get("dir") or [load_config().get("default_workdir") or BASE_DIR])[0]
            if not os.path.isdir(wd):
                return self._send_json(400, {"ok": False, "error": "invalid directory"})
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                st = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "status", "-sb"], cwd=wd, capture_output=True, text=True, timeout=10, creationflags=cflags)
                df = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "diff", "--stat"], cwd=wd, capture_output=True, text=True, timeout=10, creationflags=cflags)
                fdf = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "diff"], cwd=wd, capture_output=True, text=True, timeout=10, creationflags=cflags)
                sdf = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "diff", "--cached"], cwd=wd, capture_output=True, text=True, timeout=10, creationflags=cflags)
                br = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "rev-parse", "--abbrev-ref", "HEAD"], cwd=wd, capture_output=True, text=True, timeout=10, creationflags=cflags)
            except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
                return self._send_json(200, {"ok": False, "branch": "", "status": str(exc), "diff": "", "full_diff": "", "staged_diff": ""})
            return self._send_json(200, {
                "ok": st.returncode == 0,
                "branch": (br.stdout or "").strip() if br.returncode == 0 else "",
                "status": (st.stdout + st.stderr).strip(),
                "diff": (df.stdout + df.stderr).strip()[:8000],
                "full_diff": (fdf.stdout + fdf.stderr).strip()[:40000],
                "staged_diff": (sdf.stdout + sdf.stderr).strip()[:20000],
            })

        if path == "/api/sessions":
            qs = urllib.parse.parse_qs(parsed.query)
            return self._send_json(200, {"sessions": list_sessions((qs.get("q") or [""])[0]), "storage_dir": SESSIONS_DIR})

        if path.startswith("/api/sessions/") and path.endswith("/diff"):
            sid = path.split("/", 4)[3]
            return self._send_json(200, {"diff": session_diff(sid)}) if safe_id(sid) else self._send_json(400, {"error": "bad id"})

        if path.startswith("/api/sessions/") and path.endswith("/changes"):
            parts = path.split("/")
            sid = parts[3] if len(parts) == 5 else ""
            return self._send_json(200, session_changes_structured(sid)) if safe_id(sid) else self._send_json(400, {"error": "bad id"})

        if path.startswith("/api/sessions/") and path.endswith("/stats"):
            sid = path.split("/", 4)[3]
            s = load_session(sid) if safe_id(sid) else None
            if not s:
                return self._send_json(404, {"error": "not found"})
            msgs = s.get("messages", [])
            total_chars = sum(len(str(m.get("content", ""))) for m in msgs)
            tool_calls = sum(len(m.get("tool_calls") or []) for m in msgs if m.get("role") == "assistant")
            tps_vals = [m["tps"] for m in msgs if m.get("tps")]
            cidx = os.path.join(CHECKPOINTS_DIR, sid, "index.json")
            ckpts = 0
            if os.path.exists(cidx):
                try:
                    with open(cidx, "r", encoding="utf-8") as cf:
                        ckpts = len(json.load(cf))
                except Exception:
                    ckpts = 0
            return self._send_json(200, {
                "messages": len(msgs),
                "approx_tokens": total_chars // 4,
                "tool_calls": tool_calls,
                "avg_tps": round(sum(tps_vals) / len(tps_vals), 1) if tps_vals else 0,
                "checkpoints": ckpts,
            })

        if path.startswith("/api/sessions/") and path.endswith("/export"):
            sid = path.split("/", 4)[3]
            s = load_session(sid) if safe_id(sid) else None
            if not s:
                return self._send_json(404, {"error": "not found"})
            md = session_to_markdown(s).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{sid}.md"')
            self.send_header("Content-Length", str(len(md)))
            self.end_headers()
            self.wfile.write(md)
            return

        if path.startswith("/api/sessions/"):
            sid = path.split("/", 3)[3]
            if not safe_id(sid):
                return self._send_json(400, {"error": "bad id"})
            s = load_session(sid)
            if not s:
                return self._send_json(404, {"error": "not found"})
            with JOBS_LOCK:
                j = JOBS.get(sid)
                if j and j["status"] == "running":
                    s["job"] = {
                        "status": "running", "step": j["step"], "max_steps": j["max_steps"],
                        "detail": j["detail"], "elapsed": round(time.time() - j["started_at"], 1),
                        "live_content": j["live_content"], "live_reasoning": j["live_reasoning"],
                        "live_tps": j.get("live_tps", 0), "queue_pos": j.get("queue_pos", 0),
                        "tool_elapsed": round(time.time() - j["tool_started_at"], 1) if j.get("tool_started_at") else 0,
                    }
                elif j:
                    s["job"] = {"status": j["status"], "detail": j["detail"]}
            return self._send_json(200, s)

        return self._send_json(404, {"error": "not found"})

    def do_POST(self):
        try:
            return self._do_POST()
        except _BadRequestError as bre:
            return self._send_json(400, {"error": str(bre)})
        except Exception as exc:
            _LOGGER.exception("Unhandled POST error on %s", self.path)
            return self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _do_POST(self):
        auth_ok, _ = self._check_auth()
        if not auth_ok:
            return self._send_json(401, {"error": "unauthorized"})
        if not self._origin_ok():
            return self._send_json(403, {"error": "forbidden origin"})
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            return self._send_json(411, {"error": "chunked transfer encoding not supported"})
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/log":
            body = self._read_json(max_bytes=32 * 1024)
            msg = str(body.get("message") or "")[:600]
            src = str(body.get("source") or "ui")[:120]
            _LOGGER.error("[UI] %s — %s", src, msg)
            return self._send_json(200, {"ok": True})

        if path == "/api/storage/clean":
            removed = _housekeep_data_dir(max_browser_shots=10, max_ckpt_days=14)
            unloaded = _maybe_unload_idle_whisper()
            return self._send_json(200, {"ok": True, "removed": removed, "whisper_unloaded": unloaded})

        if path == "/api/memory":
            body = self._read_json()
            if body.get("replace") is not None:
                os.makedirs(DATA_DIR, exist_ok=True)
                with LOCK:
                    _atomic_write_text(MEMORY_PATH, str(body["replace"]))
                return self._send_json(200, {"ok": True})
            ok = append_user_memory(body.get("fact", ""))
            return self._send_json(200, {"ok": ok})

        if path == "/api/schedules":
            body = self._read_json()
            sc = add_schedule(body.get("name", ""), body.get("prompt", ""), body.get("every_minutes", 60), body.get("mode", "agent"), body.get("workdir"))
            return self._send_json(200, {"ok": True, "schedule": sc})

        if path == "/api/mcp/reload":
            return self._send_json(200, MCP_MANAGER.reload())

        if path == "/api/terminal/run":
            body = self._read_json()
            res = run_terminal_command(
                body.get("command", ""),
                workdir=body.get("workdir") or load_config().get("default_workdir") or BASE_DIR,
                shell=body.get("shell") or "auto",
                distro=body.get("distro") or "",
                timeout=max(5, min(120, int(body.get("timeout") or 60))),
            )
            return self._send_json(200, res)

        if path == "/api/mcp/toggle":
            body = self._read_json()
            name = (body.get("name") or "").strip()
            enabled = bool(body.get("enabled", False))
            cfg = ensure_mcp_config()
            servers = cfg.setdefault("servers", {})
            if name not in servers:
                return self._send_json(404, {"error": f"Unknown MCP server: {name}"})
            with LOCK:
                servers[name]["enabled"] = enabled
                _atomic_write_json(MCP_CONFIG_PATH, cfg, indent=2)
            return self._send_json(200, MCP_MANAGER.set_enabled(name, enabled, servers[name]))

        if path == "/api/mcp/save":
            body = self._read_json()
            name = re.sub(r"[^a-zA-Z0-9_-]", "-", (body.get("name") or "").strip())[:40]
            if not name:
                return self._send_json(400, {"error": "Server name is required"})
            url = (body.get("url") or "").strip()
            cmd = (body.get("command") or "").strip()
            args_raw = body.get("args")
            if isinstance(args_raw, str):
                args = [a for a in args_raw.split() if a]
            elif isinstance(args_raw, list):
                args = [str(a) for a in args_raw]
            else:
                args = []
            if not url and not cmd:
                return self._send_json(400, {"error": "Provide either a Command (stdio) or URL (HTTP)"})
            cfg = ensure_mcp_config()
            servers = cfg.setdefault("servers", {})
            entry = {
                "enabled": bool(body.get("enabled", True)),
                "description": (body.get("description") or "").strip()[:200],
            }
            if url:
                try:
                    _validate_outbound_url(url, allow_local=True)
                except ValueError as ve:
                    return self._send_json(400, {"error": f"Invalid MCP URL: {ve}"})
                entry["url"] = url
            else:
                entry["command"] = cmd
                entry["args"] = args
                entry["env"] = {}
            with LOCK:
                servers[name] = entry
                _atomic_write_json(MCP_CONFIG_PATH, cfg, indent=2)
            return self._send_json(200, MCP_MANAGER.reload())

        if path == "/api/approvals":
            body = self._read_json()
            if body.get("id") and body.get("decision") in ("approved", "rejected"):
                items = load_approvals()
                found = None
                for it in items:
                    if it.get("id") == body["id"]:
                        it["status"] = body["decision"]
                        it["decided_at"] = datetime.datetime.now().isoformat()
                        found = it
                        break
                if not found:
                    return self._send_json(404, {"error": "approval not found"})
                save_approvals(items)
                return self._send_json(200, {"ok": True, "approval": found})
            ap = add_approval(
                body.get("title", ""),
                body.get("action_summary", ""),
                body.get("target_url", ""),
                body.get("draft_text", ""),
                body.get("session_id", ""),
            )
            return self._send_json(200, {"ok": True, "approval": ap})

        if path == "/api/providers/save":
            body = self._read_json()
            pid = (body.get("provider") or "").strip().lower()
            if not pid:
                return self._send_json(400, {"ok": False, "error": "provider id required"})
            cfg = load_config()
            profiles = dict(cfg.get("provider_profiles") or {})
            preset_map = {p["id"]: p for p in PROVIDER_PRESETS}
            preset = preset_map.get(pid) or {}
            base_url = (body.get("base_url") or preset.get("base_url") or "").strip()
            raw_key = (body.get("api_key") or "").strip()
            old_prof = profiles.get(pid) if isinstance(profiles.get(pid), dict) else {}
            if _is_masked_secret(raw_key):
                api_key = old_prof.get("api_key", "")
            else:
                api_key = raw_key
            model = (body.get("model") or preset.get("default_model") or "").strip()
            if not base_url:
                return self._send_json(400, {"ok": False, "error": "API Base URL required"})
            try:
                _validate_outbound_url(base_url, allow_local=True)
            except ValueError as ve:
                return self._send_json(400, {"ok": False, "error": str(ve)})
            if _is_masked_secret(raw_key) and old_prof.get("base_url") and _origin_pair(base_url) != _origin_pair(old_prof.get("base_url")):
                return self._send_json(400, {"ok": False, "error": "Re-enter API key when changing provider base URL"})
            profiles[pid] = {"base_url": base_url, "api_key": api_key, "model": model}
            updates = {"provider_profiles": profiles}
            if body.get("set_active", False):
                updates.update({
                    "provider": pid,
                    "base_url": base_url,
                    "api_key": api_key,
                    "model": model,
                    "context_limit_mode": "auto",
                })
            # Optionally auto-fetch models right away when saving a connected provider
            fetch_err = ""
            fetched_count = 0
            if body.get("fetch_models", True) and (api_key or not preset.get("needs_key", False)):
                try:
                    models, meta = _fetch_provider_models(base_url, api_key, pid, timeout=8)
                    pc = dict(cfg.get("provider_models_cache") or {})
                    pc[pid] = models
                    updates["provider_models_cache"] = pc
                    fetched_count = len(models)
                    if meta:
                        ml = dict(cfg.get("model_context_limits") or {})
                        ml.update(meta)
                        updates["model_context_limits"] = ml
                except Exception as e:
                    fetch_err = str(e)
            saved = save_config(updates)
            return self._send_json(200, {
                "ok": True,
                "config": _redact_config(_config_with_effective_ctx(saved)),
                "fetched_count": fetched_count,
                "fetch_error": fetch_err,
            })

        if path == "/api/presets/save":
            body = self._read_json()
            name = (body.get("name") or "").strip()
            if not name:
                return self._send_json(400, {"ok": False, "error": "Preset name is required"})
            cfg = load_config()
            presets = list(cfg.get("agent_presets") or [])
            pid = (body.get("id") or "").strip() or ("preset_" + uuid.uuid4().hex[:8])
            entry = {
                "id": pid,
                "name": name,
                "description": (body.get("description") or "").strip(),
                "reasoning_effort": (body.get("reasoning_effort") or "medium").strip().lower(),
                "temperature": float(body.get("temperature", 0.6)),
                "max_steps": max(1, min(200, int(body.get("max_steps", 100)))),
                "review_policy": (body.get("review_policy") or "ask_risky").strip(),
                "terminal_policy": (body.get("terminal_policy") or "auto_safe").strip(),
                "browser_policy": (body.get("browser_policy") or "enabled").strip(),
                "system_prompt": body.get("system_prompt") or "",
            }
            if body.get("provider"):
                entry["provider"] = str(body.get("provider")).strip()
            if body.get("model"):
                entry["model"] = str(body.get("model")).strip()
            idx = next((i for i, x in enumerate(presets) if x.get("id") == pid), -1)
            if idx >= 0:
                presets[idx] = entry
            else:
                presets.append(entry)
            saved = save_config({"agent_presets": presets})
            return self._send_json(200, {"ok": True, "preset": entry, "config": _redact_config(_config_with_effective_ctx(saved))})

        if path == "/api/presets/apply":
            body = self._read_json()
            pid = (body.get("id") or "").strip()
            cfg = load_config()
            presets = list(cfg.get("agent_presets") or [])
            preset = next((x for x in presets if x.get("id") == pid), None)
            if not preset:
                return self._send_json(404, {"ok": False, "error": "Preset not found"})
            updates = {
                "active_preset_id": pid,
                "system_prompt": preset.get("system_prompt", cfg.get("system_prompt", "")),
                "temperature": float(preset.get("temperature", cfg.get("temperature", 0.6))),
                "reasoning_effort": preset.get("reasoning_effort", cfg.get("reasoning_effort", "medium")),
                "max_steps": int(preset.get("max_steps", cfg.get("max_steps", 20))),
                "review_policy": preset.get("review_policy", cfg.get("review_policy", "ask_risky")),
                "terminal_policy": preset.get("terminal_policy", cfg.get("terminal_policy", "auto_safe")),
                "browser_policy": preset.get("browser_policy", cfg.get("browser_policy", "enabled")),
            }
            saved = save_config(updates)
            return self._send_json(200, {"ok": True, "preset": preset, "config": _redact_config(_config_with_effective_ctx(saved))})

        if path == "/api/config":
            return self._send_json(200, _redact_config(_config_with_effective_ctx(save_config(self._read_json(), restrict_keys=True))))

        if path == "/api/models":
            body = self._read_json()
            cfg = load_config()
            base_url = (body.get("base_url") or cfg.get("base_url") or "").strip()
            stored_url = (cfg.get("base_url") or "").strip()
            provider = (body.get("provider") or cfg.get("provider") or "").strip()
            if "api_key" in body and not _is_masked_secret(body.get("api_key")):
                api_key = body.get("api_key") or ""
            else:
                # Never forward stored API key to a different host/scheme (prevents SSRF key exfiltration)
                if _origin_pair(base_url) != _origin_pair(stored_url) and stored_url:
                    return self._send_json(400, {"ok": False, "error": "Provide an api_key explicitly when changing base_url", "models": [], "model_meta": {}})
                api_key = cfg.get("api_key") or ""
            try:
                _validate_outbound_url(base_url, allow_local=True)
            except ValueError as ve:
                return self._send_json(400, {"ok": False, "error": str(ve), "models": [], "model_meta": {}})
            try:
                models, meta = _fetch_provider_models(base_url, api_key, provider)
                updates = {}
                if meta:
                    merged = dict(cfg.get("model_context_limits") or {})
                    merged.update(meta)
                    updates["model_context_limits"] = merged
                if provider:
                    pc = dict(cfg.get("provider_models_cache") or {})
                    pc[provider] = models
                    updates["provider_models_cache"] = pc
                if updates:
                    save_config(updates)
                return self._send_json(200, {"ok": True, "models": models, "model_meta": meta, "count": len(models)})
            except urllib.error.HTTPError as e:
                err_text = e.read().decode("utf-8", errors="replace")[:300]
                return self._send_json(200, {"ok": False, "error": f"HTTP {e.code}: {err_text or e.reason}", "models": [], "model_meta": {}})
            except Exception as e:
                return self._send_json(200, {"ok": False, "error": str(e), "models": [], "model_meta": {}})

        if path == "/api/model/switch":
            body = self._read_json()
            cfg = load_config()
            profiles = dict(cfg.get("provider_profiles") or {})
            preset_map = {p["id"]: p for p in PROVIDER_PRESETS}
            # Ensure current active provider stays saved in profiles before switching away
            cur_prov = (cfg.get("provider") or "colab").strip()
            if cur_prov and cur_prov not in profiles:
                profiles[cur_prov] = {
                    "base_url": cfg.get("base_url") or "",
                    "api_key": cfg.get("api_key") or "",
                    "model": cfg.get("model") or "",
                }
            target_prov = (body.get("provider") or cur_prov).strip()
            target_model = (body.get("model") or "").strip()
            prof = dict(profiles.get(target_prov) or {})
            preset = preset_map.get(target_prov) or {}
            base_url = (body.get("base_url") or prof.get("base_url") or preset.get("base_url") or "").strip()
            if not base_url:
                return self._send_json(400, {"ok": False, "error": f"No base_url configured for provider '{target_prov}'"})
            try:
                _validate_outbound_url(base_url, allow_local=True)
            except ValueError as exc:
                return self._send_json(400, {"ok": False, "error": f"Blocked base_url: {exc}"})
            saved_url = (prof.get("base_url") or (cfg.get("base_url") if target_prov == cur_prov else "") or "").strip()
            same_origin = (not saved_url) or (_origin_pair(base_url) == _origin_pair(saved_url))
            raw_key = body.get("api_key") if "api_key" in body else None
            if raw_key is not None and not _is_masked_secret(raw_key):
                api_key = str(raw_key)
            elif same_origin:
                api_key = prof.get("api_key") if "api_key" in prof else (cfg.get("api_key") if target_prov == cur_prov else "")
            else:
                # Never carry a stored API key over to a different base_url origin
                api_key = ""
            if not target_model:
                target_model = (prof.get("model") or preset.get("default_model") or "").strip()
            prof["base_url"] = base_url
            prof["api_key"] = api_key
            prof["model"] = target_model
            profiles[target_prov] = prof
            saved = save_config({
                "provider": target_prov,
                "base_url": base_url,
                "api_key": api_key,
                "model": target_model,
                "provider_profiles": profiles,
                "context_limit_mode": "auto",
            })
            return self._send_json(200, {"ok": True, "config": _redact_config(_config_with_effective_ctx(saved))})

        if path == "/api/health/test":
            body = self._read_json()
            cfg = load_config()
            test_cfg = dict(cfg)
            new_url = (body.get("base_url") or cfg.get("base_url") or "").strip()
            stored_url = (cfg.get("base_url") or "").strip()
            has_explicit_key = ("api_key" in body) and not _is_masked_secret(body.get("api_key"))
            if not has_explicit_key and _origin_pair(new_url) != _origin_pair(stored_url) and stored_url:
                return self._send_json(400, {"ok": False, "error": "Provide an api_key explicitly when testing a different base_url"})
            try:
                _validate_outbound_url(new_url, allow_local=True)
            except ValueError as ve:
                return self._send_json(400, {"ok": False, "error": str(ve)})
            for k in ("provider", "base_url", "model"):
                if k in body:
                    test_cfg[k] = body[k]
            if has_explicit_key:
                test_cfg["api_key"] = body["api_key"]
            return self._send_json(200, _check_provider_health(test_cfg, timeout=8))

        if path == "/api/browser/login":
            body = self._read_json()
            try:
                res = LIVE_BROWSER.run({"action": "login_window", "url": body.get("url") or "https://studio.youtube.com"})
                return self._send_json(200, {"ok": True, "text": res["text"]})
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})

        if path == "/api/browser/action":
            body = self._read_json()
            if body.get("action") == "open_external":
                u = (body.get("url") or LIVE_BROWSER.state.get("url") or "").strip()
                if not u:
                    return self._send_json(400, {"ok": False, "error": "No URL to open"})
                if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", u) and not u.lower().startswith(("http://", "https://")):
                    return self._send_json(400, {"ok": False, "error": "Only http/https URLs allowed"})
                parsed_u = urllib.parse.urlparse(u if "://" in u else "https://" + u)
                if parsed_u.scheme not in ("http", "https") or not parsed_u.netloc:
                    return self._send_json(400, {"ok": False, "error": "Only http/https URLs allowed"})
                safe_u = parsed_u.geturl()
                webbrowser.open(safe_u)
                return self._send_json(200, {"ok": True, "text": f"Opened {safe_u}", "state": LIVE_BROWSER.state})
            try:
                res = LIVE_BROWSER.run(body)
                return self._send_json(200, {"ok": True, "text": res["text"], "state": LIVE_BROWSER.state})
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})

        if path.startswith("/api/sessions/") and path.endswith("/undo"):
            sid = path.split("/", 4)[3]
            return self._send_json(200, undo_last_checkpoint(sid)) if safe_id(sid) else self._send_json(400, {"error": "bad id"})

        if path == "/api/git/commit":
            body = self._read_json()
            msg = (body.get("message") or "").strip()
            if not msg:
                return self._send_json(400, {"ok": False, "error": "Commit message is required."})
            wd = (body.get("workdir") or load_config().get("default_workdir") or BASE_DIR).strip()
            if not os.path.isdir(wd):
                return self._send_json(400, {"ok": False, "error": f"Invalid workspace directory: {wd}"})
            if not shutil.which("git"):
                return self._send_json(400, {"ok": False, "error": "git is not installed on PATH."})
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            raw_files = body.get("files") if isinstance(body.get("files"), list) else []
            safe_files = []
            for fp in raw_files:
                try:
                    rp = resolve_path(str(fp), wd)
                    if _is_within_workdir(rp, wd):
                        safe_files.append(os.path.relpath(rp, wd))
                except Exception:
                    continue
            try:
                add_cmd = ["git", "add", "--"] + safe_files if safe_files else ["git", "add", "-A"]
                p_add = subprocess.run(add_cmd, cwd=wd, capture_output=True, text=True, timeout=20, creationflags=no_win)
                if p_add.returncode != 0:
                    return self._send_json(400, {"ok": False, "error": (p_add.stderr or p_add.stdout or "git add failed").strip()})
                p_com = subprocess.run(["git", "commit", "-m", msg], cwd=wd, capture_output=True, text=True, timeout=25, creationflags=no_win)
                out = ((p_com.stdout or "") + ("\n" + p_com.stderr if p_com.stderr else "")).strip()
                if p_com.returncode != 0:
                    return self._send_json(400, {"ok": False, "error": out or "git commit failed"})
                return self._send_json(200, {"ok": True, "output": out})
            except Exception as exc:
                return self._send_json(500, {"ok": False, "error": str(exc)})

        if path.startswith("/api/sessions/") and path.endswith("/fork/apply"):
            parts = path.split("/")
            sid = parts[3] if len(parts) == 6 else ""
            if not safe_id(sid):
                return self._send_json(400, {"ok": False, "error": "bad id"})
            s = load_session(sid)
            if not s or not s.get("fork_meta"):
                return self._send_json(404, {"ok": False, "error": "Not a forked workspace session"})
            return self._send_json(200, _apply_fork_to_parent(s))

        if path.startswith("/api/sessions/") and path.endswith("/fork/discard"):
            parts = path.split("/")
            sid = parts[3] if len(parts) == 6 else ""
            if not safe_id(sid):
                return self._send_json(400, {"ok": False, "error": "bad id"})
            s = load_session(sid)
            if not s:
                return self._send_json(404, {"ok": False, "error": "session not found"})
            return self._send_json(200, _discard_fork_workspace(s))

        if path.startswith("/api/sessions/") and path.endswith("/fork"):
            parts = path.split("/")
            sid = parts[3] if len(parts) == 5 else ""
            if not safe_id(sid):
                return self._send_json(400, {"error": "bad id"})
            src = load_session(sid)
            if not src:
                return self._send_json(404, {"error": "session not found"})
            new_sid = "s_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
            cloned = json.loads(json.dumps(src))
            cloned["id"] = new_sid
            cloned["title"] = f"[Fork] {src.get('title', 'Session')}"[:96]
            cloned["pinned"] = False
            cloned["created_at"] = datetime.datetime.now().isoformat()
            cloned["updated_at"] = datetime.datetime.now().isoformat()
            fork_meta = None
            src_wd = (src.get("workdir") or load_config().get("default_workdir") or "").strip()
            if (src.get("mode") or "agent") == "agent" and src_wd and os.path.isdir(src_wd):
                fork_info = _create_isolated_fork_workspace(src_wd, new_sid)
                if fork_info:
                    fork_info["parent_sid"] = sid
                    cloned["workdir"] = fork_info["fork_workdir"]
                    cloned["fork_meta"] = fork_info
                    fork_meta = fork_info
            save_session(cloned)
            return self._send_json(200, {"ok": True, "session_id": new_sid, "title": cloned["title"], "fork_meta": fork_meta})

        if path.startswith("/api/sessions/") and path.endswith("/compact"):
            sid = path.split("/", 4)[3]
            if not safe_id(sid):
                return self._send_json(400, {"error": "bad id"})
            with JOBS_LOCK:
                if sid in JOBS and JOBS[sid]["status"] == "running":
                    return self._send_json(409, {"error": "Stop or wait for the active run before compacting."})
            sess = load_session(sid)
            if not sess:
                return self._send_json(404, {"error": "session not found"})
            msgs = sess.get("messages") or []
            if len(msgs) <= 8:
                return self._send_json(200, {"ok": False, "error": "Session is already compact (<= 8 messages)."})
            # Keep last 6 messages verbatim, walking back past any orphaned tool results
            split_idx = max(1, len(msgs) - 6)
            while split_idx > 1 and msgs[split_idx].get("role") == "tool":
                split_idx -= 1
            older = msgs[:split_idx]
            tail = msgs[split_idx:]
            # Backup full pre-compact session under data/checkpoints/
            try:
                bak_path = os.path.join(CHECKPOINTS_DIR, f"{sid}_pre_compact_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
                with open(bak_path, "w", encoding="utf-8") as bf:
                    json.dump(sess, bf, indent=2, ensure_ascii=False)
            except Exception:
                pass
            cfg = load_config()
            cancel_ev = threading.Event()
            acquired = acquire_llm_slot(f"compact_{sid}", cancel_ev)
            try:
                summary = summarize_evicted_with_llm(cfg, sess.get("rolling_summary", ""), older, cancel_ev)
            finally:
                release_llm_slot(f"compact_{sid}", acquired=acquired)
            if not summary:
                summary = _extract_high_signal_digest(older, max_chars=2400)
            first_user = next((m for m in older if m.get("role") == "user" and not m.get("hidden_obs")), None)
            new_msgs = []
            if first_user:
                new_msgs.append(first_user)
            new_msgs.append({
                "role": "info",
                "content": f"Manually compacted {len(older)} older messages into Working Memory Snapshot ({len(summary):,} chars). Kept last {len(tail)} messages verbatim.",
                "ts": datetime.datetime.now().isoformat(),
            })
            new_msgs.extend(tail)
            sess["messages"] = new_msgs
            sess["rolling_summary"] = summary
            sess["manual_compact"] = True
            sess["summary_count"] = 0
            save_session(sess)
            return self._send_json(200, {"ok": True, "before": len(msgs), "after": len(new_msgs), "summary_chars": len(summary)})

        if path.startswith("/api/jobs/") and path.endswith("/stop"):
            sid = path.split("/", 4)[3]
            if not safe_id(sid):
                return self._send_json(400, {"error": "invalid session id"})
            conn = None
            with JOBS_LOCK:
                if sid in JOBS:
                    JOBS[sid]["cancel"].set()
                    JOBS[sid]["detail"] = "Stopping..."
                    conn = JOBS[sid].get("conn")
            if conn:
                threading.Thread(target=_close_conn, args=(conn,), daemon=True).start()
            # Only remove from queue if still waiting (pos > 1); active owner releases via finally
            if get_queue_pos(sid) > 1:
                release_llm_slot(sid, acquired=False)
            return self._send_json(200, {"stopping": sid})

        if path == "/api/set_workdir":
            body = self._read_json()
            p = (body.get("path") or "").strip()
            if not p or not os.path.isdir(p):
                return self._send_json(400, {"error": f"Folder does not exist: {p}"})
            return self._send_json(200, {"ok": True, "config": _redact_config(_config_with_effective_ctx(remember_workdir(p)))})

        if path == "/api/pick_folder":
            body = self._read_json()
            selected = pick_folder_dialog(body.get("initial_dir") or load_config().get("default_workdir") or BASE_DIR)
            if not selected:
                return self._send_json(200, {"cancelled": True, "path": ""})
            cfg_out = remember_workdir(selected) if body.get("set_default", True) else load_config()
            return self._send_json(200, {"cancelled": False, "path": selected, "recent_workdirs": cfg_out.get("recent_workdirs", [])})

        if path == "/api/attach_folder":
            body = self._read_json()
            fp = (body.get("path") or "").strip() or pick_folder_dialog(load_config().get("default_workdir") or BASE_DIR)
            if not fp:
                return self._send_json(200, {"cancelled": True})
            try:
                text, total_files, included = snapshot_folder(fp)
                cfg_out = remember_workdir(fp)
                return self._send_json(200, {"cancelled": False, "kind": "folder", "path": fp, "orig_name": os.path.basename(fp.rstrip("\\/")) or fp, "file_count": total_files, "included_files": included, "extracted_text": text, "recent_workdirs": cfg_out.get("recent_workdirs", [])})
            except Exception as e:
                return self._send_json(400, {"error": str(e)})

        if path == "/api/upload":
            try:
                body = self._read_json(max_bytes=MAX_UPLOAD_BYTES)
                orig_name = os.path.basename(body.get("filename") or "file.bin")
                mime = body.get("mime") or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
                import binascii as _binascii
                try:
                    raw = base64.b64decode(body.get("data_b64") or "", validate=True)
                except (_binascii.Error, ValueError):
                    return self._send_json(400, {"error": "Invalid base64 payload"})
                if len(raw) > MAX_UPLOAD_BYTES:
                    return self._send_json(400, {"error": "File too large (>30 MB)"})
                ext = os.path.splitext(orig_name)[1].lower()[:10]
                if not re.fullmatch(r"\.[a-z0-9]+", ext or ""):
                    ext = mimetypes.guess_extension(mime) or ".bin"
                cfg = load_config()
                if mime.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
                    comp_raw, comp_ext, orig_sz, new_sz, dims = compress_image(raw, orig_name)
                    stored_name = f"u_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{comp_ext}"
                    with open(os.path.join(UPLOADS_DIR, stored_name), "wb") as f: f.write(comp_raw)
                    return self._send_json(200, {"kind": "image", "stored_name": stored_name, "orig_name": orig_name, "orig_bytes": orig_sz, "saved_bytes": new_sz, "dims": dims, "url": f"/uploads/{stored_name}"})
                stored_name = f"u_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
                stored_path = os.path.join(UPLOADS_DIR, stored_name)
                with open(stored_path, "wb") as f: f.write(raw)
                if mime == "application/pdf" or ext == ".pdf":
                    text, page_imgs, pages = extract_pdf(stored_path)
                    return self._send_json(200, {"kind": "pdf", "stored_name": stored_name, "orig_name": orig_name, "pages": pages, "chars": len(text), "extracted_text": text, "page_images": page_imgs, "url": f"/uploads/{stored_name}"})
                if mime.startswith("audio/") or ext in {".wav", ".mp3", ".m4a", ".ogg", ".webm", ".flac"}:
                    transcript, lang = transcribe_audio_local(stored_path, cfg.get("whisper_model", "base"))
                    return self._send_json(200, {"kind": "audio", "stored_name": stored_name, "orig_name": orig_name, "transcript": transcript, "language": lang, "url": f"/uploads/{stored_name}"})
                text = compact_text(raw.decode("utf-8", errors="replace"), 12000)
                return self._send_json(200, {"kind": "text", "stored_name": stored_name, "orig_name": orig_name, "chars": len(text), "extracted_text": text, "url": f"/uploads/{stored_name}"})
            except Exception as e:
                return self._send_json(500, {"error": f"{type(e).__name__}: {e}"})

        if path == "/api/git/commit":
            body = self._read_json()
            wd = body.get("dir") or load_config().get("default_workdir") or BASE_DIR
            msg = (body.get("message") or "").strip()
            files = body.get("files") or []
            if not msg:
                return self._send_json(400, {"error": "commit message required"})
            if not os.path.isdir(wd):
                return self._send_json(400, {"error": "invalid directory"})
            wd_real = os.path.realpath(wd)
            safe_files = []
            for f in files:
                rel = str(f or "").strip()
                if not rel:
                    continue
                fp_real = os.path.realpath(resolve_path(rel, wd))
                if not _is_within_workdir(fp_real, wd):
                    return self._send_json(403, {"error": f"path outside workspace: {rel}"})
                safe_files.append(os.path.relpath(fp_real, wd_real))
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            add_cmd = ["git", "add", "--"] + safe_files if safe_files else ["git", "add", "-A"]
            ar = subprocess.run(add_cmd, cwd=wd, capture_output=True, text=True, timeout=15, creationflags=cflags)
            if ar.returncode != 0:
                return self._send_json(400, {"ok": False, "error": (ar.stdout + ar.stderr).strip()})
            cr = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "commit", "--no-verify", "-m", msg], cwd=wd, capture_output=True, text=True, timeout=15, creationflags=cflags)
            return self._send_json(200 if cr.returncode == 0 else 400, {"ok": cr.returncode == 0, "output": (cr.stdout + cr.stderr).strip()})

        if path == "/api/git/revert":
            body = self._read_json()
            wd = body.get("dir") or load_config().get("default_workdir") or BASE_DIR
            rel = (body.get("path") or "").strip()
            if not rel:
                return self._send_json(400, {"error": "file path required"})
            wd_real = os.path.realpath(wd)
            fp_real = os.path.realpath(resolve_path(rel, wd))
            if not _is_within_workdir(fp_real, wd):
                return self._send_json(403, {"error": "path outside workspace"})
            safe_rel = os.path.relpath(fp_real, wd_real)
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            rr = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "checkout", "--", safe_rel], cwd=wd, capture_output=True, text=True, timeout=10, creationflags=cflags)
            return self._send_json(200 if rr.returncode == 0 else 400, {"ok": rr.returncode == 0, "output": (rr.stdout + rr.stderr).strip()})

        if path == "/api/chat":
            body = self._read_json()
            cfg = load_config()
            sid = body.get("session_id")
            if not sid or not safe_id(sid):
                sid = "s_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
            with JOBS_LOCK:
                is_already_running = (sid in JOBS and JOBS[sid]["status"] == "running")
            mode = body.get("mode", "chat")
            workdir = body.get("workdir") or cfg.get("default_workdir") or BASE_DIR
            user_text = (body.get("message") or "").strip()
            attachments = body.get("attachments") or []
            goal_mode = bool(body.get("goal_mode", False))
            persona = (body.get("persona") or cfg.get("persona") or "default").strip()
            swarm_mode = bool(body.get("swarm_mode", False))
            active_skill = (body.get("skill") or "").strip() or None
            images = []
            for att in attachments:
                if att.get("kind") == "image" and safe_id(att.get("stored_name")):
                    images.append(att["stored_name"])
                elif att.get("kind") == "pdf":
                    for pimg in att.get("page_images") or []:
                        if safe_id(pimg): images.append(pimg)
            if not user_text and not attachments:
                return self._send_json(400, {"error": "empty message"})
            if is_already_running:
                q_msg = {"role": "user", "content": user_text, "attachments": attachments, "images": images, "ts": datetime.datetime.now().isoformat()}
                with JOBS_LOCK:
                    if sid in JOBS and JOBS[sid]["status"] == "running":
                        JOBS[sid].setdefault("queued_msgs", []).append(q_msg)
                        return self._send_json(200, {"queued": True, "queued_count": len(JOBS[sid]["queued_msgs"]), "session_id": sid})
            # Auto-inject @file and @git mentions cleanly (workspace-contained & deduplicated)!
            mention_blocks = []
            seen_mentions = set()
            cfg_real = os.path.realpath(os.path.abspath(CONFIG_PATH))
            data_real = os.path.realpath(os.path.abspath(DATA_DIR))
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            for m in re.finditer(r"@([A-Za-z0-9_./\\-]+)", user_text):
                tok = m.group(1)
                if tok in seen_mentions:
                    continue
                seen_mentions.add(tok)
                if tok == "git" and os.path.isdir(workdir):
                    try:
                        st = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "status", "-sb"], cwd=workdir, capture_output=True, text=True, timeout=8, creationflags=no_win)
                        df = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "diff"], cwd=workdir, capture_output=True, text=True, timeout=8, creationflags=no_win)
                        mention_blocks.append(f"[@git]\n{st.stdout.strip()}\n{df.stdout[:6000]}")
                    except (FileNotFoundError, subprocess.TimeoutExpired, Exception) as exc:
                        mention_blocks.append(f"[@git unavailable: {type(exc).__name__}]")
                else:
                    try:
                        fp = resolve_path(tok, workdir)
                        fp_real = os.path.realpath(os.path.abspath(fp))
                        if fp_real == cfg_real or fp_real.startswith(data_real + os.sep) or not _is_within_workdir(fp_real, workdir):
                            continue
                        if os.path.isfile(fp_real) and os.path.getsize(fp_real) <= 200 * 1024:
                            with open(fp_real, "r", encoding="utf-8", errors="replace") as f:
                                mention_blocks.append(f"[@{tok}]\n{compact_text(f.read(), 8000)}")
                    except Exception:
                        continue
            if mention_blocks:
                attachments.append({"kind": "text", "orig_name": "@mentions", "extracted_text": "\n\n".join(mention_blocks)})

            title_src = user_text or (attachments[0].get("orig_name") if attachments else "New session")
            session = load_session(sid) or {
                "id": sid, "title": title_src[:52] + ("…" if len(title_src) > 52 else ""),
                "mode": mode, "workdir": workdir,
                "created_at": datetime.datetime.now().isoformat(),
                "updated_at": datetime.datetime.now().isoformat(),
                "messages": [],
            }
            session["mode"] = mode
            session["workdir"] = workdir
            session["persona"] = persona
            if mode == "agent" and os.path.isdir(workdir):
                remember_workdir(workdir)
            if active_skill:
                session["active_skill"] = active_skill
            if not session["messages"]:
                session["title"] = title_src[:52] + ("…" if len(title_src) > 52 else "")
            session["messages"].append({"role": "user", "content": user_text, "attachments": attachments, "images": images, "ts": datetime.datetime.now().isoformat()})
            save_session(session)
            if swarm_mode:
                threading.Thread(target=run_swarm_job, args=(sid, user_text, workdir), daemon=True).start()
            else:
                threading.Thread(target=run_job, args=(sid, mode, workdir, goal_mode, persona), daemon=True).start()
            return self._send_json(200, {"started": True, "session_id": sid, "title": session["title"]})

        return self._send_json(404, {"error": "not found"})

    def do_PATCH(self):
        auth_ok, _ = self._check_auth()
        if not auth_ok:
            return self._send_json(401, {"error": "unauthorized"})
        if not self._origin_ok():
            return self._send_json(403, {"error": "forbidden origin"})
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/sessions/"):
            sid = path.split("/", 3)[3]
            s = load_session(sid) if safe_id(sid) else None
            if not s:
                return self._send_json(404, {"error": "not found"})
            try:
                body = self._read_json()
                if "title" in body and str(body["title"]).strip(): s["title"] = str(body["title"]).strip()[:100]
                if "pinned" in body: s["pinned"] = bool(body["pinned"])
                if "persona" in body: s["persona"] = str(body["persona"]).strip()[:32]
                if "mode" in body and body["mode"] in ("chat", "agent", "plan"): s["mode"] = body["mode"]
                if "temperature" in body:
                    if body["temperature"] is None: s.pop("temperature", None)
                    else: s["temperature"] = max(0.0, min(2.0, float(body["temperature"])))
                if "truncate_to" in body: s["messages"] = s.get("messages", [])[:max(0, int(body["truncate_to"]))]
            except (ValueError, TypeError, _BadRequestError) as exc:
                return self._send_json(400, {"error": str(exc)})
            save_session(s)
            return self._send_json(200, s)
        return self._send_json(404, {"error": "not found"})

    def do_DELETE(self):
        try:
            return self._do_DELETE()
        except _BadRequestError as bre:
            return self._send_json(400, {"error": str(bre)})
        except Exception as exc:
            _LOGGER.exception("Unhandled DELETE error on %s", self.path)
            return self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _do_DELETE(self):
        auth_ok, _ = self._check_auth()
        if not auth_ok:
            return self._send_json(401, {"error": "unauthorized"})
        if not self._origin_ok():
            return self._send_json(403, {"error": "forbidden origin"})
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/schedules/"):
            scid = path.split("/", 3)[3]
            orig = load_schedules()
            items = [x for x in orig if x.get("id") != scid]
            if len(items) == len(orig):
                return self._send_json(404, {"error": "schedule not found"})
            save_schedules(items)
            return self._send_json(200, {"deleted": scid})

        if path.startswith("/api/presets/"):
            pid = urllib.parse.unquote(path.split("/", 3)[3]).strip()
            cfg = load_config()
            presets = [x for x in (cfg.get("agent_presets") or []) if x.get("id") != pid]
            updates = {"agent_presets": presets}
            if cfg.get("active_preset_id") == pid:
                updates["active_preset_id"] = ""
            saved = save_config(updates)
            return self._send_json(200, {"ok": True, "config": _redact_config(_config_with_effective_ctx(saved))})

        if path.startswith("/api/providers/"):
            pid = urllib.parse.unquote(path.split("/", 3)[3]).strip().lower()
            cfg = load_config()
            profiles = dict(cfg.get("provider_profiles") or {})
            pc = dict(cfg.get("provider_models_cache") or {})
            profiles.pop(pid, None)
            pc.pop(pid, None)
            updates = {"provider_profiles": profiles, "provider_models_cache": pc}
            if (cfg.get("provider") or "") == pid:
                if profiles:
                    npid, nprof = next(iter(profiles.items()))
                    updates.update({
                        "provider": npid,
                        "base_url": nprof.get("base_url") or "",
                        "api_key": nprof.get("api_key") or "",
                        "model": nprof.get("model") or "",
                    })
            saved = save_config(updates)
            return self._send_json(200, {"ok": True, "config": _redact_config(_config_with_effective_ctx(saved))})

        if path.startswith("/api/approvals/"):
            apid = path.split("/", 3)[3]
            items = [x for x in load_approvals() if x.get("id") != apid]
            save_approvals(items)
            return self._send_json(200, {"deleted": apid})

        if path.startswith("/api/mcp/"):
            name = urllib.parse.unquote(path.split("/", 3)[3])
            cfg = ensure_mcp_config()
            servers = cfg.setdefault("servers", {})
            if name in servers:
                del servers[name]
                with open(MCP_CONFIG_PATH, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, indent=2)
            return self._send_json(200, MCP_MANAGER.reload())

        if path.startswith("/api/sessions/"):
            sid = path.split("/", 3)[3]
            if not safe_id(sid):
                return self._send_json(400, {"error": "bad id"})
            with JOBS_LOCK:
                if sid in JOBS:
                    JOBS[sid]["cancel"].set()
                    del JOBS[sid]
            s_del = load_session(sid)
            if s_del and s_del.get("fork_meta"):
                _discard_fork_workspace(s_del)
            p = session_path(sid)
            if os.path.exists(p): os.remove(p)
            with LOCK:
                idx = _load_sessions_index_unlocked()
                if sid in idx:
                    idx.pop(sid, None)
                    try:
                        _atomic_write_json(_SESSIONS_INDEX_PATH, idx, indent=0)
                    except Exception:
                        pass
            return self._send_json(200, {"deleted": sid})
        return self._send_json(404, {"error": "not found"})


def main():
    if any(a in sys.argv[1:] for a in ("--cli", "-p", "--prompt")):
        import madrigal_cli
        rest = [a for a in sys.argv[1:] if a != "--cli"]
        return madrigal_cli.main(rest)
    global AUTH_TOKEN
    if not AUTH_TOKEN and os.environ.get("MADRIGAL_NO_AUTH") != "1":
        import secrets as _sec
        AUTH_TOKEN = _sec.token_urlsafe(32)
        # Keep AUTH_TOKEN strictly in-process (never export into os.environ where child MCP/terminal processes inherit it!)
    import socket as _sock

    class _ExclusiveHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = False
        daemon_threads = True
        request_queue_size = 32
        _pool = concurrent.futures.ThreadPoolExecutor(max_workers=32, thread_name_prefix="madrigal-http")

        def process_request(self, request, client_address):
            self._pool.submit(self.process_request_thread, request, client_address)

        def server_bind(self):
            if os.name == "nt" and hasattr(_sock, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(_sock.SOL_SOCKET, _sock.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    server = _ExclusiveHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    launch_url = f"{url}/?token={AUTH_TOKEN}" if AUTH_TOKEN else url
    print("=" * 60)
    print("  Madrigal Multimodal Agent & Chat")
    print(f"  UI:      {launch_url}")
    print(f"  Storage: {DATA_DIR}")
    print(f"  Auth:    {'ENABLED (session token)' if AUTH_TOKEN else 'DISABLED (MADRIGAL_NO_AUTH=1)'}")
    print("=" * 60)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(launch_url)).start()
    threading.Thread(target=scheduler_loop, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        try:
            MCP_MANAGER.close_all()
        except Exception:
            pass
        server.server_close()


if __name__ == "__main__":
    main()
