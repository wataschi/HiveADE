/** Серверна автоперевірка HTML artifact + fallback auto-fix зі скріншотом. */

import {
  artifactBuildActivityLabel,
  parseArtifactToolResult,
  verifyArtifactOnServer,
} from "./artifactPreview.js";
import { previewSession } from "./stores/previewSession.svelte.js";

/** Завантажити зображення з uploads сесії агента як data URL (verify screenshot). */
export async function fetchSessionImageDataUrl(sessionId, filename) {
  const sid = String(sessionId ?? "").trim();
  const name = String(filename ?? "").trim();
  if (!sid || !name) return null;
  try {
    const res = await fetch(
      `/api/agents/uploads/${encodeURIComponent(sid)}/${encodeURIComponent(name)}`,
      { credentials: "include", cache: "no-store" },
    );
    if (!res.ok) return null;
    const blob = await res.blob();
    return await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : null);
      reader.onerror = () => resolve(null);
      reader.readAsDataURL(blob);
    });
  } catch {
    return null;
  }
}

/**
 * Після завершення відповіді агента — auto-fix якщо verify не пройшов.
 * Основний quality gate — bundle_web_app + auto verify на orchestrator (цикл у loop).
 */
export async function artifactAutoFixIfNeeded(chat, meta) {
  if (!meta?.appId || chat.streaming || previewSession.isArtifactRetired(meta.appId)) return;

  const tool = meta.tool || "";
  let issues = meta.issues ?? [];
  let screenshot = meta.screenshotDataUrl ?? null;

  if (tool === "bundle_web_app" || tool === "verify_web_app") {
    if (meta.verifyScreenshot && chat.sessionId) {
      screenshot =
        (await fetchSessionImageDataUrl(chat.sessionId, meta.verifyScreenshot)) || screenshot;
    }
  } else {
    const result = await verifyArtifactOnServer(meta.appId);
    if (result.verified) {
      chat.resetArtifactVerifyCount?.();
      return;
    }
    issues = result.issues ?? issues;
    if (result.screenshot_b64) {
      screenshot = `data:image/jpeg;base64,${result.screenshot_b64}`;
    }
  }

  if (!issues.length && !screenshot) return;

  await chat.requestArtifactAutoFix({
    appId: meta.appId,
    url: meta.url,
    title: meta.title,
    issues,
    screenshot,
  });
}

/** Відкласти auto-fix до завершення відповіді агента. */
export function scheduleArtifactVerify(chat, tool, resultJson) {
  if (!["render_web_app", "bundle_web_app", "verify_web_app"].includes(tool)) return;
  const parsed = parseArtifactToolResult(resultJson);
  if (!parsed?.appId) return;
  if (parsed.verified) return;
  chat.queueArtifactVerify({
    appId: parsed.appId,
    url: parsed.url,
    title: parsed.title,
    tool,
    issues: parsed.issues,
    verifyScreenshot: parsed.verifyScreenshot,
  });
}

export { artifactBuildActivityLabel, parseArtifactToolResult, verifyArtifactOnServer };
