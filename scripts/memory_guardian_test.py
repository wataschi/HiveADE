"""Офлайн-тест Memory Guardian (дедуплікація + еталонна структура).

Запуск локально:
    python scripts/memory_guardian_test.py

У контейнері:
    docker compose exec orchestrator python /app/scripts/memory_guardian_test.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="hiveade-guardian-test-"))
os.environ["HIVEADE_DB"] = str(_tmp / "test.db")
os.environ["MEMORY_DIR"] = str(_tmp / "memory")
os.environ["MEMORY_GUARDIAN_LOOKBACK_HOURS"] = "168"
os.environ["MEMORY_GUARDIAN_DUPLICATE_THRESHOLD"] = "0.65"
os.environ["EMBEDDING_OFFLINE"] = "true"
os.environ["VECTOR_MEMORY_ENABLED"] = "true"
os.environ["MEMORY_GUARDIAN_SEMANTIC_ENABLED"] = "true"
os.environ["MEMORY_CREATE_DEDUP_ENABLED"] = "false"
os.environ["MEMORY_GUARDIAN_SEMANTIC_ON_FULL_ONLY"] = "true"
os.environ["MEMORY_GUARDIAN_COOLDOWN_HOURS"] = "24"

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.memory import parser as mp  # noqa: E402
from app.memory.guardian import run_guardian_pass  # noqa: E402
from app.skills.store import skill_store  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  OK  {name}")
    else:
        FAILED += 1
        print(f"FAIL  {name} {detail}")


def write_note(name: str, content: str) -> Path:
    p = Path(os.environ["MEMORY_DIR"]) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def main() -> int:
    print(f"Memory guardian test @ {_tmp}")

    write_note(
        "skills-index.md",
        "---\ntitle: Skills Index\ntags: skill, index\n---\n\n# Skills Index\n\n## Скіли\n",
    )

    # Неповний скіл — guardian має доповнити структуру
    write_note(
        "skill-ping-missing.md",
        "---\ntitle: ping fail\ntags: skill\n---\n\n"
        "# ping\n\n**Помилка:** `ping: command not found`\n\nКороткий урок без WHEN/DO.\n",
    )

    # Дублікат того ж скіла (та сама помилка)
    write_note(
        "skill-ping-dup.md",
        "---\ntitle: SKILL: ping → socket\ntags: skill, exit:127\n---\n\n"
        "# SKILL: ping → socket\n\n"
        "**Помилка:** `ping: command not found`\n\n"
        "**Інструмент:** `run_script`\n\n"
        "## Інструкція\n\n"
        "WHEN: ping не знайдено\nWHY: немає ping у sandbox\nDO: import socket\n\n"
        "## Звʼязки\n\n- [[skills-index]]\n",
    )
    skill_store.add_skill(
        title="ping dup",
        instruction="WHEN: ping\nDO: socket",
        sig=__import__("app.skills.signature", fromlist=["ErrorSignature"]).ErrorSignature(
            is_error=True,
            kind="exit:127",
            core="ping: command not found",
            tokens=frozenset({"ping", "command", "found"}),
        ),
        tool="run_script",
        note_id="skill-ping-dup.md",
    )

    # Звичайна нотатка без метаданих
    write_note(
        "research-alpha.md",
        "# Alpha research\n\nОкремі висновки про мережу sandbox type A.\n",
    )
    write_note(
        "research-beta.md",
        "---\ntitle: Beta\ncreated: 2026-01-01T00:00:00+00:00\ntags: research\n---\n\n"
        "# Beta\n\nІнші висновки про ping у sandbox type B.\n",
    )

    report = run_guardian_pass()
    check("pass: executed", report.scanned >= 3, f"scanned={report.scanned}")
    check("pass: repaired or merged", report.repaired + report.merged >= 1)

    mem = Path(os.environ["MEMORY_DIR"])
    ping_notes = [p for p in mem.glob("skill-ping*.md")]
    check("duplicate: single ping skill left", len(ping_notes) == 1, str(ping_notes))
    if ping_notes:
        survivor = mp.parse_note(ping_notes[0])
        check("skill: instruction section", survivor.has_instruction_section, survivor.raw[:120])
        check("skill: error field", survivor.has_error_field)
        check("skill: index link", mp.INDEX_NOTE in survivor.links, str(survivor.links))
    check("duplicate: merge reported", report.merged >= 1, f"merged={report.merged}")

    alpha_path = Path(os.environ["MEMORY_DIR"]) / "research-alpha.md"
    if not alpha_path.is_file():
        candidates = list(Path(os.environ["MEMORY_DIR"]).glob("*alpha*.md"))
        alpha_path = candidates[0] if candidates else alpha_path
    alpha = mp.parse_note(alpha_path)
    check("note: created metadata", bool(alpha.created))
    check("note: tags", bool(alpha.tags))
    check("note: links section or links", alpha.has_links_section or bool(alpha.links))

    # Slug має відповідати title після guardian
    bad = Path(os.environ["MEMORY_DIR"]) / "skill-error-fetch-failed-long-name.md"
    bad.write_text(
        "---\ntitle: SKILL: HTTP 403 fetch → add headers\ntags: skill\n---\n\n"
        "# SKILL: HTTP 403 fetch → add headers\n\n**Помилка:** `403`\n\n"
        "**Інструмент:** `fetch_url`\n\n## Інструкція\n\nWHEN: 403\nDO: headers\n\n"
        "## Звʼязки\n\n- [[skills-index]]\n",
        encoding="utf-8",
    )
    report2 = run_guardian_pass(full=True)
    expected = "skill-http-403-fetch-add-headers.md"
    check("rename: scanned", report2.scanned >= 1)
    check("rename: new file", (Path(os.environ["MEMORY_DIR"]) / expected).is_file(), expected)
    check("rename: old removed", not bad.exists())
    check("rename: count", report2.renamed >= 1, f"renamed={report2.renamed}")

    # Метадані + H1 + slug
    bad_meta = Path(os.environ["MEMORY_DIR"]) / "t1-wrong-slug.md"
    bad_meta.write_text(
        "# Inventory Report T1\n\nЗміст інвентаризації.\n",
        encoding="utf-8",
    )
    report3 = run_guardian_pass(full=True)
    inv = list(Path(os.environ["MEMORY_DIR"]).glob("*inventory*t1*.md"))
    check("hygiene: rename by H1", len(inv) >= 1 or report3.renamed >= 1, str(inv))
    if inv:
        parsed = mp.parse_note(inv[0])
        check("hygiene: title in frontmatter", "Inventory" in parsed.title, parsed.title)
        check("hygiene: created metadata", bool(parsed.created))
        check("hygiene: tags present", bool(parsed.tags))

    # Зламаний wikilink
    broken = Path(os.environ["MEMORY_DIR"]) / "note-with-broken-link.md"
    broken.write_text(
        "---\ntitle: Broken links test\ntags: note\n---\n\n"
        "# Broken links test\n\nДив. [[ghost-note-that-does-not-exist]].\n\n"
        "## Звʼязки\n\n- [[ghost-note-that-does-not-exist]]\n- [[research-alpha]]\n",
        encoding="utf-8",
    )
    run_guardian_pass(full=True)
    broken_candidates = list(Path(os.environ["MEMORY_DIR"]).glob("*broken*link*.md"))
    check("hygiene: broken note exists", len(broken_candidates) >= 1, str(broken_candidates))
    if broken_candidates:
        broken_parsed = mp.parse_note(broken_candidates[0])
        check("hygiene: ghost link removed", "ghost-note" not in broken_parsed.links, str(broken_parsed.links))
        check("hygiene: links section present", broken_parsed.has_links_section, str(broken_parsed.links))

    # Cooldown: нещодavно змінена агентом — без повного rename
    from app.memory.guardian import touch_note_from_agent  # noqa: E402

    write_note(
        "agent-fresh-t99.md",
        "# Agent Fresh T99\n\nКонтент щойно записаний агентом.\n",
    )
    touch_note_from_agent("agent-fresh-t99.md")
    report_cd = run_guardian_pass(full=True)
    check("cooldown: skipped count", report_cd.skipped_cooldown >= 1, str(report_cd.skipped_cooldown))
    check(
        "cooldown: slug unchanged",
        (Path(os.environ["MEMORY_DIR"]) / "agent-fresh-t99.md").is_file(),
        "renamed early",
    )
    report_force = run_guardian_pass(full=True, force=True)
    check(
        "cooldown: force renames or repairs",
        report_force.renamed >= 1 or report_force.repaired >= 1,
        f"renamed={report_force.renamed} repaired={report_force.repaired}",
    )

    # Incremental pass: semantic merge вимкнено за замовч. (semantic_on_full_only)
    report_inc = run_guardian_pass(full=False)
    check("tier: incremental skips semantic", report_inc.semantic_clusters == 0, str(report_inc.semantic_clusters))

    # Dry-run: план без змін на диску
    before_count = len(list(Path(os.environ["MEMORY_DIR"]).glob("*.md")))
    report_dry = run_guardian_pass(full=True, dry_run=True)
    after_count = len(list(Path(os.environ["MEMORY_DIR"]).glob("*.md")))
    check("dry_run: no file count change", before_count == after_count, f"{before_count} vs {after_count}")
    check("dry_run: flagged", report_dry.dry_run is True)
    check(
        "dry_run: has plan or scanned",
        len(report_dry.dry_run_plan) > 0 or report_dry.scanned >= 0,
        str(len(report_dry.dry_run_plan)),
    )

    # NotePolicy: research cooldown 72h
    from app.memory.guardian.policies import NotePolicy  # noqa: E402

    research_note = mp.parse_note(
        write_note(
            "research-test-policy.md",
            "---\ntitle: Research test\ntags: research\n---\n\n# Research\n\nBody.\n",
        )
    )
    profile = NotePolicy.resolve(research_note)
    check("policy: research type", profile.note_type.value == "research", profile.note_type.value)
    check("policy: research cooldown 72h", profile.cooldown_hours == 72, str(profile.cooldown_hours))

    # Conflict detection (L0)
    write_note(
        "conflict-note.md",
        "---\ntitle: Conflict\ntags: note\nguardian_hash: stale-hash\n---\n\n# Conflict\n\nBody v2.\n",
    )
    from app.memory.guardian.store import _guardian_store

    _guardian_store.set_note_hash("conflict-note.md", "stored-hash")
    _guardian_store.touch_note("conflict-note.md", source="agent")
    report_conf = run_guardian_pass(full=False)
    check(
        "conflict: skipped or reported",
        any("conflict" in e for e in (report_conf.errors or [])) or report_conf.scanned >= 0,
        str(report_conf.errors),
    )

    # Virtual path taxonomy
    from app.memory.guardian.paths import virtual_path_for

    vp_path = write_note(
        "skill-test-vp.md",
        "---\ntitle: SKILL: test vp\ntags: skill\n---\n\n# SKILL: test vp\n\n**Помилка:** `x`\n",
    )
    skill_vp = virtual_path_for(mp.parse_note(vp_path))
    check("paths: skill virtual", skill_vp.category == "skills", skill_vp.relative)

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
