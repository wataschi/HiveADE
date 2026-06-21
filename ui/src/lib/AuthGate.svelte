<script>
  import { onMount } from "svelte";

  let { children } = $props();

  let ready = $state(false);
  let required = $state(false);
  let password = $state("");
  let error = $state("");
  let loading = $state(false);
  let inputEl = $state(null);

  onMount(() => {
    checkAuth();
  });

  $effect(() => {
    if (required && !ready && inputEl) {
      inputEl.focus();
    }
  });

  async function checkAuth() {
    try {
      const res = await fetch("/api/auth/status", { credentials: "include" });
      if (!res.ok) {
        error = `Сервер недоступний (HTTP ${res.status})`;
        ready = false;
        return;
      }
      const data = await res.json();
      required = data.required === true;
      ready = !required || data.authenticated === true;
    } catch {
      error = "Не вдалося з'єднатися з сервером";
      ready = false;
    }
  }

  async function submit(e) {
    e.preventDefault();
    error = "";
    loading = true;
    try {
      const res = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (!res.ok) {
        error = "Невірний пароль";
        password = "";
        return;
      }
      ready = true;
      password = "";
    } catch {
      error = "Помилка з'єднання";
    } finally {
      loading = false;
    }
  }
</script>

{#if !ready && required}
  <div class="gate">
    <form class="card" onsubmit={submit}>
      <div class="logo">◈</div>
      <h1>HiveSpan</h1>
      <p class="hint">Введіть пароль для доступу</p>
      <input
        bind:this={inputEl}
        type="password"
        bind:value={password}
        placeholder="Пароль"
        autocomplete="current-password"
        disabled={loading}
      />
      {#if error}
        <p class="error">{error}</p>
      {/if}
      <button type="submit" disabled={loading || !password.trim()}>Увійти</button>
    </form>
  </div>
{:else if ready}
  {@render children()}
{:else if error}
  <div class="gate">
    <div class="card">
      <div class="logo">◈</div>
      <h1>HiveSpan</h1>
      <p class="error">{error}</p>
      <p class="hint">Перевірте ORCHESTRATOR_HOST на сервісі ui та статус orchestrator у Railway.</p>
      <button type="button" onclick={checkAuth}>Спробувати знову</button>
    </div>
  </div>
{:else}
  <div class="gate">
    <p class="hint">Завантаження…</p>
  </div>
{/if}

<style>
  .gate {
    height: 100%;
    display: grid;
    place-items: center;
    background: var(--bg-deep);
    padding: 24px;
  }

  .card {
    width: min(360px, 100%);
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 28px 24px;
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    text-align: center;
  }

  .logo {
    font-size: 2rem;
    color: var(--accent);
  }

  h1 {
    margin: 0;
    font-size: 1.4rem;
  }

  .hint {
    margin: 0;
    color: var(--text-muted);
    font-size: 0.9rem;
  }

  input {
    padding: 10px 12px;
    border-radius: var(--radius);
    border: 1px solid var(--border);
    background: var(--bg-elevated);
  }

  button {
    padding: 10px 12px;
    border-radius: var(--radius);
    border: none;
    background: var(--accent-dim);
    color: #04120d;
    font-weight: 600;
    cursor: pointer;
  }

  button:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .error {
    margin: 0;
    color: var(--danger);
    font-size: 0.85rem;
  }
</style>
