/** Парсинг результатів start_server і preview URL для inline iframe у чаті. */

const PREVIEW_PATH_RE = /\/api\/sandbox\/preview\/([a-f0-9]{8})\/?/i;
const PREVIEW_URL_RE =
  /(?:https?:\/\/[^\s<>"']+)?\/api\/sandbox\/preview\/[a-f0-9]{8}\/?/gi;

const RESULT_MARKERS = ["\n\n[learned-skill]", "\n\n[auto-web-search]", "\n\n[system:"];

/** Відрізати службові хвости від результату інструмента. */
export function trimToolResult(raw) {
  let text = String(raw ?? "").trim();
  for (const marker of RESULT_MARKERS) {
    const idx = text.indexOf(marker);
    if (idx !== -1) text = text.slice(0, idx);
  }
  return text.trim();
}

/** Розібрати JSON-відповідь start_server / list_servers entry. */
export function parseServerToolResult(raw) {
  const text = trimToolResult(raw);
  if (!text.startsWith("{")) return null;
  try {
    const obj = JSON.parse(text);
    if (!obj || typeof obj !== "object") return null;
    if (typeof obj.error === "string" && obj.error.trim()) return null;
    const url = typeof obj.url === "string" ? obj.url.trim() : "";
    if (!url) return null;
    const match = url.match(PREVIEW_PATH_RE);
    return {
      url: normalizePreviewUrl(url),
      serverId: match?.[1] ?? obj.server_id ?? "",
      running: obj.running !== false,
      title: typeof obj.name === "string" && obj.name.trim() ? obj.name.trim() : "Превʼю",
    };
  } catch {
    return null;
  }
}

const PREVIEW_ROOT_RE = /\/api\/sandbox\/preview\/[a-f0-9]{8}(\/.*)?$/i;

function normalizePreviewPathname(pathname) {
  const match = pathname.match(PREVIEW_ROOT_RE);
  if (!match) return pathname;
  const suffix = match[1] ?? "";
  if (suffix && suffix !== "/") return pathname;
  return pathname.endsWith("/") ? pathname : `${pathname}/`;
}

/** Нормалізувати preview URL (відносний → same-origin). */
export function normalizePreviewUrl(url) {
  const u = String(url ?? "").trim();
  if (!u) return "";
  if (u.startsWith("/")) return normalizePreviewPathname(u);
  try {
    const parsed = new URL(u, window.location.origin);
    if (!PREVIEW_PATH_RE.test(parsed.pathname)) return u;
    const path = normalizePreviewPathname(parsed.pathname);
    return `${parsed.origin}${path}`;
  } catch {
    return u;
  }
}

function parseStopServerId(m) {
  if (m?.role !== "tool" || m.tool !== "stop_server" || !m.done || m.failed) return null;
  const fromArgs = m.args?.server_id;
  if (fromArgs) return String(fromArgs);
  const text = trimToolResult(m.result);
  if (!text.startsWith("{")) return null;
  try {
    const obj = JSON.parse(text);
    return obj?.server_id ? String(obj.server_id) : null;
  } catch {
    return null;
  }
}

function extractStartArgs(toolMessage, preview) {
  const args = toolMessage?.args ?? {};
  return {
    cmd: typeof args.cmd === "string" ? args.cmd : "",
    cwd: typeof args.cwd === "string" ? args.cwd : "",
    port: typeof args.port === "number" ? args.port : undefined,
    name: typeof args.name === "string" ? args.name : preview?.title ?? "",
  };
}

/** Чи зупинено server_id після start_server (stop_server у чаті або UI). */
export function isServerStoppedInHistory(messages, serverId, fromIndex = 0) {
  if (!serverId) return true;
  if (isServerStopped(serverId)) return true;
  if (!Array.isArray(messages)) return false;
  for (let i = fromIndex; i < messages.length; i++) {
    if (parseStopServerId(messages[i]) === serverId) return true;
  }
  return false;
}

/** Усі унікальні preview URL у тексті повідомлення. */
export function extractPreviewUrls(text) {
  const src = String(text ?? "");
  const found = src.match(PREVIEW_URL_RE) ?? [];
  const out = [];
  const seen = new Set();
  for (const hit of found) {
    const url = normalizePreviewUrl(hit);
    if (!url || seen.has(url)) continue;
    seen.add(url);
    out.push(url);
  }
  return out;
}

const stoppedServerIds = new Set();

export function markServerStopped(serverId) {
  if (serverId) stoppedServerIds.add(serverId);
}

export function clearServerStopped(serverId) {
  if (serverId) stoppedServerIds.delete(serverId);
}

export function isServerStopped(serverId) {
  return serverId ? stoppedServerIds.has(serverId) : false;
}

/** start_server у поточному turn (між попереднім assistant і цим повідомленням). */
export function nearestServerBeforeMessage(messages, messageIndex) {
  if (!Array.isArray(messages) || messageIndex <= 0) return null;

  let startIdx = -1;
  let toolMessage = null;
  let preview = null;

  for (let i = messageIndex - 1; i >= 0; i--) {
    const m = messages[i];
    if (m?.role === "assistant") break;
    if (m?.role !== "tool" || m.tool !== "start_server" || !m.done || m.failed) continue;
    const parsed = parseServerToolResult(m.result);
    if (!parsed?.serverId) continue;
    startIdx = i;
    toolMessage = m;
    preview = parsed;
    break;
  }

  if (!preview || !toolMessage) return null;

  const startArgs = extractStartArgs(toolMessage, preview);
  if (!startArgs.cmd) return null;

  const stopped = isServerStoppedInHistory(messages, preview.serverId, startIdx + 1);

  return {
    ...preview,
    startArgs,
    stopped,
  };
}

/** Індекс останнього assistant-повідомлення з start_server у своєму turn. */
export function findLatestAssistantServerIndex(messages) {
  if (!Array.isArray(messages)) return -1;
  let latest = -1;
  for (let i = 0; i < messages.length; i++) {
    if (messages[i]?.role !== "assistant") continue;
    if (nearestServerBeforeMessage(messages, i)) latest = i;
  }
  return latest;
}

/** Кнопки ▶/■ лише біля останнього dev-сервера в чаті. */
export function serverForAssistantMessage(messages, messageIndex) {
  if (!Array.isArray(messages) || messages[messageIndex]?.role !== "assistant") return null;
  const latestIdx = findLatestAssistantServerIndex(messages);
  if (messageIndex !== latestIdx) return null;
  return nearestServerBeforeMessage(messages, messageIndex);
}

export async function fetchIsServerRunning(serverId) {
  if (!serverId) return false;
  try {
    const res = await fetch("/api/sandbox/servers");
    if (!res.ok) return false;
    const data = await res.json();
    const found = (data.servers ?? []).find((s) => s.server_id === serverId);
    return Boolean(found?.running);
  } catch {
    return false;
  }
}

export async function startManagedServer(startArgs) {
  const res = await fetch("/api/sandbox/servers/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      cmd: startArgs.cmd,
      cwd: startArgs.cwd || undefined,
      port: startArgs.port ?? undefined,
      name: startArgs.name || undefined,
    }),
  });
  const text = await res.text();
  if (!res.ok) throw new Error(text || `HTTP ${res.status}`);
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error(text || "invalid response");
  }
  if (data?.error) throw new Error(String(data.error));
  const preview = parseServerToolResult(JSON.stringify(data));
  if (!preview) throw new Error("server started but response invalid");
  clearServerStopped(preview.serverId);
  return preview;
}

export async function stopManagedServer(serverId) {
  const res = await fetch(`/api/sandbox/servers/${encodeURIComponent(serverId)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(detail || `HTTP ${res.status}`);
  }
  markServerStopped(serverId);
  return res.json();
}
