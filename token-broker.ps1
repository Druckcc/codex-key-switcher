# token-broker.ps1 - called by Codex (via the auth command in config.toml) when it
# needs the API key for the active profile. Reads the DPAPI-encrypted token file
# written by switcher.py, decrypts it with the current Windows user's DPAPI key,
# and writes the plain key to stdout. Nothing is logged.
param([Parameter(Mandatory = $true)][string]$TokenFile)
$ErrorActionPreference = 'Stop'
# DPAPI type may be unavailable until the assembly is loaded (Windows PowerShell 5.1).
if (-not ('System.Security.Cryptography.ProtectedData' -as [type])) {
    try { Add-Type -AssemblyName System.Security -ErrorAction Stop } catch { }
}
if (-not ('System.Security.Cryptography.ProtectedData' -as [type])) {
    try { Add-Type -AssemblyName System.Security.Cryptography.ProtectedData -ErrorAction Stop } catch { }
}
$encrypted = [Convert]::FromBase64String((Get-Content -LiteralPath $TokenFile -Raw).Trim())
$bytes = [Security.Cryptography.ProtectedData]::Unprotect($encrypted, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
[Console]::Out.Write([Text.Encoding]::UTF8.GetString($bytes))
