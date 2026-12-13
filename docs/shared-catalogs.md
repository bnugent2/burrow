# Share message catalogs

Open **Publish → Shared catalogs** to subscribe to a team's catalog. Synced entries are read-only. Use **Preview** to inspect a masked payload, or **Copy to local** to edit a draft in the usual composer. Copying an entry never sends a message.

## Add a source and review updates

| Source | Catalog URL | Credentials |
| --- | --- | --- |
| Git over SSH | `ssh://git@example.com/team/fixtures.git` | OpenSSH configuration, agent, and known hosts |
| Git over HTTPS | `https://example.com/team/fixtures.git` | System Git credential helper |
| HTTPS or Artifactory | HTTPS directory containing `catalog-index.json` | System CA trust and optional netrc credentials |
| S3 or compatible storage | `s3://bucket/catalog-prefix` | Standard AWS credential chain and optional HTTPS endpoint |

For S3, install the [optional `s3` extra](install.md#install-with-uv-directly) and set up your AWS profile before opening Burrow. For S3-compatible services, set the endpoint to the service's HTTPS base URL and use a trusted CA. For Artifactory, use the base URL of a generic repository. Netrc entries can use a username and an Artifactory access token. [JFrog generic repositories](https://docs.jfrog.com/artifactory/docs/generic-files)

1. Choose **Add source**. Enter an alias and URL without embedded secrets. For Git, select the team's release branch.
2. Choose **Review sync**. The diff shows added, removed, and changed entry titles and IDs. Confirm to activate the release. An interrupted or rejected sync leaves the current cache available.
3. Leave the version blank to retain the source's current tracking setting. Enter a version to pin it, or enter `latest` to return to following the newest release.
4. Choose **Rollback** to preview and pin the previous cached release. Enter a version to choose a specific cached release. Each source retains up to eight recently applied releases for offline use.

<details class="burrow-walkthrough">
  <summary>Watch a catalog sync</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/shared-catalog-sync.webp">
      <img src="assets/walkthroughs/shared-catalog-sync.gif" alt="The shared catalog workbench reviews a release diff, applies it, and copies a shared entry into the local catalog." width="1152" height="773" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">This recording uses a sample catalog. <a href="assets/walkthroughs/shared-catalog-sync.gif">Open full-size GIF</a></p>
  </div>
</details>

Startup checking is enabled per source by default. It checks for updates in the background after the first sync and leaves active content unchanged. Use **Startup check** to toggle it for the selected source. Remove a source to clear its local cache. The cache sits beside your settings as `settings.remote-catalogs.sqlite3` and contains the downloaded payloads.

From a terminal, run these commands to add a source, review it, and manage versions.

```sh
burrow catalog add team git ssh://git@example.com/team/fixtures.git --branch main
burrow catalog list
burrow catalog check team
burrow catalog sync team --dry-run
burrow catalog sync team --version 1.2.0
burrow catalog versions team
burrow catalog rollback team
burrow catalog sync team --version latest
burrow catalog entries --source team
burrow catalog copy team order-created
burrow catalog startup team off
burrow catalog remove team
```

Put `--config PATH` before the subcommand to use another workspace. For unattended workflows, `--confirm` explicitly accepts the reviewed change. Use `--dry-run` to print the diff without applying it.

## Publish a release

Save or copy drafts to the local catalog, then choose a source and **Release**. Pick the entries to include, set the release notes and minimum Burrow version, and choose a major, minor, or patch bump. For a new catalog, enter its permanent lowercase ID. Release reviews show changed entries and flag likely secrets and unmasked sensitive fields. Resolve the warnings or explicitly confirm after reviewing them. A release contains the complete set of selected entries. Entries omitted from the selection appear as removals in the diff.

- **Git** pushes a new branch for a merge request by default. Create the release branch on the server before publishing the first review branch. Once merged, sync the catalog and choose **Tag**, or run `burrow catalog tag team 1.2.0`. Direct Git releases require both a source configured to allow direct pushes and an explicit choice at release time. They push the branch and tag atomically. [Git push](https://git-scm.com/docs/git-push)
- **S3** writes an immutable version object, then updates the index with a conditional write. On conflict, review the latest index before trying again. An uploaded version may remain unlisted if the index changed during publication. The endpoint must support conditional `PutObject` writes. [Amazon S3 conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)
- **HTTPS and Artifactory** write the versioned JSON file and index to a local output directory. Upload the versioned file first while keeping earlier releases in place. Upload the index last. Coordinate with other maintainers when the hosting service has no conditional index write.

Use the CLI to initialize a repository, validate it, and preview a release before publishing.

```sh
burrow catalog init ./fixtures --id team-fixtures
burrow catalog validate ./fixtures
burrow catalog entries
burrow catalog publish team --id team-fixtures --name 'Team fixtures' \
  --entry order-created --bump minor --notes 'Add the order example' --dry-run
burrow catalog publish team --id team-fixtures --name 'Team fixtures' \
  --entry order-created --bump minor --notes 'Add the order example'
```

CLI publication uses `--output DIRECTORY` for HTTPS or Artifactory bundles. When using `--confirm` on a release with warnings, also pass `--acknowledge-warnings` after examining them.

## Repository format

The index maps semantic versions to SHA-256 hashes. Each version is stored at `versions/VERSION.json`. A release contains its catalog ID, name, version, format version, minimum Burrow version, release notes, and the selected entries. Keep published files and their hashes immutable. Burrow verifies the declared hash and manifest before activating a release. Keep each entry's stable ID across changes so a diff can identify it.

```json
{
  "id": "team-fixtures",
  "versions": {}
}
```

Shared bundles preserve template flags. The entry's optional `masks` array adds JSON Pointer masks to workspace and message-declared rules. Copying an entry preserves these declarations for publishing, and contributing a copied entry back to the same catalog preserves its shared ID. Treat catalog text and payloads as untrusted data.

MCP agents can list sources and search and read the active cached release. MCP reads apply configured masks and shared mask declarations. Use the CLI or TUI to change subscriptions and publish.

## Validate in GitLab CI

Run the following job with Git and Burrow installed in the runner image. Merge-request pipelines compare the proposed index with the target branch and validate every referenced bundle. Set `GIT_DEPTH: "0"` if your pipeline otherwise provides a shallow checkout.

```yaml
validate-catalog:
  stage: test
  script:
    - |
      set -eu
      if [ -n "${CI_MERGE_REQUEST_TARGET_BRANCH_NAME:-}" ]; then
        git fetch origin "$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
        if git cat-file -e FETCH_HEAD:catalog-index.json 2>/dev/null; then
          previous=$(mktemp)
          trap 'rm -f "$previous"' EXIT
          git show FETCH_HEAD:catalog-index.json > "$previous"
          burrow catalog validate . --previous-index "$previous" --fail-on-warnings
          exit
        fi
      fi
      burrow catalog validate . --fail-on-warnings
```
