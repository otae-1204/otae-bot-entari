# Afterglow render-server for otae-bot: a long-lived process next to the bot (like LLBot).
#
#   render-server.ps1 -Action run      supervise in this window: start node, restart it 5 s after it exits
#   render-server.ps1 -Action start    the scheduled task if installed (render-server-task.ps1), else `run` in a new window
#   render-server.ps1 -Action stop     stop node and its supervisor
#   render-server.ps1 -Action status   processes and GET /health
#
# Config: data\render-server\render-server.config.json, copied from render-server.config.example.json
# on first use; paths in it are relative to that file. Logs: data\render-server\logs\.
# Runs the prebuilt bundle pinned in bundle.json, unpacked by scripts\setup.ps1 (fetch_render_server.py)
# into data\render-server\bin\<commit>\. -Upstream <Afterglow-Frame checkout> runs a source build
# instead (pnpm install; pnpm --filter @afterglow/render-server... build).
# See docs\operations\render_server.md. ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.

param(
    [ValidateSet('run', 'start', 'stop', 'status')]
    [string]$Action = 'status',
    [string]$Upstream,
    [string]$Node,
    [string]$TaskName = 'otae-render-server'
)

$ErrorActionPreference = 'Stop'
$script:Supervising = $false
$Project = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$RuntimeDir = Join-Path $Project 'data\render-server'
$Config = Join-Path $RuntimeDir 'render-server.config.json'
$Template = Join-Path $PSScriptRoot 'render-server.config.example.json'
$StopFlag = Join-Path $RuntimeDir 'stop.flag'
$LogDir = Join-Path $RuntimeDir 'logs'
$Marker = "--otae-render-server=$Config"
$MinNode = [version]'24.4.1'
$ReservedFrom = 49152
$LogDays = 14
$RestartDelay = 5

if ($Upstream) {
    $Main = Join-Path $Upstream 'apps\render-server\dist\main.js'
    $MissingHint = "build the render-server in $Upstream first."
} else {
    $Pin = Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot 'bundle.json') | ConvertFrom-Json
    $Main = Join-Path $Project "data\render-server\bin\$($Pin.commit)\dist\main.js"
    $MissingHint = 'run scripts\setup.ps1 (or .venv\Scripts\python.exe scripts\render-server\fetch_render_server.py) to install the pinned bundle.'
}

function Write-Info([string]$Text) { Write-Host "[INFO] $Text" }
function Write-Log([string]$File, [string]$Text) {
    $line = '[' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + "] $Text`r`n"
    [System.IO.File]::AppendAllText($File, $line, (New-Object System.Text.UTF8Encoding($false)))
}
function Fail([string]$Text) {
    Write-Host "[ERROR] $Text" -ForegroundColor Red
    # Under the scheduled task nobody sees the console: keep the reason in the supervisor log.
    if ($script:Supervising -and (Test-Path $LogDir)) { Write-Log (Join-Path $LogDir 'supervisor.log') "error: $Text" }
    exit 1
}

function Read-ServerConfig {
    New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
    if (-not (Test-Path $Config)) {
        Copy-Item $Template $Config
        Write-Info "Created $Config from the template."
    }
    $json = Get-Content -Raw -Encoding UTF8 $Config | ConvertFrom-Json
    $port = 50177
    if ($null -ne $json.port) { $port = [int]$json.port }
    $hostName = '127.0.0.1'
    if ($json.host) { $hostName = [string]$json.host }
    return @{ Port = $port; Host = $hostName }
}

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

function Resolve-Node {
    $path = $Node
    if (-not $path) {
        $path = Find-Node
        if (-not $path) { Fail 'node not found on PATH or in the usual install folders (need Node >= 24.4.1); pass -Node <path to node.exe>.' }
    }
    $raw = (& $path --version).Trim().TrimStart('v')
    if ([version]$raw -lt $MinNode) { Fail "Node $raw at $path is too old; need >= $MinNode." }
    return $path
}

function Get-ServerProcesses {
    Get-CimInstance Win32_Process -Filter "Name = 'node.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($Marker) }
}

function Get-SupervisorProcesses {
    $script = Join-Path $PSScriptRoot 'render-server.ps1'
    Get-CimInstance Win32_Process |
        Where-Object {
            $_.Name -match '^(powershell|pwsh)(\.exe)?$' -and $_.CommandLine -and
            $_.CommandLine.Contains($script) -and $_.CommandLine -match '-Action\s+run' -and $_.ProcessId -ne $PID
        }
}

