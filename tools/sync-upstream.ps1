<#
.SYNOPSIS
  Sync the official Telegram Desktop (tdesktop) release into oxDesktop.

.DESCRIPTION
  oxDesktop history does not share commits with tdesktop (it starts from an
  "Initial commit" of tdesktop 7.3.3), so a plain `git merge` of upstream is
  impossible. This script performs a real three-way merge with an explicit
  base instead:

      base   = tdesktop tree we are currently synced to  (.upstream-base)
      theirs = tdesktop tree of the requested -Ref
      ours   = current HEAD tree

  Start:   .\tools\sync-upstream.ps1 -Ref v7.5.1
           - refuses a dirty tree or an unfinished merge/rebase/cherry-pick
           - fetches only the official repository (shallow, two tags)
           - checks that -Ref is a descendant of the base on GitHub
           - writes a backup ref refs/backup/pre-sync-<time>
           - prints the upstream commit list and the merge report
           - leaves a branch `sync-work/<ref>` with normal git conflicts;
             nothing is resolved automatically (no ours/theirs mass choice)

  Finish:  resolve conflicts, `git add`, `git commit` on sync-work/<ref>, then
           .\tools\sync-upstream.ps1 -Finish
           - creates ONE commit on top of the original branch with the
             resolved tree and updates .upstream-base
           - prints git diff --stat against the original HEAD

  Abort:   .\tools\sync-upstream.ps1 -Abort
#>
[CmdletBinding(DefaultParameterSetName = 'Start')]
param(
  [Parameter(ParameterSetName = 'Start', Mandatory = $true)]
  [string]$Ref,
  [Parameter(ParameterSetName = 'Start')]
  [string]$Base,
  [Parameter(ParameterSetName = 'Finish', Mandatory = $true)]
  [switch]$Finish,
  [Parameter(ParameterSetName = 'Abort', Mandatory = $true)]
  [switch]$Abort
)

$ErrorActionPreference = 'Stop'
$Official = 'https://github.com/telegramdesktop/tdesktop.git'
$OfficialApi = 'https://api.github.com/repos/telegramdesktop/tdesktop'
$StateFile = 'sync-upstream.state'

function Invoke-Git {
  # git reports progress on stderr; with ErrorActionPreference=Stop Windows
  # PowerShell would turn that into a terminating error. Rely on exit codes.
  $ErrorActionPreference = 'Continue'
  $out = & git @args 2>$null
  if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') failed ($LASTEXITCODE)" }
  return $out
}

function Assert-Clean {
  $gitDir = Invoke-Git rev-parse --git-dir
  foreach ($marker in 'MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply') {
    if (Test-Path (Join-Path $gitDir $marker)) {
      throw "Unfinished operation ($marker). Finish or abort it first."
    }
  }
  if (Invoke-Git status --porcelain --untracked-files=normal) {
    throw 'Working tree is not clean. Commit or stash your changes first.'
  }
}

function Get-StatePath { Join-Path (Invoke-Git rev-parse --git-dir) $StateFile }

$root = Invoke-Git rev-parse --show-toplevel
Set-Location $root

if ($Abort) {
  $statePath = Get-StatePath
  if (-not (Test-Path $statePath)) { throw 'No sync in progress.' }
  $state = Get-Content $statePath -Raw | ConvertFrom-Json
  $ErrorActionPreference = 'Continue'; & git merge --abort 2>$null; $ErrorActionPreference = 'Stop'
  Invoke-Git switch $state.OriginalBranch | Out-Null
  Invoke-Git branch -D $state.WorkBranch | Out-Null
  Remove-Item $statePath
  Write-Host "Aborted. Back on $($state.OriginalBranch); backup ref kept: $($state.BackupRef)"
  return
}

