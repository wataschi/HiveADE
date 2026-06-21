# Skill: Data Visualization

**Cross-cutting сервіс, не стадія pipeline** (код `convergence.py: build_viz`, без LLM). Раніше був ізольований (тільки фінальний звіт) — тепер бере участь в ітеративному циклі.

## Точки виклику

1. **Evaluate Convergence** (кожна ітерація) — purpose `convergence_assessment`
2. **Final Report** — purpose `final_report`

## Вхід (ключі ResearchPipelineContext)

- `knowledge.entities[]`, `knowledge.edges[]` — граф знань
- `convergence.history[]` — score/open_gaps по ітераціях

## Вихід

- `viz.knowledge_graph_mermaid` — mermaid `graph TD` (до 30 вузлів, безпечні labels)
- `viz.convergence_trend[]` — `{iteration, score, open_gaps}` — видно, чи дослідження реально збігається

## Споживачі виходу

- REST `/api/pipeline/{id}/status` → поле `viz` (рендер в UI)
- Tool `get_pipeline_status` → агенти бачать прогрес конвергенції
