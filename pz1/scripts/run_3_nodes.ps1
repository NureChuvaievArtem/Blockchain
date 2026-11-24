param(
    [int]$Difficulty = 3
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

$DataDir = Join-Path $Root "data"
if (Test-Path $DataDir) {
    Remove-Item -Recurse -Force $DataDir
}
New-Item -ItemType Directory -Path $DataDir | Out-Null

$p1 = Start-Process -FilePath $Python -ArgumentList "-m", "src.node", "--port", "5001", "--difficulty", "$Difficulty", "--peers", "http://127.0.0.1:5002,http://127.0.0.1:5003" -WorkingDirectory $Root -PassThru -NoNewWindow
$p2 = Start-Process -FilePath $Python -ArgumentList "-m", "src.node", "--port", "5002", "--difficulty", "$Difficulty", "--peers", "http://127.0.0.1:5001,http://127.0.0.1:5003" -WorkingDirectory $Root -PassThru -NoNewWindow
$p3 = Start-Process -FilePath $Python -ArgumentList "-m", "src.node", "--port", "5003", "--difficulty", "$Difficulty", "--peers", "http://127.0.0.1:5001,http://127.0.0.1:5002" -WorkingDirectory $Root -PassThru -NoNewWindow

Write-Host "Started 3 blockchain nodes on ports 5001, 5002, 5003 (PIDs: $($p1.Id), $($p2.Id), $($p3.Id))."
Write-Host "Press Enter to stop all nodes..."
Read-Host | Out-Null

foreach ($p in @($p1, $p2, $p3)) {
    if (-not $p.HasExited) {
        Stop-Process -Id $p.Id -Force
    }
}
Write-Host "All nodes stopped."
