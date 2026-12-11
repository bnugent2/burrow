#Requires -Version 5.1
<#
.SYNOPSIS
    Installs, updates, repairs or uninstalls Burrow on Windows using uv.

.DESCRIPTION
    - Offers to install uv (without winget) if it is missing.
    - Installs Burrow from your Artifactory PyPI index. The index URL is a constant
      ($BurrowIndexUrl, in the CONFIGURATION section below); users are never asked for it.
    - Creates a Start menu shortcut (and optionally a Desktop shortcut).
    - Re-running on a machine that already has Burrow shows a menu
      (update, reinstall, repair shortcut, uninstall).
    - All tool output goes to a log file; the console shows clean numbered steps.

.PARAMETER ShortcutOnly
    Only (re)create the shortcut for an existing Burrow install.

.PARAMETER Uninstall
    Remove Burrow, its shortcuts and the installer's saved settings.

.PARAMETER Yes
    Answer yes to every prompt (unattended mode).

.PARAMETER Quiet
    Suppress the title card and progress output. Errors are still shown.

.PARAMETER InstallUv
    Install uv without asking if it is missing.

.PARAMETER NoShortcut
    Do not create a Start menu shortcut.

.PARAMETER DesktopShortcut
    Also create a Desktop shortcut.

.PARAMETER Launch
    Launch Burrow when the installer finishes.

.PARAMETER UvVersion
    Pin the uv installer to a specific uv version, e.g. 0.5.0.

.PARAMETER UvInstallerUrl
    Use a mirrored uv install.ps1 (for example in Artifactory) instead of astral.sh.

.PARAMETER LogPath
    Override the log file location. Default: %LOCALAPPDATA%\Burrow\install.log

.EXAMPLE
    .\Install-Burrow.ps1

