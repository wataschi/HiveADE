"""Офлайн-тест системи самонавчання на помилках (learned skills).

Запуск у контейнері:
    docker compose exec orchestrator python /app/scripts/skills_test.py

Перевіряє повний цикл без LLM:
  сигнатура помилки → фіксація error→fix → скіл + memory-нотатка зі
  звʼязками → матчинг схожої помилки → інʼєкція хінта (з тексту нотатки) →
  редагування/видалення нотатки → авто веб-пошук після N повторів.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

# Тимчасові БД і memory-каталог до імпорту app-модулів (singleton-сховища)
_tmp = Path(tempfile.mkdtemp(prefix="hiveade-skills-test-"))
os.environ["HIVEADE_DB"] = str(_tmp / "test.db")
os.environ["MEMORY_DIR"] = str(_tmp / "memory")
os.environ["SKILLS_ENABLED"] = "true"
os.environ["SKILLS_WEB_SEARCH_AFTER"] = "5"

sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "orchestrator"))

from app.skills import learner, notes  # noqa: E402
from app.skills.learner import SkillTracker, _fallback_skill  # noqa: E402
from app.skills.signature import analyze_tool_result  # noqa: E402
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


def sandbox_result(exit_code: int, stderr: str = "", stdout: str = "") -> str:
    return json.dumps(
        {"exit_code": exit_code, "stdout": stdout, "stderr": stderr, "command": ["python"]}
    )


FAIL_RESULT = sandbox_result(
    1,
    stderr=(
        "Traceback (most recent call last):\n"
        '  File "/workspace/.hiveade-scratch/run-ab12cd34.py", line 3, in <module>\n'
        "    import bs4\n"
        "ModuleNotFoundError: No module named 'bs4'\n"
    ),
)
SIMILAR_FAIL_RESULT = sandbox_result(
    1,
    stderr=(
        "Traceback (most recent call last):\n"
        '  File "/workspace/.hiveade-scratch/run-99ff00aa.py", line 17, in <module>\n'
        "    from bs4 import BeautifulSoup\n"
        "ModuleNotFoundError: No module named 'bs4'\n"
    ),
)
OTHER_FAIL_RESULT = sandbox_result(
    1,
    stderr=(
        "Traceback (most recent call last):\n"
        '  File "/workspace/.hiveade-scratch/run-11aa22bb.py", line 5, in <module>\n'
        "ModuleNotFoundError: No module named 'lxml'\n"
    ),
)
OK_RESULT = sandbox_result(0, stdout="<html>...DOM parsed...</html>")


async def learn_pair(
    session: str,
    fail_result: str,
    fix_args: dict,
    *,
    fail_tool: str = "run_script",
    fix_tool: str = "run_script",
    fix_result: str = OK_RESULT,
) -> None:
    tracker = SkillTracker(session_id=session, role="operator")
    tracker.observe(fail_tool, {"language": "python", "code": "import x"}, fail_result)
    tracker.observe(fix_tool, fix_args, fix_result)
    await tracker.finalize_async()


async def main() -> int:
    print(f"HiveSpan skills test @ {_tmp}")

    # 1. Сигнатури
    sig = analyze_tool_result("run_script", FAIL_RESULT)
    check("signature: failure detected", sig.is_error)
    check("signature: kind", sig.kind == "ModuleNotFoundError", f"kind={sig.kind!r}")
    check("signature: paths normalized", "run-ab12cd34" not in sig.core, sig.core)
    check("signature: web query kept raw", "No module named 'bs4'" in sig.query, sig.query)

    ok_sig = analyze_tool_result("run_script", OK_RESULT)
    check("signature: success is not error", not ok_sig.is_error)

    policy = analyze_tool_result("run_command", sandbox_result(1, stderr="command not in allowlist: curl"))
    check("signature: policy errors ignored", not policy.is_error)

    # 2. Цикл навчання (генерація без LLM — через fallback)
    learner._generate_skill_text = _async_fallback  # type: ignore[assignment]

    await learn_pair("s1", FAIL_RESULT, {"language": "bash", "code": "pip install beautifulsoup4"})
    skills = skill_store.list_skills()
    check("store: skill learned", len(skills) == 1, f"count={len(skills)}")
    note_id = skills[0]["note_id"] if skills else ""
    check("note: created in memory", bool(note_id) and notes.note_path(note_id).exists(), note_id)
    check("note: index exists", notes.note_path(notes.INDEX_NOTE).exists())
    index_text = notes.note_path(notes.INDEX_NOTE).read_text(encoding="utf-8")
    check("note: linked from index", note_id.replace(".md", "") in index_text)
    note_text = notes.note_path(note_id).read_text(encoding="utf-8")
    check("note: tagged as skill", "tags: skill" in note_text, note_text[:120])
    check("note: links to index", f"[[{notes.INDEX_NOTE}]]" in note_text)

    # 3. Повтор схожої помилки → хінт із тексту нотатки
    tracker2 = SkillTracker(session_id="s2", role="researcher")
    out = tracker2.observe("run_script", {"language": "python", "code": "x"}, SIMILAR_FAIL_RESULT)
    check("tracker: hint injected on similar error", bool(out.hint), repr(out.hint))
    check("tracker: hint marker", out.hint is not None and "[learned-skill]" in out.hint)
    check("tracker: no web query yet", out.web_query is None)

    # 4. Редагування нотатки → хінт відображає новий текст
    body = notes._strip_frontmatter(note_text)
    edited = body.replace(
        body[body.find(notes.INSTRUCTION_HEADER) + len(notes.INSTRUCTION_HEADER):].split("##")[0],
        "\n\nЗавжди виконуй `pip install beautifulsoup4` перед імпортом bs4.\n\n",
    )
    notes.note_path(note_id).write_text(
        note_text[: note_text.find(body)] + edited, encoding="utf-8"
    )
    tracker3 = SkillTracker(session_id="s3", role="operator")
    out3 = tracker3.observe("run_script", {}, SIMILAR_FAIL_RESULT)
    check(
        "note edit: hint uses edited instruction",
        out3.hint is not None and "Завжди виконуй" in out3.hint,
        repr(out3.hint),
    )

    # 5. Другий скіл (той самий kind) → wikilink-звʼязок з першим
    await learn_pair("s4", OTHER_FAIL_RESULT, {"language": "bash", "code": "pip install lxml"})
    skills2 = skill_store.list_skills()
    check("store: second skill learned", len(skills2) == 2, f"count={len(skills2)}")
    new_note = next(s["note_id"] for s in skills2 if s["note_id"] != note_id)
    linked = notes.linked_skill_notes(new_note)
    check("note: related wikilink created", note_id in linked, f"linked={linked}")
    tracker5 = SkillTracker(session_id="s5", role="operator")
    out5 = tracker5.observe("run_script", {}, OTHER_FAIL_RESULT)
    check(
        "tracker: linked skill pulled into hint",
        out5.hint is not None and "повʼязаний скіл" in out5.hint,
        repr(out5.hint),
    )

    # 6. Видалення нотатки користувачем → скіл зникає
    notes.delete_note_file(note_id)
    tracker6 = SkillTracker(session_id="s6", role="operator")
    out6 = tracker6.observe("run_script", {}, SIMILAR_FAIL_RESULT)
    remaining_ids = {s["note_id"] for s in skill_store.list_skills()}
    check("note delete: skill removed from store", note_id not in remaining_ids)
    check(
        "note delete: no hint from deleted skill",
        out6.hint is None or "Завжди виконуй" not in out6.hint,
    )

    # 7. Міжінструментовий fix: run_script fail → fetch_url success
    PING_FAIL = sandbox_result(127, stderr="ping: command not found")
    await learn_pair(
        "s7x",
        PING_FAIL,
        {"url": "https://google.com"},
        fail_tool="run_script",
        fix_tool="fetch_url",
        fix_result="Google homepage text content",
    )
    ping_skills = [s for s in skill_store.list_skills() if "ping" in s.get("error_core", "").lower()]
    check("cross-tool: skill learned from fetch_url fix", len(ping_skills) >= 1, str(ping_skills))

    # 8. Дублікат error→fix оновлює інструкцію, не пропускає
    await learn_pair(
        "s8",
        PING_FAIL,
        {"language": "python", "code": "import socket; socket.create_connection(('google.com', 443))"},
    )
    ping_skill = next(
        (s for s in skill_store.list_skills() if "ping" in s.get("error_core", "").lower()),
        None,
    )
    check("duplicate: skill still exists", ping_skill is not None)
    if ping_skill:
        check(
            "duplicate: hit_count increased",
            ping_skill["hit_count"] >= 2,
            f"hit_count={ping_skill['hit_count']}",
        )
        note_body = notes.note_path(ping_skill["note_id"]).read_text(encoding="utf-8")
        check(
            "duplicate: note instruction updated",
            "socket" in note_body.lower() or "python" in note_body.lower(),
            note_body[:200],
        )

    # 9. Проактивний контекст і preflight перед виконанням
    tracker_pf = SkillTracker(session_id="s9a", role="operator")
    ctx = tracker_pf.proactive_context_for_user("пропінгуй топ сайти ping")
    check("proactive: context for user query", "relevant-skills" in ctx, repr(ctx[:80]))
    ping_args = {"language": "bash", "code": "ping -c 3 google.com"}
    pf1 = tracker_pf.preflight_before_exec("run_script", ping_args, "пропінгуй сайти")
    check("preflight: blocks ping script", pf1 is not None and "skill-preflight" in pf1, repr(pf1))
    pf2 = tracker_pf.preflight_before_exec("run_script", ping_args, "пропінгуй сайти")
    check("preflight: same args not blocked twice", pf2 is None)
    py_args = {
        "language": "python",
        "code": "import socket; socket.create_connection(('google.com', 443))",
    }
    pf3 = tracker_pf.preflight_before_exec("run_script", py_args, "пропінгуй сайти")
    check("preflight: different args may pass", pf3 is None, repr(pf3))

  # 10. Авто веб-пошук після 5 повторів однієї помилки
    tracker7 = SkillTracker(session_id="s10", role="operator")
    queries = [
        tracker7.observe("run_script", {}, SIMILAR_FAIL_RESULT).web_query for _ in range(6)
    ]
    check("web-search: not before threshold", all(q is None for q in queries[:4]), str(queries))
    check("web-search: triggered on 5th repeat", queries[4] is not None, str(queries))
    check("web-search: query text", queries[4] is not None and "bs4" in queries[4], str(queries[4]))
    check("web-search: only once per error", queries[5] is None, str(queries))

    # 11. Syntax-error: не хінт, не авто-скіл
    syntax_result = sandbox_result(
        1,
        stderr="[syntax-error] Python: invalid syntax (line 1). "
        "Виправ синтаксис перед запуском: кожен import на окремому рядку; "
        "коментарі через #; блоки try/with/for з відступом 4 пробіли.",
    )
    sig_syn = analyze_tool_result("run_script", syntax_result)
    check("syntax: detected as error", sig_syn.is_error)
    check("syntax: kind marker", sig_syn.kind == "syntax-error")
    tracker_syn = SkillTracker(session_id="s11", role="operator")
    out_syn = tracker_syn.observe(
        "run_script",
        {"language": "python", "code": "import a import b"},
        syntax_result,
    )
    check("syntax: no skill hint", out_syn.hint is None)
    skills_before = len(skill_store.list_skills())
    tracker_syn.observe("run_script", {"language": "python", "code": "print(1)"}, OK_RESULT)
    await tracker_syn.finalize_async()
    check(
        "syntax: no auto-skill learned",
        len(skill_store.list_skills()) == skills_before,
        f"before={skills_before} after={len(skill_store.list_skills())}",
    )

    print(f"\n{PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


async def _async_fallback(pair):
    return _fallback_skill(pair)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
