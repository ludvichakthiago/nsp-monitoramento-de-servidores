"""SNMP v2c reader for pfSense, executed only by the Linux hub collector.

Communities are read from environment variables and passed through private
Net-SNMP configuration files, never as command arguments or API responses.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from monitor_core import configured_servers, connect_db, setup_db

LOG = logging.getLogger('hnsp-monitor.snmp')
HOST = '.1.3.6.1.2.1.25'
STORAGE = HOST + '.2.3.1'
INTERFACES = '.1.3.6.1.2.1.31.1.1.1'
MEMORY = '.1.3.6.1.4.1.2021.4'
FILESYSTEMS = HOST + '.3.8.1'


def parse_output(output):
    values = {}
    for line in output.splitlines():
        match = re.match(r'^(\.[\d.]+)\s*=\s*(.*)$', line.strip())
        if match:
            value = re.sub(r'^(?:INTEGER|Counter32|Counter64|Gauge32|STRING|OID):\s*', '', match[2].strip())
            values[match[1]] = value.strip('"')
    return values


def integer(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def column(values, root):
    return {oid[len(root) + 1:]: value for oid, value in values.items() if oid.startswith(root + '.')}


def decode_storage(values, mounts=None):
    types = column(values, STORAGE + '.2')
    mounts = mounts or {}
    for index in mounts:
        types.setdefault(index, HOST + '.2.1.1')
    names = column(values, STORAGE + '.3')
    units = column(values, STORAGE + '.4')
    sizes = column(values, STORAGE + '.5')
    used = column(values, STORAGE + '.6')
    disks, memory = [], {}
    for index, kind in types.items():
        allocation, count, taken = map(integer, (units.get(index), sizes.get(index), used.get(index)))
        if allocation is None or count is None or taken is None or allocation <= 0 or count <= 0 or taken < 0 or taken > count:
            continue
        item = {'device': names.get(index, index), 'mountpoint': mounts.get(index, names.get(index, index)), 'fstype': 'SNMP',
                'total_bytes': allocation * count, 'used_bytes': allocation * taken,
                'free_bytes': allocation * (count - taken), 'percent': round(taken / count * 100, 1)}
        if kind == HOST + '.2.1.2':
            memory = {'ram_percent': item['percent'], 'ram_total_bytes': item['total_bytes'], 'ram_used_bytes': item['used_bytes']}
        elif kind == HOST + '.2.1.4' or (index in mounts and (kind == HOST + '.2.1.1' or kind.startswith(HOST + '.3.9.'))):
            disks.append(item)
    return disks, memory


def decode_memory(values):
    total = integer(values.get(MEMORY + '.5.0'))
    available = integer(values.get(MEMORY + '.6.0'))
    if total is None or available is None or total <= 0 or not 0 <= available <= total:
        return {}
    # UCD values are kB. This is physical total minus available;
    # keep the definition explicit rather than guessing pfSense GUI accounting.
    return {'ram_total_bytes': total * 1024, 'ram_used_bytes': (total - available) * 1024,
            'ram_percent': round((total - available) / total * 100, 1),
            'ram_source': 'UCD: memória física total menos disponível'}


def read_disks(query):
    # hrFSStorageIndex maps mounted file systems to hrStorageEntry. It avoids
    # walking hundreds of FreeBSD malloc pools that are unrelated to disks.
    filesystem_mounts = column(query(FILESYSTEMS + '.2'), FILESYSTEMS + '.2')
    filesystem_indices = column(query(FILESYSTEMS + '.7'), FILESYSTEMS + '.7')
    mounts = {}
    for index, mount in filesystem_mounts.items():
        storage_index = integer(filesystem_indices.get(index))
        pseudo = mount in ('/dev', '/proc', '/sys', '/run', '/var/run') or mount.startswith(('/dev/', '/proc/', '/sys/')) or mount.endswith('/dev')
        if storage_index is not None and storage_index > 0 and mount.startswith('/') and not pseudo:
            mounts[str(storage_index)] = mount
    if mounts:
        values = {}
        for index in mounts:
            oids = [STORAGE + '.' + field + '.' + index for field in ('2', '3', '4', '5', '6')]
            values.update(query(oids, walk=False))
        disks, _ = decode_storage(values, mounts)
        return sorted(disks, key=lambda disk: (disk['mountpoint'] != '/', disk['mountpoint']))
    # Keep compatibility with agents which do not expose hrFSTable.
    types = query(STORAGE + '.2')
    values = dict(types)
    for index, kind in column(types, STORAGE + '.2').items():
        if kind == HOST + '.2.1.4':
            values.update(query([STORAGE + '.' + field + '.' + index for field in ('3', '4', '5', '6')], walk=False))
    return decode_storage(values)[0]


class Client:
    def __init__(self, server, directory):
        self.target = str(ipaddress.ip_address(server['ip']))
        self.env = dict(os.environ, SNMPCONFPATH=directory, MIBS='')

    def query(self, oids, walk=False):
        tool = '/usr/bin/snmpwalk' if walk else '/usr/bin/snmpget'
        proc = subprocess.run([tool, '-v2c', '-t', '1', '-r', '1', '-OQnet', self.target, *oids],
                              capture_output=True, text=True, errors='replace', timeout=6, env=self.env, check=False)
        if proc.returncode:
            raise OSError('Consulta SNMP falhou')
        return parse_output(proc.stdout)


def sample(server, previous):
    community = os.environ.get(server.get('community_env', ''), '')
    # Single unquoted Net-SNMP token, with no configuration directives injected.
    if not community or any(ch.isspace() or ch in '#\\\"\'' for ch in community):
        raise ValueError('Community ausente ou incompatível: use letras, números e símbolos sem espaços, aspas, # ou barra invertida')
    with tempfile.TemporaryDirectory(prefix='hnsp-snmp-') as directory:
        config = Path(directory) / 'snmp.conf'
        config.write_text('defCommunity ' + community + '\n', encoding='utf-8')
        config.chmod(0o600)
        client = Client(server, directory)
        uptime = client.query([HOST + '.1.1.0', '.1.3.6.1.2.1.1.3.0'])
        ticks = integer(uptime.get(HOST + '.1.1.0'))
        agent_ticks = integer(uptime.get('.1.3.6.1.2.1.1.3.0'))
        if ticks is None and agent_ticks is None:
            raise ValueError('Sem contador de atividade SNMP')
        def optional(oid, walk=True):
            try:
                return client.query([oid] if isinstance(oid, str) else oid, walk=walk)
            except (OSError, subprocess.TimeoutExpired):
                return {}
        cpu = [integer(v) for v in optional(HOST + '.3.3.1.2').values()]
        cpu = [v for v in cpu if v is not None and 0 <= v <= 100]
        memory = decode_memory(optional([MEMORY + '.5.0', MEMORY + '.6.0'], walk=False))
        disks = read_disks(optional)
        interfaces = optional(INTERFACES + '.1')
        # Query HC columns separately using GETNEXT, as verified against
        # pfSense 2.4.4. Mixed GET requests include virtual interfaces without
        # HC counters and can fail the entire batch on older bsnmpd.
        interfaces.update(optional(INTERFACES + '.6'))
        interfaces.update(optional(INTERFACES + '.10'))
        states = optional(".1.3.6.1.2.1.2.2.1.8")
    ts = int(time.time())
    network = []
    next_previous = {}
    for index, name in column(interfaces, INTERFACES + '.1').items():
        rx, tx = integer(interfaces.get(INTERFACES + '.6.' + index)), integer(interfaces.get(INTERFACES + '.10.' + index))
        rates = [None, None]
        old = previous.get(index)
        if old and agent_ticks is not None and old[3] is not None and agent_ticks > old[3] and ts > old[0]:
            for i, value in enumerate((rx, tx)):
                if value is not None and old[i + 1] is not None and value >= old[i + 1]:
                    rates[i] = (value - old[i + 1]) / (ts - old[0])
        next_previous[index] = (ts, rx, tx, agent_ticks)
        network.append({'index': index, 'interface': name, 'up': (integer(states.get('.1.3.6.1.2.1.2.2.1.8.' + index)) == 1) if '.1.3.6.1.2.1.2.2.1.8.' + index in states else None, 'rx_bytes_sec': rates[0], 'tx_bytes_sec': rates[1], 'rx_total_bytes': rx, 'tx_total_bytes': tx})
    requested = server.get('interface', '')
    selected = next((n for n in network if n['interface'] == requested or n['index'] == str(requested)), None)
    # Do not guess LAN/WAN or sum interfaces (which would double-count traffic).
    selected = selected or {'interface': 'Selecione uma interface no cadastro', 'up': None, 'rx_bytes_sec': None, 'tx_bytes_sec': None}
    data = {'kind': 'snmp', 'collector_last_sample': ts, 'cpu_percent': sum(cpu) / len(cpu) if cpu else None,
            'ram_percent': None, 'ram_total_bytes': None, 'ram_used_bytes': None,
            'uptime_seconds': ticks / 100 if ticks is not None else None, 'agent_uptime_seconds': agent_ticks / 100 if agent_ticks is not None else None,
            'network': selected, 'interfaces': network, 'disks': disks, 'services': [],
            'postgres': {'status': 'not_applicable', 'checked_at': None, 'databases': [], 'total_bytes': None}}
    data.update(memory)
    return data, next_previous


def run(stop):
    db = connect_db()
    setup_db(db)
    previous = {}
    try:
        while not stop.is_set():
            start = time.monotonic()
            try:
                servers = [s for s in configured_servers().values() if s.get('type') == 'snmp']
            except (OSError, ValueError, KeyError):
                LOG.warning('Cadastro SNMP inválido; confira MONITOR_SERVERS_FILE')
                servers = []
            for server in servers:
                if stop.is_set():
                    break
                try:
                    data, counters = sample(server, previous.get(server['id'], {}))
                    db.execute('INSERT OR REPLACE INTO snmp_samples(server_id,ts,cpu_pct,ram_pct,snapshot) VALUES(?,?,?,?,?)',
                               (server['id'], data['collector_last_sample'], data['cpu_percent'], data['ram_percent'], json.dumps(data)))
                    db.commit()
                    previous[server['id']] = counters
                except Exception:
                    # Credentials and raw command output must never enter logs.
                    LOG.warning('Falha na coleta SNMP do dispositivo %s; confira configuração e conectividade', server.get('id', '?'))
            db.execute('DELETE FROM snmp_samples WHERE ts<?', (int(time.time()) - 7 * 86400,))
            db.commit()
            stop.wait(max(0, 30 - (time.monotonic() - start)))
    finally:
        db.close()
