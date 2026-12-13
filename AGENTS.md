# Burrow contributor instructions

Burrow is Transmax’s internal RabbitMQ terminal workspace. Python 3.15 is the only supported version. Keep user workflows and config compatibility intact.

## Architecture

- Textual screens and widgets live in `src/burrow` with their styles in `app.tcss`. Preserve Settings as the last top-level tab and review compact layouts.
- Models, history, decoding, and Delivery Stream rules live in plain Python modules. Keep those modules independent of Textual screens.
- Keep the live topology core independent of Textual and rendering free of I/O. Drive map animation with the injected clock. Limit the topology HTTP client to its GET endpoint allowlist.
- `broker.py` talks to RabbitMQ. Kubernetes and Docker commands live in `kube.py` and `local_broker.py`. Preserve broker ownership, confirmation, and read-only checks.

## Make and check changes

- State assumptions about behaviour, resolve material ambiguities, and tie each step to a check. Keep edits scoped and preserve unrelated changes.
- Use Textual messages for cross-widget communication, workers for background operations, and threads for blocking I/O. Keep the event loop responsive.
- Use `just setup`, `just test`, `just lint`, `just typecheck`, and `just docs`. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and the integration broker.
- Drive real screens with Pilot at a fixed size. Wait for layout or actions to settle before asserting. Use the `integration` marker and `just test-integration` for live RabbitMQ tests.
- Review visual diffs, then use `just snapshots-update` to regenerate intentional snapshot changes. Use `uv lock` for dependency updates and build tool commands to regenerate published output.
- A change is ready when its affected entry points and `just check` pass, intentional snapshot changes are reviewed, and workflow docs and release notes are accounted for. Use Conventional Commit subjects and describe checks in the merge request.
- Keep secrets and broker captures private. Exercise broker mutations in demo or isolated test environments.
- Route notifications through the app's Notifier. Keep delivery backends asynchronous and exercise them through injected fakes in tests. See [Notifications](docs/notifications.md) for channel behavior and `just sounds-check`.

## Related instructions

- For releases, GitLab Pages, or installers, read [RELEASING.md](RELEASING.md).
- For diagram work, use the `transmax-drawio-design` skill and the draw.io MCP server. Keep editable `.drawio` and embedded SVG files in sync. Use Exo headings and Inter body type, and inspect the rendered SVG.
