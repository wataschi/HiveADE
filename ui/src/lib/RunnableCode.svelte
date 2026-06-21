<script>
  /**
   * Кодовий блок із кнопкою «Запустити» (Gemini Canvas-стиль):
   * код виконується в sandbox оркестратора, результат показується
   * одразу під блоком у тому ж повідомленні чату.
   */
  import { isBrowserWebAppCode } from "./messageSegments.js";

  let { lang = "python", code = "" } = $props();

  const isWebApp = $derived(isBrowserWebAppCode(code));

  let running = $state(false);
  let result = $state(null); // {exit_code, stdout, stderr} | {error}
  let copied = $state(false);

  const langLabel = $derived(
    { python: "Python", javascript: "JavaScript", bash: "Bash" }[lang] ?? lang,
  );

  async function run() {
    if (running) return;
    running = true;
    result = null;
    try {
      const res = await fetch("/api/sandbox/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ language: lang, code, timeout: 60 }),
      });
      if (!res.ok) throw new Error((await res.text()) || `HTTP ${res.status}`);
      result = await res.json();
    } catch (e) {
      result = { error: String(e.message || e) };
    } finally {
      running = false;
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      copied = true;
      setTimeout(() => (copied = false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  }
</script>

<div class="runnable">
  <div class="head">
    <span class="lang">{langLabel}</span>
    <span class="spacer"></span>
    <button type="button" class="hbtn act" title="Скопіювати код" onclick={copy}>
      {copied ? "✓ скопійовано" : "⧉ копіювати"}
    </button>
    <button
      type="button"
      class="hbtn act run"
      title={isWebApp
        ? "Браузерний код — попросіть агента render_web_app, потім ▶ біля відповіді"
        : "Виконати скрипт у sandbox"}
      disabled={running || isWebApp}
      onclick={run}
    >
      {isWebApp ? "лише браузер" : running ? "виконується…" : "▶ запустити"}
    </button>
  </div>
  <pre class="code"><code>{code}</code></pre>
  {#if isWebApp}
    <div class="out hint">
      <span class="out-label">браузерний код</span>
      <p class="web-hint">
        Це HTML/гра для iframe, не Node.js. Попросіть агента виконати <code>render_web_app</code>, потім
        натисніть ▶ біля відповіді assistant.
      </p>
    </div>
  {:else if running}
    <div class="out">
      <span class="out-label">виконується<span class="dots">…</span></span>
    </div>
  {:else if result}
    <div class="out">
      {#if result.error}
        <span class="out-label err">помилка</span>
        <pre class="stderr">{result.error}</pre>
      {:else}
        <span class={["out-label", result.exit_code !== 0 && "err"]}>
          exit {result.exit_code}
        </span>
        {#if result.stdout}<pre class="stdout">{result.stdout}</pre>{/if}
        {#if result.stderr}<pre class="stderr">{result.stderr}</pre>{/if}
        {#if !result.stdout && !result.stderr}
          <p class="empty">(без виводу)</p>
        {/if}
      {/if}
    </div>
  {/if}
</div>

<style>
  .runnable {
    margin: 0.5em 0;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--bg-deep);
    overflow: hidden;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 4px 8px;
    border-bottom: 1px solid var(--border);
    background: var(--bg-elevated);
  }
  .lang {
    font-size: 0.62rem;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--text-muted);
  }
  .spacer {
    flex: 1;
  }
  .act {
    font-size: 0.66rem;
    padding: 2px 8px;
    border-radius: 4px;
    color: var(--text-muted);
  }
  .act:hover:not(:disabled) {
    color: var(--accent);
  }
  .act.run {
    color: var(--accent);
    border: 1px solid var(--accent-dim);
  }
  .act.run:disabled {
    opacity: 0.6;
    cursor: default;
  }
  .hint {
    border-top: 1px solid var(--border);
    padding: 8px 10px;
  }
  .web-hint {
    margin: 4px 0 0;
    font-size: 0.72rem;
    color: var(--text-muted);
    line-height: 1.45;
  }
  .web-hint code {
    font-family: var(--font-mono);
    font-size: 0.68rem;
  }
  .code {
    margin: 0;
    padding: 8px 10px;
    overflow-x: auto;
    white-space: pre;
    font-family: var(--font-mono);
    font-size: 0.8rem;
    line-height: 1.45;
    max-height: 380px;
    overflow-y: auto;
  }
  .out {
    border-top: 1px solid var(--border);
    padding: 6px 10px 8px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .out-label {
    font-size: 0.62rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
  }
  .out-label.err {
    color: var(--danger, #f87171);
  }
  .out pre {
    margin: 0;
    padding: 6px 8px;
    border-radius: 4px;
    background: var(--bg-elevated);
    font-family: var(--font-mono);
    font-size: 0.74rem;
    line-height: 1.45;
    white-space: pre-wrap;
    max-height: 280px;
    overflow: auto;
  }
  .stderr {
    color: var(--danger, #f87171);
  }
  .empty {
    margin: 0;
    font-size: 0.72rem;
    color: var(--text-muted);
  }
  .dots {
    animation: blink 1s infinite;
  }
  @keyframes blink {
    50% {
      opacity: 0.3;
    }
  }
</style>
