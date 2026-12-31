# Repository Guidelines

## Project Structure & Module Organization

Crier cross-posts Markdown content through platform APIs. Python source lives in `src/crier/`: `cli.py` provides Click commands, `mcp_server.py` exposes MCP tools, and `publishing.py` coordinates publishing. Platform adapters live in `platforms/`, front-matter parsing in `converters/`, and optional rewrite providers in `llm/`. SQLite tracking, scheduling, and campaigns have dedicated modules. Tests live in `tests/`, with shared fixtures in `tests/conftest.py`. Design notes are under `docs/`; `src/crier/SKILL.md` is packaged with the distribution.

## Build, Test, and Development Commands

Use Python 3.10 or newer in a virtual environment.

- `pip install -e ".[dev,mcp,nostr]"` — install editable source, development tools, and optional integrations needed for full testing.
- `crier --help` — inspect local CLI commands; `crier mcp` starts the MCP server.
- `pytest` — run all unit and integration tests.
- `pytest tests/test_cli.py -v` — run a focused module.
- `pytest --cov=crier --cov-report=term-missing` — inspect coverage and untested branches.
- `ruff check src/` and `ruff format --check src/` — check lint and formatting.
- `pip wheel . --no-deps -w dist/` — build a wheel using Hatchling.

## Coding Style & Naming Conventions

Use four-space indentation, Python type hints, and the configured 100-character line length. Use `snake_case` for modules/functions and `PascalCase` for classes. Prefer dataclasses and structured parsers over parallel lookup tables or regex parsing of structured data.

Implement adapters as `Platform` subclasses with capability attributes; discovery registers them automatically. Prefix shared adapter modules with `_` to exclude them from discovery. HTTP adapters should use `self.retry_request()`.

## Testing Guidelines

Name files `test_<module>.py` and functions `test_<behavior>`. Add tests for new features and regressions, including CLI/MCP integration where relevant. Mock platform requests; use `tmp_config` and `tmp_registry` fixtures to isolate credentials and SQLite state. Review missing coverage; no numeric coverage threshold is configured.

## Commit & Pull Request Guidelines

Follow history’s `feat(scope): description` and `fix(scope): description` conventions. Keep commits focused. Pull requests should explain the problem, resulting behavior, linked issues, and validation commands/results. Update documentation for user-facing changes.

## Security & Configuration

Keep credentials out of commits. Configuration and the registry default to `~/.config/crier/`; use temporary `CRIER_CONFIG` and `CRIER_DB` paths for experiments. Preserve MCP confirmation-token invariants described in `CLAUDE.md`.
