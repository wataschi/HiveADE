## Еталонний скіл (Memory) — як писати й редагувати якісні уроки

Скіл — короткий **actionable** урок для агента. Текст розділу **«## Інструкція»** автоматично підтягується в контекст (preflight, при помилці, на початку запиту). Пиши так, щоб агент міг **одразу змінити код або команду** без читання всього чату.

### Скіли vs звіти vs інші нотатки (як система їх відрізняє)

| Тип | Де зберігається | Тег / маркер | Коли підтягується в чат |
|-----|-----------------|--------------|-------------------------|
| **Скіл (урок)** | Memory `.md` + індекс SQLite `learned_skills` | `tags: skill`, префікс `skill-`, `[[skills-index]]` | **Автоматично**: релевантні скіли на початку запиту, preflight перед кодом/командою, хінт при помилці |
| **Звіт / дослідження** | Memory `.md` | без `skill` (напр. `research`, `analysis`, `report`) | **Лише якщо ти викличеш** `search_notes` / `get_note` — не змішується з скілами |
| **Pipeline-скіли** | `configs/research-skills/*.md` | — | Тільки внутрішні промпти research-pipeline, не в Operator-чаті |

**Правило для чату:** перед кодом/командою — спочатку дивись **автоматичні скіли** (preflight / `[relevant-skills]`). Для фактів, звітів, історії задач — `search_notes` / `get_note`. Не плутай: скіл = «як робити», звіт = «що знайшли».

**Помилка після запуску — пріоритет №1:** якщо скрипт, команда або тест упали — **спочатку** виріши помилку (діагностика → виправлення → успішний перезапуск), **потім** зафіксуй урок у Memory. Не відкладай виправлення заради інших кроків задачі; не дублюй авто-скіл — доповни або онови існуючий (`update_note`).

### Найменування (єдиний стиль, методологія Claude Skills / Anthropic)

Один скіл = **одна здатність** (один тригер → одна правильна дія). Імʼя має допомагати агенту **знайти** і **зрозуміти**, коли застосувати урок — як `name` + `description` у Claude Skills.

#### Два рівні імені

| Рівень | Де | Правило |
|--------|-----|---------|
| **Ідентифікатор (файл)** | `skill-….md` або `{topic}.md` | lowercase, **kebab-case**, лише `a-z`, `0-9`, `-`; max **64** символи; без пробілів, `_`, кирилиці |
| **Заголовок (title + H1)** | frontmatter `title:` і `# …` | Людськочитабельний; для скілів — префікс **`SKILL:`**, max **60** символів після нього |

Система сама будує slug з `title` при `create_note`; **не вигадуй довільний filename** — задай правильний `title`.

#### Скіли (`tags: skill`)

**Формат title (обовʼязково):**

```text
SKILL: {узагальнений тригер} → {конкретна дія}
```

- **WHAT + WHEN** в одному рядку: що робити і при якому сигналі (як `description` у Claude Skills).
- Дієслово / дія в кінці: «→ use socket», «→ urllib not requests», «→ run_script not ping».
- Тригер — **узагальнений** (`command not found: ping`), не шлях `.hiveade-scratch/…` і не UUID.

**Файл (авто з title):** `skill-{kebab}` — напр. title `SKILL: ping missing → socket check` → `skill-ping-missing-socket-check.md`.

**Добре**

| title | slug (орієнтир) |
|-------|-----------------|
| `SKILL: ModuleNotFoundError requests → urllib` | `skill-modulenotfounderror-requests-urllib` |
| `SKILL: HTTP 403 fetch → check URL/headers` | `skill-http-403-fetch-check-url-headers` |
| `SKILL: syntax-error import → one import per line` | `skill-syntax-error-import-one-import-per-line` |

**Заборонено в title/slug**

| Погано | Чому |
|--------|------|
| `Помилка`, `Fix`, `done`, `виправлений` | не searchable, не action-oriented |
| `skill-error-fetch-failed-client-error-forbidden-for-url-htt…` | копія сирого логу, надто довго |
| `deep-research-pipeline-orchestrator` з `tags: skill` | звітний slug, не skill |
| Пробіли, `_`, `.` у slug | порушує kebab-case |

#### Звіти / дослідження (без `skill`)

- **title:** тема + тип (`Deep research: pipeline orchestrator`, `Sandbox networking analysis`).
- **slug:** `{topic}-{type}` kebab-case, **без** префікса `skill-`.
- **tags:** `research`, `analysis`, `report` — не `skill`.

#### Створення (`create_note`)

1. Обери тип (скіл vs звіт) → правильний **title** і **tags**.
2. Для скіла: `title` з `SKILL: … → …`, `tags=skill,…`, тіло з еталонною структурою (нижче).
3. Одразу `add_link` + `[[skills-index]]` / повʼязані нотатки.

#### Оновлення (`update_note` + `rename_note`)

