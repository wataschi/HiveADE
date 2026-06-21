# Skill: Deep Analysis

Витяг фактів, патернів та аномалій із зібраних документів. Виконується роллю **Analyst**. Стадія `deep_analysis`.

## Вхід (ключі ResearchPipelineContext)

- `meta.goal`
- `retrieval.documents[]` — документи від Information Retrieval
- `analysis.findings[]` — findings попередніх ітерацій (iteration 2+; не повторювати, лише розширювати)

## Вихід

- `analysis.findings[]` — `{id: "f-N", text, evidence_ids: ["doc-..."]}`; **кожен finding зобовʼязаний посилатися на documents**
- `analysis.patterns[]` — `{id: "p-N", text, finding_ids}`
- `analysis.anomalies[]` — аномалії/суперечності
- `analysis.graph_seed` — `{entities[], edges[]}` — заготовка для Knowledge Organization

## Споживачі виходу

- Hypothesis Testing (`analysis.patterns`, `analysis.findings`)
- Verification mode=evidence (`analysis.findings`)
- Knowledge Organization (`analysis.findings`, `analysis.patterns`, `analysis.graph_seed`)
- Iterative Deepening (`analysis.anomalies` — опосередковано через verification)

## Правила

- Обчислення — лише через `run_script`, не «в голові».
- Finding без `evidence_ids` — невалідний.
