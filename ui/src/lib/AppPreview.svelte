<script>
  /**
   * Кнопки ▶ (відкрити / перезапустити) та ■ (зупинити) + модальне превʼю.
   */
  import {
    clearServerStopped,
    fetchIsServerRunning,
    markServerStopped,
    startManagedServer,
    stopManagedServer,
  } from "./appPreview.js";
  import { previewSession } from "./stores/previewSession.svelte.js";
  import ResizeHandle from "./ResizeHandle.svelte";
  import {
    clampPreviewHeight,
    clampPreviewWidth,
    DEFAULT_PREVIEW_H,
    DEFAULT_PREVIEW_W,
    readPreviewModalSize,
    resetPreviewModalSize,
    savePreviewModalSize,
  } from "./previewModalResize.js";
  import { onMount } from "svelte";

  let {
    url = "",
    serverId = "",
    title = "Превʼю додатку",
    startArgs = null,
    stopped = false,
  } = $props();

  let modalOpen = $state(false);
  let loaded = $state(false);
  let refreshNonce = $state(0);
  let stopping = $state(false);
  let starting = $state(false);
  let actionError = $state("");
  let serverRunning = $state(null);
  let liveUrl = $state("");
  let liveServerId = $state("");
  let modalEl = $state(null);
  let modalWidth = $state(DEFAULT_PREVIEW_W);
  let modalHeight = $state(DEFAULT_PREVIEW_H);

  onMount(() => {
    const size = readPreviewModalSize();
    modalWidth = size.width;
    modalHeight = size.height;
  });

  function resizeModalWidth(clientX) {
    if (!modalEl) return;
    const rect = modalEl.getBoundingClientRect();
    modalWidth = clampPreviewWidth(clientX - rect.left + 8);
  }

  function resizeModalHeight(_clientX, clientY) {
    if (!modalEl) return;
    const rect = modalEl.getBoundingClientRect();
    modalHeight = clampPreviewHeight(clientY - rect.top + 8);
  }

  function persistModalSize() {
    savePreviewModalSize(modalWidth, modalHeight);
  }

  function resetModalSize() {
    modalWidth = DEFAULT_PREVIEW_W;
    modalHeight = DEFAULT_PREVIEW_H;
    resetPreviewModalSize();
  }

  $effect(() => {
    liveUrl = url;
    liveServerId = serverId;
    actionError = "";
    serverRunning = stopped ? false : null;
    if (serverId && !stopped) {
      refreshRunningState(serverId);
    }
  });

  $effect(() => {
    void previewSession.generation;
    if (!modalOpen) return;
    const id = liveServerId || serverId;
    if (id && previewSession.isSuperseded("server", id)) closeModal();
  });

  async function refreshRunningState(id) {
    serverRunning = await fetchIsServerRunning(id);
  }

  const showControls = $derived(Boolean(startArgs?.cmd));
  const showStop = $derived(serverRunning === true);

  const frameSrc = $derived.by(() => {
    void refreshNonce;
    const base = String(liveUrl ?? "").trim();
    if (!base) return "";
    return base.includes("?") ? `${base}&_r=${refreshNonce}` : `${base}?_r=${refreshNonce}`;
  });

  async function ensureRunning() {
    if (!startArgs?.cmd) throw new Error("немає параметрів запуску сервера");
    if (liveServerId && serverRunning === true) return;
    if (liveServerId && !stopped && serverRunning === null) {
      const running = await fetchIsServerRunning(liveServerId);
      if (running) {
        serverRunning = true;
        return;
      }
    }
    starting = true;
    try {
      const preview = await startManagedServer(startArgs);
      liveUrl = preview.url;
      liveServerId = preview.serverId;
      clearServerStopped(preview.serverId);
      serverRunning = true;
    } finally {
      starting = false;
    }
  }

  async function openModal() {
    if (!showControls || starting) return;
    actionError = "";
    loaded = false;
    try {
      await ensureRunning();
      modalOpen = true;
    } catch (e) {
      actionError = String(e.message || e);
      modalOpen = true;
    }
  }

  function closeModal() {
    modalOpen = false;
  }

  function onModalKeydown(e) {
    if (e.key === "Escape") closeModal();
  }

  function refresh() {
    loaded = false;
    refreshNonce += 1;
  }

  function onLoad() {
    loaded = true;
  }

  function openTab() {
    if (!liveUrl) return;
    window.open(liveUrl, "_blank", "noopener,noreferrer");
  }

  async function stopServer() {
    const id = liveServerId || serverId;
    if (!id || stopping || serverRunning !== true) return;
    stopping = true;
    actionError = "";
    try {
      await stopManagedServer(id);
      serverRunning = false;
      markServerStopped(id);
      modalOpen = false;
    } catch (e) {
      actionError = String(e.message || e);
    } finally {
      stopping = false;
    }
  }
