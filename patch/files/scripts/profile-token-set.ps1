param([Parameter(Mandatory = $true)][string]$Target)
$ErrorActionPreference = 'Stop'
# Reads one API key from stdin, DPAPI-encrypts it (CurrentUser scope, same
# format scripts/provider-token.ps1 decrypts) and writes base64 to $Target.
# The plaintext is never echoed, logged, or written anywhere else.
if (-not ('System.Security.Cryptography.ProtectedData' -as [type])) {
    try { Add-Type -AssemblyName System.Security -ErrorAction Stop } catch { }
}
if (-not ('System.Security.Cryptography.ProtectedData' -as [type])) {
    try { Add-Type -AssemblyName System.Security.Cryptography.ProtectedData -ErrorAction Stop } catch { }
}
$plain = [Console]::In.ReadToEnd()
$plain = $plain.TrimEnd("`r", "`n")
if ([string]::IsNullOrWhiteSpace($plain)) { throw 'empty key' }
$bytes = [Text.Encoding]::UTF8.GetBytes($plain)
$encrypted = [Security.Cryptography.ProtectedData]::Protect($bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
$dir = Split-Path -Parent $Target
if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
[IO.File]::WriteAllText($Target, [Convert]::ToBase64String($encrypted))
