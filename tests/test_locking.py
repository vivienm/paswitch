"""Cross-process regression tests for serialized switches and announcements."""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from paswitch import __main__ as cli
from paswitch import paths
from paswitch.audio import Sink
from paswitch.locking import switch_lock

from .helpers import FakeBackend, sink

_WORKER = """
import sys
import time
from pathlib import Path
from paswitch import __main__ as cli
from paswitch.audio import Sink

root = Path(sys.argv[1])
first = sys.argv[2] == 'first'

def gate(name):
    (root / name).touch()
    deadline = time.monotonic() + 10
    while not (root / ('release-' + name)).exists():
        if time.monotonic() > deadline:
            raise RuntimeError('gate timed out: ' + name)
        time.sleep(0.01)

class Backend:
    def __init__(self):
        self.read = False
    def list_sinks(self):
        return [Sink(i, name, name.upper()) for i, name in enumerate('abc')]
    def default_sink_name(self):
        value = (root / 'default').read_text()
        if first and not self.read:
            self.read = True
            gate('read')
        return value
    def set_default(self, sink):
        (root / 'default').write_text(sink.name)

def notify(message):
    if first:
        gate('notify')
    with (root / 'announcements').open('a') as handle:
        handle.write(message + '\\n')

cli._backend = Backend
cli.notification.send = notify
(root / sys.argv[2]).touch()
cli.app(args=sys.argv[3:])
"""


def _wait_for(path: Path) -> None:
    deadline = time.monotonic() + 5
    while not path.exists():
        if time.monotonic() > deadline:
            pytest.fail(f"worker did not reach {path.name}")
        time.sleep(0.01)


@pytest.mark.parametrize("use_runtime", [True, False])
@pytest.mark.parametrize(
    ("second_args", "expected"),
    [(["next"], "c"), (["prev"], "a"), (["set", "a"], "a")],
)
def test_cli_serializes_switch_and_notification(
    tmp_path: Path, use_runtime: bool, second_args: list[str], expected: str
) -> None:
    env = {
        **os.environ,
        "XDG_RUNTIME_DIR": str(tmp_path) if use_runtime else "",
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "PASWITCH_EXCLUDE": "",
        "PASWITCH_NOTIFY": "1",
    }
    (tmp_path / "default").write_text("a")
    command = [sys.executable, "-c", _WORKER, str(tmp_path)]
    workers: list[subprocess.Popen[str]] = []
    try:
        first = subprocess.Popen(
            [*command, "first", "next"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        workers.append(first)
        _wait_for(tmp_path / "read")
        second = subprocess.Popen(
            [*command, "second", *second_args],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        workers.append(second)
        _wait_for(tmp_path / "second")
        with pytest.raises(subprocess.TimeoutExpired):
            second.wait(timeout=0.1)
        (tmp_path / "release-read").touch()
        _wait_for(tmp_path / "notify")
        # The first default is now B, but its notification must finish before
        # the second switch can run and announce the next state.
        with pytest.raises(subprocess.TimeoutExpired):
            second.wait(timeout=0.1)
        (tmp_path / "release-notify").touch()
        for worker in workers:
            stdout, stderr = worker.communicate(timeout=5)
            assert worker.returncode == 0, (stdout, stderr)
        assert (tmp_path / "default").read_text() == expected
        assert (tmp_path / "announcements").read_text().splitlines() == [
            "Audio output: B",
            f"Audio output: {expected.upper()}",
        ]
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
            worker.communicate(timeout=5)


def test_switch_lock_released_on_exception(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="switch failed"):
        with switch_lock():
            raise RuntimeError("switch failed")
    # A separate open file description must be able to take the same lock.
    with paths.switch_lock_path().open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize("args", [["next"], ["prev"], ["set", "b"]])
def test_cli_lock_failure_does_not_switch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, args: list[str]
) -> None:
    backend = FakeBackend([sink("a"), sink("b")], default="a")
    monkeypatch.setattr(cli, "_backend", lambda: backend)
    # A directory at the lock path makes opening the file fail.
    monkeypatch.setattr(paths, "switch_lock_path", lambda: tmp_path)
    result = CliRunner().invoke(cli.app, ["--no-notify", *args])
    assert result.exit_code == 2
    assert "could not open switch lock" in result.output
    assert backend.default_set_to is None


def test_cli_list_does_not_require_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_lock() -> Path:
        pytest.fail("listing should not require a writable lock path")

    backend = FakeBackend([Sink(0, "a", "A")], default="a")
    monkeypatch.setattr(cli, "_backend", lambda: backend)
    monkeypatch.setattr(paths, "switch_lock_path", unexpected_lock)
    result = CliRunner().invoke(cli.app, ["list"])
    assert result.exit_code == 0
    assert "[a]" in result.output
