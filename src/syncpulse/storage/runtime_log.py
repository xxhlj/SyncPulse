"""Persistent rotating application runtime logging (pure Python, no UI imports)."""

from __future__ import annotations

import logging
import re
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from syncpulse.storage.paths import get_data_dir

LOG_DIR_NAME = "logs"
LOG_FILE_NAME = "syncpulse.log"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5
LOGGER_ROOT_NAME = "syncpulse"

_LOG_FORMAT = "%(asctime)s [%(levelname)s] [%(name)s] [%(threadName)s] %(message)s"
_LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
_ENTRY_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]"
)
_SECRET_PATTERNS = (
    re.compile(r"(X-SyncPulse-Token\s*[:=]\s*)([^\s,;'\"}\]]+)", re.IGNORECASE),
    re.compile(r"((?:peer_token|lan_token|pin)\s*[:=]\s*)([^\s,;'\"}\]]+)", re.IGNORECASE),
)

_LOG_LOCK = threading.Lock()
_ACTIVE_HANDLER: RotatingFileHandler | None = None
_ACTIVE_LOG_PATH: Path | None = None
_HOOKS_INSTALLED = False
_ORIG_SYS_EXCEPTHOOK = sys.excepthook
_ORIG_THREADING_EXCEPTHOOK = threading.excepthook


def _redact_secrets(text: str) -> str:
    masked = text
    for pattern in _SECRET_PATTERNS:
        masked = pattern.sub(r"\1***", masked)
    return masked


class _PinRedactingFilter(logging.Filter):
    """Ensure accidental PIN/token strings never reach the persistent log file."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = _redact_secrets(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def get_runtime_log_path(data_dir: Path | None = None) -> Path:
    """Return the path to the persistent runtime log file, ensuring ``logs/`` exists."""
    base = data_dir if data_dir is not None else get_data_dir()
    log_dir = base / LOG_DIR_NAME
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / LOG_FILE_NAME


def setup_runtime_logging(data_dir: Path | None = None, level: int = logging.INFO) -> Path:
    """Initialize (or reconfigure) rotating file logging for ``syncpulse.*``."""
    global _ACTIVE_HANDLER, _ACTIVE_LOG_PATH
    log_path = get_runtime_log_path(data_dir).resolve()
    root_logger = logging.getLogger(LOGGER_ROOT_NAME)
    root_logger.setLevel(level)
    root_logger.propagate = False

    with _LOG_LOCK:
        if (
            _ACTIVE_HANDLER is not None
            and _ACTIVE_LOG_PATH == log_path
            and _ACTIVE_HANDLER in root_logger.handlers
        ):
            return log_path

        if _ACTIVE_HANDLER is not None:
            try:
                root_logger.removeHandler(_ACTIVE_HANDLER)
                _ACTIVE_HANDLER.flush()
                _ACTIVE_HANDLER.close()
            except OSError:
                pass
            _ACTIVE_HANDLER = None
            _ACTIVE_LOG_PATH = None

        handler = RotatingFileHandler(
            filename=str(log_path),
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        handler.setLevel(level)
        handler.setFormatter(logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT))
        handler.addFilter(_PinRedactingFilter())
        root_logger.addHandler(handler)
        _ACTIVE_HANDLER = handler
        _ACTIVE_LOG_PATH = log_path
        return log_path


def close_runtime_logging() -> None:
    """Flush and close the active rotating log handler (safe for Windows file locks)."""
    global _ACTIVE_HANDLER, _ACTIVE_LOG_PATH
    root_logger = logging.getLogger(LOGGER_ROOT_NAME)
    with _LOG_LOCK:
        if _ACTIVE_HANDLER is not None:
            try:
                root_logger.removeHandler(_ACTIVE_HANDLER)
                _ACTIVE_HANDLER.flush()
                _ACTIVE_HANDLER.close()
            except OSError:
                pass
            _ACTIVE_HANDLER = None
            _ACTIVE_LOG_PATH = None


def install_exception_hooks() -> None:
    """Capture uncaught main-thread and worker-thread exceptions into the runtime log."""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    crash_logger = logging.getLogger("syncpulse.crash")

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            _ORIG_SYS_EXCEPTHOOK(exc_type, exc_value, exc_tb)
            return
        crash_logger.critical(
            "主线程未捕获异常",
            exc_info=(exc_type, exc_value, exc_tb),
        )
        _ORIG_SYS_EXCEPTHOOK(exc_type, exc_value, exc_tb)

    def _threading_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not None and issubclass(args.exc_type, KeyboardInterrupt):
            _ORIG_THREADING_EXCEPTHOOK(args)
            return
        t_name = args.thread.name if args.thread is not None else "unknown"
        crash_logger.critical(
            "后台线程 [%s] 未捕获异常",
            t_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        _ORIG_THREADING_EXCEPTHOOK(args)

    sys.excepthook = _sys_hook
    threading.excepthook = _threading_hook
    _HOOKS_INSTALLED = True


def _level_matches(entry_level: str, level_filter: str) -> bool:
    flt = level_filter.upper()
    if flt in ("ALL", ""):
        return True
    if flt == "WARNING+":
        return entry_level in ("WARNING", "ERROR", "CRITICAL")
    if flt == "ERROR":
        return entry_level in ("ERROR", "CRITICAL")
    return entry_level == flt


def read_runtime_log_entries(
    log_path: Path,
    level: str = "ALL",
    keyword: str = "",
    max_entries: int = 1000,
) -> list[str]:
    """Read log entries grouped with multi-line tracebacks, filtered by level and keyword."""
    if not log_path.exists():
        return []
    try:
        raw_text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    grouped: list[tuple[str, list[str]]] = []
    for line in raw_text.splitlines():
        match = _ENTRY_RE.match(line)
        if match:
            grouped.append((match.group(1), [line]))
        elif grouped:
            grouped[-1][1].append(line)
        elif line.strip():
            grouped.append(("INFO", [line]))

    kw = keyword.strip().lower()
    matched_entries: list[str] = []
    for entry_level, lines in grouped:
        if not _level_matches(entry_level, level):
            continue
        block = "\n".join(lines)
        if kw and kw not in block.lower():
            continue
        matched_entries.append(block)

    if max_entries > 0 and len(matched_entries) > max_entries:
        return matched_entries[-max_entries:]
    return matched_entries


def clear_runtime_log(log_path: Path) -> None:
    """Safely truncate the active runtime log file on Windows and record a reset line."""
    target = log_path.resolve()
    with _LOG_LOCK:
        handler = _ACTIVE_HANDLER
        if handler is not None and _ACTIVE_LOG_PATH == target:
            handler.acquire()
            try:
                if handler.stream is not None:
                    try:
                        handler.stream.flush()
                        handler.stream.close()
                    except OSError:
                        pass
                    handler.stream = None
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("", encoding="utf-8")
            finally:
                handler.release()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("", encoding="utf-8")
    logging.getLogger("syncpulse.log").info("运行日志已由用户清空")


def export_runtime_log(log_path: Path, dest_path: Path) -> int:
    """Export current runtime log file contents to ``dest_path`` and return line count."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.exists():
        dest_path.write_text("", encoding="utf-8")
        return 0
    content = log_path.read_text(encoding="utf-8", errors="replace")
    dest_path.write_text(content, encoding="utf-8")
    return len(content.splitlines())
