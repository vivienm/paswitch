ci: lint audit test

lint: ruff ty typos

audit: uv-audit

test: pytest

ruff: ruff-check ruff-format

ruff-check:
    uv run ruff check

ruff-format:
    uv run ruff format --check

ty:
    uv run ty check

[positional-arguments]
pytest *args:
    uv run pytest "$@"

uv-audit:
    uv audit

typos:
    uv run typos

[positional-arguments]
run *args:
    uv run -- paswitch "$@"
