"""Desktop notifications through the freedesktop D-Bus notification service.

This lives outside `paswitch.audio` because sending a notification has
nothing to do with sound. Notifications are best-effort: anything that goes
wrong here (no session bus, no notification daemon, a D-Bus error) is logged
and swallowed so it never disrupts an audio switch.

We talk to `org.freedesktop.Notifications` directly over D-Bus (via `jeepney`,
a pure-Python client) rather than shelling out to `notify-send`: the `Notify`
method returns the new notification's id, and accepts a `replace_id`, both part
of the stable freedesktop spec. paswitch is a one-shot process, so to replace
the previous popup in place (instead of stacking a fresh one every time the
user taps the switch key) that id is remembered between runs under
`$XDG_RUNTIME_DIR/paswitch/`, together with the bus and service identities.
"""

from __future__ import annotations

import contextlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from jeepney import (
    DBusAddress,
    DBusErrorResponse,
    HeaderFields,
    MessageType,
    new_method_call,
)
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import DBusConnection
from jeepney.wrappers import unwrap_msg

from . import paths
from .dbus import open_dbus_connection

logger = logging.getLogger(__name__)

# Notification urgency levels defined by the freedesktop notification spec,
# mapped to the byte value the `urgency` hint expects.
Urgency = Literal["low", "normal", "critical"]
_URGENCY_VALUES: dict[Urgency, int] = {"low": 0, "normal": 1, "critical": 2}

_STATE_FILENAME = "notification-id"

# `replace_id` is marshalled as a uint32; cap the persisted id to that range.
_MAX_ID = 2**32 - 1

# One budget for authentication, Hello, and all notification requests.
_NOTIFICATION_TIMEOUT = 3.0

# The freedesktop notification service on the session bus.
_NOTIFICATIONS = DBusAddress(
    "/org/freedesktop/Notifications",
    bus_name="org.freedesktop.Notifications",
    interface="org.freedesktop.Notifications",
)


@dataclass(frozen=True)
class ServerIdentity:
    """Unique names are only unique within one bus, so remember both."""

    bus_id: str
    owner: str


def _server_identity(conn: DBusConnection) -> ServerIdentity:
    bus_id = unwrap_msg(conn.send_and_get_reply(message_bus.GetId()))[0]
    try:
        owner_reply = conn.send_and_get_reply(
            message_bus.GetNameOwner(_NOTIFICATIONS.bus_name)
        )
        owner = unwrap_msg(owner_reply)[0]
    except DBusErrorResponse as exc:
        if exc.name != "org.freedesktop.DBus.Error.NameHasNoOwner":
            raise
        # Notify normally activates an idle daemon. Resolve its unique name
        # after activation so a restart cannot redirect a cached replace_id.
        unwrap_msg(
            conn.send_and_get_reply(
                message_bus.StartServiceByName(_NOTIFICATIONS.bus_name)
            )
        )
        owner = unwrap_msg(
            conn.send_and_get_reply(message_bus.GetNameOwner(_NOTIFICATIONS.bus_name))
        )[0]
    return ServerIdentity(bus_id, owner)


def _state_path() -> Path | None:
    """Where to remember the id of the last notification, or `None`.

    `None` when no per-user runtime directory is available (no usable
    `$XDG_RUNTIME_DIR`, or its creation failed): id persistence is then
    skipped and notifications stack instead of replacing in place.
    """
    try:
        runtime = paths.runtime_dir()
    except OSError as exc:
        # `runtime_dir` may `mkdir` the leaf; a non-dir collision or an
        # unwritable runtime dir must degrade to "no persistence", never
        # propagate and disrupt an audio switch.
        logger.debug("no usable runtime dir, skipping id tracking: %s", exc)
        return None
    return runtime / _STATE_FILENAME if runtime is not None else None


def _read_last_id(path: Path, server: ServerIdentity) -> int:
    """Reuse an id only on the bus and service instance that allocated it."""
    try:
        state = json.loads(path.read_text(encoding="ascii"))
    except (OSError, ValueError):
        return 0
    # Legacy files contained only an integer and cannot establish ownership.
    if not isinstance(state, dict):
        return 0
    if state.get("bus_id") != server.bus_id or state.get("owner") != server.owner:
        return 0
    value = state.get("id")
    return value if type(value) is int and 0 < value <= _MAX_ID else 0


