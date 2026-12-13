# ADR 0001 · Repository toolchain and distribution

## Context

Burrow is a proprietary Transmax terminal application. It ships from corporate Artifactory, and GitLab Pages serves the documentation and installers. The project needs the same checks locally and in self-managed GitLab.

## Decision

- Python 3.15 is the only supported and tested version, enforced by `requires-python`. Python 3.15.2 is the development default.
- uv locks and installs Python dependencies. Hatchling and Hatch VCS derive distribution versions from Git tags.
- just runs repository tasks. Ruff, Ty, pytest, and prek cover routine checks. mise pins host tools. GitLab runners use pinned images.
- Zensical publishes workflow and CLI documentation. git-cliff creates changelogs and release notes from Conventional Commits.
- Artifactory remains the package publishing target. Protected GitLab tags gate manual publishing, and GitLab records the release after upload.

## Consequences

A Git tag is required to verify a final release version. Contributors can build untagged development wheels and run the packaged demo. The live integration suite requires Docker or a reachable isolated RabbitMQ instance. GitLab instance settings and protected release credentials must be configured by a maintainer.
