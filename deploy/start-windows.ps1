$ErrorActionPreference = 'Stop'
$projectPath = Split-Path -Parent $PSScriptRoot
$env:MONITOR_SERVER_NAME = 'Servidor Exemplo C'
$env:MONITOR_SERVER_IP = '192.0.2.50'
$env:MONITOR_BIND = '192.0.2.50'
$env:MONITOR_DB_PATH = Join-Path $projectPath 'data\metrics.sqlite'
# Consulte Get-NetAdapter e ajuste para o nome real da interface.
$env:MONITOR_NET_IFACE = 'Ethernet'
Set-Location -LiteralPath $projectPath
if ($args[0] -eq 'collector') {
    & "$projectPath\.venv\Scripts\python.exe" "$projectPath\collector.py"
} else {
    & "$projectPath\.venv\Scripts\python.exe" "$projectPath\windows_agent.py"
}
exit $LASTEXITCODE