.EXAMPLE
    # Run straight from a URL (named parameters need a scriptblock)
    & ([scriptblock]::Create((irm https://example.gitlab.io/project/Install-Burrow.ps1)))

.EXAMPLE
    # Unattended
    .\Install-Burrow.ps1 -Yes -InstallUv -DesktopShortcut
#>
[CmdletBinding()]
param(
    [switch]$ShortcutOnly,
    [switch]$Uninstall,
    [switch]$Yes,
    [switch]$Quiet,
    [switch]$InstallUv,
    [switch]$NoShortcut,
    [switch]$DesktopShortcut,
    [switch]$Launch,

    [string]$UvVersion,
    [uri]$UvInstallerUrl,
    [string]$LogPath
)

$ErrorActionPreference = 'Stop'

$InstallerVersion = '1.0.0'

# ---------------------------------------------------------------------------
# CONFIGURATION - edit before publishing this script
# ---------------------------------------------------------------------------
# The Artifactory PyPI index Burrow is installed from (HTTPS, ending in /simple).
$BurrowIndexUrl = 'https://artifactory.example.com/artifactory/api/pypi/pypi-local/simple'

# Captured at script level so Exit-Script can tell a file run from a scriptblock run.
# (Calling `exit` inside a scriptblock would close the user's terminal.)
$script:IsFile = $MyInvocation.MyCommand.CommandType -eq 'ExternalScript'

$script:StepN = 0
$script:StepTotal = 0
$script:StepOpen = $false
$script:ShowSpinner = $false
$script:LastErrorLines = @()
$script:Uv = $null

try {
    $script:Interactive = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
    $script:OutputRedirected = [Console]::IsOutputRedirected
} catch {
    $script:Interactive = $false
    $script:OutputRedirected = $true
}
$script:ColorOn = (-not $script:OutputRedirected) -and (-not $env:NO_COLOR)
$script:Fancy = $script:Interactive -and (-not $script:OutputRedirected) -and (-not $Quiet)

# ----------------------------------------------------------------------------
# Output helpers
# ----------------------------------------------------------------------------

function Write-Color {
    param([string]$Text, [ConsoleColor]$Color = [ConsoleColor]::Gray, [switch]$NoNewline)
    if ($script:ColorOn) { Write-Host $Text -ForegroundColor $Color -NoNewline:$NoNewline }
    else { Write-Host $Text -NoNewline:$NoNewline }
}

# Same as Write-Color but silenced by -Quiet.
function Write-Ui {
    param([string]$Text = '', [ConsoleColor]$Color = [ConsoleColor]::Gray, [switch]$NoNewline)
    if ($Quiet) { return }
    Write-Color $Text $Color -NoNewline:$NoNewline
}

# Pixel-art logo, traced from the Burrow CLI: 57 columns x 8 pixel rows.
# . = empty, X = body (peach-to-orange gradient, top to bottom), S = dark shade.
$script:LogoRows = @(
    '...XXXXX.......XXXXX..XX..XX.XXXXX..XXXXX...XXXX..XX...XX',
    '.XXSSSSSXX.....XXSSXX.XX..XX.XXSSXX.XXSSXX.XXSSXX.XX...XX',
    'XXSXXXXXSXX....XX..XX.XX..XX.XX..XX.XX..XX.XX..XX.XX...XX',
    'XX.SSSSS.XX....XXXXXS.XX..XX.XXXXXS.XXXXXS.XX..XX.XX.X.XX',
    'XX.XXXXX.XX....XXSSXX.XX..XX.XXSXX..XXSXX..XX..XX.XXXXXXX',
    'XX.SSSSS.XX....XX..XX.XX..XX.XX.SXX.XX.SXX.XX..XX.XXXSXXX',
    'XX.XXXXX.XX....XXXXXS.SXXXXS.XX..XX.XX..XX.SXXXXS.XXS.SXX',
    'SS.SSSSS.SS....SSSSS...SSSS..SS..SS.SS..SS..SSSS..SS...SS'
)
$script:LogoGradient = @('250;199;143', '249;195;136', '249;191;129', '249;188;122',
                         '248;184;115', '248;180;108', '248;177;101')
$script:LogoShadow = '166;121;73'

function Get-LogoRgb {
    param([int]$Row, [string]$Ch)
    if ($Ch -eq 'S' -or $Row -ge 7) { return $script:LogoShadow }
    return $script:LogoGradient[$Row]
}

# Draws the logo with half-block characters (two pixel rows per text line).
# Returns $false, drawing nothing, if the console is too narrow.
function Write-Logo {
    try { if ($Host.UI.RawUI.WindowSize.Width -lt 60) { return $false } } catch { }

    $upper = [string][char]0x2580
    $lower = [string][char]0x2584
    $esc = [char]27
    $ansi = $script:ColorOn -and ($PSVersionTable.PSVersion.Major -ge 7 -or $env:WT_SESSION -or
        $env:ConEmuANSI -eq 'ON' -or $env:TERM_PROGRAM)

    for ($line = 0; $line -lt ($script:LogoRows.Count / 2); $line++) {
        $topRow = 2 * $line
        $botRow = $topRow + 1
        $t = $script:LogoRows[$topRow]
        $b = $script:LogoRows[$botRow]
        $sb = New-Object Text.StringBuilder
        [void]$sb.Append('  ')
        if (-not $ansi) { Write-Host '  ' -NoNewline }
        $state = ''

        for ($c = 0; $c -lt $t.Length; $c++) {
            $tc = [string]$t[$c]
            $bc = [string]$b[$c]
            $glyph = ' '
            $fgRow = -1; $fgCh = ''; $bgRow = -1; $bgCh = ''
            if ($tc -eq '.' -and $bc -eq '.') { }
            elseif ($tc -eq '.') { $glyph = $lower; $fgRow = $botRow; $fgCh = $bc }
            elseif ($bc -eq '.') { $glyph = $upper; $fgRow = $topRow; $fgCh = $tc }
            else { $glyph = $upper; $fgRow = $topRow; $fgCh = $tc; $bgRow = $botRow; $bgCh = $bc }

            if ($ansi) {
                if ($fgRow -ge 0) {
                    $want = "${esc}[38;2;$(Get-LogoRgb $fgRow $fgCh)m"
                    if ($bgRow -ge 0) { $want += "${esc}[48;2;$(Get-LogoRgb $bgRow $bgCh)m" }
                    else { $want += "${esc}[49m" }
                } else { $want = "${esc}[0m" }
                if ($want -ne $state) { [void]$sb.Append($want); $state = $want }
                [void]$sb.Append($glyph)
            } else {
                # 16-colour console: dark shade = DarkYellow, body = Yellow.
                $params = @{ Object = $glyph; NoNewline = $true }
                if ($script:ColorOn -and $fgRow -ge 0) {
                    $params.ForegroundColor = $(if ($fgCh -eq 'S' -or $fgRow -ge 7) { 'DarkYellow' } else { 'Yellow' })
                    if ($bgRow -ge 0) {
                        $params.BackgroundColor = $(if ($bgCh -eq 'S' -or $bgRow -ge 7) { 'DarkYellow' } else { 'Yellow' })
                    }
                } elseif (-not $script:ColorOn -and $bgRow -ge 0) {
                    $params.Object = [string][char]0x2588
                }
                Write-Host @params
            }
        }

        if ($ansi) { Write-Host ($sb.ToString() + "${esc}[0m") } else { Write-Host '' }
    }
    return $true
}

function Write-Banner {
    if ($Quiet -or $script:OutputRedirected) { return }
    Write-Host ''
    $drawn = $false
    try { $drawn = Write-Logo } catch { $drawn = $false }
    if (-not $drawn) { Write-Color '  BURROW' Yellow }
    Write-Host ''
    Write-Color '  A ' Gray -NoNewline
    Write-Color 'Transmax' Teal -NoNewline
    Write-Color ' Developer Tool' Gray
    Write-Host ''
    Write-Color '  RabbitMQ terminal workspace' Gray
    Write-Color "  Installer v$InstallerVersion" DarkGray
    Write-Host ''
}

function Write-Step {
    param([string]$Text)
    $script:StepN++
    if ($Quiet) { return }
    $script:StepOpen = $true
    $script:ShowSpinner = $script:Fancy
    Write-Color "  [$($script:StepN)/$($script:StepTotal)] " DarkGray -NoNewline
    Write-Color ($Text.PadRight(40)) White -NoNewline
}

function Write-Done {
    param([string]$Text = 'done')
    $script:ShowSpinner = $false
    if ($Quiet) { return }
    $script:StepOpen = $false
    Write-Color $Text Green
}

function Write-Log {
    param([string]$Message)
    if (-not $script:LogFile) { return }
    try {
        Add-Content -LiteralPath $script:LogFile -Encoding UTF8 -Value (
            '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
    } catch { }
}

# ----------------------------------------------------------------------------
# Prompts
# ----------------------------------------------------------------------------

function Confirm-Choice {
    param([string]$Question, [bool]$Default = $true)
    if ($Yes) { return $true }
    if (-not $script:Interactive) {
        throw "'$Question' needs an answer, but this session is not interactive. Re-run with -Yes."
    }
    $suffix = if ($Default) { '[Y/n]' } else { '[y/N]' }
    while ($true) {
        $answer = (Read-Host "  $Question $suffix").Trim()
        if (-not $answer) { return $Default }
        if ($answer -match '^(y|yes)$') { return $true }
        if ($answer -match '^(n|no)$') { return $false }
        Write-Host '  Please answer y or n.'
    }
}

function Read-ActionMenu {
    param([string]$Version)
    Write-Color "  Burrow $Version is already installed." Yellow
    Write-Host ''
    Write-Host ''
    Write-Host '    1) Update to the latest version'
    Write-Host '    2) Reinstall'
    Write-Host '    3) Repair the Start menu shortcut'
    Write-Host '    4) Uninstall'
    Write-Host '    5) Cancel'
    Write-Host ''
    while ($true) {
        $answer = (Read-Host '  Choose an option [1]').Trim()
        switch ($answer) {
            ''  { return 'Update' }
            '1' { return 'Update' }
            '2' { return 'Reinstall' }
            '3' { return 'Shortcut' }
            '4' { return 'Uninstall' }
            '5' { throw [System.OperationCanceledException]::new() }
            default { Write-Host '  Please enter a number from 1 to 5.' }
        }
    }
}

# ----------------------------------------------------------------------------
# Process helpers
# ----------------------------------------------------------------------------

function Join-Arguments {
    param([string[]]$Items)
    $quoted = foreach ($item in $Items) {
        if ($item -eq '' -or $item -match '[\s"]') { '"' + ($item -replace '"', '\"') + '"' }
        else { $item }
    }
    return ($quoted -join ' ')
}

# Runs an external program, captures its output to the log, and shows a spinner
# when inside a visible step. Returns ExitCode, Output and Error.
function Invoke-Logged {
    param(
        [Parameter(Mandatory)][string]$Exe,
        [string[]]$ArgumentList = @(),
        [switch]$AllowFail
    )

    $argString = Join-Arguments $ArgumentList
    Write-Log "> $Exe $argString"

    $outFile = [IO.Path]::GetTempFileName()
    $errFile = [IO.Path]::GetTempFileName()
    try {
        $startArgs = @{
            FilePath               = $Exe
            NoNewWindow            = $true
            PassThru               = $true
            RedirectStandardOutput = $outFile
            RedirectStandardError  = $errFile
        }
        if ($argString) { $startArgs.ArgumentList = $argString }

        $proc = Start-Process @startArgs
        $null = $proc.Handle   # keeps ExitCode readable on Windows PowerShell 5.1

        $frames = '|', '/', '-', '\'
        $i = 0
        if ($script:ShowSpinner) { Write-Host ' ' -NoNewline }
        while (-not $proc.HasExited) {
            if ($script:ShowSpinner) {
                Write-Host ("`b" + $frames[$i % 4]) -NoNewline
                $i++
            }
            Start-Sleep -Milliseconds 120
        }
        $proc.WaitForExit()
        if ($script:ShowSpinner) { Write-Host "`b" -NoNewline }

        $stdout = @(Get-Content -LiteralPath $outFile -Encoding UTF8 -ErrorAction SilentlyContinue)
        $stderr = @(Get-Content -LiteralPath $errFile -Encoding UTF8 -ErrorAction SilentlyContinue)
        foreach ($line in $stdout) { Write-Log "    $line" }
        foreach ($line in $stderr) { Write-Log "    [stderr] $line" }

        $code = $proc.ExitCode
        Write-Log "    exit code $code"

        if ($code -ne 0 -and -not $AllowFail) {
            $script:LastErrorLines = @(@($stderr) + @($stdout) | Where-Object { $_ -and $_.Trim() })
            throw "$([IO.Path]::GetFileName($Exe)) failed with exit code $code."
        }

        return [pscustomobject]@{ ExitCode = $code; Output = $stdout; Error = $stderr }
    } finally {
        Remove-Item -LiteralPath $outFile, $errFile -Force -ErrorAction SilentlyContinue
    }
}

function Exit-Script {
    param([int]$Code)
    $global:LASTEXITCODE = $Code
    if ($script:IsFile) { exit $Code }
}

# ----------------------------------------------------------------------------
# Environment, validation and checks
# ----------------------------------------------------------------------------

function Initialize-Environment {
    if ($env:OS -ne 'Windows_NT') {
        throw 'Use uv tool install on macOS and Linux. This installer targets Windows.'
    }

    # Windows PowerShell 5.1 may not negotiate TLS 1.2 by default.
    try {
        [Net.ServicePointManager]::SecurityProtocol =
            [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch { }

    $programs = [Environment]::GetFolderPath('Programs')
    $localData = [Environment]::GetFolderPath('LocalApplicationData')
    $profileDir = [Environment]::GetFolderPath('UserProfile')
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not ($programs -and $localData -and $profileDir)) {
        throw 'Windows could not locate the Start menu or user profile folders.'
    }

    $script:ProfileDir = $profileDir
    $script:LauncherDir = Join-Path $localData 'Burrow'
    $script:ShortcutPath = Join-Path $programs 'Burrow.lnk'
    $script:DesktopShortcutPath = if ($desktop) { Join-Path $desktop 'Burrow.lnk' } else { $null }
    $script:IconPath = Join-Path $script:LauncherDir 'burrow.ico'
    $script:LogFile = if ($LogPath) { $LogPath } else { Join-Path $script:LauncherDir 'install.log' }

    try {
        New-Item -ItemType Directory -Path (Split-Path -Parent $script:LogFile) -Force | Out-Null
        if ((Test-Path -LiteralPath $script:LogFile) -and
            (Get-Item -LiteralPath $script:LogFile).Length -gt 1MB) {
            Remove-Item -LiteralPath $script:LogFile -Force
        }
    } catch {
        $script:LogFile = Join-Path ([IO.Path]::GetTempPath()) 'burrow-install.log'
    }

    Write-Log ('=' * 60)
    Write-Log "Burrow installer v$InstallerVersion, PowerShell $($PSVersionTable.PSVersion), $([Environment]::OSVersion.VersionString)"
}

function Test-Elevated {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

function ConvertTo-IndexString {
    param([string]$Value)
    $parsed = $null
    $ok = [Uri]::TryCreate($Value, [UriKind]::Absolute, [ref]$parsed)
    if (-not $ok -or $parsed.Scheme -ne 'https' -or $parsed.UserInfo -or
        $parsed.Query -or $parsed.Fragment -or
        -not $parsed.AbsolutePath.TrimEnd('/').EndsWith('/simple', [StringComparison]::Ordinal)) {
        throw 'The index must be an HTTPS package index URL ending in /simple, without credentials or query strings.'
    }
    return $parsed.AbsoluteUri.TrimEnd('/')
}

function Resolve-IndexUrl {
    if ($BurrowIndexUrl -match 'example\.com') {
        throw 'The package index has not been configured. Edit $BurrowIndexUrl at the top of this script.'
    }
    return ConvertTo-IndexString $BurrowIndexUrl
}

function Test-IndexReachable {
    param([string]$Index)
    try {
        [Net.WebRequest]::DefaultWebProxy.Credentials = [Net.CredentialCache]::DefaultNetworkCredentials
    } catch { }

    try {
        $null = Invoke-WebRequest -Uri $Index -Method Head -UseBasicParsing -TimeoutSec 20
        return $true
    } catch {
        $response = $_.Exception.Response
        if ($response) {
            # Any HTTP answer (even 401 or 404) means the server is reachable.
            Write-Log "Index answered with HTTP $([int]$response.StatusCode)."
            return $true
        }
        Write-Log "Index unreachable: $($_.Exception.Message)"
        return $false
    }
}

# ----------------------------------------------------------------------------
# uv
# ----------------------------------------------------------------------------

function Find-Uv {
    $cmd = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    # The uv installer may have put it somewhere not yet on this session's PATH.
    $candidates = @()
    if ($env:UV_INSTALL_DIR) { $candidates += Join-Path $env:UV_INSTALL_DIR 'uv.exe' }
    $candidates += Join-Path $script:ProfileDir '.local\bin\uv.exe'
    $candidates += Join-Path $script:ProfileDir '.cargo\bin\uv.exe'
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return $null
}

function Get-UvInstallerUrl {
    if ($UvInstallerUrl) {
        if ($UvInstallerUrl.Scheme -ne 'https') { throw 'The uv installer URL must use HTTPS.' }
        return $UvInstallerUrl.AbsoluteUri
    }
    if ($UvVersion) {
        if ($UvVersion -notmatch '^[0-9][0-9A-Za-z.+-]*$') { throw "'$UvVersion' is not a valid uv version." }
        return "https://astral.sh/uv/$UvVersion/install.ps1"
    }
    return 'https://astral.sh/uv/install.ps1'
}

function Install-Uv {
    $url = Get-UvInstallerUrl
    $installer = Join-Path ([IO.Path]::GetTempPath()) "uv-install-$([guid]::NewGuid().ToString('N')).ps1"
    try {
        Write-Log "Downloading uv installer from $url"
        try {
            Invoke-WebRequest -Uri $url -OutFile $installer -UseBasicParsing
        } catch {
            throw "Could not download the uv installer from $url. $($_.Exception.Message)"
        }

        # Run in a child process so the installer's execution policy handling
        # and any exit calls cannot affect this script.
        $psExe = (Get-Process -Id $PID).Path
        $null = Invoke-Logged $psExe @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $installer)
    } finally {
        Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue
    }

    # Pick up the PATH change the installer made, keeping what this session already has.
    $machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = ((@($env:Path, $machinePath, $userPath) -join ';') -split ';' |
        Where-Object { $_ } | Select-Object -Unique) -join ';'
}

# ----------------------------------------------------------------------------
# Burrow
# ----------------------------------------------------------------------------

function Get-BurrowVersion {
    if (-not $script:Uv) { return $null }
    $result = Invoke-Logged $script:Uv @('tool', 'list') -AllowFail
    foreach ($line in $result.Output) {
        if ($line -match '^burrow\s+v?(\S+)') { return $Matches[1] }
    }
    return $null
}

function Get-Launcher {
    if (-not $script:Uv) { throw 'uv was not found, so Burrow is not installed.' }
    $result = Invoke-Logged $script:Uv @('tool', 'dir', '--bin')
    $dir = ($result.Output | Where-Object { $_ -and $_.Trim() } | Select-Object -First 1)
    if (-not $dir) { throw 'uv did not report its tools bin directory.' }
    $launcher = Join-Path $dir.Trim() 'burrow.exe'
    if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        throw 'Burrow was not found in the uv tools bin directory. Install Burrow first.'
    }
    return $launcher
}

function New-BurrowShortcuts {
    param([string]$Launcher)

    $result = Invoke-Logged $Launcher @('--icon-path')
    $sourceIcon = ($result.Output | Where-Object { $_ -and $_.Trim() } | Select-Object -Last 1)
    if (-not $sourceIcon -or -not (Test-Path -LiteralPath $sourceIcon.Trim() -PathType Leaf)) {
        throw 'The installed Burrow icon was not found. Update Burrow, then repair the shortcut.'
    }

    New-Item -ItemType Directory -Path $script:LauncherDir -Force | Out-Null
    Copy-Item -LiteralPath $sourceIcon.Trim() -Destination $script:IconPath -Force

    $targets = @($script:ShortcutPath)
    if ($DesktopShortcut -and $script:DesktopShortcutPath) { $targets += $script:DesktopShortcutPath }

    $shell = New-Object -ComObject WScript.Shell
    foreach ($target in $targets) {
        $shortcut = $shell.CreateShortcut($target)
        $shortcut.TargetPath = $Launcher
        $shortcut.WorkingDirectory = $script:ProfileDir
        $shortcut.IconLocation = "$($script:IconPath),0"
        $shortcut.Description = 'Burrow - RabbitMQ terminal workspace'
        $shortcut.Save()
        Write-Log "Created shortcut $target"
    }
}

function Remove-BurrowFiles {
    $paths = @($script:ShortcutPath, $script:DesktopShortcutPath, $script:IconPath)
    foreach ($path in $paths) {
        if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) {
            Remove-Item -LiteralPath $path -Force
            Write-Log "Removed $path"
        }
    }
}

function Get-ErrorHint {
    param([string]$Message)
    $text = ($Message + ' ' + ($script:LastErrorLines -join ' '))
    if ($text -match 'certificate|SSL|TLS|CERT_') {
        return 'A corporate proxy may be intercepting HTTPS. Make sure your company root certificate is installed in the Windows certificate store.'
    }
    if ($text -match '401|403|Unauthorized|Forbidden|authenticat') {
        return 'The index rejected the request. Check that you have access to this Artifactory repository.'
    }
    if ($text -match 'reach|timed out|timeout|resolve|connect|network|dns|download') {
        return 'Check your network or VPN connection and any proxy settings, then try again.'
    }
    if ($text -match 'not found|No solution found|No matching') {
        return 'Burrow may not be published to that index. Check the index URL.'
    }
    return $null
}

# ----------------------------------------------------------------------------
# Main flow
# ----------------------------------------------------------------------------

function Invoke-Main {
    Initialize-Environment
    Write-Banner

    if (Test-Elevated) {
        Write-Ui '  Note: Administrator rights are not needed. Burrow installs per user.' Yellow
        Write-Ui ''
    }

    $script:Uv = Find-Uv
    $installedVersion = $null
    if ($script:Uv) { $installedVersion = Get-BurrowVersion }
    Write-Log "uv: $($script:Uv); Burrow: $installedVersion"

    # Decide what to do.
    if ($ShortcutOnly -and $Uninstall) { throw '-ShortcutOnly and -Uninstall cannot be used together.' }
    $action = 'Install'
    if ($ShortcutOnly) { $action = 'Shortcut' }
    if ($Uninstall) { $action = 'Uninstall' }
    if ($action -eq 'Install' -and $installedVersion) {
        if ($Yes -or -not $script:Interactive) { $action = 'Update' }
        else { $action = Read-ActionMenu $installedVersion; Write-Host '' }
    }
    Write-Log "Action: $action"

    $installLike = $action -in @('Install', 'Update', 'Reinstall')

    # uv: offer to install if needed.
    $needUv = $installLike -and -not $script:Uv
    if ($needUv) {
        $uvUrl = Get-UvInstallerUrl
        if (-not $InstallUv) {
            Write-Ui '  Burrow is installed with uv, which was not found on this PC.'
            Write-Ui "  It can be installed for you from $uvUrl" DarkGray
            Write-Ui ''
            if (-not (Confirm-Choice 'Install uv now?' $true)) {
                Write-Color '  uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/' Yellow
                Write-Color '  and run this installer again.' Yellow
                throw [System.OperationCanceledException]::new()
            }
        }
    }

    # Package index.
    $index = $null
    if ($installLike) { $index = Resolve-IndexUrl }

    # Build the plan. Each item is one visible step.
    $plan = @()
    switch ($action) {
        { $_ -in 'Install', 'Update', 'Reinstall' } {
            $verb = @{ Install = 'Install'; Update = 'Update'; Reinstall = 'Reinstall' }[$action]
            $plan += "Check that the package index is reachable"
            if ($needUv) { $plan += "Install uv from $uvUrl" }
            $plan += "$verb Burrow from $index"
            $plan += 'Save the update index for Burrow'
            if (-not $NoShortcut) {
                $plan += $(if ($DesktopShortcut) { 'Create Start menu and Desktop shortcuts' } else { 'Create a Start menu shortcut' })
            }
        }
        'Shortcut' {
            $plan += 'Locate the installed Burrow'
            $plan += 'Create shortcuts'
        }
        'Uninstall' {
            $plan += 'Remove Burrow (via uv)'
            $plan += 'Remove shortcuts'
        }
    }
    $script:StepTotal = $plan.Count

    Write-Ui '  This will:' White
    foreach ($item in $plan) { Write-Ui "    - $item" }
    Write-Ui "  Log file: $($script:LogFile)" DarkGray
    Write-Ui ''
    if (-not (Confirm-Choice 'Continue?' $true)) { throw [System.OperationCanceledException]::new() }
    Write-Ui ''

    $previousPythonEncoding = $env:PYTHONIOENCODING
    try {
        $env:PYTHONIOENCODING = 'utf-8'
        $launcher = $null

        switch ($action) {
            { $_ -in 'Install', 'Update', 'Reinstall' } {
                Write-Step 'Checking the package index'
                if (-not (Test-IndexReachable $index)) {
                    throw "Could not reach $index. Are you on the VPN or corporate network?"
                }
                Write-Done 'reachable'

                if ($needUv) {
                    Write-Step 'Installing uv'
                    Install-Uv
                    $script:Uv = Find-Uv
                    if (-not $script:Uv) {
                        throw 'uv was installed but could not be located. Open a new PowerShell window and run this again.'
                    }
                    Write-Done
                }

                $stepText = @{ Install = 'Installing Burrow'; Update = 'Updating Burrow'; Reinstall = 'Reinstalling Burrow' }[$action]
                Write-Step $stepText
                $uvArgs = @('tool', 'install')
                if ($action -eq 'Update') { $uvArgs += '--upgrade' }
                if ($action -eq 'Reinstall') { $uvArgs += '--reinstall' }
                $uvArgs += @('--default-index', "burrow=$index", '--system-certs', 'burrow')
                $null = Invoke-Logged $script:Uv $uvArgs
                Write-Done

                Write-Step 'Saving the update index'
                $launcher = Get-Launcher
                $null = Invoke-Logged $launcher @('--set-update-index', $index)
                Write-Done

                if (-not $NoShortcut) {
                    Write-Step 'Creating shortcuts'
                    New-BurrowShortcuts $launcher
                    Write-Done
                }
            }

            'Shortcut' {
                Write-Step 'Locating Burrow'
                $launcher = Get-Launcher
                Write-Done 'found'
                Write-Step 'Creating shortcuts'
                New-BurrowShortcuts $launcher
                Write-Done
            }

            'Uninstall' {
                Write-Step 'Removing Burrow'
                if ($installedVersion) {
                    $null = Invoke-Logged $script:Uv @('tool', 'uninstall', 'burrow')
                    Write-Done
                } else {
                    Write-Done 'not installed'
                }
                Write-Step 'Removing shortcuts'
                Remove-BurrowFiles
                Write-Done
            }
        }
    } finally {
        $env:PYTHONIOENCODING = $previousPythonEncoding
    }

    # Finish.
    Write-Ui ''
    if ($action -eq 'Uninstall') {
        Write-Ui '  Burrow was uninstalled. Your settings and captures are still available.' Green
        Write-Ui "  uv was left in place. Log: $($script:LogFile)" DarkGray
        return
    }

    $finalVersion = Get-BurrowVersion
    $versionText = if ($finalVersion) { " $finalVersion" } else { '' }
    $doneText = switch ($action) {
        'Update'    { "Burrow$versionText is up to date." }
        'Reinstall' { "Burrow$versionText was reinstalled." }
        'Shortcut'  { 'The Burrow shortcut was repaired.' }
        default     { "Burrow$versionText is installed." }
    }
    Write-Ui "  $doneText" Green

    $onPath = [bool](Get-Command burrow -CommandType Application -ErrorAction SilentlyContinue)
    if (-not $onPath -and $launcher -and ($Yes -or $script:Interactive)) {
        Write-Ui ''
        if (Confirm-Choice 'Add the burrow command to your PATH?' $true) {
            $result = Invoke-Logged $script:Uv @('tool', 'update-shell') -AllowFail
            if ($result.ExitCode -eq 0) {
                Write-Ui '  Done. Open a new terminal to use the burrow command.' DarkGray
                $onPath = $true
            } else {
                Write-Ui '  Could not update PATH automatically. Run: uv tool update-shell' Yellow
            }
        }
    }

    Write-Ui ''
    if (-not $NoShortcut) { Write-Ui '  Open Burrow from the Start menu.' }
    Write-Ui '  To update later, re-run this installer or run: uv tool upgrade burrow' DarkGray
    Write-Ui "  Log: $($script:LogFile)" DarkGray

    if ($launcher) {
        $launchNow = $Launch
        if (-not $launchNow -and $script:Interactive -and -not $Yes) {
            Write-Host ''
            $launchNow = Confirm-Choice 'Launch Burrow now?' $true
        }
        if ($launchNow) { Start-Process -FilePath $launcher }
    }
}

try {
    Invoke-Main
    Exit-Script 0
} catch [System.OperationCanceledException] {
    Write-Host ''
    Write-Color '  Cancelled. No changes were made.' Yellow
    Exit-Script 0
} catch {
    if ($script:StepOpen) { Write-Color 'failed' Red }
    Write-Host ''
    Write-Color '  Something went wrong.' Red
    Write-Color "  $($_.Exception.Message)" Red

    $hint = Get-ErrorHint $_.Exception.Message
    if ($hint) {
        Write-Host ''
        Write-Color "  Suggestion: $hint" Yellow
    }

    $tail = @($script:LastErrorLines | Select-Object -Last 6)
    if ($tail.Count -gt 0) {
        Write-Host ''
        Write-Color '  Last output from the failed command:' DarkGray
        foreach ($line in $tail) { Write-Color "    $line" DarkGray }
    }

    if ($script:LogFile) {
        Write-Host ''
        Write-Color "  Full log: $($script:LogFile)" DarkGray
    }
    Write-Log "FAILED: $($_.Exception.Message)"
    Exit-Script 1
}
