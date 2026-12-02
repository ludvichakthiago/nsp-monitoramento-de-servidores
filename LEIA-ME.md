# HNSP — Hub de Monitoramento

Para aplicar alertas de saúde, serviços AD/DNS/DHCP e histórico de rede, siga [Atualização de saúde](deploy/ATUALIZAR-SAUDE.md).

Para monitorar os firewalls pfSense por SNMP, siga [Integração SNMP](deploy/HUB-SNMP.md).

Para adicionar o Windows Server **192.0.2.50** ao hub existente, siga [Hub + agente Windows](deploy/HUB-WINDOWS.md).

Painel interno somente leitura para Ubuntu Server. Pode coexistir com a Central de TI (porta 8080) e com o projeto da lavanderia (porta 80).

## Funções

- CPU e RAM em tempo quase real (amostras a cada 30 s).
- Dois gráficos históricos independentes: 6 horas, 24 horas ou 7 dias.
- Discos/partições **montados**: utilização por volume, total e disponível.
- Rede: recebimento e envio pela interface `enp7s0`, em Mbps.
- Uptime do Ubuntu.
- Estado de serviços Nginx, PostgreSQL, SSH e Docker.
- PostgreSQL: tamanho de cada banco que a conta de monitoramento tem permissão de consultar, além do total desses bancos (a cada 5 minutos, após habilitar integração).
- Coleta independente do PostgreSQL, com SQLite exclusivo em `/var/lib/hnsp-monitor/metrics.sqlite`.
- Retenção do histórico por 7 dias. Na primeira instalação, os gráficos começam vazios e vão sendo preenchidos.

## Arquitetura e isolamento

`Navegador (192.0.2.40:8081)` → `Nginx (acesso limitado à rede interna)` → `Gunicorn/Flask (127.0.0.1:8765)` → `SQLite de métricas`.

Outro serviço systemd (`hnsp-monitor-collector`) recolhe dados via `psutil` e consulta PostgreSQL apenas se estiver configurada a variável `MONITOR_PG_DSN`.

O usuário de serviço `hnspmon` não necessita de root e não tem permissão para modificar os sites existentes. A API é somente leitura e não recebe comandos do navegador.

## Instalação (executar somente após preparar arquivos)

### 1. Transferir pelo WinSCP

Crie o diretório `/home/ti/projetos/Monitoramento` e transfira **os arquivos deste pacote, preservando pastas** para dentro dele. O arquivo `app.py` deve estar em `/home/ti/projetos/Monitoramento/app.py` e o `index.html` em `/home/ti/projetos/Monitoramento/static/index.html`.

### 2. Preparar usuário e diretórios

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip
id hnspmon >/dev/null 2>&1 || sudo useradd --system --home /nonexistent --shell /usr/sbin/nologin hnspmon
sudo mkdir -p /opt/hnsp-monitor /var/lib/hnsp-monitor
sudo cp -a /home/ti/projetos/Monitoramento/. /opt/hnsp-monitor/
sudo chown -R root:root /opt/hnsp-monitor
sudo chown hnspmon:hnspmon /var/lib/hnsp-monitor
sudo chmod 750 /var/lib/hnsp-monitor
```

### 3. Preparar a aplicação Python

```bash
sudo python3 -m venv /opt/hnsp-monitor/.venv
sudo /opt/hnsp-monitor/.venv/bin/pip install -r /opt/hnsp-monitor/requirements.txt
sudo install -m 600 -o root -g root /opt/hnsp-monitor/deploy/hnsp-monitor.env.example /etc/hnsp-monitor.env
```

Não é necessário configurar o PostgreSQL para iniciar o painel. O painel exibirá "A configurar" até haver uma conta específica de leitura.

### 4. Instalar dois serviços systemd

```bash
sudo cp /opt/hnsp-monitor/deploy/hnsp-monitor-collector.service /etc/systemd/system/
sudo cp /opt/hnsp-monitor/deploy/hnsp-monitor-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hnsp-monitor-collector hnsp-monitor-web
sudo systemctl status hnsp-monitor-collector hnsp-monitor-web --no-pager
```

Teste a API local:

```bash
curl http://127.0.0.1:8765/api/health
```

Esperado: `{"ok":true}`.

### 5. Configurar Nginx na porta 8081

```bash
sudo cp /opt/hnsp-monitor/deploy/nginx-hnsp-monitor.conf /etc/nginx/sites-available/hnsp-monitor
sudo ln -s /etc/nginx/sites-available/hnsp-monitor /etc/nginx/sites-enabled/hnsp-monitor
sudo nginx -t
sudo systemctl reload nginx
```

Acesse: `http://192.0.2.40:8081`.

