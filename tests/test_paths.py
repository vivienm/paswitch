"""Tests for paswitch filesystem locations."""

from __future__ import annotations

from pathlib import Path

import pytest

from paswitch import paths


def test_runtime_dir_uses_xdg_runtime_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    path = paths.runtime_dir()
    assert path == tmp_path / "paswitch"
    assert path is not None and path.is_dir()  # created on demand


def test_runtime_dir_no_xdg_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    # No $XDG_RUNTIME_DIR: no per-user runtime dir. We do not fall back to /tmp
    # (wrong lifetime/perms); the sole consumer degrades gracefully without it.
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert paths.runtime_dir() is None


def test_runtime_dir_stale_xdg_returns_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A stale $XDG_RUNTIME_DIR pointing at a missing path yields None rather
    # than being silently created (wrong ownership/perms) or falling back to /tmp.
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "does-not-exist"))
    assert paths.runtime_dir() is None
    assert not (tmp_path / "does-not-exist").exists()  # parent tree not created


def test_switch_lock_path_uses_runtime_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert paths.switch_lock_path() == tmp_path / "paswitch" / "switch.lock"


def test_switch_lock_path_falls_back_to_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    path = paths.switch_lock_path()
    assert path == tmp_path / "cache" / "paswitch" / "switch.lock"
    assert path.parent.is_dir()


@pytest.mark.parametrize("cache", ["", "relative/cache"])
def test_switch_lock_path_defaults_to_home_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cache: str
) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", cache)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.switch_lock_path() == tmp_path / ".cache" / "paswitch" / "switch.lock"