</script>

{#if showControls}
  <div class="server-controls-wrap">
    <span class="server-controls">
      <button
        type="button"
        class="icon-btn play"
        onclick={openModal}
        disabled={starting}
        title={serverRunning === false ? "Перезапустити та відкрити" : "Відкрити додаток"}
        aria-label="Відкрити додаток"
      >
        {starting ? "…" : "▶"}
      </button>
      {#if showStop}
        <button
          type="button"
          class="icon-btn stop"
          onclick={stopServer}
          disabled={stopping}
          title="Зупинити сервер"
          aria-label="Зупинити сервер"
        >
          ■
        </button>
      {/if}
    </span>
    {#if actionError && !modalOpen}
      <span class="action-err" title={actionError}>!</span>
    {/if}
  </div>
{/if}

<svelte:window onkeydown={modalOpen ? onModalKeydown : undefined} />

{#if modalOpen}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="backdrop" onclick={closeModal}>
    <div
      class="modal"
      bind:this={modalEl}
      style:width="{modalWidth}px"
      style:height="{modalHeight}px"
      role="dialog"
      tabindex="-1"
      aria-modal="true"
      aria-label={title}
      onclick={(e) => e.stopPropagation()}
    >
      <div class="modal-head">
        <strong class="modal-title">{title}</strong>
        <span class="toolbar-actions">
          {#if liveUrl && !actionError}
            <button type="button" class="mini" onclick={refresh} title="Оновити">↻</button>
            <button type="button" class="mini" onclick={openTab} title="Нова вкладка">↗</button>
          {/if}
          {#if showStop}
            <button type="button" class="mini stop" onclick={stopServer} disabled={stopping} title="Зупинити">
              ■
            </button>
          {/if}
          <button type="button" class="mini close" onclick={closeModal} title="Закрити">✕</button>
        </span>
      </div>
      <div class="modal-body">
        {#if actionError}
          <div class="modal-error">
            <p class="err-title">Не вдалося відкрити додаток</p>
            <pre>{actionError}</pre>
          </div>
        {:else if starting}
          <p class="loading muted">Запуск сервера…</p>
        {:else if !frameSrc}
          <p class="loading muted">Немає URL превʼю</p>
        {:else}
          {#if !loaded}
            <p class="loading muted">Завантаження…</p>
          {/if}
          <iframe
            class="frame"
            class:ready={loaded}
            src={frameSrc}
            {title}
            sandbox="allow-scripts allow-same-origin allow-forms allow-modals allow-popups"
            referrerpolicy="same-origin"
            onload={onLoad}
          ></iframe>
        {/if}
      </div>
      {#if liveUrl && !actionError}
        <div class="modal-foot">
          <a class="url-link muted" href={liveUrl} target="_blank" rel="noopener noreferrer">{liveUrl}</a>
        </div>
      {/if}
      <div class="modal-resize-e" aria-hidden="true">
        <ResizeHandle
          direction="col"
          onDrag={resizeModalWidth}
          onDragEnd={persistModalSize}
          onDoubleClick={resetModalSize}
        />
      </div>
      <div class="modal-resize-s" aria-hidden="true">
        <ResizeHandle
          direction="row"
          onDrag={resizeModalHeight}
          onDragEnd={persistModalSize}
          onDoubleClick={resetModalSize}
        />
      </div>
    </div>
  </div>
{/if}

<style>
  .server-controls-wrap {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    margin-left: auto;
    flex-shrink: 0;
  }
  .server-controls {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .icon-btn {
    width: 26px;
    height: 26px;
    display: grid;
    place-items: center;
    padding: 0;
    border-radius: 5px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text-muted);
    cursor: pointer;
    font-size: 0.72rem;
    line-height: 1;
  }
  .icon-btn:hover:not(:disabled) {
    border-color: var(--accent-dim);
    color: var(--text);
  }
  .icon-btn.play:hover:not(:disabled) {
    color: var(--accent);
    background: color-mix(in srgb, var(--accent) 14%, var(--bg-deep));
  }
  .icon-btn.stop:hover:not(:disabled) {
    color: var(--danger, #f87171);
    border-color: color-mix(in srgb, var(--danger, #f87171) 40%, var(--border));
  }
  .icon-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  .action-err {
    color: var(--danger, #f87171);
    font-size: 0.75rem;
  }
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 100;
    background: rgba(0, 0, 0, 0.55);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 12px;
  }
  .modal {
    position: relative;
    max-width: 96vw;
    max-height: 88vh;
    display: flex;
    flex-direction: column;
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    box-shadow: 0 18px 60px rgba(0, 0, 0, 0.5);
    overflow: hidden;
  }
  .modal-resize-e {
    position: absolute;
    top: 0;
    right: -4px;
    bottom: 0;
    width: 8px;
    z-index: 4;
    display: flex;
    align-items: center;
  }
  .modal-resize-s {
    position: absolute;
    left: 0;
    right: 0;
    bottom: -4px;
    height: 8px;
    z-index: 4;
    display: flex;
    justify-content: center;
  }
  .modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    padding: 12px 16px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }
  .modal-title {
    font-size: 0.85rem;
    color: var(--accent);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .toolbar-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
  }
  .mini {
    font-size: 0.72rem;
    padding: 4px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text-muted);
    cursor: pointer;
  }
  .mini:hover:not(:disabled) {
    color: var(--text);
    border-color: var(--accent-dim);
  }
  .mini.stop:hover:not(:disabled) {
    color: var(--danger, #f87171);
  }
  .mini.close:hover {
    color: var(--danger, #f87171);
  }
  .mini:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  .modal-body {
    position: relative;
    flex: 1;
    min-height: 0;
    background: #fff;
  }
  .modal-error {
    padding: 24px;
    color: var(--text);
    background: var(--bg-deep);
    height: 100%;
    box-sizing: border-box;
  }
  .err-title {
    margin: 0 0 8px;
    color: var(--danger, #f87171);
    font-size: 0.9rem;
  }
  .modal-error pre {
    margin: 0;
    font-size: 0.75rem;
    white-space: pre-wrap;
    color: var(--text-muted);
  }
  .loading {
    position: absolute;
    inset: 0;
    display: grid;
    place-items: center;
    margin: 0;
    font-size: 0.8rem;
    pointer-events: none;
    z-index: 1;
  }
  .frame {
    width: 100%;
    height: 100%;
    border: 0;
    display: block;
    opacity: 0;
    transition: opacity 0.2s ease;
  }
  .frame.ready {
    opacity: 1;
  }
  .modal-foot {
    flex-shrink: 0;
    padding: 6px 16px 10px;
    border-top: 1px solid var(--border);
  }
  .url-link {
    display: block;
    font-size: 0.68rem;
    font-family: var(--font-mono);
    text-decoration: none;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .url-link:hover {
    color: var(--accent);
  }
</style>
