# Working in the monorepo

This repository contains several applications, shared packages, and supporting tools. Keeping
them together lets a single change update both a shared contract and every consumer that relies on
it. The repository is still divided into projects so that an unrelated change does not need to
build, test, or eventually deploy everything.

Moon describes those project boundaries and the relationships between them. It provides one
consistent way to run established project tasks, works out which projects are affected by a
change, orders dependent work, and caches safe results. It does not replace the native build and
package tools used by each language.

## Which tool should I use?

| Tool  | Responsibility                                                       | Typical use                                                                    |
| ----- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Moon  | Repository-wide project graph and repeatable tasks                   | Run checks or tests, run a service or job locally, start local services        |
| `uv`  | Python environments, dependencies, workspace packages, and `uv.lock` | Add a Python dependency, sync the environment, or run an ad hoc Python command |
| Cargo | Rust dependencies, compilation, and tests for the Rust projects      | Add a crate or run a crate-specific Cargo command                              |

Use Moon when the operation is a named repository task or spans projects. Use `uv` or Cargo when
managing dependencies or doing language-specific investigation. Moon tasks call those native tools
underneath, so there is only one dependency definition and one lockfile per ecosystem.

## Install Moon

Moon is a local CLI. Its version is pinned in `.prototools`, but that file does not install either
Moon or its version manager automatically.

### One-time machine setup

