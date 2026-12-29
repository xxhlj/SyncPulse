"""CLI entry point for SyncPulse (`syncpulse` or `python -m syncpulse`)."""

from __future__ import annotations

import argparse
import sys

from syncpulse import APP_NAME, __version__


def _run_self_check() -> int:
    """Verify core, LAN, storage, and PySide6 imports cleanly."""
    import fastapi
    import httpx
    import pydantic
    import PySide6
    import send2trash
    import uvicorn

    from syncpulse.core import diff_engine, endpoints, executor, models, scanner, scheduler  # noqa: F401
    from syncpulse.lan import discovery, protocol, server  # noqa: F401
    from syncpulse.storage import config_store, paths, runtime_log, task_store  # noqa: F401

    print(f"{APP_NAME} v{__version__} self-check: OK")
    print(f"  Python:   {sys.version.split()[0]}")
    print(f"  PySide6:  {PySide6.__version__}")
    print(f"  Pydantic: {pydantic.__version__}")
    print(f"  FastAPI:  {fastapi.__version__}")
    print(f"  Uvicorn:  {uvicorn.__version__}")
    print(f"  httpx:    {httpx.__version__}")
    print(f"  send2trash loaded: {bool(send2trash)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="syncpulse",
        description="SyncPulse — Windows 跨盘 / SMB 共享 / 局域网直连文件同步工具",
    )
    parser.add_argument("--version", action="store_true", help="显示版本号并退出")
    parser.add_argument("--self-check", action="store_true", help="运行模块自检并退出")
    args = parser.parse_args(argv)

    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0
    if args.self_check:
        return _run_self_check()

    from syncpulse.ui.app import run_gui

    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
