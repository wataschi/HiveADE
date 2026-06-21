/** Запит користувача «зібрати превʼю» — обходимо LLM, викликаємо bundle напряму. */
export function isBundlePreviewRequest(text) {
  const t = String(text ?? "").trim();
  if (!t) return false;
  return (
    /(?:збери|зібрати|build|run|запусти)\s*(?:прев|preview|artifact|додаток)?/iu.test(t) ||
    /^bundle_web_app\b/i.test(t) ||
    /зібрати\s+html/iu.test(t)
  );
}

const ARTIFACT_PATH_RE = /\/api\/sandbox\/artifact\/([a-zA-Z0-9_-]+)\/?/i;
const ARTIFACT_URL_RE =
  /(?:https?:\/\/[^\s<>"']+)?\/api\/sandbox\/artifact\/[a-zA-Z0-9_-]+\/?/gi;

const RESULT_MARKERS = ["\n\n[learned-skill]", "\n\n[auto-web-search]", "\n\n[system:"];

/** Tools that produce artifact preview URLs. */
export const ARTIFACT_PREVIEW_TOOLS = [
  "render_web_app",
  "patch_web_app",
  "bundle_web_app",
  "verify_web_app",
];

export const MAX_ARTIFACT_BUILD_ITERATIONS = 12;

export function trimToolResult(raw) {
  let text = String(raw ?? "").trim();
  for (const marker of RESULT_MARKERS) {
    const idx = text.indexOf(marker);
    if (idx !== -1) text = text.slice(0, idx);
  }
  return text.trim();
}

/** Розібрати JSON-відповідь render_web_app / bundle_web_app. */
export function parseArtifactToolResult(raw) {
  const text = trimToolResult(raw);
  if (!text.startsWith("{")) return null;
  try {
    const obj = JSON.parse(text);
    if (!obj || typeof obj !== "object") return null;
    if (typeof obj.error === "string" && obj.error.trim()) return null;
    const url = typeof obj.url === "string" ? obj.url.trim() : "";
    if (!url) return null;
    const match = url.match(ARTIFACT_PATH_RE);
    const verified = obj.verified === true;
    const hasVerifyFlag = Object.prototype.hasOwnProperty.call(obj, "verified");
    const verifyIteration = Number(obj.verify_iteration) || 0;
    const maxIterations = MAX_ARTIFACT_BUILD_ITERATIONS;
    const degraded = hasVerifyFlag && !verified && verifyIteration >= maxIterations;
    // ▶ лише після verify (або best-effort після max iter) — не показуємо зламаний artifact
    const previewReady = verified || degraded;
    return {
      url: normalizeArtifactUrl(url),
      appId: match?.[1] ?? obj.app_id ?? "",
      title:
        typeof obj.title === "string" && obj.title.trim() ? obj.title.trim() : "Додаток",
      path: typeof obj.path === "string" ? obj.path.trim() : "",
      verified,
      verifyIteration,
      maxIterations,
      previewReady,
      degraded,
      issues: Array.isArray(obj.issues) ? obj.issues : [],
      verifyScreenshot:
        typeof obj.verify_screenshot === "string" ? obj.verify_screenshot.trim() : "",
    };
  } catch {
    return null;
  }
}

function normalizeArtifactPathname(pathname) {
  const match = pathname.match(/\/api\/sandbox\/artifact\/[a-zA-Z0-9_-]+(\/.*)?$/i);
  if (!match) return pathname;
  const suffix = match[1] ?? "";
  if (suffix && suffix !== "/") return pathname;
  return pathname.endsWith("/") ? pathname : `${pathname}/`;
}

/** Нормалізувати artifact URL → завжди same-origin (не orchestrator-production…). */
export function normalizeArtifactUrl(url, refreshNonce = null) {
  const u = String(url ?? "").trim();
  if (!u) return "";

  let pathname = "";
  let query = "";
  if (u.startsWith("/")) {
    const parts = u.split("?");
    pathname = parts[0];
    query = parts[1] ?? "";
  } else {
    try {
      const parsed = new URL(u, window.location.origin);
      pathname = parsed.pathname;
      query = parsed.searchParams.toString();
    } catch {
      return u;
    }
  }

  const match = pathname.match(ARTIFACT_PATH_RE);
  if (!match) return u.startsWith("/") ? `${window.location.origin}${u}` : u;

  const path = normalizeArtifactPathname(pathname);
  let out = `${window.location.origin}${path}`;
  if (refreshNonce != null) {
    out += `?_r=${refreshNonce}`;
  } else if (query) {
    out += `?${query}`;
  }
  return out;
}

/** Перевірити, чи artifact існує на сервері (404 після redeploy / «зупини процеси»). */
export async function probeArtifactUrl(url) {
  const src = normalizeArtifactUrl(url);
  if (!src) return { ok: false, status: 0, error: "Немає URL artifact" };
  try {
    const res = await fetch(src, { method: "GET", credentials: "include", cache: "no-store" });
    if (res.ok) return { ok: true, status: res.status, error: "" };
    if (res.status === 404) {
      return {
        ok: false,
        status: 404,
        error:
          "HTML-додаток не знайдено на сервері (можливо після redeploy або «зупини процеси»). Попросіть агента знову bundle_web_app.",
      };
    }
    return { ok: false, status: res.status, error: `Помилка завантаження artifact (${res.status})` };
  } catch {
    return { ok: false, status: 0, error: "Не вдалося зʼєднатися з сервером artifact" };
  }
}

/** Server-side verify (Playwright) — thin wrapper над POST /api/sandbox/artifact/{id}/verify. */
export async function verifyArtifactOnServer(appId, profile = "auto") {
  const id = String(appId ?? "").trim();
  if (!id) return { verified: false, issues: ["app_id is required"] };
  try {
    const res = await fetch(`/api/sandbox/artifact/${encodeURIComponent(id)}/verify`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile }),
    });
    const obj = await res.json().catch(() => ({}));
    if (!res.ok) {
      return {
        verified: false,
        issues: [obj.detail || obj.error || `verify HTTP ${res.status}`],
      };
    }
    return obj;
  } catch (exc) {
    return { verified: false, issues: [String(exc?.message || exc)] };
  }
}

