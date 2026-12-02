# Atualização de saúde e métricas

## O que muda

- Cards separam coleta ativa da saúde: Sem alertas, Atenção, Crítico ou Indisponível. Critérios: disco/CPU/RAM >=85% atenção, >=95% crítico; CPU/RAM são limiares da amostra atual, não carga sustentada. Interface principal parada é crítica; interfaces secundárias paradas são apenas listadas para evitar alertas de portas não utilizadas.
- Disco mais ocupado no indicador principal, volumes ordenados por ocupação e espaço livre explícito. Volumes não são modificados.
- Data/idade da última amostra diferenciadas do horário em que o navegador consultou o painel. Dados antigos não comprovam saúde atual.
- Gráficos de recebimento e envio em Mbps; lacunas sem coleta e mudanças de interface não são ligadas por uma linha contínua. SNMP usa o histórico de snapshots já existente; o indicador/gráfico principal depende de configurar a interface no JSON. Agentes HTTP antigos continuam funcionando, mas precisam da nova app.py para fornecer histórico de rede.
- Agentes Windows passam a consultar serviços de AD, DNS, DHCP, Netlogon, DFSR, compartilhamentos, impressão e Hyper-V quando instalados, além de IIS e bancos conhecidos. Isso verifica estado do serviço, não replicação do AD, resolução DNS, concessão DHCP, filas das impressoras, consulta SQL ou sucesso de backups.
- Collector dos agentes também registra todas as interfaces, com estado e taxas, em nova tabela net_samples. Retenção de sete dias, sem apagar tabelas antigas.
- Falhas de consulta PostgreSQL e consultas desatualizadas geram atenção. Não há envio externo de notificações nesta versão; alertas são visuais no painel. Não foi acrescentado cálculo de SLA ou histórico de interrupções.

## 1. Hub Linux 40

No PowerShell da sua máquina:

```powershell
scp "PROJECT_DIR\app.py" "PROJECT_DIR\collector.py" "PROJECT_DIR\monitor_core.py" ti@192.0.2.40:/home/ti/monitor-hub/
scp -r "PROJECT_DIR\static" ti@192.0.2.40:/home/ti/monitor-hub/
scp "PROJECT_DIR\deploy\configure-health.py" ti@192.0.2.40:/home/ti/monitor-hub/
```

No Linux, faça backup e aplique:

```bash
backup_dir="/home/ti/hnsp-health-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
sudo cp -a /opt/hnsp-monitor/app.py /opt/hnsp-monitor/collector.py /opt/hnsp-monitor/monitor_core.py /opt/hnsp-monitor/static "$backup_dir/"
sudo cp -a /etc/hnsp-monitor-servers.json /etc/hnsp-monitor.env "$backup_dir/"
sudo chmod 700 "$backup_dir"
sudo cp /home/ti/monitor-hub/{app.py,collector.py,monitor_core.py} /opt/hnsp-monitor/
sudo cp /home/ti/monitor-hub/static/{app.js,health.js,alert-store.js,index.html,styles.css} /opt/hnsp-monitor/static/
sudo python3 /home/ti/monitor-hub/configure-health.py
sudo systemctl restart hnsp-monitor-collector hnsp-monitor-web
```

configure-health.py preserva os servidores, interfaces e referências às communities, faz backup do JSON, e marca NTDS/DNS/DHCPServer como essenciais no 50 e NTDS/DNS/Spooler no 9. DHCP no 9 não é marcado como essencial até confirmar o desenho de redundância. Não substitua o JSON pelos exemplos antigos.

Opcionalmente, em `/etc/hnsp-monitor.env`, configure `MONITOR_CRITICAL_SERVICES=nginx.service` para tratar Nginx parado como crítico. Acrescente outros serviços somente se realmente forem obrigatórios neste servidor e reinicie o web após alterar o ambiente.

Abra o painel e pressione Ctrl+F5. Os arquivos static/health.js e static/alert-store.js devem ser transferidos junto com app.js.

## 2. Agentes Windows 50 e 9

Copie APENAS app.py, collector.py e monitor_core.py atualizados da máquina de desenvolvimento para `C:\hnsp-monitor-update` em cada servidor, pela Área de Trabalho Remota/compartilhamento aprovado. Não copie .venv, data ou o start-windows.ps1 de outro servidor: eles contêm o ambiente e a interface/IP específicos da máquina.

