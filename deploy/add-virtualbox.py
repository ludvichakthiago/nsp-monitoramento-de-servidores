"""Add/update one VirtualBox host while preserving the existing registry."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile


def configure(path, entry_path):
    servers = json.loads(path.read_text(encoding='utf-8'))
    entry = json.loads(entry_path.read_text(encoding='utf-8'))
    if not isinstance(servers, list) or not isinstance(entry, dict) or entry.get('type') != 'virtualbox':
        raise ValueError('Cadastro ou definição VirtualBox inválidos')
    for key in ('id', 'name', 'ip', 'ssh_user', 'ssh_key_file', 'ssh_known_hosts_file'):
        if not isinstance(entry.get(key), str) or not entry[key]:
            raise ValueError('Campo obrigatório ausente: ' + key)
    match = None
    for index, server in enumerate(servers):
        if server['id'] == entry['id'] or server['ip'] == entry['ip']:
            if server['id'] != entry['id'] or server['ip'] != entry['ip'] or match is not None:
                raise ValueError('ID ou IP já utilizado por outro cadastro')
            match = index
    if match is None:
        servers.append(entry)
    else:
        servers[match].update(entry)
    backup = path.with_name(path.name + '.backup-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    shutil.copy2(path, backup)
    original = path.stat()
    descriptor, temporary = tempfile.mkstemp(prefix='.hnsp-registry-', dir=str(path.parent))
    try:
        if hasattr(os, 'fchmod'):
            os.fchmod(descriptor, stat.S_IMODE(original.st_mode))
        if hasattr(os, 'fchown'):
            os.fchown(descriptor, original.st_uid, original.st_gid)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as target:
            json.dump(servers, target, ensure_ascii=False, indent=2)
            target.write('\n')
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print('Host VirtualBox cadastrado; backup:', backup)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('registry', type=Path)
    parser.add_argument('entry', type=Path)
    args = parser.parse_args()
    configure(args.registry, args.entry)
