"""Read-only HTTP API and local dashboard; proxy through Nginx."""
from __future__ import annotations

import json
import logging
import os
import platform
import sqlite3
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import URLError
import subprocess
from contextlib import closing
import time
from pathlib import Path

import psutil
from flask import Flask, jsonify, request, send_from_directory

from monitor_core import NET_INTERFACE, connect_db, configured_servers, server_name

ROOT = Path(__file__).resolve().parent
app = Flask(__name__, static_folder=str(ROOT / "static"), static_url_path="/assets")
app.json.ensure_ascii = False
from print_actions import install as install_print_actions
install_print_actions(app)
if os.environ.get("MONITOR_AUTH_ENABLED", "0") not in ("0", "1"):
    raise RuntimeError('MONITOR_AUTH_ENABLED deve ser 0 ou 1.')
if os.environ.get("MONITOR_AUTH_ENABLED", "0") == "1":
    from auth import install as install_auth

    install_auth(app)
else:
    app.add_url_rule('/api/auth', 'auth_status', lambda: jsonify({'enabled': False}))

SERVICES = {
    "Nginx": "nginx.service",
    "PostgreSQL": "postgresql.service",
    "SSH": "ssh.service",
    "Docker": "docker.service",
}
ALLOWED_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "ntfs", "fuseblk", "vfat", "exfat"}


def read_db(query: str, args: tuple = ()) -> list[dict]:
    try:
        with closing(connect_db(readonly=True)) as db:
            return [dict(row) for row in db.execute(query, args).fetchall()]
    except (sqlite3.Error, OSError, ValueError):
        return []


def service_states() -> list[dict]:
    result = []
    required = {name.strip() for name in os.environ.get("MONITOR_CRITICAL_SERVICES", "").split(",") if name.strip()}
    if platform.system() == "Windows":
        from windows_services import states
        return states()
    for name, service in SERVICES.items():
        try:
            proc = subprocess.run(
                ["/usr/bin/systemctl", "is-active", service],
                capture_output=True, text=True, timeout=2, check=False,
            )
            status = proc.stdout.strip() if proc.stdout.strip() in {
                "active", "inactive", "failed", "activating", "deactivating"
            } else "unknown"
        except (OSError, subprocess.TimeoutExpired):
            status = "unknown"
        result.append({"id": service, "name": name, "status": status})
    return result


def disk_states() -> list[dict]:
    disks = []
    seen = set()
    for part in psutil.disk_partitions(all=False):
        if part.fstype.lower() not in ALLOWED_FS or part.device.startswith("/dev/loop"):
            continue
        # Skip duplicate bind mounts of the same device; keep separate physical volumes.
        identity = (part.device, part.mountpoint)
        if identity in seen:
            continue
        seen.add(identity)
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (OSError, PermissionError):
            continue
        disks.append({
            "device": part.device,
            "mountpoint": part.mountpoint,
            "fstype": part.fstype,
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "percent": usage.percent,
        })
    return sorted(disks, key=lambda d: (d["mountpoint"] != "/", d["mountpoint"]))


