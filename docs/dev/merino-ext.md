# merino-ext: Rust extensions for Merino

`packages/merino-ext` is a Rust crate that Merino imports as the Python module `moz_merino_ext`.
It holds the AMP suggestion index (`moz_merino_ext.amp.AmpIndexManager`) used by the ADM provider.
[PyO3](https://pyo3.rs) provides the bindings and [maturin](https://www.maturin.rs) packages the
crate.

## How Merino gets the module

`merino-ext` is a uv workspace member, like `merino-common`. Its `pyproject.toml` declares maturin
as the build backend, so `uv sync` compiles the crate and installs it into `.venv`:

```mermaid
flowchart LR
  sync["uv sync"] -- "cache-keys changed?" --> maturin["maturin (build backend)"]
  maturin --> cargo["cargo build --release --features python"]
  cargo --> so["python/moz_merino_ext/*.so"]
  so --> venv[".venv (editable install)"]
```

uv rebuilds the crate only when `pyproject.toml`, `Cargo.toml`, `Cargo.lock` or a file under
`src/` changes. There is no separate build step: moon's `workspace:install`, every `uv run` and the
Docker images all sync the environment first. The package isn't published to PyPI.

## Prerequisites

- [rustup](https://rustup.rs). `uv sync` needs the toolchain pinned in the root
  `rust-toolchain.toml`; rustup installs it on first use.
- Moon, as described in [Working in the monorepo](./monorepo.md).

## Change the Rust code

1. Edit the crate under `packages/merino-ext/src`.
2. Run the crate's own checks:

   ```bash
   moon run merino-ext:format-check merino-ext:lint merino-ext:unit-test merino-ext:integration-test
   ```

   - `unit-test` runs the Rust tests with cargo-nextest. The PyO3 bindings sit behind the `python`
     Cargo feature, so the tests build as plain Rust and don't link libpython.
   - `integration-test` runs the Python tests in `packages/merino-ext/tests` against the module
     that `workspace:install` compiled, the way Merino imports it.
   - `lint` runs Clippy with `--all-features`, which includes the bindings. CI sets
     `RUSTFLAGS=-D warnings`, so any warning fails the build there.

3. Run the Merino tests that use the module. A change to the crate marks Merino and the load tests
   as affected, so this selects them:

   ```bash
   moon run :test --affected --base origin/main
   ```

4. When the Python API changes, update the stubs in `python/moz_merino_ext/**/__init__.pyi`.
   mypy reads them when it type-checks Merino (`moon run merino:typecheck`).

## When a change takes effect

| Command | Uses the changed crate? |
| --- | --- |
| `uv sync`, `uv run …` | Yes: uv rebuilds first and prints `Built merino-ext` |
| moon tasks | Yes: they depend on `workspace:install`, which runs `uv sync` |
| `uv run --no-sync …` | No: it runs whatever build is installed |
| A running `uv run fastapi dev … --reload` server | No: its reloader watches Python files only. Stop and restart it |

To check by hand:

```bash
uv sync --all-groups --all-packages
uv run python -c "import moz_merino_ext.amp as amp; print(amp.AmpIndexManager)"
```

## Docker

The Merino and Locust images compile the crate during `uv sync`. Their Dockerfiles mount the
toolchain from `rust:1-slim-trixie` into that one `RUN` step, so the image doesn't contain it, and
put `packages/merino-ext/target/` on tmpfs, so Cargo's build output stays out of the layer. A cache
mount doesn't work there: BuildKit shares it between the Merino (Debian trixie) and Locust
(bookworm) builds, and Cargo reuses build scripts linked against the other image's glibc.
Fleece and Hook-eye copy only the package's `pyproject.toml`, which uv needs to resolve the
workspace.
