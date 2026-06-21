# HiveSpan Phase 4 — опційні розширення

## BridgeVoice (compose profile `voice`)

```powershell
docker compose --profile voice up -d
```

Профіль зарезервовано для OpenWhispr/Whisper STT. MVP не включає голосове керування.

## Desktop aiTerm (Tauri 2)

Тонкий клієнт до HiveSpan API (`http://localhost:8080`). Репозиторій aiTerm — окремий fork; підключається до `/api/*` без змін backend.

## MCP Gateway (mcp-compose)

Конфіг: [configs/mcp/mcp-compose.toml](configs/mcp/mcp-compose.toml). Для масштабування MCP-серверів у окремих контейнерах з SSE-bridge.

## Multi-terminal layout

- REST: `GET/POST /api/layout` — збереження розкладки панелей UI
- Локально: `ui/src/lib/layoutStorage.js` (localStorage) + опційна синхронізація з API

## Keyboard shortcuts

Заплановано: panel split, focus Agent/Kanban — див. issue backlog.
