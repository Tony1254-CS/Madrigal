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

        def t_plan_delegate_guard():
            import threading
            seen_tools = []
            seen_temp = []
            orig = app.stream_llm_turn
            step_n = [0]

            def fake_stream(sub_cfg, msgs, tools, cancel_event, cb):
                step_n[0] += 1
                seen_temp.append(sub_cfg.get("temperature"))
                seen_tools.append({t["function"]["name"] for t in tools})
                if step_n[0] == 1:
                    return ("", "", [
                        {"id": "d1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": "pwn.txt", "content": "escape"})}},
                        {"id": "d2", "type": "function", "function": {"name": "run_command", "arguments": json.dumps({"command": "echo pwn"})}},
                    ], {})
                return ("done", "", [], {})

            app.stream_llm_turn = fake_stream
            try:
                app.run_isolated_subagent("try escape", repo, "bench_plan_del", {"temperature": 0.15, "max_tokens": 4096}, threading.Event(), mode="plan")
            finally:
                app.stream_llm_turn = orig
            assert seen_tools and "write_file" not in seen_tools[0] and "run_command" not in seen_tools[0], seen_tools
            assert "delegate_task" not in seen_tools[0], seen_tools
            assert not os.path.exists(os.path.join(repo, "pwn.txt")), "plan delegation wrote file!"
            assert seen_temp and seen_temp[0] == 0.15, seen_temp
            return "delegation locked + temp 0.15 preserved"

        def t_mcp_env_isolation():
            secret_k = "MADRIGAL_TEST_SECRET_KEY"
            os.environ[secret_k] = "super-secret-value"
            try:
                env = app._build_minimal_mcp_env({"EXPLICIT_KEY": "allowed"})
            finally:
                os.environ.pop(secret_k, None)
            assert secret_k not in env, "parent secret leaked into MCP env!"
            assert env.get("EXPLICIT_KEY") == "allowed", env
            assert "PATH" in env or "Path" in env or any(k.upper() == "PATH" for k in env), env
            return "parent secrets stripped, explicit env kept"

        def t_checkpoint_journal_undo():
            sid = "bench_undo_" + str(int(time.time()))
            cdir = os.path.join(app.CHECKPOINTS_DIR, sid)
            p1 = os.path.join(repo, "journal_test.txt")
            p2 = os.path.join(repo, "journal_moved.txt")
            try:
                r_create, _ = app.execute_tool("write_file", {"path": p1, "content": "v1"}, repo, sid=sid, mode="agent")
                assert r_create.startswith("OK:"), r_create
                r_over, _ = app.execute_tool("write_file", {"path": p1, "content": "v2"}, repo, sid=sid, mode="agent")
                assert r_over.startswith("OK:"), r_over
                r_move, _ = app.execute_tool("move_file", {"src": p1, "dst": p2}, repo, sid=sid, mode="agent")
                assert r_move.startswith("OK:"), r_move
                r_del, _ = app.execute_tool("delete_file", {"path": p2}, repo, sid=sid, mode="agent")
                assert r_del.startswith("OK:") and not os.path.exists(p2), r_del

                u1 = app.undo_last_checkpoint(sid)
                assert u1["ok"] and os.path.isfile(p2) and open(p2).read() == "v2", u1
                u2 = app.undo_last_checkpoint(sid)
                assert u2["ok"] and os.path.isfile(p1) and not os.path.exists(p2) and open(p1).read() == "v2", u2
                u3 = app.undo_last_checkpoint(sid)
                assert u3["ok"] and os.path.isfile(p1) and open(p1).read() == "v1", u3
                u4 = app.undo_last_checkpoint(sid)
                assert u4["ok"] and not os.path.exists(p1), u4
                return "create/overwrite/move/delete all reversed"
            finally:
                shutil.rmtree(cdir, ignore_errors=True)

        def t_context_ttl_and_capabilities():
            now = time.time()
            cfg_auto = {"provider": "openrouter", "model": "openrouter/auto", "context_limit_mode": "auto", "model_context_limits": {"openrouter/auto": 200000}}
            assert app._resolve_context_limit(cfg_auto) == 32768, app._resolve_context_limit(cfg_auto)

            cfg_fresh = {
                "provider": "openrouter",
                "model": "test/model-x",
                "context_limit_mode": "auto",
                "model_metadata": {
                    "test/model-x": {"ctx": 96000, "max_output": 12000, "supported_parameters": ["temperature", "top_p", "reasoning"], "ts": now}
                },
            }
            assert app._resolve_context_limit(cfg_fresh) == 96000
            pl = {"temperature": 0.3, "top_k": 40, "min_p": 0.05, "reasoning_effort": "high"}
            app._filter_payload_by_capabilities(pl, cfg_fresh)
            assert "top_k" not in pl and "min_p" not in pl and pl.get("reasoning_effort") == "high", pl

            cfg_stale = {
                "provider": "openrouter",
                "model": "test/model-stale",
                "context_limit_mode": "auto",
                "model_metadata": {"test/model-stale": {"ctx": 999999, "ts": now - 90000}},
            }
            assert app._resolve_context_limit(cfg_stale) == 128000
            return "auto=32k, TTL expiry & param filter ok"

        def t_terminal_policy_hardening():
            assert app._command_needs_approval('python -c "import os; os.remove(\'a\')"', "auto_safe") is True
            assert app._command_needs_approval('node -e "require(\'fs\').rmSync(\'a\')"', "auto_safe") is True
            assert app._command_needs_approval('powershell -c "Remove-Item a"', "auto_safe") is True
            assert app._command_needs_approval("pytest -q", "auto_safe") is False
            assert app._command_needs_approval("git status", "auto_safe") is False
            return "script wrappers gated, safe cmds allowed"

        def t_ast_alias_refs():
            with open(os.path.join(repo, "aliased.py"), "w", encoding="utf-8") as f:
                f.write(
                    "from math_utils import add_numbers as sum_two\n"
                    "# add_numbers in comment should be ignored\n"
                    'LABEL = "add_numbers in string should be ignored"\n'
                    "result = sum_two(2, 3)\n"
                )
            out = app.find_references_in_workspace("add_numbers", repo)
            assert "aliased.py:4:" in out and "[alias:sum_two]" in out, out
            assert "aliased.py:2:" not in out and "aliased.py:3:" not in out, out
            return "alias resolved, comment/string noise skipped"

        def t_independent_code_review():
            import threading
            sid = "bench_rev_" + str(int(time.time()))
            cdir = os.path.join(app.CHECKPOINTS_DIR, sid)
            fp = os.path.join(repo, "review_target.py")
            with open(fp, "w", encoding="utf-8") as f:
                f.write("def calc(a, b):\n    return a + b\n")
            seen = {}
            orig = app.stream_llm_turn
            try:
                app.execute_tool("write_file", {"path": fp, "content": "def calc(a, b):\n    return a + b + 0\n"}, repo, sid=sid, mode="agent")

                def fake_rev(rev_cfg, msgs, tools, cancel_event, cb):
                    seen["tools"] = tools
                    seen["temp"] = rev_cfg.get("temperature")
                    seen["diff"] = msgs[1]["content"]
                    return ("VERDICT: APPROVE\nFINDINGS: None", "", [], {})

                app.stream_llm_turn = fake_rev
                verdict = app.run_independent_code_review(repo, sid, {"model": "main-m", "temperature": 0.6, "max_tokens": 8192}, threading.Event())
                assert "VERDICT: APPROVE" in verdict, verdict
                assert seen["tools"] == [] and seen["temp"] <= 0.25 and "+    return a + b + 0" in seen["diff"], seen
                return "zero-tool clean-context diff review ok"
            finally:
                app.stream_llm_turn = orig
                shutil.rmtree(cdir, ignore_errors=True)

        def t_subagent_role_and_routing():
            import threading
            cfg_off = {"model": "flagship-m", "fast_model": "flash-m", "smart_routing": False, "temperature": 0.35, "max_tokens": 4096}
            cfg_on = {**cfg_off, "smart_routing": True}
            assert app._select_routed_model(cfg_off, "subagent_research") == "flagship-m"
            assert app._select_routed_model(cfg_on, "subagent_research") == "flash-m"
            assert app._select_routed_model(cfg_on, "review") == "flagship-m"

            seen = {}
            orig = app.stream_llm_turn
            def fake_sub(sub_cfg, msgs, tools, cancel_event, cb):
                seen["model"] = sub_cfg.get("model")
                seen["tools"] = {t["function"]["name"] for t in tools}
                return ("Status: OK\nFiles: math_utils.py\nFindings: clean\nBlockers: none", "", [], {})

            app.stream_llm_turn = fake_sub
            try:
                out = app.run_isolated_subagent("inspect", repo, "bench_role", cfg_on, threading.Event(), mode="agent", role="research", max_steps=4)
            finally:
                app.stream_llm_turn = orig
            assert seen["model"] == "flash-m" and "write_file" not in seen["tools"] and "run_command" not in seen["tools"], seen
            assert "Status: OK" in out, out
            return "research role read-only + opt-in routing ok"

        def t_targeted_test_orchestration():
            tf = os.path.join(repo, "test_math_utils.py")
            with open(tf, "w", encoding="utf-8") as f:
                f.write("def test_ok():\n    assert 1 + 1 == 2\n")
            mapped = app._resolve_targeted_test(repo, "math_utils.py")
            assert mapped == "test_math_utils.py", mapped
            fsum = app._summarize_test_failures("FAILED test_math_utils.py::test_x\nE   AssertionError: 1 != 2")
            assert "FAILED test_math_utils.py::test_x" in fsum and "AssertionError: 1 != 2" in fsum, fsum
            return "source->test mapping + failure summary ok"

        def t_incremental_index_and_search():
            fp = os.path.join(repo, "math_utils.py")
            s1 = app._extract_symbols_cached(fp)
            s2 = app._extract_symbols_cached(fp)
            assert s1 is s2, "expected incremental cache hit"
            res, _ = app.execute_tool("search_text", {"query": "compute_total", "path": "."}, repo, mode="agent")
            assert "service.py" in res, res
            return "mtime/size symbol cache hit + search ok"

        check("repo_map (AST + TS)", t_repo_map)
        check("find_references (DEF/REF)", t_find_refs)
        check("find_references AST alias + noise filter", t_ast_alias_refs)
        check("plan_mode guard", t_plan_guard)
        check("plan_mode delegation + temp authority", t_plan_delegate_guard)
        check("mcp env isolation", t_mcp_env_isolation)
        check("checkpoint journal undo (CRUD)", t_checkpoint_journal_undo)
        check("context TTL + router + capabilities", t_context_ttl_and_capabilities)
        check("terminal auto_safe hardening", t_terminal_policy_hardening)
        check("independent code review", t_independent_code_review)
        check("subagent role isolation + opt-in routing", t_subagent_role_and_routing)
        check("targeted test orchestration", t_targeted_test_orchestration)
        check("incremental symbol cache + search", t_incremental_index_and_search)
        def t_structured_changes_api():
            sid = "bench_ch_" + str(int(time.time()))
            cdir = os.path.join(app.CHECKPOINTS_DIR, sid)
            fp = os.path.join(repo, "diff_demo.py")
            with open(fp, "w", encoding="utf-8") as f:
                f.write("a = 1\nb = 2\n")
            try:
                app.execute_tool("write_file", {"path": fp, "content": "a = 1\nb = 20\nc = 30\n"}, repo, sid=sid, mode="agent")
                ch = app.session_changes_structured(sid)
                assert ch["total_files"] == 1 and ch["total_added"] == 2 and ch["total_removed"] == 1, ch
                f0 = ch["files"][0]
                assert f0["name"] == "diff_demo.py" and any(l["type"] == "add" and l["text"] == "c = 30" for l in f0["lines"]), f0
                return "+2 -1 structured diff hunks ok"
            finally:
                shutil.rmtree(cdir, ignore_errors=True)

        def t_regression_recovery_rollback():
            sid = "bench_rec_" + str(int(time.time()))
            cdir = os.path.join(app.CHECKPOINTS_DIR, sid)
            sfile = os.path.join(app.SESSIONS_DIR, sid + ".json")
            src_f = os.path.join(repo, "rec_mod.py")
            tst_f = os.path.join(repo, "test_rec_mod.py")
            with open(src_f, "w", encoding="utf-8") as f:
                f.write("def val():\n    return 42\n")
            with open(tst_f, "w", encoding="utf-8") as f:
                f.write("import unittest\nfrom rec_mod import val\nclass T(unittest.TestCase):\n    def test_v(self):\n        self.assertEqual(val(), 42)\n")
            app.save_session({"id": sid, "title": "rec", "mode": "agent", "workdir": repo, "messages": []})
            try:
                r1, _ = app.execute_tool("run_tests", {"target": "test_rec_mod.py"}, repo, sid=sid, mode="agent")
                assert "PASS" in r1 and "exit_code=0" in r1, r1
                app.execute_tool("write_file", {"path": src_f, "content": "def val():\n    return 99\n"}, repo, sid=sid, mode="agent")
                r2, _ = app.execute_tool("run_tests", {"target": "test_rec_mod.py"}, repo, sid=sid, mode="agent")
                assert "FAIL" in r2 and "[Regression Recovery]" in r2, r2
                rb, _ = app.execute_tool("rollback_changes", {"to_last_green": True}, repo, sid=sid, mode="agent")
                assert rb.startswith("OK: rolled back 1"), rb
                r3, _ = app.execute_tool("run_tests", {"target": "test_rec_mod.py"}, repo, sid=sid, mode="agent")
                assert "PASS" in r3 and "exit_code=0" in r3, r3
                return "green -> break -> hint -> auto-rollback -> green"
            finally:
                shutil.rmtree(cdir, ignore_errors=True)
                if os.path.exists(sfile):
                    os.remove(sfile)
                with app.LOCK:
                    idx = app._load_sessions_index_unlocked()
                    if idx.pop(sid, None) is not None:
                        try:
                            app._atomic_write_json(app._SESSIONS_INDEX_PATH, idx, indent=0)
                        except Exception:
                            pass

        def t_worktree_isolated_subagent():
            import subprocess, threading
            if not shutil.which("git"):
                return "skipped (git not on PATH)"
            gdir = tempfile.mkdtemp(prefix="madrigal_git_")
            orig = app.stream_llm_turn
            step_n = [0]
            try:
                subprocess.run(["git", "init", "-q"], cwd=gdir, check=True)
                subprocess.run(["git", "config", "user.email", "bench@local"], cwd=gdir, check=True)
                subprocess.run(["git", "config", "user.name", "Bench"], cwd=gdir, check=True)
                main_f = os.path.join(gdir, "hello.py")
                with open(main_f, "w", encoding="utf-8") as f:
                    f.write("X = 1\n")
                subprocess.run(["git", "add", "hello.py"], cwd=gdir, check=True)
                subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=gdir, check=True)

                def fake_wt(sub_cfg, msgs, tools, cancel_event, cb):
                    step_n[0] += 1
                    if step_n[0] == 1:
                        return ("", "", [{"id": "w1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": "hello.py", "content": "X = 2\n"})}}], {})
                    return ("Status: OK\nFiles: hello.py\nFindings: updated in worktree\nBlockers: none", "", [], {})

                app.stream_llm_turn = fake_wt
                out = app.run_isolated_subagent("update X", gdir, "bench_wt", {"model": "m", "temperature": 0.2, "max_tokens": 4096}, threading.Event(), mode="agent", role="implement", isolated_worktree=True)
                assert "[Isolated Worktree Diff]" in out and "+X = 2" in out, out
                assert open(main_f).read() == "X = 1\n", "main working tree was mutated!"
                return "worktree diff returned, main tree untouched"
            finally:
                app.stream_llm_turn = orig
                shutil.rmtree(gdir, ignore_errors=True)

        check("structured session changes API", t_structured_changes_api)
        check("automated regression recovery rollback", t_regression_recovery_rollback)
        def t_isolated_workspace_fork():
            pdir = tempfile.mkdtemp(prefix="madrigal_fork_proj_")
            parent_sid = "bench_fp_" + str(int(time.time()))
            fork_sid = "bench_fk_" + str(int(time.time()))
            cdir = os.path.join(app.CHECKPOINTS_DIR, parent_sid)
            try:
                main_ui = os.path.join(pdir, "index.html")
                with open(main_ui, "w", encoding="utf-8") as f:
                    f.write("<h1>UI Variant 1</h1>\n")
                fm = app._create_isolated_fork_workspace(pdir, fork_sid)
                assert fm and os.path.isdir(fm["fork_workdir"]), fm
                fm["parent_sid"] = parent_sid
                fork_ui = os.path.join(fm["fork_workdir"], "index.html")
                assert os.path.isfile(fork_ui), "fork missing index.html"
                # Edit inside fork via execute_tool (proves security boundary allows FORKS_DIR)
                wres, _ = app.execute_tool("write_file", {"path": "index.html", "content": "<h1>UI Variant 2</h1>\n"}, fm["fork_workdir"], sid=fork_sid, mode="agent")
                assert wres.startswith("OK:"), wres
                # Main project MUST remain untouched
                assert open(main_ui).read() == "<h1>UI Variant 1</h1>\n", "main project was clobbered!"
                assert open(fork_ui).read() == "<h1>UI Variant 2</h1>\n", "fork edit failed!"
                # Apply fork to main (with checkpoint so undo restores Variant 1)
                ap = app._apply_fork_to_parent({"id": fork_sid, "fork_meta": fm})
                assert ap["ok"] and ap["copied"] == 1 and open(main_ui).read() == "<h1>UI Variant 2</h1>\n", ap
                u = app.undo_last_checkpoint(parent_sid)
                assert u["ok"] and open(main_ui).read() == "<h1>UI Variant 1</h1>\n", u
                # Discard fork cleanly
                dc = app._discard_fork_workspace({"id": fork_sid, "fork_meta": fm})
                assert dc["ok"] and not os.path.exists(fm["fork_workdir"]) and os.path.isfile(main_ui), dc
                return "2 UIs isolated + apply + undo + discard ok"
            finally:
                shutil.rmtree(pdir, ignore_errors=True)
                shutil.rmtree(cdir, ignore_errors=True)
                shutil.rmtree(os.path.join(app.CHECKPOINTS_DIR, fork_sid), ignore_errors=True)

        check("git worktree isolated subagent", t_worktree_isolated_subagent)
        def t_http_api_fork_and_changes_roundtrip():
            import http.client, threading
            from http.server import ThreadingHTTPServer
            orig_tok = app.AUTH_TOKEN
            orig_port = app.PORT
            app.AUTH_TOKEN = "bench_tok_123"
            srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
            port = srv.server_address[1]
            app.PORT = port
            th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            th.start()
            pdir = tempfile.mkdtemp(prefix="madrigal_http_proj_")
            psid = "bench_hp_" + str(int(time.time()))
            fsid = None
            try:
                with open(os.path.join(pdir, "app_ui.html"), "w", encoding="utf-8") as f:
                    f.write("<div>v1</div>\n")
                app.save_session({"id": psid, "title": "http test", "mode": "agent", "workdir": pdir, "messages": []})

                def req(method, path, body=None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    hdrs = {
                        "X-Madrigal-Token": "bench_tok_123",
                        "Cookie": "madrigal_token=bench_tok_123",
                        "Origin": f"http://127.0.0.1:{port}",
                        "Content-Type": "application/json",
                    }
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    conn.request(method, path, body=data, headers=hdrs)
                    r = conn.getresponse()
                    raw = r.read().decode("utf-8", errors="replace")
                    conn.close()
                    return r.status, (json.loads(raw) if raw.startswith("{") else raw)

                # 1. Malformed route returns 400 (not 500 IndexError)
                st_bad, _ = req("GET", "/api/sessions/changes")
                assert st_bad == 400, st_bad

                # 2. Fork via HTTP
                st_fk, fk = req("POST", f"/api/sessions/{psid}/fork", {})
                assert st_fk == 200 and fk.get("ok") and fk.get("fork_meta"), (st_fk, fk)
                fsid = fk["session_id"]
                fwd = fk["fork_meta"]["fork_workdir"]
                assert os.path.isdir(fwd), fwd

                # 3. Edit in fork & inspect /changes via HTTP
                app.execute_tool("write_file", {"path": "app_ui.html", "content": "<div>v2</div>\n"}, fwd, sid=fsid, mode="agent")
                st_ch, ch = req("GET", f"/api/sessions/{fsid}/changes")
                assert st_ch == 200 and ch["total_files"] == 1 and ch["total_added"] == 1 and ch["total_removed"] == 1, (st_ch, ch)

                # 4. Apply fork via HTTP
                st_ap, ap = req("POST", f"/api/sessions/{fsid}/fork/apply", {})
                assert st_ap == 200 and ap.get("ok") and open(os.path.join(pdir, "app_ui.html")).read() == "<div>v2</div>\n", (st_ap, ap)

                # 5. Sidebar DELETE cleans up fork dir & index cleanly
                st_del, _ = req("DELETE", f"/api/sessions/{fsid}")
                assert st_del == 200 and not os.path.exists(fwd), (st_del, fwd)
                req("DELETE", f"/api/sessions/{psid}")
                return "HTTP 400 guard + fork + changes + apply + DELETE cleanup ok"
            finally:
                srv.shutdown()
                srv.server_close()
                app.AUTH_TOKEN = orig_tok
                app.PORT = orig_port
                shutil.rmtree(pdir, ignore_errors=True)
                shutil.rmtree(os.path.join(app.CHECKPOINTS_DIR, psid), ignore_errors=True)
                if fsid:
                    shutil.rmtree(os.path.join(app.CHECKPOINTS_DIR, fsid), ignore_errors=True)

        check("isolated workspace fork (2 UIs)", t_isolated_workspace_fork)
        def t_swarm_session_context_memory():
            sess = {
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "user", "content": "Build a full Next.js website for my IT company NEXORA"},
                    {"role": "assistant", "content": "**[Builder]**\n\n(no output)"},
                    {"role": "assistant", "content": "Scaffolded package.json, layout.tsx, and HeroScene.tsx — 11 files done, pages remaining."},
                    {"role": "user", "content": "finish"},
                ]
            }
            ctx = app._build_swarm_session_context(sess, repo)
            assert "NEXORA" in ctx, ctx
            assert "Scaffolded package.json" in ctx, ctx
            assert "(no output)" not in ctx, ctx
            assert "math_utils.py" in ctx, ctx
            return "original goal + progress + repo map preserved"

        check("HTTP API fork/changes/delete roundtrip", t_http_api_fork_and_changes_roundtrip)
        check("swarm session context memory", t_swarm_session_context_memory)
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
        ok = (
            "find_references" in tools
            and "math_utils.py" in reply
            and "service.py" in reply
            and ("1" in reply and "6" in reply)
        )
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
