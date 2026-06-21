#!/usr/bin/env bash
set -euo pipefail
ROLE="${1:-scout}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WS="${ROOT}/data/workspace"
BR="${ROLE}-$(date +%Y%m%d%H%M%S)"
git -C "${WS}" worktree add "../worktrees/${BR}" -b "${BR}" 2>/dev/null || git -C "${WS}" worktree add "../worktrees/${BR}" "${BR}"
echo "Worktree for ${ROLE}: ${ROOT}/data/worktrees/${BR}"