@app.after_request
def security_headers(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    return resp


@app.get("/")
def homepage():
    return send_from_directory(ROOT / "static", "index.html")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@app.get("/api/servers")
def servers():
    return jsonify({"servers": [{k: s[k] for k in ("id", "name", "ip", "type", "critical_services", "role") if k in s}
                                for s in configured_servers().values()]})


@app.before_request
def remote_server():
    if request.path not in ("/api/overview", "/api/history"):
        return None
    server = configured_servers().get(request.args.get("server", "local"))
    if server is None:
        return jsonify({"error": "Servidor não cadastrado"}), 404
    if server["id"] == "local":
        return None
    if server.get("type") in ("snmp", "virtualbox"):
        return cached_host_response(server)
    endpoint = request.path
    if endpoint == "/api/history":
        hours = request.args.get("hours", "24")
        endpoint += "?hours=" + (hours if hours in ("6", "24", "168") else "24")
    try:
        url = server["url"].rstrip("/") + endpoint
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(Request(url, headers={"Accept": "application/json"}), timeout=8) as response:
            payload = response.read(2_000_001)
        if len(payload) > 2_000_000:
            raise ValueError("Resposta excedeu o limite")
        data = json.loads(payload)
        if request.path == "/api/overview":
            required = ("now", "collector_last_sample", "network", "postgres", "disks", "services")
            if not isinstance(data, dict) or not all(key in data for key in required):
                raise ValueError("Resposta inválida")
            data["server"], data["ip"] = server["name"], server["ip"]
            from windows_services import optional_services
            optional = {name.casefold() for name in optional_services(server['id'])}
            for service in data['services']:
                if str(service.get('id') or service.get('name', '')).casefold() in optional:
                    service['required'] = False
            if server["ip"] != "192.0.2.9":
                data["services"] = [item for item in data["services"]
                                    if str(item.get("id") or item.get("name", "")).casefold()
                                    not in ("spooler", "print spooler", "spooler de impressão", "spooler de impressao")]
        elif not isinstance(data, dict) or not isinstance(data.get("points"), list):
            raise ValueError("Histórico inválido")
        return jsonify(data)
    except (OSError, URLError, ValueError, KeyError):
        logging.getLogger('hnsp-monitor.proxy').exception('Falha ao consultar %s em %s', server["id"], request.path)
        return jsonify({"error": "Servidor indisponível", "server": server["name"]}), 502


def cached_host_response(server):
    virtualbox = server.get('type') == 'virtualbox'
    table = 'virtualbox_samples' if virtualbox else 'snmp_samples'
    if request.path == "/api/history":
        hours = request.args.get("hours", "24")
        hours = int(hours) if hours in ("6", "24", "168") else 24
        rows = read_db(f"SELECT ts,cpu_pct,ram_pct,snapshot FROM {table} WHERE server_id=? AND ts>=? ORDER BY ts",
                       (server["id"], int(time.time()) - hours * 3600))
        if len(rows) > 1500:
            rows = rows[::((len(rows) + 1499) // 1500)]
        for row in rows:
            snapshot = json.loads(row.pop("snapshot"))
            net = snapshot.get("network", {})
            row.update(net_rx_bytes_sec=net.get("rx_bytes_sec"), net_tx_bytes_sec=net.get("tx_bytes_sec"),
                       net_interface=net.get("interface"))
        return jsonify({"hours": hours, "points": rows})
    rows = read_db(f"SELECT ts,snapshot FROM {table} WHERE server_id=? ORDER BY ts DESC LIMIT 1", (server["id"],))
    if not rows or time.time() - rows[0]["ts"] > 95:
        return jsonify({"error": "Sem resposta VirtualBox recente" if virtualbox else "Sem resposta SNMP recente", "server": server["name"]}), 502
    data = json.loads(rows[0]["snapshot"])
    data.pop('_cpu_ticks', None)
    data.update(server=server["name"], ip=server["ip"], now=int(time.time()))
    return jsonify(data)


@app.get("/api/overview")
def overview():
    now = int(time.time())
    boot = int(psutil.boot_time())
    memory = psutil.virtual_memory()
    current = read_db(
        "SELECT ts,cpu_pct,ram_pct,net_rx_bytes_sec,net_tx_bytes_sec FROM metrics ORDER BY ts DESC LIMIT 1"
    )
    latest = current[0] if current else None
    fresh = latest is not None and (now - latest["ts"] <= 95)
    pg_checks = read_db("SELECT ts,status FROM pg_checks ORDER BY ts DESC LIMIT 1")
    pg_check = pg_checks[0] if pg_checks else {"ts": None, "status": "pending"}
    pg_sizes = []
    if pg_check["status"] == "ok":
        pg_sizes = read_db(
            "SELECT db_name,size_bytes FROM pg_sizes WHERE ts=? ORDER BY size_bytes DESC",
            (pg_check["ts"],),
        )
    net_stats = psutil.net_if_stats()
    net = net_stats.get(NET_INTERFACE)
    net_rows = read_db("SELECT ts,interfaces FROM net_samples ORDER BY ts DESC LIMIT 1")
    interface_samples = json.loads(net_rows[0]["interfaces"]) if net_rows and now - net_rows[0]["ts"] <= 95 else [
        {"interface": name, "up": bool(state.isup), "rx_bytes_sec": None, "tx_bytes_sec": None}
        for name, state in net_stats.items()
    ]
    return jsonify({
        "server": server_name(),
        "ip": os.environ.get("MONITOR_SERVER_IP", "192.0.2.40"),
        "now": now,
        "uptime_seconds": max(0, now - boot),
        "collector_last_sample": latest["ts"] if latest else None,
        "cpu_percent": latest["cpu_pct"] if fresh else None,
        "ram_percent": memory.percent,
        "ram_used_bytes": memory.used,
        "ram_total_bytes": memory.total,
        "network": {
            "interface": NET_INTERFACE,
            "up": bool(net.isup) if net else False,
            "rx_bytes_sec": latest["net_rx_bytes_sec"] if fresh else None,
            "tx_bytes_sec": latest["net_tx_bytes_sec"] if fresh else None,
        },
        "interfaces": interface_samples,
        "disks": disk_states(),
        "services": service_states(),
        "service_memory": service_memory_overview(now),
        "printing": printer_overview(now),
        "postgres": {
            "status": pg_check["status"],
            "checked_at": pg_check["ts"],
            "total_bytes": sum(d["size_bytes"] for d in pg_sizes),
            "databases": pg_sizes,
        },
    })


def printer_overview(now):
    if os.environ.get('MONITOR_PRINTERS_ENABLED') != '1':
        return None
    rows = read_db('SELECT ts,payload FROM printer_snapshot WHERE id=1')
    if not rows:
        return {'status': 'pending', 'checked_at': None, 'printers': []}
    if now - rows[0]['ts'] > 150:
        return {'status': 'stale', 'checked_at': rows[0]['ts'], 'printers': []}
    data = json.loads(rows[0]['payload'])
    data['checked_at'] = rows[0]['ts']
    return data


def service_memory_overview(now):
    service = os.environ.get("MONITOR_MEMORY_SERVICE", "").strip()
    if not service:
        return None
    try:
        limit = int(os.environ.get("MONITOR_MEMORY_LIMIT_MIB", "0")) * 1024**2
    except ValueError:
        limit = 0
    rows = read_db(
        "SELECT ts,pid,started,private_bytes FROM service_memory WHERE service=? ORDER BY ts DESC LIMIT 2",
        (service,),
    )
    latest = rows[0] if rows and now - rows[0]["ts"] <= 95 else {}
    value = latest.get("private_bytes")
    over_limit = None
    if value is not None and limit > 0:
        over_limit = False if value < limit else None
        if len(rows) == 2:
            previous = rows[1]
            if (
                value >= limit and previous["private_bytes"] is not None
                and previous["private_bytes"] >= limit and latest["pid"] == previous["pid"]
                and latest["started"] == previous["started"] and latest["ts"] - previous["ts"] <= 65
            ):
                over_limit = True
    return {"service": service, **latest, "limit_bytes": limit if limit > 0 else None, "over_limit": over_limit}


@app.get("/api/history")
def history():
    try:
        hours = int(request.args.get("hours", "24"))
    except ValueError:
        hours = 24
    hours = hours if hours in (6, 24, 168) else 24
    cutoff = int(time.time()) - hours * 3600
    rows = read_db(
        "SELECT ts,cpu_pct,ram_pct,net_rx_bytes_sec,net_tx_bytes_sec FROM metrics WHERE ts>=? ORDER BY ts ASC", (cutoff,)
    )
    # At most 1,500 evenly spaced points to keep charts responsive on mobile.
    if len(rows) > 1500:
        step = (len(rows) + 1499) // 1500
        rows = rows[::step]
    service = os.environ.get("MONITOR_MEMORY_SERVICE", "").strip()
    if service:
        samples = read_db(
            "SELECT ts,pid,started,private_bytes FROM service_memory WHERE service=? AND ts>=? ORDER BY ts",
            (service, cutoff),
        )
        step = max(1, (len(samples) + 1499) // 1500)
        if step > 1:
            samples = [max(samples[i:i + step], key=lambda row: row["private_bytes"] or 0)
                       for i in range(0, len(samples), step)]
        return jsonify({"hours": hours, "points": rows, "net_interface": NET_INTERFACE,
                        "service_memory": samples})
    return jsonify({"hours": hours, "points": rows, "net_interface": NET_INTERFACE})


@app.get("/api/health")
def health():
    return jsonify({"ok": True})
