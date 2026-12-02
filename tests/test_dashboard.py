from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, patch

import app as web
import collector
import monitor_core


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_path = self.root / 'metrics.sqlite'
        self.db_patch = patch.object(monitor_core, 'DB_PATH', self.db_path)
        self.db_patch.start()
        self.env_patch = patch.dict(os.environ, {'MONITOR_SERVERS_FILE': ''})
        self.env_patch.start()
        with self.database() as db:
            monitor_core.setup_db(db)
        self.client = web.app.test_client()

    @contextmanager
    def database(self):
        db = monitor_core.connect_db()
        try:
            with db:
                yield db
        finally:
            db.close()

    def tearDown(self):
        self.env_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def test_linux_collector_imports_without_windows_memory_module(self):
        path = Path(collector.__file__)
        spec = importlib.util.spec_from_file_location('collector_linux_probe', path)
        module = importlib.util.module_from_spec(spec)
        with patch.object(os, 'name', 'posix'), patch.dict('sys.modules', {'service_memory':None}):
            spec.loader.exec_module(module)
        self.assertTrue(callable(module.run))

    def test_legacy_name_is_renamed_without_overwriting_custom_names(self):
        with patch.dict(os.environ, MONITOR_SERVER_NAME='SRVD40'):
            self.assertEqual(monitor_core.server_name(), 'Servidor Exemplo B')
            self.assertEqual(self.client.get('/api/servers').json['servers'][0]['name'], 'Servidor Exemplo B')
        with patch.dict(os.environ, MONITOR_SERVER_NAME='Servidor Exemplo C'):
            self.assertEqual(monitor_core.server_name(), 'Servidor Exemplo C')

    def test_local_history_exposes_existing_network_rates(self):
        ts = int(time.time())
        with self.database() as db:
            db.execute('INSERT INTO metrics VALUES(?,?,?,?,?)', (ts, 10, 20, 125000, 250000))
        response = self.client.get('/api/history?hours=6')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['points'][0]['net_rx_bytes_sec'], 125000)
        self.assertIn('net_interface', response.json)

    def test_postgresql_filters_configured_databases_with_parameters(self):
        connection = MagicMock()
        cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [('hnsp',123456)]
        driver = SimpleNamespace(connect=Mock(return_value=connection))
        with patch.dict(os.environ, MONITOR_PG_DSN='host=local dbname=hnsp', MONITOR_PG_DATABASES='hnsp, hnsp'), \
             patch.dict('sys.modules', {'psycopg':driver}), self.database() as db:
            collector.check_postgresql(db,100)
            self.assertEqual(db.execute('SELECT status FROM pg_checks WHERE ts=100').fetchone()[0],'ok')
            self.assertEqual(db.execute('SELECT db_name FROM pg_sizes WHERE ts=100').fetchone()[0],'hnsp')
        query, parameters = cursor.execute.call_args.args
        self.assertIn('datname::text = ANY(%s::text[])',query)
        self.assertEqual(parameters,(['hnsp'],['hnsp']))

    def test_missing_or_inaccessible_configured_database_reports_failure(self):
        connection = MagicMock()
        cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        driver = SimpleNamespace(connect=Mock(return_value=connection))
        with patch.dict(os.environ, MONITOR_PG_DSN='host=local dbname=hnsp', MONITOR_PG_DATABASES='hnsp'), \
             patch.dict('sys.modules', {'psycopg':driver}), self.database() as db:
            collector.check_postgresql(db,100)
            self.assertEqual(db.execute('SELECT status FROM pg_checks WHERE ts=100').fetchone()[0],'error')
            self.assertEqual(db.execute('SELECT count(*) FROM pg_sizes').fetchone()[0],0)

    def test_postgresql_without_filter_keeps_existing_discovery(self):
        connection = MagicMock()
        cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [('postgres',123),('hnsp',456)]
        driver = SimpleNamespace(connect=Mock(return_value=connection))
        with patch.dict(os.environ, MONITOR_PG_DSN='host=local dbname=postgres', MONITOR_PG_DATABASES=''), \
             patch.dict('sys.modules', {'psycopg':driver}), self.database() as db:
            collector.check_postgresql(db,100)
            self.assertEqual(db.execute('SELECT count(*) FROM pg_sizes').fetchone()[0],2)
        self.assertEqual(cursor.execute.call_args.args[1],(None,None))

    def configure_firewall(self):
        path = self.root / 'servers.json'
        path.write_text(json.dumps([{'id':'fw1','name':'Firewall 1','ip':'192.0.2.1','type':'snmp',
                                     'community_env':'PRIVATE_TEST_ENV','critical_services':[],'role':'Firewall'}]))
        os.environ['MONITOR_SERVERS_FILE'] = str(path)

    def test_hub_overrides_legacy_required_flag_for_optional_frontend(self):
        path = self.root / 'servers.json'
        frontend = 'vivacevivaceconnectfrontend.exe'
        path.write_text(json.dumps([{'id':'node-app','name':'Servidor de aplicação exemplo','ip':'198.51.100.117',
                                     'url':'http://198.51.100.117:8765','critical_services':[frontend]}]))
        os.environ['MONITOR_SERVERS_FILE'] = str(path)
        payload = {'now':100,'collector_last_sample':100,'network':{},'postgres':{},'disks':[],
                   'services':[{'id':frontend,'name':'Vivace Frontend','required':True,'status':'inactive'}]}
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode()
        with patch.object(web,'build_opener',return_value=opener):
            result = self.client.get('/api/overview?server=node-app').json
        self.assertFalse(result['services'][0]['required'])
        configuration = monitor_core.configured_servers()['node-app']
        self.assertNotIn(frontend,configuration['critical_services'])
        self.assertIn('VivaceWebViewerBackend',configuration['critical_services'])
        self.assertIn('MongoDB',configuration['critical_services'])

    def test_virtualbox_cache_and_history_do_not_query_ssh_in_http_request(self):
        path = self.root / 'servers.json'
        path.write_text(json.dumps([{'id':'node-hypervisor','name':'Hipervisor exemplo','ip':'198.51.100.94','type':'virtualbox',
                                     'ssh_key_file':'private-key','ssh_known_hosts_file':'private-hosts','ssh_user':'ti'}]))
        os.environ['MONITOR_SERVERS_FILE'] = str(path)
        now = int(time.time())
        data = {'_cpu_ticks':{'total':1,'idle':1},'virtual_machines':{'status':'ok','vms':[]},
                'network':{'interface':'eth0','rx_bytes_sec':100,'tx_bytes_sec':200}}
        with self.database() as db:
            db.execute('INSERT INTO virtualbox_samples VALUES(?,?,?,?,?)', ('node-hypervisor',now,20,30,json.dumps(data)))
        with patch('virtualbox_monitor.sample') as sample:
            response = self.client.get('/api/overview?server=node-hypervisor')
            self.assertEqual(response.status_code,200)
            self.assertNotIn('_cpu_ticks',response.json)
            self.assertEqual(response.json['server'],'Hipervisor exemplo')
            history = self.client.get('/api/history?server=node-hypervisor').json
            self.assertEqual(history['points'][0]['net_rx_bytes_sec'],100)
            sample.assert_not_called()
        self.assertNotIn('private-key',self.client.get('/api/servers').get_data(as_text=True))
        with self.database() as db:
            db.execute('UPDATE virtualbox_samples SET ts=?', (now-200,))
        self.assertEqual(self.client.get('/api/overview?server=node-hypervisor').status_code,502)

    def test_snmp_history_preserves_interface_and_missing_rate(self):
        self.configure_firewall()
        ts = int(time.time())
        with self.database() as db:
            for i, interface in enumerate(('re0','re1')):
                snapshot = {'network':{'interface':interface,'rx_bytes_sec':None if i else 1000,'tx_bytes_sec':2000}}
                db.execute('INSERT INTO snmp_samples VALUES(?,?,?,?,?)', ('fw1', ts-30+i*30, 2, 30, json.dumps(snapshot)))
        response = self.client.get('/api/history?server=fw1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([p['net_interface'] for p in response.json['points']], ['re0','re1'])
        self.assertIsNone(response.json['points'][1]['net_rx_bytes_sec'])
        self.assertNotIn('snapshot', response.json['points'][0])

    def test_registry_exposes_roles_without_community_reference(self):
        self.configure_firewall()
        result = self.client.get('/api/servers').json
        self.assertIn('role', result['servers'][1])
        self.assertNotIn('PRIVATE_TEST_ENV', json.dumps(result))

    def test_stale_firewall_is_not_healthy(self):
        self.configure_firewall()
        with self.database() as db:
            db.execute('INSERT INTO snmp_samples VALUES(?,?,?,?,?)', ('fw1', int(time.time())-200, 2, 30, '{}'))
        self.assertEqual(self.client.get('/api/overview?server=fw1').status_code, 502)

    def test_windows_role_service_discovery(self):
        def get_service(name):
            if name in ('NTDS','DNS','DHCPServer','Spooler'):
                return SimpleNamespace(as_dict=lambda:{'display_name':name,'status':'running'})
            raise web.psutil.NoSuchProcess(0)
        import windows_services
        with patch.dict(os.environ, MONITOR_SERVER_IP='192.0.2.50'), patch('psutil.win_service_get',side_effect=get_service,create=True):
            services = windows_services.collect()
        self.assertEqual({s['id'] for s in services}, {'NTDS','DNS','DHCPServer'})
        self.assertTrue(all(s['status']=='active' for s in services))

    def test_collector_retains_multiple_interfaces(self):
        stop = threading.Event()
        calls = []
        def wait(seconds):
            calls.append(seconds)
            if len(calls) >= 2:
                stop.set()
        stats = {'Ethernet 50':SimpleNamespace(isup=True,speed=1000), 'Ethernet 51':SimpleNamespace(isup=False,speed=1000)}
        counters1 = {name:SimpleNamespace(bytes_recv=100,bytes_sent=200) for name in stats}
        counters2 = {name:SimpleNamespace(bytes_recv=400,bytes_sent=800) for name in stats}
        with patch.object(collector,'STOP',stop), patch.object(stop,'wait',side_effect=wait), patch('collector.psutil.cpu_percent',return_value=10), patch('collector.psutil.virtual_memory',return_value=SimpleNamespace(percent=30)), patch('collector.psutil.net_io_counters',side_effect=[counters1,counters2]), patch('collector.psutil.net_if_stats',return_value=stats), patch.object(collector, 'time', SimpleNamespace(time=iter([1000,1030]).__next__, monotonic=time.monotonic)):
            collector.run()
        with self.database() as db:
            values = json.loads(db.execute('SELECT interfaces FROM net_samples ORDER BY ts DESC LIMIT 1').fetchone()[0])
        self.assertEqual(len(values),2)
        self.assertEqual(values[0]['rx_bytes_sec'],10)
        self.assertFalse(values[1]['up'])

    def test_health_configuration_preserves_existing_firewalls(self):
        spec = importlib.util.spec_from_file_location('configure_health', Path(__file__).resolve().parents[1]/'deploy'/'configure-health.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        path = self.root/'registry.json'
        original=[{'id':'node-agent','ip':'192.0.2.50','url':'http://192.0.2.50:8765'},
                  {'id':'fw1','ip':'192.0.2.1','interface':'re2','community_env':'PRIVATE_ENV'}]
        path.write_text(json.dumps(original))
        module.configure(path)
        updated=json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(updated[1],original[1])
        self.assertIn('DHCPServer',updated[0]['critical_services'])
        self.assertEqual(len(list(self.root.glob('registry.json.backup-*'))),1)


if __name__ == '__main__':
    unittest.main()
