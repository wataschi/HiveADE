#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WS="${ROOT}/data/workspace"
mkdir -p "${WS}" "${ROOT}/data/memory" "${ROOT}/data/kanban"
if [ ! -d "${WS}/.git" ]; then
  git -C "${WS}" init
  git -C "${WS}" config user.email "hiveade@local"
  git -C "${WS}" config user.name "HiveSpan"
fi
if command -v bd >/dev/null 2>&1; then
  bd init || true
fi
echo "Workspace ready at ${WS}"
