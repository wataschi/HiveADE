<script>
  import { onMount, onDestroy } from "svelte";

  const POLL_MS = 15000;

  let status = $state("checking");
  let model = $state("");
  let latency = $state(null);
  let error = $state("");
  let endpoint = $state("");
  let timer;

  async function check() {
    try {
      const res = await fetch("/api/llm/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      model = data.model ?? "";
      endpoint = data.endpoint ?? "";
      latency = data.latency_ms ?? null;
      error = data.error ?? "";

      if (data.status === "ok" && data.connected) {
        status = "connected";
      } else if (data.status === "degraded" && data.connected) {
        status = "degraded";
      } else {
        status = "disconnected";
      }
    } catch (e) {
      status = "disconnected";
      error = String(e.message || e);
    }
  }

  function label() {
    if (status === "checking") return "Перевірка моделі…";
    if (status === "connected") return model || "Модель підключена";
    if (status === "degraded") return `${model} — не знайдено на endpoint`;
    return "Модель недоступна";
  }

  function title() {
    const parts = [label()];
    if (endpoint) parts.push(`Endpoint: ${endpoint}`);
    if (latency != null) parts.push(`${latency} ms`);
    if (error) parts.push(error);
    return parts.join("\n");
  }

  onMount(() => {
    check();
    timer = setInterval(check, POLL_MS);
  });

  onDestroy(() => clearInterval(timer));
</script>

<div class="model-status" data-status={status} title={title()} aria-label={label()} role="status">
  <span class="dot" aria-hidden="true"></span>
  <span class="label">{label()}</span>
  {#if status === "connected" && latency != null}
    <span class="latency">{latency} ms</span>
  {/if}
  <button type="button" class="refresh" onclick={check} aria-label="Оновити статус моделі">
    ↻
  </button>
</div>

<style>
  .model-status {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 4px 10px;
    border: 1px solid var(--border);
    border-radius: 999px;
    background: var(--bg-elevated);
    font-size: 0.75rem;
    max-width: min(420px, 50vw);
  }

  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
    background: var(--text-muted);
  }

  .model-status[data-status="checking"] .dot {
    animation: pulse 1.2s ease-in-out infinite;
  }

  .model-status[data-status="connected"] .dot {
    background: var(--accent);
    box-shadow: 0 0 6px rgba(110, 231, 183, 0.6);
  }

  .model-status[data-status="degraded"] .dot {
    background: var(--warning);
    box-shadow: 0 0 6px rgba(251, 191, 36, 0.5);
  }

  .model-status[data-status="disconnected"] .dot {
    background: var(--danger);
    box-shadow: 0 0 6px rgba(248, 113, 113, 0.5);
  }

  .label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--text);
  }

  .model-status[data-status="disconnected"] .label {
    color: var(--danger);
  }

  .model-status[data-status="degraded"] .label {
    color: var(--warning);
  }

  .latency {
    color: var(--text-muted);
    font-family: var(--font-mono);
    font-size: 0.65rem;
    flex-shrink: 0;
  }

  .refresh {
    padding: 2px 6px;
    font-size: 0.85rem;
    line-height: 1;
    border-radius: 4px;
    flex-shrink: 0;
  }

  @keyframes pulse {
    0%,
    100% {
      opacity: 0.4;
    }
    50% {
      opacity: 1;
    }
  }

  @media (max-width: 768px) {
    .model-status {
      max-width: none;
      padding: 0;
      gap: 4px;
      border: none;
      background: transparent;
    }

    /* Синя точка на мобільному неінформативна — приховуємо */
    .dot {
      display: none;
    }

    /* Підключена модель — не займає місце в топбарі */
    .model-status[data-status="connected"],
    .model-status[data-status="checking"] {
      display: none;
    }

    .label {
      display: block;
      font-size: 0.62rem;
      max-width: 72px;
    }

    .latency {
      display: none;
    }

    .refresh {
      width: 32px;
      height: 32px;
      min-height: 32px;
      padding: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      border-radius: 8px;
    }
  }
</style>
