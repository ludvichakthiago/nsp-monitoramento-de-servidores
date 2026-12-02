"""Background sampler. Runs as a dedicated, unprivileged systemd service."""
from __future__ import annotations

import json
import logging
import os
import signal
import sqlite3
import threading
import time

import psutil

from monitor_core import NET_INTERFACE, connect_db, setup_db, configured_servers
if os.name == 'nt':
    from service_memory import sample as sample_service_memory

LOG = logging.getLogger("hnsp-monitor.collector")
STOP = threading.Event()
SAMPLE_SECONDS = 30
PG_SECONDS = 300
RETENTION_SECONDS = 7 * 24 * 3600


def check_postgresql(db: sqlite3.Connection, ts: int) -> None:
    """Record sizes for databases the configured read-only account may inspect."""
    dsn = os.environ.get("MONITOR_PG_DSN", "").strip()
    if not dsn:
        db.execute("INSERT INTO pg_checks(ts,status) VALUES(?,?)", (ts, "unconfigured"))
        db.commit()
        return

    try:
        import psycopg
        databases = list(dict.fromkeys(
            name.strip() for name in os.environ.get("MONITOR_PG_DATABASES", "").split(",") if name.strip()
        ))
        with psycopg.connect(dsn, connect_timeout=5) as pg:
            with pg.cursor() as cur:
                cur.execute("""
                    SELECT datname, pg_database_size(oid) AS bytes
                    FROM pg_database
                    WHERE datallowconn
                      AND NOT datistemplate
                      AND has_database_privilege(oid, 'CONNECT')
                      AND (%s::text[] IS NULL OR datname::text = ANY(%s::text[]))
                    ORDER BY bytes DESC
                """, (databases or None, databases or None))
                rows = cur.fetchall()
        if databases and set(databases) != {row[0] for row in rows}:
            raise ValueError('Banco configurado não existe ou não está acessível')
        db.executemany(
            "INSERT INTO pg_sizes(ts,db_name,size_bytes) VALUES(?,?,?)",
            [(ts, name, size) for name, size in rows],
        )
        db.execute("INSERT INTO pg_checks(ts,status) VALUES(?,?)", (ts, "ok"))
        db.commit()
    except Exception:
        # Never log credentials, connection strings, or detailed database errors.
        LOG.warning("A consulta de tamanhos do PostgreSQL falhou; confira conexão, permissões e bancos configurados.")
        db.execute("INSERT INTO pg_checks(ts,status) VALUES(?,?)", (ts, "error"))
        db.commit()


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db = connect_db()
    setup_db(db)
    printer_thread = None
    if os.name == 'nt' and os.environ.get('MONITOR_PRINTERS_ENABLED') == '1':
        from printer_monitor import run as run_printers

        printer_thread = threading.Thread(target=run_printers, args=(STOP,), name='printer-collector', daemon=True)
        printer_thread.start()
    snmp_thread = None
    if os.environ.get("MONITOR_SERVERS_FILE", "").strip():
        from snmp_monitor import run as run_snmp
        snmp_thread = threading.Thread(target=run_snmp, args=(STOP,), name="snmp-collector", daemon=True)
        snmp_thread.start()
    slack_thread = None
    virtualbox_thread = None
    if os.environ.get('MONITOR_SERVERS_FILE', '').strip():
        try:
            has_virtualbox = any(server.get('type') == 'virtualbox' for server in configured_servers().values())
        except (OSError, ValueError, KeyError):
            has_virtualbox = False
            LOG.warning('Não foi possível ler o cadastro para iniciar a coleta VirtualBox.')
        if has_virtualbox:
            from virtualbox_monitor import run as run_virtualbox
            virtualbox_thread = threading.Thread(target=run_virtualbox, args=(STOP,), name='virtualbox-collector', daemon=True)
            virtualbox_thread.start()
    if os.environ.get("MONITOR_VIVACE_SLACK_ENABLED") == "1":
        from vivace_slack import run as run_slack

        slack_thread = threading.Thread(target=run_slack, args=(STOP,), name="vivace-slack", daemon=True)
        slack_thread.start()
    previous_interfaces = {}
    previous_interfaces_ts = None
    previous_network = None
    previous_ts = None
    next_pg = 0.0
    next_cleanup = 0.0

    while not STOP.is_set():
        start = time.monotonic()
        ts = int(time.time())
        try:
            cpu = psutil.cpu_percent(interval=1)
            ram = psutil.virtual_memory().percent
            all_counters = psutil.net_io_counters(pernic=True)
            interface_samples = []
            for name, state in psutil.net_if_stats().items():
                current = all_counters.get(name)
                old = previous_interfaces.get(name)
                rates = [None, None]
                if current is not None and old is not None and previous_interfaces_ts is not None and ts > previous_interfaces_ts:
                    for index, field in enumerate(("bytes_recv", "bytes_sent")):
                        if getattr(current, field) >= getattr(old, field):
                            rates[index] = (getattr(current, field) - getattr(old, field)) / (ts - previous_interfaces_ts)
                interface_samples.append({"interface": name, "up": bool(state.isup), "speed_mbps": state.speed if state.speed > 0 else None,
                                          "rx_bytes_sec": rates[0], "tx_bytes_sec": rates[1]})
            previous_interfaces, previous_interfaces_ts = all_counters, ts
            counters = all_counters.get(NET_INTERFACE)
            rx = tx = None
            if counters is not None and previous_network is not None and previous_ts is not None:
                delta = max(1, ts - previous_ts)
                # Network byte counters can reset when the interface is restarted.
                rx = (counters.bytes_recv - previous_network.bytes_recv) / delta if counters.bytes_recv >= previous_network.bytes_recv else None
                tx = (counters.bytes_sent - previous_network.bytes_sent) / delta if counters.bytes_sent >= previous_network.bytes_sent else None
            if counters is not None:
                previous_network, previous_ts = counters, ts

            db.execute("""
                INSERT OR REPLACE INTO metrics(ts,cpu_pct,ram_pct,net_rx_bytes_sec,net_tx_bytes_sec)
                VALUES(?,?,?,?,?)
            """, (ts, cpu, ram, rx, tx))
            db.execute("INSERT OR REPLACE INTO net_samples(ts,interfaces) VALUES(?,?)", (ts, json.dumps(interface_samples)))
            if os.name == 'nt':
                sample_service_memory(db, ts)
            db.commit()
        except Exception:
            LOG.exception("Falha ao coletar métricas de CPU/RAM/rede")

        if time.monotonic() >= next_pg:
            check_postgresql(db, ts)
            next_pg = time.monotonic() + PG_SECONDS

        if time.monotonic() >= next_cleanup:
            cutoff = ts - RETENTION_SECONDS
            for table in ("metrics", "pg_checks", "pg_sizes", "net_samples", "service_memory"):
                db.execute(f"DELETE FROM {table} WHERE ts < ?", (cutoff,))
            db.commit()
            next_cleanup = time.monotonic() + 3600

        STOP.wait(max(0, SAMPLE_SECONDS - (time.monotonic() - start)))
    if snmp_thread is not None:
        snmp_thread.join(timeout=30)
    if virtualbox_thread is not None:
        virtualbox_thread.join(timeout=35)
    if slack_thread is not None:
        slack_thread.join(timeout=20)
    if printer_thread is not None:
        printer_thread.join(timeout=25)
    db.close()
    LOG.info("Collector encerrado")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    run()
