"""Temporary loopback OpenSSH and SSH agent for the macOS runner."""

import getpass
import os
import re
import shlex
import socket
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.request import ProxyHandler, build_opener


def available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def native_ssh(root, directory, key, token_file, run, wait_until):
    port = available_port()
    http_port = available_port()
    while http_port == port:
        http_port = available_port()
    user = getpass.getuser()
    host_key = directory / "host"
    run("/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(host_key))
    audit_file = directory / "calls.jsonl"
    log = directory / "sshd.log"
    log.touch()
    sshd_config = directory / "sshd_config"
    pid_file = directory / "sshd.pid"
    wrapper = directory / "fixture_bridge.py"
    wrapper.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "from http.client import HTTPConnection\n"
        f"sys.path.insert(0, {str(root)!r})\n"
        "from server import bridge\n"
        f"bridge.TOKEN_FILE = Path({str(token_file)!r})\n"
        "def connect(host, _port, **kwargs):\n"
        f"    return HTTPConnection(host, {http_port}, **kwargs)\n"
        "bridge.HTTPConnection = connect\n"
        "sys.exit(bridge.main())\n",
        encoding="utf-8",
    )
    command = shlex.join([sys.executable, "-I", str(wrapper)])
    sshd_config.write_text(
        f"Port {port}\n"
        "ListenAddress 127.0.0.1\n"
        f'HostKey "{host_key}"\n'
        f'PidFile "{pid_file}"\n'
        f'AuthorizedKeysFile "{token_file.with_name("teammate.pub")}"\n'
        f"AllowUsers {user}\n"
        "AuthenticationMethods publickey\n"
        "StrictModes no\n"
        "UsePAM no\n"
        "PasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\n"
        "DisableForwarding yes\n"
        "PermitTTY no\n"
        "PermitUserRC no\n"
        f"ForceCommand {command}\n",
        encoding="utf-8",
    )
    agent_socket = directory / "agent.sock"
    agent = subprocess.Popen(["/usr/bin/ssh-agent", "-D", "-a", str(agent_socket)])
    try:
        wait_until(agent_socket.exists)
        run("/usr/bin/ssh-add", str(key), env={**os.environ, "SSH_AUTH_SOCK": str(agent_socket)})
        backend_env = {
            **os.environ,
            "FSAE_FIXTURE_TOKEN_FILE": str(token_file),
            "FSAE_FIXTURE_AUDIT": str(audit_file),
            "FSAE_FIXTURE_PORT": str(http_port),
        }
        with subprocess.Popen(
            [sys.executable, str(root / "tests/fixture_backend.py")], env=backend_env
        ) as backend:
            try:
                run("sudo", "-n", "/usr/sbin/sshd", "-f", str(sshd_config), "-E", str(log))

                def ready():
                    try:
                        with build_opener(ProxyHandler({})).open(
                            f"http://127.0.0.1:{http_port}/healthz", timeout=1
                        ):
                            return pid_file.exists()
                    except OSError:
                        return False

                wait_until(ready)

                def bridge_running():
                    return (
                        subprocess.run(
                            ["pgrep", "-f", f"{re.escape(str(wrapper))}$"],
                            capture_output=True,
                            timeout=5,
                            check=False,
                        ).returncode
                        == 0
                    )

                yield SimpleNamespace(
                    user=user,
                    port=str(port),
                    identity=token_file.with_name("teammate.pub"),
                    agent=agent_socket,
                    host_key=host_key.with_suffix(".pub").read_text().strip(),
                    audit=audit_file.read_text,
                    bridge_running=bridge_running,
                )
            finally:
                if pid_file.exists():
                    pid = str(int(pid_file.read_text()))
                    run("sudo", "-n", "/bin/kill", "-TERM", pid)
                if backend.poll() is None:
                    backend.terminate()
            assert token_file.read_text() not in log.read_text()
    finally:
        agent.terminate()
        agent.wait(timeout=5)
