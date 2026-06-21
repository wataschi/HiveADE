#!/usr/bin/env bash
# Railway: ініціалізація volume, Tailscale userspace, запуск orchestrator.
set -euo pipefail

TS_SOCKET="/var/run/tailscale/tailscaled.sock"
TS_STATE_DIR="${TAILSCALE_STATE_DIR:-/data/tailscale}"

DATA_ROOT="${HIVEADE_DATA_ROOT:-/data}"

mkdir -p \
  "${DATA_ROOT}/memory" \
  "${DATA_ROOT}/kanban" \
  "${DATA_ROOT}/hiveade/uploads" \
  "${DATA_ROOT}/worktrees" \
  "${DATA_ROOT}/workspace" \
  "${TS_STATE_DIR}" \
  /var/run/tailscale

if [ ! -d "${DATA_ROOT}/workspace/.git" ]; then
  git -C "${DATA_ROOT}/workspace" init
  git -C "${DATA_ROOT}/workspace" config user.email "hiveade@local"
  git -C "${DATA_ROOT}/workspace" config user.name "HiveSpan"
fi

ts() {
  tailscale --socket="${TS_SOCKET}" "$@"
}

start_tailscale() {
  echo "[railway] Starting Tailscale (userspace networking)..."
  tailscaled \
    --state="${TS_STATE_DIR}/tailscaled.state" \
    --socket="${TS_SOCKET}" \
    --tun=userspace-networking \
    --socks5-server=localhost:1055 \
    --outbound-http-proxy-listen=localhost:1055 &

  for _ in $(seq 1 60); do
    if [ -S "${TS_SOCKET}" ]; then
      break
    fi
    sleep 0.5
  done

  if [ ! -S "${TS_SOCKET}" ]; then
    echo "[railway] ERROR: tailscaled socket not ready"
    return 1
  fi

  echo "[railway] Running tailscale up..."
  if ! ts up \
    --authkey="${TAILSCALE_AUTHKEY}" \
    --hostname="${TAILSCALE_HOSTNAME:-hiveade-railway}" \
    --accept-routes \
    --reset; then
    echo "[railway] ERROR: tailscale up failed — перевірте TAILSCALE_AUTHKEY (reusable, не expired)"
    ts status || true
    return 1
  fi

  for _ in $(seq 1 30); do
    if ts status --json 2>/dev/null | grep -q '"BackendState":"Running"'; then
      break
    fi
    sleep 1
  done

  TS_IP="$(ts ip -4 2>/dev/null || true)"
  echo "[railway] Tailscale connected. IP=${TS_IP:-unknown}"
  ts status || true
  export LLM_HTTP_PROXY="${LLM_HTTP_PROXY:-socks5://127.0.0.1:1055}"
  echo "[railway] LLM_HTTP_PROXY=${LLM_HTTP_PROXY}"
}

if [ -n "${TAILSCALE_AUTHKEY:-}" ]; then
  if ! start_tailscale; then
    echo "[railway] WARN: Tailscale unavailable — LLM через tailnet не працюватиме"
  fi
else
  echo "[railway] WARN: TAILSCALE_AUTHKEY не задано — LLM має бути публічно доступним"
fi

# Дочекатися LLM endpoint (Tailscale + LM Studio/GPUStack) перед reindex на старті
wait_for_llm() {
  local base="${LLM_BASE_URL:-}"
  [ -z "${base}" ] && return 0
  base="${base%/}"
  case "${base}" in
    */v1) ;;
    *) base="${base}/v1" ;;
  esac
  echo "[railway] Waiting for LLM at ${base} (max 60s)..."
  python3 - <<'PY' || true
import os, sys, time
import httpx

base = os.environ.get("LLM_BASE_URL", "").rstrip("/")
if not base:
    sys.exit(0)
if not base.endswith("/v1"):
    base += "/v1"
proxy = os.environ.get("LLM_HTTP_PROXY") or None
timeout = httpx.Timeout(8.0, connect=5.0)
for attempt in range(30):
    try:
        r = httpx.get(f"{base}/models", proxy=proxy, timeout=timeout)
        if r.status_code < 500:
            print(f"[railway] LLM endpoint ready (attempt {attempt + 1})")
            sys.exit(0)
    except Exception:
        pass
    time.sleep(2)
print("[railway] WARN: LLM not reachable yet — vector reindex retry in background")
PY
}

wait_for_llm

# Railway private network маршрутизує на $PORT — має збігатися з портом uvicorn
ORCH_PORT="${PORT:-${ORCHESTRATOR_PORT:-8000}}"
echo "[railway] Starting orchestrator on 0.0.0.0:${ORCH_PORT}"
exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${ORCH_PORT}"
