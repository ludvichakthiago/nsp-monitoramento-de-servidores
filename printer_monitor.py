"""Read-only Windows print-queue inventory, sampled independently of metrics."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
import re
from contextlib import closing
from pathlib import Path

from monitor_core import connect_db

LOG = logging.getLogger('hnsp-monitor.printers')
COMMAND = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$ports = @{}
try {
    Get-PrinterPort -ErrorAction Stop | ForEach-Object { $ports[$_.Name] = $_.PrinterHostAddress }
} catch {}
$printers = @(Get-Printer -ErrorAction Stop | ForEach-Object {
    $printer = $_
    $jobDetails = $null
    try {
        $jobDetails = @(Get-PrintJob -PrinterName $printer.Name -ErrorAction Stop | ForEach-Object {
            $submitted = $null
            if ($_.SubmittedTime) { $submitted = $_.SubmittedTime.ToUniversalTime().Ticks }
            [PSCustomObject]@{
                id = $_.ID
                submitted = [string]$submitted
                status = [string]$_.JobStatus
                pages_printed = $_.PagesPrinted
                size = $_.Size
            }
        })
    } catch {}
    [PSCustomObject]@{
        name = $printer.Name
        driver = $printer.DriverName
        port = $printer.PortName
        address = $ports[$printer.PortName]
        status = [string]$printer.PrinterStatus
        shared = [bool]$printer.Shared
        share_name = $printer.ShareName
        job_details = $jobDetails
    }
})
[PSCustomObject]@{printers = $printers} | ConvertTo-Json -Depth 5 -Compress
'''


def collect(watch=None, now=None):
    watch = {} if watch is None else watch
    now = time.monotonic() if now is None else now
    seen = set()
    executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run(
        [str(executable), '-NoProfile', '-NonInteractive', '-Command', COMMAND],
        capture_output=True, encoding='utf-8-sig', errors='replace', timeout=20,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=False,
    )
    if result.returncode or len(result.stdout) > 2_000_000:
        raise ValueError('Consulta de impressoras não concluída')
    data = json.loads(result.stdout)
    if not isinstance(data, dict) or not isinstance(data.get('printers'), list):
        raise ValueError('Resposta de impressoras inválida')
    printers = []
    for item in data['printers']:
        if not isinstance(item, dict) or not isinstance(item.get('name'), str):
            raise ValueError('Impressora inválida')
        printer = {field: str(item.get(field) or '') for field in ('name', 'driver', 'port', 'address', 'status', 'share_name')}
        printer['shared'] = item.get('shared') is True
        details = item.get('job_details')
        # Get-Printer does not reliably expose a JobCount property. Count the
        # same queue objects used for error/stall detection instead.
        printer['jobs'] = len(details) if isinstance(details, list) else None
        printer['queue_checked'] = isinstance(details, list)
        printer['problem_jobs'] = None
        printer['stalled_jobs'] = None
        if isinstance(details, list):
            printer['problem_jobs'] = 0
            printer['stalled_jobs'] = 0
            for job in details:
                if not isinstance(job, dict):
                    continue
                state = str(job.get('status') or '')
                if re.search(r'Printed|Complete|Retained|Deleted|Deleting', state, re.IGNORECASE):
                    continue
                if re.search(r'Error|Blocked|User.?Intervention|Offline|Paper.?Out|Paused', state, re.IGNORECASE):
                    printer['problem_jobs'] += 1
                if type(job.get('id')) is not int or not job.get('submitted'):
                    continue
                key = (printer['name'], job['id'], str(job['submitted']))
                seen.add(key)
                progress = (job.get('pages_printed'), job.get('size'), state)
                old = watch.get(key)
                since = old[1] if old and old[0] == progress else now
                watch[key] = (progress, since)
                if now - since >= 600:
                    printer['stalled_jobs'] += 1
        printers.append(printer)
    for key in list(watch):
        if key not in seen:
            del watch[key]
    printers.sort(key=lambda item: item['name'].casefold())
    return {'status': 'ok', 'printers': printers}


def run(stop):
    watch = {}
    with closing(connect_db()) as db:
        db.execute('CREATE TABLE IF NOT EXISTS printer_refresh (id TEXT PRIMARY KEY, ts INTEGER, payload TEXT)')
        db.commit()
        while not stop.is_set():
            # Capture requests before querying so later requests wait for a
            # collection that actually starts after they were submitted.
            pending = db.execute('SELECT id FROM printer_refresh WHERE payload IS NULL AND ts>=?',
                                 (int(time.time()) - 60,)).fetchall()
            try:
                data = collect(watch)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                LOG.warning('Não foi possível consultar as impressoras. Confira PrintManagement, Spooler e permissões da tarefa.')
                watch.clear()
                data = {'status': 'error', 'printers': []}
            try:
                with db:
                    db.execute('INSERT OR REPLACE INTO printer_snapshot(id,ts,payload) VALUES(1,?,?)',
                               (int(time.time()), json.dumps(data)))
                    payload = json.dumps({**data, 'checked_at': int(time.time())})
                    db.executemany('UPDATE printer_refresh SET payload=? WHERE id=?',
                                   [(payload, row[0]) for row in pending])
            except Exception:
                LOG.warning('Não foi possível gravar a consulta de impressoras.')
            deadline = time.monotonic() + 60
            while not stop.is_set() and time.monotonic() < deadline:
                if db.execute('SELECT 1 FROM printer_refresh WHERE payload IS NULL AND ts>=? LIMIT 1',
                              (int(time.time()) - 60,)).fetchone():
                    break
                stop.wait(1)
