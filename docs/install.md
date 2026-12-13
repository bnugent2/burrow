# Install and update

<p class="burrow-preview-note" data-pages-url="@PAGES_URL@" data-package-index="@PYPI_INDEX@">
  <strong>Preview only.</strong> Use the published Transmax docs for runnable install commands.
</p>

Connect to the corporate network or VPN so your terminal can reach GitLab Pages and Artifactory. The scripts install Burrow as a per-user uv tool and offer to install uv if it is missing. Burrow supports Python 3.15.

## Windows

Run in PowerShell 5.1 or later.

```powershell
@WINDOWS_INSTALL_COMMAND@
```

To pass options, invoke the hosted script as a script block.

```powershell
& ([scriptblock]::Create((Invoke-RestMethod '@PAGES_URL@/install/Install-Burrow.ps1'))) -Yes -InstallUv
```

Open **Burrow** from Start, or run `burrow` in a new terminal. [Download the PowerShell installer](install/Install-Burrow.ps1){ download="Install-Burrow.ps1" }

## macOS and Linux

```bash
@UNIX_INSTALL_COMMAND@
```

For an unattended run, add `--yes --install-uv`.

```bash
curl -fsSL --proto '=https' --proto-redir '=https' '@PAGES_URL@/install/install-burrow.sh' | bash -s -- --yes --install-uv
```

Open Burrow from your application menu or run `burrow`. [Download the Bash installer](install/install-burrow.sh){ download="install-burrow.sh" }

## Install with uv directly

```bash
uv tool install --python 3.15 --system-certs --default-index 'burrow=@PYPI_INDEX@' burrow
```

If a new terminal cannot find `burrow`, run `uv tool update-shell` and reopen the terminal.

For optional features, include the relevant extras in the package name. For example, use the following command for Protobuf decoding and Zstandard decompression.

```bash
uv tool install --python 3.15 --system-certs --default-index 'burrow=@PYPI_INDEX@' 'burrow[proto,zstd]'
```

Use `desktop` for native desktop notifications or `s3` for S3-backed shared catalogs. When reinstalling an existing tool, include every extra you want to keep.

## Check for updates or uninstall

Burrow checks for compatible stable updates from the Artifactory index. Check manually with `burrow --check-updates`. Close Burrow before upgrading.

```bash
uv tool upgrade burrow
```

Run the original hosted command again to open the installer's update, repair, and uninstall menu. You can also pass `-Uninstall` to the Windows script block or `--uninstall` after `bash -s --` on macOS or Linux.

If a command returns a sign-in page instead of the installer, verify that you are using the GitLab **Pages** URL and that anonymous Pages access is enabled. If Artifactory is unreachable, check your corporate DNS or VPN and system certificate trust.

[Continue to first-run setup](getting-started.md){ .md-button .md-button--primary }
