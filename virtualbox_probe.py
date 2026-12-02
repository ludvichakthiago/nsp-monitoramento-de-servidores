# -*- coding: utf-8 -*-
"""Read-only host/VirtualBox snapshot. Compatible with Python 2.7 and Python 3."""
from __future__ import unicode_literals

import json
import os
import re
import subprocess
import threading
import time


def read_file(path):
    with open(path, 'rb') as source:
        return source.read().decode('utf-8', 'replace')


def command(args, timeout):
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    expired = [False]

    def expire():
        if process.poll() is None:
            expired[0] = True
            try:
                process.kill()
            except OSError:
                pass

    timer = threading.Timer(timeout, expire)
    timer.daemon = True
    timer.start()
    try:
        output, unused_error = process.communicate()
    finally:
        timer.cancel()
    if expired[0] or process.returncode or len(output) > 2000000:
        raise ValueError('VirtualBox query failed or timed out')
    return output.decode('utf-8', 'replace')


def inventory(output):
    machines = []
    seen = set()
    for line in output.splitlines():
        if not line.strip():
            continue
        match = re.match(r'^"(.*)"\s+\{([a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12})\}$', line.strip())
        if not match:
            raise ValueError('Invalid VM inventory')
        vm_id = match.group(2).lower()
        if vm_id in seen:
            continue
        seen.add(vm_id)
        name = match.group(1)
        try:
            name = json.loads('"' + name + '"')
        except ValueError:
            pass
        machines.append({'id':vm_id, 'name':name})
    return machines


def virtual_machines(run=command):
    deadline = time.time() + 20
    executable = '/usr/bin/VBoxManage'
    try:
        machines = inventory(run([executable, 'list', 'vms'], 5))
    except (OSError, ValueError):
        return {'provider':'VirtualBox', 'status':'error', 'vms':[]}
    for machine in machines:
        machine['state'] = 'unknown'
        remaining = deadline - time.time()
        if remaining <= 0:
            continue
        try:
            info = run([executable, 'showvminfo', machine['id'], '--machinereadable'], min(4, remaining))
            match = re.search(r'^VMState="([a-zA-Z0-9_-]+)"\s*$', info, re.MULTILINE)
            if match:
                machine['state'] = match.group(1).lower()
        except (OSError, ValueError):
            pass
    machines.sort(key=lambda machine: machine['name'].lower())
    return {'provider':'VirtualBox', 'status':'ok' if machines else 'empty', 'vms':machines}


def host_snapshot():
    ticks = [int(value) for value in read_file('/proc/stat').splitlines()[0].split()[1:9]]
    cpu = {'total':sum(ticks), 'idle':ticks[3] + (ticks[4] if len(ticks) > 4 else 0)}
    memory = {}
    for line in read_file('/proc/meminfo').splitlines():
        key, value = line.split(':', 1)
        memory[key] = int(value.strip().split()[0]) * 1024
    total = memory['MemTotal']
    available = memory.get('MemAvailable', memory.get('MemFree', 0) + memory.get('Buffers', 0) + memory.get('Cached', 0))
    used = max(0, total - available)
    disks = []
    devices = set()
    for line in read_file('/proc/mounts').splitlines():
        fields = line.split()
        device, mountpoint, fstype = fields[:3]
        if fstype not in ('ext2', 'ext3', 'ext4', 'xfs', 'btrfs', 'zfs') or device in devices:
            continue
        mountpoint = mountpoint.replace('\\040', ' ').replace('\\011', '\t').replace('\\134', '\\')
        try:
            stat = os.statvfs(mountpoint)
        except OSError:
            continue
        devices.add(device)
        block = stat.f_frsize or stat.f_bsize
        size, free = stat.f_blocks * block, stat.f_bavail * block
        occupied = (stat.f_blocks - stat.f_bfree) * block
        disks.append({'device':device, 'mountpoint':mountpoint, 'fstype':fstype,
                      'total_bytes':size, 'free_bytes':free, 'used_bytes':occupied,
                      'percent':round(100.0 * occupied / (occupied + free), 1) if occupied + free else 0})
    interfaces = []
    for line in read_file('/proc/net/dev').splitlines()[2:]:
        interface, values = line.split(':', 1)
        interface = interface.strip()
        if interface == 'lo':
            continue
        values = values.split()
        up = None
        try:
            state = read_file('/sys/class/net/' + interface + '/operstate').strip()
            up = True if state == 'up' else False if state == 'down' else None
        except IOError:
            pass
        interfaces.append({'interface':interface, 'up':up,
                           'rx_total_bytes':int(values[0]), 'tx_total_bytes':int(values[8])})
    primary = None
    for line in read_file('/proc/net/route').splitlines()[1:]:
        fields = line.split()
        if fields[1] == '00000000' and int(fields[3], 16) & 1:
            primary = fields[0]
            break
    network = next((dict(item) for item in interfaces if item['interface'] == primary),
                   {'interface':primary or 'unknown', 'up':None})
    return {
        'uptime_seconds':int(float(read_file('/proc/uptime').split()[0])),
        'ram_total_bytes':total, 'ram_used_bytes':used, 'ram_percent':round(100.0 * used / total, 1),
        'disks':disks, 'network':network, 'interfaces':interfaces,
        '_cpu_ticks':cpu,
    }


if __name__ == '__main__':
    snapshot = host_snapshot()
    snapshot['virtual_machines'] = virtual_machines()
    print(json.dumps(snapshot, ensure_ascii=True))
