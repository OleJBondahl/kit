# kit's own gate. `ci` is local, no workflow.

default:
    @just --list

check:
    uv run ruff check .
    uv run ruff format --check .
    uv run ty check

fmt:
    uv run ruff format .
    uv run ruff check --fix .

test *ARGS:
    uv run pytest {{ARGS}}

ci: check
    uv run pytest --cov=kit_cli --cov-fail-under=95

# The pre-push scan (KP3): names come from ~/.config/kit/config.toml, never from this repo.
guards:
    uv run python scripts/guards.py

prepush: ci guards
