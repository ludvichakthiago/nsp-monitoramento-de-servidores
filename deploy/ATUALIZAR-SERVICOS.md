# Serviços Windows e reinício pelo portal

Atualização preparada no projeto local. Não reinicia serviços de produção automaticamente. O reinício no portal exige confirmação e revalida o administrador no AD. O agente verifica assinatura, origem, validade, repetição e o perfil do servidor.

## Perfis

- 9 — Spooler, 4020, 5020.
- 117 — vivacevivaceconnectfrontend.exe, VivaceWebViewerBackend e MongoDB, com teste e reinício individual.
- O Vivace Frontend é opcional: pode ficar parado. Backend e MongoDB continuam essenciais.
- 115 — mPacs-DicomServer1 até mPacs-DicomServer6 com teste e reinício. mPacs-DicomWEB e mPacs-DicomWeb2 são opcionais e aparecem apenas para visualização.

O perfil aceita o nome interno ou uma correspondência exata e única do nome de exibição. Se um nome não existir, aparece como não encontrado e não permite reiniciar. Os serviços do perfil são essenciais para os alertas, exceto os declarados opcionais.

O Spooler fica fora dos demais servidores, inclusive agentes antigos consultados pelo hub.

## TI03 — enviar para o hub

```powershell
Set-Location PROJECT_DIR
scp app.py print_actions.py monitor_core.py windows_services.py ti@192.0.2.40:/home/ti/monitor-hub/
scp static/app.js static/index.html static/styles.css ti@192.0.2.40:/home/ti/monitor-hub/static/
```

## SRVD40 — instalar

```bash
sudo cp /home/ti/monitor-hub/{app.py,print_actions.py,monitor_core.py,windows_services.py} /opt/hnsp-monitor/
sudo cp /home/ti/monitor-hub/static/{app.js,index.html,styles.css} /opt/hnsp-monitor/static/
sudo systemctl restart hnsp-monitor-web
```

No arquivo Nginx existente, aumente apenas o tempo de espera dos comandos. Preserve as outras configurações locais.

```bash
sudo cp /etc/nginx/sites-available/hnsp-monitor /etc/nginx/sites-available/hnsp-monitor.backup-servicos
sudo sed -i 's/proxy_read_timeout 20s;/proxy_read_timeout 60s;/' /etc/nginx/sites-available/hnsp-monitor
sudo nginx -t && sudo systemctl reload nginx
```

## Servidor Exemplo A — primeiro

Copie de TI03 os seis arquivos abaixo para C:\hnsp-monitor, substituindo os existentes. Guarde uma cópia da versão anterior.

- app.py
- print_actions.py
- monitor_core.py
- windows_services.py
- windows_agent.py
- service_access.py

Mantenha o start-windows.ps1 existente, incluindo IP, nome, interface e chave. O 9 reutiliza a chave e a habilitação do controle de impressão já funcionando. A conta da tarefa API precisa conservar os privilégios de administração de serviços.

No PowerShell como administrador, uma linha por vez:

```powershell
Stop-ScheduledTask -TaskName 'HNSP-Monitor-API'
Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalAddress, OwningProcess
```

Se a porta continuar ocupada, verifique o processo pelo ID antes de iniciar outra API. A tarefa pode ter deixado um processo Python antigo. Não encerre processos sem confirmar que pertencem ao agente.

Quando a porta estiver livre:

```powershell
Start-ScheduledTask -TaskName 'HNSP-Monitor-API'
Invoke-RestMethod -TimeoutSec 8 'http://192.0.2.9:8765/api/health'
```

Espere cerca de 15 segundos para os estados dos serviços. Ctrl+F5 no portal.

## Servidores 117 e 115

Copie os mesmos seis arquivos para C:\hnsp-monitor em cada servidor. Preserve os respectivos start-windows.ps1 e todas as configurações existentes.

Gere uma chave diferente para cada servidor no SRVD40:

```bash
python3 -c 'import secrets; print(secrets.token_hex(32))'
sudoedit /etc/hnsp-monitor-auth.env
```

Acrescente no arquivo do hub:

```ini
MONITOR_SERVICE_ACTION_KEY_SRV117=CHAVE_DO_117
MONITOR_SERVICE_ACTION_KEY_SRV115=CHAVE_DO_115
```

Em cada start-windows.ps1, antes de executar Python, acrescente:

```powershell
$env:MONITOR_SERVICE_ACTIONS_ENABLED = '1'
$env:MONITOR_SERVICE_ACTION_KEY = 'CHAVE_DESTE_SERVIDOR'
$env:MONITOR_PRINT_HUB_IP = '192.0.2.40'
```

As chaves do agente e do hub devem coincidir. Não as envie no chat. Não é necessário habilitar os controles de impressão no 115 ou 117.

Confirme que a conta da tarefa HNSP-Monitor-API pode reiniciar esses serviços. Para uma conta administrativa já configurada, habilite Executar com privilégios mais altos no Agendador de Tarefas. Restrinja a escrita no código e nas chaves aos administradores e à conta da tarefa.

Reinicie cada tarefa API com o mesmo procedimento do 9, conferindo a porta livre, e depois o hub:

```bash
sudo systemctl restart hnsp-monitor-web
```

## Diagnóstico da instabilidade do 9

As tarefas Running e o resultado 267009 (0x41301) indicam tarefa em execução. A porta aberta não comprova resposta da aplicação.

A API atualizada lê um cache de serviços renovado em segundo plano a cada 15 segundos. Uma consulta travada ao Windows passa a produzir estado desconhecido após 60 segundos, sem executar essa consulta dentro de cada requisição do painel. O hub aguarda até oito segundos pelo agente e registra falhas de consulta. Isso reduz pontos de bloqueio, mas a causa específica do incidente depende de observar a falha no servidor.

No SRVD40, execute durante o problema:

```bash
curl -sS --max-time 10 -o /dev/null -w 'health HTTP=%{http_code} tempo=%{time_total}s\n' http://192.0.2.9:8765/api/health
curl -sS --max-time 10 -o /dev/null -w 'overview HTTP=%{http_code} tempo=%{time_total}s\n' http://192.0.2.9:8765/api/overview
sudo journalctl -u hnsp-monitor-web --since '10 minutes ago' --no-pager -n 80
```

A auditoria das ações continua na tabela print_actions dos bancos do hub e dos agentes. Para reinício de serviços, a coluna printer armazena o identificador do serviço, mantendo o formato do banco existente.
