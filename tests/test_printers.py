import json
import os
import subprocess
import unittest
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import printer_monitor


class PrinterTests(unittest.TestCase):
    def collect(self, printers, watch=None, now=None):
        result = SimpleNamespace(returncode=0, stdout=json.dumps({'printers':printers}))
        with patch.object(printer_monitor.subprocess, 'run', return_value=result):
            return printer_monitor.collect(watch, now)

    def test_empty_inventory_is_successful(self):
        self.assertEqual(self.collect([]), {'status':'ok','printers':[]})

    def test_names_ports_and_jobs_are_preserved_without_document_details(self):
        data = self.collect([{'name':'Zebra recepção','port':'IP_203.0.113.20','address':'203.0.113.20',
                              'status':'Normal','job_details':[{'id':1},{'id':2},{'id':3}],
                              'shared':True,'share_name':'Recepção','document':'private'}])
        printer = data['printers'][0]
        self.assertEqual(printer['name'],'Zebra recepção')
        self.assertEqual(printer['jobs'],3)
        self.assertNotIn('document',printer)

    def test_missing_job_count_stays_unknown(self):
        self.assertIsNone(self.collect([{'name':'Printer'}])['printers'][0]['jobs'])

    def test_queue_count_comes_from_jobs_even_when_printer_count_is_missing_or_wrong(self):
        printer = {'name':'Offline','status':'Offline','jobs':0,
                   'job_details':[{'id':12,'status':'Offline'}]}
        self.assertEqual(self.collect([printer])['printers'][0]['jobs'],1)
        printer['job_details'] = []
        self.assertEqual(self.collect([printer])['printers'][0]['jobs'],0)
        printer['job_details'] = None
        self.assertIsNone(self.collect([printer])['printers'][0]['jobs'])

    def test_print_job_errors_and_stall_tracking(self):
        watch = {}
        printer = {'name':'Printer','jobs':1,'job_details':[{'id':4,'submitted':'12345','status':'Printing','pages_printed':0,'size':2000}]}
        self.assertEqual(self.collect([printer],watch,0)['printers'][0]['stalled_jobs'],0)
        self.assertEqual(self.collect([printer],watch,599)['printers'][0]['stalled_jobs'],0)
        self.assertEqual(self.collect([printer],watch,600)['printers'][0]['stalled_jobs'],1)
        printer['job_details'][0]['pages_printed']=1
        self.assertEqual(self.collect([printer],watch,601)['printers'][0]['stalled_jobs'],0)
        printer['job_details'][0]['status']='Error, UserIntervention'
        self.assertEqual(self.collect([printer],watch,602)['printers'][0]['problem_jobs'],1)
        self.collect([],watch,603)
        self.assertEqual(watch,{})

    def test_completed_and_inaccessible_jobs_are_not_marked_stuck(self):
        printer={'name':'Printer','job_details':[{'id':2,'submitted':'123','status':'Retained','pages_printed':0}]}
        watch={}
        self.collect([printer],watch,0)
        self.assertEqual(self.collect([printer],watch,1200)['printers'][0]['stalled_jobs'],0)
        item=self.collect([{'name':'Printer','job_details':None}])['printers'][0]
        self.assertFalse(item['queue_checked'])
        self.assertIsNone(item['problem_jobs'])

    def test_failed_command_is_not_an_empty_healthy_inventory(self):
        with patch.object(printer_monitor.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stdout='')):
            with self.assertRaises(ValueError):
                printer_monitor.collect()

    def test_no_query_runs_in_http_overview_and_stale_data_is_cleared(self):
        with patch.dict(os.environ, MONITOR_PRINTERS_ENABLED='1'), patch.object(app,'read_db',return_value=[{'ts':100,'payload':json.dumps({'status':'ok','printers':[{'name':'Old'}]})}]), patch.object(printer_monitor,'collect') as collect:
            self.assertEqual(app.printer_overview(300)['status'],'stale')
            self.assertEqual(app.printer_overview(300)['printers'],[])
            collect.assert_not_called()

    def test_feature_is_opt_in_per_agent(self):
        with patch.dict(os.environ, MONITOR_PRINTERS_ENABLED='0'), patch.object(app,'read_db') as read:
            self.assertIsNone(app.printer_overview(100))
            read.assert_not_called()

    def test_manual_refresh_gets_a_new_collection_and_updates_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'metrics.sqlite')
            db = sqlite3.connect(path)
            db.execute('CREATE TABLE printer_snapshot (id INTEGER PRIMARY KEY, ts INTEGER, payload TEXT)')
            db.execute('CREATE TABLE printer_refresh (id TEXT PRIMARY KEY, ts INTEGER, payload TEXT)')
            db.execute('INSERT INTO printer_refresh VALUES(?,?,NULL)', ('requested', int(time.time())))
            db.commit()
            stop = threading.Event()
            fresh = {'status':'ok','printers':[{'name':'Test','jobs':2}]}
            def collect(watch):
                stop.set()
                return fresh
            with patch.object(printer_monitor, 'connect_db', return_value=db), \
                 patch.object(printer_monitor, 'collect', side_effect=collect):
                printer_monitor.run(stop)
            with closing(sqlite3.connect(path)) as check:
                response = json.loads(check.execute('SELECT payload FROM printer_refresh').fetchone()[0])
                self.assertEqual(response['printers'][0]['jobs'],2)
                self.assertIn('checked_at',response)
                self.assertEqual(json.loads(check.execute('SELECT payload FROM printer_snapshot').fetchone()[0]),fresh)


if __name__ == '__main__':
    unittest.main()