/** Artifact tool у поточному turn (між попереднім assistant і цим повідомленням). */
export function nearestArtifactBeforeMessage(messages, messageIndex) {
  if (!Array.isArray(messages) || messageIndex <= 0) return null;

  for (let i = messageIndex - 1; i >= 0; i--) {
    const m = messages[i];
    if (m?.role === "assistant") break;
    if (
      m?.role !== "tool" ||
      !ARTIFACT_PREVIEW_TOOLS.includes(m.tool) ||
      !m.done ||
      m.failed
    ) {
      continue;
    }
    const parsed = parseArtifactToolResult(m.result);
    if (!parsed?.appId) continue;
    if (!parsed.previewReady && ["bundle_web_app", "verify_web_app"].includes(m.tool)) {
      continue;
    }
    return parsed;
  }
  return null;
}

/** Індекс останнього assistant-повідомлення з artifact у своєму turn. */
export function findLatestAssistantArtifactIndex(messages) {
  if (!Array.isArray(messages)) return -1;
  let latest = -1;
  for (let i = 0; i < messages.length; i++) {
    if (messages[i]?.role !== "assistant") continue;
    if (nearestArtifactBeforeMessage(messages, i)) latest = i;
  }
  return latest;
}

/** Кнопка ▶ лише біля останньої verified/degraded версії додатку в чаті. */
export function artifactForAssistantMessage(messages, messageIndex, isRetired = () => false) {
  if (!Array.isArray(messages) || messages[messageIndex]?.role !== "assistant") return null;
  const latestIdx = findLatestAssistantArtifactIndex(messages);
  if (messageIndex !== latestIdx) return null;
  const artifact = nearestArtifactBeforeMessage(messages, messageIndex);
  if (!artifact?.appId || !artifact.previewReady || isRetired(artifact.appId)) return null;
  return artifact;
}

