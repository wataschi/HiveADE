<script>
  import { workspace, TAB_COLORS } from "./stores/workspace.svelte.js";
  import { ui } from "./stores/ui.svelte.js";

  let editingId = $state(null);
  let editingName = $state("");
  let colorMenuId = $state(null);

  function startRename(tab) {
    editingId = tab.id;
    editingName = tab.name;
  }

  function commitRename() {
    if (editingId) workspace.renameTab(editingId, editingName);
    editingId = null;
  }

  function renameKeydown(e) {
    if (e.key === "Enter") commitRename();
    if (e.key === "Escape") editingId = null;
  }

  function pickColor(tabId, color) {
    workspace.setTabColor(tabId, color);
    colorMenuId = null;
  }
</script>

<div class="tabbar" role="tablist">
  {#each workspace.tabs as tab, i (tab.id)}
    <div
      class="tab"
      class:active={tab.id === workspace.activeTabId}
      role="tab"
      tabindex="0"
      aria-selected={tab.id === workspace.activeTabId}
      onclick={() => workspace.setActiveTab(tab.id)}
      onkeydown={(e) => e.key === "Enter" && workspace.setActiveTab(tab.id)}
      ondblclick={() => startRename(tab)}
      style:--tab-color={tab.color}
    >
      <button
        type="button"
        class="dot"
        title="Колір вкладки"
        aria-label="Колір вкладки"
        onclick={(e) => {
          e.stopPropagation();
          colorMenuId = colorMenuId === tab.id ? null : tab.id;
        }}
      ></button>
      {#if editingId === tab.id}
        <!-- svelte-ignore a11y_autofocus -->
        <input
          class="rename"
          bind:value={editingName}
          onblur={commitRename}
          onkeydown={renameKeydown}
          autofocus
        />
      {:else}
        <span class="name">{tab.name}</span>
        <span class="idx">{i + 1}</span>
      {/if}
      <button
        type="button"
        class="close"
        title="Закрити вкладку (Ctrl+W)"
        onclick={(e) => {
          e.stopPropagation();
          workspace.closeTab(tab.id);
        }}
      >✕</button>
      {#if colorMenuId === tab.id}
        <div class="color-menu">
          {#each TAB_COLORS as c (c)}
            <button
              type="button"
              class="swatch"
              style:background={c}
              aria-label="Колір {c}"
              onclick={(e) => {
                e.stopPropagation();
                pickColor(tab.id, c);
              }}
            ></button>
          {/each}
        </div>
      {/if}
    </div>
  {/each}
  <button
    type="button"
    class="new-tab"
    title="Нова вкладка (Ctrl+T)"
    onclick={() => ui.openTemplateModal()}
  >+</button>
</div>

<style>
  .tabbar {
    display: flex;
    align-items: center;
    gap: 4px;
    min-width: 0;
    overflow-x: auto;
    padding: 2px;
  }

  .tab {
    position: relative;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 4px 8px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--bg-panel);
    font-size: 0.75rem;
    cursor: pointer;
    user-select: none;
    white-space: nowrap;
    border-bottom: 2px solid var(--border);
  }

  .tab.active {
    border-bottom-color: var(--tab-color);
    background: var(--bg-elevated);
  }

  .dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: var(--tab-color);
    border: none;
    padding: 0;
    flex-shrink: 0;
  }

  .name {
    max-width: 130px;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .idx {
    font-size: 0.6rem;
    color: var(--text-muted);
  }

  .rename {
    width: 110px;
    font-size: 0.75rem;
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 1px 4px;
  }

  .close {
    border: none;
    background: transparent;
    color: var(--text-muted);
    font-size: 0.65rem;
    padding: 1px 3px;
    border-radius: 3px;
  }

  .close:hover {
    color: var(--danger);
    background: var(--bg-deep);
  }

  .new-tab {
    padding: 2px 9px;
    font-size: 0.85rem;
    color: var(--text-muted);
    border-radius: 6px;
    flex-shrink: 0;
  }

  .new-tab:hover {
    color: var(--accent);
  }

  .color-menu {
    position: absolute;
    top: calc(100% + 4px);
    left: 0;
    z-index: 50;
    display: flex;
    gap: 4px;
    padding: 6px;
    background: var(--bg-elevated);
    border: 1px solid var(--border);
    border-radius: 6px;
    box-shadow: 0 8px 22px rgba(0, 0, 0, 0.45);
  }

  .swatch {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    border: 1px solid var(--border);
    padding: 0;
  }

  @media (max-width: 768px) {
    .tabbar {
      gap: 4px;
    }

    .tab {
      scroll-snap-align: start;
      min-height: 32px;
      padding: 4px 8px;
      font-size: 0.75rem;
      border-radius: 8px;
      gap: 4px;
    }

    .dot {
      display: none;
    }

    .idx {
      display: none;
    }

    .name {
      max-width: 72px;
    }

    .close {
      min-width: 22px;
      min-height: 22px;
      font-size: 0.7rem;
      padding: 0;
    }

    .new-tab {
      min-width: 32px;
      min-height: 32px;
      padding: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      border-radius: 8px;
      font-size: 0.9rem;
      scroll-snap-align: end;
    }
  }
</style>
