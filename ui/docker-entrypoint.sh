#!/bin/sh
set -e
PORT="${PORT:-8080}"
# Railway: ORCHESTRATOR_HOST=${{orchestrator.RAILWAY_PRIVATE_DOMAIN}}:${{orchestrator.PORT}}
ORCHESTRATOR_HOST="${ORCHESTRATOR_HOST:-orchestrator.railway.internal:8080}"
echo "[ui] nginx listen=${PORT} proxy /api -> http://${ORCHESTRATOR_HOST}"
sed -e "s|\${PORT}|${PORT}|g" -e "s|\${ORCHESTRATOR_HOST}|${ORCHESTRATOR_HOST}|g" \
  /etc/nginx/templates/default.conf.template \
  > /etc/nginx/conf.d/default.conf
exec nginx -g 'daemon off;'
