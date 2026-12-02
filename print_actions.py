"""Opt-in, signed and audited print administration. No arbitrary commands."""
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

from flask import g, jsonify, request
from windows_services import PROFILES, profile

LOG = logging.getLogger('hnsp-monitor.print-actions')

AGENT_ERRORS = {
    'Controle desabilitado', 'Origem não autorizada', 'Assinatura inválida',
    'Solicitação já recebida; não será repetida', 'Solicitação inválida ou expirada',
    'Registro de auditoria indisponível; ação bloqueada',
    'Serviço não autorizado neste servidor',
    'Ação inválida', 'Serviço não autorizado', 'Impressora inválida',
    'Selecione uma impressora para limpar a fila',
    'Solicitação inválida', 'Relógios do hub e do agente diferem mais de 60 segundos. Confira a sincronização de horário.',
    'Teste de acesso excedeu 10 segundos. Confira o agente Windows.',
    'Não foi possível consultar as permissões. Confira o log da API e o arquivo service_access.py no agente.',
    'Operação não confirmada; confira filas, serviço e permissões. Pode haver alterações parciais.',
}


def agent_error(error):
    try:
        message = json.loads(error.read(16384)).get('error')
    except (ValueError, AttributeError):
        message = None
    if isinstance(message, str) and message in AGENT_ERRORS:
        return f'Agente Windows: {message}'
    if error.code == 404:
        return 'O agente não tem a rota de controle. Atualize app.py e print_actions.py e reinicie a tarefa API.'
    return f'O agente recusou a operação (HTTP {error.code}). Confira a configuração e os logs.'


