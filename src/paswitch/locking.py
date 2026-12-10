"""Serialize CLI switches across processes belonging to the same user."""

from __future__ import annotations

import fcntl
from collections.abc import Generator
from contextlib import contextmanager

from . import paths
from .audio import BackendError


@contextmanager
def switch_lock() -> Generator[None]:
    """Hold the lock until the switch and its announcement have completed.

    Failure to acquire the lock is an error: proceeding unlocked could lose
    another invocation's switch. Closing the file releases the lock, including
    when an exception is raised or the process is terminated.
    """
    try:
        handle = paths.switch_lock_path().open("a")
    except OSError as exc:
        raise BackendError(f"could not open switch lock: {exc}") from exc
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
        except OSError as exc:
            raise BackendError(f"could not acquire switch lock: {exc}") from exc
        yield