if ($Finish) {
  $statePath = Get-StatePath
  if (-not (Test-Path $statePath)) { throw 'No sync in progress.' }
  $state = Get-Content $statePath -Raw | ConvertFrom-Json
  Assert-Clean
  $current = Invoke-Git rev-parse --abbrev-ref HEAD
  if ($current -ne $state.WorkBranch) { throw "Switch to $($state.WorkBranch) first." }
  if ((Invoke-Git rev-list --count "$($state.SyntheticOurs)..HEAD") -lt 1) {
    throw 'The merge on the work branch is not committed yet.'
  }
  $markers = & git grep -l -E '^(<<<<<<<|>>>>>>>) ' HEAD -- . ':!*.md' 2>$null
  if ($markers) { throw "Conflict markers are still committed in:`n$($markers -join "`n")" }

  Set-Content -NoNewline -Encoding ascii .upstream-base $state.Ref
  Invoke-Git add .upstream-base
  Invoke-Git commit -q -m "chore(sync): record upstream base $($state.Ref)"
  $tree = Invoke-Git rev-parse 'HEAD^{tree}'
  $message = "Sync official tdesktop $($state.Ref)`n`nThree-way merge: base tdesktop $($state.Base), theirs tdesktop $($state.Ref) ($($state.RefSha)).`nUpstream commits in range: $($state.CommitCount)."
  # Pass the message through a BOM-less file: piping from Windows PowerShell
  # prepends a UTF-8 BOM to the commit message.
  $messageFile = [IO.Path]::GetTempFileName()
  [IO.File]::WriteAllText($messageFile, $message, (New-Object Text.UTF8Encoding $false))
  $commit = & git commit-tree $tree -p $state.OriginalHead -F $messageFile
  Remove-Item $messageFile
  if ($LASTEXITCODE -ne 0) { throw 'commit-tree failed' }
  Invoke-Git switch $state.OriginalBranch | Out-Null
  Invoke-Git merge --ff-only $commit | Out-Null
  Invoke-Git branch -D $state.WorkBranch | Out-Null
  Remove-Item $statePath
  Write-Host "Created $commit on $($state.OriginalBranch)."
  Invoke-Git diff --stat=120 --find-renames $state.OriginalHead HEAD | Select-Object -Last 1
  return
}

# ---- Start ----
Assert-Clean
$originalBranch = Invoke-Git rev-parse --abbrev-ref HEAD
if ($originalBranch -eq 'HEAD') { throw 'Detached HEAD. Check out a branch first.' }
if (-not $Base) {
  if (-not (Test-Path .upstream-base)) { throw 'No -Base given and no .upstream-base file.' }
  $Base = (Get-Content .upstream-base -Raw).Trim()
}

$remoteUrl = & git remote get-url upstream 2>$null
if (-not $remoteUrl) {
  Invoke-Git remote add upstream $Official
} elseif ($remoteUrl -ne $Official) {
  throw "Remote 'upstream' points to $remoteUrl, expected $Official."
}

Write-Host "Fetching official tdesktop $Base and $Ref ..."
foreach ($tag in $Base, $Ref) {
  Invoke-Git fetch --depth 1 --no-tags upstream "+refs/tags/${tag}:refs/upstream/$tag" | Out-Null
}
$baseSha = Invoke-Git rev-parse "refs/upstream/$Base^{commit}"
$refSha = Invoke-Git rev-parse "refs/upstream/$Ref^{commit}"

$compare = Invoke-RestMethod "$OfficialApi/compare/$Base...$Ref" -Headers @{ 'User-Agent' = 'oxdesktop-sync' }
if ($compare.status -ne 'ahead') {
  throw "$Ref is not a descendant of $Base (GitHub compare status: $($compare.status))."
}
Write-Host "`n$Ref is $($compare.ahead_by) commits ahead of $Base. Commits (first 250 shown by GitHub):"
$compare.commits | ForEach-Object {
  '{0} {1}' -f $_.sha.Substring(0, 10), ($_.commit.message -split "`n")[0]
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$originalHead = Invoke-Git rev-parse HEAD
$backupRef = "refs/backup/pre-sync-$stamp"
Invoke-Git update-ref $backupRef $originalHead

$env:GIT_AUTHOR_NAME = $env:GIT_COMMITTER_NAME = 'oxdesktop-sync'
$env:GIT_AUTHOR_EMAIL = $env:GIT_COMMITTER_EMAIL = 'sync@localhost'
$synBase = Invoke-Git commit-tree "$baseSha^{tree}" -m "tdesktop $Base"
$synTheirs = Invoke-Git commit-tree "$refSha^{tree}" -p $synBase -m "tdesktop $Ref"
$synOurs = Invoke-Git commit-tree "$originalHead^{tree}" -p $synBase -m "oxDesktop $originalBranch"
Remove-Item Env:GIT_AUTHOR_NAME, Env:GIT_COMMITTER_NAME, Env:GIT_AUTHOR_EMAIL, Env:GIT_COMMITTER_EMAIL

$workBranch = "sync-work/$Ref"
Invoke-Git config rerere.enabled true
Invoke-Git switch -c $workBranch $synOurs | Out-Null
[pscustomobject]@{
  Ref = $Ref; RefSha = $refSha; Base = $Base; OriginalBranch = $originalBranch
  OriginalHead = $originalHead; BackupRef = $backupRef; WorkBranch = $workBranch
  SyntheticOurs = $synOurs; CommitCount = $compare.ahead_by
} | ConvertTo-Json | Set-Content -Encoding utf8 (Get-StatePath)

$ErrorActionPreference = 'Continue'
& git -c advice.submoduleMergeConflict=false merge --no-ff --no-commit -m "Merge tdesktop $Ref" $synTheirs 2>$null | Out-Null
$conflicts = @(& git diff --name-only --diff-filter=U)
Write-Host "`n=== Report ==="
Write-Host "Backup ref : $backupRef"
Write-Host "Work branch: $workBranch"
& git diff --cached --stat=120 --find-renames HEAD | Select-Object -Last 1
if ($conflicts.Count) {
  Write-Host "Conflicts  : $($conflicts.Count) file(s). Nothing was resolved automatically."
  $conflicts | ForEach-Object { "  $_" }
  Write-Host "Resolve, git add, git commit, then: .\tools\sync-upstream.ps1 -Finish"
} else {
  Write-Host 'No conflicts. Review the staged result, git commit, then -Finish.'
}
