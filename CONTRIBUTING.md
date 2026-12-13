# Contributing to Burrow

Burrow requires Python 3.15, the only version CI tests. Install [mise](https://mise.jdx.dev/), review and trust `mise.toml`, then run:

```sh
mise trust
mise install
mise exec -- just setup
```

Activate mise in your shell or prefix recipe commands with `mise exec --`. Use the same toolchain in a Dev Container or native terminal.

| Task | Command |
| --- | --- |
| Inspect the installed tools | `just doctor` |
| Start the offline demo | `just run --demo` |
| Open the topology simulator | `just topology-demo cycle` |
| Benchmark topology at 120 × 40 | `just topology-bench` or `just profile-topology` |
| Record a topology demo | `just demo-topology` (Unix or WSL) |
| Generate demo traffic against Compose | `just services-up`, then `just demo-traffic` |
| Start Textual developer mode | `just dev` |
| Run the fast test suite (unit, dialogs, snapshots) | `just test-fast` |
| Run full-app end-to-end workflow tests | `just test-e2e` |
| Run a focused test | `just test tests/interaction/test_setup.py` |
| Run all supported Python versions | `just test-all` |
| Run lint and formatting checks | `just lint`, `just format-check` |
| Run Ty | `just typecheck` |
| Run the local check suite | `just check` |
| Review and regenerate visual snapshots | `just snapshots-update` |
| Build the docs or open live preview | `just docs-build` or `just docs` |
| Validate the GitLab project’s pipeline | `just lint-ci` |
| Run a supported job locally | `just ci-local JOB` |
| Build and smoke test distribution | `just package`, `just smoke` |

Run `uv run textual console` in a second integrated terminal for developer output. Regenerate the README screenshot with `just demo`.

## GitLab Pages branch preview

To preview the docs from a non-default branch, open **CI/CD → Pipelines → New pipeline**, select
the branch, set **Publish docs for this non-default branch** to `true`, and run the pipeline. The
`docs-pages-preview` job publishes under a branch-specific `preview-<branch-slug>` path and expires
after one week. The input defaults to `false`, so ordinary branch and merge request pipelines do not
publish Pages; the default-branch deployment remains at its existing URL.

This requires GitLab 17.11 or later and an instance/tier that supports Pages parallel deployments.
The preview is also skipped when `BURROW_PAGES_ENABLED=0`.

## Live RabbitMQ tests

```sh
just services-up
just test-integration
just services-down
```

The local suite excludes the integration marker by default. The integration command starts Compose if no broker was supplied and the local port is closed. Use `BROKER_URL` and `BURROW_TEST_MANAGEMENT_URL` to select an isolated broker. CI fails when its configured service is unreachable. Use `just services-logs` for broker startup errors.

Use explicit terminal sizes for Pilot tests. Wait for the UI to settle before clicking or asserting. Review snapshot diffs before regenerating them. Run `just test-cov` for the coverage report. GitLab merge requests check changed-line coverage using their merge base.

## Dev Container

Open in a Dev Containers client and run the TUI in the integrated terminal. The container uses its own virtual environment, a reusable uv cache volume, and forwards port 8000. The Docker-outside-of-Docker feature connects the container to the host daemon. Use it with a trusted workspace and Docker context.

For the optional companion broker, run `just dev-broker` on the Docker host after opening the Dev Container. It joins the workspace network, enables Management and Streams, and keeps data in a named volume. Run `just dev-broker-stop` on the host to stop it.

| Burrow setting | Companion service |
| --- | --- |
| Management URL | `http://rabbitmq:15672` |
| AMQP URL | `amqp://rabbitmq:5672/` |
| Username | `burrow-dev` |
| Password | `burrow-dev-local` |
| Native Stream endpoint | `rabbitmq:5552` |

For integration tests inside the Dev Container, start the companion and point `BROKER_URL` at `amqp://burrow-dev:burrow-dev-local@rabbitmq:5672/`. Set `BURROW_TEST_MANAGEMENT_URL` to `http://rabbitmq:15672`. Use a distinct `COMPOSE_PROJECT_NAME` in your editor and host shell when opening multiple checkouts.

## Merge requests

Use Conventional Commit subjects such as `fix(stream): stop after disconnect`. Prefer reviewable changes, describe how you verified the affected workflow, and attach redacted screenshots or snapshot diffs when useful. Keep credentials, internal payloads, and deployment tokens out of commits and issue attachments.

Project maintainers should enable **Pipelines must succeed**, protect the default branch and `v*` tags, require [CODEOWNERS](.gitlab/CODEOWNERS) approval where supported, and use squash with a Conventional Commit title. Choose merge trains if your instance supports them or require fast-forward merges. See [RELEASING.md](RELEASING.md) for protected variables and instance settings.
