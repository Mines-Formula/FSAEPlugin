FROM python:3.13-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-server procps \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* \
    && ln -s /usr/local/bin/python3 /usr/bin/python3 \
    && mkdir -p /run/sshd /etc/fsae-mcp /opt/fsae-mcp \
    && useradd --no-create-home --home-dir /opt/fsae-mcp --shell /bin/sh fsae-mcp \
    && passwd -d fsae-mcp \
    && chgrp fsae-mcp /etc/fsae-mcp \
    && chmod 0750 /etc/fsae-mcp

COPY requirements-test.txt /tmp/requirements-test.txt
RUN pip install --no-cache-dir -r /tmp/requirements-test.txt

COPY server/bridge.py /opt/fsae-mcp/bridge.py
COPY server/sshd_config /etc/ssh/fsae-mcp.conf
COPY tests/fixture_backend.py tests/start-fixture.sh /fixture/
ENTRYPOINT ["/bin/sh", "/fixture/start-fixture.sh"]
