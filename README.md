# paswitch

A tiny CLI audio output switcher for PipeWire and PulseAudio.

## Install

```sh
uv tool install git+https://github.com/vivienm/paswitch
```

From a checkout:

```sh
uv sync
uv run paswitch --help
```

Needs `pactl` on `PATH` (shipped with `pipewire-pulse` or PulseAudio).
Desktop notifications go through the freedesktop D-Bus service; without a
notification daemon (or a session bus) they are silently skipped.

## Usage

```sh
paswitch            # list sinks (default action)
paswitch next       # cycle to the next sink — handy on a keybinding
paswitch prev       # cycle to the previous sink
paswitch set NAME   # switch to a sink (exact name or unique substring)
```

Global options go before the subcommand:

```sh
paswitch -x '*hdmi*:*digital*' next    # skip sinks matching these globs
paswitch --no-notify next              # no desktop notification
paswitch --log-level debug list        # verbose logging
```

### Canonical sink names and descriptions

Use `paswitch list` to see the names and descriptions that `set` and `--exclude`
actually match. The technical name is shown in brackets on the second line;
copy it without the brackets for an exact `paswitch set NAME` match.

paswitch runs `pactl` with `LC_ALL=C LANGUAGE=C` because even its JSON status
values (such as port availability) are translated. A plain `pactl list sinks`
in another language may therefore differ from the values paswitch uses. To
inspect the underlying canonical JSON, run:

```sh
LC_ALL=C LANGUAGE=C pactl --format=json list sinks
```

Descriptions supplied by the audio server can still be localized. paswitch
also substitutes a label when a description is missing or broken, so prefer
`paswitch list` when choosing description substrings or exclusion globs. A
translated label copied from another audio tool may not match; technical names
avoid that ambiguity.

### Rapid key presses

`next`, `prev`, and `set` share a per-user lock, held until the switch and its
notification finish. Overlapping invocations wait their turn so each one reads
the updated default. The lock lives under `$XDG_RUNTIME_DIR/paswitch/`, or
`$XDG_CACHE_HOME/paswitch/` (default `~/.cache/paswitch/`) when no runtime
directory is available. Keep these environment settings consistent between
invocations. The lock file is kept in place; the lock itself is released when
the process exits.

### Excluding sinks

`-x GLOBS` skips sinks matching a colon-separated list of case-insensitive
globs (matched against the sink name and description) when cycling. The same
format is read from the `PASWITCH_EXCLUDE` env var; `--exclude` overrides it.

Sinks whose active port is unavailable (e.g. an unplugged HDMI output) are
skipped automatically and tagged `(unavailable)`.

### Notifications

On by default (`--no-notify` or `PASWITCH_NOTIFY=0` to disable). Repeated taps
replace the previous popup in place instead of stacking when
`$XDG_RUNTIME_DIR` is available. The saved identifier is scoped to the bus and
notification service instance, so restarting either starts a fresh popup.
Communication with the notification service is limited to three seconds,
including connection setup, so a stalled bus cannot keep the switch lock held
indefinitely.

### Exit codes

- `0` — success
- `1` — nothing to switch to, or sink not found
- `2` — audio backend error (`pactl` missing or failed), or switch lock failure
- `3` — the server silently refused the switch and kept the old default
