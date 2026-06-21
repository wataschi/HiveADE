/**
 * Детекція помилки в результаті інструмента (дзеркало app/skills/signature.py).
 * Результат може містити JSON {exit_code,...} з доданими після нього
 * текстовими блоками ([learned-skill], [auto-web-search]).
 */

const APPENDED_MARKERS = [
  "\n\n[learned-skill]",
  "\n\n[auto-web-search]",
  "\n\n[system:",
];

/** Відрізати службові блоки, додані оркестратором після основного результату. */
function baseResult(text) {
  let out = text;
  for (const marker of APPENDED_MARKERS) {
    const idx = out.indexOf(marker);
    if (idx !== -1) out = out.slice(0, idx);
  }
  return out.trim();
}

export function isToolError(result) {
  const text = baseResult(String(result ?? ""));
  if (!text) return false;

  if (text.startsWith("{")) {
    try {
      const obj = JSON.parse(text);
      if (obj && typeof obj === "object") {
        if (typeof obj.error === "string" && obj.error.trim()) return true;
        // start_server успіх: url + running (без sandbox exit_code)
        if (obj.url || obj.server_id) return obj.running === false;
        // sandbox / run_command: числовий ненульовий exit_code
        if ("exit_code" in obj) {
          const code = obj.exit_code;
          if (code === null || code === undefined) return false;
          return typeof code === "number" && code !== 0;
        }
      }
      return false;
    } catch {
      /* не JSON — перевіряємо текстові маркери нижче */
    }
  }
  if (text.startsWith("ERROR")) return true;
  if (text.includes("Traceback (most recent call last)")) return true;
  if (text.includes("not allowed for role")) return true;
  // start_server: plain-text помилки (legacy) або JSON без exit_code
  if (/^process exited immediately\b/m.test(text)) return true;
  if (/^cwd does not exist:/m.test(text)) return true;
  if (/^failed to start:/m.test(text)) return true;
  if (/^port \d+ is (outside the published range|already taken)/m.test(text)) return true;
  if (/^no free ports in the published range/m.test(text)) return true;
  if (/^limit reached: max \d+ servers/m.test(text)) return true;
  return false;
}
