# Controle de impressão — Servidor Exemplo A

As ações ficam desabilitadas até configurar os dois lados. Limpar fila remove os trabalhos encontrados apenas na impressora selecionada; trabalhos enviados depois da consulta podem permanecer. Reiniciar Spooler afeta todas as impressoras, sem apagar automaticamente as filas. Falhas podem ocorrer depois de uma remoção parcial: confira o servidor antes de repetir.

## TI03 — enviar arquivos

Execute no PowerShell da sua máquina, na pasta do projeto:

```powershell
Set-Location PROJECT_DIR
scp app.py print_actions.py ti@192.0.2.40:/home/ti/monitor-hub/
scp static/app.js static/index.html ti@192.0.2.40:/home/ti/monitor-hub/static/
```

Copie também **app.py e print_actions.py** para `C:\hnsp-monitor` no Servidor Exemplo A, substituindo app.py. Os outros arquivos do agente permanecem necessários.

## SRVD40 — instalar e gerar a chave

```bash
sudo cp /home/ti/monitor-hub/{app.py,print_actions.py} /opt/hnsp-monitor/
sudo cp /home/ti/monitor-hub/static/{app.js,index.html} /opt/hnsp-monitor/static/
python3 -c 'import secrets; print(secrets.token_hex(32))'
sudoedit /etc/hnsp-monitor-auth.env
```

Guarde a chave gerada e acrescente ao arquivo (não envie a chave no chat):

```ini
MONITOR_PRINT_SERVER_ID=node-dc
MONITOR_PRINT_ACTION_KEY=COLE_A_CHAVE_GERADA
```

```bash
sudo systemctl restart hnsp-monitor-web
```

## Servidor Exemplo A — PowerShell como Administrador

No `C:\hnsp-monitor\deploy\start-windows.ps1`, antes de executar Python, acrescente:

```powershell
$env:MONITOR_PRINT_ACTIONS_ENABLED = '1'
$env:MONITOR_PRINT_ACTION_KEY = 'COLE_A_MESMA_CHAVE'
$env:MONITOR_PRINT_HUB_IP = '192.0.2.40'
```

A conta da tarefa **HNSP-Monitor-API** precisa ter permissão para gerenciar as impressoras e reiniciar o Spooler. Se já usa uma conta administrativa, marque **Executar com privilégios mais altos** nas propriedades da tarefa, no Agendador. Não é necessário elevar a tarefa Collector. Restrinja a leitura e alteração do script e da chave aos administradores e à conta da tarefa; quem consegue alterar código executado elevado tem controle administrativo da máquina.

Depois:

```powershell
Stop-ScheduledTask -TaskName 'HNSP-Monitor-API'
Start-ScheduledTask -TaskName 'HNSP-Monitor-API'
```

Mantenha a regra de firewall permitindo TCP 8765 apenas de 192.0.2.40. Não habilite estas opções nos demais agentes. Atualize a página com Ctrl+F5: a linha de cada impressora terá **Limpar fila** e o painel terá **Reiniciar Spooler**. Ambos pedem confirmação.

O hub revalida o grupo no AD a cada ação e exige sessão + CSRF. O agente verifica origem, assinatura HMAC, validade de 60 segundos e identificador persistente contra repetição. A chave não trafega na requisição. O HTTP atual não cifra os dados; a assinatura protege o comando contra alteração. Mantenha os relógios dos servidores sincronizados.

Auditoria SQLite: tabela `print_actions` no banco de sessões do hub e no banco de métricas do agente, com usuário, impressora, ação, horário e resultado. Nenhuma ação real foi executada durante os testes de desenvolvimento.