Install [proto](https://moonrepo.dev/docs/proto/install) once on your machine. For Bash or Zsh:

```bash
bash <(curl -fsSL https://moonrepo.dev/install/proto.sh)
```

For Fish:

```fish
bash (curl -fsSL https://moonrepo.dev/install/proto.sh | psub)
```

Follow the installer's prompt to add `~/.proto/bin` to your `PATH`, then restart your shell. You do
not install Moon through Homebrew. Proto requires Git and common archive utilities; see the proto
installation documentation if any of those prerequisites are missing.

### Repository setup

After cloning the repository, run:

```bash
proto install
moon --version
```

`proto install` reads `.prototools` and installs the repository's pinned Moon version without
changing the version used by other repositories. A developer who does not run Moon commands does
not need the CLI, but commands such as `moon run merino:test` and the pre-commit mypy hook require it.

If `proto install` fails with `Failed to load plugin from ghcr.io/moonrepo`, your proto is older than
0.65.3. Upgrade it with `PROTO_PLUGINS_USE_URL_DIST=true proto upgrade`, then try again. The
`moonrepo` organization is now `titon`, and GitHub does not redirect the old container images. For the
same reason, `.moon/toolchains.yml` sets the URL of the Rust plugin.

Python quality and test tasks depend on one repository-level install task. That task runs `uv sync --frozen`
once before Moon starts parallel work. The project tasks then invoke `uv run --frozen --no-sync`,
so they never compete to update the shared virtual environment.

Mypy uses `.mypy_cache/<project>` so parallel type checks do not share a cache database.
Python 3.14 is selected by the committed `.python-version` and constrained in the Python manifests.

## Projects and dependencies

| Project         | Directory                | Depends on                              |
| --------------- | ------------------------ | --------------------------------------- |
| `workspace`     | Repository root          | None                                    |
| `merino`        | `apps/merino`            | `merino-common`, `merino-ext`           |
| `fleece`        | `apps/fleece`            | `merino-common`                         |
| `hook-eye`      | `apps/hook-eye`          | `merino-common`                         |
| `merino-common` | `packages/merino-common` | None                                    |
| `merino-ext`    | `packages/merino-ext`    | None                                    |
| `load-tests`    | `tools/load-tests`       | `merino`, `merino-common`, `merino-ext` |
| `docs`          | `docs`                   | None                                    |

The load-test dependency is intentional: its Locust code imports Merino and common internals.
Fleece and Merino do not depend on each other merely because they communicate at runtime.
Hook-eye is an independent monitoring service used for observabiltiy tasks that can't be fulfilled by app metrics or otel receivers.
`merino-ext` is a Rust crate that `uv sync` compiles into the Python module `moz_merino_ext`; see
[merino-ext: Rust extensions for Merino](./merino-ext.md).

Inspect a project or the complete graph with:

```bash
moon project merino
moon project-graph
```

## Run tasks

Run a task for one project:

```bash
moon run merino:test
moon run fleece:typecheck
moon run load-tests:validate
```

Run a task in every project that defines it:

```bash
moon run :test
```

Run all linting, formatting checks, security checks, and type checking:

```bash
moon run ':#quality'
```

### OpenAPI schema

Every Merino runtime mode serves the same API docs (`/docs`, `/redoc`, `/openapi.json`) from a
committed schema, `apps/merino/merino/data/openapi.json`. The schema is generated from the `ALL`
runtime mode, so it covers every endpoint. After changing an endpoint, its parameters, its response
models, or its tags, regenerate the schema and commit the result:

```bash
moon run merino:openapi-export
```

`merino:openapi-check` runs with `:#quality` and in CI. It fails with "OpenAPI schema is out of
date" when the committed file no longer matches the code; run the export task to fix it. Both
tasks run `apps/merino/dev/export_openapi.py`. `apps/merino/dev/` holds Merino's development
scripts, which are not part of the `merino` package.

From anywhere inside a project, `~` means the closest project:

```bash
moon run '~:test'
```

Arguments after `--` are forwarded to the underlying command. For example:

```bash
moon run merino:unit-test -- -k query_normalization
```

Pass pytest arguments to `unit-test` or `integration-test`. `test` only groups them, so arguments
given to it reach no test runner.

Moon runs tasks from the workspace root because parts of the current Python runtime and test suite
resolve files relative to that directory. Project inputs still define the boundary used for
caching and affected-project decisions.

## Local development tasks

These tasks start servers, services or one-off commands on your machine. They don't cache and
don't run in CI. Variables set in your shell reach the process
(`MERINO_ENV=production moon run merino:dev`), and arguments after `--` are appended to the
command.

| Task                                   | Runs                                                                        |
| -------------------------------------- | --------------------------------------------------------------------------- |
| `workspace:services-up`                | `dev/docker-compose.yaml` in the background (`-- fake-gcs` for one service) |
| `workspace:services-up-ccr`            | The same, plus the Elasticsearch CCR follower                               |
| `workspace:services-down`              | Stops them; `-- -v` also deletes their data                                 |
| `merino:dev`, `merino:start`           | Merino with and without reload                                              |
| `merino:dev-otel`                      | Merino with OpenTelemetry auto-instrumentation                              |
| `merino:profile`                       | Merino under the Scalene profiler                                           |
| `fleece:dev`, `fleece:dev-otel`        | Fleece                                                                      |
| `fleece:worker`, `fleece:worker-otel`  | The Fleece sanitize worker, against the Pub/Sub emulator                    |
| `hook-eye:dev`, `hook-eye:dev-otel`    | Hook-eye, against the CCR follower                                          |
| `merino:jobs`                          | `merino-jobs`, e.g. `-- wikipedia-indexer index`                            |
| `merino:nav-suggestions`               | The navigational suggestions job against fake-GCS                           |
| `merino:health-check`                  | Test queries against a deployment: `-- prod` or `-- staging`                |
| `load-tests:start`, `load-tests:clean` | Locust against stage, and its cleanup                                       |
| `docs:serve`, `docs:install-tools`     | mdBook with live reload, and the mdBook tools at CI's versions              |
| `:format`                              | Ruff fixes and formatting, rustfmt for Rust projects                        |

## Project-scoped tests and coverage

`moon run :test` runs every test suite for Merino, Fleece, Hook-eye, and Merino Common. Each project's `test`
task runs no command itself; it depends on the project's `unit-test` and `integration-test`. Use
`moon run :unit-test` for unit suites only. `merino:test` also depends on `merino:coverage`, so it
ends with the combined Merino coverage report and enforces the 95% gate.

Both suite tasks are defined in `.moon/tasks/python.yml`; projects add their test path and
`--cov=<package>`. Fleece, Hook-eye, and Merino Common exclude the inherited
`integration-test` because they have no integration suite; Moon drops the excluded task from their
`test` dependencies. To add one, remove the exclusion and add the task's `args` to the project's
`moon.yml`.

Each unit suite runs in a separate process, measures its own Python package and writes these files under
`workspace/test-results/moon/<project>/`:

| File                  | Contents                                          |
| --------------------- | ------------------------------------------------- |
| `.coverage.unit`      | Raw branch coverage data                          |
| `unit__coverage.json` | Coverage report for the project's package         |
| `unit__results.xml`   | JUnit results, with the project in the suite name |

Moon declares all three files as
outputs, so a cache hit restores the reports as well as the successful task result. Generated
reports and tool caches are ignored by Git. Keep hidden `.coverage*` files when uploading artifacts.

Run Merino's integration suite with Docker running:

```bash
moon run merino:integration-test
```

Its `build-test-image` dependency builds `merino-elasticsearch:local` from the committed Dockerfile,
including the ICU plugin. Testcontainers starts the other required services. The image build
bypasses Moon's result cache because the image lives in Docker. The integration tests are cached:
their inputs include the Dockerfile and `ES_IMAGE`, so changing either reruns them. Other images
are pinned in the test code (Redis matches production's 7.2). Use
`moon run merino:integration-test --force` to rerun regardless of the cache.
The suite produces `.coverage.integration`, `integration__coverage.json`, and
`integration__results.xml` in the Merino report directory.

`merino:test` already checks combined Merino coverage. To check it alone, or include the
changed-line check:

```bash
moon run merino:coverage
moon run merino:diff-coverage
```

Both commands depend on the complete Merino unit and integration suites. The combine step uses
their exact data files, retains the originals for artifact upload/cache reuse, and writes
`.coverage`, `combined__coverage.json`, and `coverage.xml`. It fails if an input is missing; it does
not scan for and accidentally combine other projects' reports or old Make results.

The minimus are: **95% combined Merino coverage** and **95% coverage of changed
Merino lines** against `origin/main`. A partial unit or integration suite has no separate minimum.

For all suites plus both coverage checks:

```bash
moon run :test merino:diff-coverage
```

Use affected selection for quick feedback, for example:

```bash
moon run :unit-test --affected --base origin/main
```

A Fleece source change selects Fleece; a common-library change selects every Python unit suite.
Root Python configuration and lockfile changes also select all of them. Documentation changes do not
select Python tests.

Coverage gates must run **without pytest filters** so they check complete suites. Affected
selection is fine: it selects whole projects, so an affected Merino runs its complete unit and
integration suites. CI runs `merino:diff-coverage` in the same `moon ci` call as `:test`, so the
suites run once and the gates run whenever Merino is affected. CI renames the reports to the ETE
metrics naming convention before uploading them from `main`.

For a filtered investigation, use `moon run merino:unit-test -- -k query_normalization`. Its
reports describe only that selection. Run the unfiltered task again before using its reports for
coverage decisions; Moon uses different cache entries for different arguments.

## Python dependency changes

Continue using `uv`; Moon does not edit Python manifests or the lockfile:

```bash
uv add --package merino <dependency>
uv remove --package merino <dependency>
uv lock
uv sync --all-groups --all-packages
```

The root `uv.lock` is shared by all Python projects. A lockfile or root Python configuration change
therefore affects every Python project by design.

## Docker builds

Each deployable project owns a `docker-build` task. With Docker running, build one image or all
images from the repository root:

```bash
moon run merino:docker-build      # app:build
moon run fleece:docker-build      # app-fleece:build
moon run hook-eye:docker-build    # app-hook-eye:build
moon run load-tests:docker-build  # merino-locust:build
moon run :docker-build
```

These tasks install dependencies inside Docker and do not sync the host Python environment.
Moon caching is disabled for image builds because a Moon cache hit cannot restore an image into
the Docker daemon. Docker still reuses its own cached layers.

PR and main CI use Moon's Docker task inputs to select images:

| Changed files                                                          | Images built                         |
| ---------------------------------------------------------------------- | ------------------------------------ |
| Fleece code                                                            | Fleece                               |
| Hook-eye code                                                          | Hook-eye                             |
| Merino code                                                            | Merino and Locust                    |
| merino-ext crate                                                       | Merino and Locust                    |
| Embroidery code                                                        | Embroidery                           |
| Load-test code                                                         | Locust                               |
| Merino common package                                                  | Merino, Fleece, Hook-eye, and Locust |
| Python workspace manifests, `uv.lock`, or CI image build configuration | Merino, Fleece, Hook-eye, and Locust |
| Unrelated `.github/` files                                             | None                                 |
| Documentation only                                                     | None                                 |

Service Dockerfiles copy their own project, shared code, and required runtime files. They also
copy every Python workspace manifest so `uv` can resolve the workspace without including unrelated
application code. Locust includes Merino because its tests import Merino internals.

For PRs, selection compares the checked-out merge commit with the PR base. For pushes, it compares
the previous tip with the new tip. Manually running `main-workflow` builds all images, which can
recover a failed release or refresh external base images.

Pull requests run **Checks and tests** and **Image builds** in parallel. The first job runs quality
checks, tests, coverage gates, load-test validation, and the documentation build. The second job
builds affected images. On `main`, one Moon graph runs all of those tasks and must pass before
image publication.

The run summary lists the checks-and-tests tasks with their status and duration. Expand either
job for task logs. The `moon-reports` artifact includes the task report and test results. On pull
requests, the `moon-image-report` artifact includes the report for affected image builds.
