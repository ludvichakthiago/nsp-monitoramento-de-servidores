# VirtualBox no CentOS 198.51.100.94

O VirtualBox 6.0.4 responde como root e falhou como ti nesse host. A sondagem usa o Python 2.7.5 existente e consulta CPU, RAM, volumes, rede, uptime e os estados das VMs. O hub coleta via SSH a cada 30 segundos e guarda histórico de sete dias. O host aparece como Hipervisor exemplo.

As VMs registradas são consultadas. O portal exibe srvGlpi, srvdcm4chee e srvInovadora. TelefoniaVoIP e srvunimed foram excluídas da lista, da contagem e dos alertas do Hipervisor exemplo. O painel confirma o estado detalhado via showvminfo, incluindo poweroff, saved e paused. Falha de consulta aparece como estado não confirmado.

## 1. TI03 — copiar a sondagem

```powershell
cd PROJECT_DIR
scp virtualbox_probe.py deploy/install-virtualbox-probe.sh ti@198.51.100.94:/tmp/
```

## 2. SRVD40 — criar a chave exclusiva da coleta

```bash
sudo install -d -o hnspmon -g hnspmon -m 700 /var/lib/hnsp-monitor/ssh
sudo -u hnspmon ssh-keygen -t ed25519 -f /var/lib/hnsp-monitor/ssh/virtualbox-example -N '' -C hnsp-monitor-vbox94
sudo cat /var/lib/hnsp-monitor/ssh/virtualbox-example.pub
```

Se a chave já existir, conserve-a em vez de sobrescrever. Copie a linha pública ssh-ed25519 completa.

## 3. CentOS 94 — terminal root

```bash
bash /tmp/install-virtualbox-probe.sh
```

Cole a chave pública quando solicitado. O instalador valida o sudoers antes de instalar a regra. O script de leitura fica sob propriedade root em /opt/hnsp-monitor. A chave permite a sondagem fixa a partir de 192.0.2.40, sem terminal, encaminhamento de portas ou agente SSH. A conta ti executa o comando exato como root, com HOME de root, usando sudo. Não há comandos de controle de VM na sondagem.

Anote as fingerprints SSH exibidas para conferir na primeira conexão do hub.

Para testar a sondagem no próprio CentOS:

```bash
sudo -u ti -H sudo -n -H /usr/bin/python -E -s /opt/hnsp-monitor/virtualbox_probe.py
```

Deve retornar um JSON com virtual_machines, vms e os estados. Este passo também testa a regra sudo sem depender da sessão gráfica de root.

## 4. SRVD40 — testar a chave e registrar a identidade do host

```bash
sudo -u hnspmon ssh -T -oIdentitiesOnly=yes -oPasswordAuthentication=no -oKbdInteractiveAuthentication=no -oStrictHostKeyChecking=ask -oUserKnownHostsFile=/var/lib/hnsp-monitor/ssh/known_hosts-example -i /var/lib/hnsp-monitor/ssh/virtualbox-example ti@198.51.100.94
```

Compare a fingerprint com a mostrada no CentOS e confirme apenas a identidade correspondente. O comando deve retornar o mesmo JSON, sem solicitar senha da conta ti.

## 5. TI03 — enviar a atualização do hub

```powershell
cd PROJECT_DIR
scp app.py collector.py monitor_core.py virtualbox_monitor.py static/index.html static/app.js static/health.js static/styles.css deploy/add-virtualbox.py deploy/server-virtualbox-example.json.example ti@192.0.2.40:/tmp/
```

## 6. SRVD40 — instalar e cadastrar

```bash
sudo install -m 644 /tmp/app.py /tmp/collector.py /tmp/monitor_core.py /tmp/virtualbox_monitor.py /opt/hnsp-monitor/
sudo install -m 644 /tmp/index.html /tmp/app.js /tmp/health.js /tmp/styles.css /opt/hnsp-monitor/static/
sudo python3 /tmp/add-virtualbox.py /etc/hnsp-monitor-servers.json /tmp/server-virtualbox-example.json.example
sudo systemctl restart hnsp-monitor-collector hnsp-monitor-web
sudo systemctl is-active hnsp-monitor-collector hnsp-monitor-web
```

O cadastro é atualizado com backup e preserva os demais equipamentos e as permissões do arquivo. Confira o resultado active para ambos os serviços. Aguarde até 60 segundos e use Ctrl+F5 no portal. A primeira amostra pode apresentar CPU sem taxa até a segunda coleta.

## Diagnóstico

```bash
sudo journalctl -u hnsp-monitor-collector --since '5 minutes ago' --no-pager -n 60
```

Confira SSH, chave privada pertencente a hnspmon, arquivo known_hosts-example e a saída do teste local no CentOS. Uma VM pode estar desligada normalmente; isso não gera alerta de falha por si só. Inventário indisponível, estado desconhecido ou execução abortada geram aviso.
