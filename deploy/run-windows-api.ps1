# Scheduled API entry point. Keep the server configuration in start-windows.ps1.
$ErrorActionPreference = 'Stop'
$projectPath = Split-Path -Parent $PSScriptRoot
$logPath = Join-Path $projectPath 'data\api-start.log'
$transcribing = $false
try {
    New-Item -ItemType Directory -Path (Join-Path $projectPath 'data') -Force | Out-Null
    Start-Transcript -Path $logPath -Append | Out-Null
    $transcribing = $true
    Write-Output ("[{0}] API direct start as {1}" -f (Get-Date -Format o), [Security.Principal.WindowsIdentity]::GetCurrent().Name)
    $startPath = Join-Path $PSScriptRoot 'start-windows.ps1'
    $env:PYTHONUNBUFFERED = '1'
    Write-Output ("[{0}] Calling {1}" -f (Get-Date -Format o), $startPath)
    # Invoke the same script used successfully from the administrative console.
    # Continue on native stderr so warnings do not end the supervising script.
    $ErrorActionPreference = 'Continue'
    & $startPath
    $apiExitCode = $LASTEXITCODE
    Write-Output ("[{0}] API exited: {1}" -f (Get-Date -Format o), $apiExitCode)
    exit $apiExitCode
} catch {
    Write-Error -Message $_.Exception.Message -ErrorAction Continue
    try { Add-Content -LiteralPath $logPath -Value $_.Exception.Message } catch {}
    exit 1
} finally {
    if ($transcribing) { Stop-Transcript -ErrorAction SilentlyContinue | Out-Null }
}
