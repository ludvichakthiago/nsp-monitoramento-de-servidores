import json
import os
import unittest
import sqlite3
import tempfile
import time
import io
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import patch

from flask import Flask
import print_actions as actions


class PrintActionsTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        actions.install(app)
        self.client = app.test_client()

    def test_no_auth_never_allows_hub_action(self):
        with patch.dict(os.environ, {'MONITOR_AUTH_ENABLED': '0'}):
            self.assertEqual(self.client.post('/api/printing/action', json={'action':'restart_spooler'}).status_code, 403)

    def test_agent_disabled_by_default(self):
        with patch.dict(os.environ, {'MONITOR_PRINT_ACTIONS_ENABLED': '0'}), patch.object(actions, 'execute') as execute:
            self.assertEqual(self.client.post('/api/printing/execute', json={}).status_code, 403)
            execute.assert_not_called()

    def test_validate_requires_specific_printer(self):
        for data in ({'action':'clear_queue'}, {'action':'restart_spooler','printer':'Other'},
                     {'action':'shell'}, {'action':'clear_queue','printer':'bad\nname'}):
            with self.assertRaises(ValueError):
                actions.validate(data)
        self.assertEqual(actions.validate({'action':'refresh_printers'}), {'action':'refresh_printers','printer':''})
        with self.assertRaises(ValueError):
            actions.validate({'action':'refresh_printers','printer':'Other'})

    def test_printer_name_passed_as_data_not_powershell_code(self):
        name = "Recepção '; Restart-Computer; #"
        with patch.object(actions.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '{"removed":2}'
            self.assertEqual(actions.execute({'action':'clear_queue','printer':name}), {'removed':2})
            args, kwargs = run.call_args
            self.assertNotIn(name, args[0][-1])
            self.assertEqual(json.loads(kwargs['input'])['printer'], name)

    def test_signature_changes_when_target_changes(self):
        self.assertNotEqual(actions.sign('key', b'printer1'), actions.sign('key', b'printer2'))

    def test_service_restart_is_allowlisted_and_passed_as_data(self):
        with self.assertRaises(ValueError):
            actions.validate({'action':'restart_service', 'service':'WinDefend'})
        for service in ('mPacs-DicomWEB','mPacs-DicomWeb2'):
            with self.assertRaises(ValueError):
                actions.validate({'action':'restart_service', 'service':service})
        command = actions.validate({'action':'restart_service','service':'4020'})
        with patch.object(actions.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '{"service":"4020","running":true}'
            self.assertTrue(actions.execute(command)['running'])
            self.assertEqual(json.loads(run.call_args.kwargs['input'])['service'],'4020')
            self.assertNotIn('4020', run.call_args.args[0][-1])

    def test_access_check_uses_isolated_python_probe(self):
        command = actions.validate({'action':'check_service','service':'Spooler'})
        with patch.object(actions.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '{"tested":true,"permissions_ok":true,"status":"Running"}'
            self.assertTrue(actions.execute(command)['tested'])
            args = run.call_args.args[0]
            self.assertEqual(args[0],actions.sys.executable)
            self.assertTrue(args[2].endswith('service_access.py'))
            self.assertEqual(args[3],'Spooler')
            self.assertEqual(run.call_args.kwargs['timeout'],10)
            self.assertNotIn('powershell',str(args).lower())
        with patch.object(actions.subprocess, 'run', side_effect=actions.subprocess.TimeoutExpired('probe',10)):
            self.assertIn('excedeu 10 segundos',actions.execute(command)['error'])

    def test_expired_signed_request_reports_clock_problem_without_execution(self):
        key = 'k' * 64
        body = json.dumps({'action':'check_service','service':'4020','target_ip':'192.0.2.9',
                           'ts':int(time.time())-120,'nonce':'a'*48,'actor':'admin'}).encode()
        with patch.dict(os.environ, {'MONITOR_SERVICE_ACTIONS_ENABLED':'1','MONITOR_SERVICE_ACTION_KEY':key,
                                   'MONITOR_SERVER_IP':'192.0.2.9'}), \
             patch.object(actions.os, 'name', 'nt'), patch.object(actions, 'execute') as execute:
            response = self.client.post('/api/printing/execute', data=body,
                headers={'Content-Type':'application/json','X-Print-Signature':actions.sign(key, body)},
                environ_base={'REMOTE_ADDR':'192.0.2.40'})
            self.assertEqual(response.status_code,400)
            self.assertIn('Relógios',response.json['error'])
            execute.assert_not_called()

    def test_signed_restart_is_limited_to_profile_and_signed_target(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'audit.sqlite')
            key = 'k' * 64
            with patch.dict(os.environ, {'MONITOR_SERVICE_ACTIONS_ENABLED':'1',
                                       'MONITOR_SERVICE_ACTION_KEY':key,
                                       'MONITOR_SERVER_IP':'192.0.2.9'}), \
                 patch.object(actions.os, 'name', 'nt'), \
                 patch('monitor_core.connect_db', side_effect=lambda: sqlite3.connect(path)), \
                 patch.object(actions, 'execute', return_value={'running':True}) as execute:
                for index, (action, service, ip, expected) in enumerate((
                    ('restart_service','4020','192.0.2.9',200),
                    ('restart_service','VivaceWebViewerBackend','192.0.2.9',403),
                    ('restart_service','4020','198.51.100.117',403),
                    ('check_service','5020','192.0.2.9',200),
                    ('check_service','VivaceWebViewerBackend','192.0.2.9',403),
                    ('check_service','5020','198.51.100.117',403),
                )):
                    body = json.dumps({'action':action,'service':service, 'target_ip':ip,
                                       'ts':int(time.time()),'nonce':str(index)*48,'actor':'admin'}).encode()
                    response = self.client.post('/api/printing/execute', data=body,
                        headers={'Content-Type':'application/json','X-Print-Signature':actions.sign(key, body)},
                        environ_base={'REMOTE_ADDR':'192.0.2.40'})
                    self.assertEqual(response.status_code, expected)
                self.assertEqual(execute.call_count,2)

    def test_mongodb_restart_and_access_check_are_allowed_on_117_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'audit.sqlite')
            key = 'k' * 64
            with patch.dict(os.environ, {'MONITOR_SERVICE_ACTIONS_ENABLED':'1',
                                       'MONITOR_SERVICE_ACTION_KEY':key,
                                       'MONITOR_SERVER_IP':'198.51.100.117'}), \
                 patch.object(actions.os, 'name', 'nt'), \
                 patch('monitor_core.connect_db', side_effect=lambda: sqlite3.connect(path)), \
                 patch.object(actions, 'execute', return_value={'running':True}) as execute:
                for index, (action, ip, expected) in enumerate((
                    ('restart_service','198.51.100.117',200),
                    ('check_service','198.51.100.117',200),
                    ('restart_service','198.51.100.115',403),
                )):
                    body = json.dumps({'action':action,'service':'MongoDB','target_ip':ip,
                                       'ts':int(time.time()),'nonce':str(index)*48,'actor':'admin'}).encode()
                    response = self.client.post('/api/printing/execute', data=body,
                        headers={'Content-Type':'application/json','X-Print-Signature':actions.sign(key,body)},
                        environ_base={'REMOTE_ADDR':'192.0.2.40'})
                    self.assertEqual(response.status_code,expected)
                self.assertEqual(execute.call_count,2)

    def test_hub_preserves_known_failure_and_identifies_old_agent(self):
        error = HTTPError('http://agent', 403, 'Forbidden', {}, io.BytesIO(b'{"error":"Controle desabilitado"}'))
        self.assertIn('Controle desabilitado', actions.agent_error(error))
        error = HTTPError('http://agent', 404, 'Not found', {}, io.BytesIO(b'<html>not found</html>'))
        self.assertIn('Atualize app.py', actions.agent_error(error))
        error = HTTPError('http://agent', 500, 'Error', {}, io.BytesIO(b'{"error":"private traceback"}'))
        self.assertNotIn('private traceback', actions.agent_error(error))

    def test_signed_action_exact_target_and_replay_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'audit.sqlite')
            key = 'k' * 64
            body = json.dumps({'action':'clear_queue', 'printer':'Recepção', 'ts':int(time.time()),
                               'nonce':'a' * 48, 'actor':'admin'}).encode()
            headers = {'X-Print-Signature':actions.sign(key, body), 'Content-Type':'application/json'}
            with patch.dict(os.environ, {'MONITOR_PRINT_ACTIONS_ENABLED':'1','MONITOR_PRINT_ACTION_KEY':key}), \
                 patch.object(actions.os, 'name', 'nt'), \
                 patch('monitor_core.connect_db', side_effect=lambda: sqlite3.connect(path)), \
                 patch.object(actions, 'execute', return_value={'removed':3}) as execute:
                response = self.client.post('/api/printing/execute', data=body, headers=headers,
                                            environ_base={'REMOTE_ADDR':'192.0.2.40'})
                self.assertEqual(response.status_code, 200)
                execute.assert_called_once_with({'action':'clear_queue','printer':'Recepção'})
                self.assertEqual(self.client.post('/api/printing/execute', data=body, headers=headers,
                                 environ_base={'REMOTE_ADDR':'192.0.2.40'}).status_code, 409)
                self.assertEqual(execute.call_count, 1)
                altered = body.replace(b'clear_queue', b'restart_spooler')
                self.assertEqual(self.client.post('/api/printing/execute', data=altered, headers=headers,
                                 environ_base={'REMOTE_ADDR':'192.0.2.40'}).status_code, 403)
                self.assertEqual(self.client.post('/api/printing/execute', data=body, headers=headers,
                                 environ_base={'REMOTE_ADDR':'192.0.2.55'}).status_code, 403)


if __name__ == '__main__':
    unittest.main()
