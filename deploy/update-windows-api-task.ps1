#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$taskName = 'HNSP-Monitor-API'
$projectPath = Split-Path -Parent $PSScriptRoot
$entryPath = Join-Path $PSScriptRoot 'run-windows-api.ps1'
if (-not (Test-Path -LiteralPath $entryPath)) {
    throw 'Copie run-windows-api.ps1 para a mesma pasta antes de continuar.'
}
$task = Get-ScheduledTask -TaskName $taskName
$backupPath = Join-Path $PSScriptRoot ('HNSP-Monitor-API-{0}.xml' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
Export-ScheduledTask -TaskName $taskName | Set-Content -LiteralPath $backupPath -Encoding UTF8
$credential = Get-Credential -UserName $task.Principal.UserId -Message 'Confirme a senha da conta administrativa que executara a API, mesmo sem sessao aberta.'
if ($null -eq $credential) { throw 'Configuracao cancelada.' }
$task.Principal = New-ScheduledTaskPrincipal -UserId $credential.UserName -LogonType Password -RunLevel Highest
$powershellPath = Join-Path $PSHOME 'powershell.exe'
$task.Actions = @(New-ScheduledTaskAction -Execute $powershellPath -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -File "{0}"' -f $entryPath) -WorkingDirectory $projectPath)
$task.Triggers = @(New-ScheduledTaskTrigger -AtStartup)
Set-ScheduledTask -InputObject $task -User $credential.UserName -Password $credential.GetNetworkCredential().Password | Out-Null
Remove-Variable credential
Write-Output "Tarefa atualizada. Backup em $backupPath"
Write-Output 'Encerre a API manual com Ctrl+C e inicie HNSP-Monitor-API pelo Agendador.'
