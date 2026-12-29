#!/usr/bin/env python3
"""
Madrigal Windows Desktop App Launcher (pywebview + embedded HTTP server).
Reuses ../app.py and ../ui.html directly without opening a browser tab.
"""

import os
import socket
import sys
import threading
import time

# Locate Madrigal core (parent folder when running from source, _MEIPASS when bundled)
if getattr(sys, "frozen", False):
    CORE_DIR = sys._MEIPASS
    # Store mutable user data in %LOCALAPPDATA%\Madrigal (never inside read-only Program Files!)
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

import app as madrigal_app  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402


def find_free_port(preferred=8766):
    for port in (preferred, 8767, 8768, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
        except OSError:
            continue
    return 0


def start_backend(port):
    madrigal_app.PORT = port
    server = ThreadingHTTPServer(("127.0.0.1", port), madrigal_app.Handler)
    threading.Thread(target=madrigal_app.scheduler_loop, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    port = find_free_port(8766)
    url = f"http://127.0.0.1:{port}"
    server = start_backend(port)
    time.sleep(0.25)

    try:
        import webview
        window = webview.create_window(
            "Madrigal",
            url=url,
            width=1340,
            height=860,
            min_size=(820, 560),
            background_color="#0b0c0e",
            text_select=True,
        )

        def _native_pick(initial_dir):
            res = window.create_file_dialog(webview.FOLDER_DIALOG, directory=initial_dir or "")
            if res and len(res) > 0:
                return res[0]
            return ""

        madrigal_app._NATIVE_FOLDER_PICKER = _native_pick
        webview.start(debug=False)
    except Exception as e:
        print(f"WebView launch failed ({e}); opening in default browser at {url}")
        import webbrowser
        webbrowser.open(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    finally:
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