def _write_last_id(path: Path, notification_id: int, server: ServerIdentity) -> None:
    try:
        path.write_text(
            json.dumps(
                {
                    "bus_id": server.bus_id,
                    "owner": server.owner,
                    "id": notification_id,
                }
            ),
            encoding="ascii",
        )
    except OSError as exc:
        logger.debug("could not persist notification id: %s", exc)


def send(
    summary: str,
    *,
    body: str | None = None,
    urgency: Urgency = "normal",
    expire_ms: int = 2000,
    replace: bool = True,
    transient: bool = True,
) -> None:
    """Send a desktop notification over D-Bus.

    When `replace` is true, reuse the id of the previous notification so the
    new one overwrites it in place rather than stacking another popup. Silently
    does nothing when no notification service can be reached, keeping the tool
    usable headless.

    `transient` controls the freedesktop `transient` hint: transient
    notifications bypass the persistent log (right for routine switches), while
    non-transient ones survive there so an error is not lost when it expires.
    """
    # Reuse the previous notification's id so the new one overwrites it in place
    # rather than stacking another popup. Skipped when `replace` is false or
    # there is no runtime dir to persist the id in (notifications then just
    # stack, which is the graceful degradation we want over a /tmp state file).
    # `_state_path` is resolved once and threaded to the read/write helpers so
    # we don't repeat the env lookup + stat + mkdir several times per call.
    state_path = _state_path() if replace else None

    hints: dict[str, tuple[str, object]] = {
        "urgency": ("y", _URGENCY_VALUES[urgency]),
    }
    if transient:
        hints["transient"] = ("b", True)

    # Open the bus, send the call and close the connection under one best-effort
    # policy: an expected unavailability (no session bus, dead socket, a failed
    # call) is logged at debug and swallowed, while anything else is surfaced at
    # warning — but neither is ever allowed to disrupt an audio switch.
    conn = None
    server = None
    try:
        conn = open_dbus_connection(bus="SESSION", timeout=_NOTIFICATION_TIMEOUT)
        destination = _NOTIFICATIONS
        replace_id = 0
        if state_path is not None:
            server = _server_identity(conn)
            replace_id = _read_last_id(state_path, server)
            # Address this exact instance, not the replaceable well-known name.
            destination = DBusAddress(
                _NOTIFICATIONS.object_path,
                bus_name=server.owner,
                interface=_NOTIFICATIONS.interface,
            )
        call = new_method_call(
            destination,
            "Notify",
            "susssasa{sv}i",
            ("paswitch", replace_id, "", summary, body or "", [], hints, expire_ms),
        )
        reply = conn.send_and_get_reply(call)
    except (OSError, KeyError, DBusErrorResponse) as exc:
        # KeyError if DBUS_SESSION_BUS_ADDRESS is unset, OSError if the socket
        # is gone or the handshake/reply times out (TimeoutError is an OSError)
        # — e.g. running headless. Identity/activation calls can also raise a
        # D-Bus error when no notification service is available. Skip silently.
        logger.debug("no session bus, skipping notification: %s", exc)
        return
    except Exception as exc:  # noqa: BLE001
        # Unexpected (bus refused the handshake, unsupported transport, a
        # marshalling bug, …). Likely points at a real problem rather than a
        # missing daemon, so surface it — but still skip.
        logger.warning("unexpected error sending notification: %s", exc)
        return
    finally:
        if conn is not None:
            # Closing a connection left in a degraded state (failed handshake,
            # timed-out reply) can itself raise; suppress so it never escapes
            # the finally and disrupts an audio switch.
            with contextlib.suppress(Exception):
                conn.close()

    if reply.header.message_type == MessageType.error:
        # No notification daemon registered on the bus, or it refused the call.
        # The error name (e.g. org.freedesktop.DBus.Error.ServiceUnknown)
        # travels in the header; the body holds the daemon's textual detail.
        error_name = reply.header.fields.get(HeaderFields.error_name, "?")
        detail = reply.body[0] if reply.body else ""
        logger.debug("notification service error %s: %s", error_name, detail)
        return
    # A conformant Notify reply carries the new id as a single uint32; guard the
    # body shape so a misbehaving daemon can't turn the unpack into a raise.
    if (
        state_path is not None
        and server is not None
        and reply.header.fields.get(HeaderFields.sender) == server.owner
        and len(reply.body) == 1
        and type(reply.body[0]) is int
        and 0 < reply.body[0] <= _MAX_ID
    ):
        _write_last_id(state_path, reply.body[0], server)
