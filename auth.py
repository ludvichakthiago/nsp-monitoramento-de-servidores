"""Hub-only AD authentication with revocable, server-side sessions."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from flask import g, jsonify, make_response, redirect, render_template, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from ad_directory import AccessDenied, Directory, DirectoryUnavailable

LOG = logging.getLogger('hnsp-monitor.auth')
COOKIE = 'hnsp_monitor_session'
LOGIN_COOKIE = 'hnsp_monitor_login_csrf'
SESSION_SECONDS = 8 * 3600
IDLE_SECONDS = 30 * 60
RECHECK_SECONDS = 300


def enabled():
    return os.environ.get('MONITOR_AUTH_ENABLED', '0') == '1'


def require_https():
    return os.environ.get('MONITOR_AUTH_REQUIRE_HTTPS', '1') != '0'


def https_request():
    return request.is_secure or (
        request.remote_addr in ('127.0.0.1', '::1') and request.headers.get('X-Forwarded-Proto') == 'https'
    )


@contextmanager
def database():
    path = Path(os.environ.get('MONITOR_AUTH_DB_PATH', '/var/lib/hnsp-monitor-auth/sessions.sqlite'))
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                identity TEXT NOT NULL,
                csrf TEXT NOT NULL,
                created INTEGER NOT NULL,
                seen INTEGER NOT NULL,
                checked INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS login_attempts (
                ip TEXT NOT NULL, login TEXT NOT NULL, ts INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_login_attempts_ts ON login_attempts(ts);
        ''')
        yield db
    finally:
        db.close()


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def same_value(first, second):
    return hmac.compare_digest(first.encode('utf-8'), second.encode('utf-8'))


def configured():
    fields = ('MONITOR_AD_HOST', 'MONITOR_AD_DOMAIN', 'MONITOR_AD_BASE_DN', 'MONITOR_AD_GROUP_DN',
              'MONITOR_AD_BIND_USER', 'MONITOR_AD_BIND_PASSWORD')
    return (len(os.environ.get('MONITOR_AUTH_SECRET', '')) >= 32
            and all(os.environ.get(field, '').strip() for field in fields))


def serializer():
    return URLSafeTimedSerializer(os.environ['MONITOR_AUTH_SECRET'], salt='monitor-login-csrf')


def reject(status=401):
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Autenticação corporativa necessária', 'auth_required': True}), status
    return redirect('/login')


def is_internal_request():
    if request.path not in ('/api/overview', '/api/history') or request.remote_addr not in ('127.0.0.1', '::1'):
        return False
    expected = os.environ.get('MONITOR_INTERNAL_API_TOKEN', '')
    provided = request.headers.get('X-Monitor-Token', '')
    return len(expected) >= 32 and same_value(expected, provided)


def install(app):
    app.config['MAX_CONTENT_LENGTH'] = 16384
    @app.before_request
    def require_identity():
        g.monitor_identity = None
        if not enabled():
            return None
        if request.path.startswith('/assets/') or request.path == '/api/health':
            return None
        if not configured():
            return 'Login AD sem configuração completa. Contate a TI.', 503
        if require_https() and not https_request() and not is_internal_request():
            return 'Este portal requer HTTPS para autenticação.', 403
        if request.path == '/login' or is_internal_request():
            return None
        token = request.cookies.get(COOKIE, '')
        if not token or len(token) > 128:
            return reject()
        now = int(time.time())
        try:
            with database() as db:
                row = db.execute('SELECT * FROM sessions WHERE token_hash=?', (digest(token),)).fetchone()
                if row is None:
                    return reject()
                if now - row['created'] >= SESSION_SECONDS or now - row['seen'] >= IDLE_SECONDS:
                    with db:
                        db.execute('DELETE FROM sessions WHERE token_hash=?', (digest(token),))
                    return reject()
                identity = json.loads(row['identity'])
                if now - row['checked'] >= RECHECK_SECONDS:
                    try:
                        identity = Directory().refresh(identity['guid'])
                    except (AccessDenied, DirectoryUnavailable):
                        with db:
                            db.execute('DELETE FROM sessions WHERE token_hash=?', (digest(token),))
                        return reject()
                    with db:
                        db.execute('UPDATE sessions SET identity=?, checked=? WHERE token_hash=?',
                                   (json.dumps(identity), now, digest(token)))
                with db:
                    db.execute('UPDATE sessions SET seen=? WHERE token_hash=?', (now, digest(token)))
                g.monitor_identity = identity
                g.monitor_csrf = row['csrf']
                g.monitor_token_hash = digest(token)
        except (OSError, sqlite3.Error, ValueError, KeyError):
            LOG.warning('Não foi possível validar a sessão do portal.')
            return jsonify({'error': 'Sessão indisponível', 'auth_required': True}), 503
        return None

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        if not enabled():
            return redirect('/')
        message = ''
        status = 200
        if request.method == 'POST':
            csrf = request.form.get('csrf', '')
            valid_csrf = False
            try:
                if csrf and same_value(csrf, request.cookies.get(LOGIN_COOKIE, '')):
                    serializer().loads(csrf, max_age=600)
                    valid_csrf = True
            except (BadSignature, SignatureExpired):
                pass
            if not valid_csrf:
                message, status = 'Formulário expirado. Tente novamente.', 400
            else:
                username = request.form.get('username', '').strip().lower()[:101]
                password = request.form.get('password', '')
                now = int(time.time())
                # Nginx replaces X-Real-IP; trust it only from the loopback proxy.
                ip = request.remote_addr or ''
                if ip in ('127.0.0.1', '::1'):
                    ip = request.headers.get('X-Real-IP', ip)[:64]
                try:
                    with database() as db:
                        db.execute('BEGIN IMMEDIATE')
                        db.execute('DELETE FROM login_attempts WHERE ts<?', (now - 300,))
                        db.execute('DELETE FROM sessions WHERE created<? OR seen<?', (now - SESSION_SECONDS, now - IDLE_SECONDS))
                        count = db.execute('SELECT COUNT(*) FROM login_attempts WHERE login=?', (username,)).fetchone()[0]
                        ip_count = db.execute('SELECT COUNT(*) FROM login_attempts WHERE ip=?', (ip,)).fetchone()[0]
                        if count >= 5 or ip_count >= 20:
                            message, status = 'Muitas tentativas. Aguarde cinco minutos.', 429
                        else:
                            db.execute('INSERT INTO login_attempts VALUES(?,?,?)', (ip, username, now))
                        db.commit()
                        if status != 429:
                            try:
                                identity = Directory().authenticate(username, password)
                            except AccessDenied:
                                message, status = 'Credenciais inválidas ou conta sem acesso ao portal.', 401
                            except DirectoryUnavailable:
                                message, status = 'Active Directory indisponível. Tente novamente mais tarde.', 503
                            else:
                                token, session_csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                                with db:
                                    old = request.cookies.get(COOKIE)
                                    if old:
                                        db.execute('DELETE FROM sessions WHERE token_hash=?', (digest(old),))
                                    db.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)',
                                               (digest(token), json.dumps(identity), session_csrf, now, now, now))
                                LOG.info('Login corporativo autorizado no portal para %s.', identity['login'])
                                response = redirect('/')
                                response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, secure=require_https(),
                                                    httponly=True, samesite='Strict', path='/')
                                response.delete_cookie(LOGIN_COOKIE, path='/')
                                return response
                except (OSError, sqlite3.Error):
                    message, status = 'Não foi possível abrir a sessão. Contate a TI.', 503
        csrf = serializer().dumps(secrets.token_urlsafe(32))
        response = make_response(render_template('login.html', csrf=csrf, message=message), status)
        response.set_cookie(LOGIN_COOKIE, csrf, secure=require_https(), httponly=True, samesite='Strict', max_age=600, path='/')
        return response

    @app.get('/api/auth')
    def identity():
        if not enabled():
            return jsonify({'enabled': False})
        return jsonify({'enabled': True, 'user': g.monitor_identity['name'], 'csrf': g.monitor_csrf})

    @app.post('/logout')
    def logout():
        if not enabled():
            return redirect('/')
        if not same_value(request.form.get('csrf', ''), g.monitor_csrf):
            return 'Solicitação inválida.', 400
        try:
            with database() as db, db:
                db.execute('DELETE FROM sessions WHERE token_hash=?', (g.monitor_token_hash,))
        except (OSError, sqlite3.Error):
            return 'Não foi possível encerrar a sessão. Tente novamente.', 503
        response = redirect('/login')
        response.delete_cookie(COOKIE, path='/')
        return response