function Get-Health([hashtable]$Server) {
    # WebRequest with no proxy: Invoke-RestMethod in Windows PowerShell 5.1 would use the system proxy.
    $target = $Server.Host
    if ($target -eq '0.0.0.0') { $target = '127.0.0.1' }
    $request = [System.Net.WebRequest]::Create("http://${target}:$($Server.Port)/health")
    $request.Proxy = $null
    $request.Timeout = 2000
    try {
        $response = $request.GetResponse()
        try {
            $reader = New-Object System.IO.StreamReader($response.GetResponseStream(), [System.Text.Encoding]::UTF8)
            return $reader.ReadToEnd()
        } finally { $response.Close() }
    } catch { return $null }
}

function Invoke-Run {
    $script:Supervising = $true
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $server = Read-ServerConfig
    if ($server.Port -ge $ReservedFrom) { Fail "Port $($server.Port) is in Windows' dynamic range ($ReservedFrom-65535); pick one below, e.g. 41770." }
    $nodePath = Resolve-Node
    if (-not (Test-Path $Main)) { Fail "$Main not found; $MissingHint" }
    if (Get-ServerProcesses) { Fail 'render-server is already running; use -Action stop first.' }
    if (Get-NetTCPConnection -LocalPort $server.Port -State Listen -ErrorAction SilentlyContinue) {
        Fail "Port $($server.Port) is already in use by another process."
    }
    Remove-Item $StopFlag -ErrorAction SilentlyContinue
    Get-ChildItem $LogDir -Filter '*.log' | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$LogDays) } |
        Remove-Item -ErrorAction SilentlyContinue
    $supervisorLog = Join-Path $LogDir 'supervisor.log'
    $env:AFTERGLOW_RENDER_CONFIG = $Config
    while ($true) {
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
        $out = Join-Path $LogDir "render-server-$stamp.out.log"
        $err = Join-Path $LogDir "render-server-$stamp.err.log"
        Write-Log $supervisorLog "start: $nodePath $Main (port $($server.Port))"
        Write-Info "render-server starting on $($server.Host):$($server.Port); log $out"
        $process = Start-Process -FilePath $nodePath -ArgumentList @("`"$Main`"", "`"$Marker`"") `
            -WorkingDirectory $RuntimeDir -RedirectStandardOutput $out -RedirectStandardError $err `
            -NoNewWindow -PassThru
        # Touch the handle now: without it ExitCode stays empty after the process is gone.
        $null = $process.Handle
        $process.WaitForExit()
        Write-Log $supervisorLog "exit: code $($process.ExitCode)"
        if (Test-Path $StopFlag) {
            Remove-Item $StopFlag -ErrorAction SilentlyContinue
            Write-Info 'render-server stopped.'
            break
        }
        Write-Info "render-server exited with code $($process.ExitCode); restarting in $RestartDelay s"
        Start-Sleep -Seconds $RestartDelay
    }
}

function Invoke-Start {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        Start-ScheduledTask -TaskName $TaskName
        Write-Info "Started scheduled task $TaskName."
        return
    }
    if (Get-ServerProcesses) { Fail 'render-server is already running.' }
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Action', 'run')
    if ($Upstream) { $arguments += @('-Upstream', "`"$Upstream`"") }
    if ($Node) { $arguments += @('-Node', "`"$Node`"") }
    Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -WorkingDirectory $Project -WindowStyle Minimized
    Write-Info 'render-server starting in a new window.'
}

function Invoke-Stop {
    New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
    Set-Content -Path $StopFlag -Value 'stop' -Encoding ASCII
    $targets = @(Get-ServerProcesses)
    if (-not $targets) { Write-Info 'No render-server process found.' }
    foreach ($p in $targets) {
        Write-Info "Stopping render-server (pid $($p.ProcessId))"
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    # The supervisor sees the flag and leaves its loop; give it a moment, then make sure.
    for ($i = 0; $i -lt 20 -and (Get-SupervisorProcesses); $i++) { Start-Sleep -Milliseconds 500 }
    foreach ($p in @(Get-SupervisorProcesses)) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $StopFlag -ErrorAction SilentlyContinue
    if (Get-ServerProcesses) { Fail 'render-server is still running.' }
    Write-Info 'Stopped.'
}

function Invoke-Status {
    $server = Read-ServerConfig
    $servers = @(Get-ServerProcesses)
    $supervisors = @(Get-SupervisorProcesses)
    Write-Info "render-server processes: $($servers.Count); supervisors: $($supervisors.Count)"
    $servers | Select-Object ProcessId, CommandLine | Format-List
    $health = Get-Health $server
    if ($health) { Write-Info "health: $health" } else { Write-Host "[WARN] http://$($server.Host):$($server.Port)/health is not answering" }
}

switch ($Action) {
    'run' { Invoke-Run }
    'start' { Invoke-Start }
    'stop' { Invoke-Stop }
    'status' { Invoke-Status }
}
