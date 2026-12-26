# Pre-push internal sync helper - runs from scripts/hooks/pre-push.
# Syncs gitignored internal paths to baklog-internal when they changed since last sync.
#
# This runs inside a public-repo hook. Git sets GIT_DIR to the public .git;
# sync-internal-repo.ps1 must clear that env before any git command in the
# private clone. Set BAKLOG_SKIP_INTERNAL_SYNC=1 to skip.
param(
    [string]$InternalRepo = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$manifestFile = Join-Path $RepoRoot "scripts\internal-manifest.txt"
$syncScript = Join-Path $RepoRoot "scripts\sync-internal-repo.ps1"

if (-not $InternalRepo) {
    $InternalRepo = Join-Path (Split-Path $RepoRoot -Parent) "baklog-internal"
}

if ($env:BAKLOG_SKIP_INTERNAL_SYNC -eq "1") {
    Write-Host "[pre-push] BAKLOG_SKIP_INTERNAL_SYNC=1 - skipping internal sync." -ForegroundColor DarkGray
    exit 0
}

if (-not (Test-Path $manifestFile)) {
    Write-Host "[pre-push] No internal manifest - skipping internal sync." -ForegroundColor DarkGray
    exit 0
}

if (-not (Test-Path -LiteralPath $InternalRepo)) {
    Write-Host "[pre-push] Internal clone not found at $InternalRepo - skipping." -ForegroundColor DarkGray
    exit 0
}

$paths = Get-Content $manifestFile | ForEach-Object {
    $line = $_.Trim()
    if (-not $line -or $line.StartsWith("#")) { return }
    $line
} | Where-Object { $_ }

$lastSync = $null
$syncManifest = Join-Path $InternalRepo "SYNC-MANIFEST.txt"
if (Test-Path $syncManifest) {
    $content = Get-Content $syncManifest -Raw
    if ($content -match "Synced:\s+(\S+)") {
        try { $lastSync = [datetime]::Parse($Matches[1]) } catch { }
    }
}

function Test-PrivateTrackerPath([string]$Path) {
    $full = [System.IO.Path]::GetFullPath($Path)
    foreach ($name in @("tracker.html", "tracker-git.html")) {
        if ($full -ieq [System.IO.Path]::GetFullPath((Join-Path $RepoRoot $name))) {
            return $true
        }
    }
    return $false
}

$needsSync = $false
if (-not $lastSync) {
    $needsSync = $true
} else {
    foreach ($rel in $paths) {
        $src = Join-Path $RepoRoot $rel
        if (Test-PrivateTrackerPath $src) { continue }
        if (-not (Test-Path $src)) { continue }
        $item = Get-Item $src
        $newest = if ($item.PSIsContainer) {
            (Get-ChildItem $src -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { -not (Test-PrivateTrackerPath $_.FullName) } |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1).LastWriteTime
        } else {
            $item.LastWriteTime
        }
        if ($newest -and $newest -gt $lastSync) {
            $needsSync = $true
            break
        }
    }
}

# Direct edits to the canonical private trackers must also trigger a sync.
if (-not $needsSync -and (Test-Path -LiteralPath (Join-Path $InternalRepo ".git"))) {
    $trackerPaths = @()
    foreach ($rel in $paths) {
        if (Test-PrivateTrackerPath (Join-Path $RepoRoot $rel)) {
            $trackerPaths += [System.IO.Path]::GetFileName([System.IO.Path]::GetFullPath((Join-Path $RepoRoot $rel)))
        }
    }
    @(
        "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_COMMON_DIR",
        "GIT_PREFIX", "GIT_SUPER_PREFIX"
    ) | ForEach-Object {
        if (Test-Path "Env:$_") { Remove-Item "Env:$_" }
    }

    function Invoke-HookGit([string[]]$GitArgs) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $out = & git -C $InternalRepo @GitArgs 2>&1
            $code = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $prevEap
        }
        return [pscustomobject]@{
            Code = $code
            Text = (($out | ForEach-Object { "$_" }) -join "`n").Trim()
        }
    }

    $unmerged = Invoke-HookGit @("ls-files", "--unmerged")
    if ($unmerged.Code -ne 0) {
        Write-Host "[pre-push] Could not inspect internal repo. Push aborted. $($unmerged.Text)" -ForegroundColor Red
        exit 1
    }
    if ($unmerged.Text) { $needsSync = $true }

    if (-not $needsSync -and $trackerPaths.Count -gt 0) {
        $status = Invoke-HookGit (@("status", "--porcelain", "--") + $trackerPaths)
        if ($status.Code -ne 0) {
            Write-Host "[pre-push] Could not inspect private tracker changes. Push aborted. $($status.Text)" -ForegroundColor Red
            exit 1
        }
        if ($status.Text) { $needsSync = $true }
    }

    # Retry tracker commits left unpushed by an earlier failed sync.
    if (-not $needsSync -and $trackerPaths.Count -gt 0) {
        $upstream = Invoke-HookGit @("rev-parse", "--verify", "--quiet", "@{upstream}")
        if ($upstream.Code -eq 0) {
            $pending = Invoke-HookGit (@("log", "-1", "--format=%H", "@{upstream}..HEAD", "--") + $trackerPaths)
            if ($pending.Code -ne 0) {
                Write-Host "[pre-push] Could not inspect unpushed tracker commits. Push aborted. $($pending.Text)" -ForegroundColor Red
                exit 1
            }
            if ($pending.Text) { $needsSync = $true }
        }
    }
}

if (-not $needsSync) {
    Write-Host "[pre-push] Internal docs unchanged since last sync - skipping." -ForegroundColor DarkGray
    exit 0
}

Write-Host "[pre-push] Internal docs changed - syncing to private repo..." -ForegroundColor Cyan
try {
    & $syncScript -InternalRepo $InternalRepo -Push
    if ($LASTEXITCODE -ne 0) { throw "sync-internal-repo.ps1 exited $LASTEXITCODE" }
} catch {
    Write-Host "[pre-push] Internal sync failed. Push aborted. $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
Write-Host "[pre-push] Internal sync complete." -ForegroundColor Green
exit 0
