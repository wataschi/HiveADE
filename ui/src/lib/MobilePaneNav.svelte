<script>
  import { PANES, PANE_TYPES } from "./paneRegistry.js";

  let {
    panes = [],
    activePaneId = null,
    onSelect = () => {},
    onStep = () => {},
    onChangeType = () => {},
  } = $props();

  let activeIndex = $derived(panes.findIndex((p) => p.id === activePaneId));
  let activePane = $derived(panes[activeIndex] ?? null);
  let activeLabel = $derived(
    activePane ? (PANES[activePane.pane]?.label ?? activePane.pane) : "",
  );

  function changeType(event) {
    if (!activePane) return;
    onChangeType(activePane.id, event.currentTarget.value);
  }
</script>

{#if activePane}
  <nav class="pane-nav" aria-label="Панелі вкладки">
    <select
      class="pane-type"
      value={activePane.pane}
      onchange={changeType}
      aria-label="Тип панелі: {activeLabel}"
    >
      {#each PANE_TYPES as pt (pt)}
        <option value={pt}>{PANES[pt].label}</option>
      {/each}
    </select>

    {#if panes.length > 1}
      <span class="nav-spacer"></span>
      <button
        type="button"
        class="step-btn"
        aria-label="Попередня панель"
        onclick={() => onStep(-1)}
      >
        ‹
      </button>
      <div class="pane-nav-dots" role="tablist" aria-label="{activeLabel}">
        {#each panes as pane, i (pane.id)}
          <button
            type="button"
            role="tab"
            class="dot"
            class:active={pane.id === activePaneId}
            aria-label="{PANES[pane.pane]?.label ?? pane.pane} ({i + 1})"
            aria-selected={pane.id === activePaneId}
            onclick={() => onSelect(pane.id)}
          ></button>
        {/each}
      </div>
      <button
        type="button"
        class="step-btn"
        aria-label="Наступна панель"
        onclick={() => onStep(1)}
      >
        ›
      </button>
    {/if}
  </nav>
{/if}

<style>
  .pane-nav {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 5;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 12px calc(6px + env(safe-area-inset-bottom, 0px));
    background: color-mix(in srgb, var(--bg-deep) 94%, transparent);
    backdrop-filter: blur(8px);
    -webkit-backdrop-filter: blur(8px);
    border-top: 1px solid var(--border);
    pointer-events: none;
  }

  .pane-type,
  .pane-nav-dots,
  .step-btn {
    pointer-events: auto;
  }

  .pane-type {
    flex: 0 1 auto;
    max-width: 42%;
    font-size: 0.68rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
    background: var(--bg-elevated);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 8px;
    cursor: pointer;
    min-height: 32px;
  }

  .pane-type:focus {
    outline: 1px solid var(--accent-dim);
  }

  .pane-type option {
    background: var(--bg-elevated);
    color: var(--text);
    text-transform: none;
    letter-spacing: normal;
    font-weight: 500;
  }

  .nav-spacer {
    flex: 1;
    min-width: 4px;
  }

  .step-btn {
    flex: 0 0 auto;
    width: 28px;
    height: 28px;
    padding: 0;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--bg-elevated);
    color: var(--text-muted);
    font-size: 1rem;
    line-height: 1;
  }

  .step-btn:hover {
    color: var(--accent);
    border-color: var(--accent-dim);
  }

  .pane-nav-dots {
    display: flex;
    gap: 6px;
    align-items: center;
    flex: 0 0 auto;
  }

  .dot {
    width: 6px;
    height: 6px;
    padding: 0;
    border: none;
    border-radius: 999px;
    background: var(--border);
    transition: width 0.15s ease, background 0.15s ease;
  }

  .dot.active {
    width: 14px;
    background: var(--accent-dim);
  }
</style>
