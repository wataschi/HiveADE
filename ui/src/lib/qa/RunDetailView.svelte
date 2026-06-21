<script>
  let { runItemId = null } = $props();

  let detail = $state(null);
  let loading = $state(false);
  let error = $state("");

  $effect(async () => {
    if (!runItemId) {
      detail = null;
      return;
    }
    loading = true;
    error = "";
    try {
      const res = await fetch(`/api/qa/run-items/${runItemId}`);
      if (!res.ok) throw new Error(await res.text());
      detail = await res.json();
    } catch (e) {
      error = String(e.message || e);
      detail = null;
    } finally {
      loading = false;
    }
  });
</script>

{#if !runItemId}
  <div class="placeholder">Оберіть проходження в правому sidebar</div>
{:else if loading}
  <div class="placeholder">Завантаження…</div>
{:else if error}
  <div class="error">{error}</div>
{:else if detail}
  <div class="detail">
    <h2>{detail.case?.title || "Run item"}</h2>
    <p class="meta">
      Status: <strong>{detail.item.status}</strong>
      {#if detail.item.llm_verdict}
        · LLM: {detail.item.llm_verdict} ({Math.round((detail.item.llm_confidence || 0) * 100)}%)
      {/if}
    </p>
    {#if detail.item.error_message}
      <pre class="err">{detail.item.error_message}</pre>
    {/if}
    <h3>Кроки</h3>
    <ol class="steps">
      {#each detail.steps as step (step.id)}
        <li class:fail={step.status === "failed"}>
          <div><strong>{step.action}</strong> — {step.status}</div>
          <div class="sub">Expected: {step.expected}</div>
          <div class="sub">Actual: {step.actual}</div>
        </li>
      {/each}
    </ol>
  </div>
{/if}

<style>
  .placeholder,
  .error {
    padding: 16px;
    opacity: 0.7;
  }

  .error {
    color: #f87171;
  }

  .detail {
    padding: 12px 16px;
    overflow-y: auto;
    height: 100%;
  }

  h2 {
    margin: 0 0 8px;
    font-size: 16px;
  }

  h3 {
    margin: 16px 0 8px;
    font-size: 13px;
  }

  .meta {
    font-size: 12px;
    opacity: 0.85;
  }

  .err {
    background: #450a0a;
    padding: 8px;
    border-radius: 4px;
    font-size: 11px;
    overflow-x: auto;
  }

  .steps {
    margin: 0;
    padding-left: 20px;
    font-size: 12px;
  }

  .steps li {
    margin-bottom: 8px;
  }

  .steps li.fail {
    color: #fca5a5;
  }

  .sub {
    opacity: 0.7;
    font-size: 11px;
  }
</style>
