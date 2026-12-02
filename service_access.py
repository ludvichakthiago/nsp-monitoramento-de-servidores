"""Read-only Windows service access probe, run in an isolated Python process."""
import ctypes
from ctypes import wintypes
import json
import sys

import psutil

from windows_services import profile


def inspect_access(name):
    if name not in profile():
        raise ValueError('Serviço não autorizado neste servidor')
    try:
        service = psutil.win_service_get(name).as_dict()
    except psutil.NoSuchProcess:
        matches = [item for item in psutil.win_service_iter()
                   if item.display_name().casefold() == name.casefold()]
        if len(matches) != 1:
            raise ValueError('Serviço não encontrado ou nome ambíguo')
        service = matches[0].as_dict()

    api = ctypes.WinDLL('advapi32.dll', use_last_error=True)
    api.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    api.OpenSCManagerW.restype = wintypes.HANDLE
    api.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    api.OpenServiceW.restype = wintypes.HANDLE
    api.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    api.CloseServiceHandle.restype = wintypes.BOOL
    manager = api.OpenSCManagerW(None, None, 1)
    if not manager:
        raise OSError(ctypes.get_last_error(), 'Acesso ao gerenciador de serviços negado')
    handle = None
    try:
        # Request query/config/dependency/start/stop permissions only. Opening
        # this handle sends no control commands to the service.
        handle = api.OpenServiceW(manager, service['name'], 0x3D)
        error = 0 if handle else ctypes.get_last_error()
        return {
            'tested': True,
            'service': service['name'],
            'status': service['status'],
            'permissions_ok': bool(handle),
            'windows_error': error,
        }
    finally:
        if handle:
            api.CloseServiceHandle(handle)
        api.CloseServiceHandle(manager)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps(inspect_access(sys.argv[1]), ensure_ascii=True), flush=True)
