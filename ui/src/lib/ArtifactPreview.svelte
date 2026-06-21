<script>
  /**
   * Instant HTML artifact preview (render_web_app) — iframe у модалці.
   */
  import { normalizeArtifactUrl, probeArtifactUrl } from "./artifactPreview.js";
  import { portal } from "./portal.js";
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

  const LOAD_TIMEOUT_MS = 12_000;

  let {
    url = "",
    appId = "",
    title = "Додаток",
    path = "",
    verified = true,
    degraded = false,
    previewReady = true,
    onFixError = null,
  } = $props();

  let modalOpen = $state(false);
  let loaded = $state(false);
  let refreshNonce = $state(0);
  let runtimeError = $state("");
  let loadError = $state("");
  let probing = $state(false);
  let lastGeneration = $state(-1);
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

  const displayUrl = $derived(normalizeArtifactUrl(url));
  const frameSrc = $derived.by(() => {
    void refreshNonce;
    if (!displayUrl) return "";
    return normalizeArtifactUrl(url, refreshNonce);
  });

  $effect(() => {
    if (!modalOpen) return;
    const gen = previewSession.generation;
    if (previewSession.isSuperseded("artifact", appId)) {
      closeModal();
      return;
    }
    if (lastGeneration >= 0 && gen !== lastGeneration) {
      refresh();
    }
    lastGeneration = gen;
  });

  $effect(() => {
    if (!modalOpen || !frameSrc || loadError) return;
    const timer = setTimeout(() => {
      if (!loaded && !loadError) {
        loadError =
          "Завантаження занадто довге. Artifact може бути видалено — попросіть агента знову bundle_web_app.";
      }
    }, LOAD_TIMEOUT_MS);
    return () => clearTimeout(timer);
  });

  function onWindowMessage(event) {
    if (event.origin !== window.location.origin) return;
    const data = event.data;
    if (!data || data.type !== "artifact-error") return;
    runtimeError = String(data.message || "Помилка в додатку");
    loaded = true;
  }

  $effect(() => {
    window.addEventListener("message", onWindowMessage);
    return () => window.removeEventListener("message", onWindowMessage);
  });

  async function openModal() {
    runtimeError = "";
    loadError = "";
    loaded = false;
    probing = true;
    lastGeneration = previewSession.generation;
    refreshNonce += 1;
    modalOpen = true;

    const probe = await probeArtifactUrl(url);
    probing = false;
    if (!probe.ok) {
      loadError = probe.error;
      loaded = true;
    }
  }

  function closeModal() {
    modalOpen = false;
    loadError = "";
    runtimeError = "";
    loaded = false;
  }

  function onModalKeydown(e) {
    if (e.key === "Escape") closeModal();
  }

  function refresh() {
    loaded = false;
    loadError = "";
    runtimeError = "";
    refreshNonce += 1;
  }

  function onLoad() {
    loaded = true;
  }

  function openTab() {
    if (!displayUrl) return;
    window.open(frameSrc || displayUrl, "_blank", "noopener,noreferrer");
  }

  function fixWithAi() {
    const err = runtimeError || loadError;
    if (!err || typeof onFixError !== "function") return;
    onFixError(err, { appId, url: displayUrl, title });
    closeModal();
  }
</script>

{#if url && !previewSession.isArtifactRetired(appId) && (previewReady || verified || degraded)}
  <div class="artifact-controls-wrap">
    {#if path}
      <span class="project-path" title="Workspace-проєкт">{path}</span>
    {/if}
    <button
      type="button"
      class="icon-btn play"
      onclick={openModal}
      title={
        degraded && !verified
          ? "Відкрити (best-effort після verify)"
          : !verified
            ? "Відкрити (verify ще не пройшов)"
            : "Відкрити додаток"
      }
      aria-label="Відкрити додаток"
    >
      ▶
    </button>
  </div>
{/if}

<svelte:window onkeydown={modalOpen ? onModalKeydown : undefined} />

{#if modalOpen}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="backdrop" use:portal onclick={closeModal}>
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
          {#if displayUrl && !loadError}
            <button type="button" class="mini" onclick={refresh} title="Оновити">↻</button>
            <button type="button" class="mini" onclick={openTab} title="Нова вкладка">↗</button>
          {/if}
          <button type="button" class="mini close" onclick={closeModal} title="Закрити">✕</button>
        </span>
      </div>
      <div class="modal-body">
        {#if loadError || runtimeError}
          <div class="modal-error">
            <p class="err-title">{loadError ? "Не вдалося відкрити" : "Помилка в додатку"}</p>
            <pre>{loadError || runtimeError}</pre>
            {#if onFixError}
              <button type="button" class="fix-btn" onclick={fixWithAi}>
                Виправити помилку за допомогою ШІ
              </button>
            {/if}
            <button type="button" class="fix-btn secondary" onclick={closeModal}>Закрити</button>
          </div>
        {:else if probing || (!loaded && frameSrc)}
          <p class="loading muted">{probing ? "Перевірка…" : "Завантаження…"}</p>
        {:else if !frameSrc}
          <p class="loading muted">Немає URL artifact</p>
        {/if}
        {#if frameSrc && !loadError}
          {#key refreshNonce}
            <iframe
              class="frame"
              class:ready={loaded && !probing}
              src={frameSrc}
              {title}
              sandbox="allow-scripts allow-same-origin allow-forms allow-modals allow-popups"
              referrerpolicy="no-referrer"
              onload={onLoad}
            ></iframe>
          {/key}
        {/if}
      </div>
      {#if displayUrl}
        <div class="modal-foot">
          <a class="url-link muted" href={frameSrc || displayUrl} target="_blank" rel="noopener noreferrer"
            >{displayUrl}</a
          >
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
  .artifact-controls-wrap {
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
    margin-left: auto;
    flex-shrink: 0;
  }
  .project-path {
    font-size: 0.65rem;
    color: var(--text-muted);
    max-width: 9rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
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
  .icon-btn.play:hover {
    color: var(--accent);
    border-color: var(--accent-dim);
    background: color-mix(in srgb, var(--accent) 14%, var(--bg-deep));
  }
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 10000;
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
    position: relative;
    z-index: 3;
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
  .mini:hover {
    color: var(--text);
    border-color: var(--accent-dim);
  }
  .mini.close:hover {
    color: var(--danger, #f87171);
  }
  .modal-body {
    position: relative;
    flex: 1;
    min-height: 0;
    background: #fff;
  }
  .modal-error {
    position: absolute;
    inset: 0;
    z-index: 4;
    padding: 24px;
    color: var(--text);
    background: color-mix(in srgb, var(--bg-deep) 92%, transparent);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .err-title {
    margin: 0;
    color: var(--danger, #f87171);
    font-size: 0.9rem;
  }
  .modal-error pre {
    margin: 0;
    font-size: 0.75rem;
    white-space: pre-wrap;
    color: var(--text-muted);
    flex: 1;
    overflow: auto;
  }
  .fix-btn {
    align-self: flex-start;
    font-size: 0.78rem;
    padding: 8px 12px;
    border-radius: 6px;
    border: 1px solid var(--accent-dim);
    background: color-mix(in srgb, var(--accent) 12%, var(--bg-deep));
    color: var(--accent);
    cursor: pointer;
  }
  .fix-btn.secondary {
    border-color: var(--border);
    background: var(--bg-deep);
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
    z-index: 2;
  }
  .frame {
    width: 100%;
    height: 100%;
    border: 0;
    display: block;
    opacity: 0;
    transition: opacity 0.2s ease;
    pointer-events: auto;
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
