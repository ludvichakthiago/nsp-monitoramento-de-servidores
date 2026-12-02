# Hub no servidor 40 e agente Windows no servidor 50

O hub continua em http://192.0.2.40:8081. Cada servidor mantém sua própria coleta e histórico de sete dias. O hub consulta a API do servidor selecionado; a primeira amostra demora até 30 segundos. Dados antigos são limpos ao trocar servidor ou perder conexão. Os arquivos SQLite existentes do 40 são preservados.

## 1. Windows Server 192.0.2.50

Instale Python 3.12 e copie o projeto para `C:\hnsp-monitor`. Em PowerShell:

```powershell
Set-Location C:\hnsp-monitor
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
New-Item -ItemType Directory -Force .\data
Get-NetAdapter
```

Edite `deploy/start-windows.ps1`: ajuste `MONITOR_NET_IFACE` para o nome retornado por Get-NetAdapter. Nomes diferentes de Ethernet precisam ser informados exatamente. O IP de escuta deve existir na máquina.

Teste em dois terminais PowerShell, mantendo ambos abertos:

```powershell
.\deploy\start-windows.ps1 collector
```

```powershell
.\deploy\start-windows.ps1
```

Em outro terminal: `Invoke-RestMethod http://192.0.2.50:8765/api/overview`.

Para execução permanente, crie duas tarefas no Agendador de Tarefas: uma para o coletor e outra para a API. Configure execução na inicialização, mesmo sem usuário conectado, reinício após falha e sem limite de duração. Use uma conta de serviço sem privilégios administrativos, com leitura/execução na pasta do projeto e modificação somente em `C:\hnsp-monitor\data`. As ações devem executar `powershell.exe -NoProfile -File C:\hnsp-monitor\deploy\start-windows.ps1 collector` e `powershell.exe -NoProfile -File C:\hnsp-monitor\deploy\start-windows.ps1`, respectivamente. Confirme que as duas continuam rodando após reiniciar o Windows.

No PowerShell como administrador, permita somente o hub na porta do agente:

```powershell
New-NetFirewallRule -DisplayName 'HNSP Monitor - Hub 40' -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 192.0.2.50 -LocalPort 8765 -RemoteAddress 192.0.2.40
```

Revise regras amplas existentes para Python/8765: a regra acima não restringe outras permissões já concedidas. A API é somente leitura, sem autenticação e usa HTTP na rede interna; não publique a porta na internet.

O agente coleta CPU, RAM, volumes montados, rede e uptime do Windows. Serviços conhecidos (IIS, SQL Server, PostgreSQL 16 e Spooler) aparecem quando instalados; ajuste a lista em app.py para os serviços reais. Tamanho de bancos continua específico de PostgreSQL e opcional; SQL Server tem apenas estado de serviço nesta versão.

## 2. Atualizar o hub no Linux 192.0.2.40

Transfira os arquivos atualizados preservando a pasta static para `/opt/hnsp-monitor`. Não substitua `/etc/hnsp-monitor.env` nem o SQLite existente. Copie o cadastro:

```bash
sudo install -m 644 /opt/hnsp-monitor/deploy/servers.json.example /etc/hnsp-monitor-servers.json
```

Adicione em `/etc/hnsp-monitor.env`:

```text
MONITOR_SERVER_NAME=SRVD40
MONITOR_SERVER_IP=192.0.2.40
MONITOR_SERVERS_FILE=/etc/hnsp-monitor-servers.json
```

Do próprio servidor 40, teste a conectividade e reinicie a API:

```bash
curl --max-time 5 http://192.0.2.50:8765/api/health
sudo systemctl restart hnsp-monitor-web
curl http://127.0.0.1:8765/api/servers
curl 'http://127.0.0.1:8765/api/overview?server=node-agent'
```

Abra o painel e escolha Servidor Exemplo C. Se ficar indisponível, verifique tarefas, IP de escuta, firewall e acesso do 40 à porta 8765. A falha de um agente não interrompe o monitoramento local do 40.

## Mais servidores

Instale o coletor/API em cada máquina e adicione objetos com id único, name, ip e url ao JSON do hub. Use somente URLs de agentes administrados pela TI. Não defina MONITOR_SERVERS_FILE nos agentes. Reinicie o serviço web após alterar variáveis de ambiente. Os agentes Linux usam a instalação do LEIA-ME; para acesso remoto, exponha a API via Nginx limitado ao IP do hub e mantenha Gunicorn em loopback.
