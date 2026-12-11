# syntax=docker/dockerfile:1.7
# factory-sandbox: per-ticket execution container for Software Factory agents.
# Contains tools only. No secrets, credentials, SSH keys or git credential helpers.
# Build:  python sandbox.py build   (tags factory-sandbox:$SANDBOX_VERSION)

FROM ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 AS uv

FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ARG TARGETARCH
ARG NODE_VERSION=22.24.0
ARG PLAYWRIGHT_VERSION=1.66.0
ARG LOCUST_VERSION=2.48.0
ARG LHCI_VERSION=0.17.0
ARG GRAPHIFY_VERSION=0.9.129

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_PYTHON_PREFERENCE=only-system \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_TOOL_DIR=/opt/uv-tools \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false \
    PATH=/opt/venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin

# OS packages (from the pinned bookworm snapshot of the base image + security updates).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates curl git jq ripgrep xz-utils procps less libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /usr/local/bin/

# Node 22 LTS from the official tarball, checksum-verified.
RUN set -eux; \
    case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
      amd64) NARCH=x64 ;; arm64) NARCH=arm64 ;; *) echo "unsupported arch"; exit 1 ;; \
    esac; \
    cd /tmp; \
    curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${NARCH}.tar.xz"; \
    curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/SHASUMS256.txt"; \
    grep " node-v${NODE_VERSION}-linux-${NARCH}.tar.xz\$" SHASUMS256.txt | sha256sum -c -; \
    tar -xJf "node-v${NODE_VERSION}-linux-${NARCH}.tar.xz" -C /usr/local --strip-components=1 --no-same-owner \
        --exclude='*/CHANGELOG.md' --exclude='*/README.md' --exclude='*/LICENSE' --exclude='*/include'; \
    rm -f /tmp/node-* /tmp/SHASUMS256.txt; \
    node --version; npm --version

# Shared Python env: Playwright (python) + Locust. Projects should still use their own venv (uv).
RUN uv venv /opt/venv \
    && uv pip install --no-cache --python /opt/venv/bin/python \
        "playwright==${PLAYWRIGHT_VERSION}" "locust==${LOCUST_VERSION}" \
    && /opt/venv/bin/python -c "import playwright, locust"

# Chromium only (plus its OS deps), baked into the image.
RUN playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* /tmp/* \
    && ln -s "$(ls -d /ms-playwright/chromium-*/chrome-linux*/chrome | head -n1)" /usr/local/bin/chromium \
    && chromium --version

# Node tools: Lighthouse CI and the matching Node Playwright (shares /ms-playwright browsers).
RUN npm install -g --no-audit "@lhci/cli@${LHCI_VERSION}" "playwright@${PLAYWRIGHT_VERSION}" \
    && npm cache clean --force \
    && rm -rf /root/.npm /tmp/*

# graphify (PyPI: graphifyy, CLI: graphify). `graphify install` only installs an
# assistant skill for host-side agents; the CLI itself needs no setup.
RUN uv tool install --no-cache "graphifyy==${GRAPHIFY_VERSION}" \
    && graphify --version

# Git: no credential helper anywhere, trust the bind-mounted worktree.
RUN git config --system credential.helper "" \
    && git config --system safe.directory '*' \
    && git config --system init.defaultBranch main \
    && git config --system advice.detachedHead false

# Non-root user and workspace.
RUN useradd --create-home --uid 1000 --shell /bin/bash agent \
    && mkdir -p /workspace && chown agent:agent /workspace \
    && find / -xdev \( -name 'id_rsa*' -o -name 'id_ed25519*' -o -name '.git-credentials' -o -name '.netrc' \) -print -delete 2>/dev/null || true

# GPG_KEY is inherited from the python base image (public release-signing key
# fingerprint, not a secret). Blank it so no key-like variable carries a value.
ENV CHROME_PATH=/usr/local/bin/chromium \
    HOME=/home/agent \
    GPG_KEY=

LABEL factory.component="sandbox" \
      org.opencontainers.image.title="factory-sandbox" \
      org.opencontainers.image.description="Software Factory per-ticket sandbox (no credentials)"

USER agent
WORKDIR /workspace
CMD ["sleep", "infinity"]
