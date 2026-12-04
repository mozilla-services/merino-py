# Merino-py

Mozilla's suggestion service for Firefox. Privacy-preserving buffer between Firefox's address bar and third-party providers.

This project is structured as a monorepo via uv workspaces with these member packages:
- **merino**, located in @apps/merino/merino/, a FastAPI application and various jobs for Firefox Suggest and the NewTab page.
- **merino-fleece**, located in @apps/fleece/, a FastAPI application providing various supporting functionalities for **merino**.
- **merino-common**, located in @packages/merino-common/, a set of common modules shared across other member packages.
- **merino-ext**, located in @packages/merino-ext/, a Rust crate (PyO3, built by maturin during `uv sync`) that Merino imports as `moz_merino_ext`. Needs rustup. See @docs/dev/merino-ext.md.

## Commands

```bash
moon run workspace:install            # Install deps (uv sync --frozen --all-groups --all-packages)
moon run merino:dev                   # FastAPI dev server with hot-reload (merino:start without)
moon run :test merino:diff-coverage   # All tests + 95% combined and changed-line coverage
moon run :test                        # Unit + integration tests for every project (needs Docker; 95% Merino coverage enforced)
moon run :unit-test                   # Unit tests only for every project
moon run merino:unit-test -- -k kw    # Arguments after `--` go to pytest
moon run merino:integration-test      # Integration tests (needs Docker)
moon run ':#quality'                  # ruff + bandit + mypy + OpenAPI schema check
moon run merino:openapi-export        # Regenerate the committed OpenAPI schema
moon run :format                      # Apply ruff fixes and formatting (rustfmt for Rust projects)
moon run workspace:services-up        # Start local services (Redis, Elasticsearch, fake-GCS, ...)
moon run workspace:services-down      # Stop them (`-- -v` also deletes their data)
moon run merino:jobs -- --help        # Run a job, e.g. `-- wikipedia-indexer index`
moon project merino                   # List a project's tasks
```

There is no Makefile: every command is a moon task, or a plain `uv`/`cargo`/`docker` command.

Run tests without moon: `MERINO_ENV=testing uv run pytest apps/merino/tests/unit/`

## Critical Gotchas

- **MERINO_ENV=testing** must be set when running tests. Without it, development config loads and tests break. Moon test tasks set this automatically.
- **Python 3.14 only**. Pinned in `.python-version`.
- **Line length is 99**, not 88 or 120.
- **Warnings are errors** in tests (`filterwarnings = ["error"]`). Any warning from code or deps fails the test.
- **95% code coverage** required. New code without tests fails CI.
- **Docstrings required** on all public functions/classes (D212 convention). Exceptions: `__init__` and magic methods.
- **Pre-commit auto-fixes then fails**: ruff runs with `--exit-non-zero-on-fix`. Re-stage and commit again.
- **Strict mypy**: `disallow_untyped_calls`, `warn_return_any`, `warn_unused_ignores` are all enabled.
- **Async tests** need `@pytest.mark.asyncio` or they silently don't run.
- **API changes need a regenerated schema**: after changing any Merino endpoint, parameter, response model, or tag, run `moon run merino:openapi-export` and commit `apps/merino/merino/data/openapi.json`. Otherwise `merino:openapi-check` fails CI.

## Coding Conventions (deviations from defaults)

- **Type unions**: `X | None` not `Optional[X]`. `list[str]` not `List[str]`.
- **Async concurrency**: Use `apps/merino/merino/utils/task_runner.py` (custom gather with timeout), NOT raw `asyncio.gather()`.
- **Logging**: `logger = logging.getLogger(__name__)`. Use `extra={}` for structured context.
- **Error handling**: Providers catch `BackendError`, log warning, return `[]`. Never crash the request.
- **Pydantic fields**: Use `Field(description="...")`. Use `SerializeAsAny[BaseSuggestion]` for polymorphic serialization.
- **Imports**: stdlib -> third-party -> local, separated by blank lines.

## Configuration

Merino-py uses Dynaconf for configuration management. All the packages follow the same configuration convention as documented in @docs/operations/configs.md.

Configuration TOML files are stored in `{package_name}/configs/` (e.g. `apps/merino/merino/configs` or `apps/fleece/merino_fleece/configs`). Switched by `MERINO_ENV` for **merino** or `MERINO_FLEECE_ENV` for **merino-fleece** (development/testing/ci/stage/production.toml).

Env var overrides: `{PACKAGE_NAME}_{SECTION}__{KEY}=value` (double underscore for nesting).

Access in code: `from merino.configs import settings` or `from merino_fleece.configs import settings`.

No `.env` files exist. All config is TOML + env vars.

## Architecture Decision Records

The ADRs (Architecture Decision Records) for this project, located in @docs/adr/, should be referenced as the design and implementation guidance.
