"""Authentication boundary and AD authorization regressions."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask

import auth
from ad_directory import AccessDenied, Directory, DirectoryUnavailable

IDENTITY = {'guid': '01' * 16, 'login': 'demoadmin', 'name': 'Administrador Exemplo'}


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / 'sessions.sqlite')
        self.env = patch.dict(os.environ, {
            'MONITOR_AUTH_ENABLED': '1', 'MONITOR_AUTH_REQUIRE_HTTPS': '0',
            'MONITOR_AUTH_SECRET': 's' * 40, 'MONITOR_AUTH_DB_PATH': self.path,
            'MONITOR_AD_HOST': '192.0.2.50', 'MONITOR_AD_DOMAIN': 'example.test',
            'MONITOR_AD_BASE_DN': 'DC=example,DC=test',
            'MONITOR_AD_GROUP_DN': 'CN=monitoring-admins,OU=Groups,DC=example,DC=test',
            'MONITOR_AD_BIND_USER': 'reader@example.test', 'MONITOR_AD_BIND_PASSWORD': 'fake-reader',
            'MONITOR_INTERNAL_API_TOKEN': 't' * 40,
        })
        self.env.start()
        app = Flask(__name__, template_folder=str(Path(__file__).resolve().parents[1] / 'templates'))
        app.testing = True
        auth.install(app)
        app.add_url_rule('/', 'portal', lambda: 'portal')
        app.add_url_rule('/api/overview', 'overview', lambda: {'metrics': True})
        app.add_url_rule('/api/servers', 'servers', lambda: {'servers': []})
        self.client = app.test_client()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def csrf(self):
        html = self.client.get('/login').get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', html).group(1)

    def login(self):
        with patch.object(auth.Directory, 'authenticate', return_value=IDENTITY):
            return self.client.post('/login', data={'csrf': self.csrf(), 'username': 'demoadmin', 'password': 'very-private'})

    def test_anonymous_cannot_read_page_or_metrics(self):
        self.assertEqual(self.client.get('/').location, '/login')
        self.assertEqual(self.client.get('/api/overview').status_code, 401)
        self.assertEqual(self.client.get('/api/servers').status_code, 401)

    def test_login_needs_csrf_before_contacting_ad(self):
        with patch.object(auth.Directory, 'authenticate') as ldap:
            response = self.client.post('/login', data={'username': 'demoadmin', 'password': 'password'})
        self.assertEqual(response.status_code, 400)
        ldap.assert_not_called()

    def test_non_admin_is_denied_even_with_correct_password(self):
        csrf = self.csrf()
        with patch.object(auth.Directory, 'authenticate', side_effect=AccessDenied):
            response = self.client.post('/login', data={'csrf': csrf, 'username': 'other', 'password': 'correct'})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.client.get('/api/overview').status_code, 401)

    def test_admin_session_contains_no_password_and_logout_revokes_it(self):
        self.assertEqual(self.login().status_code, 302)
        self.assertEqual(self.client.get('/api/overview').status_code, 200)
        token = self.client.get_cookie(auth.COOKIE).value
        with closing(sqlite3.connect(self.path)) as db, db:
            identity, csrf = db.execute('SELECT identity,csrf FROM sessions').fetchone()
            self.assertNotIn('very-private', identity)
        self.assertNotIn(IDENTITY['guid'], token)
        self.assertEqual(self.client.post('/logout', data={'csrf': 'wrong'}).status_code, 400)
        self.assertEqual(self.client.post('/logout', data={'csrf': csrf}).status_code, 302)
        self.client.set_cookie(auth.COOKIE, token)
        self.assertEqual(self.client.get('/api/overview').status_code, 401)

    def test_revalidation_denial_or_directory_failure_revokes_access(self):
        for failure in (AccessDenied, DirectoryUnavailable):
            self.login()
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute('UPDATE sessions SET checked=0')
            with patch.object(auth.Directory, 'refresh', side_effect=failure):
                self.assertEqual(self.client.get('/api/overview').status_code, 401)

    def test_https_required_unless_explicitly_disabled(self):
        with patch.dict(os.environ, MONITOR_AUTH_REQUIRE_HTTPS='1'):
            self.assertEqual(self.client.get('/login').status_code, 403)
            self.assertEqual(self.client.get('/login', base_url='https://localhost').status_code, 200)

    def test_collector_token_only_unlocks_metrics_and_only_from_loopback(self):
        headers = {'X-Monitor-Token': 't' * 40}
        self.assertEqual(self.client.get('/api/overview', headers=headers).status_code, 200)
        self.assertEqual(self.client.get('/api/servers', headers=headers).status_code, 401)
        self.assertEqual(self.client.get('/api/overview', headers=headers, environ_overrides={'REMOTE_ADDR':'192.0.2.20'}).status_code, 401)
        self.assertEqual(self.client.get('/api/overview', headers={'X-Monitor-Token':'fake'}).status_code, 401)

    def test_rate_limit_prevents_additional_ldap_attempts(self):
        with patch.object(auth.Directory, 'authenticate', side_effect=AccessDenied) as ldap:
            for index in range(6):
                response = self.client.post('/login', data={'csrf': self.csrf(), 'username':'demoadmin','password':'fake'})
            self.assertEqual(response.status_code, 429)
            self.assertEqual(ldap.call_count, 5)

    def test_idle_session_expires(self):
        self.login()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('UPDATE sessions SET seen=0')
        self.assertEqual(self.client.get('/api/overview').status_code, 401)


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'MONITOR_AD_BASE_DN':'DC=example,DC=test',
            'MONITOR_AD_GROUP_DN':'CN=monitoring-admins,OU=Groups,DC=example,DC=test',
            'MONITOR_AD_DOMAIN':'example.test', 'MONITOR_AD_HOST':'192.0.2.50'})
        self.env.start()
        self.entry = SimpleNamespace(entry_dn='CN=Administrador Exemplo,DC=example,DC=test',
            entry_attributes_as_dict={'sAMAccountName':['demoadmin'],'displayName':['Administrador Exemplo'],'userAccountControl':[512]},
            entry_raw_attributes={'objectGUID':[bytes(range(16))], 'accountExpires':[b'0']})

    def tearDown(self):
        self.env.stop()

    def connection(self, member):
        connection = SimpleNamespace(result={'result':0})
        calls=[]
        def search(base, query, **kwargs):
            calls.append((base,query,kwargs))
            connection.entries=[self.entry] if len(calls)==1 or member else []
        connection.search=search
        return connection,calls

    def test_exact_nested_group_filter_and_guid_identity(self):
        connection,calls=self.connection(True)
        identity=Directory()._identity(connection,'(sAMAccountName=demoadmin)')
        self.assertEqual(identity['guid'], bytes(range(16)).hex())
        self.assertIn('memberOf:1.2.840.113556.1.4.1941:',calls[1][1])
        self.assertIn('CN=monitoring-admins,OU=Groups,DC=example,DC=test',calls[1][1])

    def test_nonmember_and_disabled_user_are_denied(self):
        connection,_=self.connection(False)
        with self.assertRaises(AccessDenied):
            Directory()._identity(connection,'(sAMAccountName=other)')
        self.entry.entry_attributes_as_dict['userAccountControl']=[514]
        connection,_=self.connection(True)
        with self.assertRaises(AccessDenied):
            Directory()._identity(connection,'(sAMAccountName=demoadmin)')

    def test_primary_group_nested_membership_is_checked(self):
        sid = bytes.fromhex('010400000000000515000000010000000200000000020000')
        self.entry.entry_attributes_as_dict['primaryGroupID'] = [512]
        self.entry.entry_raw_attributes['objectSid'] = [sid]
        connection = SimpleNamespace(result={'result':0})
        calls = []
        group = SimpleNamespace(entry_dn='CN=Domain Admins,CN=Users,DC=example,DC=test')
        def search(base, query, **kwargs):
            calls.append((base, query, kwargs))
            if len(calls) == 1:
                connection.entries = [self.entry]
            elif len(calls) == 2:
                connection.entries = []
            elif len(calls) == 3:
                connection.entries = [group]
            else:
                connection.entries = [group]
        connection.search = search
        result = Directory()._identity(connection, '(sAMAccountName=demoadmin)')
        self.assertEqual(result['login'], 'demoadmin')
        self.assertIn('objectSid=', calls[2][1])
        self.assertEqual(calls[3][0], group.entry_dn)
        self.assertIn('1.2.840.113556.1.4.1941', calls[3][1])

    def test_ldap_389_is_explicit_and_ldaps_validates_certificate(self):
        import ldap3
        for scheme,port in [('ldap',389),('ldaps',636)]:
            fake=SimpleNamespace(bind=lambda:True)
            with patch.dict(os.environ, MONITOR_AD_SCHEME=scheme), patch.object(ldap3,'Server') as server, patch.object(ldap3,'Connection',return_value=fake):
                Directory()._connection('demoadmin@example.test','fake')
                self.assertEqual(server.call_args.kwargs['port'],port)
                if scheme=='ldaps':
                    import ssl
                    self.assertEqual(server.call_args.kwargs['tls'].validate,ssl.CERT_REQUIRED)

    def test_username_cannot_inject_ldap_filter(self):
        with self.assertRaises(AccessDenied):
            Directory().authenticate('*)(objectClass=*)','fake')


if __name__ == '__main__':
    unittest.main()
