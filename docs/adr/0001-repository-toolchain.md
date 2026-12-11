# ADR 0001 · Repository toolchain and distribution

## Context

Burrow is a proprietary Transmax terminal application. It ships from corporate Artifactory, and GitLab Pages serves the documentation and installers. The project needs the same checks locally and in self-managed GitLab.

## Decision

- Python 3.13 through 3.15 are the checked versions. Python 3.13.18 is the development default.
- uv and its lockfile own Python dependency resolution. Hatchling and Hatch VCS derive distribution versions from Git tags.
- just is the command entry point. Ruff, Ty, pytest, and prek cover routine checks. mise pins host tools. GitLab runners consume pinned image references.
- Zensical publishes workflow and CLI documentation. git-cliff creates changelogs and release notes from Conventional Commits.
- Artifactory remains the package publishing target. Protected GitLab tags gate manual publishing, and GitLab records the release after upload.

## Consequences

A Git tag is required to verify a final release version. Contributors can build untagged development wheels and run the packaged demo. The live integration suite requires Docker or a reachable isolated RabbitMQ instance. GitLab instance settings and protected release credentials must be configured by a maintainer.
