import json
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
import tempfile
from unittest.mock import patch

import virtualbox_probe
import virtualbox_monitor

FIRST = 'd8958372-c65c-428d-b09f-652837d5769f'
SECOND = '1b4ab945-e873-413b-bb1f-982054453717'


class VirtualBoxTests(unittest.TestCase):
    def test_registry_add_preserves_other_hosts_and_does_not_duplicate(self):
        script = Path(__file__).resolve().parents[1] / 'deploy' / 'add-virtualbox.py'
        spec = importlib.util.spec_from_file_location('add_virtualbox',script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry, entry = root / 'servers.json', root / 'entry.json'
            firewall = {'id':'fw1','ip':'192.0.2.1','type':'snmp','community_env':'PRIVATE_REFERENCE'}
            registry.write_text(json.dumps([firewall]),encoding='utf-8')
            definition = self.server()
            definition['type'] = 'virtualbox'
            entry.write_text(json.dumps(definition),encoding='utf-8')
            module.configure(registry,entry)
            module.configure(registry,entry)
            result = json.loads(registry.read_text(encoding='utf-8'))
            self.assertEqual(len(result),2)
            self.assertEqual(result[0],firewall)
            self.assertEqual(result[1]['ip'],'198.51.100.94')
            self.assertTrue(list(root.glob('servers.json.backup-*')))

    def test_registered_and_running_are_not_confused(self):
        def run(args, timeout):
            if args[1:] == ['list','vms']:
                return '"srvGlpi" {' + FIRST + '}\n"TelefoniaVoIP" {' + SECOND + '}\n'
            self.assertEqual(args[1],'showvminfo')
            self.assertEqual(args[-1],'--machinereadable')
            return 'VMState="running"\n' if args[2] == FIRST else 'VMState="poweroff"\n'
        data = virtualbox_probe.virtual_machines(run)
        self.assertEqual(data['status'],'ok')
        self.assertEqual({item['name']:item['state'] for item in data['vms']},
                         {'srvGlpi':'running','TelefoniaVoIP':'poweroff'})

    def test_query_failure_is_unknown_not_poweroff(self):
        def run(args, timeout):
            if args[1] == 'list':
                return '"srvGlpi" {' + FIRST + '}\n'
            raise ValueError('timeout')
        self.assertEqual(virtualbox_probe.virtual_machines(run)['vms'][0]['state'],'unknown')
        self.assertEqual(virtualbox_probe.virtual_machines(lambda *args: '')['status'],'empty')
        def fail(*args):
            raise OSError('unavailable')
        self.assertEqual(virtualbox_probe.virtual_machines(fail)['status'],'error')

    def test_inventory_rejects_non_uuid_inputs_and_handles_names(self):
        with self.assertRaises(ValueError):
            virtualbox_probe.inventory('"malicious" {--delete}')
        items = virtualbox_probe.inventory('"VM \\"TI\\"" {' + FIRST + '}\n"duplicate" {' + FIRST + '}')
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['name'],'VM "TI"')

    def server(self):
        return {'id':'node-hypervisor','name':'Hipervisor exemplo','ip':'198.51.100.94','ssh_user':'ti',
                'ssh_key_file':str(Path.cwd() / '.test-tmp' / 'key'),
                'ssh_known_hosts_file':str(Path.cwd() / '.test-tmp' / 'hosts')}

    def payload(self, total, idle, rx):
        return {'_cpu_ticks':{'total':total,'idle':idle},'uptime_seconds':100,
                'ram_percent':30,'ram_total_bytes':1000,'ram_used_bytes':300,'disks':[],
                'network':{'interface':'eth0','up':True},
                'interfaces':[{'interface':'eth0','up':True,'rx_total_bytes':rx,'tx_total_bytes':rx}],
                'virtual_machines':{'status':'ok','vms':[{'id':FIRST,'name':'VM','state':'running'}]}}

    def test_ssh_is_strict_read_only_and_computes_host_rates(self):
        with patch.object(virtualbox_monitor.subprocess, 'run') as run, \
             patch.object(virtualbox_monitor.time, 'time', side_effect=[100,130]):
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(self.payload(100,50,1000)))
            first = virtualbox_monitor.sample(self.server())
            self.assertIsNone(first['cpu_percent'])
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(self.payload(200,75,4000)))
            second = virtualbox_monitor.sample(self.server(),first)
            self.assertEqual(second['cpu_percent'],75)
            self.assertEqual(second['network']['rx_bytes_sec'],100)
            args = run.call_args.args[0]
            self.assertIn('-oStrictHostKeyChecking=yes',args)
            self.assertIn('-oBatchMode=yes',args)
            self.assertEqual(args[-1],'ti@198.51.100.94')
            self.assertEqual(run.call_args.kwargs['timeout'],30)

    def test_failed_ssh_does_not_return_empty_healthy_inventory(self):
        with patch.object(virtualbox_monitor.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stdout='')):
            with self.assertRaises(ValueError):
                virtualbox_monitor.sample(self.server())

    def test_phone_and_unimed_are_excluded_only_for_host_94(self):
        payload = self.payload(100,50,1000)
        payload['virtual_machines']['vms'].extend([
            {'id':SECOND,'name':'TelefoniaVoIP','state':'poweroff'},
            {'id':'cac82b4a-29f5-41f0-87d9-3ee69d58b4c2','name':'srvunimed','state':'unknown'},
        ])
        with patch.object(virtualbox_monitor.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps(payload))):
            result = virtualbox_monitor.sample(self.server())
            self.assertEqual([vm['name'] for vm in result['virtual_machines']['vms']],['VM'])
            another_host = self.server()
            another_host['ip'] = '198.51.100.95'
            self.assertEqual(len(virtualbox_monitor.sample(another_host)['virtual_machines']['vms']),3)
