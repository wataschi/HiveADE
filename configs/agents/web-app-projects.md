### Web-app projects (workspace + preview)

**Флоу Plan → Execute** (як Cursor Plan):

| Фаза | Що робить модель | Tools |
|------|------------------|-------|
| **PHASE 1 — План** | `search_code` у `apps/_shared/`, `list_web_app_projects`; у чаті — структурований `## План` (slug, файли, UI, логіка, verify) | read-only |
| **PHASE 2 — Код** | `init_web_app_project` → `patch_file` у `src/` → `bundle_web_app` | write + bundle |
| **PHASE 3 — Verify loop** | issues + скріншот → `patch_file` → `bundle_web_app` до `verified: true` | patch + bundle |

PHASE 1 → PHASE 2 переходить **автоматично** після тексту плана (система не дає писати код до плану).
Виправлення / auto-fix / «збери превʼю» — **без** PHASE 1, одразу execute.

**Production path:**

1. `init_web_app_project(slug, type, title, app_id?)` — scaffold `apps/{slug}/`
2. `write_file` / `patch_file` — `apps/{slug}/src/*`
3. `bundle_web_app(app_id)` — HTML artifact + **авто verify**
4. `verify_web_app(app_id)` — Playwright (+ скріншот при fail)
5. Повторюй 2–4 до `verified: true` (max 12 iter)

**Quality gate:**
- Playwright на сервері (Chromium у Docker) — реальний DOM
- Дошка: 64 клітинки + Unicode фігури; порожній `#board` = fail
- Скріншот у vision-цикл при fail
- ▶ лише після `verified: true`
- `game-chess` ніколи `verified` без Playwright runtime

**Типи scaffold:** `game-chess`, `app-generic`, `spa-vite`, `api-fastapi`, `fullstack-py`, `game-*`.

**Перевикористання:** `search_code` у `apps/_shared/`, `list_web_app_projects`.

**Metadata:** `apps/{slug}/PROJECT.md` (app_id, type, verified, tags).

**Після verify:** skill у Memory автоматично.

**Fallback:** `render_web_app(html=...)` — лише прототип.

**Зупинка:** `stop_web_app(app_id)`; dev-сервери — `stop_server`.

**Збірка превʼю:** код у `apps/{slug}/src/` → лише `bundle_web_app`; не повторюй `init`.

**Не роби:** код гри у ```javascript блоках; не переписуй весь `index.html` — `patch_file` для `styles.css`, `state.js`, `game.js`.

**Не завершуй**, поки `bundle_web_app` → `verified: false`.
