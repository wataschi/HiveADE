# Skill: Information Retrieval

Збір даних з усіх джерел (memory, kanban, workspace, термінал, web). Виконується роллю **Researcher**. Стадія `information_retrieval` у research-pipeline.

## Вхід (ключі ResearchPipelineContext)

- `meta.goal` — мета дослідження
- `plan.queries`, `plan.subtopics` — план від Planning (iteration 1)
- `deepening.prioritized_gaps`, `deepening.new_queries` — пріоритети від Iterative Deepening (iteration 2+; якщо задані — фокус ТІЛЬКИ на них)

## Вихід

- `retrieval.documents[]` — `{id: "doc-N", source: "web|memory|workspace|terminal", url, date, content, iteration}`; документи накопичуються між ітераціями (append, id не перевикористовуються)
- `retrieval.gaps[]` — що знайти не вдалося (вхід для Iterative Deepening)

## Споживачі виходу

- Deep Analysis (`retrieval.documents`)
- Verification mode=evidence (`retrieval.documents` — першоджерела для перевірки)
- Iterative Deepening (`retrieval.gaps`)

## Правила

- **Web-пошук обовʼязковий** для кожного фактичного підпитання (`web_search` + `fetch_url`): знання моделі можуть бути застарілими, звіт має відображати поточний стан. Пропускати web можна лише для суто локальних питань (workspace/memory).
- У промпт стадії подається поточна дата; для кожного web-документа фіксується дата публікації/оновлення (`date`) — Verification позначає застарілі факти як unverified.
- Жодних висновків — лише зібрані дані з джерелами.
- Кожен document має реальне джерело (url для web, шлях для workspace, note_id для memory).