No PowerShell como administrador de cada Windows:

```powershell
Stop-ScheduledTask -TaskName 'HNSP-Monitor-API'
Stop-ScheduledTask -TaskName 'HNSP-Monitor-Collector'

$backupPath = 'C:\hnsp-monitor\backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
New-Item -ItemType Directory -Path $backupPath
Copy-Item -LiteralPath 'C:\hnsp-monitor\app.py','C:\hnsp-monitor\collector.py','C:\hnsp-monitor\monitor_core.py' -Destination $backupPath
Copy-Item -LiteralPath 'C:\hnsp-monitor-update\app.py','C:\hnsp-monitor-update\collector.py','C:\hnsp-monitor-update\monitor_core.py' -Destination 'C:\hnsp-monitor' -Force
```

Edite `C:\hnsp-monitor\deploy\start-windows.ps1` e adicione a linha correspondente antes do comando que executa Python (sem mudar as outras configurações):

No 50:

```powershell
$env:MONITOR_CRITICAL_SERVICES = 'NTDS,DNS,DHCPServer'
```

No 9:

```powershell
$env:MONITOR_CRITICAL_SERVICES = 'NTDS,DNS,Spooler'
```

Inicie novamente:

```powershell
Start-ScheduledTask -TaskName 'HNSP-Monitor-Collector'
Start-ScheduledTask -TaskName 'HNSP-Monitor-API'
Get-ScheduledTask -TaskName 'HNSP-Monitor-*' | Select-Object TaskName,State
```

Aguarde 60 segundos. Verifique os serviços e interfaces no painel. Se um serviço obrigatório não estiver instalado, o estado será Não encontrado. Sem a atualização do agente, o hub informa que o estado essencial ainda não foi fornecido, em vez de declarar uma queda.

## Pendências de configuração

As URLs das aplicações do 40, detalhes de SQL/backups, funções do DHCP secundário e mapeamento WAN dos firewalls ainda serão confirmados com a equipe. As verificações operacionais desses recursos não foram inventadas nem habilitadas com destinos presumidos. O espaço dos firewalls continua indisponível nas amostras fornecidas e aparece como cobertura incompleta.

## Validação

- `python -m unittest discover -s tests -v`: testes de SNMP, API Flask, histórico, papéis/serviços, collector com duas interfaces e preservação do cadastro/banco.
- `node --test tests/health.test.js tests/dashboard.test.js tests/alert-store.test.js`: limiares, dados ausentes, serviços opcionais/essenciais, troca de host, limpeza de dados indisponíveis e renderização DOM simulada. Não é uma verificação visual em navegador real.


## Aba Alertas e avisos ignorados

A navegação superior tem Visão geral e Alertas. Alertas reúne os avisos de todos os equipamentos consultados e separa os ativos dos ignorados. O contador considera apenas avisos ativos. Ver equipamento abre a visão geral do equipamento correspondente.

Cada aviso oferece Ignorar, que abre as opções 24 horas, 7 dias, 30 dias e Nunca; a aba Alertas permite Reativar aviso. A preferência fica no armazenamento local do navegador, por equipamento, tipo de aviso e gravidade. Não é compartilhada entre computadores/usuários, nem registrada no banco do hub. Se o navegador bloquear o armazenamento, a interface informa que a preferência dura somente na página aberta.

O status dos cards e do resumo considera apenas avisos ativos. Se todos forem ignorados, aparece Sem alertas. Ao reativar um aviso ou expirar o prazo, o status volta a considerar sua gravidade. Para prazos temporários, uma mudança de Atenção para Crítico reapresenta o aviso. Variações do valor dentro da mesma gravidade não anulam a preferência. Quando uma coleta recente confirma que a condição deixou de ocorrer, a preferência é removida e um novo incidente volta a aparecer. Se não houver coleta suficiente para confirmar recuperação, não se presume que o problema resolveu.

Esta aba mostra condições atuais, não é um histórico persistente de incidentes. Os prazos temporários expiram conforme a opção escolhida. Nunca não expira e continua valendo se a gravidade mudar ou o problema resolver e voltar, até reativar manualmente. Preferências permanentes continuam visíveis em Ignorados mesmo sem ocorrência atual. Os avisos ignorados anteriormente por 24h mantêm o prazo original.
