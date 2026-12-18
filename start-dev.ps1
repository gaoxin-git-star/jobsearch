$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
Start-Process powershell.exe -ArgumentList "-NoExit", "-Command", "Set-Location -LiteralPath '$backend'; python -m uvicorn main:app --host 127.0.0.1 --port 8080"
Write-Host "职位雷达已启动: http://localhost:8080"
Write-Host "健康检查: http://localhost:8080/api/health"
