# Login corporativo no hub

Implementação preparada no projeto local. A ativação acontece no hub Linux 40. Os agentes Windows continuam sendo consultados pelo hub com as regras de rede atuais.

## Regra de acesso

- AD `192.0.2.50`, domínio `example.test`.
- Grupo exato `CN=monitoring-admins,OU=Groups,DC=example,DC=test`.
- O bind valida a senha do usuário. A busca LDAP verifica associação ao grupo por `memberOf:1.2.840.113556.1.4.1941`, incluindo grupos aninhados. Também resolve o grupo primário quando necessário.
- Contas que autenticam no AD mas não pertencem ao grupo são recusadas. O login usa somente o nome, como `demo.admin1`, sem o sufixo do domínio.
- A senha corporativa não é gravada. O banco guarda GUID, nome/login e sessões, sem credenciais dos usuários.
- Uma conta de consulta revalida a autorização a cada cinco minutos. Falha do AD ou perda do grupo encerra a sessão. A sessão dura até oito horas e expira após 30 minutos sem requisições. Uma página aberta consultando métricas a cada 30 segundos mantém a sessão em atividade até o limite de oito horas.
- Há limitação de tentativas de login, proteção CSRF, logout que revoga a sessão no servidor e cookies HttpOnly/SameSite.

## Transportes

Conforme o ambiente informado, o exemplo usa LDAP na porta 389. Esse transporte envia as credenciais pela rede sem criptografia entre o hub e o AD. Para LDAPS, altere MONITOR_AD_SCHEME para ldaps e configure o certificado confiável do controlador, sem desativar a validação.

O acesso do navegador é uma configuração independente. O padrão MONITOR_AUTH_REQUIRE_HTTPS=1 exige HTTPS no Nginx. Para manter explicitamente o atual acesso HTTP da rede interna, defina MONITOR_AUTH_REQUIRE_HTTPS=0 no arquivo de autenticação. Nessa opção, login e cookie de sessão também trafegam sem criptografia entre navegador e hub. Essa escolha deve ser feita no servidor ao ativar, não é aplicada automaticamente pelo código.

## 1. Transferir do Windows para o hub

```powershell
scp "PROJECT_DIR\app.py" "PROJECT_DIR\auth.py" "PROJECT_DIR\ad_directory.py" "PROJECT_DIR\requirements.txt" ti@192.0.2.40:/home/ti/monitor-hub/
scp -r "PROJECT_DIR\templates" "PROJECT_DIR\static" ti@192.0.2.40:/home/ti/monitor-hub/
scp "PROJECT_DIR\deploy\hnsp-monitor-auth.env.example" "PROJECT_DIR\deploy\hnsp-monitor-web-auth.conf" ti@192.0.2.40:/home/ti/monitor-hub/
```

## 2. Backup e aplicação

No Linux 40:

```bash
backup_dir="/home/ti/hnsp-before-ad-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
sudo cp -a /opt/hnsp-monitor/app.py /opt/hnsp-monitor/requirements.txt /opt/hnsp-monitor/static "$backup_dir/"
sudo cp /home/ti/monitor-hub/{app.py,auth.py,ad_directory.py,requirements.txt} /opt/hnsp-monitor/
sudo cp -a /home/ti/monitor-hub/templates /opt/hnsp-monitor/
sudo cp -a /home/ti/monitor-hub/static/. /opt/hnsp-monitor/static/
sudo /opt/hnsp-monitor/.venv/bin/pip install -r /opt/hnsp-monitor/requirements.txt
sudo install -m 600 /home/ti/monitor-hub/hnsp-monitor-auth.env.example /etc/hnsp-monitor-auth.env
```

O comando install é para a primeira instalação. Em atualizações, preserve o arquivo /etc/hnsp-monitor-auth.env existente.

Gere a chave de sessão sem mostrá-la no terminal:

```bash
sudo python3 - <<'PY'
from pathlib import Path
import secrets
path = Path('/etc/hnsp-monitor-auth.env')
text = path.read_text(encoding='utf-8-sig')
path.write_text(text.replace('__GENERATE_SECRET__', secrets.token_urlsafe(48)), encoding='utf-8')
PY
sudo nano /etc/hnsp-monitor-auth.env
```