A configuração Nginx inclui `allow 203.0.113.0/20` e `deny all`. Confirme se essa sub-rede cobre **somente** os computadores internos autorizados. Se necessário, restrinja para IPs específicos, por exemplo `allow 203.0.113.179;`. Antes de adicionar qualquer nova regra de rede, verifique origem real do cliente.

#### Firewall UFW, se ativo

Verifique primeiro:

```bash
sudo ufw status verbose
```

**Não habilite ou redefina o UFW indiscriminadamente via SSH.** Se já estiver ativo e bloqueando 8081, somente após confirmar a faixa autorizada, considere:

```bash
sudo ufw allow from 203.0.113.0/20 to 192.0.2.40 port 8081 proto tcp
```

### 6. Habilitar o tamanho dos bancos PostgreSQL (opcional; quando definido)

Crie uma conta específica, sem privilégios administrativos, com autorização de conectar apenas nos bancos de interesse. Exemplo **a adaptar aos nomes reais** em `psql` como administrador:

```sql
CREATE ROLE hnsp_monitor LOGIN PASSWORD 'SENHA_FORTE_EXCLUSIVA';
GRANT CONNECT ON DATABASE nome_do_banco TO hnsp_monitor;
```

**Atenção:** o privilégio `CONNECT` pode estar concedido ao papel `PUBLIC` em outras bases. A consulta mostrará **todas** as bases para as quais a conta tenha `CONNECT`, não necessariamente só aquela explicitamente autorizada. Avalie as permissões efetivas.

Edite `/etc/hnsp-monitor.env` como root, adicionando uma linha sem `#`:

```text
MONITOR_PG_DSN=host=127.0.0.1 port=5432 dbname=nome_do_banco user=hnsp_monitor password=SENHA_FORTE_EXCLUSIVA
```

Se a senha contiver espaços ou caracteres reservados, utilize a forma de string de conexão libpq devidamente escapada. Não copie esse arquivo para o projeto nem compartilhe em prints.

```bash
sudo systemctl restart hnsp-monitor-collector
```

Consulte os logs se a conexão falhar: `sudo journalctl -u hnsp-monitor-collector -n 40 --no-pager`.

### Diagnóstico e manutenção

```bash
sudo systemctl status hnsp-monitor-collector hnsp-monitor-web --no-pager
sudo journalctl -u hnsp-monitor-web -n 50 --no-pager
sudo journalctl -u hnsp-monitor-collector -n 50 --no-pager
curl -I http://192.0.2.40:8081/
```

Os arquivos dos sites existentes **não são alterados**; há apenas um site Nginx novo e dois serviços systemd novos.

### Segurança antes de ampliar acesso

- **Não publique a porta 8765 na rede:** ela deve escutar somente em `127.0.0.1`.
- A porta 8081 atualmente está em **HTTP sem criptografia**, protegida apenas por restrição de rede. Não coloque senha de aplicação ou autenticação Basic nessa conexão sem configurar HTTPS antes.
- Antes de uso generalizado, adicione HTTPS com certificado confiável da infraestrutura interna e autenticação. Nunca exponha o painel à internet.
- Não conceda `SUPERUSER`, `pg_monitor` ou permissões de escrita no PostgreSQL para o painel. Use `CONNECT` somente nas bases necessárias e teste visibilidade.
- A coleta usa aproximadamente 2.880 registros por dia em SQLite; ocupa pouco espaço, mas requer acompanhamento e política de backup adequada.
- O painel não efetua ações administrativas. Não se destina a substituir ferramentas corporativas de monitoramento/alertas e disponibilidade.

## Observações

- Os gráficos **não** inventam métricas históricas; são preenchidos a partir do início da coleta.
- O armazenamento lista apenas volumes montados com sistemas de arquivos suportados. Um segundo HD sem partição montada não aparecerá.
- O campo de rede representa tráfego efetivo, não a capacidade máxima do link.
- A soma das bases PostgreSQL é tamanho lógico em disco das bases consultáveis, não o espaço total ocupado pela instalação (WAL, backups, tablespaces ou arquivos auxiliares podem não estar incluídos).
- Se for instalado outro PostgreSQL/cluster em uma segunda instância, será preciso configurar a origem de dados especificamente.
