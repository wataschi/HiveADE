<script>
  import { THEMES } from "./themes.js";
  import { themeStore } from "./stores/theme.svelte.js";

  const darkThemes = THEMES.filter((t) => t.kind === "dark");
  const lightThemes = THEMES.filter((t) => t.kind === "light");
</script>

<div class="picker">
  <button
    type="button"
    class="cycle"
    title="Наступна тема"
    onclick={() => themeStore.cycle()}
  >◐</button>
  <select
    value={themeStore.themeId}
    onchange={(e) => themeStore.set(e.currentTarget.value)}
    aria-label="Тема"
  >
    <optgroup label="Dark">
      {#each darkThemes as t (t.id)}
        <option value={t.id}>{t.name}</option>
      {/each}
    </optgroup>
    <optgroup label="Light">
      {#each lightThemes as t (t.id)}
        <option value={t.id}>{t.name}</option>
      {/each}
    </optgroup>
  </select>
</div>

<style>
  .picker {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .cycle {
    font-size: 0.8rem;
    padding: 3px 8px;
    color: var(--text-muted);
  }

  .cycle:hover {
    color: var(--accent);
  }

  select {
    font-size: 0.72rem;
    padding: 4px 6px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--bg-elevated);
    color: var(--text);
    max-width: 130px;
  }

  @media (max-width: 768px) {
    .picker select {
      display: none;
    }

    .cycle {
      width: 32px;
      height: 32px;
      min-height: 32px;
      padding: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      border-radius: 8px;
      font-size: 0.95rem;
    }
  }
</style>
