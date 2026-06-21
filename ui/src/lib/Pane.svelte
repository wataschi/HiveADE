<script>
  import { PANES, PANE_TYPES } from "./paneRegistry.js";
  import { workspace, MAX_PANES } from "./stores/workspace.svelte.js";

  let { node } = $props();

  let active = $derived(workspace.activeTab?.activePaneId === node.id);
  let PaneComponent = $derived(PANES[node.pane]?.component ?? null);
  let canSplit = $derived(workspace.paneCount() < MAX_PANES);

  function activate() {
    if (!active) workspace.setActivePane(node.id);
  }

  function changeType(event) {
    workspace.setPaneType(node.id, event.currentTarget.value);
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
<div class="pane" class:active onpointerdown={activate}>
  <div class="pane-bar">
    <select class="pane-type" value={node.pane} onchange={changeType} aria-label="Тип панелі">
      {#each PANE_TYPES as pt (pt)}
        <option value={pt}>{PANES[pt].label}</option>
      {/each}
    </select>
    <span class="spacer"></span>
    <button
      type="button"
      class="ctrl"
      title="Розділити вертикально (Ctrl+D)"
      disabled={!canSplit}
      onclick={() => workspace.splitPane(node.id, "h")}
    >⫿</button>
    <button
      type="button"
      class="ctrl"
      title="Розділити горизонтально (Ctrl+Shift+D)"
      disabled={!canSplit}
      onclick={() => workspace.splitPane(node.id, "v")}
    >⫽</button>
    <button
      type="button"
      class="ctrl close"
      title="Закрити панель"
      onclick={() => workspace.closePane(node.id)}
    >✕</button>
  </div>
  <div class="pane-content">
    {#if PaneComponent}
      <PaneComponent paneNode={node} />
    {:else}
      <p class="muted" style="padding: 12px">Невідома панель: {node.pane}</p>
    {/if}
  </div>
</div>

<style>
  .pane {
    height: 100%;
    width: 100%;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--bg-panel);
    overflow: hidden;
  }

  .pane.active {
    border-color: var(--accent-dim);
  }

  .pane-bar {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 2px 6px;
    background: var(--bg-elevated);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .pane-type {
    font-size: 0.68rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
    background: transparent;
    border: none;
    padding: 2px 4px;
    cursor: pointer;
  }

  .pane-type:focus {
    outline: 1px solid var(--border);
    border-radius: 4px;
  }

  .pane-type option {
    background: var(--bg-elevated);
    color: var(--text);
  }

  .spacer {
    flex: 1;
  }

  .ctrl {
    border: none;
    background: transparent;
    color: var(--text-muted);
    font-size: 0.72rem;
    padding: 2px 5px;
    border-radius: 4px;
    line-height: 1;
  }

  .ctrl:hover:not(:disabled) {
    background: var(--bg-deep);
    color: var(--text);
  }

  .ctrl.close:hover {
    color: var(--danger);
  }

  .pane-content {
    flex: 1;
    min-height: 0;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }

  .pane-content :global(> *) {
    flex: 1;
    min-height: 0;
  }

  /* Panels render their own .panel frame — strip it inside a pane. */
  .pane-content :global(.panel) {
    border: none;
    border-radius: 0;
  }

  @media (max-width: 768px) {
    /* Тип панелі — у MobilePaneNav; pane-bar лише з’їдає висоту */
    .pane-bar {
      display: none;
    }
  }
</style>
