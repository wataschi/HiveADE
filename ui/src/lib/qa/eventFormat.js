/** Human-readable labels for QA SSE / activity events. */

const ACTION_LABELS = {
  navigate: "→ Відкрито",
  click: "🖱 Клік",
  fill: "⌨ Заповнено",
  discover: "🔎 Знайдено елементів",
  assert_visible: "✓ Перевірка",
  screenshot: "📷 Screenshot",
  needs_credentials: "🔐 Потрібен логін",
  finish: "✅ Завершено",
  login: "🔑 Логін",
  status: "ℹ",
  error: "✗",
};

function exploreActionDetail(action, entry = {}) {
  if (action === "navigate") return entry.url || entry.detail || "";
  if (action === "click" || action === "fill" || action === "assert_visible") {
    return entry.label || entry.selector || "";
  }
  if (action === "discover") {
    const n = entry.count ?? entry.added;
    return n != null ? `${n} елементів` : entry.url || "";
  }
  if (action === "finish") return entry.summary || "";
  if (action === "needs_credentials") return entry.reason || "";
  if (action === "login") return entry.detail || (entry.success ? "успішно" : "помилка");
  if (action === "status" || action === "error") return entry.detail || "";
  return entry.url || entry.selector || entry.label || entry.summary || "";
}

export function formatQaEventSummary(data) {
  const t = data?.type;
  if (!t) return "—";

  if (t === "exploration_action" && data.action === "status") {
    return data.summary || data.detail?.detail || "…";
  }

  if (t === "exploration_action") {
    const action = data.action || data.detail?.action || "";
    const entry = data.detail || {};
    const head = ACTION_LABELS[action] || action;
    const tail = exploreActionDetail(action, entry);
    return tail ? `${head}: ${tail}` : head;
  }

  if (t === "element_found") {
    const label = data.label || data.element || "елемент";
    return `🔎 Знайдено: ${label}`;
  }

  if (t === "page_loaded") {
    return `📄 Сторінка: ${data.url || ""}`;
  }

  if (t === "exploration_tool") {
    return formatExplorationToolSummary(data);
  }

  if (t === "exploration_running") return `⏳ Explore виконується: ${data.summary || ""}`;
  if (t === "exploration_done") return `🔍 Explore завершено: ${data.summary || ""}`;
  if (t === "exploration_failed") return `✗ Explore помилка: ${data.summary || data.error || ""}`;
  if (t === "exploration_started") return `🔍 Explore: ${data.summary || data.intent || "старт"}`;
  if (t === "needs_credentials") return "🔐 Потрібен логін для explore";
  if (t === "case_result") return `● ${data.case_title || data.summary || "Кейс"}`;
  if (t === "run_finished") return `✓ Прогін: ${data.summary || ""}`;
  if (t === "run_started") return `▶ Запуск: ${data.summary || ""}`;
  if (t === "case_generated") return `✨ Кейс: ${data.case_title || data.summary || ""}`;

  return data.summary || data.case_title || t;
}

function explorationToolDetail(tool, args = {}, result = null) {
  if (tool === "navigate") {
    return args.url || result?.url || "";
  }
  if (tool === "page_info") {
    if (result?.title && result?.url) return `${result.title} · ${result.url}`;
    return result?.url || result?.title || "";
  }
  if (tool === "click" || tool === "fill" || tool === "assert_visible") {
    return args.label || args.selector || result?.selector || "";
  }
  if (tool === "discover_elements") {
    const n = result?.added ?? args.limit;
    return n != null ? `${n} елементів` : "";
  }
  if (tool === "accessibility_tree") {
    return result?.url || "";
  }
  if (tool === "finish_exploration") {
    return args.summary || "";
  }
  if (tool === "needs_credentials") {
    return args.reason || result?.reason || "";
  }
  if (tool === "screenshot") {
    return args.label || result?.path || "";
  }
  return args.url || args.selector || args.label || result?.url || "";
}

export function formatExplorationToolSummary(data) {
  const tool = (data.tool || "").replace(/^browser_/, "") || "tool";
  const args = data.args || {};
  const result = data.result ?? null;
  const head = `⚙ ${tool}`;
  if (typeof result === "string" && result.startsWith("ERROR:")) {
    return `${head}: ${result.slice(0, 80)}`;
  }
  if (result?.raw && typeof result.raw === "string" && result.raw.startsWith("ERROR:")) {
    return `${head}: ${result.raw.slice(0, 80)}`;
  }
  const tail = explorationToolDetail(tool, args, result);
  return tail ? `${head}: ${tail}` : head;
}

/** Payload for expandable JSON in activity sidebar. */
export function qaEventDetailPayload(ev) {
  if (!ev) return null;
  if (ev.type === "exploration_tool") {
    const payload = { tool: ev.tool };
    if (ev.args && Object.keys(ev.args).length) payload.args = ev.args;
    if (ev.result != null) payload.result = ev.result;
    return payload;
  }
  if (ev.type === "exploration_action") {
    return ev.detail ? { action: ev.action, ...ev.detail } : { action: ev.action };
  }
  if (ev.type === "page_loaded") {
    return { url: ev.url, title: ev.title };
  }
  if (ev.type === "element_found") {
    return { label: ev.label, element: ev.element, selector: ev.selector };
  }
  return null;
}

export function isExpandableQaEvent(ev) {
  return qaEventDetailPayload(ev) != null;
}

export function exploreLogLabel(entry) {
  const action = entry?.action || "";
  const head = ACTION_LABELS[action] || action;
  const tail = exploreActionDetail(action, entry);
  return tail ? `${head} ${tail}` : head;
}
