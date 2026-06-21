<script>
  import { onMount } from "svelte";
  import { ui } from "../stores/ui.svelte.js";

  let { paneNode = null } = $props();

  let prompts = $state([]);
  let loading = $state(true);
  let error = $state("");
  let saving = $state(false);
  let query = $state("");

  let editing = $state(null);
  let isNew = $state(false);
  let formTitle = $state("");
  let formBody = $state("");
  let formTags = $state("");

  let filtered = $derived.by(() => {
    const q = query.trim().toLowerCase();
    if (!q) return prompts;
    return prompts.filter(
      (p) =>
        p.title.toLowerCase().includes(q) ||
        p.body.toLowerCase().includes(q) ||
        p.tags.some((t) => t.toLowerCase().includes(q)),
    );
  });

  async function load() {
    loading = true;
    error = "";
    try {
      const res = await fetch("/api/prompts");
      if (!res.ok) throw new Error(await res.text());
      prompts = (await res.json()).prompts ?? [];
    } catch (e) {
      error = String(e.message || e);
    } finally {
      loading = false;
    }
  }

  function startNew() {
    isNew = true;
    editing = null;
    formTitle = "";
    formBody = "";
    formTags = "";
  }

  function startEdit(p) {
    isNew = false;
    editing = p;
    formTitle = p.title;
    formBody = p.body;
    formTags = p.tags.join(", ");
  }

  function cancelEdit() {
    editing = null;
    isNew = false;
  }

  async function save() {
    saving = true;
    error = "";
    const body = {
      title: formTitle.trim(),
      body: formBody,
      tags: formTags.split(",").map((t) => t.trim()).filter(Boolean),
    };
    try {
      const url = isNew ? "/api/prompts" : `/api/prompts/${editing.prompt_id}`;
      const res = await fetch(url, {
        method: isNew ? "POST" : "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(await res.text());
      cancelEdit();
      await load();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function remove(p) {
    error = "";
    try {
      const res = await fetch(`/api/prompts/${p.prompt_id}`, { method: "DELETE" });
      if (!res.ok) throw new Error(await res.text());
      if (editing?.prompt_id === p.prompt_id) cancelEdit();
      await load();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  function useInChat(p) {
    ui.insertPrompt(p.body);
  }

  onMount(load);
</script>

<div class="panel">
  <div class="panel-header slim">
    <input class="search" bind:value={query} placeholder="Пошук промптів…" />
    <button type="button" onclick={load}>↻</button>
    <button type="button" class="primary" onclick={startNew}>+ Промпт</button>
  </div>

  <div class="body">
    <ul class="list scroll-y">
      {#if loading}
        <li class="muted pad">Завантаження…</li>
      {:else if !filtered.length}
        <li class="muted pad">Промптів немає</li>
      {/if}
      {#each filtered as p (p.prompt_id)}
        <li class="row" class:active={editing?.prompt_id === p.prompt_id}>
          <button type="button" class="item" onclick={() => startEdit(p)}>
            <strong>{p.title}</strong>
            <span class="preview">{p.body.slice(0, 80)}</span>
            {#if p.tags.length}
              <span class="tags">{p.tags.map((t) => `#${t}`).join(" ")}</span>
            {/if}
          </button>
          <div class="row-actions">
            <button type="button" class="mini" title="Вставити в чат агента" onclick={() => useInChat(p)}>→ чат</button>
            <button type="button" class="mini del" title="Видалити" onclick={() => remove(p)}>✕</button>
          </div>
        </li>
      {/each}
    </ul>

    {#if isNew || editing}
      <div class="editor scroll-y">
        <label>
          Назва
          <input bind:value={formTitle} placeholder="Назва промпта" />
        </label>
        <label>
          Текст
          <textarea bind:value={formBody} rows="10" placeholder="Текст промпта…"></textarea>
        </label>
        <label>
          Теги (через кому)
          <input bind:value={formTags} placeholder="refactor, tests" />
        </label>
        <div class="actions">
          <button
            type="button"
            class="primary"
            disabled={saving || !formTitle.trim()}
            onclick={save}
          >
            {saving ? "…" : isNew ? "Створити" : "Зберегти"}
          </button>
          <button type="button" onclick={cancelEdit}>Скасувати</button>
        </div>
      </div>
    {/if}
  </div>

  {#if error}
    <p class="error-text pad">{error}</p>
  {/if}
</div>

<style>
  .panel {
    height: 100%;
  }
  .panel-header.slim {
    padding: 4px 8px;
    gap: 6px;
  }
  .search {
    flex: 1;
    min-width: 0;
    font-size: 0.75rem;
    padding: 4px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
  }
  .body {
    flex: 1;
    min-height: 0;
    display: flex;
  }
  .list {
    flex: 1;
    min-width: 0;
    list-style: none;
    margin: 0;
    padding: 0;
    background: var(--bg-deep);
  }
  .row {
    display: flex;
    align-items: stretch;
    border-bottom: 1px solid var(--border);
  }
  .row.active {
    background: var(--bg-elevated);
  }
  .item {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
    align-items: flex-start;
    text-align: left;
    border: none;
    border-radius: 0;
    background: transparent;
    padding: 8px 10px;
    font-size: 0.78rem;
  }
  .item:hover {
    background: var(--bg-elevated);
  }
  .preview {
    font-size: 0.66rem;
    color: var(--text-muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 100%;
  }
  .tags {
    font-size: 0.62rem;
    color: var(--accent-dim);
  }
  .row-actions {
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 2px;
    padding: 0 6px;
  }
  .mini {
    border: none;
    background: transparent;
    font-size: 0.62rem;
    color: var(--text-muted);
    padding: 2px 4px;
    border-radius: 4px;
  }
  .mini:hover {
    color: var(--accent);
    background: var(--bg-elevated);
  }
  .mini.del:hover {
    color: var(--danger);
  }
  .editor {
    width: 50%;
    flex-shrink: 0;
    border-left: 1px solid var(--border);
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  label {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 0.7rem;
    color: var(--text-muted);
  }
  input,
  textarea {
    font-size: 0.8rem;
    padding: 6px 8px;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--bg-deep);
    color: var(--text);
  }
  textarea {
    resize: vertical;
    font-family: var(--font-mono);
  }
  .actions {
    display: flex;
    gap: 8px;
  }
  .pad {
    padding: 8px;
    margin: 0;
  }
</style>
