$ErrorActionPreference = 'Stop'
$projectPath = Split-Path -Parent $PSScriptRoot
$env:MONITOR_SERVER_NAME = 'Servidor de aplicação exemplo'
$env:MONITOR_SERVER_IP = '198.51.100.117'
$env:MONITOR_BIND = '198.51.100.117'
$env:MONITOR_DB_PATH = Join-Path $projectPath 'data\metrics.sqlite'
$env:MONITOR_NET_IFACE = 'Ethernet'
$env:MONITOR_WINDOWS_SERVICES = 'vivacevivaceconnectfrontend.exe,VivaceWebViewerBackend,MongoDB'
$env:MONITOR_CRITICAL_SERVICES = 'VivaceWebViewerBackend,MongoDB'
$env:MONITOR_MEMORY_SERVICE = 'VivaceWebViewerBackend'
$env:MONITOR_MEMORY_LIMIT_MIB = '8192'

Set-Location -LiteralPath $projectPath
if ($args[0] -eq 'collector') {
    & "$projectPath\.venv\Scripts\python.exe" "$projectPath\collector.py"
} else {
    & "$projectPath\.venv\Scripts\python.exe" "$projectPath\windows_agent.py"
}
exit $LASTEXITCODE
