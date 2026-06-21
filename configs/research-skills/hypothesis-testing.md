# Skill: Hypothesis Testing

Формулювання та перевірка гіпотез на доказах. Виконується роллю **Analyst**. Стадія `hypothesis_testing`.

## Вхід (ключі ResearchPipelineContext)

- `meta.goal`
- `analysis.patterns[]` — основа для гіпотез
- `analysis.findings[]` — докази для тестування

## Вихід

- `hypotheses.hypotheses[]` — `{id: "h-N", text}`
- `hypotheses.verdicts[]` — `{id: "h-N", verdict: "supported|refuted|inconclusive", confidence: 0..1, evidence_ids: ["f-..."]}`

## Споживачі виходу

- Verification mode=evidence (`hypotheses.verdicts` — перевіряються разом із findings)
- Synthesis (`hypotheses.verdicts` — частина входу)
- **Knowledge Organization** (`hypotheses.verdicts` → edges SUPPORTED_BY / REFUTED_BY) — явний звʼязок, який раніше був відсутній в orchestrator
- Convergence scoring (`hypothesis_resolution_rate` — частка supported/refuted)

## Правила

- Кожен verdict посилається на конкретні finding ids.
- Розрахунки для перевірки гіпотез — через `run_script`.
