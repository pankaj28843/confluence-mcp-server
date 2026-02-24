FROM python:3.13-slim-bookworm

# Install uv from the official distroless image
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Dependency layer — only reruns when pyproject.toml or uv.lock change
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev

# Copy source and install the project itself
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# Create non-root user and transfer ownership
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
  chown -R mcp:mcp /app

USER mcp

ENV PATH="/app/.venv/bin:$PATH" \
    CONFLUENCE_MCP_TRANSPORT=http \
    CONFLUENCE_MCP_HOST=0.0.0.0 \
    CONFLUENCE_MCP_PORT=43043

EXPOSE 43043

HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import socket; s=socket.socket(); s.settimeout(2); s.connect(('127.0.0.1', 43043)); s.close()" || exit 1

CMD ["python", "-m", "confluence_search.fastmcp_app"]
