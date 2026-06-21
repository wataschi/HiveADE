"""Одноразовий повний прохід Memory Guardian по всіх існуючих нотатках.

Дедуплікація скілів, еталонна структура, метадані та wikilinks — те саме, що
кнопка «перевірка» у панелі Memory з режимом full.

Запуск локально:
    python scripts/memory_guardian_backfill.py

У контейнері (вручну):
    docker compose exec orchestrator python /app/scripts/memory_guardian_backfill.py

На Railway backfill запускається автоматично після кожного рестарту
(фоново через orchestrator lifespan; MEMORY_GUARDIAN_BACKFILL_ON_START=false щоб вимкнути).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.config import settings  # noqa: E402
from app.memory import parser as mp  # noqa: E402
from app.memory.guardian import guardian_report_dict, run_guardian_full_pass  # noqa: E402


def _note_count() -> int:
    mem = Path(settings.memory_dir)
    if not mem.is_dir():
        return 0
    return sum(1 for p in mem.glob("*.md") if p.stem != mp.INDEX_NOTE)


def main() -> int:
    total = _note_count()
    print(f"Memory guardian backfill @ {settings.memory_dir}")
    print(f"Нотаток для перевірки (без index): {total}")

    report = run_guardian_full_pass()
    data = guardian_report_dict(report)

    parts: list[str] = []
    if data["scanned"]:
        parts.append(f"перевірено {data['scanned']}")
    if data["repaired"]:
        parts.append(f"виправлено {data['repaired']}")
    if data["merged"]:
        parts.append(f"обʼєднано {data['merged']}")
    if data["links_added"]:
        parts.append(f"звʼязків +{data['links_added']}")

    if parts:
        print(f"Готово: {', '.join(parts)}.")
    else:
        print("Готово — змін не потрібно.")

    if data["errors"]:
        print(f"Помилок: {len(data['errors'])}")
        for err in data["errors"]:
            print(f"  - {err}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
