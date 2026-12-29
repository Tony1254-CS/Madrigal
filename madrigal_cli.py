#!/usr/bin/env python3
"""
Madrigal CLI / Headless Coding Harness (OpenCode / DeepSeek Harness alternative).
Reuses app.py directly with zero extra dependencies.

Usage:
  python madrigal_cli.py                         # interactive REPL in current directory
  python madrigal_cli.py -p "fix tests"          # single-shot headless run
  python madrigal_cli.py --mode plan -p "..."    # read-only planning mode
  python madrigal_cli.py --model deepseek-chat   # override active model
  python app.py --cli                            # same via app.py
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import threading
import time
import uuid

CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

import app as madrigal_app  # noqa: E402


def _normalize_mode(m):
    m = (m or "agent").strip().lower()
    if m == "build":
        return "agent"
    return m if m in ("agent", "plan", "chat") else "agent"


def _make_session(sid, mode, workdir, title):
    s = madrigal_app.load_session(sid) if sid else None
    if s:
        s["mode"] = mode
        s["workdir"] = workdir
        return s
    sid = sid or ("cli_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    return {
        "id": sid,
        "title": (title or "CLI session")[:52],
        "mode": mode,
        "workdir": workdir,
        "created_at": datetime.datetime.now().isoformat(),
        "updated_at": datetime.datetime.now().isoformat(),
        "messages": [],
    }


def _print_stream_job(sid, mode, workdir, goal_mode=False, show_thinking=False):
    t = threading.Thread(
        target=madrigal_app.run_job,
        args=(sid, mode, workdir, goal_mode, "default"),
        daemon=True,
    )
    t.start()
    printed_len = 0
    printed_r_len = 0
    last_detail = ""
    last_msg_count = len((madrigal_app.load_session(sid) or {}).get("messages", []))

    try:
        while t.is_alive():
            time.sleep(0.12)
            with madrigal_app.JOBS_LOCK:
                job = dict(madrigal_app.JOBS.get(sid) or {})
            detail = job.get("detail") or ""
            live_c = job.get("live_content") or ""
            live_r = job.get("live_reasoning") or ""

            if show_thinking and len(live_r) > printed_r_len:
                if printed_r_len == 0:
                    sys.stdout.write("\x1b[2m[thinking] ")
                sys.stdout.write(live_r[printed_r_len:])
                sys.stdout.flush()
                printed_r_len = len(live_r)

            if len(live_c) > printed_len:
                if printed_r_len > 0 and printed_len == 0:
                    sys.stdout.write("\x1b[0m\n")
                sys.stdout.write(live_c[printed_len:])
                sys.stdout.flush()
                printed_len = len(live_c)

            if detail and detail != last_detail and detail != "Thinking...":
                if printed_len > 0:
                    sys.stdout.write("\n")
                    printed_len = 0
                if printed_r_len > 0:
                    sys.stdout.write("\x1b[0m\n")
                    printed_r_len = 0
                sys.stderr.write(f"\x1b[36m• {detail}\x1b[0m\n")
                sys.stderr.flush()
                last_detail = detail

            sess = madrigal_app.load_session(sid) or {}
            msgs = sess.get("messages", [])
            if len(msgs) > last_msg_count:
                for m in msgs[last_msg_count:]:
                    if m.get("role") == "tool":
                        first = str(m.get("content") or "").splitlines()[:1]
                        summary = (first[0][:100] if first else "ok")
                        sys.stderr.write(f"\x1b[2m  ↳ {m.get('name')}: {summary}\x1b[0m\n")
                        sys.stderr.flush()
                last_msg_count = len(msgs)
                printed_len = 0
                printed_r_len = 0
    except KeyboardInterrupt:
        with madrigal_app.JOBS_LOCK:
            if sid in madrigal_app.JOBS:
                madrigal_app.JOBS[sid]["cancel"].set()
        sys.stderr.write("\n[cancelled]\n")
        sys.stderr.flush()
        t.join(timeout=3)
        return 130

    t.join(timeout=5)
    sess = madrigal_app.load_session(sid) or {}
    msgs = sess.get("messages", [])
    # Print final assistant text if not already fully streamed
    for m in reversed(msgs):
        if m.get("role") == "assistant" and m.get("content"):
            if printed_len == 0:
                sys.stdout.write(m["content"])
            break
    if printed_r_len > 0:
        sys.stdout.write("\x1b[0m")
    sys.stdout.write("\n")
    sys.stdout.flush()

    with madrigal_app.JOBS_LOCK:
        job = dict(madrigal_app.JOBS.get(sid) or {})
    if job.get("status") == "error":
        sys.stderr.write(f"ERROR: {job.get('detail') or 'job failed'}\n")
        return 1
    return 0


def _show_help():
    print(
        "Commands:\n"
        "  /help              Show this help\n"
        "  /mode <plan|build|chat>  Switch mode (plan = read-only, build = agent)\n"
        "  /plan              Shortcut for /mode plan\n"
        "  /build             Shortcut for /mode build\n"
        "  /model [name]      Show or switch active model\n"
        "  /diff              Show session checkpoint diff\n"
        "  /undo              Undo last checkpoint edit\n"
        "  /git               Show git status -sb and diff --stat\n"
        "  /think             Toggle live reasoning output\n"
        "  /clear             Start a fresh session\n"
        "  /exit              Quit"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="madrigal", description="Madrigal CLI coding harness")
    parser.add_argument("-p", "--prompt", help="Run a single prompt headlessly and exit")
    parser.add_argument("--mode", default="build", choices=["plan", "build", "agent", "chat"], help="plan (read-only), build/agent (default), or chat")
    parser.add_argument("--model", help="Temporarily override the configured model")
    parser.add_argument("--workdir", default=os.getcwd(), help="Workspace directory (default: current directory)")
    parser.add_argument("--session", help="Resume an existing session ID")
    parser.add_argument("--goal", action="store_true", help="Enable extended step budget (goal mode)")
    parser.add_argument("--thinking", action="store_true", help="Print live reasoning/thinking tokens")
    args = parser.parse_args(argv)

    mode = _normalize_mode(args.mode)
    workdir = os.path.abspath(args.workdir)
    if args.model:
        # Session-local override only: never mutate global config.json on disk
        _orig_load_cfg = madrigal_app.load_config
        _override_model = args.model

        def _scoped_load_config():
            c = dict(_orig_load_cfg())
            c["model"] = _override_model
            return c

        madrigal_app.load_config = _scoped_load_config

    session = _make_session(args.session, mode, workdir, args.prompt or "CLI session")
    sid = session["id"]

    if args.prompt:
        session["messages"].append({
            "role": "user",
            "content": args.prompt,
            "attachments": [],
            "images": [],
            "ts": datetime.datetime.now().isoformat(),
        })
        madrigal_app.save_session(session)
        return _print_stream_job(sid, mode, workdir, goal_mode=args.goal, show_thinking=args.thinking)

    cfg = madrigal_app.load_config()
    show_thinking = args.thinking
    print(f"Madrigal CLI  |  mode={mode}  |  model={cfg.get('model')}  |  cwd={workdir}")
    print(f"Session: {sid}  (type /help for commands, /exit to quit)")

    while True:
        try:
            prompt_label = "plan" if mode == "plan" else ("build" if mode == "agent" else "chat")
            user_text = input(f"\n[{prompt_label}]> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user_text:
            continue
        if user_text in ("/exit", "/quit", ":q"):
            break
        if user_text == "/help":
            _show_help()
            continue
        if user_text == "/plan":
            mode = "plan"
            print("Switched to PLAN mode (read-only).")
            continue
        if user_text in ("/build", "/agent"):
            mode = "agent"
            print("Switched to BUILD (agent) mode.")
            continue
        if user_text.startswith("/mode "):
            mode = _normalize_mode(user_text.split(None, 1)[1])
            print(f"Switched to mode: {mode}")
            continue
        if user_text == "/think":
            show_thinking = not show_thinking
            print(f"Live thinking output: {'ON' if show_thinking else 'OFF'}")
            continue
        if user_text == "/model":
            print(f"Current model: {madrigal_app.load_config().get('model')}")
            continue
        if user_text.startswith("/model "):
            nm = user_text.split(None, 1)[1].strip()
            c = madrigal_app.load_config()
            c["model"] = nm
            madrigal_app.save_config(c)
            print(f"Switched model to: {nm}")
            continue
        if user_text == "/diff":
            print(madrigal_app.session_diff(sid))
            continue
        if user_text == "/undo":
            res = madrigal_app.undo_last_checkpoint(sid)
            if isinstance(res, dict):
                if res.get("ok"):
                    print(f"Restored: {res.get('restored')} ({res.get('remaining', 0)} checkpoints remaining)")
                else:
                    print(res.get("error") or "Nothing to undo.")
            else:
                print(str(res))
            continue
        if user_text == "/git":
            try:
                st = subprocess.run(["git", "status", "-sb"], cwd=workdir, capture_output=True, text=True, timeout=10)
                df = subprocess.run(["git", "diff", "--stat"], cwd=workdir, capture_output=True, text=True, timeout=10)
                print((st.stdout + st.stderr).strip())
                if df.stdout.strip():
                    print(df.stdout.strip())
            except FileNotFoundError:
                print("git is not installed or not on PATH.")
            except subprocess.TimeoutExpired:
                print("git command timed out.")
            continue
        if user_text == "/clear":
            session = _make_session(None, mode, workdir, "CLI session")
            sid = session["id"]
            print(f"Started new session: {sid}")
            continue

        session = madrigal_app.load_session(sid) or session
        session["mode"] = mode
        session["workdir"] = workdir
        session["messages"].append({
            "role": "user",
            "content": user_text,
            "attachments": [],
            "images": [],
            "ts": datetime.datetime.now().isoformat(),
        })
        madrigal_app.save_session(session)
        _print_stream_job(sid, mode, workdir, goal_mode=args.goal, show_thinking=show_thinking)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
