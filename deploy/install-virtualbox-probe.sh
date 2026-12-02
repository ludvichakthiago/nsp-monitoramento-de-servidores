#!/bin/bash
set -eu
if [ "$(id -u)" -ne 0 ]; then
    echo "Execute como root no CentOS 198.51.100.94." >&2
    exit 1
fi
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
probe="$script_dir/virtualbox_probe.py"
if [ ! -f "$probe" ]; then probe="$script_dir/../virtualbox_probe.py"; fi
test -f "$probe"
test -x /usr/bin/VBoxManage
test -x /usr/bin/python
test -x /usr/bin/sudo
ti_home=$(getent passwd ti | cut -d: -f6)
test -n "$ti_home"
test -d "$ti_home"
ti_group=$(id -gn ti)
printf 'Cole a chave publica ssh-ed25519 gerada no servidor 40 e pressione Enter:\n'
IFS= read -r public_key
if ! printf '%s\n' "$public_key" | grep -Eq '^ssh-ed25519 [A-Za-z0-9+/=]+( [A-Za-z0-9_.@-]+)?$'; then
    echo "Chave publica invalida. Use a linha ssh-ed25519 completa." >&2
    exit 1
fi
candidate=$(mktemp /tmp/hnsp-vbox-sudoers.XXXXXX)
trap 'rm -f -- "$candidate"' EXIT
cat > "$candidate" <<'SUDOERS'
Cmnd_Alias NSP_VBOX_PROBE = /usr/bin/python -E -s /opt/hnsp-monitor/virtualbox_probe.py
Defaults!NSP_VBOX_PROBE !requiretty
ti ALL=(root) NOPASSWD: NSP_VBOX_PROBE
SUDOERS
visudo -cf "$candidate"
install -d -o root -g root -m 755 /opt/hnsp-monitor
install -o root -g root -m 644 "$probe" /opt/hnsp-monitor/virtualbox_probe.py
/usr/bin/python -E -s -m py_compile /opt/hnsp-monitor/virtualbox_probe.py
install -o root -g root -m 440 "$candidate" /etc/sudoers.d/hnsp-monitor-virtualbox
install -d -o ti -g "$ti_group" -m 700 "$ti_home/.ssh"
authorized="$ti_home/.ssh/authorized_keys"
touch "$authorized"
entry='from="192.0.2.40",command="/usr/bin/sudo -n -H /usr/bin/python -E -s /opt/hnsp-monitor/virtualbox_probe.py",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty '
entry="$entry$public_key"
if ! grep -Fqx -- "$entry" "$authorized"; then
    printf '\n%s\n' "$entry" >> "$authorized"
fi
chown ti:"$ti_group" "$authorized"
chmod 600 "$authorized"
if command -v restorecon >/dev/null 2>&1; then restorecon -RF "$ti_home/.ssh"; fi
printf '\nSondagem instalada. Teste de leitura das VMs como root:\n'
sudo -u root -H /usr/bin/VBoxManage list vms
printf '\nFingerprint da chave SSH do host para conferir no servidor 40:\n'
for host_key in /etc/ssh/ssh_host_*_key.pub; do
    if [ -f "$host_key" ]; then ssh-keygen -lf "$host_key"; fi
done
