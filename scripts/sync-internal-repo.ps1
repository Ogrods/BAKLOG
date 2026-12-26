# Sync gitignored internal docs (marketing, licensing leads, etc.) to a private repo.
# Does NOT copy .env, data/, cache/, or games_*.json — use full_backup.ps1 for personal data.
#
# One-time setup:
#   1. Create a private GitHub repo (e.g. baklog-internal).
#   2. Clone it as a sibling: ../baklog-internal next to this repo.
#   3. Run: .\scripts\sync-internal-repo.ps1
#
# Usage (from repo root):
#   .\scripts\sync-internal-repo.ps1
#   .\scripts\sync-internal-repo.ps1 -InternalRepo "D:\repos\baklog-internal" -Push
#   .\scripts\sync-internal-repo.ps1 -NoCommit
#
# Safety (do not weaken — this script runs from the public pre-push hook):
#   Git hooks set GIT_DIR / GIT_WORK_TREE / GIT_INDEX_FILE to the repo being
#   pushed. A cd into baklog-internal does NOT retarget git; `git add -A` and
#   `git commit` would stage the private tree into the public repo. Always
#   Clear-InheritedGitEnv, then `git -C $InternalRepo`, then confirm the public
#   HEAD SHA did not move (reset it if it did). Directory copies merge; they
#   never delete dest-only files such as .cursor/rules/internal-*.mdc.
#
param(
    [string]$InternalRepo = "",
    [string]$RepoRoot = "",
    [string]$ManifestFile = "",
    [string]$Message = "",
    [switch]$Push,
    [switch]$NoCommit
)

$ErrorActionPreference = "Stop"

function Clear-InheritedGitEnv {
    @(
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_NAMESPACE",
        "GIT_COMMON_DIR",
        "GIT_PREFIX",
        "GIT_SUPER_PREFIX"
    ) | ForEach-Object {
        if (Test-Path "Env:$_") { Remove-Item "Env:$_" }
    }
}

function Invoke-GitAt {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string[]]$GitArgs
    )
    Clear-InheritedGitEnv
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $output = & git -C $Path @GitArgs 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    return [pscustomobject]@{
        Code   = $code
        Output = $output
        Text   = (($output | ForEach-Object { "$_" }) -join "`n").Trim()
    }
}