Preencha MONITOR_AD_BIND_USER e MONITOR_AD_BIND_PASSWORD com a conta de consulta já usada no Agendamento. Consulte o arquivo /etc/hnsp/hnsp.env localmente como root, sem compartilhar a senha. Preserve as credenciais do outro projeto. Em senhas com espaços ou símbolos especiais, use a sintaxe de aspas do EnvironmentFile do systemd. Confirme a opção HTTPS/HTTP indicada acima antes de ativar.

Instale o complemento do serviço web:

```bash
sudo mkdir -p /etc/systemd/system/hnsp-monitor-web.service.d
sudo install -m 644 /home/ti/monitor-hub/hnsp-monitor-web-auth.conf /etc/systemd/system/hnsp-monitor-web.service.d/auth.conf
sudo systemctl daemon-reload
sudo systemctl restart hnsp-monitor-web
sudo systemctl status hnsp-monitor-web --no-pager
```

StateDirectory cria /var/lib/hnsp-monitor-auth com acesso exclusivo do usuário de serviço hnspmon para guardar as sessões. Não requer escrita no código nem no SQLite de métricas.

## 3. Validar no ambiente

- Anônimo em / deve ir para /login. /api/servers e /api/overview devem devolver 401, sem métricas.
- Uma conta do grupo Administrators deve entrar. Uma conta válida fora do grupo deve ser recusada.
- Confira o nome no cabeçalho e a opção Sair. Sair revoga o cookie no servidor.
- Com uma conta de teste, remova a autorização e confirme que a próxima revalidação encerra o acesso em até cinco minutos. Use uma conta de teste para esse procedimento.
- Se o AD ficar indisponível, novos logins falham e sessões são encerradas quando chegar a revalidação.
- Se o login falhar, consulte `sudo journalctl -u hnsp-monitor-web -n 40 --no-pager`. Não imprima o arquivo de senhas em mensagens.

## Consulta automática do Slack

Se o worker Slack estiver ativo, ele precisa de uma credencial interna para consultar o hub após ativar o login. Atualize também vivace_slack.py no hub e configure o mesmo MONITOR_INTERNAL_API_TOKEN no ambiente do web e collector (/etc/hnsp-monitor.env é compartilhado pelos dois serviços). Use um valor aleatório de pelo menos 32 caracteres. Somente /api/overview e /api/history aceitam essa credencial em conexões de loopback.

Para gerar o token diretamente no arquivo existente, sem imprimi-lo:

```bash
sudo python3 - <<'PY'
from pathlib import Path
import secrets
path = Path('/etc/hnsp-monitor.env')
text = path.read_text(encoding='utf-8-sig')
if not any(line.strip().startswith('MONITOR_INTERNAL_API_TOKEN=') for line in text.splitlines()):
    path.write_text(text.rstrip() + '\nMONITOR_INTERNAL_API_TOKEN=' + secrets.token_urlsafe(48) + '\n', encoding='utf-8')
path.chmod(0o600)
PY
sudo systemctl restart hnsp-monitor-web hnsp-monitor-collector
```

Mantenha o worker Slack desabilitado enquanto a integração estiver adiada. O login do navegador não interfere na coleta SNMP nem nos agentes Windows.

## Reversão da ativação

Em caso de problema de configuração, faça o diagnóstico pelo SSH. Para retornar temporariamente ao comportamento anterior do portal, remova o complemento auth.conf e reinicie o web, sem modificar contas ou grupos do AD:

```bash
sudo rm /etc/systemd/system/hnsp-monitor-web.service.d/auth.conf
sudo systemctl daemon-reload
sudo systemctl restart hnsp-monitor-web
```

Isso desativa o controle de login somente se MONITOR_AUTH_ENABLED não estiver definido em outro EnvironmentFile. O banco de sessões permanece no diretório próprio. A reversão reabre o painel na rede interna e deve ser uma decisão consciente da TI.
