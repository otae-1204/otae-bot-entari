# Register (or remove) the scheduled task that runs the Afterglow render-server at boot.
#
#   render-server-task.ps1 [-Node C:\...\node.exe] [-Upstream D:\otae\Afterglow-Frame]   install and start
#   render-server-task.ps1 -Uninstall                                                    stop and remove
#
# Without -Upstream the task runs the prebuilt bundle pinned in bundle.json (installed by
# scripts\setup.ps1); the pin is read at every start, so an upgrade needs no re-registration.
# -Upstream pins a source build in an Afterglow-Frame checkout instead.
#
# Run from an elevated PowerShell (a boot trigger needs administrator rights). The task runs as the
# current user whether or not anyone is logged on (S4U: no password stored, local resources only),
# at normal priority, with no time limit; render-server.ps1 -Action run supervises node and restarts
# it, and the task itself is restarted if the supervisor dies. ASCII only (Windows PowerShell 5.1).

param(
    [switch]$Uninstall,
    [string]$Upstream,
    [string]$Node,
    [string]$TaskName = 'otae-render-server'
)

$ErrorActionPreference = 'Stop'
$Script = Join-Path $PSScriptRoot 'render-server.ps1'
$Project = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not (New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host '[ERROR] Run this from an elevated (administrator) PowerShell.' -ForegroundColor Red
    exit 1
}

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        & $Script -Action stop -TaskName $TaskName
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[INFO] Removed scheduled task $TaskName."
    } else {
        Write-Host "[INFO] No scheduled task $TaskName."
    }
    exit 0
}

if ($Upstream) { $Upstream = (Resolve-Path $Upstream).Path }
# node.exe from PATH, else the usual install places (services often run without node on PATH).
function Find-Node {
    $found = Get-Command node -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    # (base folder, path under it); a base that is not set (e.g. a task without a profile) is skipped.
    $places = @(
        @($env:ProgramFiles, 'nodejs\node.exe'),
        @(${env:ProgramFiles(x86)}, 'nodejs\node.exe'),
        @($env:LOCALAPPDATA, 'Programs\nodejs\node.exe'),
        @($env:NVM_SYMLINK, 'node.exe'),
        @('C:\Services\node', 'node.exe')
    )
    foreach ($place in $places) {
        if (-not $place[0]) { continue }
        $candidate = Join-Path $place[0] $place[1]
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return $null
}

if (-not $Node) {
    $Node = Find-Node
    if (-not $Node) { Write-Host '[ERROR] node not found on PATH or in the usual install folders; pass -Node <path to node.exe>.' -ForegroundColor Red; exit 1 }
}
# The task runs without this session's PATH: pin absolute paths now.
$arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$Script`" -Action run -Node `"$Node`" -TaskName `"$TaskName`""
if ($Upstream) { $arguments += " -Upstream `"$Upstream`"" }

$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arguments -WorkingDirectory $Project
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType S4U -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
# Task Scheduler defaults to priority 7 (below normal), which slows every render.
$settings.Priority = 5

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description 'Afterglow render-server for otae-bot (scripts\render-server)' -Force | Out-Null
Write-Host "[INFO] Registered scheduled task $TaskName (at startup, as $($identity.Name))."

& $Script -Action stop -TaskName $TaskName
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 5
& $Script -Action status -TaskName $TaskName
