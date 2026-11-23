$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$py = Join-Path $PSScriptRoot 'telemetry_append.py'
if ([Console]::IsInputRedirected) { [Console]::In.ReadToEnd() | & python -S $py --harness antigravity @args } else { & python -S $py --harness antigravity @args }
exit $LASTEXITCODE
