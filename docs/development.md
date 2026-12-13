# Development

Use Python 3.15.2 and the tool versions in `mise.toml`. See the repository's **CONTRIBUTING.md** for the Dev Container and setup steps.

| Task | Command |
| --- | --- |
| Install tools and hooks | `just setup` |
| Verify the toolchain | `just doctor` |
| Open the offline demo | `just run --demo` |
| Open Textual development mode | `just dev` |
| Run local checks | `just check` |
| Review snapshot changes | `just snapshots-update` |
| Start the RabbitMQ integration service | `just services-up` |
| Run live integration tests | `just test-integration` |
| Serve docs with live reload | `just docs` |
| Build the docs with strict validation | `just docs-build` |

Run the TUI in an integrated terminal. For Textual debug output, run `uv run textual console` in a second terminal. Check layouts at both the default and compact terminal sizes. For documentation examples and recordings, use Demo mode or a broker reserved for tests.

To run against a separate test broker, provide `BROKER_URL` and `BURROW_TEST_MANAGEMENT_URL`. Use a development broker reserved for tests.
