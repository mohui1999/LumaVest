"""Cross-platform desktop and browser entry points.

The same local FastAPI application powers the macOS/Windows/Linux desktop
window and the browser mode.  Browser mode is intentionally loopback-only by
default because the app stores a single user's portfolio locally.
"""

from __future__ import annotations

import socket
import multiprocessing
import sys
import threading
import time
from pathlib import Path

import uvicorn


def _prepare_multiprocessing() -> None:
    """Let PyInstaller route spawned Agent workers before desktop startup runs."""
    multiprocessing.freeze_support()


# Run during frozen-child bootstrap, before the instance lock or desktop
# service startup can be reached. In a normal interpreter this is a no-op.
_prepare_multiprocessing()

from lumavest import paths
from lumavest.server import create_app


def _acquire_instance_lock():
    """Keep one desktop backend per user to protect the shared SQLite store."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows uses its own process model
        return None
    lock_path = paths.data_dir() / "desktop.lock"
    handle = lock_path.open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise SystemExit("LumaVest 已经在运行，请使用现有窗口。") from exc
    return handle


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(port: int, thread: threading.Thread, errors: list[BaseException], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if errors:
            raise RuntimeError("LumaVest local service failed to start") from errors[0]
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return
        except OSError:
            if not thread.is_alive():
                raise RuntimeError("LumaVest local service stopped before becoming ready")
            time.sleep(0.05)
    raise TimeoutError(f"LumaVest local service did not start on port {port}")


def _web_dist_dir() -> Path | None:
    """Find the bundled or source-tree frontend build."""
    here = Path(__file__).resolve().parent
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(getattr(sys, "_MEIPASS", here)) / "webapp")
    candidates.extend([
        here / "webapp",
        here.parent / "web" / "dist",   # source checkout
        here.parent.parent / "web" / "dist",
    ])
    return next((candidate for candidate in candidates if (candidate / "index.html").exists()), None)


def run_web(host: str = "127.0.0.1", port: int = 8080) -> None:
    """Serve the app to a browser without requiring pywebview."""
    from lumavest.server import create_app

    dist_dir = _web_dist_dir()
    if dist_dir is None:
        raise SystemExit("未找到 web/dist，请先在 web 目录执行 npm run build。")
    uvicorn.run(create_app(dist_dir), host=host, port=port, log_level="info")


def run() -> None:
    try:
        import webview
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("桌面模式需要 pywebview，请安装 `pip install 'lumavest[desktop]'`。") from exc

    instance_lock = _acquire_instance_lock()
    dist_dir = _web_dist_dir()
    app = create_app(dist_dir)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", access_log=False,
    ))
    server_errors: list[BaseException] = []

    def serve() -> None:
        try:
            server.run()
        except BaseException as exc:  # surface startup failures instead of hanging on a blank window
            server_errors.append(exc)

    thread = threading.Thread(target=serve, name="lumavest-local-api", daemon=True)
    thread.start()
    _wait_for_server(port, thread, server_errors)
    webview.create_window("LumaVest", f"http://127.0.0.1:{port}/",
                          width=1440, height=920, min_size=(1024, 700), text_select=True)
    try:
        webview.start()
    finally:
        server.should_exit = True
        thread.join(timeout=3)
        if instance_lock:
            instance_lock.close()


if __name__ == "__main__":
    if "--web" in sys.argv:
        host = "127.0.0.1"
        port = 8080
        for index, arg in enumerate(sys.argv):
            if arg == "--host" and index + 1 < len(sys.argv):
                host = sys.argv[index + 1]
            elif arg == "--port" and index + 1 < len(sys.argv):
                port = int(sys.argv[index + 1])
        run_web(host, port)
    else:
        run()
