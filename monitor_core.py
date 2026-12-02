"""Helpers shared by the unprivileged collector and the HTTP application."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("MONITOR_DB_PATH", "/var/lib/hnsp-monitor/metrics.sqlite"))
NET_INTERFACE = os.environ.get("MONITOR_NET_IFACE", "enp7s0")


def connect_db(*, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        db = sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True, timeout=3)
    else:
        db = sqlite3.connect(str(DB_PATH), timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
    db.row_factory = sqlite3.Row
    return db


def setup_db(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS printer_snapshot (
            id INTEGER PRIMARY KEY CHECK (id=1),
            ts INTEGER NOT NULL,
            payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS virtualbox_samples (
            server_id TEXT NOT NULL,
            ts INTEGER NOT NULL,
            cpu_pct REAL,
            ram_pct REAL,
            snapshot TEXT NOT NULL,
            PRIMARY KEY (server_id, ts)
        );
        CREATE TABLE IF NOT EXISTS service_memory (
            service TEXT NOT NULL,
            ts INTEGER NOT NULL,
            pid INTEGER,
            started REAL,
            private_bytes INTEGER,
            PRIMARY KEY (service, ts)
        );
        CREATE INDEX IF NOT EXISTS idx_service_memory_ts ON service_memory(ts);
        CREATE TABLE IF NOT EXISTS snmp_samples (
            server_id TEXT NOT NULL,
            ts INTEGER NOT NULL,
            cpu_pct REAL,
            ram_pct REAL,
            snapshot TEXT NOT NULL,
            PRIMARY KEY (server_id, ts)
        );
        CREATE INDEX IF NOT EXISTS idx_snmp_samples_ts ON snmp_samples(ts);
        CREATE TABLE IF NOT EXISTS net_samples (
            ts INTEGER PRIMARY KEY,
            interfaces TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS metrics (
            ts INTEGER PRIMARY KEY,
            cpu_pct REAL NOT NULL,
            ram_pct REAL NOT NULL,
            net_rx_bytes_sec REAL,
            net_tx_bytes_sec REAL
        );
        CREATE TABLE IF NOT EXISTS pg_checks (
            ts INTEGER PRIMARY KEY,
            status TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pg_sizes (
            ts INTEGER NOT NULL,
            db_name TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            PRIMARY KEY (ts, db_name)
        );
        CREATE INDEX IF NOT EXISTS idx_pg_sizes_ts ON pg_sizes(ts);
    """)
    db.commit()


def server_name() -> str:
    name = os.environ.get("MONITOR_SERVER_NAME", "Servidor Exemplo B").strip()
    return "Servidor Exemplo B" if not name or name.upper() == "SRVD40" else name


def configured_servers() -> dict:
    servers = {"local": {"id": "local", "name": server_name(),
                         "ip": os.environ.get("MONITOR_SERVER_IP", "192.0.2.40"),
                         "role": os.environ.get("MONITOR_ROLE", "Aplicações"),
                         "critical_services": [name.strip() for name in os.environ.get("MONITOR_CRITICAL_SERVICES", "").split(",") if name.strip()]}}
    path = os.environ.get("MONITOR_SERVERS_FILE", "").strip()
    if path:
        for server in json.loads(Path(path).read_text(encoding="utf-8")):
            if server["id"] in servers:
                raise ValueError("ID de servidor duplicado")
            servers[server["id"]] = server
    from windows_services import PROFILES, optional_services
    for server in servers.values():
        required = list(server.get("critical_services", []))
        if server.get("ip") != "192.0.2.9":
            required = [name for name in required if name.casefold() != "spooler"]
        required.extend(PROFILES.get(server["id"], ()))
        optional = {name.casefold() for name in optional_services(server["id"])}
        required = [name for name in required if name.casefold() not in optional]
        server["critical_services"] = list(dict.fromkeys(required))
    return servers
