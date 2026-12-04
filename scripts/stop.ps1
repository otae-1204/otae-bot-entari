# Stop the bot of this checkout (bot.py, and watchfiles from start-reload.bat) gracefully:
# Ctrl+C to its console first so Entari runs its Cleanup hooks (close clients, flush cache writes),
# then Stop-Process -Force for whatever is still running after the grace period.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.

param([int]$GraceSeconds = 20)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $project '.venv\Scripts\python.exe'
$helper = Join-Path $PSScriptRoot 'ops\send_ctrl_c.py'

function Get-BotProcesses {
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^python(\.exe)?$' -and $_.CommandLine -and (
            (($_.ExecutablePath -like ($project + '*')) -and ($_.CommandLine -match 'bot\.py')) -or
            ($_.CommandLine -like ('*' + $project + '*watchfiles.exe*bot.py*'))
        )
    }
}

$targets = @(Get-BotProcesses)
if (-not $targets) { Write-Host '[INFO] No bot-entari process found.'; exit 0 }
Write-Host '[INFO] Stopping bot-entari processes:'
$targets | Select-Object ProcessId, CommandLine | Format-List

# watchfiles first when present: Ctrl+C reaches every process on that console anyway.
$root = $targets | Where-Object { $_.CommandLine -match 'watchfiles' } | Select-Object -First 1
if (-not $root) { $root = $targets[0] }
$sent = $false
if (Test-Path $python) {
    & $python $helper $root.ProcessId
    $sent = ($LASTEXITCODE -eq 0)
}
if ($sent) {
    Write-Host "[INFO] Sent Ctrl+C; waiting up to $GraceSeconds s for cleanup..."
    $deadline = (Get-Date).AddSeconds($GraceSeconds)
    # Wait for bot.py itself; a watchfiles left behind (it may have inherited "ignore Ctrl+C") holds
    # no state and is stopped below.
    while ((Get-Date) -lt $deadline -and (Get-BotProcesses | Where-Object { $_.CommandLine -notmatch 'watchfiles' })) {
        Start-Sleep -Milliseconds 500
    }
} else {
    Write-Host '[WARN] Could not send Ctrl+C (no console to attach to); stopping forcefully.'
}

$left = @(Get-BotProcesses)
if ($left) {
    if ($sent -and ($left | Where-Object { $_.CommandLine -notmatch 'watchfiles' })) {
        Write-Host '[WARN] Still running after the grace period; stopping forcefully.'
    }
    foreach ($p in $left) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
    $left = @(Get-BotProcesses)
    if ($left) {
        Write-Host '[ERROR] Some processes are still running:'
        $left | Select-Object ProcessId, CommandLine | Format-List
        exit 1
    }
}
Write-Host '[INFO] Stopped.'
exit 0
