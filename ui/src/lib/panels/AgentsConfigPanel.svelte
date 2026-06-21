<script>
  import { onMount } from "svelte";

  let { paneNode = null } = $props();

  let agents = $state([]);
  let knownTools = $state([]);
  let loading = $state(true);
  let error = $state("");
  let saving = $state(false);

  // Editor state
  let editing = $state(null); // agent object or null
  let isNew = $state(false);
  let formName = $state("");
  let formPrompt = $state("");
  let formModel = $state("default");
  let formTools = $state([]);

  async function load() {
    loading = true;
    error = "";
    try {
      const [aRes, tRes] = await Promise.all([
        fetch("/api/agents-config"),
        fetch("/api/agents-config/tools"),
      ]);
      if (!aRes.ok) throw new Error(await aRes.text());
      if (!tRes.ok) throw new Error(await tRes.text());
      agents = (await aRes.json()).agents ?? [];
      knownTools = (await tRes.json()).tools ?? [];
    } catch (e) {
      error = String(e.message || e);
    } finally {
      loading = false;
    }
  }

  function startNew() {
    isNew = true;
    editing = null;
    formName = "";
    formPrompt = "Ти — спеціалізований агент HiveSpan. Відповідай українською.";
    formModel = "default";
    formTools = [];
  }

  function startEdit(agent) {
    if (agent.builtin) return;
    isNew = false;
    editing = agent;
    formName = agent.name;
    formPrompt = agent.system_prompt;
    formModel = agent.model ?? "default";
    formTools = [...(agent.allowed_tools ?? [])];
  }

  function cancelEdit() {
    editing = null;
    isNew = false;
  }

  function toggleTool(tool) {
    formTools = formTools.includes(tool)
      ? formTools.filter((t) => t !== tool)
      : [...formTools, tool];
  }

  async function save() {
    saving = true;
    error = "";
    const body = {
      name: formName.trim(),
      system_prompt: formPrompt,
      allowed_tools: formTools,
      model: formModel,
    };
    try {
      const url = isNew
        ? "/api/agents-config"
        : `/api/agents-config/${encodeURIComponent(editing.agent_id)}`;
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

  async function remove(agent) {
    error = "";
    try {
      const res = await fetch(`/api/agents-config/${encodeURIComponent(agent.agent_id)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(await res.text());
      if (editing?.agent_id === agent.agent_id) cancelEdit();
      await load();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  onMount(load);
</script>

<div class="panel">
  <div class="panel-header slim">
    <span class="muted small">Кастомні агенти з власними system-промптами</span>
    <button type="button" onclick={load}>↻</button>
    <button type="button" class="primary" onclick={startNew}>+ Агент</button>
  </div>

  <div class="body">
    <ul class="list scroll-y">
      {#if loading}
        <li class="muted pad">Завантаження…</li>
      {/if}
      {#each agents as agent (agent.agent_id)}
        <li>
          <button
            type="button"
            class="item"
            class:active={editing?.agent_id === agent.agent_id}
            class:builtin={agent.builtin}
            onclick={() => startEdit(agent)}
          >
            <strong>{agent.name}</strong>
            <span class="meta">
              {agent.builtin ? "builtin" : agent.model} · {agent.allowed_tools.length} tools
            </span>
          </button>
          {#if !agent.builtin}
            <button type="button" class="del" title="Видалити" onclick={() => remove(agent)}>✕</button>
          {/if}
        </li>
      {/each}
    </ul>

    <div class="editor scroll-y">
      {#if isNew || editing}
        <label>
          Назва
          <input bind:value={formName} placeholder="my-agent" disabled={!isNew} />
        </label>
        <label>
          Модель
          <select bind:value={formModel}>
            <option value="default">default (LLM_MODEL)</option>
            <option value="fast">fast (LLM_MODEL_FAST)</option>
          </select>
        </label>
        <label>
          System prompt
          <textarea bind:value={formPrompt} rows="8"></textarea>
        </label>
        <fieldset>
          <legend>Дозволені інструменти ({formTools.length})</legend>
          <div class="tools">
            {#each knownTools as tool (tool)}
              <label class="tool">
                <input
                  type="checkbox"
                  checked={formTools.includes(tool)}
                  onchange={() => toggleTool(tool)}
                />
                {tool}
              </label>
            {/each}
          </div>
        </fieldset>
        <div class="actions">
          <button
            type="button"
            class="primary"
            disabled={saving || !formName.trim() || !formPrompt.trim()}
            onclick={save}
          >
            {saving ? "…" : isNew ? "Створити" : "Зберегти"}
          </button>
          <button type="button" onclick={cancelEdit}>Скасувати</button>
        </div>
      {:else}
        <p class="muted pad">
          Оберіть агента ліворуч або створіть нового. Builtin-ролі (scout/researcher/analyst/reviewer)
          доступні лише для перегляду.
        </p>
      {/if}
    </div>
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
    justify-content: space-between;
    padding: 4px 8px;
    gap: 6px;
  }
  .small {
    font-size: 0.65rem;
    text-transform: none;
    letter-spacing: 0;
  }
  .body {
    flex: 1;
    min-height: 0;
    display: flex;
  }
  .list {
    width: 190px;
    flex-shrink: 0;
    list-style: none;
    margin: 0;
    padding: 0;
    border-right: 1px solid var(--border);
    background: var(--bg-deep);
  }
  .list li {
    display: flex;
    align-items: stretch;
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
    border-bottom: 1px solid var(--border);
    background: transparent;
    padding: 8px 10px;
    font-size: 0.78rem;
  }
  .item:hover {
    background: var(--bg-elevated);
  }
  .item.active {
    color: var(--accent);
    background: var(--bg-elevated);
  }
  .item.builtin {
    opacity: 0.75;
  }
  .meta {
    font-size: 0.62rem;
    color: var(--text-muted);
  }
  .del {
    border: none;
    border-radius: 0;
    border-bottom: 1px solid var(--border);
    background: transparent;
    color: var(--text-muted);
    font-size: 0.65rem;
    padding: 0 8px;
  }
  .del:hover {
    color: var(--danger);
  }
  .editor {
    flex: 1;
    min-width: 0;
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
  textarea,
  select {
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
  fieldset {
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px;
  }
  legend {
    font-size: 0.68rem;
    color: var(--text-muted);
    padding: 0 6px;
  }
  .tools {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
    gap: 4px;
  }
  .tool {
    flex-direction: row;
    align-items: center;
    gap: 6px;
    font-size: 0.72rem;
    font-family: var(--font-mono);
    color: var(--text);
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
