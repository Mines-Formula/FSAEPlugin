#!/bin/sh
set -eu
umask 077
ssh-keygen -q -t ed25519 -N '' -f /etc/ssh/ssh_host_ed25519_key
cat >/tmp/fixture-sshd.conf <<'EOF'
Port 22
HostKey /etc/ssh/ssh_host_ed25519_key
UsePAM no
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PermitUserEnvironment no
AllowUsers fsae-mcp
Include /etc/ssh/fsae-mcp.conf
EOF
install -o root -g fsae-mcp -m 0640 /fixture-input/teammate.pub /etc/fsae-mcp/authorized_keys
install -o root -g fsae-mcp -m 0640 /fixture-input/token /etc/fsae-mcp/FORMULA_MCP_TOKEN
python /fixture/fixture_backend.py &
exec /usr/sbin/sshd -D -e -f /tmp/fixture-sshd.conf
