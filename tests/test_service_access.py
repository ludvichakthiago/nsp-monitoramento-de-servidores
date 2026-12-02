import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import service_access


class ServiceAccessTests(unittest.TestCase):
    def probe(self, granted):
        api = SimpleNamespace(OpenSCManagerW=Mock(return_value=11),
                              OpenServiceW=Mock(return_value=22 if granted else None),
                              CloseServiceHandle=Mock(return_value=True))
        item = SimpleNamespace(as_dict=lambda:{'name':'Spooler','status':'running'})
        with patch.object(service_access, 'profile', return_value=('Spooler',)), \
             patch.object(service_access.psutil, 'win_service_get', return_value=item, create=True), \
             patch.object(service_access.ctypes, 'WinDLL', return_value=api, create=True), \
             patch.object(service_access.ctypes, 'get_last_error', return_value=5, create=True):
            result = service_access.inspect_access('Spooler')
        api.OpenSCManagerW.assert_called_once_with(None,None,1)
        api.OpenServiceW.assert_called_once_with(11,'Spooler',0x3D)
        self.assertEqual(api.CloseServiceHandle.call_count,2 if granted else 1)
        self.assertEqual(api.CloseServiceHandle.call_args.args,(11,))
        return result

    def test_permission_granted_only_opens_and_closes_handles(self):
        result = self.probe(True)
        self.assertTrue(result['tested'])
        self.assertTrue(result['permissions_ok'])
        self.assertEqual(result['windows_error'],0)
        self.assertEqual(result['status'],'running')

    def test_permission_denied_is_reported_and_manager_is_closed(self):
        result = self.probe(False)
        self.assertFalse(result['permissions_ok'])
        self.assertEqual(result['windows_error'],5)

    def test_non_profile_service_is_rejected_before_windows_calls(self):
        with patch.object(service_access, 'profile', return_value=('Spooler',)), \
             patch.object(service_access.ctypes, 'WinDLL', create=True) as native:
            with self.assertRaises(ValueError):
                service_access.inspect_access('WinDefend')
            native.assert_not_called()
