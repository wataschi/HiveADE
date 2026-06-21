<script>
  import { onMount } from "svelte";
  import { ui } from "../stores/ui.svelte.js";
  import Markdown from "../Markdown.svelte";

  let { paneNode = null } = $props();

  const COLUMN_LABELS = {
    todo: "Todo",
    in_progress: "В роботі",
    in_review: "На ревʼю",
    complete: "Готово",
  };

  let columns = $state([]);
  let loading = $state(true);
  let error = $state("");
  let runningId = $state(null);
  let dragOverCol = $state(null);

  let modalOpen = $state(false);
  let isCreating = $state(false);
  let selected = $state(null);
  let loadingTask = $state(false);
  let editing = $state(false);
  let saving = $state(false);
  let editTitle = $state("");
  let editDescription = $state("");
  let editPriority = $state("P1");
  let editColumn = $state("todo");

  let dragTaskId = null;
  let suppressClick = false;

  async function loadBoard() {
    error = "";
    try {
      const res = await fetch("/api/kanban/board");
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      columns = data.columns ?? [];
    } catch (e) {
      error = String(e.message || e);
      columns = [];
    } finally {
      loading = false;
    }
  }

  function resetFormFields() {
    editTitle = "";
    editDescription = "";
    editPriority = "P1";
    editColumn = "todo";
  }

  function openCreateModal() {
    resetFormFields();
    selected = null;
    isCreating = true;
    editing = false;
    loadingTask = false;
    modalOpen = true;
  }

  async function saveCreate() {
    const title = editTitle.trim();
    if (!title) return;
    saving = true;
    error = "";
    try {
      const res = await fetch("/api/kanban/tasks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title,
          description: editDescription,
          priority: editPriority,
          column: editColumn,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      const taskId = data.id ?? data.task_id;
      isCreating = false;
      await loadBoard();
      if (taskId != null) await openTask(taskId);
      else closeModal();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function moveTask(taskId, column, beforeId = null) {
    error = "";
    try {
      const res = await fetch(`/api/kanban/tasks/${taskId}/move`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ column, before_id: beforeId })
      });
      if (!res.ok) throw new Error(await res.text());
      await loadBoard();
      if (modalOpen && selected?.id === taskId) await openTask(taskId);
    } catch (e) {
      error = String(e.message || e);
    }
  }

  async function deleteTask(taskId) {
    error = "";
    try {
      const res = await fetch(`/api/kanban/tasks/${taskId}`, { method: "DELETE" });
      if (!res.ok) throw new Error(await res.text());
      if (modalOpen && selected?.id === taskId) closeModal();
      await loadBoard();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  async function runAgent(taskId) {
    runningId = taskId;
    error = "";
    try {
      const res = await fetch(`/api/kanban/tasks/${taskId}/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({})
      });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      if (data.pipeline_id) ui.watchPipeline(data.pipeline_id);
      await loadBoard();
      if (modalOpen && selected?.id === taskId) await openTask(taskId);
    } catch (e) {
      error = String(e.message || e);
    } finally {
      runningId = null;
    }
  }

  async function openTask(taskOrId) {
    const id = typeof taskOrId === "number" ? taskOrId : taskOrId.id;
    modalOpen = true;
    isCreating = false;
    loadingTask = true;
    editing = false;
    selected = typeof taskOrId === "number" ? { id } : { ...taskOrId };
    error = "";
    try {
      const res = await fetch(`/api/kanban/tasks/${id}`);
      if (!res.ok) throw new Error(await res.text());
      selected = await res.json();
    } catch (e) {
      error = String(e.message || e);
      selected = null;
      modalOpen = false;
    } finally {
      loadingTask = false;
    }
  }

  function closeModal() {
    modalOpen = false;
    isCreating = false;
    editing = false;
    selected = null;
  }

  function onModalKeydown(e) {
    if (e.key === "Escape") {
      if (isCreating) closeModal();
      else if (editing) cancelEdit();
      else closeModal();
    }
  }

  function startEdit() {
    if (!selected) return;
    editTitle = selected.title ?? "";
    editDescription = selected.description ?? "";
    editPriority = selected.priority ?? "P1";
    editColumn = selected.column ?? "todo";
    editing = true;
  }

  function cancelEdit() {
    editing = false;
  }

  async function saveEdit() {
    if (!selected) return;
    const title = editTitle.trim();
    if (!title) return;
    saving = true;
    error = "";
    try {
      const res = await fetch(`/api/kanban/tasks/${selected.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title,
          description: editDescription,
          priority: editPriority,
          column: editColumn,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      editing = false;
      await loadBoard();
      await openTask(selected.id);
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function deleteSelected() {
    if (!selected) return;
    await deleteTask(selected.id);
  }

  function formatDate(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString("uk-UA", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return iso;
    }
  }

  function onCardClick(card) {
    if (suppressClick) return;
    openTask(card);
  }

  // ── Drag and drop ──────────────────────────────────────────
  function onDragStart(e, taskId) {
    dragTaskId = taskId;
    suppressClick = false;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", String(taskId));
  }

  function onDragEnd() {
    suppressClick = true;
    setTimeout(() => {
      suppressClick = false;
    }, 0);
    dragTaskId = null;
  }

  function onDragOverColumn(e, colId) {
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    dragOverCol = colId;
  }

  function onDropColumn(e, colId) {
    e.preventDefault();
    dragOverCol = null;
    if (dragTaskId != null) moveTask(dragTaskId, colId);
    dragTaskId = null;
  }

  function onDropCard(e, colId, beforeId) {
    e.preventDefault();
    e.stopPropagation();
    dragOverCol = null;
    if (dragTaskId != null && dragTaskId !== beforeId) {
      moveTask(dragTaskId, colId, beforeId);
    }
    dragTaskId = null;
  }

  onMount(loadBoard);
</script>

<div class="panel">
  <div class="panel-header slim">
    <span class="muted small">клік — перегляд · drag-and-drop · ▶ запуск агента</span>
    <span class="header-actions">
      <button type="button" class="primary add" onclick={openCreateModal} title="Нова задача">+</button>
      <button type="button" onclick={loadBoard} title="Оновити дошку">↻</button>
    </span>
  </div>

  <div class="panel-body board scroll-y">
    {#if loading}
      <p class="muted">Завантаження…</p>
    {:else if error && !columns.length}
      <p class="error-text">{error}</p>
    {:else}
      <div class="columns">
        {#each columns as col (col.id)}
          <!-- svelte-ignore a11y_no_static_element_interactions -->
          <div
            class="column"
            class:drag-over={dragOverCol === col.id}
            ondragover={(e) => onDragOverColumn(e, col.id)}
            ondragleave={() => (dragOverCol = null)}
            ondrop={(e) => onDropColumn(e, col.id)}
          >
            <h3>{col.title} <span class="count">{col.cards.length}</span></h3>
            <ul>
              {#each col.cards as card (card.id)}
                <!-- svelte-ignore a11y_no_static_element_interactions -->
                <li
                  class="card"
                  draggable="true"
                  title={card.description || card.title}
                  ondragstart={(e) => onDragStart(e, card.id)}
                  ondragend={onDragEnd}
                  ondrop={(e) => onDropCard(e, col.id, card.id)}
                  ondragover={(e) => { e.preventDefault(); }}
                  onclick={() => onCardClick(card)}
                >
                  <div class="card-top">
                    <span class="prio" data-p={card.priority}>{card.priority}</span>
                    <span class="card-id">#{card.id}</span>
                    <span class="flex-spacer"></span>
                    <button
                      type="button"
                      class="icon run"
                      title="Запустити агентів (Researcher→Analyst→Reviewer)"
                      disabled={runningId === card.id}
                      onclick={(e) => { e.stopPropagation(); runAgent(card.id); }}
                    >{runningId === card.id ? "…" : "▶"}</button>
                    <button
                      type="button"
                      class="icon del"
                      title="Видалити"
                      onclick={(e) => { e.stopPropagation(); deleteTask(card.id); }}
                    >✕</button>
                  </div>
                  <strong class="card-title">{card.title}</strong>
                </li>
              {/each}
            </ul>
          </div>
        {/each}
      </div>
    {/if}
  </div>
  {#if error && columns.length}
    <p class="error-text pad">{error}</p>
  {/if}
</div>

<svelte:window onkeydown={modalOpen ? onModalKeydown : undefined} />

{#if modalOpen && (isCreating || selected)}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="backdrop" onclick={closeModal}>
    <div
      class="modal"
      role="dialog"
      tabindex="-1"
      aria-label={isCreating ? "Нова задача" : `Задача #${selected.id}`}
      onclick={(e) => e.stopPropagation()}
    >
      <div class="modal-head">
        <strong class="modal-title">
          {#if isCreating}
            Нова задача
          {:else if editing}
            #{selected.id} · редагування
          {:else}
            {selected.title}
          {/if}
        </strong>
        <span class="toolbar-actions">
          {#if isCreating}
            <button type="button" class="mini save" onclick={saveCreate} disabled={saving || !editTitle.trim()} title="Створити">✓ створити</button>
            <button type="button" class="mini" onclick={closeModal} disabled={saving} title="Скасувати">↩ скасувати</button>
          {:else if editing}
            <button type="button" class="mini save" onclick={saveEdit} disabled={saving || !editTitle.trim()} title="Зберегти">✓ зберегти</button>
            <button type="button" class="mini" onclick={cancelEdit} disabled={saving} title="Скасувати">↩ скасувати</button>
          {:else}
            <button
              type="button"
              class="mini run"
              onclick={() => runAgent(selected.id)}
              disabled={runningId === selected.id}
              title="Запустити агентів"
            >{runningId === selected.id ? "…" : "▶ агент"}</button>
            <button type="button" class="mini" onclick={startEdit} title="Редагувати задачу">✎ редагувати</button>
            <button type="button" class="mini del" onclick={deleteSelected} title="Видалити задачу">видалити</button>
          {/if}
          <button type="button" class="mini close" onclick={closeModal} title="Закрити">✕</button>
        </span>
      </div>

      <div class="modal-body scroll-y">
        {#if isCreating || editing}
          <div class="task-form">
            <label>
              Назва
              <input bind:value={editTitle} disabled={saving} placeholder="Назва задачі…" />
            </label>
            <div class="form-row">
              <label>
                Пріоритет
                <select bind:value={editPriority} disabled={saving}>
                  <option value="P0">P0 — критичний</option>
                  <option value="P1">P1 — звичайний</option>
                  <option value="P2">P2 — низький</option>
                </select>
              </label>
              <label>
                Колонка
                <select bind:value={editColumn} disabled={saving}>
                  {#each Object.entries(COLUMN_LABELS) as [id, label] (id)}
                    <option value={id}>{label}</option>
                  {/each}
                </select>
              </label>
            </div>
            <label>
              Опис
              <textarea
                class="task-editor"
                bind:value={editDescription}
                disabled={saving}
                spellcheck="false"
                placeholder="Деталі задачі, контекст для агентів…"
              ></textarea>
            </label>
          </div>
        {:else if loadingTask}
          <p class="muted pad">Завантаження…</p>
        {:else}
          <div class="task-meta">
            <span class="prio" data-p={selected.priority}>{selected.priority}</span>
            <span class="meta-chip">{COLUMN_LABELS[selected.column] ?? selected.column}</span>
            <span class="meta-id">#{selected.id}</span>
          </div>

          {#if selected.description?.trim()}
            <div class="task-content">
              <Markdown text={selected.description} />
            </div>
          {:else}
            <p class="muted pad">Без опису. Натисніть «редагувати», щоб додати.</p>
          {/if}

          <div class="task-dates">
            <span>Створено: {formatDate(selected.created_at)}</span>
            <span>Оновлено: {formatDate(selected.updated_at)}</span>
          </div>
        {/if}
      </div>
    </div>
  </div>
{/if}

<style>
  .panel {
    height: 100%;
  }
  .panel-header.slim {
    justify-content: space-between;
    padding: 4px 8px;
  }
  .small {
    font-size: 0.65rem;
    text-transform: none;
    letter-spacing: 0;
  }
  .header-actions {
    display: flex;
    align-items: center;
    gap: 4px;
  }
  .add {
    min-width: 28px;
    padding: 2px 8px;
    font-size: 1rem;
    line-height: 1;
  }
  .board {
    padding: 8px;
  }
  .columns {
    display: flex;
    gap: 8px;
    align-items: stretch;
    min-height: 100%;
  }
  .column {
    flex: 1;
    min-width: 130px;
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 8px;
    transition: border-color 0.15s, background 0.15s;
  }
  .column.drag-over {
    border-color: var(--accent-dim);
    background: var(--bg-elevated);
  }
  .column h3 {
    margin: 0 0 8px;
    font-size: 0.7rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
    display: flex;
    justify-content: space-between;
  }
  .count {
    color: var(--text-muted);
  }
  .column ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-height: 24px;
  }
  .card {
    background: var(--bg-elevated);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 8px;
    font-size: 0.8rem;
    cursor: pointer;
  }
  .card:active {
    cursor: grabbing;
  }
  .card-top {
    display: flex;
    align-items: center;
    gap: 5px;
    margin-bottom: 3px;
  }
  .flex-spacer {
    flex: 1;
  }
  .prio {
    font-size: 0.6rem;
    font-weight: 700;
    color: var(--warning);
  }
  .prio[data-p="P0"] {
    color: var(--danger);
  }
  .prio[data-p="P2"] {
    color: var(--text-muted);
  }
  .card-id {
    font-size: 0.6rem;
    color: var(--text-muted);
  }
  .card-title {
    display: block;
  }
  .icon {
    border: none;
    background: transparent;
    padding: 1px 4px;
    font-size: 0.65rem;
    color: var(--text-muted);
    border-radius: 4px;
  }
  .icon.run:hover {
    color: var(--accent);
  }
  .icon.del:hover {
    color: var(--danger);
  }
  .pad {
    padding: 6px 8px;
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
    width: min(720px, 92vw);
    max-height: 82vh;
    display: flex;
    flex-direction: column;
    background: var(--bg-panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    box-shadow: 0 18px 60px rgba(0, 0, 0, 0.5);
    overflow: hidden;
  }
  .modal-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    padding: 12px 16px;
    border-bottom: 1px solid var(--border);
  }
  .modal-title {
    font-size: 0.85rem;
    color: var(--accent);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .modal-body {
    padding: 12px 16px;
    overflow-y: auto;
    min-height: 120px;
  }
  .toolbar-actions {
    display: flex;
    gap: 2px;
    flex-shrink: 0;
  }
  .mini {
    border: none;
    background: transparent;
    font-size: 0.65rem;
    color: var(--text-muted);
    padding: 2px 5px;
    white-space: nowrap;
  }
  .mini.close {
    font-size: 0.8rem;
  }
  .mini.del:hover {
    color: var(--danger);
  }
  .mini.save:hover,
  .mini.run:hover {
    color: var(--accent);
  }
  .task-meta {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 12px;
  }
  .meta-chip {
    font-size: 0.65rem;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--text-muted);
  }
  .meta-id {
    font-size: 0.65rem;
    color: var(--text-muted);
    margin-left: auto;
  }
  .task-content {
    font-size: 0.78rem;
  }
  .task-content :global(.md) {
    font-size: inherit;
  }
  .task-dates {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    margin-top: 16px;
    padding-top: 10px;
    border-top: 1px dashed var(--border);
    font-size: 0.62rem;
    color: var(--text-muted);
  }
  .task-form {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .task-form label {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 0.65rem;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .task-form input,
  .task-form select {
    padding: 6px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
    font-size: 0.8rem;
    text-transform: none;
    letter-spacing: 0;
  }
  .form-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }
  .task-editor {
    width: 100%;
    min-height: 28vh;
    resize: vertical;
    padding: 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
    font-family: var(--font-mono);
    font-size: 0.75rem;
    line-height: 1.5;
    text-transform: none;
    letter-spacing: 0;
  }
</style>
