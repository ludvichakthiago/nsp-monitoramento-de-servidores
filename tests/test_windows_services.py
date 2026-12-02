import os
import time
import unittest
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import windows_services


class WindowsServicesTests(unittest.TestCase):
    def test_mongodb_is_monitored_and_required_on_117(self):
        with patch.dict(os.environ, MONITOR_SERVER_IP='198.51.100.117'):
            names, required = windows_services.configured()
            self.assertIn('MongoDB',names)
            self.assertIn('MongoDB',required)
            self.assertIn('MongoDB',windows_services.profile())
        with patch.dict(os.environ, MONITOR_SERVER_IP='198.51.100.115', MONITOR_WINDOWS_SERVICES='', MONITOR_CRITICAL_SERVICES=''):
            self.assertNotIn('MongoDB',windows_services.configured()[0])
    def test_dicom_web_services_are_visible_but_optional_and_not_controllable(self):
        with patch.dict(os.environ, MONITOR_SERVER_IP='198.51.100.115',
                        MONITOR_CRITICAL_SERVICES='mPacs-DicomWEB,mPacs-DicomWeb2'):
            names, required = windows_services.configured()
            for name in ('mPacs-DicomWEB','mPacs-DicomWeb2'):
                self.assertIn(name,names)
                self.assertNotIn(name,required)
                self.assertNotIn(name,windows_services.profile())
    def test_service_query_runs_outside_api_with_timeout(self):
        with patch.object(windows_services.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='[]')) as run:
            self.assertEqual(windows_services.collect_isolated(), [])
            self.assertEqual(run.call_args.kwargs['timeout'],10)
            self.assertEqual(run.call_args.args[0][0],windows_services.sys.executable)
        with patch.object(windows_services.subprocess, 'run', side_effect=subprocess.TimeoutExpired('query',10)):
            with self.assertRaises(subprocess.TimeoutExpired):
                windows_services.collect_isolated()
    def test_profile_can_match_exact_display_name(self):
        def get(name):
            raise windows_services.psutil.NoSuchProcess(0)
        alias = SimpleNamespace(as_dict=lambda:{'name':'internal_dicom',
                                                'display_name':'mPacs-DicomServer1','status':'running'})
        with patch.dict(os.environ, MONITOR_SERVER_IP='198.51.100.115'), \
             patch.object(windows_services.psutil, 'win_service_get', side_effect=get, create=True), \
             patch.object(windows_services.psutil, 'win_service_iter', return_value=iter([alias]), create=True):
            items = windows_services.collect()
        self.assertEqual(items[0]['id'],'mPacs-DicomServer1')
        self.assertEqual(items[0]['status'],'active')
        self.assertEqual(items[1]['status'],'missing')

    def test_spooler_only_on_print_server_and_profiles_are_required(self):
        for ip in ('192.0.2.9', '192.0.2.50', '198.51.100.115', '198.51.100.117'):
            with patch.dict(os.environ, {'MONITOR_SERVER_IP':ip, 'MONITOR_WINDOWS_SERVICES':'Spooler',
                                       'MONITOR_CRITICAL_SERVICES':'Spooler'}):
                names, required = windows_services.configured()
                self.assertEqual('Spooler' in names, ip == '192.0.2.9')
                self.assertEqual('Spooler' in required, ip == '192.0.2.9')
                optional = set(windows_services.optional_services(windows_services.ADDRESSES.get(ip)))
                self.assertTrue(set(windows_services.profile()) - optional <= required)

    def test_vivace_frontend_is_optional_and_still_controllable(self):
        with patch.dict(os.environ, MONITOR_SERVER_IP='198.51.100.117',
                        MONITOR_CRITICAL_SERVICES='vivacevivaceconnectfrontend.exe,VivaceWebViewerBackend,MongoDB'):
            names, required = windows_services.configured()
            self.assertIn('vivacevivaceconnectfrontend.exe',names)
            self.assertIn('vivacevivaceconnectfrontend.exe',windows_services.profile())
            self.assertNotIn('vivacevivaceconnectfrontend.exe',required)
            self.assertTrue({'VivaceWebViewerBackend','MongoDB'} <= required)

    def test_http_reader_never_queries_windows_and_expires_old_status(self):
        sample = [{'id':'4020','name':'Manager','status':'active','required':True}]
        with patch.dict(os.environ, MONITOR_SERVER_IP='192.0.2.9'), \
             patch.object(windows_services, 'collect') as collect:
            with patch.object(windows_services, '_snapshot', (time.monotonic(), sample)):
                self.assertEqual(windows_services.states(), sample)
            with patch.object(windows_services, '_snapshot', (time.monotonic()-90, sample)):
                states = windows_services.states()
                self.assertTrue(all(item['status'] == 'unknown' for item in states))
                self.assertEqual({item['id'] for item in states}, {'Spooler','4020','5020'})
            collect.assert_not_called()
