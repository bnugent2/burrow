set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

# List repository commands.
default:
    @just --list

# Install pinned tools, Python dependencies, and Git hooks.
setup:
    mise install
    just deps
    uv run --locked prek install

deps:
    uv sync --locked --extra proto --extra zstd

doctor:
    uv run --locked python scripts/repo_tasks.py doctor

# Run the normal application from source.
run *args:
    uv run --locked burrow {{args}}

# Open Textual developer mode. Run textual console in another terminal.
dev:
    uv run --locked textual run --dev scripts.dev_app:app

# Regenerate the README's deterministic demo SVG.
demo:
    uv run --locked python scripts/record_demo.py

alias demo-record := demo

# Runs in parallel (4 workers max; the suite is CPU-bound). Pass -n0 to run serially, e.g. under a debugger.
test *args:
    uv run --locked --extra proto --extra zstd pytest -n auto --maxprocesses=4 {{args}}

# Fast branch suite: unit, standalone dialog, and snapshot tests (excludes full-app e2e and integration).
test-fast *args:
    uv run --locked --extra proto --extra zstd pytest -n auto --maxprocesses=4 -m "not integration and not e2e" {{args}}

# Full-app end-to-end Textual workflow tests.
test-e2e *args:
    uv run --locked --extra proto --extra zstd pytest -n auto --maxprocesses=4 -m "e2e" {{args}}

test-cov:
    uv run --locked --extra proto --extra zstd python scripts/repo_tasks.py coverage

test-cov-fast:
    uv run --locked --extra proto --extra zstd python scripts/repo_tasks.py coverage-fast

doctest:
    uv run --locked --extra proto --extra zstd pytest --doctest-modules src/burrow

snapshots-update:
    uv run --locked --extra proto --extra zstd pytest tests/snapshots --snapshot-update

# Regenerate the four notification sounds.
sounds:
    uv run --locked python scripts/generate_sounds.py

# Compare the bundled sounds with a fresh synthesis.
sounds-check:
    uv run --locked python scripts/generate_sounds.py --check
    uv run --locked pytest tests/unit/test_notification_assets.py

# Audition the four generated sounds in a local terminal.
sounds-preview:
    uv run --locked python scripts/preview_sounds.py

# Test the configured notification channels.
notify-test *args:
    uv run --locked burrow notify-test {{args}}

services-up:
    docker compose up -d --wait

services-down:
    docker compose down

services-logs:
    docker compose logs rabbitmq

test-integration:
    uv run --locked --extra proto --extra zstd python scripts/repo_tasks.py integration

lint:
    uv run --locked ruff check .

lint-report:
    uv run --locked ruff check . --output-format gitlab --output-file gl-code-quality-report.json

format-check:
    uv run --locked ruff format --check .

fmt:
    uv run --locked ruff format .

alias format := fmt

typecheck:
    uv run --locked ty check --error-on-warning

typecheck-report:
    uv run --locked ty check --error-on-warning --output-format gitlab > ty-code-quality-report.json

types: typecheck

quality:
    uv run --locked deptry src
    uv run --locked lint-imports

hooks:
    uv run --locked prek run --all-files

hooks-check:
    uv run --locked prek update --check --freeze

check: lint format-check typecheck quality test doctest sounds-check package-index-check docs-build

docs address="127.0.0.1:8000":
    uv run --locked python scripts/build_docs.py --serve {{address}}

docs-serve port="8000" bind="127.0.0.1":
    just docs {{bind}}:{{port}}

docs-build:
    uv run --locked python scripts/build_docs.py

docs-publish:
    uv run --locked python scripts/build_docs.py --publish

build:
    uv build --no-sources

package: build
    uv run --locked twine check --strict "dist/*"

smoke:
    uv run --locked python scripts/repo_tasks.py wheel-smoke

audit:
    uv run --locked python scripts/repo_tasks.py audit

ci-local *job:
    mise exec -- gitlab-ci-local {{job}}

lint-ci:
    mise exec -- glab ci lint .gitlab-ci.yml

release-dry-run:
    uv run --locked python scripts/release_preview.py

release-notes:
    uv run --locked python scripts/release_preview.py --notes

changelog:
    uv run --locked git-cliff --output CHANGELOG.md

sbom:
    uv export --quiet --locked --no-dev --no-emit-project --all-extras --format requirements-txt --output-file release-requirements.txt
    uv run --locked cyclonedx-py requirements release-requirements.txt --output-format JSON --output-file sbom.cdx.json

clean:
    uv run --locked python scripts/repo_tasks.py clean

dev-broker:
    docker compose -f .devcontainer/compose.yaml up -d rabbitmq

dev-broker-stop:
    docker compose -f .devcontainer/compose.yaml stop rabbitmq

ci-config:
    uv run --locked python scripts/check_ci_config.py

# Check that all projected Artifactory index definitions match pyproject.toml.
package-index-check:
    uv run --locked python scripts/package_index.py

# Project [tool.burrow].package-index from pyproject.toml to all targets.
sync-package-index:
    uv run --locked python scripts/package_index.py --sync

release-verify:
    uv run --locked python scripts/check_release.py

publish-artifactory:
    uv run --locked python scripts/publish_artifactory.py

# Compare Python signatures against a previous Git ref when needed.
compatibility ref:
    uv run --locked griffe check burrow --search src --against {{ref}}

# Open the offline topology map with an optional scenario.
topology-demo scenario="fanout":
    uv run --locked burrow topology --demo --scenario {{scenario}}

# Measure graph layout, static rebuilds and activity frames at 120×40.
topology-bench *flags:
    uv run --quiet --locked python scripts/benchmark_topology.py {{flags}}

# Profile the same topology benchmark with cProfile.
profile-topology:
    just topology-bench --profile

# Generate short-lived synthetic routes on the local Compose broker.
demo-traffic:
    uv run --locked python scripts/demo_topology_traffic.py

# Record the offline map as an asciicast with a Unix PTY.
demo-topology:
    uv run --locked python scripts/record_topology.py
