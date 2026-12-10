"""Replacement across real D-Bus connections and service/bus restarts."""

from __future__ import annotations

import shutil
import subprocess
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
from jeepney import HeaderFields, MessageType, new_method_return
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import open_dbus_connection
from jeepney.wrappers import unwrap_msg

from paswitch import notification


@contextmanager
def _bus() -> Generator[str]:
    binary = shutil.which("dbus-daemon")
    if binary is None:
        pytest.skip("dbus-daemon is needed for the private bus integration test")
    process = subprocess.Popen(
        [binary, "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        yield process.stdout.readline().strip()
    finally:
        process.terminate()
        process.communicate(timeout=5)


@contextmanager
def _service(address: str) -> Generator[list[int]]:
    conn = open_dbus_connection(address)
    stopped = threading.Event()
    replacements: list[int] = []
    failures: list[Exception] = []

    def serve() -> None:
        try:
            while not stopped.is_set():
                try:
                    message = conn.receive(timeout=0.1)
                except TimeoutError:
                    continue
                if message.header.message_type != MessageType.method_call:
                    continue
                assert message.header.fields[HeaderFields.member] == "Notify"
                assert (
                    message.header.fields[HeaderFields.destination] == conn.unique_name
                )
                replacements.append(message.body[1])
                conn.send(new_method_return(message, "u", (7,)))
        except Exception as exc:  # noqa: BLE001
            # Report worker failures in the test thread after joining.
            failures.append(exc)

    thread = threading.Thread(target=serve)
    try:
        reply = conn.send_and_get_reply(
            message_bus.RequestName("org.freedesktop.Notifications"),
            timeout=2,
        )
        assert unwrap_msg(reply) == (1,)
        thread.start()
        yield replacements
    finally:
        stopped.set()
        if thread.ident is not None:
            thread.join(timeout=3)
            assert not thread.is_alive()
        conn.close()
        assert not failures


@pytest.mark.parametrize("restart", ["service", "bus"])
def test_replacement_after_restart_on_real_bus(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, restart: str
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    with _bus() as first_bus:
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", first_bus)
        with _service(first_bus) as replacements:
            notification.send("one")
            notification.send("two")
            assert replacements == [0, 7]
        if restart == "service":
            with _service(first_bus) as replacements:
                notification.send("after service restart")
                notification.send("same service")
                assert replacements == [0, 7]
    if restart == "bus":
        # A new bus can assign the same unique owner name as the previous bus.
        # The saved bus id must prevent reuse despite that name collision.
        with _bus() as second_bus:
            monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", second_bus)
            with _service(second_bus) as replacements:
                notification.send("after bus restart")
                notification.send("same bus")
                assert replacements == [0, 7]
