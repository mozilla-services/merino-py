# Developer documentation for working on Merino

## tl;dr

Here are some useful commands when working on Merino.

### Run the main app

This project uses [uv][1] for dependency management and [Moon](./monorepo.md) to run tasks.
See [dependencies](./dependencies.md) for how to install uv on your machine.

Install all the dependencies (every Moon task that needs them runs this first):

```
$ moon run workspace:install
```

Run Merino:

```
# With hot reload
$ moon run merino:dev

# Without reload
$ moon run merino:start
```

### Checks, tests, and builds

These run through [Moon](./monorepo.md), which runs each task per project. Add
`--affected --base origin/main` to limit a run to projects changed on your branch.

```shell
# Run all linting, format, security, and type checks
$ moon run ':#quality'

# Run a single check for every project: lint, format-check, security, or typecheck
$ moon run :typecheck

# Run unit and integration tests for every project, or for one project (Merino needs Docker)
$ moon run :test
$ moon run merino:test

# Run unit tests only
$ moon run :unit-test

# Forward arguments to pytest
$ moon run merino:unit-test -- -k weather

# Run Merino integration tests (builds the Elasticsearch test image; needs Docker)
$ moon run merino:integration-test

# Run all tests and enforce the coverage gates
$ moon run :test merino:diff-coverage

# Build Docker images: merino (app:build), fleece (app-fleece:build),
# hook-eye (app-hook-eye:build), load-tests (merino-locust:build)
$ moon run merino:docker-build
```

### Pre-commit hooks

The repository uses [pre-commit](https://pre-commit.com) to run checks before each commit.
The hooks are defined in `.pre-commit-config.yaml`. Install pre-commit once, then enable
the hooks in your clone:

```shell
$ uv tool install pre-commit
$ pre-commit install
```

### Local development helpers

```shell
# List a project's tasks and their commands, or show one task's description and settings
$ moon project merino
$ moon task merino:dev

# Apply lint fixes and formatting to every project
$ moon run :format

# Start the local services (Redis, Elasticsearch, fake-GCS, ...); see dependencies.md
$ moon run workspace:services-up
$ moon run workspace:services-down

# List fixtures in use per unit or integration test
$ moon run merino:unit-test -- --fixtures-per-test
$ moon run merino:integration-test -- --fixtures-per-test

# Run the (Locust) load tests locally, then remove their containers and image
$ moon run load-tests:start
$ moon run load-tests:clean

# Build the documentation, or serve it with live reload
$ moon run docs:build
$ moon run docs:serve

# Profile Merino with Scalene
$ moon run merino:profile

# Run a Merino job, e.g. the Wikipedia indexer
$ moon run merino:jobs -- wikipedia-indexer $JOB
```

## Documentation

You can generate documentation, both code level and book level, for Merino and
all related crates by running `moon run docs:build`. You'll need [mdbook][]
and [mdbook-mermaid][], which you can install via:

```sh
moon run docs:install-tools
```

If you haven't installed Rust and Cargo, you can reference the official Rust
[document][].

[mdbook]: https://rust-lang.github.io/mdBook/
[mdbook-mermaid]: https://github.com/badboy/mdbook-mermaid
[document]: https://doc.rust-lang.org/cargo/getting-started/installation.html

## Local configuration

The default configuration of Merino is `development`, which has human-oriented
pretty-print logging and debugging enabled. For settings that you wish to change in the
development configuration, you have two options, listed below.

> For full details, make sure to check out the documentation for
> [Merino's setting system (operations/configs.md)](../operations/configs.md).

### Update the defaults

Dynaconf is used for all configuration management in Merino, where
values are specified in the `apps/merino/merino/configs/` directory in `.toml` files. Environment variables
are set for each environment as well and can be set when using the cli to launch the
Merino service.
Environment variables take precedence over the values set in the `.toml` files, so
any environment variable set will automatically override defaults. By the same token,
any config file that is pointed to will override the `apps/merino/merino/configs/default.toml` file.

If the change you want to make makes the system better for most development
tasks, consider adding it to `apps/merino/merino/configs/development.toml`, so that other developers
can take advantage of it. If you do so, you likely want to add validation to those settings
which needs to be added in `apps/merino/merino/configs/__init__.py`, where the Dynaconf instance exists along
with its validators. For examples of the various config settings, look at
`apps/merino/merino/configs/default.toml`
and `apps/merino/merino/configs/__init__.py` to see an example of the structure.

It is not advisable to put secrets in `apps/merino/merino/configs/secrets.toml`.

### Create a local override

Dynaconf will use the specified values and environment variables in the
`apps/merino/merino/configs/default.toml` file. You can change the environment you
want to use as mentioned above, but for local changes to adapt to your
machine or tastes, you can put the configuration in `apps/merino/merino/configs/development.local.toml`.
This file doesn't exist by default, so you will have to create it.
Then simply copy from the other config files and make the adjustments
that you require. These files should however not be checked into source
control and are configured to be ignored, so long as they follow the `*.local.toml`
format. Please follow this convention and take extra care to not check them in
and only use them locally.

See the [Dynaconf Documentation](https://www.dynaconf.com/) for more details.

[1]: https://docs.astral.sh/uv/
