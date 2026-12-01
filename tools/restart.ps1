# Restart WT Camo: stops the running run.py and starts it again in a hidden window.
# All paths are derived from the script location, so it works from any folder.
# NOTE: keep this file ASCII-only: Windows PowerShell 5.1 reads BOM-less files as ANSI.
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { Write-Error "No .venv found - run start.bat once first."; exit 1 }
$data = Join-Path $root 'data'
New-Item -ItemType Directory -Force $data | Out-Null

# Stop whatever listens on the app port (works for start.bat instances too: their
# command line is relative, so matching on the path alone is not enough).
$port = 8791
$cfgFile = Join-Path $root 'config.json'
if (Test-Path $cfgFile) {
    try { $port = [int]((Get-Content $cfgFile -Raw | ConvertFrom-Json).port) } catch {}
}
Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.ExecutablePath -like "$root*" -and $_.CommandLine -like '*run.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
    Where-Object { $_.CommandLine -like "*$root*start.bat*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1
Start-Process -FilePath $py -ArgumentList 'run.py' -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $data 'server.log') -RedirectStandardError (Join-Path $data 'server.err.log')
