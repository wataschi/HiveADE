# Skill: Synthesis

Побудова цілісного narrative та явних claims із **верифікованих** доказів. Виконується роллю **Reviewer**. Стадія `synthesis`.

## Вхід (ключі ResearchPipelineContext)

- `meta.goal`
- `verification.evidence_verified[]` — **єдина** доказова база (сирі findings не подаються)
- `hypotheses.verdicts[]` — результати тестування гіпотез
- `verification.evidence_unverified[]` — лише як caveats, claims на них будувати заборонено

## Вихід

- `synthesis.narrative` — звʼязний виклад
- `synthesis.claims[]` — `{id: "c-N", text, evidence_ids: ["f-...", "h-..."]}`; **claim без evidence_ids автоматично відхиляється** механічним фільтром у Verification mode=claims
- `synthesis.open_questions[]` — що лишилося без відповіді

## Споживачі виходу

- Verification mode=claims (`synthesis.claims` — перевірка ПІСЛЯ синтезу, не до)
- Iterative Deepening (`synthesis.open_questions`)
- Final Report (`synthesis.narrative`)

## Правила

- Кожен claim спирається тільки на `evidence_verified` / verdicts.
- Unverified-докази згадуються лише як застереження.
