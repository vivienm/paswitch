"""A synchronous Jeepney connection with a deadline, including Hello."""

from __future__ import annotations

import socket
import time

from jeepney import Message
from jeepney.bus import get_bus
from jeepney.io.blocking import DBusConnection, prep_socket


class DeadlineConnection(DBusConnection):
    """Bound sends and replies, including the Hello sent by the constructor."""

    def __init__(self, sock: socket.socket, deadline: float) -> None:
        self.deadline = deadline
        try:
            super().__init__(sock)
        except BaseException:
            # Jeepney has already registered the socket before sending Hello.
            self.close()
            raise

    def send_and_get_reply(
        self, message: Message, *, timeout: float | None = None
    ) -> Message:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("notification deadline expired")
        if timeout is not None:
            remaining = min(remaining, timeout)
        # Jeepney's reply timeout only bounds receive; also bound sendall.
        self.sock.settimeout(remaining)
        return super().send_and_get_reply(message, timeout=remaining)


def open_dbus_connection(
    bus: str = "SESSION", *, timeout: float = 3.0
) -> DeadlineConnection:
    """Authenticate and register within the same budget as subsequent calls."""
    deadline = time.monotonic() + timeout
    sock = prep_socket(get_bus(bus), timeout=timeout)
    try:
        return DeadlineConnection(sock, deadline)
    except BaseException:
        sock.close()
        raise
