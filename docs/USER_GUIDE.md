# HiveSpan — Повний посібник користувача

> **HiveSpan** — локальне агентне середовище розробки (Agentic Development Environment) у стилі BridgeMind/BridgeSpace.
> Працює повністю локально через Docker, використовує ваші локальні LLM (Ollama / LM Studio / vLLM) — жодних даних у хмару.

**Стан:** усі підсистеми протестовані — `72/72 PASS` (повний функціональний тест, включно з реальним LLM, SSE-стрімінгом, tool calls та пайплайном Researcher→Analyst→Reviewer з HITL).

---

## Зміст

1. [Можливості (точний перелік)](#1-можливості-точний-перелік)
2. [Швидкий старт](#2-швидкий-старт)
3. [Налаштування локальних LLM](#3-налаштування-локальних-llm)
4. [Інтерфейс: вкладки, панелі, теми](#4-інтерфейс-вкладки-панелі-теми)
5. [Гарячі клавіші](#5-гарячі-клавіші)
6. [Термінал](#6-термінал)
7. [Редактор](#7-редактор)
8. [Kanban-дошка](#8-kanban-дошка)
9. [Агенти та чат](#9-агенти-та-чат)
10. [Кастомні агенти](#10-кастомні-агенти)
11. [Бібліотека промптів](#11-бібліотека-промптів)
12. [BridgeMemory — база знань](#12-bridgememory--база-знань)
13. [Пайплайн Researcher → Analyst → Reviewer](#13-пайплайн-researcher--analyst--reviewer)
14. [Довідник REST API з прикладами](#14-довідник-rest-api-з-прикладами)
15. [WebSocket-ендпоінти](#15-websocket-ендпоінти)
16. [Безпека (OWASP LLM Top 10)](#16-безпека-owasp-llm-top-10)
17. [Усунення несправностей](#17-усунення-несправностей)

---

## 1. Можливості (точний перелік)

### Робочий простір (workspace)
- **Вкладки (tabs)** — необмежена кількість, кожна зі своїм layout. Перейменування (подвійний клік), кольорове маркування (8 кольорів), збереження у `localStorage`.
- **Рекурсивне розбиття панелей (pane tree)** — до **16 панелей** на вкладку, горизонтальні та вертикальні спліти, перетягування роздільників для зміни розміру.
- **10 шаблонів layout** при створенні вкладки: `BridgeSpace` (Terminal·Editor·Kanban·Agent·Memory), `Single`, `Split` (2), `Quad` (4), `Six`, `Eight`, `Ten`, `Twelve`, `Fourteen`, `Sixteen` терміналів.
- **7 типів панелей** — будь-яку панель можна переключити селектором у її заголовку: Terminal, Editor, Kanban, Agent, Memory, Agents Config, Prompts.
- **25 тем** (20 темних + 5 світлих): HiveSpan, Void, Ghost, Plasma, Carbon, Hex, Neon Tokyo, Obsidian, Nebula, Storm, Infrared, Nova, Stealth, Hologram, Dracula, Synthwave, Cybernetics, Quantum, Mecha, Abyss, Paper, Chalk, Solar, Arctic, Ivory. Тема впливає і на кольори терміналів.

### Термінал
- До **16 одночасних PTY-сесій** (bash у контейнері) через WebSocket.
- **Command blocks** через OSC 133 — кожна команда відображається окремим блоком зі статусом виконання (код виходу).
- **Replay-буфер** — при перепідключенні (перезавантаження сторінки) історія виводу відновлюється, сесія не гине.
- **Пошук у виводі** (Ctrl+F), контекстне меню (копіювати, вставити, очистити).

### Редактор
- CodeMirror 6 з **вкладками файлів**, списком файлів робочої директорії.
- **Quick Open (Ctrl+P)** — нечіткий (fuzzy) пошук файлів.
- **Live file watching** — файли, змінені агентом або в терміналі, автоматично перезавантажуються у редакторі (WebSocket).
- Підсвітка: Python, JavaScript/TypeScript, Markdown, JSON, HTML, CSS, YAML, SQL.
- Збереження: Ctrl+S (кнопка Save).

### Kanban
- 4 колонки: **To Do → In Progress → In Review → Complete**.
- **Drag-and-drop** карток між колонками та сортування всередині колонки (з точною позицією).
- Пріоритети P0–P3, опис, картка задачі з деталями.
- **Кнопка ▶ Run** на картці — запускає агентний пайплайн для цієї задачі (контекст із BridgeMemory підтягується автоматично).

### Агенти
- **4 вбудовані ролі** (+ `operator`) з різними правами на інструменти:
  - `scout` — уточнення запиту: читання контексту (memory/kanban/workspace), уточнюючі питання в чаті, запуск pipeline. Не запускається з kanban.
  - `researcher` — збір інформації: memory, kanban, workspace, термінал, web_search/fetch_url; може писати й запускати допоміжні скрипти; зберігає знахідки нотатками.
  - `analyst` — аналіз зібраних даних: верифікація, структурування, висновки; має ті самі інструменти як fallback, якщо Researcher не зміг здобути дані; зберігає аналіз у memory.
  - `reviewer` — перевірка звіту Аналітика та фінальне структурування відповіді; закриває kanban-задачу.
- **27 інструментів** (MCP): `search_notes, list_notes, get_note, create_note, update_note, delete_note, add_link, add_tag, find_backlinks, suggest_connections, get_graph, list_tags, list_tasks, list_board, get_ready_tasks, create_task, update_task_status, list_files, read_file, search_code, get_diff, write_file, delete_file, run_command, run_tests, git_push, git_merge`.
- **SSE-стрімінг** чату — живий прогрес: текст, виклики інструментів (tool_start/tool_done), фази пайплайна.
- **HITL (Human-in-the-Loop)** — критичні дії (`write_file`, `delete_file`, `run_command`, `git_push` тощо) вимагають явного підтвердження людиною.
- **Кастомні агенти** — створюйте власні ролі з system-промптом, allowlist інструментів і вибором моделі.
- **Бібліотека промптів** — збережені промпти з тегами, пошуком і вставкою в чат одним кліком.

### BridgeMemory
- Markdown-нотатки з **wikilinks** `[[note-id]]`, тегами `#tag`, зворотними посиланнями (backlinks).
- **Граф знань** — інтерактивна force-directed візуалізація (d3-force): вузли = нотатки, ребра = посилання.
- **Підказки зв'язків** (suggest_connections) — система пропонує, які нотатки варто пов'язати.
- 12 MCP-інструментів доступні і агентам, і через REST.

### Інше
- Збереження layout на сервері (API `/api/layout`).
- Статус LLM у топ-барі (підключення, модель, латентність).
- Rate limiting, фільтр prompt injection, валідація виходу, PII-редагування.

---

## 2. Швидкий старт

### Вимоги
- Docker + Docker Compose
- Локальний LLM-сервер з OpenAI-сумісним API (LM Studio, Ollama, vLLM) та моделлю з підтримкою **tool calling** (рекомендовано: Qwen 2.5+, Llama 3.1+, Mistral)

### Кроки

1. Відредагуйте `.env` у корені проєкту:

```env
LLM_BASE_URL=http://host.docker.internal:1234   # адреса вашого LLM-сервера
LLM_API_KEY=local
LLM_MODEL=qwen2.5-coder-14b-instruct            # точна назва моделі
```

2. Запустіть стек (команди виконуйте по черзі):

```powershell
docker compose build
```

```powershell
docker compose up -d
```

3. Відкрийте **http://localhost:8080** у браузері.

4. Перевірка здоров'я:

```powershell
curl http://localhost:8000/health
```

```powershell
curl http://localhost:8000/api/llm/status
```

Очікувано: `"connected": true, "model_available": true`.

5. Повний автотест (за бажанням):

```powershell
docker compose cp scripts/full_functional_test.py orchestrator:/app/scripts/full_functional_test.py
```

```powershell
docker compose exec orchestrator python /app/scripts/full_functional_test.py --with-llm
```

### Порти
| Сервіс | Порт | Призначення |
|---|---|---|
| UI (nginx) | 8080 | Веб-інтерфейс |
| Orchestrator (FastAPI) | 8000 | REST API + WebSocket |

### Дані (volume-папки на хості)
| Папка | Вміст |
|---|---|
| `data/workspace/` | Робоча директорія агентів і редактора |
| `data/memory/` | Markdown-нотатки BridgeMemory |
| `data/kanban/` | SQLite-база Kanban (`kanban.db`) |
| `data/hiveade/` | Сесії, кастомні агенти, промпти, layout (`hiveade.db`) |

---

## 3. Налаштування локальних LLM

`/v1` додається автоматично — вказуйте базову адресу без нього.

### LM Studio
1. Запустіть LM Studio → вкладка **Developer** → **Start Server** (порт 1234).
2. Завантажте модель із tool calling (наприклад `qwen2.5-coder-14b-instruct`).
3. `.env`:

```env
LLM_BASE_URL=http://host.docker.internal:1234
LLM_MODEL=qwen2.5-coder-14b-instruct
```

### Ollama

```powershell
ollama pull qwen2.5-coder:14b
```

```env
LLM_BASE_URL=http://host.docker.internal:11434
LLM_MODEL=qwen2.5-coder:14b
```

### vLLM

```bash
vllm serve Qwen/Qwen2.5-Coder-14B-Instruct --port 8001 --enable-auto-tool-choice --tool-call-parser hermes
```

```env
LLM_BASE_URL=http://host.docker.internal:8001
LLM_MODEL=Qwen/Qwen2.5-Coder-14B-Instruct
```

> **Примітка:** `host.docker.internal` — адреса хоста зсередини контейнера. Якщо LLM на іншій машині в мережі — вкажіть її IP (наприклад `http://192.168.1.50:1234`).

Після зміни `.env` перезапустіть: `docker compose up -d` (перечитає env).

Додаткові параметри `.env`:

```env
MAX_AGENT_ITERATIONS=100         # макс. ітерацій tool-loop за хід
MAX_TOKENS_PER_TURN=8192         # ліміт токенів відповіді
MAX_TOKENS_PER_SESSION=0         # токен-бюджет сесії; 0 = без ліміту (локальні LLM)
RATE_LIMIT_REQUESTS_PER_MIN=30   # ліміт запитів на хвилину
HITL_ENABLED=true                # підтвердження критичних дій
AGENT_HISTORY_MESSAGES=40        # повідомлень історії чату в контексті агента
MEMORY_CONTEXT_NOTES=5           # memory-нотаток у контексті kanban-задачі
MEMORY_CONTEXT_NOTE_CHARS=4000   # символів з кожної нотатки
```

---

## 4. Інтерфейс: вкладки, панелі, теми

### Вкладки
- **`+`** на панелі вкладок (або `Ctrl+T`) → відкривається вибір з 10 шаблонів.
- **Подвійний клік** по назві вкладки — перейменувати.
- **Правий клік / кольорова крапка** — змінити колір вкладки.
- **`×`** або `Ctrl+W` — закрити (PTY-сесії вкладки закриваються автоматично).
- Весь стан вкладок зберігається у `localStorage` і відновлюється після перезавантаження.

### Панелі
- У заголовку кожної панелі:
  - **селектор типу** — перемкнути панель на Terminal / Editor / Kanban / Agent / Memory / Agents Config / Prompts;
  - **⬓ / ⬒** — спліт горизонтально / вертикально (`Ctrl+D` / `Ctrl+Shift+D`);
  - **×** — закрити панель (остання панель закриває вкладку).
- Тягніть **роздільники** між панелями, щоб змінити розміри.
- Максимум **16 панелей** на вкладку.

### Теми
- Селектор теми у топ-барі праворуч: випадаючий список з 25 тем + кнопка циклічного перемикання.
- Вибір зберігається у `localStorage`.

---

## 5. Гарячі клавіші

| Комбінація | Дія |
|---|---|
| `Ctrl+T` | Нова вкладка (вибір шаблону) |
| `Ctrl+W` | Закрити поточну вкладку |
| `Ctrl+1` … `Ctrl+9` | Перейти до вкладки 1–9 |
| `Ctrl+D` | Спліт активної панелі горизонтально |
| `Ctrl+Shift+D` | Спліт активної панелі вертикально |
| `Ctrl+P` | Quick Open — нечіткий пошук файлів |
| `Ctrl+F` | Пошук у виводі активного термінала |
| `Escape` | Закрити модальне вікно / пошук |

(`Cmd` на macOS працює як `Ctrl`.)

---

## 6. Термінал

Повноцінний bash у контейнері (робоча директорія — `/workspace`, тобто `data/workspace/` на хості).

### Можливості
- **Command blocks**: завдяки OSC 133-інтеграції кожна команда — окремий блок із межами та індикатором коду виходу (зелений = 0, червоний = помилка).
- **Стійкі сесії**: якщо перезавантажити сторінку — термінал перепідключається до тієї самої PTY-сесії та відтворює буфер виводу (replay). Сесія закривається лише при закритті панелі/вкладки.
- **Пошук** (`Ctrl+F` коли термінал активний): рядок пошуку з підсвіткою збігів, Enter — наступний збіг.
- **Контекстне меню** (правий клік): Copy, Paste, Clear.
- Автопідлаштування розміру PTY під розмір панелі.

### Приклад
```bash
cd /workspace
git clone https://github.com/user/repo .
ls -la
python -m pytest
```

Кожна з цих команд відобразиться окремим блоком зі статусом.

### Керування сесіями через API
```bash
# Список активних PTY-сесій
curl http://localhost:8000/api/terminal/sessions

# Закрити сесію
curl -X DELETE http://localhost:8000/api/terminal/sessions/term-xxxx
```

---

## 7. Редактор

### Робота з файлами
1. **Список файлів** ліворуч у панелі — клік відкриває файл у вкладці.
2. **Quick Open** — `Ctrl+P`, почніть вводити частину імені (нечіткий пошук, наприклад `apmn` знайде `app/main.py`), Enter — відкрити.
3. **Вкладки файлів** угорі панелі редактора; немодифіковані позначаються крапкою.
4. **Save** — кнопка або Ctrl+S.

### Live-перезавантаження
Якщо файл змінено ззовні (агентом, у терміналі, іншою програмою) — редактор отримає подію через WebSocket `/api/files/watch` і автоматично оновить вміст відкритої вкладки.

**Приклад сценарію:** відкрийте `main.py` у редакторі → попросіть агента Operator «додай docstring до main.py» → після підтвердження HITL файл оновиться в редакторі сам.

### Підтримувані мови підсвітки
Python · JavaScript/TypeScript · Markdown · JSON · HTML · CSS · YAML · SQL.

---

## 8. Kanban-дошка

### Колонки
`To Do` → `In Progress` → `In Review` → `Complete`

### Робота в UI
- **Створити задачу**: кнопка `+` у колонці → назва, пріоритет (P0–P3), опис.
- **Перетягнути картку** в іншу колонку або змінити порядок усередині колонки (drag-and-drop, позиція зберігається).
- **▶ Run** на картці — запускає пайплайн Researcher→Analyst→Reviewer для цієї задачі: картка автоматично їде у `In Progress`, після завершення — у `In Review`. Прогрес видно у панелі Agent.

### Приклади API
```bash
# Уся дошка (колонки з картками, відсортовані за position)
curl http://localhost:8000/api/kanban/board

# Створити задачу
curl -X POST http://localhost:8000/api/kanban/tasks \
  -H "Content-Type: application/json" \
  -d '{"title": "Додати тести для auth", "priority": "P1", "column": "todo", "description": "pytest для модуля auth"}'

# Оновити поля
curl -X PATCH http://localhost:8000/api/kanban/tasks/5 \
  -H "Content-Type: application/json" \
  -d '{"priority": "P0", "description": "терміново"}'

# Перемістити (DnD): в in_progress, перед карткою 3
curl -X PATCH http://localhost:8000/api/kanban/tasks/5/move \
  -H "Content-Type: application/json" \
  -d '{"column": "in_progress", "before_id": 3}'

# Запустити агентний пайплайн для задачі
curl -X POST http://localhost:8000/api/kanban/tasks/5/run \
  -H "Content-Type: application/json" -d '{}'
# → {"pipeline_id": "...", "state": "running"}

# Видалити
curl -X DELETE http://localhost:8000/api/kanban/tasks/5
```

> Старі назви колонок (`backlog`, `review`, `done`) приймаються та автоматично мапляться на нові.

---

## 9. Агенти та чат

### Панель Agent
1. Оберіть **роль** у селекторі: `scout`, `researcher`, `analyst`, `reviewer` або ваш кастомний агент.
2. Введіть повідомлення — відповідь стрімиться через SSE: видно текст у міру генерації та **виклики інструментів** (назва, аргументи, результат).
3. Якщо агент хоче виконати **критичну дію** (записати файл, виконати команду) — з'явиться картка підтвердження **Approve / Deny** (HITL).
4. Історія сесії зберігається в SQLite та відновлюється.

### Приклади запитів агенту
- *scout*: «Хочу розібратися з безпекою агентів» → Scout поставить уточнюючі питання й сформує коректний запит
- *researcher*: «Збери всю інформацію про OWASP LLM Top 10 з нотаток та інтернету»
- *analyst*: «Проаналізуй зібрані дані з нотатки research-owasp і зроби висновки»
- *reviewer*: «Перевір аналітичний звіт із нотатки analysis-owasp і оформи фінальну відповідь»

### API чату
```bash
# Створити сесію
curl -X POST http://localhost:8000/api/agents/sessions
# → {"session_id": "..."}

# Звичайний чат (синхронний)
curl -X POST http://localhost:8000/api/agents/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "Покажи стан дошки", "role": "scout", "session_id": "SESSION_ID"}'

# Стрімінговий чат: спершу відкрийте SSE-потік...
curl -N http://localhost:8000/api/agents/sessions/SESSION_ID/stream
# ...потім надішліть повідомлення
curl -X POST http://localhost:8000/api/agents/sessions/SESSION_ID/chat/stream \
  -H "Content-Type: application/json" \
  -d '{"message": "Викличи list_board і підсумуй", "role": "scout", "session_id": "SESSION_ID"}'

# Підтвердження HITL-дії
curl -X POST http://localhost:8000/api/agents/hitl/ACTION_ID/approve \
  -H "Content-Type: application/json" -d '{"approved": true}'
```

Типи SSE-подій: `text` (фрагменти відповіді), `tool_start`, `tool_done`, `hitl_required`, `phase` (для пайплайна), `done`, `error`.

---

## 10. Кастомні агенти

Панель **Agents Config** (перемкніть будь-яку панель на цей тип) або API.

### В UI
1. Кнопка **New Agent** → задайте:
   - **Name** — унікальне ім'я (не може збігатися з `scout`/`researcher`/`analyst`/`reviewer`);
   - **System Prompt** — інструкція агента;
   - **Allowed Tools** — чекбокси з 27 інструментів (агент зможе викликати лише обрані);
   - **Model** — `default`, `fast` або точна назва моделі.
2. Збережіть — агент одразу з'являється у селекторі ролей панелі Agent.

### Приклад через API
```bash
# Створити агента-документатора (тільки читання коду + запис нотаток)
curl -X POST http://localhost:8000/api/agents-config \
  -H "Content-Type: application/json" \
  -d '{
    "name": "doc-writer",
    "system_prompt": "Ти технічний письменник. Аналізуй код і створюй якісні нотатки українською.",
    "allowed_tools": ["list_files", "read_file", "search_code", "create_note", "update_note", "add_link", "add_tag"],
    "model": "default"
  }'

# Список усіх агентів (вбудовані + кастомні)
curl http://localhost:8000/api/agents-config

# Список усіх доступних інструментів
curl http://localhost:8000/api/agents-config/tools

# Оновити / видалити
curl -X PUT http://localhost:8000/api/agents-config/AGENT_ID -H "Content-Type: application/json" -d '{...}'
curl -X DELETE http://localhost:8000/api/agents-config/AGENT_ID
```

Валідація: дублікат імені → `409`; ім'я вбудованої ролі → `400`; невідомий інструмент в allowlist → `400`.

---

## 11. Бібліотека промптів

Панель **Prompts**: збережені шаблони повідомлень з тегами.

- **New Prompt** — назва, текст, теги.
- **Пошук** за назвою/текстом/тегами.
- Кнопка **Insert** — вставляє текст промпту прямо в поле вводу панелі Agent.

```bash
# Створити
curl -X POST http://localhost:8000/api/prompts \
  -H "Content-Type: application/json" \
  -d '{"title": "Рев'ю коду", "body": "Зроби рев'ю файлу {file}: знайди баги, запропонуй покращення.", "tags": ["review"]}'

# Пошук
curl "http://localhost:8000/api/prompts?q=рев"

# Оновити / видалити
curl -X PUT http://localhost:8000/api/prompts/PROMPT_ID -H "Content-Type: application/json" -d '{...}'
curl -X DELETE http://localhost:8000/api/prompts/PROMPT_ID
```

---

## 12. BridgeMemory — база знань

Markdown-нотатки у `data/memory/` (звичайні файли — можна редагувати і зовні).

### Синтаксис нотатки
```markdown
# Архітектура Auth

Модуль auth використовує JWT. Пов'язано з [[api-overview]] та [[database-schema]].

#architecture #auth
```

- `[[note-id]]` — wikilink на іншу нотатку (id = назва у kebab-case);
- `#tag` — тег.

### Панель Memory
- **List view**: список нотаток, пошук, перегляд/створення/видалення; у перегляді — клікабельні wikilinks, секції **Backlinks** (хто посилається сюди) та **Suggestions** (запропоновані зв'язки).
- **Graph view**: force-directed граф — вузли можна тягати, клік відкриває нотатку.

### Приклади API
```bash
# Створити нотатку
curl -X POST http://localhost:8000/api/memory/notes \
  -H "Content-Type: application/json" \
  -d '{"title": "API Overview", "content": "REST API опис. Див. [[auth-architecture]] #api"}'

# Прочитати / пошук
curl http://localhost:8000/api/memory/notes/api-overview
curl "http://localhost:8000/api/memory/search?q=auth"

# Зв'язки
curl -X POST http://localhost:8000/api/memory/links \
  -H "Content-Type: application/json" \
  -d '{"from_note": "api-overview", "to_note": "database-schema"}'
curl http://localhost:8000/api/memory/notes/api-overview/backlinks
curl http://localhost:8000/api/memory/notes/api-overview/suggestions

# Граф цілком (вузли + ребра) та теги
curl http://localhost:8000/api/memory/graph
curl http://localhost:8000/api/memory/tags

# Прямий виклик будь-якого з 12 MCP-інструментів
curl -X POST http://localhost:8000/api/memory/tool \
  -H "Content-Type: application/json" \
  -d '{"tool": "add_tag", "arguments": {"note_id": "api-overview", "tag": "core"}}'

# Видалити
curl -X DELETE http://localhost:8000/api/memory/notes/api-overview
```

12 MCP-інструментів: `create_note, get_note, update_note, delete_note, list_notes, search_notes, add_link, find_backlinks, suggest_connections, get_graph, add_tag, list_tags`.

---

## 13. Пайплайн Researcher → Analyst → Reviewer

Автоматичний конвеєр обробки запиту трьома агентами. Четвертий агент — **Scout** — працює лише в чаті: уточнює запит користувача (ставить питання за потреби) і за згодою запускає пайплайн із уточненим goal.

### Фази
1. **intake** — підготовка контексту (опис задачі + релевантні нотатки з Memory);
2. **researcher** — збір усієї релевантної інформації: memory, kanban, workspace, термінал, інтернет, допоміжні скрипти;
3. **hitl** — пауза на підтвердження людиною (якщо `HITL_ENABLED=true`);
4. **analyst** — детальний аналіз зібраних даних, структурування, висновки; дозбирає дані сам, якщо Researcher не зміг;
5. **reviewer** — перевірка звіту Аналітика та фінальне структурування відповіді;
6. **done / failed / cancelled**.

### Запуск
- **З Kanban** — кнопка ▶ на картці (рекомендований шлях; картка сама рухається по колонках).
- **З API:**

```bash
# Старт
curl -X POST http://localhost:8000/api/pipeline/start \
  -H "Content-Type: application/json" \
  -d '{"goal": "Створити скрипт hello.py, що друкує поточну дату"}'
# → {"pipeline_id": "...", "state": "running", "phase": "intake"}

# Статус (опитуйте періодично; у UI прогрес показується автоматично)
curl http://localhost:8000/api/pipeline/PIPELINE_ID/status

# Підтвердити план (коли state = awaiting_hitl)
curl -X POST http://localhost:8000/api/pipeline/PIPELINE_ID/approve \
  -H "Content-Type: application/json" -d '{"approved": true}'

# Скасувати
curl -X POST http://localhost:8000/api/pipeline/PIPELINE_ID/cancel
```

Стани: `running` → `awaiting_hitl` (чекає Approve у панелі Agent) → `running` → `done` | `failed` | `cancelled`.

---

## 14. Довідник REST API з прикладами

Базова адреса: `http://localhost:8000`. Повна інтерактивна документація: **http://localhost:8000/docs** (Swagger UI).

| Метод | Шлях | Призначення |
|---|---|---|
| GET | `/health` | Здоров'я сервісу |
| GET | `/api/llm/status` | Стан підключення до LLM (модель, латентність) |
| **Агенти** | | |
| GET | `/api/agents/roles` | Список ролей (вбудовані + кастомні) |
| POST | `/api/agents/sessions` | Створити чат-сесію |
| GET | `/api/agents/sessions/{id}/messages` | Історія сесії |
| POST | `/api/agents/chat` | Чат (синхронний) |
| GET | `/api/agents/sessions/{id}/stream` | SSE-потік подій сесії |
| POST | `/api/agents/sessions/{id}/chat/stream` | Чат зі стрімінгом у SSE |
| POST | `/api/agents/hitl/{action_id}/approve` | Підтвердити/відхилити критичну дію |
| **Кастомні агенти** | | |
| GET | `/api/agents-config` | Усі агенти |
| GET | `/api/agents-config/tools` | 27 доступних інструментів |
| GET/POST/PUT/DELETE | `/api/agents-config[/{id}]` | CRUD кастомних агентів |
| **Промпти** | | |
| GET | `/api/prompts?q=` | Список/пошук |
| GET/POST/PUT/DELETE | `/api/prompts[/{id}]` | CRUD промптів |
| **Пайплайн** | | |
| POST | `/api/pipeline/start` | Запустити пайплайн |
| GET | `/api/pipeline/{id}/status` | Статус |
| POST | `/api/pipeline/{id}/approve` | HITL-підтвердження |
| POST | `/api/pipeline/{id}/cancel` | Скасувати |
| **Kanban** | | |
| GET | `/api/kanban/board` | Дошка цілком |
| GET | `/api/kanban/tasks[?column=]` | Список задач |
| GET/POST/PATCH/DELETE | `/api/kanban/tasks[/{id}]` | CRUD задач |
| PATCH | `/api/kanban/tasks/{id}/move` | DnD: колонка + позиція (`before_id`) |
| POST | `/api/kanban/tasks/{id}/run` | Запустити пайплайн для задачі |
| GET | `/api/kanban/ready` | Задачі, готові до роботи |
| POST | `/api/kanban/tool` | Прямий виклик MCP-інструмента |
| **Memory** | | |
| GET | `/api/memory/notes` | Список нотаток |
| GET/POST/DELETE | `/api/memory/notes[/{id}]` | CRUD нотаток |
| GET | `/api/memory/search?q=` | Повнотекстовий пошук |
| GET | `/api/memory/graph` | Граф знань (вузли+ребра) |
| GET | `/api/memory/notes/{id}/backlinks` | Зворотні посилання |
| GET | `/api/memory/notes/{id}/suggestions` | Підказки зв'язків |
| GET | `/api/memory/tags` | Усі теги |
| POST | `/api/memory/links` | Додати зв'язок |
| POST | `/api/memory/tool` | Прямий виклик MCP-інструмента |
| **Файли** | | |
| GET | `/api/files?path=` | Вміст директорії |
| GET | `/api/files/list` | Рекурсивний список файлів |
| GET | `/api/files/read?path=` | Читати файл |
| POST | `/api/files/write` | Записати файл |
| DELETE | `/api/files/delete?path=` | Видалити файл |
| **Термінал** | | |
| GET | `/api/terminal/sessions` | Активні PTY-сесії |
| DELETE | `/api/terminal/sessions/{id}` | Закрити сесію |
| **Layout** | | |
| GET/POST/PUT | `/api/layout[/{id}]` | Збереження layout на сервері |

---

## 15. WebSocket-ендпоінти

| Шлях | Призначення | Протокол |
|---|---|---|
| `/api/terminal/ws?session_id=NAME` | PTY-термінал | Клієнт → JSON: `{"t":"i","d":"текст"}` (ввід), `{"t":"r","rows":24,"cols":80}` (resize). Сервер → сирий вивід терміналу (з OSC 133 маркерами). При перепідключенні до існуючої сесії сервер відтворює буфер. |
| `/api/files/watch` | Спостереження за файлами | Сервер → `{"type":"changes","events":[{"change":"modified","path":"src/main.py"}]}` |

Приклад на Python:

```python
import asyncio, json, websockets

async def main():
    async with websockets.connect("ws://localhost:8000/api/terminal/ws?session_id=demo") as ws:
        await ws.send(json.dumps({"t": "r", "rows": 24, "cols": 80}))
        await ws.send(json.dumps({"t": "i", "d": "echo hello\n"}))
        while True:
            print(await ws.recv(), end="")

asyncio.run(main())
```

---

## 16. Безпека (OWASP LLM Top 10)

| Загроза | Захист у HiveSpan |
|---|---|
| LLM01 Prompt Injection | Вхідний фільтр повідомлень; системні промпти відокремлені від даних користувача |
| LLM02 Insecure Output Handling | Валідація відповідей LLM перед діями та рендерингом |
| LLM04 Model DoS | Rate limiting (`RATE_LIMIT_REQUESTS_PER_MIN`), ліміти токенів та ітерацій |
| LLM06 Sensitive Info Disclosure | PII-редагування у логах і пам'яті |
| LLM07 Insecure Plugin Design | Інструменти виконуються лише з allowlist ролі; виконання команд — у контейнері, файли — лише в межах `/workspace` (path traversal блокується, перевірено: `../../etc/passwd` → 400) |
| LLM08 Excessive Agency | HITL: запис/видалення файлів, команди, git push потребують явного Approve |

---

## 17. Усунення несправностей

| Проблема | Рішення |
|---|---|
| Топ-бар показує LLM offline | Перевірте `curl http://localhost:8000/api/llm/status`. Переконайтесь, що LLM-сервер запущено і `LLM_BASE_URL` доступний **зсередини контейнера** (для хоста — `host.docker.internal`). |
| Агент відповідає, але не викликає інструменти | Модель не підтримує tool calling. Візьміть Qwen 2.5+/Llama 3.1+. |
| `model_available: false` | Назва в `LLM_MODEL` не збігається з назвою на сервері. Список: `curl LLM_BASE_URL/v1/models`. |
| Термінал не підключається | Перевірте, що orchestrator healthy: `docker compose ps`; перегляньте логи `docker compose logs orchestrator`. |
| Пайплайн завис у `awaiting_hitl` | Він чекає вашого Approve у панелі Agent (або `POST /api/pipeline/{id}/approve`). |
| Зміни `.env` не застосувались | `docker compose up -d` після редагування (контейнер перечитує env при перезапуску). |
| Скинути layout UI | Кнопка Reset Layout у топ-барі, або очистіть `localStorage` ключ `hiveade-workspace-v2`. |
| Повний перезапуск зі скиданням даних | Зупиніть стек, видаліть вміст `data/` (обережно: видаляє нотатки/задачі), запустіть знову. |

### Корисні команди

```powershell
docker compose logs -f orchestrator
```

```powershell
docker compose restart orchestrator
```

```powershell
docker compose down
```

```powershell
docker compose up -d --build
```
