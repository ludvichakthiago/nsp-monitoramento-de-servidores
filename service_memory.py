"""Memory samples for an explicitly selected Windows service."""
import os

import psutil


SERVICE = os.environ.get("MONITOR_MEMORY_SERVICE", "").strip()


def sample(db, ts):
    if not SERVICE or not hasattr(psutil, "win_service_get"):
        return
    pid = started = private_bytes = None
    try:
        service = psutil.win_service_get(SERVICE)
        if service.status() == "running" and (pid := service.pid()):
            process = psutil.Process(pid)
            started = process.create_time()
            # A service wrapper can run the actual workload in child processes.
            tree = [process, *process.children(recursive=True)]
            private_bytes = sum(item.memory_info().private for item in tree)
            if not process.is_running() or service.pid() != pid:
                private_bytes = None
    except (psutil.Error, OSError, AttributeError):
        private_bytes = None
    db.execute(
        "INSERT OR REPLACE INTO service_memory VALUES (?, ?, ?, ?, ?)",
        (SERVICE, ts, pid, started, private_bytes),
    )
