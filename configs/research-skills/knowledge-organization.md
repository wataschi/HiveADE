# Skill: Knowledge Organization

Побудова/розширення графа знань. Виконується роллю **Reviewer**. Стадія `knowledge_organization`.

## Вхід — повний bundle (раніше отримував лише частину)

- `analysis.findings[]`, `analysis.patterns[]`
- `hypotheses.verdicts[]` — **новий звʼязок**: verdicts і confidence потрапляють у граф
- `verification.claims_verified[]`, `verification.claims_rejected[]` (id + reject_reason)
- `verification.status_map` — **новий звʼязок**: статус верифікації кожного факту
- `analysis.graph_seed` — заготовка графа від Deep Analysis

## Вихід

- `knowledge.entities[]` — `{id: "e-N", label, type: "concept|fact|claim|hypothesis"}`
- `knowledge.edges[]` — `{from, to, type: "RELATES_TO|SUPPORTED_BY|REFUTED_BY"}`
- `knowledge.research_suggestions[]` — напрямки подальшого дослідження (через suggest_connections-логіку)

## Споживачі виходу

- **Iterative Deepening** (`knowledge.research_suggestions`) — явний вихід замість «магічного» звʼязку
- Data Visualization (`knowledge.entities`, `knowledge.edges` → mermaid-граф)

## Правила

- Iteration 2+: **merge** графа за id/парами (код `merge_knowledge`), не rebuild.
- Hypothesis verdicts → обовʼязкові edges SUPPORTED_BY / REFUTED_BY.