function Get-RepoToplevel([string]$Path) {
    $r = Invoke-GitAt -Path $Path -GitArgs @("rev-parse", "--show-toplevel")
    if ($r.Code -ne 0 -or -not $r.Text) {
        throw "Not a git work tree: $Path"
    }
    return (Resolve-Path -LiteralPath $r.Text).Path.TrimEnd("\", "/")
}

function Get-OriginUrl([string]$Path) {
    $r = Invoke-GitAt -Path $Path -GitArgs @("remote", "get-url", "origin")
    if ($r.Code -ne 0) { return "" }
    return $r.Text
}

function Get-HeadSha([string]$Path) {
    $r = Invoke-GitAt -Path $Path -GitArgs @("rev-parse", "HEAD")
    if ($r.Code -ne 0 -or -not $r.Text) {
        throw "Could not read HEAD in $Path"
    }
    return $r.Text
}

function Normalize-RepoPath([string]$Path) {
    return (Resolve-Path -LiteralPath $Path).Path.TrimEnd("\", "/").ToLowerInvariant()
}

function Assert-SafeInternalDestination([string]$SourceRoot, [string]$DestRoot) {
    $srcTop = Get-RepoToplevel $SourceRoot
    $dstTop = Get-RepoToplevel $DestRoot
    if ((Normalize-RepoPath $srcTop) -eq (Normalize-RepoPath $dstTop)) {
        throw "Refusing internal sync: destination is the same git work tree as the public repo ($srcTop)."
    }
    $srcUrl = Get-OriginUrl $SourceRoot
    $dstUrl = Get-OriginUrl $DestRoot
    if (-not $dstUrl) {
        throw "Refusing internal sync: $DestRoot has no origin remote."
    }
    if ($dstUrl -notmatch "baklog-internal") {
        throw "Refusing internal sync: origin '$dstUrl' is not baklog-internal."
    }
    if ($srcUrl -and ($srcUrl.TrimEnd("/") -ieq $dstUrl.TrimEnd("/"))) {
        throw "Refusing internal sync: public and internal remotes are identical ($srcUrl)."
    }
    if ($dstUrl -match "Ogrods/BAKLOG(\.git)?/?$") {
        throw "Refusing internal sync: origin looks like the public BAKLOG repo ($dstUrl)."
    }
}

function Assert-SafeManifestRelPath([string]$InternalRepo, [string]$rel) {
    if ([string]::IsNullOrWhiteSpace($rel)) {
        throw "Refusing empty internal-manifest path."
    }
    if ([System.IO.Path]::IsPathRooted($rel) -or $rel.Contains("..")) {
        throw "Refusing unsafe internal-manifest path: $rel"
    }
    $dest = Join-Path $InternalRepo $rel
    $internalFull = [System.IO.Path]::GetFullPath($InternalRepo).TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar
    $destFull = [System.IO.Path]::GetFullPath($dest)
    $destOk = $destFull.StartsWith($internalFull, [System.StringComparison]::OrdinalIgnoreCase) -or
        ($destFull.TrimEnd("\", "/") -ieq $internalFull.TrimEnd("\", "/"))
    if (-not $destOk) {
        throw "Refusing path escape in internal sync: rel=$rel dest=$destFull"
    }
}

function Test-PrivateTrackerPath([string]$Root, [string]$Path) {
    $full = [System.IO.Path]::GetFullPath($Path)
    foreach ($name in @("tracker.html", "tracker-git.html")) {
        $canonical = [System.IO.Path]::GetFullPath((Join-Path $Root $name))
        if ($full -ieq $canonical) { return $true }
    }
    return $false
}

function Assert-NonEmptyInternalFile($File) {
    if (-not $File.PSIsContainer -and $File.Length -eq 0) {
        throw "Refusing internal sync: empty file $($File.FullName). Restore its contents or remove the empty file before syncing."
    }
}

function Copy-InternalPath([string]$RepoRoot, [string]$InternalRepo, [string]$rel, [switch]$ValidateOnly) {
    Assert-SafeManifestRelPath -InternalRepo $InternalRepo -rel $rel
    $src = Join-Path $RepoRoot $rel
    # These files are owned by the private repo. They remain in the manifest so
    # direct edits there are still staged, committed, and pushed.
    if (Test-PrivateTrackerPath -Root $RepoRoot -Path $src) { return $false }
    if (-not (Test-Path -LiteralPath $src)) { return $false }
    $dest = Join-Path $InternalRepo $rel
    $repoRootFull = [System.IO.Path]::GetFullPath($RepoRoot).TrimEnd("\", "/") + [System.IO.Path]::DirectorySeparatorChar
    $srcFull = [System.IO.Path]::GetFullPath($src)
    $srcOk = $srcFull.StartsWith($repoRootFull, [System.StringComparison]::OrdinalIgnoreCase) -or
        ($srcFull.TrimEnd("\", "/") -ieq $repoRootFull.TrimEnd("\", "/"))
    if (-not $srcOk) {
        throw "Refusing path escape in internal sync: rel=$rel src=$srcFull"
    }
    # Block Discord webhook URLs from being re-synced into the private repo.
    if ($srcItem = Get-Item -LiteralPath $src -ErrorAction SilentlyContinue) {
        $scanRoots = @()
        if ($srcItem.PSIsContainer) { $scanRoots = @(Get-ChildItem -LiteralPath $src -Recurse -File -Force -ErrorAction SilentlyContinue) }
        else { $scanRoots = @($srcItem) }
        foreach ($f in $scanRoots) {
            if (Test-PrivateTrackerPath -Root $RepoRoot -Path $f.FullName) { continue }
            Assert-NonEmptyInternalFile $f
            if ($f.Extension -match '\.(js|ts|md|json|txt|html)$') {
                $hit = Select-String -LiteralPath $f.FullName -Pattern "discord.com/api/webhooks/" -SimpleMatch -ErrorAction SilentlyContinue
                if ($hit) {
                    throw "Refusing sync: Discord webhook URL found in $($f.FullName). Move webhooks to BAKLOG_DISCORD_WEBHOOK_URLS env."
                }
            }
        }
    }
    if ($ValidateOnly) { return $true }
    $srcItem = Get-Item -LiteralPath $src
    if ($srcItem.PSIsContainer) {
        if (-not (Test-Path -LiteralPath $dest)) {
            New-Item -ItemType Directory -Force -Path $dest | Out-Null
        }
        $srcRoot = $srcItem.FullName.TrimEnd("\", "/")
        Get-ChildItem -LiteralPath $src -Recurse -File -Force | ForEach-Object {
            if (Test-PrivateTrackerPath -Root $RepoRoot -Path $_.FullName) { return }
            Assert-NonEmptyInternalFile $_
            $relFile = $_.FullName.Substring($srcRoot.Length).TrimStart("\", "/")
            $destFile = Join-Path $dest $relFile
            $destParent = Split-Path $destFile -Parent
            if ($destParent -and -not (Test-Path -LiteralPath $destParent)) {
                New-Item -ItemType Directory -Force -Path $destParent | Out-Null
            }
            Copy-Item -LiteralPath $_.FullName -Destination $destFile -Force
        }
    } else {
        $parent = Split-Path $dest -Parent
        if ($parent -and -not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
        }
        Copy-Item -LiteralPath $src -Destination $dest -Force
    }
    return $true
}

if (-not $RepoRoot) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
    $RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path
}
if (-not $InternalRepo) {
    $InternalRepo = Join-Path (Split-Path $RepoRoot -Parent) "baklog-internal"
}
if (-not (Test-Path -LiteralPath $InternalRepo)) {
    throw "Internal repo not found: $InternalRepo. Clone Ogrods/baklog-internal as a sibling, then re-run."
}
$InternalRepo = (Resolve-Path -LiteralPath $InternalRepo).Path

if (-not $ManifestFile) {
    $ManifestFile = Join-Path $PSScriptRoot "internal-manifest.txt"
}
if (-not (Test-Path -LiteralPath $ManifestFile)) {
    throw "Missing manifest: $ManifestFile"
}

if (-not (Test-Path -LiteralPath (Join-Path $InternalRepo ".git"))) {
    Write-Host ""
    Write-Host "Destination is not a git repo. Clone your private GitHub repo there, then re-run." -ForegroundColor Yellow
    Write-Host "  git clone https://github.com/Ogrods/baklog-internal.git `"$InternalRepo`"" -ForegroundColor DarkGray
    exit 0
}

Assert-SafeInternalDestination -SourceRoot $RepoRoot -DestRoot $InternalRepo
$publicHeadBefore = Get-HeadSha $RepoRoot

function Assert-PublicHeadUnchanged([string]$ExpectedHead) {
    $after = Get-HeadSha $RepoRoot
    if ($after -eq $ExpectedHead) { return }
    $reset = Invoke-GitAt -Path $RepoRoot -GitArgs @("reset", "--hard", $ExpectedHead)
    throw ("Internal sync committed to the public repo (inherited GIT_DIR). " +
        "Reset public HEAD $after -> $ExpectedHead (git reset --hard exit $($reset.Code)). Refusing to continue.")
}

function Get-InternalGitDir([string]$InternalRepo) {
    $gitDir = Join-Path $InternalRepo ".git"
    if (Test-Path -LiteralPath $gitDir -PathType Container) { return $gitDir }
    $r = Invoke-GitAt -Path $InternalRepo -GitArgs @("rev-parse", "--absolute-git-dir")
    if ($r.Code -ne 0 -or -not $r.Text) {
        throw "Could not inspect internal repo git state: $($r.Text)"
    }
    return $r.Text
}

function Test-InternalRebaseActive([string]$InternalRepo) {
    $gitDir = Get-InternalGitDir $InternalRepo
    foreach ($state in @("rebase-merge", "rebase-apply")) {
        if (Test-Path -LiteralPath (Join-Path $gitDir $state)) { return $true }
    }
    return $false
}

function Get-InternalConflictState([string]$InternalRepo) {
    $r = Invoke-GitAt -Path $InternalRepo -GitArgs @("ls-files", "--unmerged")
    if ($r.Code -ne 0) {
        throw "Could not check internal repo for unmerged paths: $($r.Text)"
    }
    $problems = @()
    if ($r.Text) { $problems += "unmerged paths:`n$($r.Text)" }
    $gitDir = Get-InternalGitDir $InternalRepo
    foreach ($state in @("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")) {
        if (Test-Path -LiteralPath (Join-Path $gitDir $state)) {
            $problems += "git operation in progress: $state"
        }
    }
    return ($problems -join "`n")
}

function Assert-NoInternalConflicts([string]$InternalRepo, [string]$Context = "") {
    $state = Get-InternalConflictState $InternalRepo
    if ($state) {
        Assert-PublicHeadUnchanged $publicHeadBefore
        $detail = if ($Context) { "`n$Context" } else { "" }
        throw "Refusing internal sync: $InternalRepo has unresolved conflicts or an unfinished git operation. Resolve them before retrying.`n$state$detail"
    }
}

function Assert-PrivateTrackersNonEmpty([string]$InternalRepo) {
    foreach ($name in @("tracker.html", "tracker-git.html")) {
        $file = Join-Path $InternalRepo $name
        if (Test-Path -LiteralPath $file -PathType Leaf) {
            Assert-NonEmptyInternalFile (Get-Item -LiteralPath $file -Force)
        }
    }
}

$paths = @(Get-Content -LiteralPath $ManifestFile | ForEach-Object {
    $line = $_.Trim()
    if (-not $line -or $line.StartsWith("#")) { return }
    $line
} | Where-Object { $_ })

Assert-NoInternalConflicts $InternalRepo
Assert-PrivateTrackersNonEmpty $InternalRepo

# Validate every manifest entry before writing anything to the private repo.
foreach ($rel in $paths) {
    Copy-InternalPath -RepoRoot $RepoRoot -InternalRepo $InternalRepo -rel $rel -ValidateOnly | Out-Null
}

$copied = @()
foreach ($rel in $paths) {
    if (Copy-InternalPath $RepoRoot $InternalRepo $rel) { $copied += $rel }
}

$headShort = Invoke-GitAt -Path $RepoRoot -GitArgs @("rev-parse", "--short", "HEAD")
$gitHead = if ($headShort.Code -eq 0 -and $headShort.Text) { $headShort.Text } else { "unknown" }

$syncManifest = @"
BAKLOG internal docs sync
Synced:   $(Get-Date -Format "o")
Source:   $RepoRoot
Git HEAD: $gitHead
Copied:   $($copied -join ", ")
"@
$syncManifestPath = Join-Path $InternalRepo "SYNC-MANIFEST.txt"

$readmePath = Join-Path $InternalRepo "README.md"
if (-not (Test-Path -LiteralPath $readmePath)) {
    $seed = @'
# BAKLOG internal (private)

This repository holds gitignored internal documents synced from the public
steam-backlog repo (marketing, licensing leads, audits, etc.).

- Not deployed: only web/ is public on Vercel (baklog.app).
- Do not publish this repo or its contents.

## Sync from your machine

From the public repo root:

  .\scripts\sync-internal-repo.ps1 -Push

Paths are listed in scripts/internal-manifest.txt in the public repo.
'@
    Set-Content -Path $readmePath -Value $seed -Encoding UTF8
}

Write-Host ""
Write-Host "Internal sync:" -ForegroundColor Green
Write-Host "  Destination: $InternalRepo"
if ($copied.Count -gt 0) {
    Write-Host "  Copied:      $($copied -join ', ')"
} else {
    Write-Host "  Copied:      (none - manifest paths missing locally)" -ForegroundColor Yellow
}

function Resolve-InternalUpstream([string]$InternalRepo) {
    # Resolve a single (remote, branch) target; never consult FETCH_HEAD, since a
    # multi-ref FETCH_HEAD makes bare `git pull --rebase` fail with
    # "Cannot rebase onto multiple branches" (mirror shared/claims_sync.py).
    $head = Invoke-GitAt -Path $InternalRepo -GitArgs @("rev-parse", "--abbrev-ref", "HEAD")
    if ($head.Code -ne 0 -or -not $head.Text -or $head.Text -eq "HEAD") {
        Assert-PublicHeadUnchanged $publicHeadBefore
        throw "Refusing internal sync: $InternalRepo is detached HEAD; check out master/main first."
    }
    $branch = $head.Text
    $upstream = Invoke-GitAt -Path $InternalRepo -GitArgs @("rev-parse", "--abbrev-ref", "@{upstream}")
    if ($upstream.Code -eq 0 -and $upstream.Text.Contains("/")) {
        $idx = $upstream.Text.IndexOf("/")
        $remote = $upstream.Text.Substring(0, $idx)
        $tracked = $upstream.Text.Substring($idx + 1)
        if ($remote -and $tracked) {
            return [pscustomobject]@{ Remote = $remote; Branch = $tracked; HasUpstream = $true }
        }
    }
    return [pscustomobject]@{ Remote = "origin"; Branch = $branch; HasUpstream = $false }
}

function Sync-InternalUpstream([string]$InternalRepo, [string]$ManifestContent = "") {
    $up = Resolve-InternalUpstream $InternalRepo
    $fetch = Invoke-GitAt -Path $InternalRepo -GitArgs @("fetch", "-q", $up.Remote, $up.Branch)
    if ($fetch.Code -ne 0) {
        if ($fetch.Text -match "couldn't find remote ref") {
            return $false
        }
        Assert-PublicHeadUnchanged $publicHeadBefore
        throw "git fetch $($up.Remote) $($up.Branch) in internal repo failed: $($fetch.Text)"
    }
    $onto = "$($up.Remote)/$($up.Branch)"
    $rebase = Invoke-GitAt -Path $InternalRepo -GitArgs @("rebase", "--autostash", $onto)
    # Git can exit successfully even when restoring the autostash left conflicts.
    # Preserve that working tree and stash for manual resolution.
    if ($rebase.Code -eq 0) {
        Assert-NoInternalConflicts -InternalRepo $InternalRepo -Context $rebase.Text
        return $true
    }

    # Auto-resolve if SYNC-MANIFEST.txt timestamp metadata is the sole conflict.
    $conflicts = Invoke-GitAt -Path $InternalRepo -GitArgs @("diff", "--name-only", "--diff-filter=U")
    if ($conflicts.Code -ne 0) {
        Assert-PublicHeadUnchanged $publicHeadBefore
        throw "Could not check internal repo for rebase conflicts: $($conflicts.Text)"
    }
    $unmerged = @($conflicts.Text -split "\r?\n" | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
    if ($ManifestContent -and $unmerged.Count -eq 1 -and $unmerged[0] -eq "SYNC-MANIFEST.txt" -and (Test-InternalRebaseActive $InternalRepo)) {
        Set-Content -Path (Join-Path $InternalRepo "SYNC-MANIFEST.txt") -Value $ManifestContent -Encoding UTF8
        $reAdd = Invoke-GitAt -Path $InternalRepo -GitArgs @("add", "--", "SYNC-MANIFEST.txt")
        if ($reAdd.Code -eq 0) {
            $cont = Invoke-GitAt -Path $InternalRepo -GitArgs @("-c", "core.editor=true", "rebase", "--continue")
            if ($cont.Code -eq 0) {
                Assert-NoInternalConflicts -InternalRepo $InternalRepo -Context $cont.Text
                return $true
            }
        }
    }

    # If the rebase already finished, preserve any autostash conflicts.
    if (-not (Test-InternalRebaseActive $InternalRepo)) {
        Assert-NoInternalConflicts -InternalRepo $InternalRepo -Context $rebase.Text
    }

    Invoke-GitAt -Path $InternalRepo -GitArgs @("rebase", "--abort") | Out-Null
    Assert-PublicHeadUnchanged $publicHeadBefore
    throw "git rebase onto $onto in internal repo failed: $($rebase.Text)"
}

if ($NoCommit) {
    Set-Content -Path $syncManifestPath -Value $syncManifest -Encoding UTF8
    Write-Host "  Commit:      skipped (-NoCommit)" -ForegroundColor Yellow
    Assert-PublicHeadUnchanged $publicHeadBefore
    exit 0
}

Assert-NoInternalConflicts $InternalRepo
Assert-PrivateTrackersNonEmpty $InternalRepo

if (-not $Message) {
    $Message = "sync internal docs from steam-backlog at $gitHead"
}

# Stage every manifest path present in the internal clone (including internal-only
# files like tracker.html that do not exist in the public repo), not only $copied.
$stagePaths = @("README.md")
foreach ($rel in $paths) {
    if (Test-Path -LiteralPath (Join-Path $InternalRepo $rel)) {
        $stagePaths += $rel
    }
}

$add = Invoke-GitAt -Path $InternalRepo -GitArgs (@("add", "--") + $stagePaths)
if ($add.Code -ne 0) {
    Assert-PublicHeadUnchanged $publicHeadBefore
    throw "git add in internal repo failed: $($add.Text)"
}

$staged = Invoke-GitAt -Path $InternalRepo -GitArgs (@("diff", "--cached", "--name-only", "--") + $stagePaths)
if ($staged.Code -ne 0) {
    Assert-PublicHeadUnchanged $publicHeadBefore
    throw "git diff --cached in internal repo failed: $($staged.Text)"
}

$hasChanges = ([bool]$staged.Text) -or (-not (Test-Path -LiteralPath $syncManifestPath))
$committed = $false
if (-not $hasChanges) {
    Write-Host "  Commit:      nothing to commit (already up to date)" -ForegroundColor DarkGray
} else {
    Set-Content -Path $syncManifestPath -Value $syncManifest -Encoding UTF8
    $addManifest = Invoke-GitAt -Path $InternalRepo -GitArgs @("add", "--", "SYNC-MANIFEST.txt")
    if ($addManifest.Code -ne 0) {
        Assert-PublicHeadUnchanged $publicHeadBefore
        throw "git add SYNC-MANIFEST.txt in internal repo failed: $($addManifest.Text)"
    }
    $commitPaths = @("SYNC-MANIFEST.txt") + $stagePaths
    $commit = Invoke-GitAt -Path $InternalRepo -GitArgs (@("commit", "-m", $Message, "--") + $commitPaths)
    if ($commit.Code -ne 0) {
        Assert-PublicHeadUnchanged $publicHeadBefore
        throw "git commit in internal repo failed: $($commit.Text)"
    }
    Write-Host "  Commit:      $Message" -ForegroundColor Green
    $committed = $true
}

Assert-PublicHeadUnchanged $publicHeadBefore

$internalTop = Get-RepoToplevel $InternalRepo
if ((Normalize-RepoPath $internalTop) -eq (Normalize-RepoPath (Get-RepoToplevel $RepoRoot))) {
    throw "Refusing to push: internal git toplevel collapsed onto the public repo."
}

if ($Push) {
    $up = Resolve-InternalUpstream $InternalRepo
    $needsPush = $committed -or (-not $up.HasUpstream)
    if (-not $needsPush) {
        $ahead = Invoke-GitAt -Path $InternalRepo -GitArgs @("rev-list", "--count", "@{upstream}..HEAD")
        $needsPush = ($ahead.Code -ne 0) -or ($ahead.Text -ne "0")
    }
    if (-not $needsPush) {
        Write-Host "  Push:        up to date (nothing to push)" -ForegroundColor DarkGray
    } else {
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            Assert-NoInternalConflicts $InternalRepo
            Assert-PrivateTrackersNonEmpty $InternalRepo
            $up = Resolve-InternalUpstream $InternalRepo
            $pushArgs = if ($up.HasUpstream) { @("push") } else { @("push", "-u", $up.Remote, "HEAD:$($up.Branch)") }
            $pushResult = Invoke-GitAt -Path $InternalRepo -GitArgs $pushArgs
            if ($pushResult.Code -eq 0) {
                Write-Host "  Push:        done" -ForegroundColor Green
                break
            }
            if ($attempt -eq 3) {
                Assert-PublicHeadUnchanged $publicHeadBefore
                throw "git push of baklog-internal failed: $($pushResult.Text)"
            }
            Sync-InternalUpstream -InternalRepo $InternalRepo -ManifestContent $syncManifest | Out-Null
            Start-Sleep -Seconds $attempt
        }
    }
}

Write-Host ""
