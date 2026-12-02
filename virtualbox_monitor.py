"""Hub collector for a fixed, read-only VirtualBox probe over SSH."""
import ipaddress
import json
import logging
from pathlib import Path
import re
import subprocess
import time
from contextlib import closing

from monitor_core import configured_servers, connect_db

LOG = logging.getLogger('hnsp-monitor.virtualbox')
EXCLUDED_VMS = {
    '198.51.100.94': {
        '1b4ab945-e873-413b-bb1f-982054453717',  # TelefoniaVoIP
        'cac82b4a-29f5-41f0-87d9-3ee69d58b4c2',  # srvunimed
    },
}


def sample(server, previous=None):
    address = str(ipaddress.ip_address(server['ip']))
    username = server.get('ssh_user', 'ti')
    if not re.fullmatch(r'[a-z_][a-z0-9_.-]{0,31}', username):
        raise ValueError('Usuário SSH inválido')
    key = server['ssh_key_file']
    hosts = server['ssh_known_hosts_file']
    if not Path(key).is_absolute() or not Path(hosts).is_absolute():
        raise ValueError('Caminhos SSH devem ser absolutos')
    port = server.get('ssh_port', 22)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Porta SSH inválida')
    # The key on the host has a forced command. No remote command is accepted
    # from HTTP parameters or the server registry.
    args = ['/usr/bin/ssh', '-T', '-n', '-p', str(port), '-oBatchMode=yes',
            '-oConnectTimeout=5', '-oConnectionAttempts=1', '-oIdentitiesOnly=yes',
            '-oStrictHostKeyChecking=yes', '-oUserKnownHostsFile=' + hosts,
            '-i', key, '--', username + '@' + address]
    result = subprocess.run(args, capture_output=True, encoding='utf-8', timeout=30)
    if result.returncode or len(result.stdout) > 2000000:
        raise ValueError('Sondagem SSH não concluída')
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise ValueError('Resposta inválida do host')
    machines = data.get('virtual_machines')
    if not isinstance(machines, dict) or machines.get('status') not in ('ok', 'empty', 'error') or not isinstance(machines.get('vms'), list):
        raise ValueError('Inventário de VMs inválido')
    for machine in machines['vms']:
        if not isinstance(machine, dict) or not all(isinstance(machine.get(key), str) for key in ('id', 'name', 'state')):
            raise ValueError('Estado de VM inválido')
    excluded = EXCLUDED_VMS.get(address, set())
    machines['vms'] = [machine for machine in machines['vms'] if machine['id'].lower() not in excluded]
    if machines['status'] == 'ok' and not machines['vms']:
        machines['status'] = 'empty'
    now = int(time.time())
    previous = previous or {}
    ticks, old = data.get('_cpu_ticks', {}), previous.get('_cpu_ticks', {})
    data['cpu_percent'] = None
    if all(type(item.get(key)) is int for item in (ticks, old) for key in ('total', 'idle')):
        total, idle = ticks['total'] - old['total'], ticks['idle'] - old['idle']
        if total > 0 and 0 <= idle <= total:
            data['cpu_percent'] = round(100 * (total - idle) / total, 1)
    elapsed = now - previous.get('collector_last_sample', now)
    old_interfaces = {item['interface']:item for item in previous.get('interfaces', [])}
    for interface in data.get('interfaces', []):
        old = old_interfaces.get(interface['interface'], {})
        for direction in ('rx', 'tx'):
            current, before = interface.get(direction + '_total_bytes'), old.get(direction + '_total_bytes')
            interface[direction + '_bytes_sec'] = (
                (current - before) / elapsed if elapsed > 0 and type(current) is int
                and type(before) is int and current >= before else None
            )
    primary = data.get('network', {}).get('interface')
    data['network'] = next((dict(item) for item in data.get('interfaces', []) if item['interface'] == primary),
                           {'interface':primary or 'unknown', 'up':None, 'rx_bytes_sec':None, 'tx_bytes_sec':None})
    machines['checked_at'] = now
    data.update(kind='virtualbox', collector_last_sample=now, now=now,
                server=server['name'], ip=address, services=[],
                postgres={'status':'not_applicable','checked_at':None,'databases':[],'total_bytes':None})
    for key in ('ram_percent', 'ram_total_bytes', 'ram_used_bytes', 'uptime_seconds', 'disks'):
        if key not in data:
            raise ValueError('Métricas do host incompletas')
    return data


def run(stop):
    previous = {}
    with closing(connect_db()) as db:
        while not stop.is_set():
            start = time.monotonic()
            try:
                targets = [server for server in configured_servers().values() if server.get('type') == 'virtualbox']
            except (OSError, ValueError, KeyError):
                targets = []
                LOG.warning('Não foi possível ler o cadastro VirtualBox.')
            for server in targets:
                if stop.is_set():
                    break
                try:
                    data = sample(server, previous.get(server['id']))
                    with db:
                        db.execute('INSERT OR REPLACE INTO virtualbox_samples VALUES(?,?,?,?,?)',
                                   (server['id'], data['collector_last_sample'], data['cpu_percent'],
                                    data['ram_percent'], json.dumps(data)))
                    previous[server['id']] = data
                except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
                    LOG.warning('Sem resposta válida do host VirtualBox %s. Confira SSH, chave, sudo e a sondagem.', server.get('id'))
            with db:
                db.execute('DELETE FROM virtualbox_samples WHERE ts<?', (int(time.time()) - 7 * 86400,))
            stop.wait(max(1, 30 - (time.monotonic() - start)))
