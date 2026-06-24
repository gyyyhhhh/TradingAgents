import os
import re
import json
import logging
import pandas as pd
from datetime import date, timedelta, datetime
from pathlib import Path
import threading
from typing import Annotated
from uuid import uuid4

SavePathType = Annotated[str, "File path to save data. If None, data is not saved."]

logger = logging.getLogger(__name__)
_WRITABLE_DIRECTORY_CACHE: set[str] = set()
_WRITABLE_DIRECTORY_LOCK = threading.Lock()


def _clear_writable_directory_cache() -> None:
    """Test helper: clear cached writable-directory probes."""
    with _WRITABLE_DIRECTORY_LOCK:
        _WRITABLE_DIRECTORY_CACHE.clear()

# Tickers can contain letters, digits, dot, dash, underscore, caret
# (index symbols like ^GSPC), equals (futures like GC=F), and plus
# (forex/CFD symbols like XAUUSD+). None of these enable directory
# traversal, so the value never escapes a containing directory when
# interpolated into a path. Anything else is rejected.
_TICKER_PATH_RE = re.compile(r"^[A-Za-z0-9._\-\^=+]+$")


def safe_ticker_component(value: str, *, max_len: int = 32) -> str:
    """Validate ``value`` is safe to interpolate into a filesystem path.

    Tickers come from user CLI input or from LLM tool calls, both of which
    can be influenced by attacker-controlled content (e.g. prompt injection
    embedded in fetched news). Without validation, a value like
    ``"../../../etc/foo"`` flows into ``os.path.join`` / ``Path /`` and
    escapes the configured cache, checkpoint, or results directory.

    Returns ``value`` unchanged when it matches the allowed pattern; raises
    ``ValueError`` otherwise.
    """
    if not isinstance(value, str) or not value:
        raise ValueError(f"ticker must be a non-empty string, got {value!r}")
    if len(value) > max_len:
        raise ValueError(f"ticker exceeds {max_len} chars: {value!r}")
    if not _TICKER_PATH_RE.fullmatch(value):
        raise ValueError(
            f"ticker contains characters not allowed in a filesystem path: {value!r}"
        )
    # The regex above allows '.', so values like '.', '..', '...' would pass,
    # and as a path component they traverse the parent directory. Reject any
    # value that's only dots.
    if set(value) == {"."}:
        raise ValueError(f"ticker cannot consist solely of dots: {value!r}")
    return value


def project_local_state_dir(name: str) -> Path:
    """Return a writable-by-project fallback directory under local_state."""
    return Path(__file__).resolve().parents[2] / "local_state" / name


def ensure_writable_directory(path: str | os.PathLike, fallback: str | os.PathLike | None = None) -> str:
    """Create ``path`` and verify it can accept cache files.

    Windows sometimes leaves user-level cache folders in a bad state after
    interrupted runs or elevated launches. Falling back keeps data collection
    running instead of failing before the next free vendor can be tried.
    """

    def cleanup_stale_probes(directory: Path) -> None:
        now = datetime.now().timestamp()
        for probe in directory.glob(".write-test-*"):
            try:
                if now - probe.stat().st_mtime > 60:
                    probe.unlink()
            except OSError:
                logger.debug("Could not remove stale write-test probe %s", probe, exc_info=True)

    def prepare(candidate: str | os.PathLike) -> Path:
        directory = Path(candidate).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        if not directory.is_dir():
            raise NotADirectoryError(str(directory))
        resolved = str(directory.resolve())
        with _WRITABLE_DIRECTORY_LOCK:
            if resolved in _WRITABLE_DIRECTORY_CACHE:
                return directory
            cleanup_stale_probes(directory)
            probe = directory / f".write-test-{uuid4().hex}"
            try:
                with probe.open("xb") as handle:
                    handle.write(b"ok")
            finally:
                try:
                    probe.unlink(missing_ok=True)
                except OSError:
                    logger.debug("Could not remove write-test probe %s", probe, exc_info=True)
            _WRITABLE_DIRECTORY_CACHE.add(resolved)
        return directory

    try:
        return str(prepare(path))
    except Exception:
        if fallback is None:
            raise
        return str(prepare(fallback))


def public_data_timeout(default: float = 12.0) -> float:
    """Timeout for free public data sources.

    Public endpoints have no SLA; failing fast and falling back is usually
    more reliable than waiting 30+ seconds on a single slow source.
    """
    raw = os.environ.get("TRADINGAGENTS_PUBLIC_DATA_TIMEOUT", "")
    if not raw:
        raw = os.environ.get("TRADINGAGENTS_PUBLIC_DATA_TIMEOUT_SECONDS", "")
    if not raw:
        return default
    try:
        return max(1.0, float(raw))
    except ValueError:
        return default


def save_output(data: pd.DataFrame, tag: str, save_path: SavePathType = None) -> None:
    if save_path:
        data.to_csv(save_path, encoding="utf-8")
        print(f"{tag} saved to {save_path}")


def get_current_date():
    return date.today().strftime("%Y-%m-%d")


def decorate_all_methods(decorator):
    def class_decorator(cls):
        for attr_name, attr_value in cls.__dict__.items():
            if callable(attr_value):
                setattr(cls, attr_name, decorator(attr_value))
        return cls

    return class_decorator


def get_next_weekday(date):

    if not isinstance(date, datetime):
        date = datetime.strptime(date, "%Y-%m-%d")

    if date.weekday() >= 5:
        days_to_add = 7 - date.weekday()
        next_weekday = date + timedelta(days=days_to_add)
        return next_weekday
    else:
        return date
