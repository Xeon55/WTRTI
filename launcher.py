from __future__ import annotations

import argparse
import ctypes
import http.client
import json
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from proxy import _parse_host_port, create_server


def _app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _show_error(title: str, message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
    except Exception:
        if sys.stderr is not None:
            print(f"{title}: {message}", file=sys.stderr)


def _is_our_proxy_running(host: str, port: int) -> bool:
    conn: http.client.HTTPConnection | None = None
    try:
        conn = http.client.HTTPConnection(host, port, timeout=1.0)
        conn.request("GET", "/_api/status", headers={"Host": f"{host}:{port}", "Connection": "close"})
        resp = conn.getresponse()
        if resp.status != 200:
            return False
        data = json.loads(resp.read())
        return isinstance(data, dict) and data.get("service") == "wtrti_proxy"
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description="WTRTI Telemetry Proxy Launcher")
    parser.add_argument("--listen", default="127.0.0.1:8112")
    parser.add_argument("--upstream", default="127.0.0.1:8111")
    parser.add_argument("--proxy-only", action="store_true", help="Run proxy without launching WTRTI.exe")
    args = parser.parse_args()

    root = _app_root()
    fm_dir = root / "FM"
    log_dir = root / "Logs" / "proxy"
    wtrti_exe = root / "WTRTI.exe"

    l_host, l_port = _parse_host_port(args.listen)
    u_host, u_port = _parse_host_port(args.upstream)

    if not args.proxy_only and not wtrti_exe.exists():
        _show_error(
            "WTRTI Proxy",
            f"Не знайдено WTRTI.exe у папці:\n{root}\n\nПереконайтеся, що WTRTI_proxy.exe лежить поруч із WTRTI.exe.",
        )
        return 1

    server = None
    core = None
    reuse_existing = False

    try:
        server, core = create_server(
            listen_host=l_host,
            listen_port=l_port,
            upstream_host=u_host,
            upstream_port=u_port,
            fm_dir=fm_dir,
            log_dir=log_dir,
        )
    except OSError as exc:
        if _is_our_proxy_running(l_host, l_port):
            reuse_existing = True
        else:
            _show_error(
                "WTRTI Proxy",
                f"Не вдалося відкрити порт {l_host}:{l_port}.\nМожливо, його зайняла інша програма.\n\nДеталі: {exc}",
            )
            return 1

    if args.proxy_only:
        if reuse_existing or server is None or core is None:
            return 0
        def _stop(_signum: int, _frame: Any) -> None:
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGINT, _stop)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _stop)
        try:
            server.serve_forever(poll_interval=0.25)
        finally:
            core.close()
            server.server_close()
        return 0

    server_thread: threading.Thread | None = None
    if not reuse_existing and server is not None:
        server_thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.25},
            daemon=True,
        )
        server_thread.start()

    try:
        proc = subprocess.Popen([str(wtrti_exe)], cwd=str(root))
        proc.wait()
    except Exception as exc:
        _show_error("WTRTI Proxy", f"Не вдалося запустити WTRTI.exe:\n{exc}")
        return 1
    finally:
        if not reuse_existing and server is not None and core is not None:
            server.shutdown()
            core.close()
            server.server_close()
            if server_thread is not None:
                server_thread.join(timeout=2.0)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
