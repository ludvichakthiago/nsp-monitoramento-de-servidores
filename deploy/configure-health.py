"""Apply the confirmed server roles without replacing the server registry."""
import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path


def configure(path):
    servers = json.loads(path.read_text(encoding="utf-8"))
    rules = {
        "192.0.2.50": ("AD · DNS · DHCP", ["NTDS", "DNS", "DHCPServer"]),
        "192.0.2.9": ("AD · DNS · Impressão", ["NTDS", "DNS", "Spooler"]),
    }
    for server in servers:
        if server.get("ip") in rules:
            role, required = rules[server["ip"]]
            server["role"] = role
            server["critical_services"] = sorted(set(server.get("critical_services", []) + required))
    backup = path.with_name(path.name + ".backup-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    shutil.copy2(path, backup)
    path.write_text(json.dumps(servers, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Cadastro atualizado; backup:", backup)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", default="/etc/hnsp-monitor-servers.json")
    configure(Path(parser.parse_args().path))
