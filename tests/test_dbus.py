"""Exercise notification deadlines through real sockets and CLI processes."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from jeepney import Message, Parser, new_method_return

_WORKER = """
import sys
from pathlib import Path
from paswitch import __main__ as cli, notification
from tests.helpers import FakeBackend, sink
root = Path(sys.argv.pop(1))
class Backend(FakeBackend):
    def set_default(self, target):
        super().set_default(target)
        (root / 'default').write_text(target.name)
cli._backend = lambda: Backend(
    [sink('a', index=0), sink('b', index=1), sink('c', index=2)],
    (root / 'default').read_text(),
)
notification._NOTIFICATION_TIMEOUT = 1.0
cli.app()
"""


def _read_message(conn: socket.socket, parser: Parser) -> Message:
    while (message := parser.get_next_message()) is None:
        data = conn.recv(4096)
        assert data, "client disconnected before sending a request"
        parser.add_data(data)
    return message


@pytest.mark.parametrize("stall", ["auth", "hello", "request"])
def test_stalled_bus_releases_switch_lock(tmp_path: Path, stall: str) -> None:
    # No mocked Jeepney calls: stall each protocol phase on a Unix socket,
    # and check that even a concurrent --no-notify command can then proceed.
    address = str(tmp_path / "bus")
    env = {
        **os.environ,
        "XDG_RUNTIME_DIR": str(tmp_path),
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + address,
        "PASWITCH_EXCLUDE": "",
        "PASWITCH_NOTIFY": "1",
    }
    (tmp_path / "default").write_text("a")
    command = [sys.executable, "-c", _WORKER, str(tmp_path)]
    workers: list[subprocess.Popen[str]] = []
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(address)
        listener.listen()
        listener.settimeout(5)
        try:
            first = subprocess.Popen(
                [*command, "next"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            workers.append(first)
            with listener.accept()[0] as conn:
                conn.settimeout(5)
                auth = b""
                while b"\r\n" not in auth:
                    auth += conn.recv(1024)
                if stall != "auth":
                    conn.sendall(b"OK 0123456789abcdef0123456789abcdef\r\n")
                    begin = b""
                    while b"\r\n" not in begin:
                        begin += conn.recv(4096)
                    line, data = begin.split(b"\r\n", 1)
                    assert line == b"BEGIN"
                    parser = Parser()
                    parser.add_data(data)
                    hello = _read_message(conn, parser)
                    if stall == "request":
                        conn.sendall(
                            new_method_return(hello, "s", (":1.5",)).serialise(1)
                        )
                        _read_message(conn, parser)
                second = subprocess.Popen(
                    [*command, "--no-notify", "next"],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                workers.append(second)
                for worker in workers:
                    stdout, stderr = worker.communicate(timeout=5)
                    assert worker.returncode == 0, (stdout, stderr)
                assert (tmp_path / "default").read_text() == "c"
                # The timed-out client closes its socket rather than keeping
                # an abandoned connection alive after releasing the lock.
                assert conn.recv(4096) == b""
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                worker.communicate(timeout=5)
