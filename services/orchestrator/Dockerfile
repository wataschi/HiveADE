FROM python:3.12-slim AS builder

WORKDIR /build

COPY services/orchestrator/requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt -t /install



FROM python:3.12-slim

RUN apt-get update \

    && apt-get install -y --no-install-recommends git ca-certificates bash ripgrep \

        libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 \

        libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 libcairo2 libasound2 \

    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir playwright \

    && playwright install chromium

WORKDIR /app

COPY --from=builder /install /usr/local/lib/python3.12/site-packages

ENV PYTHONPATH=/usr/local/lib/python3.12/site-packages:/app/sandbox-shared

COPY services/orchestrator/app ./app

COPY services/bridge-memory ./mcp-servers/bridge-memory

COPY services/bridge-kanban ./mcp-servers/bridge-kanban

COPY services/bridge-workspace ./mcp-servers/bridge-workspace

COPY services/bridge-exec ./mcp-servers/bridge-exec

COPY services/bridge-search ./mcp-servers/bridge-search

COPY services/bridge-bookmarks ./mcp-servers/bridge-bookmarks

COPY services/bridge-qa ./mcp-servers/bridge-qa

COPY services/sandbox ./sandbox-shared/sandbox

COPY configs/agents ./configs/agents

COPY configs/scaffolds ./configs/scaffolds

COPY configs/mcp ./configs/mcp

COPY scripts ./scripts

ENV PYTHONUNBUFFERED=1 \

    AGENTS_CONFIG_DIR=/app/configs/agents \

    HIVEADE_DB=/data/hiveade/hiveade.db \

    WORKTREES_DIR=/data/worktrees \
    SANDBOX_SHARED=/app/sandbox-shared \

    BRIDGE_MEMORY_COMMAND=python \

    BRIDGE_MEMORY_ARGS=/app/mcp-servers/bridge-memory/server.py \

    BRIDGE_KANBAN_COMMAND=python \

    BRIDGE_KANBAN_ARGS=/app/mcp-servers/bridge-kanban/server.py \

    BRIDGE_WORKSPACE_ARGS=/app/mcp-servers/bridge-workspace/server.py \

    BRIDGE_EXEC_ARGS=/app/mcp-servers/bridge-exec/server.py \

    BRIDGE_SEARCH_ARGS=/app/mcp-servers/bridge-search/server.py \

    BRIDGE_BOOKMARKS_ARGS=/app/mcp-servers/bridge-bookmarks/server.py \

    BRIDGE_QA_ARGS=/app/mcp-servers/bridge-qa/server.py \

    SANDBOX_MODE=process \

    SHELL=/bin/bash

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --retries=5 --start-period=30s \

    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')" || exit 1

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