COMMAND = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$data = [Console]::In.ReadToEnd() | ConvertFrom-Json
if ($data.action -eq 'clear_queue') {
    $printer = @(Get-Printer -ErrorAction Stop | Where-Object { $_.Name -ceq $data.printer })
    if ($printer.Count -ne 1) { throw 'Printer not found' }
    $jobs = @(Get-PrintJob -PrinterName $printer[0].Name -ErrorAction Stop)
    foreach ($job in $jobs) { Remove-PrintJob -InputObject $job -ErrorAction Stop }
    @{removed = $jobs.Count} | ConvertTo-Json -Compress
} elseif ($data.action -eq 'restart_spooler') {
    Restart-Service -Name Spooler -ErrorAction Stop
    (Get-Service Spooler).WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
    '{"running":true}'
} elseif ($data.action -eq 'restart_service') {
    $service = Get-Service -ErrorAction Stop | Where-Object {
        $_.Name -ieq $data.service -or $_.DisplayName -ieq $data.service
    }
    if (@($service).Count -ne 1) { throw 'Service not found' }
    Restart-Service -InputObject $service -ErrorAction Stop
    $service.WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
    @{service = $service.Name; running = $true} | ConvertTo-Json -Compress
} else { throw 'Invalid action' }
'''

def validate(data):
    if not isinstance(data, dict) or data.get('action') not in ('clear_queue', 'restart_spooler', 'refresh_printers', 'restart_service', 'check_service'):
        raise ValueError('Ação inválida')
    printer = data.get('printer', '')
    if not isinstance(printer, str) or len(printer) > 512 or any(ord(c) < 32 for c in printer):
        raise ValueError('Impressora inválida')
    if (data['action'] == 'clear_queue') != bool(printer):
        raise ValueError('Selecione uma impressora para limpar a fila')
    if data['action'] in ('restart_service', 'check_service'):
        service = data.get('service')
        if not isinstance(service, str) or service not in {name for names in PROFILES.values() for name in names}:
            raise ValueError('Serviço não autorizado')
        return {'action':data['action'], 'printer':'', 'service':service}
    return {'action': data['action'], 'printer': printer}


def service_key(server_id=None):
    if server_id is None:
        return os.environ.get('MONITOR_SERVICE_ACTION_KEY', '') or os.environ.get('MONITOR_PRINT_ACTION_KEY', '')
    if server_id == os.environ.get('MONITOR_PRINT_SERVER_ID', 'node-dc'):
        return os.environ.get('MONITOR_PRINT_ACTION_KEY', '')
    return os.environ.get('MONITOR_SERVICE_ACTION_KEY_' + server_id.upper(), '')


def sign(key, body):
    return hmac.new(key.encode(), body, hashlib.sha256).hexdigest()


def execute(data):
    if data['action'] == 'check_service':
        probe_path = Path(__file__).resolve().with_name('service_access.py')
        try:
            result = subprocess.run(
                [sys.executable, '-u', str(probe_path), data['service']],
                capture_output=True, encoding='utf-8', timeout=10,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except subprocess.TimeoutExpired:
            return {'error': 'Teste de acesso excedeu 10 segundos. Confira o agente Windows.'}
        if result.returncode:
            LOG.error('Falha no teste de acesso: %s', result.stderr[-4000:])
            return {'error': 'Não foi possível consultar as permissões. Confira o log da API e o arquivo service_access.py no agente.'}
        result = json.loads(result.stdout)
        if not isinstance(result, dict) or result.get('tested') is not True:
            raise ValueError('Resposta inválida do teste de acesso')
        return result
    if data['action'] == 'refresh_printers':
        from monitor_core import connect_db
        nonce = secrets.token_hex(24)
        with closing(connect_db()) as db:
            db.execute('CREATE TABLE IF NOT EXISTS printer_refresh (id TEXT PRIMARY KEY, ts INTEGER, payload TEXT)')
            db.execute('DELETE FROM printer_refresh WHERE ts<?', (int(time.time()) - 300,))
            db.execute('INSERT INTO printer_refresh VALUES(?,?,NULL)', (nonce, int(time.time())))
            db.commit()
            deadline = time.monotonic() + 44
            while time.monotonic() < deadline:
                row = db.execute('SELECT payload FROM printer_refresh WHERE id=?', (nonce,)).fetchone()
                if row and row[0] is not None:
                    return {'printing': json.loads(row[0])}
                time.sleep(0.25)
        raise RuntimeError('Coletor não respondeu à atualização')
    executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-Command', COMMAND],
                            input=json.dumps(data), capture_output=True, encoding='utf-8',
                            timeout=45, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        LOG.error('Falha no comando de impressão (código %s): %s', result.returncode, result.stderr[-4000:])
        raise RuntimeError('Operação não concluída; verifique Spooler e permissões no Windows. Pode haver alterações parciais.')
    return json.loads(result.stdout.lstrip('\ufeff'))


def record(db, nonce, actor, data):
    db.execute('CREATE TABLE IF NOT EXISTS print_actions (id TEXT PRIMARY KEY, ts INTEGER, actor TEXT, action TEXT, printer TEXT, result TEXT)')
    db.execute('INSERT INTO print_actions VALUES(?,?,?,?,?,?)',
               (nonce, int(time.time()), actor, data['action'], data.get('service', data['printer']), 'iniciado'))
    db.commit()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def install(app):
    @app.get('/api/printing/controls')
    def controls():
        allowed = os.environ.get('MONITOR_AUTH_ENABLED') == '1' and bool(getattr(g, 'monitor_identity', None))
        key = os.environ.get('MONITOR_PRINT_ACTION_KEY', '')
        return jsonify({
            'server': os.environ.get('MONITOR_PRINT_SERVER_ID', 'node-dc') if allowed and len(key) >= 32 else None,
            'services': {server:names for server, names in PROFILES.items()
                         if allowed and len(service_key(server)) >= 32},
        })

    @app.post('/api/printing/action')
    def action():
        if os.environ.get('MONITOR_AUTH_ENABLED') != '1' or not getattr(g, 'monitor_identity', None):
            return jsonify(error='Login administrativo necessário'), 403
        if not hmac.compare_digest(request.headers.get('X-CSRF-Token', ''), getattr(g, 'monitor_csrf', '')):
            return jsonify(error='Confirmação de sessão inválida'), 403
        from ad_directory import Directory, AccessDenied, DirectoryUnavailable
        from auth import database
        from monitor_core import configured_servers
        try:
            Directory().refresh(g.monitor_identity['guid'])
        except (AccessDenied, DirectoryUnavailable):
            return jsonify(error='Não foi possível confirmar sua autorização no AD'), 403
        try:
            incoming = request.get_json(silent=True)
            data = validate(incoming)
            is_service = data['action'] in ('restart_service', 'check_service')
            server_id = incoming.get('server') if is_service else os.environ.get('MONITOR_PRINT_SERVER_ID', 'node-dc')
            if not isinstance(server_id, str):
                raise ValueError('Servidor inválido')
            if is_service and data['service'] not in PROFILES.get(server_id, ()):
                return jsonify(error='Serviço não autorizado neste servidor'), 403
            server = configured_servers().get(server_id)
            key = service_key(server_id) if is_service else os.environ.get('MONITOR_PRINT_ACTION_KEY', '')
            if incoming.get('server') != server_id or not server or not server.get('url') or len(key) < 32:
                return jsonify(error='Controle de impressão não configurado para este servidor'), 403
            nonce = secrets.token_hex(24)
            data.update(ts=int(time.time()), nonce=nonce, actor=g.monitor_identity['login'])
            if is_service:
                data['target_ip'] = server['ip']
            body = json.dumps(data, ensure_ascii=True).encode()
            with database() as db:
                record(db, nonce, data['actor'], data)
                try:
                    req = Request(server['url'].rstrip('/') + '/api/printing/execute', data=body,
                                  headers={'Content-Type': 'application/json', 'X-Print-Signature': sign(key, body)})
                    with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=50) as response:
                        result = json.loads(response.read(16384))
                    status = 'concluído'
                except HTTPError as exc:
                    result = {'error': agent_error(exc)}
                    status = 'recusado pelo agente'
                except TimeoutError:
                    LOG.exception('Tempo limite na resposta do agente; ação %s.', nonce)
                    result = {'error': 'O agente não respondeu em até 50 segundos. Confira o log da API no servidor.'}
                    status = 'tempo limite'
                except URLError:
                    LOG.exception('Falha de conexão com o agente; ação %s.', nonce)
                    result = {'error': 'Não foi possível conectar ao agente Windows. Confira se a API está respondendo.'}
                    status = 'falha de conexão'
                except ValueError:
                    LOG.exception('Resposta inválida do agente; ação %s.', nonce)
                    result = {'error': 'O agente retornou uma resposta inválida. Confira o log da API no servidor.'}
                    status = 'resposta inválida'
                except Exception:
                    LOG.exception('Sem confirmação do agente de impressão; ação %s.', nonce)
                    result = {'error': 'Operação sem confirmação. Confira o servidor antes de tentar novamente.'}
                    status = 'sem confirmação'
                db.execute('UPDATE print_actions SET result=? WHERE id=?', (status, nonce))
                db.commit()
            return jsonify(result), 200 if status == 'concluído' else 502
        except ValueError as exc:
            return jsonify(error=str(exc)), 400

    @app.post('/api/printing/execute')
    def agent_execute():
        incoming = request.get_json(silent=True)
        is_service = isinstance(incoming, dict) and incoming.get('action') in ('restart_service', 'check_service')
        key = service_key() if is_service else os.environ.get('MONITOR_PRINT_ACTION_KEY', '')
        flag = os.environ.get('MONITOR_SERVICE_ACTIONS_ENABLED', os.environ.get('MONITOR_PRINT_ACTIONS_ENABLED')) if is_service else os.environ.get('MONITOR_PRINT_ACTIONS_ENABLED')
        if os.name != 'nt' or flag != '1' or len(key) < 32:
            return jsonify(error='Controle desabilitado'), 403
        if request.remote_addr != os.environ.get('MONITOR_PRINT_HUB_IP', '192.0.2.40'):
            return jsonify(error='Origem não autorizada'), 403
        body = request.get_data(cache=True)
        if len(body) > 8192 or not hmac.compare_digest(sign(key, body), request.headers.get('X-Print-Signature', '')):
            return jsonify(error='Assinatura inválida'), 403
        try:
            data = json.loads(body)
            command = validate(data)
            if is_service and (command['service'] not in profile() or
                               data.get('target_ip') != os.environ.get('MONITOR_SERVER_IP')):
                return jsonify(error='Serviço não autorizado neste servidor'), 403
            if type(data.get('ts')) is not int:
                raise ValueError('Solicitação inválida')
            if abs(time.time() - data['ts']) > 60:
                return jsonify(error='Relógios do hub e do agente diferem mais de 60 segundos. Confira a sincronização de horário.'), 400
            nonce = data.get('nonce')
            if not isinstance(nonce, str) or len(nonce) != 48 or not isinstance(data.get('actor'), str):
                raise ValueError('Solicitação inválida')
            from monitor_core import connect_db
            with closing(connect_db()) as db:
                try:
                    record(db, nonce, data['actor'], command)
                except sqlite3.IntegrityError:
                    return jsonify(error='Solicitação já recebida; não será repetida'), 409
                try:
                    LOG.info('Executando ação %s para %s; id=%s', command['action'], command.get('service', command['printer']), nonce)
                    result = execute(command)
                    status, code = ('falha no teste', 502) if result.get('error') else ('concluído', 200)
                except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
                    LOG.exception('Falha na ação %s; id=%s', command['action'], nonce)
                    result = {'error': 'Operação não confirmada; confira filas, serviço e permissões. Pode haver alterações parciais.'}
                    status, code = 'falha ou resultado incerto', 502
                db.execute('UPDATE print_actions SET result=? WHERE id=?', (status, nonce))
                db.commit()
            return jsonify(result), code
        except (ValueError, KeyError) as exc:
            message = str(exc)
            if message not in AGENT_ERRORS:
                message = 'Solicitação inválida'
            return jsonify(error=message), 400
        except (OSError, sqlite3.Error):
            return jsonify(error='Registro de auditoria indisponível; ação bloqueada'), 503
