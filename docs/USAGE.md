# HiveSpan — як працювати



## Архітектура



```mermaid

flowchart LR

  Browser[Browser :8080]

  UI[Svelte UI]

  Orch[Orchestrator]

  LLM[External LLM]

  MCP[MCP Memory Kanban Workspace Exec]

  Sandbox[SandboxRunner]

  DB[(SQLite hiveade.db)]



  Browser --> UI --> Orch

  Orch --> LLM

  Orch --> MCP

  Orch --> Sandbox

  Orch --> DB

  MCP --> Data[(workspace memory kanban)]

```



## Робочий цикл



### A. Чат-оператор (Agent panel, роль **Operator**)

1. Оберіть роль **Operator** — повний доступ до всіх інструментів
2. Приклади запитів:
   - «Знайди в інтернеті як … і напиши скрипт»
   - «Створи задачу на kanban і запусти pipeline»
   - «Запусти kanban задачу #5»
   - «Виконай `python scripts/hello.py` і покажи результат»
3. HITL: схваліть `write_file`, `run_command`, `delete_file` у UI
4. Pipeline у фоні: `get_pipeline_status` або індикатор у панелі Agent

#### Interactive mode (перемикач «Глибоке дослідження» вимкнено)

- **FAST** — пошук, нотатки, простий FS (`web_search`, `read_file`, memory)
- **ANALYTICAL** — код, debug, web apps (thinking увімкнено, `patch_file`, `render_web_app`)
- **`read_file_range` / `patch_file`** — великі файли та точкові правки без повного `write_file`
- **`render_web_app`** — single-file HTML у `/api/sandbox/artifact/{id}` (кнопка ▶ у чаті)
- Паралельні tool calls у одному turn (незалежні read/search)
- Operator **без** `fetch_url_js` — лише `web_search` + `fetch_url`; JS-рендеринг у deep research

#### vLLM / Qwen3.6 (рекомендовано для tool-calling)

```bash
vllm serve <model> \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder
```

Опційно MTP (speculative decoding): `--speculative-config '{"model":"...", "num_speculative_tokens":5}'`

LM Studio: увімкніть tool calling для Qwen3; `MAX_TOKENS_PER_TURN=16384` для analytical reasoning.

#### Deep research — фінальний звіт

Після DAG-циклу Writer формує **розгорнутий Markdown** (не короткий summary):

- Розділи: TL;DR, методологія, висновки, знахідки по вузлах, таблиці порівняння, рекомендації, обмеження, джерела
- Мінімум 3 Markdown-таблиці; мова — мова мети дослідження
- Звіт також зберігається в Memory як `research-{pipeline}-report.md`

Налаштування (`.env`):

```env
RESEARCH_FINAL_REPORT_MIN_CHARS=8000      # мін. розмір; якщо менше — auto-expand
RESEARCH_FINAL_REPORT_MAX_TOKENS=16384    # ліміт генерації фінального звіту
MAX_TOKENS_PER_TURN=16384                 # має бути достатнім для довгого Markdown
```

### B. Ручний чат (Scout / Researcher / Analyst / Reviewer)



1. Оберіть роль:

   - **Scout** — сформує коректний запит, поставить уточнюючі питання і за згодою запустить pipeline (працює лише в чаті, не з kanban)

   - **Researcher** — збере інформацію з memory, kanban, workspace, терміналу та інтернету (може писати й запускати допоміжні скрипти)

   - **Analyst** — проаналізує зібрані дані, структурує та зробить висновки; дозбере дані сам, якщо Researcher не зміг

   - **Reviewer** — перевірить звіт і сформує фінальну подачу

2. Пишіть запити — сесія зберігається (`session_id`)

3. При HITL натисніть «Схвалити» — агент продовжить автоматично



### C. Автономний pipeline



1. Kanban: створіть задачу, запамʼятайте `#id`

2. Agent → введіть goal + task id → **Run pipeline**

3. Researcher → Analyst → Reviewer без ручної зміни ролі

4. HITL у pipeline: approve через ту саму панель



### D. Editor + Terminal



Людина може паралельно редагувати `data/workspace/` і shell у контейнері.



## API



| Endpoint | Опис |

|----------|------|

| `POST /api/agents/chat` | Чат з tools + session |

| `POST /api/agents/sessions` | Нова сесія |

| `GET /api/agents/sessions/{id}/stream` | SSE events |

| `POST /api/pipeline/start` | Автономний pipeline |

| `GET /api/layout` | Збережені layout (Phase 4) |



## HITL triggers



- `write_file`, `delete_file`, `run_command`, `run_tests`, `git_push`, `git_merge`

- `update_task_status` з `column=done`

- Префікси: `delete_`, `deploy_`, `rm_`, …



## Sandbox



- `SANDBOX_MODE=process` — allowlist + timeout (dev)

- `SANDBOX_MODE=docker` — ephemeral container, `--network=none`



Зберіть образ: `docker build -t hiveade-sandbox:latest docker/sandbox`



## Тести



```powershell

docker compose exec orchestrator python /app/scripts/smoke_test.py

docker compose exec orchestrator python /app/scripts/pipeline_e2e_test.py

# Повний pipeline з LLM:

docker compose exec -e RUN_PIPELINE_E2E_LLM=1 orchestrator python /app/scripts/pipeline_e2e_test.py

```



## Troubleshooting



- **Порожня відповідь** — reasoning-модель; збільште `MAX_TOKENS_PER_TURN` або задайте `LLM_MODEL_FAST` для Scout

- **HITL loop** — після approve не пишіть нове повідомлення; система retry сама

- **Worktree** — `data/worktrees/hive-{role}-{task_id}`

