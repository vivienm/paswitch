ci: lint audit test

lint: ruff ty typos

audit: uv-audit zizmor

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

zizmor:
    uv run zizmor --offline --strict-collection --format "${ZIZMOR_FORMAT:-plain}" .

typos:
    uv run typos

[positional-arguments]
run *args:
    uv run -- paswitch "$@"
