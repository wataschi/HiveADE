<script>
  let open = $state(false);
</script>

<div class="help">
  <button type="button" class="toggle" onclick={() => (open = !open)}>
    {open ? "✕" : "?"} Як працювати
  </button>
  {#if open}
    <div class="body">
      <p class="intro">
        HiveSpan — локальне агентне середовище. Усі дані залишаються на вашій машині;
        LLM підключається з <code>.env</code>.
      </p>

      <details open>
        <summary>Робочий простір</summary>
        <ul>
          <li><strong>Вкладки</strong> — <code>Ctrl+T</code> створює нову з 10 шаблонів (BridgeSpace, Split, Quad… до 16 панелей).</li>
          <li>Подвійний клік — перейменувати; кольорова крапка — маркування; <code>Ctrl+W</code> — закрити.</li>
          <li>У заголовку панелі: селектор типу, спліт (<code>Ctrl+D</code> / <code>Ctrl+Shift+D</code>), закриття.</li>
          <li>Тягніть роздільники між панелями. Стан зберігається у <code>localStorage</code>.</li>
          <li>25 тем у топ-барі (Obsidian, Dracula, Solar…).</li>
        </ul>
      </details>

      <details open>
        <summary>Індикатор LLM (зверху)</summary>
        <ul>
          <li>Показує підключення до локального LLM (Ollama, LM Studio, vLLM).</li>
          <li>Модель, латентність і статус <code>connected</code> / помилка з <code>LLM_BASE_URL</code> та <code>LLM_MODEL</code> у <code>.env</code>.</li>
        </ul>
      </details>

      <details>
        <summary>Terminal</summary>
        <ul>
          <li>Bash у контейнері, робоча директорія <code>/workspace</code> (<code>data/workspace/</code> на хості).</li>
          <li>До 16 PTY-сесій одночасно; сесії живуть після перезавантаження сторінки (replay-буфер).</li>
          <li><strong>Command blocks</strong> (OSC 133) — кожна команда окремим блоком з кодом виходу (зелений/червоний).</li>
          <li><code>Ctrl+F</code> — пошук у виводі; правий клік — Copy / Paste / Clear.</li>
        </ul>
      </details>

      <details>
        <summary>Editor</summary>
        <ul>
          <li>CodeMirror 6: список файлів, вкладки, збереження <code>Ctrl+S</code>.</li>
          <li><code>Ctrl+P</code> — Quick Open (нечіткий пошук файлів у <code>data/workspace/</code>).</li>
          <li>Live reload — зміни від агента або терміналу автоматично оновлюють відкритий файл.</li>
          <li>Підсвітка: Python, JS/TS, Markdown, JSON, HTML, CSS, YAML, SQL.</li>
        </ul>
      </details>

      <details>
        <summary>Kanban</summary>
        <ul>
          <li>Колонки: <strong>To Do → In Progress → In Review → Complete</strong>.</li>
          <li>Drag-and-drop карток між колонками та сортування всередині колонки.</li>
          <li>Пріоритети P0–P3, назва, опис задачі.</li>
          <li><strong>▶ Run</strong> — запускає пайплайн Researcher→Analyst→Reviewer; контекст з Memory підтягується автоматично.</li>
          <li>Картка їде в <em>In Progress</em> під час роботи, потім у <em>In Review</em>; прогрес видно в Agent.</li>
        </ul>
      </details>

      <details>
        <summary>Agent (чат)</summary>
        <ul>
          <li><strong>Scout</strong> — уточнює запит, читає memory/kanban/workspace, може запустити пайплайн.</li>
          <li><strong>Researcher</strong> — збирає дані: memory, kanban, файли, термінал, web; зберігає нотатки.</li>
          <li><strong>Analyst</strong> — аналізує зібране, структурує висновки, дописує в memory.</li>
          <li><strong>Reviewer</strong> — перевіряє звіт і оформлює фінальну відповідь; закриває kanban-задачу.</li>
          <li><strong>Operator</strong> — повний чат-контроль з усіма 27 інструментами.</li>
          <li>SSE-стрімінг: текст, виклики інструментів, фази пайплайна.</li>
          <li><strong>HITL</strong> — критичні дії (<code>write_file</code>, <code>run_command</code>, <code>git_push</code>…) потребують Approve/Deny.</li>
        </ul>
      </details>

      <details>
        <summary>Memory (BridgeMemory)</summary>
        <ul>
          <li>Markdown-нотатки у <code>data/memory/</code> з wikilinks <code>[[note-id]]</code> та тегами <code>#tag</code>.</li>
          <li><strong>List</strong> — пошук, створення, перегляд; клікабельні wikilinks, Backlinks, Suggestions.</li>
          <li><strong>Graph</strong> — інтерактивний граф знань (d3-force): вузли = нотатки, ребра = посилання.</li>
          <li>Агенти та Kanban автоматично використовують релевантні нотатки як контекст.</li>
        </ul>
      </details>

      <details>
        <summary>Bookmarks</summary>
        <ul>
          <li>Каталог закладок у <code>data/bookmarks/</code> (SQLite).</li>
          <li><strong>Імпорт</strong> — HTML-експорт з Chrome/Firefox/Edge (кнопка ↑).</li>
          <li>Пошук, фільтри за категоріями та тегами; плитка популярних (6/9/12/16).</li>
          <li>↗ відкриває посилання в браузері та збільшує лічильник відвідувань.</li>
          <li>Operator/Researcher/Analyst керують закладками через agent tools (<code>create_bookmark</code>, <code>search_bookmarks</code>…).</li>
        </ul>
      </details>

      <details>
        <summary>QA</summary>
        <ul>
          <li>Реєстр тест-кейсів для веб-проєктів (test/prod URL) у <code>data/qa/</code>.</li>
          <li><strong>Explore</strong> — модель заходить на сайт у Playwright, знаходить елементи, потім генерує grounded кейси.</li>
          <li><strong>Suites</strong> — ланцюжки кейсів; <strong>Run</strong> — гібридне виконання + LLM-верифікація.</li>
          <li>Правий sidebar: остання активність та історія проходжень з результатами.</li>
          <li>Operator має MCP tools: <code>start_exploration</code>, <code>generate_test_cases</code>, <code>start_qa_run</code>.</li>
        </ul>
      </details>

      <details>
        <summary>Agents Config</summary>
        <ul>
          <li>Створення кастомних агентів: ім'я, system prompt, allowlist з 27 інструментів, модель.</li>
          <li>Збережений агент одразу з'являється у селекторі ролей панелі Agent.</li>
        </ul>
      </details>

      <details>
        <summary>Prompts</summary>
        <ul>
          <li>Бібліотека шаблонів повідомлень з тегами та пошуком.</li>
          <li><strong>Insert</strong> — вставляє текст промпту прямо в поле вводу Agent.</li>
        </ul>
      </details>

      <hr />

      <p class="shortcuts-title">Гарячі клавіші</p>
      <p><code>Ctrl+T</code> нова вкладка · <code>Ctrl+W</code> закрити · <code>Ctrl+1..9</code> вкладки</p>
      <p><code>Ctrl+D</code> split горизонтально · <code>Ctrl+Shift+D</code> вертикально</p>
      <p><code>Ctrl+P</code> Quick Open · <code>Ctrl+F</code> пошук у терміналі · <code>Esc</code> закрити модалку</p>
    </div>
  {/if}
</div>

<style>
  .help {
    position: relative;
  }
  .toggle {
    font-size: 0.75rem;
    padding: 4px 10px;
    border-radius: 999px;
  }
  .body {
    position: absolute;
    right: 0;
    top: calc(100% + 6px);
    z-index: 100;
    width: min(420px, calc(100vw - 24px));
    max-height: min(78vh, 640px);
    overflow-y: auto;
    padding: 12px 14px;
    background: var(--bg-elevated);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
    font-size: 0.78rem;
    line-height: 1.45;
  }
  .intro {
    margin: 0 0 10px;
    color: var(--text-muted, var(--text-secondary, #aaa));
  }
  .body p {
    margin: 0 0 6px;
  }
  .shortcuts-title {
    font-weight: 600;
    margin-top: 4px !important;
  }
  details {
    margin-bottom: 6px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 6px;
  }
  details:last-of-type {
    border-bottom: none;
  }
  summary {
    cursor: pointer;
    font-weight: 600;
    padding: 2px 0;
    list-style: none;
  }
  summary::-webkit-details-marker {
    display: none;
  }
  summary::before {
    content: "▸ ";
    color: var(--accent);
    font-size: 0.7rem;
  }
  details[open] summary::before {
    content: "▾ ";
  }
  ul {
    margin: 6px 0 0;
    padding-left: 16px;
  }
  li {
    margin-bottom: 4px;
  }
  li:last-child {
    margin-bottom: 0;
  }
  hr {
    border: none;
    border-top: 1px solid var(--border);
    margin: 10px 0;
  }
  code {
    font-family: var(--font-mono);
    font-size: 0.72rem;
    color: var(--accent);
  }

  @media (max-width: 768px) {
    .toggle {
      width: 32px;
      height: 32px;
      min-height: 32px;
      padding: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 0.95rem;
      font-weight: 700;
      border-radius: 8px;
      overflow: hidden;
      text-indent: -9999px;
      position: relative;
    }

    .toggle::after {
      content: "?";
      position: absolute;
      inset: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      text-indent: 0;
    }

    .help:has(.body) .toggle::after {
      content: "✕";
    }

    .body {
      position: fixed;
      left: 8px;
      right: 8px;
      bottom: max(8px, env(safe-area-inset-bottom, 0px));
      top: auto;
      width: auto;
      max-height: min(70vh, 520px);
      border-radius: 14px;
    }
  }
</style>
