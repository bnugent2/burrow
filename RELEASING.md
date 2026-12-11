# Release checklist

- [ ] Run `just check`, `just test-all`, and `just test-integration`.
- [ ] Run `just release-dry-run` to review the next version and notes. Run `just changelog` to refresh the tracked changelog and review it before tagging.
- [ ] Create and push the protected `vMAJOR.MINOR.PATCH` tag. Hatch VCS derives the wheel and source distribution version from that tag.
- [ ] Verify the build artifacts, wheel smoke test, release notes, and CycloneDX SBOM.
- [ ] Run the manual **publish-artifactory** job. GitLab records the release after the upload succeeds.
- [ ] Install or upgrade through the corporate virtual index and check the version, update prompt, and demo.
- [ ] Open GitLab Pages and test both direct installer links from the corporate network.

## GitLab instance setup

1. In **Settings → Repository**, protect the default branch and the `v*` tag pattern. Limit tag creation to release maintainers.
2. In **Settings → CI/CD → Runners**, confirm a Linux Docker or Kubernetes executor that can pull the pinned Python and RabbitMQ images. Docker runners use the `broker` alias. If a Kubernetes runner uses a shared pod network, set `BURROW_BROKER_HOST=localhost`. Configure the internal registry or dependency proxy if external pulls are blocked.
3. In **Settings → General → Visibility**, enable Pages where available and apply your corporate access policy. Use **Everyone** only when the Pages endpoint is restricted by your corporate network and you want unauthenticated script downloads. Set `BURROW_PAGES_ENABLED=0` when the instance lacks Pages. The **docs-build** job still provides a static site artifact.
4. Review **Secure → Security configuration** and the included SAST and Secret Detection jobs. Set `BURROW_GITLAB_SCANNERS=0` if the instance cannot use those templates, and enable the advanced dependency template with `BURROW_GITLAB_ADVANCED_SCANNERS=1` after confirming tier and runner support. Allow the runner to reach PyPI’s advisory API for `pip-audit`.
5. Configure branch approval rules and merge policy from [CONTRIBUTING.md](CONTRIBUTING.md). Add pipeline and coverage badges from your project’s badge settings once the project URL is known.

Artifactory is the package distribution target. The GitLab Package and Container registries and public PyPI are outside this release workflow.

## Protected variables

| Variable | Value |
| --- | --- |
| `ARTIFACTORY_PYPI_PUBLISH_URL` | Artifactory local PyPI upload endpoint, without `/simple` |
| `ARTIFACTORY_PYPI_USERNAME` | Artifactory deploy username, or blank for an accepted JWT |
| `ARTIFACTORY_PYPI_PASSWORD` | Deploy password or token, protected and masked |
| `BURROW_DOCS_INDEX_URL` | Anonymous virtual PyPI URL ending in `/simple` |
| `BURROW_PAGES_URL` | Optional override for GitLab’s `CI_PAGES_URL` |

Scope the Artifactory deployment credentials to the protected `artifactory` environment. The docs index is embedded in the site and installers. Configure it with an endpoint that requires no embedded credentials.

Run `just lint-ci` from an authenticated clone to validate the final pipeline against the target GitLab instance. A disposable Windows runner can enable the package installer smoke job with `BURROW_WINDOWS_CI=1`.
