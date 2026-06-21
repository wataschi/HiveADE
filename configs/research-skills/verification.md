# Skill: Verification (двофазна)

Один скіл із **двома режимами**, що викликається двічі за ітерацію. Це усуває колишній paradox «Verification на Stage 4 приймає Synthesis claims»: сирі докази перевіряються ДО Synthesis, синтезовані claims — ПІСЛЯ.

## Режим `evidence` (стадія `verification_evidence`, роль Analyst)

Виконується **після Hypothesis Testing, перед Synthesis**.

### Вхід

- `analysis.findings[]`, `hypotheses.verdicts[]` — що перевіряємо
- `retrieval.documents[]` — першоджерела для звірки

### Вихід

- `verification.evidence_verified[]` — підтверджені факти (єдине джерело для Synthesis)
- `verification.evidence_unverified[]` — `{id, reason: "contradiction|weak source|no source|not assessed"}`
- `verification.status_map` — `item_id → verified|unverified`

### Оптимізація iteration 2+

Перевіряються лише items, відсутні у `status_map` (нові документи/факти).

## Режим `claims` (стадія `verification_claims`, роль Reviewer)

Виконується **після Synthesis, перед Knowledge Organization**.

### Вхід

- `synthesis.claims[]` — синтезовані твердження
- `verification.evidence_verified[]` — база для перевірки

### Механічний фільтр (код, не LLM)

Claim без `evidence_ids` або з посиланнями лише на невідомі факти → одразу `claims_rejected` (`enforce_claim_evidence` у context.py).

### Вихід

- `verification.claims_verified[]` — claims, що справді випливають із доказів
- `verification.claims_rejected[]` — `{..., reject_reason}` (overreach, no evidence)
- `verification.status_map` — доповнюється `claim_id → verified|rejected`

## Споживачі виходу

- Synthesis ← `evidence_verified` (режим evidence)
- Knowledge Organization ← `claims_verified`, `claims_rejected`, `status_map`
- Final Report ← `claims_verified` (тільки верифіковане подається як факт)
- Iterative Deepening ← `evidence_unverified`
- Convergence scoring ← `verified_claims_ratio`
