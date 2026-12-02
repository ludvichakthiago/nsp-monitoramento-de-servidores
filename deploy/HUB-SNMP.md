# Firewalls pfSense por SNMP

Os firewalls são consultados pelo collector do hub Linux, sem agente Python instalado neles. A coleta usa o pacote Ubuntu `snmp` (snmpget e snmpwalk). Os demais servidores continuam utilizando HTTP. Não altere o projeto dos agentes Windows para esta atualização.

## Transferir e instalar no servidor 40

No PowerShell da máquina de desenvolvimento:

```powershell
scp "PROJECT_DIR\app.py" "PROJECT_DIR\collector.py" "PROJECT_DIR\monitor_core.py" "PROJECT_DIR\snmp_monitor.py" ti@192.0.2.40:/home/ti/monitor-hub/
scp -r "PROJECT_DIR\static" ti@192.0.2.40:/home/ti/monitor-hub/
```

No Linux 40, faça backup antes de substituir os arquivos e configurações:

```bash
backup_dir="/home/ti/hnsp-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
sudo cp -a /opt/hnsp-monitor/app.py /opt/hnsp-monitor/collector.py /opt/hnsp-monitor/monitor_core.py /opt/hnsp-monitor/static "$backup_dir/"
sudo cp -a /etc/hnsp-monitor-servers.json /etc/hnsp-monitor.env "$backup_dir/"
sudo chmod 700 "$backup_dir"
sudo apt install -y snmp
sudo cp /home/ti/monitor-hub/{app.py,collector.py,monitor_core.py,snmp_monitor.py} /opt/hnsp-monitor/
sudo cp /home/ti/monitor-hub/static/{app.js,index.html,styles.css} /opt/hnsp-monitor/static/
```

## Cadastro

Edite `/etc/hnsp-monitor-servers.json` e acrescente estes dois objetos à lista existente (separando o objeto anterior com vírgula). Preserve os servidores 50, 9 e quaisquer outros já cadastrados. O servidor 40 é automático:

```json
{"id":"fw1","name":"Firewall 1","ip":"192.0.2.1","type":"snmp","community_env":"MONITOR_SNMP_FW1_COMMUNITY","interface":""},
{"id":"fw2","name":"Firewall 2","ip":"192.0.2.2","type":"snmp","community_env":"MONITOR_SNMP_FW2_COMMUNITY","interface":""}
```

Um exemplo completo está em `deploy/servers-snmp.json.example`. Os campos community_env são nomes de variáveis, não são as communities.

Edite com `sudo nano /etc/hnsp-monitor.env`. Preserve as linhas existentes e adicione, substituindo os valores localmente:

```text
MONITOR_SNMP_FW1_COMMUNITY=VALOR_REAL_DO_FIREWALL_1
MONITOR_SNMP_FW2_COMMUNITY=VALOR_REAL_DO_FIREWALL_2
```

Esta integração aceita communities sem espaços, aspas, # ou barra invertida. Caso a community existente tenha esses caracteres, use um novo valor longo de letras e números nos dois lados. Não compartilhe communities em mensagens ou prints. O arquivo de ambiente deve continuar protegido:

```bash
sudo chmod 600 /etc/hnsp-monitor.env
sudo chown root:root /etc/hnsp-monitor.env
python3 -m json.tool /etc/hnsp-monitor-servers.json >/dev/null
sudo systemctl restart hnsp-monitor-collector hnsp-monitor-web
```

Aguarde aproximadamente 60 segundos e teste:

```bash
curl --max-time 5 'http://127.0.0.1:8765/api/overview?server=fw1'
curl --max-time 5 'http://127.0.0.1:8765/api/overview?server=fw2'
```

A resposta lista `interfaces` com os nomes reais do sistema (ex.: igb0, em0). Defina o campo `interface` de cada objeto no JSON com o nome ou índice da interface desejada. A seleção é usada para o indicador de rede principal; a tela também lista o tráfego de todas as interfaces fornecidas. Não se presume LAN/WAN nem se somam interfaces, para evitar contar o mesmo tráfego duas vezes. Após alterar o JSON, aguarde duas coletas; o collector recarrega o arquivo automaticamente.

Atualize o navegador com Ctrl+F5. Os firewalls aparecem como cards clicáveis junto aos servidores.

## Dados e limitações

- CPU: média dos núcleos em hrProcessorLoad, quando disponível. RAM: UCD-SNMP-MIB, total físico menos disponível, em kB convertidos para bytes; o cálculo pode diferir da interface pfSense no tratamento de cache. Discos: HOST-RESOURCES-MIB, consultando somente entradas de discos fixos e convertendo pelas unidades de alocação de cada entrada. As centenas de pools internos do FreeBSD não são usadas como RAM.
- Uptime: hrSystemUptime; o uptime do serviço SNMP (sysUpTime) é guardado separadamente e nunca apresentado como uptime do sistema. TimeTicks possui limite de aproximadamente 497 dias.
- Tráfego: snmpwalk/GETNEXT separado para as colunas de entrada e saída de 64 bits IF-MIB, evitando GETBULK e lotes GET que incluam interfaces virtuais sem contadores; diferença entre os contadores entre duas amostras; primeira amostra e reinícios/reset de contadores ficam sem taxa. Se o firewall não expuser contadores de 64 bits, as taxas ficam indisponíveis.
- PostgreSQL não aparece para firewalls; estado dos serviços não é inferido a partir de uma resposta SNMP. Itens ausentes ficam sem valor, nunca como 0% inventado.
- Histórico separado por ID de firewall, retido por sete dias, em nova tabela SQLite. As tabelas/históricos existentes são preservados. Sem resposta recente por mais de 95 segundos, o card fica indisponível.
- Comunidades ficam no ambiente do serviço e em arquivo temporário privado durante a consulta, fora dos argumentos de processo e das respostas da API. SNMP v2c continua trafegando sem criptografia; mantenha a regra UDP/161 restrita ao hub e a escuta na interface interna.
- Falhas de um firewall não impedem a coleta local; SNMP roda em uma thread separada. Confira `sudo journalctl -u hnsp-monitor-collector -n 40 --no-pager` para falhas, sem imprimir as variáveis secretas.

## Verificação local

`python -m unittest discover -s tests -v` valida conversão de armazenamento, separação de RAM/disco/swap, contadores/reset/reinício, ausência de métricas, uptime correto, comandos sem community e preservação de dados no schema. Não substitui a validação das MIBs reais dos dois pfSense após instalar no hub.
