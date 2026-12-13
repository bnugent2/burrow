# Stage 5: Remote catalogs and publishing

**Status** · Complete · 2026-12-13.

The TUI and `burrow catalog` manage shared sources, preview sync diffs, pin a
version, roll back offline, and copy entries into local drafts. The cache
retains up to eight applied versions per source. Startup checks look for
updates in the background. Published bundles preserve templates, stable entry
IDs, and additive mask declarations. MCP reads the active cached release.

Git supports SSH and HTTPS. It pushes a review branch by default, and approved
direct releases push the branch and tag atomically. S3 is an optional extra and
updates its index after the immutable object upload. Generic Artifactory
repositories use the HTTPS source and local bundle workflow. The guide includes
a GitLab CI example for validating hashes and release immutability.

**Verification.** `just check` passed with 306 tests. Pilot covered compact
sync review, masked preview and copy, and the release confirmation. The
workspace and dialogs were visually checked at 80×24 and 84×26. The eight
RabbitMQ integration tests passed. Loopback Git SSH, Git HTTPS, hosted HTTPS,
and an S3-compatible service verified transport behavior with synthetic
catalogs, including tagging after a merge, stale publish rejection, and
rollback. The corporate Artifactory instance was outside this verification.

See [Share message catalogs](../docs/shared-catalogs.md).

## Outcome
A team maintains shared catalogs centrally. Users add them once, get updates, and contribute changes without hand-editing internals.

## Sources
- Git over **SSH and HTTPS**. Use the system `git` and the user's SSH config, agent and credential helper.
- HTTPS file hosting (consume only).
- S3 and S3-compatible storage, using the standard AWS credential chain. Make the dependency optional.
- Never store secrets in catalog config. Never disable TLS or SSH host key checks. Never let a credential prompt hang the TUI: fail with instructions.
- Company's Jfrog Artifactory 

## Format
- Design on top of the existing versioned JSON. A catalog is a manifest (ID, name, version, format version, minimum Burrow version) plus entries, including templates and mask declarations.
- Semantic versions. Published versions are immutable; integrity is checked with hashes.

## Using remote catalogs
- Add, list, sync, remove in TUI and CLI. Entries are read-only; "copy to local" to edit.
- Manual sync, showing a diff before applying. Optional update check at startup **[default: on, never blocks startup]**.
- Follow latest or pin a version **[default: latest]**; allow rollback. Keep a cache for offline use.
- Catalog content is untrusted: validate it, prevent path traversal, never execute it, never auto-publish from it. It can add masking, not remove it.

## Publishing
- Guided flow in TUI and CLI: init, pick entries, validate, diff, choose version bump, release notes, publish.
- Warn about likely secrets or unmasked sensitive fields before publishing.
- Git **[default]**: push a new branch for review (merge request); direct push only if the source is configured for it. Never force push. Tag released versions.
- S3: upload immutable versioned objects, then update the index last; detect concurrent publishes.
- HTTPS hosting: produce a bundle and index to upload.
- Provide a CI example for GitLab that validates a catalog repository.

## Agent tools
MCP may list, search and read remote entries. It may not add sources or publish catalogs.

## Acceptance
Two clean profiles: one publishes, the other syncs, sees the diff, pins and rolls back. Test SSH and HTTPS Git, a local S3-compatible store, offline use and a publish conflict.
