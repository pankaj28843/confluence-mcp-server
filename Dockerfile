FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=random \
    PYTHONFAULTHANDLER=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    TZ=UTC \
    CONTAINER=true \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=300

USER root

ARG USER_ID=1000
ARG GROUP_ID=1000
RUN set -eux; \
  group_name="$(getent group "${GROUP_ID}" | cut -d: -f1 || true)"; \
  if [ -z "$group_name" ]; then \
    group_name="mcp"; \
    groupadd -g "${GROUP_ID}" "$group_name"; \
  fi; \
  if getent passwd "${USER_ID}" >/dev/null; then \
    existing_user="$(getent passwd "${USER_ID}" | cut -d: -f1)"; \
    usermod -l mcp -d /home/mcp -m "$existing_user"; \
    usermod -g "${GROUP_ID}" mcp; \
  else \
    useradd -u "${USER_ID}" -g "${GROUP_ID}" -m -d /home/mcp mcp; \
  fi; \
  chown -R mcp:"${GROUP_ID}" /home/mcp

RUN python3 -m pip install --no-cache-dir --upgrade pip && \
  python3 -m pip install --no-cache-dir uv

# Switch to user and set HOME explicitly
USER mcp
ENV HOME=/home/mcp

# Create app dir AS mcp so it's writable without chown
WORKDIR /home/mcp
RUN mkdir -p app
WORKDIR /home/mcp/app

# Copy dependency metadata first for better build caching
COPY --chown=mcp:mcp pyproject.toml README.md uv.lock ./

# Install dependencies into the project virtual environment
RUN uv sync --no-dev

# Copy the rest of the source tree (owned by mcp)
COPY --chown=mcp:mcp . .

# Editable install so local modules are importable
RUN uv pip install --no-deps -e .

# Expose FastMCP HTTP transport port
EXPOSE 43043

# MCP server env
ENV CONFLUENCE_MCP_TRANSPORT=http \
  CONFLUENCE_MCP_HOST=0.0.0.0 \
  CONFLUENCE_MCP_PORT=43043 \
  MCP_PORT=43043

# Health check
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
  CMD .venv/bin/python -c "import socket; s=socket.socket(); s.settimeout(2); s.connect(('127.0.0.1', 43043)); s.close()" || exit 1

# Start the Confluence FastMCP server over HTTP transport
CMD [".venv/bin/python", "-m", "confluence_search.fastmcp_app"]
