"""Windows service profiles and a bounded-age background inventory."""
import logging
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

PROFILES = {
    'node-dc': ('Spooler', '4020', '5020'),
    'node-app': ('vivacevivaceconnectfrontend.exe', 'VivaceWebViewerBackend', 'MongoDB'),
    'node-db': ('mPacs-DicomServer1', 'mPacs-DicomServer2', 'mPacs-DicomServer3',
               'mPacs-DicomServer4', 'mPacs-DicomServer5', 'mPacs-DicomServer6'),
}
DISPLAY_ONLY = {'node-db': ('mPacs-DicomWEB', 'mPacs-DicomWeb2')}
OPTIONAL = {'node-app': ('vivacevivaceconnectfrontend.exe',)}
ADDRESSES = {'192.0.2.9':'node-dc', '198.51.100.117':'node-app', '198.51.100.115':'node-db'}
DEFAULTS = ('NTDS', 'DNS', 'DHCPServer', 'Netlogon', 'DFSR', 'LanmanServer',
            'W3SVC', 'MSSQLSERVER', 'SQLSERVERAGENT', 'postgresql-x64-16', 'vmms')
_snapshot = (0, [])
_started = False
_lock = threading.Lock()


def profile():
    return PROFILES.get(ADDRESSES.get(os.environ.get('MONITOR_SERVER_IP')), ())


def monitored_profile():
    server = ADDRESSES.get(os.environ.get('MONITOR_SERVER_IP'))
    return profile() + DISPLAY_ONLY.get(server, ())


def optional_services(server):
    return DISPLAY_ONLY.get(server, ()) + OPTIONAL.get(server, ())


def configured():
    names = [name.strip() for name in os.environ.get('MONITOR_WINDOWS_SERVICES', '').split(',') if name.strip()]
    required = {name.strip() for name in os.environ.get('MONITOR_CRITICAL_SERVICES', '').split(',') if name.strip()}
    required.update(profile())
    optional = {name.casefold() for name in optional_services(ADDRESSES.get(os.environ.get('MONITOR_SERVER_IP')))}
    required = {name for name in required if name.casefold() not in optional}
    names = list(dict.fromkeys(DEFAULTS + tuple(names) + monitored_profile()))
    if os.environ.get('MONITOR_SERVER_IP') != '192.0.2.9':
        names = [name for name in names if name.casefold() != 'spooler']
        required = {name for name in required if name.casefold() != 'spooler'}
    return list(dict.fromkeys(names + sorted(required))), required


def collect():
    names, required = configured()
    result = []
    aliases = None
    for name in names:
        try:
            try:
                item = psutil.win_service_get(name).as_dict()
            except psutil.NoSuchProcess:
                if name not in monitored_profile():
                    raise
                if aliases is None:
                    aliases = {}
                    for service in psutil.win_service_iter():
                        value = service.as_dict()
                        aliases.setdefault(value['display_name'].casefold(), []).append(value)
                matches = aliases.get(name.casefold(), [])
                if len(matches) != 1:
                    raise psutil.NoSuchProcess(0)
                item = matches[0]
            state = {'running':'active', 'stopped':'inactive', 'start_pending':'activating'}.get(item['status'], 'unknown')
            result.append({'id':name, 'name':item['display_name'], 'status':state, 'required':name in required})
        except psutil.NoSuchProcess:
            if name in required or name in monitored_profile():
                result.append({'id':name, 'name':name, 'status':'missing', 'required':name in required})
        except (psutil.AccessDenied, OSError):
            result.append({'id':name, 'name':name, 'status':'unknown', 'required':name in required})
    return result


def states():
    sampled, items = _snapshot
    if time.monotonic() - sampled < 60 and sampled:
        return [dict(item) for item in items]
    names, required = configured()
    return [{'id':name, 'name':name, 'status':'unknown', 'required':name in required}
            for name in names if name in required or name in monitored_profile()]


def collect_isolated():
    # A slow native Service Control Manager call must not hold up the API.
    result = subprocess.run(
        [sys.executable, '-u', str(Path(__file__).resolve())],
        capture_output=True, encoding='utf-8', timeout=10,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    if result.returncode:
        raise RuntimeError('Consulta de serviços Windows falhou no processo auxiliar')
    items = json.loads(result.stdout)
    if not isinstance(items, list):
        raise ValueError('Resposta inválida da consulta de serviços')
    return items


def start():
    global _started
    with _lock:
        if _started:
            return
        _started = True
    def run():
        global _snapshot
        while True:
            try:
                items = collect_isolated()
                _snapshot = (time.monotonic(), items)
            except Exception:
                logging.getLogger(__name__).exception('Falha na consulta de serviços Windows.')
            time.sleep(15)
    threading.Thread(target=run, name='windows-service-inventory', daemon=True).start()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps(collect(), ensure_ascii=True), flush=True)
