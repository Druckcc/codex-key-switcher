param([string]$PluginDir = '')
$ErrorActionPreference = 'Stop'
# Apply (or re-apply) the multi-key switch patch for the whale widget
# (api-balance-whale). Two files are copied in as-is; the other four are
# patched with unified diffs so whale's own code stays intact except for
# the changed hunks. Whatever is currently in the plugin dir is backed up
# first, into last-reapply-backup\<timestamp>\ next to this script.
# If the whale version changed a lot and a diff no longer applies, do NOT
# force it: port the hunks by hand using CHANGES.md in this folder.
$kit = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $PluginDir) {
    $candidate = Join-Path $env:USERPROFILE 'plugins\api-balance-whale'
    if (Test-Path -LiteralPath (Join-Path $candidate 'runtime\dispatcher.mjs')) { $PluginDir = $candidate }
}
if (-not $PluginDir -or -not (Test-Path -LiteralPath (Join-Path $PluginDir 'runtime\dispatcher.mjs'))) {
    throw 'Whale plugin dir not found. Pass it explicitly: .\reapply.ps1 -PluginDir <path-to-api-balance-whale>'
}
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$bak = Join-Path $kit "last-reapply-backup\$stamp"
function Backup-IfExists([string]$rel) {
    $dst = Join-Path $PluginDir $rel
    if (Test-Path -LiteralPath $dst) {
        $b = Join-Path $bak $rel
        New-Item -ItemType Directory -Force -Path (Split-Path $b) | Out-Null
        Copy-Item -LiteralPath $dst -Destination $b -Force
    }
}
# 1) Brand-new files: copy in.
foreach ($rel in @('runtime\provider-profiles.mjs', 'scripts\profile-token-set.ps1')) {
    Backup-IfExists $rel
    Copy-Item -LiteralPath (Join-Path $kit "files\$rel") -Destination (Join-Path $PluginDir $rel) -Force
    Write-Host "installed: $rel"
}
# 2) Existing whale files: apply unified diffs (needs git on PATH).
$git = Get-Command git -ErrorAction SilentlyContinue
if (-not $git) { throw 'git not found on PATH; it is needed to apply the .diff files. See CHANGES.md for the manual route.' }
foreach ($rel in @('runtime\dispatcher.mjs', 'desktop\ui\account-view.js', 'desktop\ui\widget.html', 'desktop\ui\dashboard.js')) {
    $diff = Join-Path $kit "files\$($rel -replace '\\','/').diff"
    Push-Location $PluginDir
    try {
        git apply --check $diff 2>$null
        if ($LASTEXITCODE -eq 0) {
            Backup-IfExists $rel
            git apply $diff
            if ($LASTEXITCODE -ne 0) { throw "git apply failed for $rel" }
            Write-Host "patched: $rel"
        } else {
            git apply -R --check $diff 2>$null
            if ($LASTEXITCODE -eq 0) { Write-Host "already patched, skipped: $rel" }
            else { throw "diff does not apply to $rel (whale version changed?). Port the hunks manually per CHANGES.md." }
        }
    } finally { Pop-Location }
}
Write-Host 'Done. Restart the whale widget so the main process reloads dispatcher.mjs (the panel UI reloads by itself).'
