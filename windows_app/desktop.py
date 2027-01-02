#!/usr/bin/env python3
"""
Madrigal Windows Desktop App Launcher (pywebview + embedded HTTP server).
Reuses ../app.py and ../ui.html directly without opening a browser tab.
Hardened with exclusive localhost binding, per-launch auth token, and zero-sleep startup.
"""

import concurrent.futures
import ctypes
import json
import os
import secrets
import socket
import sys
import threading
from http.server import ThreadingHTTPServer

# Locate Madrigal core (parent folder when running from source, _MEIPASS when bundled)
if getattr(sys, "frozen", False):
    CORE_DIR = sys._MEIPASS
    # Store mutable user data in %LOCALAPPDATA%\Madrigal (never inside read-only Program Files)
    local_app = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    DATA_ROOT = os.path.join(local_app, "Madrigal")
else:
    CORE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    DATA_ROOT = CORE_DIR

os.makedirs(DATA_ROOT, exist_ok=True)

if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

# Store mutable config.json & data/ in writable user directory so settings persist cleanly
os.environ.setdefault("MADRIGAL_CONFIG_PATH", os.path.join(DATA_ROOT, "config.json"))
os.environ.setdefault("MADRIGAL_DATA_DIR", os.path.join(DATA_ROOT, "data"))

# Enforce a strong per-launch auth token so no local process or browser tab can hijack the API
if not os.environ.get("MADRIGAL_AUTH_TOKEN"):
    os.environ["MADRIGAL_AUTH_TOKEN"] = secrets.token_urlsafe(32)

def _detect_system_ram_gb() -> float:
    """Detect total physical RAM in GB using stdlib ctypes (zero dependencies)."""
    if os.name == "nt":
        try:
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
                return st.ullTotalPhys / (1024 ** 3)
        except Exception:
            pass
    return 16.0


_SYSTEM_RAM_GB = _detect_system_ram_gb()
_LOW_RAM_MODE = (_SYSTEM_RAM_GB <= 8.5) or (os.environ.get("MADRIGAL_LOW_RAM") == "1")

# Tune Edge WebView2 BEFORE pywebview initializes it (cuts 40-60% RAM on 4/8GB and removes background bloat on 16GB)
if not os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"):
    if _LOW_RAM_MODE:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            "--renderer-process-limit=1 --disk-cache-size=20971520 "
            "--js-flags=--max-old-space-size=256 --disable-background-networking "
            "--disable-extensions --disable-gpu-shader-disk-cache"
        )
    else:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            "--disk-cache-size=52428800 --disable-background-networking --disable-extensions"
        )

import app as madrigal_app  # noqa: E402


class ExclusiveHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer bound exclusively to loopback with a bounded worker pool."""
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 16 if _LOW_RAM_MODE else 32
    _pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=8 if _LOW_RAM_MODE else 16,
        thread_name_prefix="madrigal-http",
    )

    def process_request(self, request, client_address):
        self._pool.submit(self.process_request_thread, request, client_address)

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def bind_and_start_backend(preferred_ports=(8766, 8767, 8768, 0)):
    """Bind directly (no TOCTOU port probe race) and start server + scheduler threads."""
    last_err = None
    server = None
    for port in preferred_ports:
        try:
            server = ExclusiveHTTPServer(("127.0.0.1", port), madrigal_app.Handler)
            break
        except OSError as e:
            last_err = e
    if server is None:
        raise RuntimeError(f"Failed to bind local Madrigal server: {last_err}")

    actual_port = server.server_address[1]
    madrigal_app.PORT = actual_port
    # Sync auth token in-process and remove it from os.environ so child MCP/terminal processes never inherit it
    madrigal_app.AUTH_TOKEN = os.environ.pop("MADRIGAL_AUTH_TOKEN", "") or madrigal_app.AUTH_TOKEN

    # Socket is already listening synchronously — zero blind sleep needed
    threading.Thread(target=madrigal_app.scheduler_loop, daemon=True, name="madrigal-scheduler").start()
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True, name="madrigal-http").start()
    return server, actual_port


def _shutdown_cleanly(server):
    try:
        mcp = getattr(madrigal_app, "MCP_MANAGER", None)
        if mcp and hasattr(mcp, "close_all"):
            mcp.close_all()
    except Exception:
        pass
    try:
        br = getattr(madrigal_app, "LIVE_BROWSER", None)
        if br and hasattr(br, "close"):
            br.close()
    except Exception:
        pass
    try:
        sh = getattr(madrigal_app, "SHELL_SESSIONS", None)
        if sh and hasattr(sh, "close_all"):
            sh.close_all()
    except Exception:
        pass
    try:
        lsp = getattr(madrigal_app, "LSP_BRIDGE", None)
        if lsp and hasattr(lsp, "close_all"):
            lsp.close_all()
    except Exception:
        pass
    try:
        server.shutdown()
        server.server_close()
    except Exception:
        pass
    try:
        pool = getattr(server, "_pool", None)
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass


_SINGLE_INSTANCE_HANDLE = None


def _acquire_single_instance_mutex():
    """Prevent double-launching Madrigal.exe and corrupting config.json/sessions/browser profile."""
    global _SINGLE_INSTANCE_HANDLE
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, "Local\\MadrigalDesktopSingleInstance")
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            try:
                ctypes.windll.user32.MessageBoxW(0, "Madrigal is already running.", "Madrigal", 0x40)
            except Exception:
                pass
            return False
        _SINGLE_INSTANCE_HANDLE = handle
    except Exception:
        pass
    return True


def _win_state_path():
    return os.path.join(DATA_ROOT, "window_state.json")


def _load_window_state():
    try:
        with open(_win_state_path(), "r", encoding="utf-8") as f:
            st = json.load(f)
        w = max(820, min(3840, int(st.get("width", 1340))))
        h = max(560, min(2160, int(st.get("height", 860))))
        return w, h
    except Exception:
        return 1340, 860


def _save_window_state(w, h):
    try:
        p = _win_state_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"width": int(w), "height": int(h)}, f)
            f.flush()
        os.replace(tmp, p)
    except Exception:
        pass


def main():
    if not _acquire_single_instance_mutex():
        return
    if hasattr(madrigal_app, "_housekeep_data_dir"):
        threading.Thread(target=madrigal_app._housekeep_data_dir, daemon=True, name="madrigal-housekeep").start()
    if hasattr(madrigal_app, "load_skills_index"):
        threading.Thread(target=madrigal_app.load_skills_index, daemon=True, name="madrigal-skills-warm").start()
    server, port = bind_and_start_backend()
    base_url = f"http://127.0.0.1:{port}"
    # Server exchanges ?token= once into an HttpOnly; SameSite=Strict cookie and 303-redirects to /
    launch_url = f"{base_url}/?token={madrigal_app.AUTH_TOKEN}"
    win_w, win_h = _load_window_state()

    try:
        import webview

        window = webview.create_window(
            "Madrigal",
            url=launch_url,
            width=win_w,
            height=win_h,
            min_size=(820, 560),
            background_color="#0b0c0e",
            text_select=True,
        )

        def _on_closing():
            # Warn before closing if an agent task is still actively running
            try:
                running_cnt = 0
                with madrigal_app.JOBS_LOCK:
                    running_cnt = sum(1 for v in madrigal_app.JOBS.values() if v.get("status") == "running")
                if running_cnt > 0 and os.name == "nt":
                    # MB_YESNO (0x04) | MB_ICONQUESTION (0x20) -> IDYES == 6
                    ans = ctypes.windll.user32.MessageBoxW(
                        0,
                        f"{running_cnt} agent task(s) are still running.\nClose Madrigal anyway?",
                        "Madrigal",
                        0x24,
                    )
                    if ans != 6:
                        return False
            except Exception:
                pass
            try:
                _save_window_state(window.width, window.height)
            except Exception:
                pass
            return True

        try:
            window.events.closing += _on_closing
        except Exception:
            pass

        def _native_pick(initial_dir):
            res = window.create_file_dialog(webview.FOLDER_DIALOG, directory=initial_dir or "")
            if res and len(res) > 0:
                return res[0]
            return ""

        madrigal_app._NATIVE_FOLDER_PICKER = _native_pick
        webview.start(debug=False)
    except Exception as e:
        if os.name == "nt":
            try:
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"Embedded WebView2 failed to start:\n{e}\n\nOpening Madrigal in your default browser instead.",
                    "Madrigal",
                    0x30,
                )
            except Exception:
                pass
        print(f"WebView launch failed ({e}); opening in default browser at {base_url}")
        import webbrowser

        opened = webbrowser.open(launch_url)
        if not opened:
            print(f"Open this URL manually: {launch_url}")
        stop_event = threading.Event()
        try:
            stop_event.wait()
        except KeyboardInterrupt:
            pass
    finally:
        _shutdown_cleanly(server)


if __name__ == "__main__":
    main()
