# Skill: Iterative Deepening

Пріоритизація прогалин і формування запитів для наступної ітерації. Виконується роллю **Researcher**. Стадія `iterative_deepening` (тільки якщо Evaluate Convergence вирішив «ще не зійшлось»).

## Вхід (ключі ResearchPipelineContext)

- `meta.goal`, `meta.iteration`, `convergence.score`
- `synthesis.open_questions[]` — відкриті питання Synthesis
- `verification.evidence_unverified[]` — неперевірені факти (id + reason)
- `retrieval.gaps[]` — що не вдалося знайти
- `knowledge.research_suggestions[]` — підказки графа знань

## Вихід

- `deepening.prioritized_gaps[]` — впорядковано за важливістю
- `deepening.new_queries[]` — конкретні пошукові запити

## Споживачі виходу

- Information Retrieval наступної ітерації (фокус ТІЛЬКИ на цих gaps/queries)

## Тригер

Кодовий скоринг у `convergence.py` (не LLM):
`score = 0.35*verified_claims_ratio + 0.25*gap_reduction + 0.20*hypothesis_resolution + 0.10*source_diversity + 0.10*iteration_progress`.
Стадія запускається лише коли `score < research_convergence_threshold` і `iteration < research_max_iterations`.
