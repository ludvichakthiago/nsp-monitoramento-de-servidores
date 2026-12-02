"""Send Vivace service transitions from the hub collector to Slack."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import uuid
from contextlib import closing
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from monitor_core import connect_db

LOG = logging.getLogger("hnsp-monitor.slack")
OVERVIEW_URL = "http://127.0.0.1:8765/api/overview?server=node-app"
SLACK_URL = "https://slack.com/api/chat.postMessage"
MEMORY_EVENT = "vivace-backend-memory"
SERVICES = {
    "VivaceWebViewerBackend": "Vivace Connect Backend",
    "vivacevivaceconnectfrontend.exe": "Vivace Connect Frontend",
    MEMORY_EVENT: "Memória privada do Vivace Connect Backend",
}


def read_services():
    headers = {}
    internal_token = os.environ.get('MONITOR_INTERNAL_API_TOKEN', '')
    if internal_token:
        headers['X-Monitor-Token'] = internal_token
    with urlopen(Request(OVERVIEW_URL, headers=headers), timeout=8) as response:
        data = json.loads(response.read(2_000_001))
    if data.get("ip") != "198.51.100.117":
        return {}
    statuses = {service["id"]: service["status"] for service in data["services"]}
    memory = data.get("service_memory") or {}
    if memory.get("service") == "VivaceWebViewerBackend":
        if memory.get("over_limit") is True:
            statuses[MEMORY_EVENT] = "failed"
        elif memory.get("over_limit") is False:
            statuses[MEMORY_EVENT] = "active"
    return statuses


def record_observation(db, pending, statuses):
    """Confirm changes twice and save the state and notification together."""
    with db:
        for service, label in SERVICES.items():
            status = statuses.get(service)
            if status == "active":
                current = "up"
            elif status in ("inactive", "failed", "missing"):
                current = "down"
            else:
                pending.pop(service, None)
                continue

            row = db.execute(
                "SELECT state FROM vivace_slack_state WHERE service = ?", (service,)
            ).fetchone()
            previous = row[0] if row else None
            if previous == current or (previous is None and current == "up"):
                pending.pop(service, None)
                if previous is None:
                    db.execute("INSERT INTO vivace_slack_state VALUES (?, ?)", (service, current))
                continue
            if pending.get(service) != current:
                pending[service] = current
                continue

            pending.pop(service, None)
            db.execute("INSERT OR REPLACE INTO vivace_slack_state VALUES (?, ?)", (service, current))
            event = "Falha confirmada" if current == "down" else "Serviço recuperado"
            if service == MEMORY_EVENT:
                event = "Memória acima do limite" if current == "down" else "Memória abaixo do limite"
            message = f"NSP · {event}\nServidor de aplicação exemplo · {label}\nPainel: http://192.0.2.40:8081/"
            db.execute(
                "INSERT INTO vivace_slack_queue (message_id, body) VALUES (?, ?)",
                (str(uuid.uuid4()), message),
            )


def send_pending(db, token, channel):
    row = db.execute(
        "SELECT message_id, body FROM vivace_slack_queue ORDER BY rowid LIMIT 1"
    ).fetchone()
    if row is None:
        return 0
    message_id, body = row
    request = Request(
        SLACK_URL,
        data=json.dumps({
            "channel": channel, "text": body, "mrkdwn": False, "parse": "none",
            "unfurl_links": False, "unfurl_media": False, "client_msg_id": message_id,
        }).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            result = json.loads(response.read(65536))
        if result.get("ok") is not True:
            LOG.warning("Slack recusou o aviso do Vivace. Confira o bot e o canal.")
            return 60
    except HTTPError as exc:
        if exc.code == 429:
            try:
                return max(1, int(exc.headers.get("Retry-After", "60")))
            except (TypeError, ValueError):
                return 60
        LOG.warning("Falha HTTP no envio do aviso do Vivace (status %s).", exc.code)
        return 60
    except (OSError, ValueError, AttributeError):
        LOG.warning("Não foi possível entregar o aviso do Vivace ao Slack.")
        return 60
    with db:
        db.execute("DELETE FROM vivace_slack_queue WHERE message_id = ?", (message_id,))
    return 0


def run(stop):
    import time

    token = os.environ.get("MONITOR_SLACK_BOT_TOKEN", "").strip()
    channel = os.environ.get("MONITOR_SLACK_CHANNEL_ID", "").strip()
    if not token or not channel:
        LOG.warning("Alertas Vivace habilitados sem token ou canal do Slack.")
        return

    with closing(connect_db()) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS vivace_slack_state (
                service TEXT PRIMARY KEY, state TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS vivace_slack_queue (
                message_id TEXT PRIMARY KEY, body TEXT NOT NULL
            );
        """)
        pending = {}
        next_delivery = 0
        while not stop.is_set():
            try:
                statuses = read_services()
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                statuses = {}
            try:
                record_observation(db, pending, statuses)
                if time.monotonic() >= next_delivery:
                    delay = send_pending(db, token, channel)
                    next_delivery = time.monotonic() + delay
            except sqlite3.Error:
                pending.clear()
                LOG.warning("Falha ao atualizar a fila de avisos do Vivace.")
            stop.wait(30)