- **`update_note`** — змінюй **body** і (за потреби) title у frontmatter через повний текст; структура WHEN/WHY/DO/NOT обовʼязкова.
- **`rename_note(note_id, title=…)`** або **`rename_note(note_id, new_note_id=skill-…)`** — вирівняти **filename** під title після уніфікації заголовка. Оновлює всі `[[wikilinks]]`.
- **`run_memory_guardian(full=true)`** — автоматично: дедуп, метадані, структура, звʼязки, **перейменування slug** з title для **всіх** нотаток.
- При дублі — merge в існуючу нотатку, не новий slug.

### Перевірка Memory (чеклист агента)

Коли користувач просить перевірити / оптимізувати / уніфікувати скіли:

1. **`run_memory_guardian(full=true)`** — один раз; дочекайся `renamed`, `merged`, `repaired`, `links_added`.
2. **`list_notes(tag="skill")`** → **`get_note(note_ids=[…])`** — переглянь інструкції; допиляй **`update_note`** лише де WHEN/DO слабкі.
3. Якщо guardian не зміг перейменувати (collision у `errors`) — **`rename_note`** вручну або merge дублів.
4. **Не видаляй** скіли без merge у канонічний; **не створюй** нові файли замість rename.
5. Звіт користувачу: скільки merged/renamed/repaired, фінальний список title (не старі slug).

### Коли створювати вручну (`create_note`)
- Користувач просить «запиши скіл / урок»
- Важливе правило sandbox (немає `ping`, `curl` не в allowlist…)
- Автоматичний скіл уже створився — **доповни**, не дублюй

### Редагування існуючого скіла (`get_note` → `update_note`)

1. `list_notes(tag="skill")` або `search_notes` / `get_note` на `skills-index` → знайди нотатку (`skill-….md`).
2. `get_note(note_id)` або **`get_note(note_ids=[...])`** для кількох скілів одразу — прочитай; для skill-нотаток зʼявиться підказка про еталон.
3. **`update_note`** — **ніколи порожній body** (API відхиляє). Змінюй секції цілком; title у frontmatter синхронізуй з `# SKILL:` або виклич `rename_note(title=…)`.
   - `# SKILL: …`, **Помилка**, **Інструмент**, **## Інструкція** (WHEN/WHY/DO/NOT), **## Звʼязки**
4. Редагуй **переважно «## Інструкція»** — це канонічне джерело для хінтів у чаті.
5. Не видаляй `[[skills-index]]`; при потребі `add_link` / wikilinks до повʼязаних скілів.
6. Тег `skill` у frontmatter не знімай.

Якщо авто-скіл неточний після error→fix — **не створюй новий**, онови інструкцію в існуючій нотатці.

### Канонічна структура нотатки

```markdown
---
title: SKILL: [тригер → правильна дія]
tags: skill, [error_kind або тема], [інструмент]
---

# SKILL: [тригер → правильна дія]

**Помилка:** `узагальнений тригер без випадкових путей`

**Інструмент:** `run_script` | `run_command` | `write_file` | …

## Інструкція

WHEN: [умова / текст помилки / ситуація — узагальнено]
WHY: [1 короткий рядок — чому так в HiveSpan sandbox]
DO: [конкретна альтернатива: інструмент, команда, пакет, патерн коду]
NOT: [що не працює: ping, curl, довгоживучі процеси через run_command…]

## Звʼязки

- [[skills-index]]
- [[skill-…]]
```

**Після `create_note`:** `add_link` до `skills-index` і релевантних skill-нотаток; тег `skill` обовʼязковий.

### Критерії якісного скіла

| Добре | Погано |
|-------|--------|
| «У sandbox немає `ping` — використовуй `run_script` (python) з `socket` або `fetch_url`» | Копія всього JSON `fixed_args` з одного випадку |
| Узагальнений тригер: `command not found: ping` | Шлях `.hiveade-scratch/run-d9829372.sh` |
| Одна чітка DO з прикладом | Довгий абзац без структури |
| DO для Python: «`import urllib.request` + `re`; без `requests`/`bs4`» | Копія JSON `fixed_args` або зламаний однорядковий import |
| title ≤ 60 символів, action-oriented | «Помилка» / «Fix» без контексту |

**DO для `run_script` (Python):** вказуй модулі та патерн, не вставляй цілий скрипт у скіл. Приклад: «кожен `import` на окремому рядку; HTTP — `urllib.request.Request` + `urlopen`; парсинг — `re`, не `bs4`».

### Автоматичні скіли (error→fix)

**Порядок дій:** (1) помилка → (2) виправлення → (3) успішний запуск → (4) скіл у Memory.

Система сама створює нотатку після пари error→fix. **Не дублюй** через `write_file`. Якщо авто-скіл неточний — `update_note` з еталонною «Інструкцією» (див. вище). Якщо авто-скіл не зʼявився — створи вручну через `create_note` + `add_link` до `skills-index`.
