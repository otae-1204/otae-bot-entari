$ErrorActionPreference = "Stop"
$ProjectDir = Resolve-Path (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "..")
Set-Location $ProjectDir

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}

$Python = Join-Path $ProjectDir ".venv\Scripts\python.exe"
& $Python -m pip install --upgrade pip
& $Python -m pip install -r requirements.txt

# Afterglow render-server (draws most cards): the prebuilt bundle pinned in
# scripts\render-server\bundle.json, unpacked into data\render-server\bin\. Needs Node >= 24.4.1.
& $Python scripts\render-server\fetch_render_server.py
if ($LASTEXITCODE -ne 0) {
    Write-Host "[WARN] render-server bundle not installed (see above); cards will answer 'render service unavailable' until it is." -ForegroundColor Yellow
}
$MinNode = [version]"24.4.1"
$NodeCommand = Get-Command node -ErrorAction SilentlyContinue
if (-not $NodeCommand) {
    Write-Host "[WARN] node is not on PATH. The render-server needs Node.js >= $MinNode (https://nodejs.org);" -ForegroundColor Yellow
    Write-Host "       install it, or pass -Node <path to node.exe> to scripts\render-server\render-server.ps1." -ForegroundColor Yellow
} else {
    $NodeVersion = (& $NodeCommand.Source --version).Trim().TrimStart("v")
    if ([version]$NodeVersion -lt $MinNode) {
        Write-Host "[WARN] Node $NodeVersion at $($NodeCommand.Source) is too old for the render-server; need >= $MinNode." -ForegroundColor Yellow
    }
}

Write-Host "Setup finished. Start the render-server: .\scripts\render-server-start.bat (restart it after an upgrade)" -ForegroundColor Green
Write-Host "Then the bot: .\scripts\start.bat" -ForegroundColor Green
