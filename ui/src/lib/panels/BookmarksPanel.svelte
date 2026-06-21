<script>
  import { onMount } from "svelte";

  let { paneNode = null } = $props();

  const TILE_OPTIONS = [5, 10, 15, 20, 25, 30];
  const TILE_STORAGE_KEY = "hiveade-bookmarks-tile-count";
  const DEFAULT_TILE_COUNT = 10;

  let bookmarks = $state([]);
  let popular = $state([]);
  let categories = $state([]);
  let tags = $state([]);
  let loading = $state(true);
  let error = $state("");
  let message = $state("");

  let query = $state("");
  let filterCategory = $state("");
  let filterTag = $state("");
  let tileCount = $state(DEFAULT_TILE_COUNT);
  let expanded = $state(new Set());

  let modalOpen = $state(false);
  let isCreating = $state(false);
  let editing = $state(false);
  let saving = $state(false);
  let modalError = $state("");
  let selected = $state(null);

  let formUrl = $state("");
  let formTitle = $state("");
  let formDescription = $state("");
  let formCategory = $state("Uncategorized");
  let formTags = $state("");
  let formPinPosition = $state("");

  let importInput = $state(null);
  let importing = $state(false);

  let dragTileId = $state(null);
  let dragOverIndex = $state(null);
  let suppressTileClick = $state(false);
  let reorderingTiles = $state(false);
  /** @type {Record<number, boolean | undefined>} true = favicon ok, false = failed, undefined = loading */
  let faviconReady = $state({});

  let debounceTimer = null;

  const PALETTE = ["#7aa2f7", "#9ece6a", "#e0af68", "#bb9af7", "#f7768e", "#2ac3de", "#ff9e64"];

  function tileColor(text) {
    let h = 0;
    for (const c of text || "?") h = (h * 31 + c.charCodeAt(0)) >>> 0;
    return PALETTE[h % PALETTE.length];
  }

  function initialChar(b) {
    const d = b.domain || b.url || "?";
    return (d.replace(/^www\./, "")[0] || "?").toUpperCase();
  }

  function faviconUrl(b) {
    const url = (b.url || "").trim();
    if (!url) return null;
    // Повний URL — краще різнить сторінки одного домену (Docs, Jira тощо), ніж лише hostname
    const params = new URLSearchParams({
      client: "SOCIAL",
      type: "FAVICON",
      fallback_opts: "TYPE,SIZE,URL",
      url,
      size: "64",
    });
    return `https://t1.gstatic.com/faviconV2?${params}`;
  }

  function tileCaption(b) {
    const title = (b.title || b.domain || "").trim();
    if (!title) return "—";
    if (title.length <= 14) return title;
    return `${title.slice(0, 13)}…`;
  }

  function bookmarkPayload(b, pinPosition) {
    return {
      url: b.url,
      title: b.title ?? "",
      description: b.description ?? "",
      category: b.category ?? "Uncategorized",
      tags: b.tags ?? [],
      pin_position: pinPosition,
    };
  }

  async function persistPin(bookmarkId, pinPosition) {
    const b =
      popular.find((x) => x.id === bookmarkId) ?? bookmarks.find((x) => x.id === bookmarkId);
    if (!b) throw new Error("Закладку не знайдено");
    const res = await fetch(`/api/bookmarks/${bookmarkId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(bookmarkPayload(b, pinPosition)),
    });
    if (!res.ok) throw new Error(await res.text());
  }

  async function reorderTiles(fromId, toIndex) {
    const fromIndex = popular.findIndex((b) => b.id === fromId);
    if (fromIndex < 0 || fromIndex === toIndex) return;
    const dragged = popular[fromIndex];
    const target = popular[toIndex];
    reorderingTiles = true;
    error = "";
    try {
      await persistPin(dragged.id, toIndex + 1);
      if (target) {
        await persistPin(target.id, fromIndex + 1);
      }
      await loadPopular();
      message = "Порядок плиток оновлено";
    } catch (e) {
      error = String(e.message || e);
    } finally {
      reorderingTiles = false;
    }
  }

  function onFaviconLoad(id) {
    if (faviconReady[id] === true) return;
    faviconReady = { ...faviconReady, [id]: true };
  }

  function onFaviconFail(id) {
    faviconReady = { ...faviconReady, [id]: false };
  }

  function tileHasFavicon(b, icon) {
    return Boolean(icon && faviconReady[b.id] === true);
  }

  function tileShowFallback(b, icon) {
    return !icon || faviconReady[b.id] === false;
  }

  function onTileDragStart(e, bookmarkId) {
    dragTileId = bookmarkId;
    suppressTileClick = false;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", String(bookmarkId));
    if (e.dataTransfer.setDragImage && e.currentTarget instanceof HTMLElement) {
      e.dataTransfer.setDragImage(e.currentTarget, 24, 24);
    }
  }

  function onTileDragEnd() {
    suppressTileClick = true;
    dragTileId = null;
    dragOverIndex = null;
    setTimeout(() => {
      suppressTileClick = false;
    }, 0);
  }

  function onTileDragOver(e, index) {
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    dragOverIndex = index;
  }

  function onTileDragLeave(index) {
    if (dragOverIndex === index) dragOverIndex = null;
  }

  function onTileDrop(e, index) {
    e.preventDefault();
    e.stopPropagation();
    dragOverIndex = null;
    if (dragTileId != null) reorderTiles(dragTileId, index);
    dragTileId = null;
  }

  function onTileClick(b, e) {
    if (suppressTileClick || reorderingTiles) return;
    openLink(b, e);
  }

  function onTileKeydown(b, e) {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onTileClick(b, e);
    }
  }

  let searchActive = $derived(Boolean(query.trim() || filterCategory || filterTag));

  let grouped = $derived.by(() => {
    if (searchActive) {
      return [{ category: "Результати", items: bookmarks }];
    }
    const map = new Map();
    for (const b of bookmarks) {
      const cat = b.category || "Uncategorized";
      if (!map.has(cat)) map.set(cat, []);
      map.get(cat).push(b);
    }
    return [...map.entries()]
      .sort((a, b) => a[0].localeCompare(b[0], "uk"))
      .map(([category, items]) => ({ category, items }));
  });

  function loadTileCount() {
    try {
      const raw = parseInt(localStorage.getItem(TILE_STORAGE_KEY) || String(DEFAULT_TILE_COUNT), 10);
      if (TILE_OPTIONS.includes(raw)) {
        tileCount = raw;
        return;
      }
      tileCount = TILE_OPTIONS.reduce(
        (best, n) => (Math.abs(n - raw) < Math.abs(best - raw) ? n : best),
        DEFAULT_TILE_COUNT,
      );
    } catch {
      /* ignore */
    }
  }

  function setTileCount(n) {
    tileCount = n;
    try {
      localStorage.setItem(TILE_STORAGE_KEY, String(n));
    } catch {
      /* ignore */
    }
    loadPopular();
  }

  async function loadAll() {
    loading = true;
    error = "";
    try {
      await Promise.all([loadBookmarks(), loadPopular(), loadMeta()]);
    } finally {
      loading = false;
    }
  }

  async function loadBookmarks() {
    const params = new URLSearchParams();
    const q = query.trim();
    if (q) params.set("q", q);
    if (filterCategory) params.set("category", filterCategory);
    if (filterTag) params.set("tag", filterTag);
    const res = await fetch(`/api/bookmarks?${params}`);
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    bookmarks = data.bookmarks ?? [];
  }

  async function loadPopular() {
    const res = await fetch(`/api/bookmarks/popular?limit=${tileCount}`);
    if (!res.ok) return;
    const data = await res.json();
    popular = data.bookmarks ?? [];
    faviconReady = {};
  }

  async function loadMeta() {
    const [cRes, tRes] = await Promise.all([
      fetch("/api/bookmarks/categories"),
      fetch("/api/bookmarks/tags"),
    ]);
    if (cRes.ok) categories = (await cRes.json()).categories ?? [];
    if (tRes.ok) tags = (await tRes.json()).tags ?? [];
  }

  function scheduleSearch() {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(async () => {
      try {
        await loadBookmarks();
      } catch (e) {
        error = String(e.message || e);
      }
    }, 200);
  }

  function onQueryInput() {
    scheduleSearch();
  }

  async function onFilterChange() {
    try {
      await loadBookmarks();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  function toggleCategory(cat) {
    const next = new Set(expanded);
    if (next.has(cat)) next.delete(cat);
    else next.add(cat);
    expanded = next;
  }

  function isCollapsed(cat) {
    return !expanded.has(cat);
  }

  async function openLink(b, event) {
    event?.stopPropagation?.();
    try {
      await fetch(`/api/bookmarks/${b.id}/open`, { method: "POST" });
    } catch {
      /* best-effort */
    }
    window.open(b.url, "_blank", "noopener,noreferrer");
    loadPopular();
  }

  function resetForm() {
    formUrl = "";
    formTitle = "";
    formDescription = "";
    formCategory = "Uncategorized";
    formTags = "";
    formPinPosition = "";
  }

  function openCreate() {
    resetForm();
    selected = null;
    isCreating = true;
    editing = true;
    modalError = "";
    modalOpen = true;
  }

  function openEdit(b) {
    selected = b;
    isCreating = false;
    editing = true;
    formUrl = b.url ?? "";
    formTitle = b.title ?? "";
    formDescription = b.description ?? "";
    formCategory = b.category ?? "Uncategorized";
    formTags = (b.tags ?? []).join(", ");
    formPinPosition = b.pin_position != null ? String(b.pin_position) : "";
    modalError = "";
    modalOpen = true;
  }

  function closeModal() {
    modalOpen = false;
    editing = false;
    isCreating = false;
    modalError = "";
    selected = null;
  }

  function stopModalPointer(e) {
    e.stopPropagation();
  }

  async function saveForm() {
    saving = true;
    modalError = "";
    error = "";
    try {
      const url = String(formUrl ?? "").trim();
      if (!url) {
        modalError = "URL обов'язковий";
        return;
      }
      if (!isCreating && selected?.id == null) {
        modalError = "Закладку не знайдено — закрийте вікно та відкрийте редагування знову";
        return;
      }

      const tagList = String(formTags ?? "")
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const body = {
        url,
        title: String(formTitle ?? "").trim(),
        description: String(formDescription ?? "").trim(),
        category: String(formCategory ?? "").trim() || "Uncategorized",
        tags: tagList,
      };

      const pinRaw = String(formPinPosition ?? "").trim();
      if (pinRaw !== "") {
        const pin = parseInt(pinRaw, 10);
        if (Number.isNaN(pin) || pin < 1 || pin > 99) {
          modalError = "Позиція на плитці: число від 1 до 99";
          return;
        }
        body.pin_position = pin;
      } else if (!isCreating) {
        body.pin_position = null;
      }

      const res = isCreating
        ? await fetch("/api/bookmarks", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          })
        : await fetch(`/api/bookmarks/${selected.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          });
      if (!res.ok) throw new Error(await res.text());

      const contentType = res.headers.get("content-type") ?? "";
      if (!contentType.includes("application/json")) {
        throw new Error("Сервер повернув некоректну відповідь");
      }

      closeModal();
      message = isCreating ? "Закладку створено" : "Закладку оновлено";
      loadAll().catch((e) => {
        error = String(e.message || e);
      });
    } catch (e) {
      modalError = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function deleteBookmark(b) {
    if (!confirm(`Видалити «${b.title || b.url}»?`)) return;
    error = "";
    try {
      const res = await fetch(`/api/bookmarks/${b.id}`, { method: "DELETE" });
      if (!res.ok) throw new Error(await res.text());
      if (selected?.id === b.id) closeModal();
      await loadAll();
      message = "Закладку видалено";
    } catch (e) {
      error = String(e.message || e);
    }
  }

  function triggerImport() {
    importInput?.click();
  }

  async function onImportFile(e) {
    const file = e.currentTarget.files?.[0];
    e.currentTarget.value = "";
    if (!file) return;
    importing = true;
    error = "";
    message = "";
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch("/api/bookmarks/import", { method: "POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      message = `Імпорт: ${data.imported ?? 0} додано, ${data.skipped ?? 0} пропущено`;
      await loadAll();
    } catch (err) {
      error = String(err.message || err);
    } finally {
      importing = false;
    }
  }

  onMount(() => {
    loadTileCount();
    loadAll();
  });
</script>

<div class="panel">
  <div class="panel-header slim toolbar">
    <input
      class="search"
      bind:value={query}
      oninput={onQueryInput}
      placeholder="Пошук закладок…"
      aria-label="Пошук"
    />
    <select bind:value={filterCategory} onchange={onFilterChange} aria-label="Категорія">
      <option value="">Усі категорії</option>
      {#each categories as c (c.category)}
        <option value={c.category}>{c.category} ({c.count})</option>
      {/each}
    </select>
    <select bind:value={filterTag} onchange={onFilterChange} aria-label="Тег">
      <option value="">Усі теги</option>
      {#each tags as t (t.tag)}
        <option value={t.tag}>{t.tag} ({t.count})</option>
      {/each}
    </select>
    <span class="flex-spacer"></span>
    <button type="button" class="btn" onclick={openCreate} title="Додати">+</button>
    <button type="button" class="btn" onclick={triggerImport} disabled={importing} title="Імпорт HTML">
      {importing ? "…" : "↑"}
    </button>
    <button type="button" class="btn" onclick={loadAll} title="Оновити">↻</button>
    <input
      bind:this={importInput}
      type="file"
      accept=".html,.htm"
      class="hidden-file"
      onchange={onImportFile}
    />
  </div>

  {#if error}
    <p class="banner err">{error}</p>
  {:else if message}
    <p class="banner ok">{message}</p>
  {/if}

  <section class="popular-section">
    <div class="section-head">
      <div class="section-head-left">
        <h3>Плитки</h3>
        <span class="tile-hint">клік — відкрити · перетягніть плитку — змінити порядок</span>
      </div>
      <div class="tile-picker">
        {#each TILE_OPTIONS as n (n)}
          <button
            type="button"
            class="tile-opt"
            class:on={tileCount === n}
            onclick={() => setTileCount(n)}
          >{n}</button>
        {/each}
      </div>
    </div>
    {#if popular.length}
      <div class="tile-grid" class:reordering={reorderingTiles}>
        {#each popular as b, idx (b.id)}
          {@const icon = faviconUrl(b)}
          {@const fallbackColor = tileColor(b.domain || b.title)}
          <!-- svelte-ignore a11y_no_static_element_interactions -->
          <div
            class="tile-wrap"
            class:drag-over={dragOverIndex === idx}
            role="button"
            tabindex="0"
            title={b.title || b.domain || b.url}
            draggable="true"
            onclick={(e) => onTileClick(b, e)}
            onkeydown={(e) => onTileKeydown(b, e)}
            ondragstart={(e) => onTileDragStart(e, b.id)}
            ondragend={onTileDragEnd}
            ondragover={(e) => onTileDragOver(e, idx)}
            ondragleave={() => onTileDragLeave(idx)}
            ondrop={(e) => onTileDrop(e, idx)}
          >
            <div
              class="tile"
              class:pinned={b.pin_position != null}
              class:has-favicon={tileHasFavicon(b, icon)}
              class:icon-loading={icon && faviconReady[b.id] === undefined}
              style:--tile-fallback={fallbackColor}
              style:background-image={tileHasFavicon(b, icon) ? `url("${icon}")` : null}
            >
              {#if icon && faviconReady[b.id] === undefined}
                <img
                  class="tile-favicon-probe"
                  src={icon}
                  alt=""
                  decoding="async"
                  referrerpolicy="no-referrer"
                  onload={() => onFaviconLoad(b.id)}
                  onerror={() => onFaviconFail(b.id)}
                />
              {/if}
              {#if tileShowFallback(b, icon)}
                <div class="tile-fallback">
                  <span class="tile-letter" style="background: {fallbackColor}">{initialChar(b)}</span>
                </div>
              {/if}
            </div>
            <span class="tile-caption">{tileCaption(b)}</span>
          </div>
        {/each}
      </div>
    {:else}
      <p class="muted pad">Ще немає популярних — відкрийте закладки або імпортуйте HTML</p>
    {/if}
  </section>

  <div class="catalog scroll-y">
    {#if loading}
      <p class="muted pad">Завантаження…</p>
    {:else if !grouped.length || !bookmarks.length}
      <p class="muted pad">Закладок немає. Додайте вручну або імпортуйте HTML з браузера.</p>
    {:else}
      {#each grouped as group (group.category)}
        <section class="cat-group">
          <button
            type="button"
            class="cat-head"
            onclick={() => toggleCategory(group.category)}
          >
            <span class="chev" class:open={!isCollapsed(group.category)}>▸</span>
            {group.category}
            <span class="count">({group.items.length})</span>
          </button>
          {#if !isCollapsed(group.category)}
            <ul class="bm-list">
              {#each group.items as b (b.id)}
                <li class="bm-row">
                  <div class="bm-main">
                    <span class="bm-icon" style="background: {tileColor(b.domain)}">{initialChar(b)}</span>
                    <div class="bm-text">
                      <span class="bm-title">{b.title || b.url}</span>
                      <span class="bm-url">{b.domain}</span>
                      {#if b.pin_position != null}
                        <span class="tag pin">#{b.pin_position}</span>
                      {/if}
                      {#if b.tags?.length}
                        <span class="bm-tags">
                          {#each b.tags as tag (tag)}
                            <span class="tag">{tag}</span>
                          {/each}
                        </span>
                      {/if}
                    </div>
                  </div>
                  <div class="bm-actions">
                    <button type="button" class="icon" title="Відкрити" onclick={(e) => openLink(b, e)}>↗</button>
                    <button type="button" class="icon" title="Редагувати" onclick={() => openEdit(b)}>✎</button>
                    <button type="button" class="icon del" title="Видалити" onclick={() => deleteBookmark(b)}>✕</button>
                  </div>
                </li>
              {/each}
            </ul>
          {/if}
        </section>
      {/each}
    {/if}
  </div>
</div>

{#if modalOpen}
  <div class="backdrop" role="presentation" aria-hidden="true">
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div
      class="modal"
      role="dialog"
      aria-modal="true"
      tabindex="-1"
      aria-labelledby="bm-modal-title"
      onpointerdown={stopModalPointer}
      onmousedown={stopModalPointer}
    >
      <div class="modal-head">
        <strong id="bm-modal-title">{isCreating ? "Нова закладка" : "Редагування"}</strong>
        <button type="button" class="mini close" onclick={closeModal}>✕</button>
      </div>
      <div class="modal-body">
        <label>
          URL
          <input bind:value={formUrl} disabled={saving} placeholder="https://…" />
        </label>
        <label>
          Назва
          <input bind:value={formTitle} disabled={saving} placeholder="Заголовок" />
        </label>
        <label>
          Категорія
          <input bind:value={formCategory} disabled={saving} placeholder="Uncategorized" list="bm-cats" />
          <datalist id="bm-cats">
            {#each categories as c (c.category)}
              <option value={c.category}></option>
            {/each}
          </datalist>
        </label>
        <label>
          Теги (через кому)
          <input bind:value={formTags} disabled={saving} placeholder="ai, docs" />
        </label>
        <label>
          Позиція на плитці (1–99)
          <input
            bind:value={formPinPosition}
            disabled={saving}
            type="text"
            inputmode="numeric"
            pattern="[0-9]*"
            placeholder="порожньо = не закріплено"
          />
        </label>
        <label>
          Опис
          <textarea bind:value={formDescription} disabled={saving} rows="3" placeholder="Опційно"></textarea>
        </label>
        {#if modalError}
          <p class="modal-err">{modalError}</p>
        {/if}
      </div>
      <div class="modal-foot">
        <button type="button" onclick={closeModal} disabled={saving}>Скасувати</button>
        <button type="button" class="primary" onclick={saveForm} disabled={saving || !formUrl.trim()}>
          {saving ? "…" : "Зберегти"}
        </button>
      </div>
    </div>
  </div>
{/if}

<style>
  .panel {
    height: 100%;
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .panel-header.toolbar {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
    padding: 6px 8px;
    border-bottom: 1px solid var(--border);
  }
  .search {
    flex: 1;
    min-width: 120px;
    padding: 4px 8px;
    font-size: 0.8rem;
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    color: var(--text);
  }
  select {
    max-width: 140px;
    font-size: 0.75rem;
    padding: 4px 6px;
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    color: var(--text);
  }
  .flex-spacer {
    flex: 1;
  }
  .btn {
    min-width: 28px;
    padding: 2px 8px;
    font-size: 0.85rem;
    border: 1px solid var(--border);
    background: var(--bg-elevated);
    border-radius: var(--radius);
    color: var(--text);
    cursor: pointer;
  }
  .btn:hover:not(:disabled) {
    border-color: var(--accent-dim);
  }
  .hidden-file {
    display: none;
  }
  .banner {
    margin: 0;
    padding: 4px 10px;
    font-size: 0.75rem;
  }
  .banner.err {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 12%, transparent);
  }
  .banner.ok {
    color: var(--accent);
    background: color-mix(in srgb, var(--accent) 10%, transparent);
  }
  .popular-section {
    padding: 6px 10px 4px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }
  .section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;
  }
  .section-head h3 {
    margin: 0;
    font-size: 0.7rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
  }
  .section-head-left {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .tile-hint {
    font-size: 0.62rem;
    color: var(--text-muted);
    line-height: 1.2;
  }
  .tile-picker {
    display: flex;
    gap: 4px;
  }
  .tile-opt {
    font-size: 0.65rem;
    padding: 2px 6px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    border-radius: 4px;
    color: var(--text-muted);
    cursor: pointer;
  }
  .tile-opt.on {
    border-color: var(--accent);
    color: var(--accent);
  }
  .tile-grid {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 6px;
    align-content: flex-start;
  }
  .tile-grid.reordering {
    opacity: 0.72;
    pointer-events: none;
  }
  .tile-wrap {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 3px;
    width: 52px;
    flex-shrink: 0;
    cursor: grab;
    border-radius: 6px;
  }
  .tile-wrap:active {
    cursor: grabbing;
  }
  .tile-wrap:focus-visible {
    outline: 2px solid var(--accent-dim);
    outline-offset: 2px;
  }
  .tile-wrap.drag-over .tile {
    border-color: var(--accent);
  }
  .tile-wrap.drag-over .tile::after {
    content: "";
    position: absolute;
    inset: 0;
    background: color-mix(in srgb, var(--accent) 22%, transparent);
    pointer-events: none;
  }
  .tile {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    padding: 0;
    background-color: var(--bg-elevated);
    background-size: cover;
    background-position: center;
    background-repeat: no-repeat;
    border: 1px solid var(--border);
    border-radius: 6px;
    text-align: center;
    position: relative;
    width: 44px;
    height: 44px;
    aspect-ratio: 1 / 1;
    font: inherit;
    color: inherit;
    overflow: hidden;
    box-sizing: border-box;
  }
  .tile-wrap:hover .tile {
    border-color: var(--accent-dim);
  }
  .tile.icon-loading {
    background-color: color-mix(in srgb, var(--tile-fallback) 35%, var(--bg-elevated));
  }
  .tile.has-favicon {
    background-color: #fff;
  }
  .tile-favicon-probe {
    position: absolute;
    width: 0;
    height: 0;
    opacity: 0;
    pointer-events: none;
  }
  .tile-fallback {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    height: 100%;
  }
  .tile-letter {
    width: 24px;
    height: 24px;
    border-radius: 5px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 0.72rem;
    font-weight: 700;
    color: #1a1b26;
    flex-shrink: 0;
  }
  .tile-caption {
    width: 100%;
    font-size: 0.58rem;
    line-height: 1.15;
    color: var(--text-muted);
    text-align: center;
    overflow: hidden;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    word-break: break-word;
    pointer-events: none;
  }
  .tile.pinned {
    border-color: var(--accent-dim);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--accent) 35%, transparent);
  }
  .catalog {
    flex: 1;
    min-height: 0;
    padding: 8px 10px;
  }
  .cat-group {
    margin-bottom: 8px;
  }
  .cat-head {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 4px;
    border: none;
    background: transparent;
    color: var(--accent);
    font-size: 0.75rem;
    font-weight: 600;
    cursor: pointer;
    text-align: left;
  }
  .chev {
    display: inline-block;
    transition: transform 0.15s;
    font-size: 0.65rem;
  }
  .chev.open {
    transform: rotate(90deg);
  }
  .count {
    color: var(--text-muted);
    font-weight: 400;
  }
  .bm-list {
    list-style: none;
    margin: 0;
    padding: 0 0 0 12px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .bm-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 8px;
    background: var(--bg-elevated);
    border: 1px solid var(--border);
    border-radius: 6px;
  }
  .bm-main {
    flex: 1;
    min-width: 0;
    display: flex;
    gap: 8px;
    align-items: flex-start;
  }
  .bm-icon {
    flex-shrink: 0;
    width: 24px;
    height: 24px;
    border-radius: 5px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 0.7rem;
    font-weight: 700;
    color: #1a1b26;
  }
  .bm-text {
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .bm-title {
    font-size: 0.8rem;
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .bm-url {
    font-size: 0.65rem;
    color: var(--text-muted);
  }
  .bm-tags {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-top: 2px;
  }
  .tag {
    font-size: 0.6rem;
    padding: 1px 5px;
    border-radius: 4px;
    background: var(--bg-deep);
    color: var(--text-muted);
    border: 1px solid var(--border);
  }
  .tag.pin {
    color: var(--accent);
    border-color: var(--accent-dim);
  }
  .bm-actions {
    display: flex;
    gap: 2px;
    flex-shrink: 0;
  }
  .icon {
    border: none;
    background: transparent;
    padding: 2px 5px;
    font-size: 0.75rem;
    color: var(--text-muted);
    border-radius: 4px;
    cursor: pointer;
  }
  .icon:hover {
    color: var(--accent);
  }
  .icon.del:hover {
    color: var(--danger);
  }
  .muted {
    color: var(--text-muted);
  }
  .pad {
    padding: 8px;
    margin: 0;
  }
  .backdrop {
    position: fixed;
    inset: 0;
    z-index: 100;
    background: rgba(0, 0, 0, 0.55);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .modal {
    width: min(440px, 92vw);
    background: var(--bg-elevated);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    display: flex;
    flex-direction: column;
    max-height: 85vh;
  }
  .modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
  }
  .modal-body {
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    overflow-y: auto;
  }
  .modal-body label {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 0.72rem;
    color: var(--text-muted);
  }
  .modal-body input,
  .modal-body textarea {
    font-size: 0.8rem;
    padding: 6px 8px;
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    color: var(--text);
  }
  .modal-err {
    margin: 0;
    font-size: 0.75rem;
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 12%, transparent);
    padding: 6px 8px;
    border-radius: var(--radius);
  }
  .modal-foot {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    padding: 10px 12px;
    border-top: 1px solid var(--border);
  }
  .primary {
    background: var(--accent);
    color: var(--bg-deep);
    border: none;
    padding: 6px 14px;
    border-radius: var(--radius);
    cursor: pointer;
    font-weight: 600;
  }
  .mini.close {
    border: none;
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
  }
</style>
