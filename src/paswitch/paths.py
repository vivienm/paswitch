"""Filesystem locations owned by paswitch.

Centralises where paswitch keeps its per-user files so every module agrees on
the layout (e.g. `$XDG_RUNTIME_DIR/paswitch/`) instead of scattering ad-hoc
path joins around the codebase.
"""

from __future__ import annotations

import os
from pathlib import Path

_APP_NAME = "paswitch"


def runtime_dir() -> Path | None:
    """Return paswitch's per-user runtime directory, or `None` if none exists."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime or not Path(runtime).is_dir():
        return None
    path = Path(runtime) / _APP_NAME
    path.mkdir(exist_ok=True)  # base is guaranteed to exist; only make the leaf
    return path


def switch_lock_path() -> Path:
    """A stable per-user lock file, including outside a desktop session.

    Never unlink it: waiting processes must keep locking the same inode.
    """
    directory = runtime_dir()
    if directory is None:
        cache = os.environ.get("XDG_CACHE_HOME")
        base = (
            Path(cache)
            if cache and Path(cache).is_absolute()
            else Path.home() / ".cache"
        )
        directory = base / _APP_NAME
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory / "switch.lock"
