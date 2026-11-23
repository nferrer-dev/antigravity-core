param(
    [int]$Port = 3000,
    [int]$HealthTimeoutSec = 15,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$allPids = @(
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        Where-Object { $_ -and $_ -gt 4 }
)
$killPids = @()
$skippedPids = @()
foreach ($targetPid in $allPids) {
    $proc = Get-CimInstance Win32_Process -Filter ("ProcessId = " + [int]$targetPid) -ErrorAction SilentlyContinue
    $cmdLine = if ($proc -and $proc.CommandLine) { [string]$proc.CommandLine } else { '' }
    if ($cmdLine -match '(?i)(antigravity|remote-control|phone)') {
        $killPids += $targetPid
    } else {
        $skippedPids += $targetPid
    }
}
if ($DryRun) {
    Write-Output ("DRY_RUN port=" + $Port + " listener_pids=" + ($killPids -join ',') + " skipped_pids=" + ($skippedPids -join ','))
    exit 0
}
foreach ($targetPid in $killPids) {
    Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
}
$healthReady = $false
if ($killPids.Count -gt 0 -and $HealthTimeoutSec -gt 0) {
    $deadline = [DateTime]::UtcNow.AddSeconds($HealthTimeoutSec)
    $healthUrl = "http://127.0.0.1:$Port/health"
    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 500
        try {
            $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500) {
                $healthReady = $true
                break
            }
        } catch {
            # Wait for background watchdog respawn until bounded deadline
        }
    }
}
Write-Output ("TERMINATED port=" + $Port + " count=" + $killPids.Count + " skipped_pids=" + ($skippedPids -join ',') + " health_ready=" + $healthReady.ToString().ToLowerInvariant())
exit 0
