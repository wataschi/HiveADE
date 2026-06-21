/**
 * Розбиття тексту повідомлення на сегменти: markdown та runnable-кодові блоки.
 *
 * Кодові блоки з мовою, яку вміє виконувати sandbox (python/js/bash),
 * виносяться в окремі сегменти — їх рендерить RunnableCode з кнопкою
 * «Запустити» (як у Gemini Canvas). Решта тексту лишається markdown.
 */

const RUNNABLE_LANGUAGES = {
  python: "python",
  py: "python",
  python3: "python",
  javascript: "javascript",
  js: "javascript",
  node: "javascript",
  nodejs: "javascript",
  bash: "bash",
  sh: "bash",
  shell: "bash",
};

const FENCE_RE = /```([\w+-]*)[ \t]*\n([\s\S]*?)```/g;

/** Код для браузера (HTML-гра, DOM) — не run_script / Node sandbox. */
const BROWSER_WEB_APP_RE =
  /(?:<!DOCTYPE|<html[\s>]|<head[\s>]|<body[\s>]|<\/script>|<div[\s>]|<style[\s>]|document\.|window\.|getElementById|querySelector|addEventListener|innerHTML|createElement|\.appendChild|render_web_app\s*\()/i;

export function isBrowserWebAppCode(code) {
  const src = String(code ?? "");
  if (!src.trim()) return false;
  if (BROWSER_WEB_APP_RE.test(src)) return true;
  if (/html\s*:\s*[`'"]/i.test(src)) return true;
  return false;
}

/** Нормалізована мова, якщо блок можна запустити; інакше null. */
export function runnableLanguage(lang) {
  return RUNNABLE_LANGUAGES[(lang || "").toLowerCase()] ?? null;
}

/**
 * @param {string} text
 * @returns {Array<{type:"md", text:string} | {type:"code", lang:string, code:string}>}
 */
export function splitMessage(text) {
  const src = text ?? "";
  const segments = [];
  let last = 0;
  FENCE_RE.lastIndex = 0;
  for (let m; (m = FENCE_RE.exec(src)); ) {
    const lang = runnableLanguage(m[1]);
    if (!lang) continue; // не-runnable блок лишаємо в markdown
    const code = m[2].replace(/\n$/, "");
    if (!code.trim()) continue;
    if (isBrowserWebAppCode(code)) continue;
    if (m.index > last) segments.push({ type: "md", text: src.slice(last, m.index) });
    segments.push({ type: "code", lang, code });
    last = m.index + m[0].length;
  }
  if (last < src.length) segments.push({ type: "md", text: src.slice(last) });
  return segments.length ? segments : [{ type: "md", text: src }];
}
