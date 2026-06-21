<script>
  import AuthGate from "./lib/AuthGate.svelte";
  import PaneTree from "./lib/PaneTree.svelte";
  import TabBar from "./lib/TabBar.svelte";
  import TemplateModal from "./lib/TemplateModal.svelte";
  import QuickOpen from "./lib/QuickOpen.svelte";
  import ThemePicker from "./lib/ThemePicker.svelte";
  import ModelStatusIndicator from "./lib/ModelStatusIndicator.svelte";
  import HelpPanel from "./lib/HelpPanel.svelte";
  import MobilePaneNav from "./lib/MobilePaneNav.svelte";
  import { workspace } from "./lib/stores/workspace.svelte.js";
  import { handleGlobalKeydown } from "./lib/shortcuts.js";
  import { createMobileQuery, createPaneSwipe } from "./lib/mobileLayout.js";
  import { onMount } from "svelte";

  let isMobile = $state(false);
  let treeHostEl = $state(null);

  let tabPanes = $derived(workspace.activeTab ? workspace.tabPanes() : []);
  let activePaneId = $derived(workspace.activeTab?.activePaneId ?? null);

  const paneSwipe = createPaneSwipe((delta) => workspace.switchPaneByDelta(delta));

  onMount(() => {
    const stopQuery = createMobileQuery((matches) => {
      isMobile = matches;
    });
    return stopQuery;
  });

  $effect(() => {
    const el = treeHostEl;
    if (!el || !isMobile) return;

    const opts = { passive: false };
    el.addEventListener("touchstart", paneSwipe.onStart, opts);
    el.addEventListener("touchmove", paneSwipe.onMove, opts);
    el.addEventListener("touchend", paneSwipe.onEnd, opts);
    el.addEventListener("touchcancel", paneSwipe.onCancel, opts);

    return () => {
      el.removeEventListener("touchstart", paneSwipe.onStart);
      el.removeEventListener("touchmove", paneSwipe.onMove);
      el.removeEventListener("touchend", paneSwipe.onEnd);
      el.removeEventListener("touchcancel", paneSwipe.onCancel);
    };
  });
</script>

<svelte:window onkeydown={handleGlobalKeydown} />

<AuthGate>
<div class="workspace" class:mobile={isMobile}>
  <header class="topbar">
    <div class="brand">
      <span class="logo">◈</span>
      <span>HiveSpan</span>
      <span class="tag">BridgeSpace</span>
    </div>
    <TabBar />
    <div class="topbar-right">
      <button
        type="button"
        class="reset-layout"
        onclick={() => workspace.resetLayout()}
        title="Скинути розкладку поточної вкладки"
      >
        ↺ Layout
      </button>
      <ThemePicker />
      <HelpPanel />
      <ModelStatusIndicator />
    </div>
  </header>

  <main
    class="tree-host"
    class:mobile-layout={isMobile}
    bind:this={treeHostEl}
  >
    {#if workspace.activeTab}
      {#key workspace.activeTab.id}
        <PaneTree node={workspace.activeTab.root} />
      {/key}
    {/if}
    {#if isMobile}
      <MobilePaneNav
        panes={tabPanes}
        {activePaneId}
        onSelect={(paneId) => workspace.setActivePane(paneId)}
        onStep={(delta) => workspace.switchPaneByDelta(delta)}
        onChangeType={(paneId, paneType) => workspace.setPaneType(paneId, paneType)}
      />
    {/if}
  </main>
</div>

<TemplateModal />
<QuickOpen />
</AuthGate>

<style>
  .workspace {
    height: 100%;
    display: flex;
    flex-direction: column;
    padding: 10px;
    gap: 8px;
    background: var(--bg-deep);
  }

  .topbar {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 2px 4px 0;
  }

  .topbar-right {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-left: auto;
    flex-shrink: 0;
  }

  .reset-layout {
    font-size: 0.72rem;
    padding: 4px 10px;
    color: var(--text-muted);
  }

  .reset-layout:hover {
    color: var(--accent);
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 600;
    font-size: 1.05rem;
    flex-shrink: 0;
  }

  .logo {
    color: var(--accent);
    font-size: 1.25rem;
  }

  .tag {
    font-size: 0.7rem;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-muted);
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: 999px;
  }

  .tree-host {
    flex: 1;
    min-height: 0;
    display: flex;
    position: relative;
  }

  .tree-host.mobile-layout {
    touch-action: pan-y;
  }

  .tree-host > :global(*:first-child) {
    flex: 1;
    min-width: 0;
    min-height: 0;
  }

  @media (max-width: 768px) {
    .workspace.mobile {
      padding: 0;
      padding-top: env(safe-area-inset-top, 0px);
      gap: 0;
    }

    .topbar {
      display: flex;
      flex-direction: row;
      flex-wrap: nowrap;
      align-items: center;
      gap: 4px;
      padding: 4px 8px;
      min-height: 36px;
      background: var(--bg-panel);
      border-bottom: 1px solid var(--border);
      flex-shrink: 0;
    }

    .brand {
      flex: 0 0 auto;
    }

    .brand span:not(.logo) {
      display: none;
    }

    .brand .logo {
      font-size: 1rem;
      line-height: 1;
    }

    .topbar :global(.tabbar) {
      flex: 1 1 auto;
      min-width: 0;
      width: auto;
      padding: 0;
      -webkit-overflow-scrolling: touch;
      scroll-snap-type: x proximity;
    }

    .topbar-right {
      flex: 0 0 auto;
      gap: 2px;
      margin-left: 0;
    }

    .reset-layout {
      width: 32px;
      height: 32px;
      min-height: 32px;
      padding: 0;
      font-size: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      border-radius: 8px;
    }

    .reset-layout::before {
      content: "↺";
      font-size: 0.95rem;
    }

    .tree-host {
      padding: 4px;
      padding-bottom: 0;
    }
  }
</style>
