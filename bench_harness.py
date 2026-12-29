#!/usr/bin/env python3
"""
Madrigal Coding Harness Benchmark.
Tests deterministic harness capabilities offline by default, with optional --live
end-to-end LLM task evaluation against the active provider in config.json.

Usage:
  python bench_harness.py          # fast offline harness checks (exit 0 = all pass)
  python bench_harness.py --live   # also run a live coding task via configured API
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import time

CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

import app  # noqa: E402


def _make_sample_repo():
    tmp = tempfile.mkdtemp(prefix="madrigal_bench_")
    with open(os.path.join(tmp, "math_utils.py"), "w", encoding="utf-8") as f:
        f.write(
            "def add_numbers(a, b):\n"
            "    return a + b\n\n"
            "class Calculator:\n"
            "    def multiply(self, x, y):\n"
            "        return x * y\n"
        )
    with open(os.path.join(tmp, "service.py"), "w", encoding="utf-8") as f:
        f.write(
            "from math_utils import add_numbers, Calculator\n\n"
            "def compute_total(items):\n"
            "    total = 0\n"
            "    for x in items:\n"
            "        total = add_numbers(total, x)\n"
            "    return total\n"
        )
    with open(os.path.join(tmp, "widget.ts"), "w", encoding="utf-8") as f:
        f.write(
            "export interface WidgetProps {\n"
            "  label: string;\n"
            "}\n"
            "export function renderWidget(props: WidgetProps): string {\n"
            "  return props.label.toUpperCase();\n"
            "}\n"
        )
    return tmp


def run_offline_bench():
    results = []

    def check(name, fn):
        t0 = time.perf_counter()
        try:
            detail = fn()
            dt = (time.perf_counter() - t0) * 1000
            results.append((name, True, dt, detail or "ok"))
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000
            results.append((name, False, dt, f"{type(exc).__name__}: {exc}"))

    repo = _make_sample_repo()
    try:
        def t_repo_map():
            rm = app.build_repo_map(repo, max_chars=2400)
            assert "math_utils.py" in rm and "add_numbers" in rm and "Calculator" in rm, rm
            assert "widget.ts" in rm and "renderWidget" in rm, rm
            return f"{len(rm)} chars"

        def t_find_refs():
            out = app.find_references_in_workspace("add_numbers", repo)
            assert "[DEF] math_utils.py:1:" in out, out
            assert "[REF] service.py:1:" in out and "[REF] service.py:6:" in out, out
            return "1 def, 2 refs"

        def t_plan_guard():
            r1, _ = app.execute_tool("write_file", {"path": "x.py", "content": "1"}, repo, mode="plan")
            r2, _ = app.execute_tool("run_command", {"command": "echo hi"}, repo, mode="plan")
            assert "Plan Mode" in r1 and "Plan Mode" in r2, (r1, r2)
            p_names = {t["function"]["name"] for t in app._tools_for_mode("plan")}
            assert "repo_map" in p_names and "find_references" in p_names and "write_file" not in p_names
            return "mutations blocked"

        def t_edit_multi_fuzzy():
            fp = os.path.join(repo, "math_utils.py")
            r, _ = app.execute_tool(
                "edit_file",
                {
                    "path": fp,
                    "edits": [
                        {"target": "def add_numbers(a, b):\n  return a + b", "replacement": "def add_numbers(a, b):\n    return int(a) + int(b)"},
                        {"target": "return x * y", "replacement": "return int(x) * int(y)"},
                    ],
                },
                repo,
                sid="bench_s1",
                mode="agent",
            )
            assert r.startswith("OK: applied 2 edit(s)"), r
            assert "[Diagnostics: ✓ clean" in r, r
            return r.splitlines()[1]

        def t_patch_and_diag_catch():
            patch = (
                "--- a/service.py\n"
                "+++ b/service.py\n"
                "@@ -3,5 +3,5 @@\n"
                " def compute_total(items):\n"
                "     total = 0\n"
                "     for x in items:\n"
                "-        total = add_numbers(total, x)\n"
                "+        total = add_numbers(total, x\n"
                "     return total\n"
            )
            r, _ = app.execute_tool("apply_patch", {"patch": patch}, repo, sid="bench_s2", mode="agent")
            assert r.startswith("OK: patched"), r
            assert "Diagnostics FAILED" in r, r
            return "caught SyntaxError after patch"

        def t_json_repair():
            args, err = app._parse_tool_args_safe("```json\n{\"symbol\": \"foo\",}\n```")
            assert err is None and args == {"symbol": "foo"}, (args, err)
            bad, err2 = app._parse_tool_args_safe("{not valid")
            assert bad is None and err2 and "ERROR:" in err2, (bad, err2)
            return "repair + error ok"

        def t_deepseek_reasoning_roundtrip():
            sess = {
                "mode": "agent",
                "workdir": repo,
                "messages": [
                    {"role": "user", "content": "fix compute_total"},
                    {
                        "role": "assistant",
                        "content": "",
                        "reasoning": "Inspect repo_map first.",
                        "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "repo_map", "arguments": "{}"}}],
                    },
                    {"role": "tool", "tool_call_id": "c1", "name": "repo_map", "content": "math_utils.py: add_numbers:1"},
                ],
            }
            msgs = app.build_llm_messages(sess, app.load_config())
            asst = [m for m in msgs if m["role"] == "assistant"][0]
            assert asst.get("reasoning_content") == "Inspect repo_map first.", asst
            assert "[Repo Map" in msgs[0]["content"], "repo map missing from system prompt"
            return f"sys_prompt={len(msgs[0]['content'])} chars (~{len(msgs[0]['content'])//4} tok)"

        def t_prompt_noise_budget():
            cfg = app.load_config()
            sess = {
                "mode": "agent",
                "workdir": repo,
                "messages": [{"role": "user", "content": "fix bug in compute_total"}],
            }
            msgs = app.build_llm_messages(sess, cfg)
            sys_len = len(msgs[0]["content"])
            assert "Available MCP Servers (all OFF)" not in msgs[0]["content"], "disabled MCP list leaked into prompt"
            # Generic coding prompt should not bloat with 6k+ chars of auto-triggered skills
            assert sys_len < 7500, f"system prompt too noisy: {sys_len} chars"
            return f"{sys_len} chars (~{sys_len//4} tok)"

        check("repo_map (AST + TS)", t_repo_map)
        check("find_references (DEF/REF)", t_find_refs)
        check("plan_mode guard", t_plan_guard)
        check("edit_file multi-hunk + fuzzy + diag", t_edit_multi_fuzzy)
        check("apply_patch + diagnostic failure catch", t_patch_and_diag_catch)
        check("json arg repair", t_json_repair)
        check("deepseek reasoning_content round-trip", t_deepseek_reasoning_roundtrip)
        check("prompt noise budget", t_prompt_noise_budget)
    finally:
        shutil.rmtree(repo, ignore_errors=True)

    passed = sum(1 for _, ok, _, _ in results if ok)
    print(f"\nMadrigal Harness Benchmark — {passed}/{len(results)} passed\n" + "-" * 64)
    for name, ok, dt, detail in results:
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] {name:<40} {dt:6.1f}ms  {detail}")
    return 0 if passed == len(results) else 1


def run_live_bench():
    cfg = app.load_config()
    print(f"\nRunning live task with provider={cfg.get('provider')} model={cfg.get('model')} ...")
    repo = _make_sample_repo()
    try:
        sid = "bench_live_" + str(int(time.time()))
        sess = {
            "id": sid,
            "title": "Live benchmark",
            "mode": "agent",
            "workdir": repo,
            "messages": [{
                "role": "user",
                "content": "Using find_references on add_numbers, report every file and line where it is defined and referenced. Do not edit any files.",
            }],
        }
        app.save_session(sess)
        t0 = time.perf_counter()
        app.run_job(sid, "agent", repo, goal_mode=False, persona="default")
        dt = time.perf_counter() - t0
        final = app.load_session(sid) or {}
        msgs = final.get("messages", [])
        tools = [m.get("name") for m in msgs if m.get("role") == "tool"]
        reply = next((m.get("content", "") for m in reversed(msgs) if m.get("role") == "assistant" and m.get("content")), "")
        ok = "math_utils.py" in reply and "service.py" in reply
        print(f"  [{'PASS' if ok else 'FAIL'}] live find_references  {dt:.2f}s  tools={tools}")
        print(f"  reply: {reply[:240].replace(chr(10), ' ')}")
        return 0 if ok else 1
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def main():
    p = argparse.ArgumentParser(description="Benchmark Madrigal coding harness")
    p.add_argument("--live", action="store_true", help="Run a live API task with configured provider/model")
    args = p.parse_args()
    rc = run_offline_bench()
    if args.live and rc == 0:
        rc = run_live_bench()
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
