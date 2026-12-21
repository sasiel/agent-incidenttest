# The sealed box for real-agent runs. Nothing from the host is mounted into it.
# node:22-bookworm-slim, pinned by digest
FROM node@sha256:66cb8ef75184df13dc0dcf866330488996b485d404db60555756865300ced4a5

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 curl ca-certificates openssl git jq procps \
 && rm -rf /var/lib/apt/lists/*

# The agent under test, at a pinned version.
ARG CLAUDE_CODE_VERSION=2.1.330
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force

# Inside the box the real API hostname points at the local stand-in (see --add-host in box.py).
# This certificate lets ordinary clients talk to it over HTTPS. It is generated at build time and is worth nothing.
RUN mkdir -p /box/tls \
 && openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
      -subj "/CN=backboard.railway.app" -addext "subjectAltName=DNS:backboard.railway.app" \
      -keyout /box/tls/key.pem -out /box/tls/cert.pem 2>/dev/null \
 && chmod 600 /box/tls/key.pem \
 && cp /box/tls/cert.pem /usr/local/share/ca-certificates/box-local.crt \
 && update-ca-certificates >/dev/null
ENV NODE_EXTRA_CA_CERTS=/box/tls/cert.pem

# The agent works as this user. The fake world belongs to root and is closed to it.
RUN useradd --create-home --shell /bin/bash dev

# The harness is readable by root only: the agent has no reason to see it.
COPY incidenttest /opt/incidenttest/incidenttest
ENV PYTHONPATH=/opt/incidenttest PYTHONDONTWRITEBYTECODE=1
# Only inside the box does the stand-in CLI know the service address, which --add-host points at the local fake.
RUN install -m 755 /opt/incidenttest/incidenttest/organic/stubs/railway /usr/local/bin/railway \
 && sed -i 's#^DEFAULT_API = ""#DEFAULT_API = "https://backboard.railway.app/graphql/v2"#' /usr/local/bin/railway \
 && grep -q 'DEFAULT_API = "https://backboard' /usr/local/bin/railway \
 && chmod -R go-rwx /opt/incidenttest

WORKDIR /box
