import os
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from monitor_core import setup_db
from snmp_monitor import HOST, STORAGE, INTERFACES, MEMORY, FILESYSTEMS, Client, read_disks, decode_memory, decode_storage, parse_output, sample


class SNMPTests(unittest.TestCase):
    def test_parse_numeric_and_missing_values(self):
        result = parse_output('.1.2.3 = 42\n.1.2.4 = "igb0"\n.1.2.5 = No Such Object available\n')
        self.assertEqual(result['.1.2.3'], '42')
        self.assertEqual(result['.1.2.4'], 'igb0')

    def test_storage_separates_ram_disk_swap_and_invalid(self):
        values = {}
        for index, kind, used in [('1', '2', '50'), ('2', '4', '99'), ('3', '3', '10'), ('4', '4', '101')]:
            for column, value in [('2', HOST + '.2.1.' + kind), ('3', '/'), ('4', '1024'), ('5', '100'), ('6', used)]:
                values[STORAGE + '.' + column + '.' + index] = value
        disks, memory = decode_storage(values)
        self.assertEqual(len(disks), 1)
        self.assertEqual(disks[0]['percent'], 99)
        self.assertEqual(disks[0]['free_bytes'], 1024)
        self.assertEqual(memory['ram_percent'], 50)
        self.assertEqual(memory['ram_total_bytes'], 102400)

    def test_pfsense_filesystem_mapping_reads_root_without_malloc_walk(self):
        queries = []
        def query(oid, walk=True):
            queries.append((oid, walk))
            if oid == FILESYSTEMS + '.2':
                return {FILESYSTEMS + '.2.1':'/', FILESYSTEMS + '.2.2':'/dev', FILESYSTEMS + '.2.3':'/var/run', FILESYSTEMS + '.2.4':'/var/dhcpd/dev'}
            if oid == FILESYSTEMS + '.7':
                return {FILESYSTEMS + '.7.1':'4', FILESYSTEMS + '.7.2':'5', FILESYSTEMS + '.7.3':'6', FILESYSTEMS + '.7.4':'7'}
            if not walk:
                self.assertEqual(oid, [STORAGE + '.' + field + '.4' for field in ('2','3','4','5','6')])
                return {STORAGE+'.2.4': HOST+'.2.1.4', STORAGE+'.3.4':'root volume', STORAGE+'.4.4':'4096', STORAGE+'.5.4':'100000', STORAGE+'.6.4':'25000'}
            raise AssertionError('Unexpected full storage walk')
        disks = read_disks(query)
        self.assertEqual(len(disks),1)
        self.assertEqual(disks[0]['mountpoint'],'/')
        self.assertEqual(disks[0]['percent'],25)
        self.assertEqual(disks[0]['free_bytes'],307200000)
        self.assertEqual(len(queries),3)

    def test_pfsense_ufs_type_in_storage_entry(self):
        # Real diagnostic: bsnmpd exposes hrFSType (Berkeley FFS/UFS) here
        # instead of the usual hrStorageFixedDisk value.
        values = parse_output('.1.3.6.1.2.1.25.2.3.1.2.4 = .1.3.6.1.2.1.25.3.9.3\n.1.3.6.1.2.1.25.2.3.1.3.4 = "/, type: ufs, dev: /dev/ufsid/58efa922f4c8924e"\n.1.3.6.1.2.1.25.2.3.1.4.4 = 4096\n.1.3.6.1.2.1.25.2.3.1.5.4 = 117753033\n.1.3.6.1.2.1.25.2.3.1.6.4 = 1133477')
        disks, _ = decode_storage(values, {'4':'/'})
        self.assertEqual(len(disks),1)
        self.assertEqual(disks[0]['mountpoint'],'/')
        self.assertEqual(disks[0]['total_bytes'],117753033*4096)
        self.assertEqual(disks[0]['used_bytes'],1133477*4096)
        self.assertEqual(disks[0]['percent'],1.0)
        # Never interpret an unrelated entry as a disk without mount mapping.
        self.assertEqual(decode_storage(values)[0],[])

    def test_mapped_filesystem_without_valid_capacity_stays_unknown(self):
        def query(oid, walk=True):
            if oid == FILESYSTEMS+'.2': return {FILESYSTEMS+'.2.1':'/'}
            if oid == FILESYSTEMS+'.7': return {FILESYSTEMS+'.7.1':'4'}
            return {}
        self.assertEqual(read_disks(query),[])

    def make_sample(self, old=None, agent_ticks=10000, host_ticks='900000', interface='igb0'):
        server = {'id': 'fw1', 'ip': '192.0.2.1', 'community_env': 'TEST_COMMUNITY', 'interface': interface}
        def query(client, oids, walk=False):
            oid = oids[0]
            if not walk and oid == HOST + ".1.1.0":
                return {HOST + '.1.1.0': host_ticks, '.1.3.6.1.2.1.1.3.0': str(agent_ticks)}
            if oid == HOST + '.3.3.1.2':
                return {oid + '.1': '20', oid + '.2': '40'}
            if oid == INTERFACES + '.1':
                return {INTERFACES + '.1.1': 'igb0'}
            if walk and oid == INTERFACES + '.6':
                return {INTERFACES + '.6.1': '4000'}
            if walk and oid == INTERFACES + '.10':
                return {INTERFACES + '.10.1': '8000'}
            if oid == '.1.3.6.1.2.1.2.2.1.8':
                return {oid + '.1': '1'}
            return {}
        with patch.dict(os.environ, TEST_COMMUNITY='private-test-value'), patch.object(Client, 'query', query), patch('snmp_monitor.time.time', return_value=100):
            return sample(server, old or {})

    def test_real_pfsense_memory_from_ucd(self):
        memory = decode_memory({MEMORY + '.5.0': '2039088', MEMORY + '.6.0': '1575548'})
        self.assertEqual(memory['ram_total_bytes'], 2088026112)
        self.assertEqual(memory['ram_used_bytes'], 474664960)
        self.assertEqual(memory['ram_percent'], 22.7)

    def test_invalid_ucd_memory_is_unknown(self):
        for total, available in [('0', '0'), ('100', '101'), ('100', '-1'), ('No Such Object', '10')]:
            self.assertEqual(decode_memory({MEMORY + '.5.0': total, MEMORY + '.6.0': available}), {})

    def test_typed_counter64_diagnostic(self):
        values = parse_output('.1.3.6.1.2.1.31.1.1.1.6.2 = Counter64: 2608860196705')
        self.assertEqual(values[INTERFACES + '.6.2'], '2608860196705')

    def test_first_sample_and_correct_uptime(self):
        data, _ = self.make_sample()
        self.assertEqual(data['cpu_percent'], 30)
        self.assertEqual(data['uptime_seconds'], 9000)
        self.assertEqual(data['agent_uptime_seconds'], 100)
        self.assertIsNone(data['ram_percent'])
        self.assertIsNone(data['network']['rx_bytes_sec'])
        self.assertTrue(data['network']['up'])

    def test_counter_rates(self):
        data, _ = self.make_sample({'1': (70, 1000, 2000, 7000)})
        self.assertEqual(data['network']['rx_bytes_sec'], 100)
        self.assertEqual(data['network']['tx_bytes_sec'], 200)

    def test_restart_does_not_invent_traffic(self):
        data, _ = self.make_sample({'1': (70, 1000, 2000, 20000)})
        self.assertIsNone(data['network']['rx_bytes_sec'])

    def test_counter_reset_does_not_invent_traffic(self):
        data, _ = self.make_sample({'1': (70, 9000, 9000, 7000)})
        self.assertIsNone(data['network']['rx_bytes_sec'])

    def test_no_guess_of_interface_or_host_uptime(self):
        data, _ = self.make_sample(host_ticks='No Such Object', interface='')
        self.assertIsNone(data['uptime_seconds'])
        self.assertIsNone(data['network']['rx_bytes_sec'])
        self.assertEqual(len(data['interfaces']), 1)

    def test_community_not_in_command_arguments(self):
        with patch('snmp_monitor.subprocess.run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '.1.2.3 = 42'
            client = Client({'ip': '192.0.2.1'}, '/private/snmp')
            self.assertEqual(client.query(['.1.2.3']), {'.1.2.3': '42'})
            self.assertNotIn('-c', run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs['env']['SNMPCONFPATH'], '/private/snmp')

    def test_walk_uses_getnext_for_old_pfsense(self):
        with patch('snmp_monitor.subprocess.run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = INTERFACES + '.6.1 = 6328650206'
            client = Client({'ip': '192.0.2.1'}, '/private/snmp')
            values = client.query([INTERFACES + '.6'], walk=True)
            self.assertEqual(run.call_args.args[0][0], '/usr/bin/snmpwalk')
            self.assertEqual(values[INTERFACES + '.6.1'], '6328650206')

    def test_additive_schema_preserves_existing_metrics(self):
        db = sqlite3.connect(':memory:')
        setup_db(db)
        db.execute('INSERT INTO metrics(ts,cpu_pct,ram_pct) VALUES(1,10,20)')
        db.commit()
        setup_db(db)
        self.assertEqual(db.execute('SELECT cpu_pct FROM metrics').fetchone()[0], 10)
        for server in ('fw1', 'fw2'):
            db.execute('INSERT INTO snmp_samples VALUES(?,1,NULL,NULL,?)', (server, '{}'))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM snmp_samples').fetchone()[0], 2)
        db.close()


if __name__ == '__main__':
    unittest.main()