/** Останній готовий artifact у чаті (шукаємо з кінця, включно з tool-повідомленнями). */
export function latestReadyArtifactInChat(messages, isRetired = () => false) {
  if (!Array.isArray(messages)) return null;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (
      m?.role !== "tool" ||
      !ARTIFACT_PREVIEW_TOOLS.includes(m.tool) ||
      !m.done ||
      m.failed
    ) {
      continue;
    }
    const parsed = parseArtifactToolResult(m.result);
    if (!parsed?.appId || !parsed.previewReady || isRetired(parsed.appId)) continue;
    if (!parsed.previewReady && ["bundle_web_app", "verify_web_app"].includes(m.tool)) continue;
    return { index: i, artifact: parsed };
  }
  return null;
}

/** ▶ на рядку tool, якщо bundle завершився, але assistant-відповіді ще немає. */
export function artifactForToolMessage(messages, toolIndex, isRetired = () => false) {
  if (!Array.isArray(messages) || messages[toolIndex]?.role !== "tool") return null;
  if (findLatestAssistantArtifactIndex(messages) >= 0) return null;
  const latest = latestReadyArtifactInChat(messages, isRetired);
  if (!latest || latest.index !== toolIndex) return null;
  return latest.artifact;
}

/** Плаваюче превʼю внизу чату, коли artifact є, але assistant його не показує. */
export function orphanArtifactPreview(messages, isRetired = () => false) {
  if (findLatestAssistantArtifactIndex(messages) >= 0) return null;
  return latestReadyArtifactInChat(messages, isRetired)?.artifact ?? null;
}

/** Проєкт у workspace (init або write_file), але bundle_web_app ще не викликано. */
export function findPendingWebAppBundle(messages) {
  const bundled = new Set();
  /** @type {Map<string, { appId: string, slug: string, title: string, path: string, order: number }>} */
  const projects = new Map();
  let seq = 0;

  const remember = (entry) => {
    const slug = entry.slug || entry.path?.split("/").pop() || entry.appId;
    const key = slug || entry.appId;
    if (!key) return;
    projects.set(key, { ...entry, slug: key, order: seq++ });
  };

  for (const m of messages ?? []) {
    if (m?.role !== "tool" || !m.done || m.failed) continue;

    if (["write_file", "patch_file", "read_file"].includes(m.tool)) {
      const path = String(m.args?.path ?? "");
      const match = path.match(/^apps\/([a-z0-9][a-z0-9-]*)\/src\//i);
      if (match && !match[1].startsWith("_")) {
        const slug = match[1];
        remember({
          appId: slug,
          slug,
          title: slug,
          path: `apps/${slug}`,
        });
      }
    }

    const text = trimToolResult(m.result);
    if (!text.startsWith("{")) continue;
    try {
      const obj = JSON.parse(text);
      if (m.tool === "bundle_web_app" && obj.app_id) {
        bundled.add(String(obj.app_id));
      }
      if (m.tool === "init_web_app_project" && (obj.app_id || obj.slug)) {
        remember({
          appId: String(obj.app_id || obj.slug),
          slug: String(obj.slug || ""),
          title: String(obj.title || obj.app_id || obj.slug),
          path: String(obj.path || (obj.slug ? `apps/${obj.slug}` : "")),
        });
      }
    } catch {
      /* ignore */
    }
  }

  const ordered = [...projects.values()].sort((a, b) => b.order - a.order);
  for (const p of ordered) {
    if (!bundled.has(p.appId)) return p;
  }
  return null;
}

export function extractArtifactUrls(text) {
  const src = String(text ?? "");
  const found = src.match(ARTIFACT_URL_RE) ?? [];
  const out = [];
  const seen = new Set();
  for (const hit of found) {
    const url = normalizeArtifactUrl(hit);
    if (!url || seen.has(url)) continue;
    seen.add(url);
    out.push(url);
  }
  return out;
}

/** Текст progress для activity bar під час build/verify. */
export function artifactBuildActivityLabel(tool, resultJson) {
  const parsed = parseArtifactToolResult(resultJson);
  if (!parsed) return "";
  const iter = parsed.verifyIteration;
  const max = parsed.maxIterations;
  if (tool === "init_web_app_project") return "";
  if (parsed.verified) return `verify ✓ · ${iter}/${max}`;
  if (parsed.degraded) return `verify (best-effort) · ${iter}/${max}`;
  return `verify… · ${iter}/${max}`;
}
