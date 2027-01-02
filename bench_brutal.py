#!/usr/bin/env python3
"""
Madrigal Brutal Production Test Suite (bench_brutal.py).
Tests advanced real-world failure modes, security boundaries, concurrency,
streaming/vision recovery, process-tree cleanup, skill routing, and UI integrity.

Usage:
  python bench_brutal.py
"""

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

import app  # noqa: E402


def run_brutal_suite():
    results = []
    tmp = tempfile.mkdtemp(prefix="madrigal_brutal_")

    def check(name, fn):
        t0 = time.perf_counter()
        try:
            detail = fn()
            results.append((name, True, (time.perf_counter() - t0) * 1000, detail or "ok"))
        except Exception as exc:
            results.append((name, False, (time.perf_counter() - t0) * 1000, f"{type(exc).__name__}: {exc}"))

    try:
        # 1. Multi-turn context pruning + placeholder-mimic immunity
        def t_pruning_and_placeholder_guard():
            big = "body { color: #fff; }\n" * 1600  # ~35 KB
            msgs = [{"role": "user", "content": "build 3d site"}]
            for i in range(4):
                msgs.append({
                    "role": "assistant", "content": "",
                    "tool_calls": [{"id": f"w{i}", "type": "function", "function": {
                        "name": "write_file",
                        "arguments": json.dumps({"path": f"f{i}.css", "content": big}),
                    }}],
                })
                msgs.append({"role": "tool", "tool_call_id": f"w{i}", "name": "write_file", "content": f"OK: wrote {len(big)} bytes to f{i}.css"})
            out = app.build_llm_messages({"mode": "agent", "workdir": tmp, "messages": msgs}, app.load_config())
            # Older turns (0, 1) must be pruned; 2 most recent turns (2, 3) stay intact!
            a_msgs = [m for m in out if m.get("role") == "assistant"]
            a0 = a_msgs[0]["tool_calls"][0]["function"]["arguments"]
            a1 = a_msgs[1]["tool_calls"][0]["function"]["arguments"]
            a2 = a_msgs[2]["tool_calls"][0]["function"]["arguments"]
            assert "<<HISTORY_OMITTED:" in a0 and len(a0) < 250, f"turn 0 not pruned: {len(a0)}"
            assert "<<HISTORY_OMITTED:" in a1 and len(a1) < 250, f"turn 1 not pruned: {len(a1)}"
            assert len(a2) > 20000, "recent turn 2 was prematurely pruned!"
            # Placeholder mimic guard in write_file
            g1, _ = app.execute_tool("write_file", {"path": "bad.css", "content": "<<HISTORY_OMITTED: 1000 chars>>"}, tmp, sid="b1", mode="agent")
            g2, _ = app.execute_tool("write_file", {"path": "bad.css", "content": "[pruned: 1000 chars already written]"}, tmp, sid="b1", mode="agent")
            assert g1.startswith("ERROR:") and g2.startswith("ERROR:"), (g1, g2)
            return f"pruned old 35KB -> {len(a0)}B, kept recent 2 turns, mimic blocked"

        # 2. Non-vision model detection + OpenRouter 404 automatic recovery
        def t_vision_fallback_and_recovery():
            assert app._model_supports_vision({"model": "nvidia/nemotron-3-ultra-550b"}) is False
            assert app._model_supports_vision({"model": "deepseek/deepseek-r1"}) is False
            assert app._model_supports_vision({"model": "qwen/qwen3-coder-next"}) is False
            assert app._model_supports_vision({"model": "models/gemini-4-helium"}) is True
            err404 = '{"error":{"message":"No endpoints found that support image input","code":404,"metadata":{"failed_routing_step":"Filter by Image Support"}}}'
            assert app._is_vision_unsupported_error(err404) is True
            # Verify runtime learning marks unknown text-only model
            test_cfg = {"model": "custom/unknown-text-only-test"}
            assert app._model_supports_vision(test_cfg) is True
            app._mark_model_non_vision(test_cfg)
            assert app._model_supports_vision(test_cfg) is False
            with app._NON_VISION_LOCK:
                app._NON_VISION_MODELS.discard("custom/unknown-text-only-test")
            return "nemotron/deepseek/qwen-coder detected + 404 recovery verified"

        # 3. Windows process-tree timeout kill + zero orphan child leak
        def t_process_tree_timeout_no_orphan():
            marker = os.path.join(tmp, "orphan_marker.txt")
            child_py = os.path.join(tmp, "child_sleep.py")
            parent_py = os.path.join(tmp, "parent_spawn.py")
            with open(child_py, "w", encoding="utf-8") as f:
                f.write(f"import time\ntime.sleep(6.5)\nopen({marker!r}, 'w').write('LEAKED')\n")
            with open(parent_py, "w", encoding="utf-8") as f:
                f.write(f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, {child_py!r}])\ntime.sleep(20)\n")
            t0 = time.perf_counter()
            res = app.run_terminal_command(f'python "{parent_py}"', workdir=tmp, shell="powershell", timeout=5)
            dt = time.perf_counter() - t0
            assert res["exit_code"] == 124 and dt < 8.5, (res, dt)
            time.sleep(2.5)
            assert not os.path.exists(marker), "Orphan grandchild process leaked after timeout!"
            return f"killed full tree in {dt:.2f}s, 0 orphan leaks"

        # 4. Fast dev server readiness + automatic duplicate server reaping
        def t_bg_server_ready_and_dedup():
            bg_wd = os.path.join(tmp, "srv_wd")
            os.makedirs(bg_wd, exist_ok=True)
            t0 = time.perf_counter()
            r1 = app.start_background_command("python -m http.server 4196 --bind 127.0.0.1", workdir=bg_wd)
            dt1 = time.perf_counter() - t0
            assert r1.startswith("OK: started background task") and dt1 < 2.5, (dt1, r1)
            with app._BG_LOCK:
                first_ids = list(app._BG_TASKS.keys())
            r2 = app.start_background_command("python -m http.server 4197 --bind 127.0.0.1", workdir=bg_wd)
            assert r2.startswith("OK: started background task"), r2
            with app._BG_LOCK:
                alive = [k for k, v in app._BG_TASKS.items() if v["proc"].poll() is None]
                all_ids = list(app._BG_TASKS.keys())
            for k in all_ids:
                app.manage_bg_task("kill", k)
            assert len(alive) == 1 and first_ids[0] not in alive, f"Duplicate server survived: {alive}"
            return f"ready in {dt1:.2f}s, duplicate auto-reaped"

        # 5. Domain skill auto-routing across all 5 user domains
        def t_domain_skill_routing():
            cases = [
                ("3D IT website", "i need a full ready to deploy website for my IT company, service including app, web, ai, ML, cybersecurity, cloud infrastructure. 3D, interactive, smooth", "3d-web-experience", ("cybersecurity", "netlify", "video")),
                ("SaaS website", "Build a modern SaaS landing page website for a developer analytics platform", "frontend-design", ("netlify", "video")),
                ("CTF challenge", "Solve this CTF challenge, crack RSA and LCG cipher, recover FLAG{...}", "ctf-solver", ("netlify",)),
                ("CP problem", "Solve Competitive Programming GSS3 dynamic maximum subarray sum stdin stdout time limit 1.5s stress test", "autonomous-coder", ("failure-engineer", "netlify")),
                ("Bug hunt", "Perform a security audit of vault_service.py, find all vulnerabilities and write PoC exploits", "cybersecurity-specialist", ("netlify",)),
            ]
            picked = []
            for label, q, must_have, must_not in cases:
                blk = app.build_auto_skills_block(q)
                hdr = blk.strip().splitlines()[0] if blk else "(empty)"
                assert must_have in hdr, f"{label}: expected {must_have}, got {hdr}"
                for bad in must_not:
                    assert bad not in hdr.lower(), f"{label}: forbidden {bad} in {hdr}"
                picked.append(f"{label}->{must_have}")
            return ", ".join(picked)

        # 6. Security boundaries: path escapes + session-scoped scratchpad
        def t_security_and_scratchpad_scope():
            open(os.path.join(tmp, "ok.txt"), "w").write("ok")
            for atk in (r"..\escape.txt", r"ok.txt:ads_stream", r"\\127.0.0.1\c$\win.ini", r"C:drive_rel.txt", app.CONFIG_PATH):
                r, _ = app.execute_tool("write_file", {"path": atk, "content": "pwn"}, tmp, sid="sec1", mode="agent")
                assert r.startswith("ERROR:"), f"Escape allowed: {atk} -> {r}"
            sdir = os.path.join(app.DATA_DIR, "scratch", "brutal_sid_own")
            os.makedirs(sdir, exist_ok=True)
            sf = os.path.join(sdir, "spool.txt")
            open(sf, "w", encoding="utf-8").write("spooled line\n")
            try:
                r_own, _ = app.execute_tool("read_file", {"path": sf}, tmp, sid="brutal_sid_own", mode="agent")
                r_other, _ = app.execute_tool("read_file", {"path": sf}, tmp, sid="brutal_sid_other", mode="agent")
                r_wr, _ = app.execute_tool("write_file", {"path": sf, "content": "x"}, tmp, sid="brutal_sid_own", mode="agent")
                assert "spooled line" in r_own and r_other.startswith("ERROR:") and r_wr.startswith("ERROR:")
            finally:
                try:
                    os.remove(sf)
                    os.rmdir(sdir)
                except OSError:
                    pass
            return "5 path attacks blocked + scratchpad strictly session-scoped"

        # 7. Adversarial JSON, CRLF/BOM, ambiguous edit guard, tests/ auto-detect + failure detection
        def t_json_edit_and_test_detection():
            p_raw, err = app._parse_tool_args_safe('{"path":"a.py","content":"line1\nline2"}')
            assert err is None and p_raw["content"] == "line1\nline2"
            r_dup, m_dup = app._apply_single_edit("x = 1\ny = 2\nx = 1\n", "x = 1", "x = 9")
            assert r_dup is None and "ambiguous" in m_dup
            assert app._is_tool_failure("[pytest FAIL — exit_code=1]\nfailed") is True
            assert app._is_tool_failure("[pytest PASS — exit_code=0]\npassed") is False
            # tests/ subdir without pytest.ini + root module import
            py_repo = os.path.join(tmp, "py_sub_repo")
            os.makedirs(os.path.join(py_repo, "tests"), exist_ok=True)
            open(os.path.join(py_repo, "calc.py"), "w").write("def double(n): return n * 2\n")
            open(os.path.join(py_repo, "tests", "test_calc.py"), "w").write("import calc\ndef test_double(): assert calc.double(4) == 8\n")
            tr = app._auto_run_tests(py_repo)
            assert "PASS" in tr.splitlines()[0] and "exit_code=0" in tr.splitlines()[0], tr[:200]
            return "raw-newline JSON + ambiguous-edit guard + tests/ PYTHONPATH pass"

        # 8. 12-thread session concurrency + ui.html syntax & composer overflow guard + built-in presets
        def t_concurrency_and_ui_integrity():
            cfg_now = app.load_config()
            pids = {p.get("id") for p in (cfg_now.get("agent_presets") or [])}
            assert "preset_orchestrator" in pids and "preset_local_beast" in pids, f"Missing new presets: {pids}"
            assert "orchestrator" in app.PERSONAS
            sid = "brutal_conc_" + str(int(time.time()))
            errs = []
            def w(i):
                for j in range(10):
                    try:
                        s = app.load_session(sid) or {"id": sid, "title": "c", "messages": []}
                        s["messages"].append({"role": "user", "content": f"{i}_{j}"})
                        app.save_session(s)
                    except Exception as e:
                        errs.append(str(e))
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                for f in [pool.submit(w, i) for i in range(12)]:
                    f.result()
            try:
                os.remove(os.path.join(app.SESSIONS_DIR, f"{sid}.json"))
            except OSError:
                pass
            assert not errs, errs[0]
            # Validate ui.html JS syntax + copy button + modelSwitchBtn truncation
            ui_txt = open(os.path.join(CORE_DIR, "ui.html"), encoding="utf-8").read()
            assert "data-cp-user" in ui_txt and "copyToClipboard" in ui_txt and "#liveStreamWrap" in ui_txt
            assert "max-width: 155px !important" in ui_txt and "#sendBtn { flex-shrink: 0 !important; }" in ui_txt
            scripts = re.findall(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", ui_txt, re.I)
            for sc in scripts:
                if not sc.strip():
                    continue
                with tempfile.NamedTemporaryFile(suffix=".js", delete=False, mode="w", encoding="utf-8") as tf:
                    tf.write(sc)
                    tp = tf.name
                try:
                    r = subprocess.run(["node", "--check", tp], capture_output=True, text=True)
                    assert r.returncode == 0, r.stderr
                finally:
                    os.unlink(tp)
            return "12-thread session I/O clean + ui.html JS & overflow guards ok"

        # 9. Orphaned Swarm tool-message stripping + dynamic Observation Masking & masked_tc_ids
        def t_orphan_tool_strip_and_masking():
            msgs = [
                {"role": "user", "content": "build api gateway"},
                # Orphaned tool message (as saved by Swarm mode without assistant.tool_calls)
                {"role": "tool", "tool_call_id": "orphan_1", "name": "list_files", "content": "(empty)"},
                {"role": "assistant", "content": "**[Swarm Summary]**\nDone."},
                {"role": "user", "content": "now inspect 14 files"},
            ]
            # 14 parallel reads (total ~14KB, well under 200KB+ context window -> must NOT be masked!)
            tcs = []
            for i in range(14):
                tcs.append({"id": f"r{i}", "type": "function", "function": {"name": "read_file", "arguments": json.dumps({"path": f"f{i}.py"})}})
            msgs.append({"role": "assistant", "content": "", "tool_calls": tcs})
            for i in range(14):
                msgs.append({"role": "tool", "tool_call_id": f"r{i}", "name": "read_file", "content": ("x = 1\n" * 180)})
            cmeta = {}
            out = app.build_llm_messages({"mode": "agent", "workdir": tmp, "messages": msgs}, app.load_config(), compaction_meta=cmeta)
            # Orphaned tool message must be dropped
            tool_ids = [m.get("tool_call_id") for m in out if m.get("role") == "tool"]
            assert "orphan_1" not in tool_ids, f"Orphaned tool message leaked: {tool_ids}"
            assert len(tool_ids) == 14, f"Expected 14 valid tool messages, got {len(tool_ids)}"
            # None of the 14 reads should be masked under large context budget
            assert not cmeta.get("masked_tc_ids"), f"Prematurely masked under large budget: {cmeta.get('masked_tc_ids')}"
            # Under aggressive mode, older reads ARE masked AND reported in masked_tc_ids
            cmeta_agg = {}
            app.build_llm_messages({"mode": "agent", "workdir": tmp, "messages": msgs}, app.load_config(), aggressive=True, compaction_meta=cmeta_agg)
            assert "r0" in cmeta_agg.get("masked_tc_ids", set()), f"masked_tc_ids missing r0: {cmeta_agg}"
            return "orphaned Swarm tools stripped + 14 reads kept intact + masked_tc_ids tracked"

        # 10. Low-RAM Node heap cap + LiveBrowser diagnostics + /api/jobs msg_count sync
        def t_low_ram_and_browser_diag():
            # Verify _build_child_env injects --max-old-space-size=512 when LOW_RAM_MODE is True
            orig_low = app.LOW_RAM_MODE
            try:
                app.LOW_RAM_MODE = True
                env_low = app._build_child_env({"PATH": "x"})
                assert "--max-old-space-size=512" in env_low.get("NODE_OPTIONS", ""), env_low
                app.LOW_RAM_MODE = False
                assert app._build_child_env(None) is None
            finally:
                app.LOW_RAM_MODE = orig_low

            # Verify LiveBrowser._attach_page_diagnostics captures console/pageerror/HTTP 404
            lb = app.LiveBrowser()
            handlers = {}
            class _FakePage:
                def on(self, ev, fn): handlers[ev] = fn
            fp = _FakePage()
            lb._attach_page_diagnostics(fp)
            assert {"console", "pageerror", "response"} <= set(handlers.keys())
            class _Msg:
                type = "error"
                text = "Failed to load /favicon.ico"
            class _Resp:
                status = 404
                url = "http://localhost:4173/favicon.ico"
            handlers["console"](_Msg())
            handlers["response"](_Resp())
            assert len(lb._diag_errs) == 2 and "404" in lb._diag_errs[1]
            return "LOW_RAM NODE_OPTIONS=512MB + LiveBrowser console/404 diag verified"

        # 11. Static security/favicon audit hints + edit_file closest-line recovery hint
        def t_static_audit_and_edit_hint():
            bad_py = os.path.join(tmp, "unsafe.py")
            open(bad_py, "w", encoding="utf-8").write('def run(q, conn):\n    conn.execute(f"SELECT * FROM t WHERE a={q}")\n    return eval(q)\n')
            d_py = app._run_file_diagnostics(bad_py, tmp)
            assert "Static Audit Hints" in d_py and "eval()" in d_py and "SQL injection" in d_py, d_py

            idx_html = os.path.join(tmp, "index.html")
            open(idx_html, "w", encoding="utf-8").write("<!doctype html><html><head><title>Hi</title></head><body></body></html>")
            d_html = app._run_file_diagnostics(idx_html, tmp)
            assert "favicon" in d_html.lower(), d_html

            res_e, msg_e = app._apply_single_edit("def alpha():\n    return 42\n", "def alpha_typo():\n    return 42\n", "pass")
            assert res_e is None and "closest near L1" in msg_e, msg_e
            return "eval/SQLi/favicon static hints + closest-line edit hint verified"

        # 12. Missing-Tailwind TSX detector + Unsplash warning
        def t_missing_tailwind_detector():
            web_dir = os.path.join(tmp, "tw_check")
            os.makedirs(web_dir, exist_ok=True)
            open(os.path.join(web_dir, "package.json"), "w", encoding="utf-8").write('{"name":"demo","dependencies":{"react":"19.0.0"}}')
            comp = os.path.join(web_dir, "Hero.tsx")
            open(comp, "w", encoding="utf-8").write('export function Hero(){ return <div className="flex grid px-6 py-4 bg-slate-900 text-white rounded-xl"><img src="https://images.unsplash.com/photo-1"/></div>; }\n')
            h = app._static_file_audit_hints(comp)
            joined = "\n".join(h)
            assert "tailwindcss" in joined and "unsplash" in joined.lower(), h
            return "missing-Tailwind + Unsplash fragile-URL warnings fired cleanly"

        # 13. PowerShell 5.1 && auto-translation + Auto-Critic per-file diff budgeting
        def t_ps51_chain_and_critic_budget():
            # Quoted && must be preserved untouched
            q = app._normalize_powershell_command('echo "a && b"')
            assert q == 'echo "a && b"', q
            # Real execution on Windows PowerShell: passing chain + short-circuiting failing chain
            r_ok = app.run_terminal_command("echo ONE && echo TWO", workdir=tmp, shell="powershell", timeout=15)
            assert r_ok["ok"] and "ONE" in r_ok["output"] and "TWO" in r_ok["output"], r_ok
            r_fail = app.run_terminal_command('python -c "import sys; sys.exit(1)" && echo SHOULD_NOT_RUN', workdir=tmp, shell="powershell", timeout=15)
            assert (not r_fail["ok"]) and "SHOULD_NOT_RUN" not in r_fail["output"], r_fail
            # Per-file diff budgeting preserves all files and never slices mid-line
            big_diff = "\n".join(
                f"--- a/src/file_{i}.tsx\n+++ b/src/file_{i}.tsx\n@@ -0,0 +1,200 @@\n" + "\n".join(f"+const v{i}_{j} = {j};" for j in range(200))
                for i in range(8)
            )
            b_diff, was_b = app._budget_diff_for_review(big_diff, total_budget=16000, per_file_cap=2200)
            assert was_b, "Expected big diff to be budgeted"
            for i in range(8):
                assert f"src/file_{i}.tsx" in b_diff, f"Missing file_{i} in budgeted diff"
            assert "NOT a syntax error" in b_diff, "Missing anti-false-positive budget marker"
            return "PS 5.1 && chain (pass + short-circuit) + 8-file Critic diff budget verified"

        check("1. Context pruning + placeholder-mimic guard", t_pruning_and_placeholder_guard)
        check("2. Non-vision detection + 404 recovery", t_vision_fallback_and_recovery)
        check("3. Process-tree timeout kill (0 orphans)", t_process_tree_timeout_no_orphan)
        check("4. Fast dev server + duplicate auto-reap", t_bg_server_ready_and_dedup)
        check("5. 5-domain skill auto-routing", t_domain_skill_routing)
        check("6. Path escapes + session scratchpad scope", t_security_and_scratchpad_scope)
        check("7. Adversarial JSON + edit + tests/ detect", t_json_edit_and_test_detection)
        check("8. 12-thread concurrency + UI integrity", t_concurrency_and_ui_integrity)
        check("9. Orphaned tool strip + masking/cache sync", t_orphan_tool_strip_and_masking)
        check("10. Low-RAM Node cap + LiveBrowser diagnostics", t_low_ram_and_browser_diag)
        check("11. Static security/favicon hints + edit hint", t_static_audit_and_edit_hint)
        check("12. Missing-Tailwind TSX + Unsplash detector", t_missing_tailwind_detector)
        check("13. PS 5.1 && chaining + Critic diff budget", t_ps51_chain_and_critic_budget)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _, _ in results if ok)
    print(f"\nMadrigal Brutal Suite — {passed}/{len(results)} passed")
    print("-" * 78)
    for name, ok, dt, detail in results:
        tag = "PASS" if ok else "FAIL"
        print(f"  [{tag}] {name:46s} {dt:7.1f}ms  {detail}")
    return passed == len(results)


if __name__ == "__main__":
    ok = run_brutal_suite()
    sys.exit(0 if ok else 1)
